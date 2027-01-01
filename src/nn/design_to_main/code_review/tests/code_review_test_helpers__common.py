"""Helpers shared by the tests of the code review commands: fakes for GitHub and the reviewers, built from the contract's section 6."""

from __future__ import annotations

import io
import json
import posixpath
import re
import subprocess
import tarfile
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from nn.design_to_main.code_review.pull_request_review.pull_request_review import PullRequestReviewError

REPO = "nedsnodes/NN"
NUMBER = 7
HEAD = "a" * 40
OTHER_SHA = "b" * 40
BASE_SHA = "d" * 40
REVIEW_URL = f"https://github.com/{REPO}/pull/{NUMBER}#pullrequestreview-1"
DIFF_LIMIT_BYTES = 200_000
SMALL_DIFF = b"diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-x = 0\n+x = 1\n"
DOCS_DIFF, PROMPT_DIFF = (SMALL_DIFF.replace(b"x.py", name) for name in (b"docs/a.md", b"docs/a__prompt.md"))
SETUP_PATH = "src/nn/design_to_main/code_review/code_review__mini_agent_setup.json"
RULES_PATH = "src/nn/rules.md"
RULES = "Rule of this test: every name says what it holds.\n"
SETTINGS_PATH = "project_settings.json"
GITHUB_TOKEN_NAMES = ["GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"]


# codex is spared before this minute, and not from it on
CODEX_LIMIT_RESET = datetime(2027, 1, 6, 1, 48, tzinfo=UTC)


def once_codex_is_not_spared() -> datetime:
    return CODEX_LIMIT_RESET


def while_codex_is_spared() -> datetime:
    return CODEX_LIMIT_RESET - timedelta(seconds=1)


# codex has medium effort before this minute, and high effort from it on
CODEX_HIGH_EFFORT_START = datetime(2027, 1, 8, 8, 0, tzinfo=UTC)


def once_codex_has_high_effort() -> datetime:
    return CODEX_HIGH_EFFORT_START


# agy is spared before the first of these minutes. From it on, and before the second, some pull requests get its medium model
AGY_SPARED_UNTIL, AGY_TRIAL_END = datetime(2027, 1, 4, 21, 40, tzinfo=UTC), datetime(2027, 1, 18, 21, 40, tzinfo=UTC)


def once_agy_is_not_spared() -> datetime:
    return AGY_SPARED_UNTIL


def while_agy_is_spared() -> datetime:
    return AGY_SPARED_UNTIL - timedelta(seconds=1)


# The project's settings, which stand with the rules on the default branch of the PR's repo


MANAGER = "the_projects_manager"
SETTINGS = {"manager": MANAGER, "reviewers": ["claude", "codex_or_agy"], "pages_line": True, "trials": True}


def files_on_the_default_branch(rules: dict[str, str] | None = None, **settings) -> dict[str, str]:
    """project_settings.json and the rules that it names. All three reviewers review, and NN's trials hold, unless settings says otherwise."""
    rules = {RULES_PATH: RULES} if rules is None else rules
    return {SETTINGS_PATH: json.dumps(SETTINGS | {"review_rules": list(rules), **settings}), **rules}


def let_companies_read(path: Path, companies: dict[str, list[str]]) -> Path:
    """Write the file that says which companies may read which repo."""
    path.write_text(json.dumps({"repos": {repo: {"companies": names} for repo, names in companies.items()}}))
    return path


OWN_RULE = "In this project every number is written in words."
OWN_WORDS_PATH = "docs/own_words.md"
PRIVATE_NOTE_OF_ITS_OWN = "## private_repository_note\n\nNothing here is private.\n"  # a section that no project can replace


def files_with_own_words(words: str) -> dict[str, str]:
    """The settings of a project that has words of its own for the reviewers' prompts."""
    return files_on_the_default_branch(review_brief_parts=OWN_WORDS_PATH) | {OWN_WORDS_PATH: words}


# The settings and rules with which nobody may review
UNUSABLE_SETTINGS: dict[str, dict[str, str]] = {
    "no settings": {RULES_PATH: RULES},
    "settings without review_rules": {SETTINGS_PATH: json.dumps(SETTINGS), RULES_PATH: RULES},
    "a rules path with two dots": files_on_the_default_branch(review_rules=[f"docs/../{RULES_PATH}"]),
    "a missing rules file": files_on_the_default_branch(review_rules=[RULES_PATH, "missing.md"]),
    "a missing file with the project's words": files_on_the_default_branch(review_brief_parts="missing.md"),
    "a blank rules file": files_on_the_default_branch({RULES_PATH: " \n"}),
}


# Running a command


def run_command(cli: Callable[..., int], argv: list[str], capsys: pytest.CaptureFixture[str], **fakes) -> tuple[int, dict]:
    """Run a command's function and return its exit code and the one JSON object on its stdout.

    Checks what the contract promises of every result: an int exit code, output_state, and for an error its reasons and no traceback.
    """
    capsys.readouterr()
    code = cli(argv, **fakes)
    out, err = capsys.readouterr()
    result = json.loads(out)
    assert type(code) is int and isinstance(result, dict) and isinstance(result["output_state"], str)
    assert "Traceback" not in err
    if code == 2:
        assert result["output_state"] == "error" and err.strip()
        assert result["reasons"] and all(isinstance(reason, str) and reason for reason in result["reasons"])
    else:
        assert result["output_state"] != "error"
    if result["output_state"] in ("not_open", "already_reviewed", "head_moved", "too_large"):
        assert result["reasons"] and all(isinstance(reason, str) and reason for reason in result["reasons"])
    return code, result


def assert_reasons_say(result: dict, *promised: str) -> None:
    """The reasons hold the words the contract promises, in any letter case."""
    said = " ".join(result["reasons"]).lower()
    assert all(words.lower() in said for words in promised), said


def assert_bad_argument(cli: Callable[..., int], argv: list[str], capsys: pytest.CaptureFixture[str], **fakes) -> None:
    """A bad argument exits 2, with usage on stderr and nothing on stdout."""
    capsys.readouterr()
    with pytest.raises(SystemExit) as exited:
        cli(argv, **fakes)
    out, err = capsys.readouterr()
    assert exited.value.code == 2 and out == "" and "usage" in err.lower()


def read_run_lines(log: Path) -> list[dict]:
    """The run lines in the log of all kinds of reviews, which stands in a folder beside log."""
    runs = log.parent / "review_results/runs.jsonl"
    return [json.loads(line) for line in runs.read_text().splitlines()] if runs.exists() else []


def assert_run_line(run: dict, head: str, reader: dict, passes: list[dict], quotes: list[str | None]) -> None:
    """The run line of a review of PR NUMBER, which changes x = 0 to x = 1, with these fields of its reader and passes, and a finding for each quote."""
    assert (run["kind"], run["settled_by"], run["other_cost_usd"]) == ("code_review", None, 0) and run["run_id"] and run["at"]
    target = {"type": "pull_request", "id": f"{REPO}#{NUMBER}", "title": "Set x to 1", "version": head, "words": 6}
    assert {name: run["target"][name] for name in target} == target
    (logged,) = run["readers"]
    assert {name: logged[name] for name in reader} == reader
    assert [{name: logged_pass[name] for name in wanted} for logged_pass, wanted in zip(logged["passes"], passes, strict=True)] == passes
    for part in (logged, *logged["passes"]):
        assert re.fullmatch("[0-9a-f]{12}", part["prompt_version"]) and part["seconds"] >= 0
    assert [(found["id"], found["quote"], found["quote_found"]) for found in run["findings"]] == [
        (f"f{i}", quote, quote is not None) for i, quote in enumerate(quotes, 1)
    ]
    assert all((found["found_by"], found["repeats_judged"]) == ([reader["reader"]], True) for found in run["findings"])


# Answers


def finding(severity: str = "minor", file: str = "x.py", line: int | None = 1, summary: str = "The name is unclear.", **more) -> dict:
    """A finding of a kind that needs no evidence, unless more names another kind, evidence_file or evidence_quote."""
    kind = {"kind": "over_engineering", "evidence_file": None, "evidence_quote": None}
    return {"severity": severity, "file": file, "line": line, "summary": summary, **kind, **more}


def as_the_second_run_gets(*findings: dict) -> list[dict]:
    """What the second run is given to check: every field but the severity."""
    return [{name: value for name, value in found.items() if name != "severity"} for found in findings]


def failure(quote: str | None, file: str | None = "x.py", severity: str = "important", summary: str = "It breaks.", kind: str = "failure") -> dict:
    """A finding that counts only if quote stands in file, in the rules or in the PR's description."""
    return finding(severity, summary=summary, kind=kind, evidence_file=file, evidence_quote=quote)


def assert_kept_with_its_evidence(kept: dict, given: dict, place: str) -> None:
    """The finding is as given, except that its summary now ends with the quote and the place where it was found."""
    assert (kept["severity"], kept["file"], kept["line"], kept["kind"]) == (given["severity"], given["file"], given["line"], given["kind"])
    assert kept["summary"].startswith(given["summary"])
    ending = kept["summary"].removeprefix(given["summary"])
    assert given["evidence_quote"] in ending and place in ending, ending
    assert given["evidence_file"] in place or given["evidence_file"] not in ending


def answer(state: str = "approve", *findings: dict, summary: str = "Sets x to 1.") -> dict:
    return {"output_state": state, "summary": summary, "findings": list(findings)}


# Where an answer may stand in a text: result, response and codex's file.
USABLE_TEXTS = {
    "alone": "{}",
    "json block": "```json\n{}\n```",
    "text around a block": "Here is my answer.\n\n```json\n{}\n```\n\nThat is all.",
}
# GitHub


def tarball(files: dict[str, str | bytes], links: dict[str, str] | None = None) -> bytes:
    """A .tar.gz with one top folder, as GitHub makes it."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, content in files.items():
            data = content.encode() if isinstance(content, str) else content
            info = tarfile.TarInfo(f"nedsnodes-NN-aaaaaaa/{name}")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(f"nedsnodes-NN-aaaaaaa/{name}")
            info.type, info.linkname = tarfile.SYMTYPE, target
            archive.addfile(info)
    return buffer.getvalue()


DESCRIPTION = "Sets x to 1.\n\nPages: none, because no page names x."  # with the line that a first review needs


# The short way, a trial in which a small, exact change of NN merges with claude's approval alone

SHORT_WAY_REQUEST = 'Short way: "Set x to 1 in x.py."'


def short_way_pr(request: str | None = SHORT_WAY_REQUEST, label: str = "short_way") -> dict:
    """The fields of a FakeGitHub whose pull request asks for the short way, with a mark around the line that quotes the request."""
    return {"labels": (label,), "body": DESCRIPTION if request is None else f"{DESCRIPTION}\n\n- **{request}**"}


NN_WORDS_PATH = "src/nn/design_to_main/code_review/NN_review_brief_parts__messages.md"


def files_with_nns_words() -> dict[str, str]:
    """The settings of a project that has NN's own words for the reviewers' prompts."""
    words = (Path(__file__).parents[1] / Path(NN_WORDS_PATH).name).read_text()
    return files_on_the_default_branch(review_brief_parts=NN_WORDS_PATH) | {NN_WORDS_PATH: words}


def read_short_way_words(section: str) -> str:
    """What this section of NN's own words tells a reviewer."""
    words = re.search(rf"^## {section}\n(.*?)(?=^## |\Z)", files_with_nns_words()[NN_WORDS_PATH], re.MULTILINE | re.DOTALL)[1].strip()
    assert len(words) > 100
    return words


@dataclass
class FakeGitHub:
    """One pull request on GitHub. Call it as a gh: arguments without the word gh, stdout as bytes."""

    login: str = "nn-codex"
    user_type: str = "User"
    number: int = NUMBER
    head: str = HEAD
    base: str = "main"
    default_branch: str = "main"
    default_files: dict[str, str] = field(default_factory=files_on_the_default_branch)
    private: bool = False
    branch: str = "some_agent/a-task"
    opened_by: str = "nn-claude"
    state: str = "open"
    merged: bool = False  # a merged PR has state closed too
    mergeable: bool | None = True  # None while GitHub works it out
    draft: bool = False
    title: str = "Set x to 1"
    body: str | None = DESCRIPTION
    diff: bytes = SMALL_DIFF
    files: list[dict] = field(default_factory=lambda: [{"filename": "x.py", "additions": 1, "deletions": 1}])
    tree: dict[str, str | bytes] = field(default_factory=lambda: {"x.py": "x = 1\n", "docs/a.md": "A.\n"})
    links: dict[str, str] = field(default_factory=dict)
    reviews: list[dict] = field(default_factory=list)
    changes_since: dict[str, tuple[str, list[tuple[int, int]], bytes]] = field(default_factory=dict)  # by earlier commit: status, lines per file, diff
    page_size: int = 30
    refuse: str | None = None  # a word: every call that has it in an argument fails
    post_problem: str | None = None  # "refused", or "saved" when GitHub saves the review and then fails
    calls: list[list[str]] = field(default_factory=list)
    posts: list[dict[str, str]] = field(default_factory=list)
    labels: tuple[str, ...] = ()
    trial: list[dict] = field(default_factory=list)  # the pull requests of the short way's trial, as GitHub's GraphQL gives them

    def __call__(self, args: list[str]) -> bytes:
        self.calls.append(list(args))
        if self.refuse and any(self.refuse in arg for arg in args):
            raise PullRequestReviewError("gh failed: HTTP 502")
        if args[:2] == ["api", "user"]:
            return f"{self.login}\n".encode()
        if args[:2] == ["api", "graphql"]:
            return json.dumps({"data": {"repository": {"pullRequests": {"pageInfo": {"hasNextPage": False}, "nodes": self.trial}}}}).encode()
        path = next(arg for arg in args if arg.startswith("repos/")).split("?")[0]
        if "POST" in args:
            return self.save_review(path, args)
        if contents := re.fullmatch(r"repos/[^/]+/[^/]+/contents/(.+)", path):
            return self.read_file(posixpath.normpath(unquote(contents[1])), args)
        if re.fullmatch(rf"repos/[^/]+/[^/]+/tarball/{self.head}", path):
            return tarball(self.tree, self.links)
        compared = re.fullmatch(rf"repos/[^/]+/[^/]+/compare/([0-9a-f]{{40}})\.\.\.{self.head}", path)
        if compared and (compared[1] in self.changes_since or compared[1] == self.head):
            status, files, diff = self.changes_since.get(compared[1], ("identical", [], b""))
            if any("application/vnd.github.diff" in arg for arg in args):
                return diff
            changed = [{"filename": f"{i}.py", "additions": added, "deletions": removed} for i, (added, removed) in enumerate(files)]
            return json.dumps({"status": status, "files": changed}).encode()
        rest = re.fullmatch(rf"repos/[^/]+/[^/]+/pulls/{self.number}(/reviews|/files)?", path)
        if not rest:
            raise PullRequestReviewError("gh failed: HTTP 404: Not Found")
        if rest[1]:
            assert "--paginate" in args and "--slurp" in args
            items = self.reviews if rest[1] == "/reviews" else [{"status": "modified"} | file for file in self.files]
            return json.dumps([items[i : i + self.page_size] for i in range(0, len(items), self.page_size)] or [[]]).encode()
        if any("application/vnd.github.diff" in arg for arg in args):
            return self.diff
        pr = {"number": self.number, "state": self.state, "draft": self.draft, "title": self.title, "body": self.body}
        pr["mergeable"] = self.mergeable
        pr |= {"merged": self.merged, "merged_at": "2026-12-20T11:00:00Z" if self.merged else None}
        pr["user"] = {"login": self.opened_by, "type": "User"}
        pr |= {"changed_files": len(self.files)} | {name: sum(file[name] for file in self.files) for name in ("additions", "deletions")}
        pr["labels"] = [{"name": name} for name in self.labels]
        base = {"ref": self.base, "sha": BASE_SHA, "repo": {"default_branch": self.default_branch, "private": self.private}}
        return json.dumps(pr | {"head": {"sha": self.head, "ref": self.branch}, "base": base}).encode()

    def read_file(self, name: str, args: list[str]) -> bytes:
        """A file as GitHub's contents API gives it, only from the default branch, the head or the base's commit, and only if the address is encoded."""
        address = next(arg for arg in args if arg.startswith("repos/"))
        assert re.fullmatch(r"[\w./%~=?-]+", address) and any("application/vnd.github.raw+json" in arg for arg in args), args
        ref = parse_qs(urlsplit(address).query).get("ref", [self.default_branch])
        files = {self.default_branch: self.default_files, self.head: self.tree, BASE_SHA: self.tree}.get(ref[0], {})
        if name not in files:
            raise PullRequestReviewError("gh failed: HTTP 404: Not Found")
        text = files[name]
        return text.encode() if isinstance(text, str) else text

    def save_review(self, path: str, args: list[str]) -> bytes:
        assert re.fullmatch(rf"repos/[^/]+/[^/]+/pulls/{self.number}/reviews", path)
        post = dict(args[i + 1].split("=", 1) for i, arg in enumerate(args) if arg == "-f")
        self.posts.append(post)
        if self.post_problem != "refused":
            state = {"APPROVE": "APPROVED", "REQUEST_CHANGES": "CHANGES_REQUESTED", "COMMENT": "COMMENTED"}[post["event"]]
            review = github_review(self.login, self.user_type, state, post["body"], f"2026-12-20T10:{len(self.posts):02}:00Z")
            self.reviews.append(review | {"html_url": REVIEW_URL})
        if self.post_problem:
            raise PullRequestReviewError("gh failed: HTTP 502")
        return json.dumps({"html_url": REVIEW_URL}).encode()

    def assert_only_read(self) -> None:
        for call in self.calls:
            if call[:2] == ["api", "graphql"]:  # a query reads, and a mutation writes
                assert any(arg.startswith("query=query(") for arg in call) and "mutation" not in " ".join(call), call
            else:
                assert not {"POST", "PUT", "PATCH", "DELETE", "-f", "-F", "--input"} & set(call), call


def github_review(login: str, user_type: str, state: str, body: str, submitted_at: str = "2026-12-11T10:00:00Z") -> dict:
    return {"user": {"login": login, "type": user_type}, "state": state, "body": body, "submitted_at": submitted_at}


# The reviewers: codex (family gpt) and agy (family gemini), as review_pull_request runs them


@dataclass
class Raw:
    """What a reviewer returns as text: codex's answer file, claude's result, or the whole stdout of agy.

    No text: codex writes no file. No exit code: codex or agy ran out of time.
    """

    text: str | None
    exit_code: int | None = 0


@dataclass
class ReviewerCall:
    family: str
    argv: list[str]
    request: str  # everything the reviewer is given to read, apart from the PR's files
    env: dict[str, str]
    cwd: Path
    timeout_s: float
    files: set[str]  # the files in the folder it starts in, and below


def values_after(argv: list[str], option: str, count: int = 1) -> list:
    """The value or values after each use of option."""
    found = [argv[i + 1 : i + 1 + count] for i, arg in enumerate(argv) if arg == option]
    return [value[0] for value in found] if count == 1 else found


def find_reviewer(argv: list[str]) -> tuple[str, int]:
    """The family that argv runs, and where its own command starts: after bwrap's arguments, if it runs in bwrap.

    bwrap's arguments can name a reviewer's program too, so the argument that follows it counts as well.
    """
    commands = {("codex", "exec"): "gpt", ("agy", "-p"): "gemini", ("claude", "-p"): "claude"}
    return next((commands[command], i) for i, (arg, following) in enumerate(pairwise(argv)) if (command := (Path(arg).name, following)) in commands)


class FakeReviewers:
    """The runner of review_pull_request. Each family gets one answer for every run, or a list with one for each run.

    An answer is an answer object or Raw. during(call) runs while the reviewer does.
    """

    def __init__(self, *, during: Callable[[ReviewerCall], None] | None = None, **answers) -> None:
        self.answers = {family: list(given) if isinstance(given, list) else given for family, given in answers.items()}
        self.during, self.calls, self.lock = during, [], threading.Lock()

    def __call__(self, argv, stdin_text, env, cwd, timeout_s):
        family, _ = find_reviewer(argv)
        beside = [path.read_text() for path in Path(cwd).iterdir() if path.is_file()] if family == "gemini" else []
        files = {str(path.relative_to(cwd)) for path in Path(cwd).rglob("*") if path.is_file()}
        call = ReviewerCall(family, list(argv), "\n".join([stdin_text or "", *argv, *beside]), dict(env), Path(cwd), timeout_s, files)
        with self.lock:
            self.calls.append(call)
            given = self.answers.get(family, answer())
            if isinstance(given, list):
                given = given.pop(0)
        if self.during:
            self.during(call)
        if family == "gpt":
            raw = given if isinstance(given, Raw) else Raw(json.dumps(given))
            if raw.text is not None:
                Path(argv[argv.index("-o") + 1]).write_text(raw.text)
            turn = json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 7}})
            return raw.exit_code, f'{{"type": "turn.started"}}\n{turn}\n{turn}\n', ""
        if isinstance(given, Raw):
            return given.exit_code, given.text or "", ""
        return 0, "Starting.\n" + json.dumps({"structured_output": given, "usage": {"total_tokens": 9}}) + "\n", ""


def codex_login_copy(call: ReviewerCall) -> Path:
    """The auth.json codex works on: bwrap's one --bind is for codex's login folder."""
    return Path(call.argv[call.argv.index("--bind") + 1]) / "auth.json"


CODEX_VERSION = "codex-cli 0.200.0"


def read_fake_codex_version() -> str:
    """In place of read_codex_version, which starts the real codex."""
    return CODEX_VERSION


def make_codex_environ(tmp_path: Path) -> dict[str, str]:
    """An environment with a codex login, and with every GitHub token that no reviewer may get."""
    home = tmp_path / "codex-home"
    home.mkdir()
    (home / "auth.json").write_text('{"tokens": "first"}')
    return {"CODEX_HOME": str(home), "HOME": str(tmp_path / "home"), "PATH": "/usr/bin:/bin"} | dict.fromkeys(GITHUB_TOKEN_NAMES, "a-github-token")


# Checks shared by the commands that review


def assert_stands_in_a_block(request: str, text: str) -> None:
    """text is in request, between two lines of backticks longer than any run of backticks in it."""
    longest = max((len(run) for run in re.findall("`+", text)), default=0)
    blocks = re.finditer(r"^(`{3,})[^`\n]*\n" + re.escape(text) + r"\n\1$", request, re.MULTILINE)
    assert any(len(block[1]) > longest for block in blocks), request[:3000]


def git(folder: Path, *args: str) -> str:
    """Run the real git in folder, with an identity of its own and none of the user's settings."""
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
    return subprocess.run(["git", "-C", str(folder), *identity, *args], check=True, capture_output=True, text=True).stdout.strip()


def assert_posted_review_holds(body: str, verdict: str, summary: str, findings: list[dict]) -> None:
    """The review names the verdict, the summary and every finding, with the blocking ones first and the minor ones last."""
    body = "\n".join(body.splitlines()[:-1])  # without the marker, which names the verdict too
    assert summary in body and verdict in body.lower().replace(" ", "_").replace("changes_requested", "request_changes")
    assert "None" not in body  # a finding without a line names none
    places = []
    for wanted in sorted(findings, key=lambda f: ["blocking", "important", "minor"].index(f["severity"])):
        assert wanted["file"] in body and wanted["summary"] in body and (wanted["line"] is None or f"{wanted['line']}" in body)
        places.append(body.index(wanted["summary"]))
    assert places == sorted(places)


def markdown_outside_code(body: str) -> str:
    """The body without its fenced code blocks and inline code, where Markdown has no effect."""
    kept, fence = [], None
    for line in body.splitlines():
        mark = re.match(r" {0,3}(`{3,}|~{3,})(.*)$", line)
        if fence is None and mark and not (mark[1][0] == "`" and "`" in mark[2]):
            fence = mark[1]
        elif fence is None:
            kept.append(line)
        elif mark and mark[1][0] == fence[0] and len(mark[1]) >= len(fence) and not mark[2].strip():
            fence = None
    paragraphs = re.split(r"\n\s*\n", "\n".join(kept))  # inline code can't go on past a blank line
    return "\n\n".join(re.sub(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", "", paragraph, flags=re.DOTALL) for paragraph in paragraphs)


# A real NN checkout, which holds the review tool's setup, for the check that the code is main's


def make_nn_checkout(tmp_path: Path, setup: dict | None = None) -> Path:
    """A clone, on main, of a repository that holds a few files of NN. Its origin is beside it."""
    source = tmp_path / "nn-origin"
    setup = {"kind": "code-review", "model": "some-model", "tools": ["Read", "Grep", "Glob"], **(setup or {})}
    (source / SETUP_PATH).parent.mkdir(parents=True)
    (source / SETUP_PATH).write_text(json.dumps(setup))
    (source / "src/nn/code.py").write_text("x = 1\n")
    (source / "README.md").write_text("NN\n")
    (source / ".gitignore").write_text("*.log\n")
    git(source, "init", "--quiet", "--initial-branch=main")
    git(source, "add", "--all")
    git(source, "commit", "--quiet", "--message=First")
    git(tmp_path, "clone", "--quiet", str(source), "nn-checkout")
    return tmp_path / "nn-checkout"


def _edit(checkout: Path, name: str = "src/nn/code.py", content: str = "x = 2\n") -> None:
    (checkout / name).write_text(content)


def _commit(checkout: Path) -> None:
    _edit(checkout)
    git(checkout, "commit", "--quiet", "--all", "--message=Local")


def _update_origin(checkout: Path) -> None:
    origin = checkout.parent / "nn-origin"
    _edit(origin)
    git(origin, "commit", "--quiet", "--all", "--message=Newer")


# How a checkout has differed from origin/main under src/nn, and how it can differ without that mattering.
CODE_THAT_IS_NOT_MAINS: dict[str, Callable[[Path], None]] = {
    "edited": _edit,
    "committed locally": _commit,
    "out of date": _update_origin,
}
CODE_THAT_IS_MAINS: dict[str, Callable[[Path], None]] = {
    "clean": lambda checkout: None,
    "ignored file": lambda checkout: _edit(checkout, "src/nn/run.log"),
    "edited outside src/nn": lambda checkout: _edit(checkout, "README.md"),
    "untracked outside src/nn": lambda checkout: _edit(checkout, "notes.md"),
}
