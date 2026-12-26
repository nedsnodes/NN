"""Helpers shared by the tests of the code review commands: fakes for GitHub and the reviewers, built from the contract's section 6."""

from __future__ import annotations

import importlib.util
import io
import json
import re
import subprocess
import sys
import tarfile
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

import pytest

from nn.design_to_main.code_review.pull_request_review.pull_request_review import PullRequestReviewError

REPO = "nedsnodes/NN"
NUMBER = 7
HEAD = "a" * 40
OTHER_SHA = "b" * 40
DIFF_LIMIT_BYTES = 200_000
SMALL_DIFF = b"diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-x = 0\n+x = 1\n"
SETUP_PATH = "src/nn/design_to_main/code_review/code_review__mini_agent_setup.json"
RULES_PATH = "src/nn/rules.md"
RULES = "Rule of this test: every name says what it holds.\n"
GITHUB_TOKEN_NAMES = ["GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"]
TIMEOUT = "timeout"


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


def load_a_module_from(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Python has loaded a module from folder, a new one, until the test ends."""
    folder.mkdir()
    file = folder / "planted_module_of_this_test.py"
    file.write_text("")
    spec = importlib.util.spec_from_file_location(file.stem, file)
    monkeypatch.setitem(sys.modules, file.stem, importlib.util.module_from_spec(spec))


def assert_bad_argument(cli: Callable[..., int], argv: list[str], capsys: pytest.CaptureFixture[str], **fakes) -> None:
    """A bad argument exits 2, with usage on stderr and nothing on stdout."""
    capsys.readouterr()
    with pytest.raises(SystemExit) as exited:
        cli(argv, **fakes)
    out, err = capsys.readouterr()
    assert exited.value.code == 2 and out == "" and "usage" in err.lower()


# Answers


def finding(severity: str = "minor", file: str = "x.py", line: int | None = 1, summary: str = "The name is unclear.") -> dict:
    return {"severity": severity, "file": file, "line": line, "summary": summary}


def answer(state: str = "approve", *findings: dict, summary: str = "Sets x to 1.") -> dict:
    return {"output_state": state, "summary": summary, "findings": list(findings)}


def finding_without_line(**fields) -> dict:
    """A finding that leaves line out, which counts as one whose line is null."""
    return {key: value for key, value in finding(**fields).items() if key != "line"}


UNUSABLE_ANSWERS = {
    "unknown output_state": {**answer(), "output_state": "maybe"},
    "no output_state": {"summary": "Fine.", "findings": []},
    "blank summary": answer(summary=" \n"),
    "summary is not text": {**answer(), "summary": 3},
    "no summary": {"output_state": "approve", "findings": []},
    "no findings": {"output_state": "approve", "summary": "Fine."},
    "findings is not a list": {**answer(), "findings": {}},
    "finding is not an object": {**answer(), "findings": ["x.py is wrong"]},
    "unknown severity": answer("approve", finding("huge")),
    "absolute file": answer("approve", finding(file="/etc/passwd")),
    "file with ..": answer("approve", finding(file="src/../../x.py")),
    "blank finding": answer("approve", finding(summary=" ")),
    "line 0": answer("approve", finding(line=0)),
    "negative line": answer("approve", finding(line=-1)),
    "line is text": answer("approve", finding(line="1")),
    "line is a fraction": answer("approve", finding(line=1.5)),
    "line is true": answer("approve", finding(line=True)),
    "answer is a list": [answer()],
}

# Where an answer may stand in a text: result, response and codex's file.
USABLE_TEXTS = {
    "alone": "{}",
    "json block": "```json\n{}\n```",
    "plain block": "```\n{}\n```",
    "text around a block": "Here is my answer.\n\n```json\n{}\n```\n\nThat is all.",
    "several blocks": '```json\n{{"output_state": "request_changes", "summary": "Draft.", "findings": []}}\n```\nBetter:\n```json\n{}\n```\n```json\n{{"x": 1}}\n```',
}
UNUSABLE_TEXTS = {"text before": "My answer: {}", "text after": "{}\nThat is all.", "nothing": "", "words": "I approve."}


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


@dataclass
class FakeGitHub:
    """One pull request on GitHub. Call it as a gh: arguments without the word gh, stdout as bytes."""

    login: str = "nn-codex"
    user_type: str = "User"
    head: str = HEAD
    base: str = "main"
    branch: str = "some_agent/a-task"
    state: str = "open"
    draft: bool = False
    title: str = "Set x to 1"
    body: str | None = "Sets x to 1."
    diff: bytes = SMALL_DIFF
    files: list[dict] = field(default_factory=lambda: [{"filename": "x.py", "additions": 1, "deletions": 1}])
    tree: dict[str, str | bytes] = field(default_factory=lambda: {"x.py": "x = 1\n", "docs/a.md": "A.\n"})
    links: dict[str, str] = field(default_factory=dict)
    reviews: list[dict] = field(default_factory=list)
    page_size: int = 30
    refuse: str | None = None  # a word: every call that has it in an argument fails
    post_problem: str | None = None  # "refused", or "saved" when GitHub saves the review and then fails
    calls: list[list[str]] = field(default_factory=list)
    posts: list[dict[str, str]] = field(default_factory=list)

    def __call__(self, args: list[str]) -> bytes:
        self.calls.append(list(args))
        if self.refuse and any(self.refuse in arg for arg in args):
            raise PullRequestReviewError("gh failed: HTTP 502")
        if args[:2] == ["api", "user"]:
            return f"{self.login}\n".encode()
        path = next(arg for arg in args if arg.startswith("repos/")).split("?")[0]
        if "POST" in args:
            return self.save_review(path, args)
        if re.fullmatch(rf"repos/[^/]+/[^/]+/tarball/{self.head}", path):
            return tarball(self.tree, self.links)
        rest = re.fullmatch(rf"repos/[^/]+/[^/]+/pulls/{NUMBER}(/reviews|/files)?", path)
        if not rest:
            raise PullRequestReviewError("gh failed: HTTP 404: Not Found")
        if rest[1]:
            assert "--paginate" in args and "--slurp" in args
            items = self.reviews if rest[1] == "/reviews" else self.files
            return json.dumps([items[i : i + self.page_size] for i in range(0, len(items), self.page_size)] or [[]]).encode()
        if any("application/vnd.github.diff" in arg for arg in args):
            return self.diff
        pr = {"number": NUMBER, "state": self.state, "draft": self.draft, "title": self.title, "body": self.body}
        pr |= {"changed_files": len(self.files), "additions": 1, "deletions": 1}
        return json.dumps(pr | {"head": {"sha": self.head, "ref": self.branch}, "base": {"ref": self.base}}).encode()

    def save_review(self, path: str, args: list[str]) -> bytes:
        assert re.fullmatch(rf"repos/[^/]+/[^/]+/pulls/{NUMBER}/reviews", path)
        post = dict(args[i + 1].split("=", 1) for i, arg in enumerate(args) if arg == "-f")
        self.posts.append(post)
        if self.post_problem != "refused":
            state = {"APPROVE": "APPROVED", "REQUEST_CHANGES": "CHANGES_REQUESTED", "COMMENT": "COMMENTED"}[post["event"]]
            self.reviews.append(github_review(self.login, self.user_type, state, post["body"], "2026-12-20T10:00:00Z"))
        if self.post_problem:
            raise PullRequestReviewError("gh failed: HTTP 502")
        return json.dumps({"html_url": "https://github.com/nedsnodes/NN/pull/7#pullrequestreview-1"}).encode()

    def assert_only_read(self) -> None:
        for call in self.calls:
            assert not {"POST", "PUT", "PATCH", "DELETE", "-f", "-F", "--input"} & set(call), call


def github_review(login: str, user_type: str, state: str, body: str, submitted_at: str = "2026-12-11T10:00:00Z") -> dict:
    return {"user": {"login": login, "type": user_type}, "state": state, "body": body, "submitted_at": submitted_at}


# The reviewers: claude, codex (family gpt) and agy (family gemini), as pull_request_review runs them


@dataclass
class Raw:
    """What a reviewer returns as text: codex's answer file, or the whole stdout of claude or agy. None: codex writes no file."""

    text: str | None
    exit_code: int = 0


@dataclass
class ReviewerCall:
    family: str
    argv: list[str]
    request: str  # everything the reviewer is given to read, apart from the PR's files
    env: dict[str, str]
    cwd: Path
    timeout_s: float
    files: set[str]  # the files in the folder it starts in, and below


def find_reviewer(argv: list[str]) -> tuple[str, int]:
    """The family that argv runs, and where its own command starts: after bwrap's arguments, if it runs in bwrap.

    bwrap's arguments can name a reviewer's program too, so the argument that follows it counts as well.
    """
    if Path(argv[0]).name == "claude":
        return "claude", 0
    commands = {("codex", "exec"): "gpt", ("agy", "-p"): "gemini"}
    return next((commands[command], i) for i, (arg, following) in enumerate(pairwise(argv)) if (command := (Path(arg).name, following)) in commands)


class FakeReviewers:
    """The runner of pull_request_review. Each family gets one answer for every run, or a list with one for each run.

    An answer is an answer object, Raw, TIMEOUT or an exception to raise. during(call) runs while the reviewer does.
    """

    def __init__(self, *, during: Callable[[ReviewerCall], None] | None = None, **answers) -> None:
        self.answers = {family: list(given) if isinstance(given, list) else given for family, given in answers.items()}
        self.during, self.calls, self.lock = during, [], threading.Lock()

    def of(self, family: str) -> list[ReviewerCall]:
        return [call for call in self.calls if call.family == family]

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
        if isinstance(given, Exception):
            raise given
        if given == TIMEOUT:
            return None, "", ""
        if family == "gpt":
            raw = given if isinstance(given, Raw) else Raw(json.dumps(given))
            if raw.text is not None:
                Path(argv[argv.index("-o") + 1]).write_text(raw.text)
            turn = json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 7}})
            return raw.exit_code, f'{{"type": "turn.started"}}\n{turn}\n{turn}\n', ""
        if isinstance(given, Raw):
            return given.exit_code, given.text or "", ""
        extra = {"total_cost_usd": 0.5, "usage": {"input_tokens": 3}} if family == "claude" else {"usage": {"total_tokens": 9}}
        return 0, "Starting.\n" + json.dumps({"structured_output": given, **extra}) + "\n", ""


def codex_login_copy(call: ReviewerCall) -> Path:
    """The auth.json codex works on: bwrap's one --bind is for codex's login folder."""
    return Path(call.argv[call.argv.index("--bind") + 1]) / "auth.json"


def make_codex_environ(tmp_path: Path) -> dict[str, str]:
    """An environment with a codex login, and with every GitHub token that no reviewer may get."""
    home = tmp_path / "codex-home"
    home.mkdir()
    (home / "auth.json").write_text('{"tokens": "first"}')
    return {"CODEX_HOME": str(home), "HOME": str(tmp_path / "home"), "PATH": "/usr/bin:/bin"} | dict.fromkeys(GITHUB_TOKEN_NAMES, "a-github-token")


# The NN checkout that holds the reviewers' rules


def write_nn_files(folder: Path, setup: dict | None = None) -> Path:
    """Put the setup file and the rules it names into folder."""
    setup = {"kind": "code-review", "model": "some-model", "files": [RULES_PATH], "tools": ["Read", "Grep", "Glob"], **(setup or {})}
    for name, text in {SETUP_PATH: json.dumps(setup), RULES_PATH: RULES}.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text)
    return folder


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


# A real NN checkout, for the check that the code is main's


def make_nn_checkout(tmp_path: Path, setup: dict | None = None) -> Path:
    """A clone, on main, of a repository that holds a few files of NN. Its origin is beside it."""
    source = write_nn_files(tmp_path / "nn-origin", setup)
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


def _stage(checkout: Path) -> None:
    _edit(checkout)
    git(checkout, "add", "--all")


def _commit(checkout: Path) -> None:
    _stage(checkout)
    git(checkout, "commit", "--quiet", "--message=Local")


def _update_origin(checkout: Path) -> None:
    origin = checkout.parent / "nn-origin"
    _edit(origin)
    git(origin, "commit", "--quiet", "--all", "--message=Newer")


# How a checkout can differ from origin/main under src/nn, and how it can differ without that mattering.
CODE_THAT_IS_NOT_MAINS: dict[str, Callable[[Path], None]] = {
    "edited": _edit,
    "staged": _stage,
    "committed locally": _commit,
    "deleted": lambda checkout: (checkout / "src/nn/code.py").unlink(),
    "out of date": _update_origin,
    "untracked file": lambda checkout: _edit(checkout, "src/nn/new.py"),
}
CODE_THAT_IS_MAINS: dict[str, Callable[[Path], None]] = {
    "clean": lambda checkout: None,
    "ignored file": lambda checkout: _edit(checkout, "src/nn/run.log"),
    "edited outside src/nn": lambda checkout: _edit(checkout, "README.md"),
    "untracked outside src/nn": lambda checkout: _edit(checkout, "notes.md"),
}
