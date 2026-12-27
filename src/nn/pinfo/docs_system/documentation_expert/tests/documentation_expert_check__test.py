"""Tests of documentation_expert_check against sections 8 and 11 of docs_system__contract.

git runs for real on a test repo. claude, nn-gdocs and the program that sends messages are fakes, so nothing reaches a model, Google or an agent.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.pinfo.docs_system.documentation_expert import documentation_expert_ask, documentation_expert_check, documentation_expert_refresh
from nn.pinfo.docs_system.documentation_expert.documentation_expert_shared import DocumentationExpertPaths

MANIFEST = "src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json"
RULES = "# Tool rules\n\nNo tool uses a **code above** 2. Read the [exit codes](https://example.com/codes) first.\n"
GUIDE = "# Guide\n\nA tool may use code 3 for a warning.\n\n| Tool | Limit |\n| --- | --- |\n| A | The longest cell of all is here |\n"
FILES = {
    ".agents/skills/merge/SKILL.md": "# Merge skill\n",
    "AGENTS.md": "# Agents\n\nStart every task here.\n",
    "README.md": "# Readme\n",
    "pages/rules.md": RULES,
    "pages/guide.md": GUIDE,
    "pages/old.md": "# Old\n\nThis page goes soon.\n",
}
DOC_IDS = {"pages/rules.md": "DOC_RULES", "pages/guide.md": "DOC_GUIDE"}  # the others have no Google Doc
HEADER = "Parent: [NN](https://example.com/nn) · Owner: {owner} · Status: #raw\n\n---\n\n"
AGENTS = ["prose_info_manager", "tools_manager", "code_manager"]
CLOCK = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
QUOTE, OTHER_QUOTE = "No tool uses a code above 2", "A tool may use code 3 for a warning."
LINKED = "Read the [exit codes](https://example.com/codes) first"  # as the file has it
COMPACTED = json.dumps({"type": "system", "subtype": "compact_boundary"})


class DiedError(BaseException):
    """The process is killed: nothing in the command can catch this and tidy up."""


def finding(quote: str = QUOTE, doc: str = "pages/rules.md", **more: Any) -> dict[str, Any]:
    other = {"other_doc": "pages/guide.md", "other_quote": OTHER_QUOTE}
    if doc == "pages/guide.md":
        other = {"other_doc": "pages/rules.md", "other_quote": QUOTE}
    return {"doc": doc, "quote": quote, **other, "problem": "They give different codes.", "fix": "Allow code 3 in both.", "broken_now": False, **more}


def live(markdown: str) -> str:
    """The text that nn-gdocs reads from the Google Doc of a page: without Markdown marks or list numbers, but with | cells |, \\| in a cell and links as [text](address)."""
    text = re.sub(r"^(#+ |- |\d+\. |\| --- .*\n)", "", markdown.replace("**", ""), flags=re.MULTILINE)
    text = re.sub(r"(?<![\w*\\])\*([^*\n]+)\*(?![\w*])", r"\1", text)
    return re.sub(r"\\([_*])", r"\1", text)


def visible(text: str) -> str:
    """The words that nn-gdocs can attach a comment to: links only by their text, suggested words like any others, and a break where a suggestion deletes something."""
    text = re.sub(r"\[-SUGGESTED_DEL:[^\]]*\]", "\0", re.sub(r"\[\+SUGGESTED_INS:([^\]]*)\]", r"\1", text))
    return re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text).replace("\\|", "|")


class World:
    """A clone of NN, a warm expert, its Google Docs, and claude's transcripts. run stands in for subprocess.run."""

    capsys: pytest.CaptureFixture[str]

    def __init__(self, folder: Path) -> None:
        self.folder, self.repo, self.home, self.projects = folder, folder / "NN", folder / "expert.home", folder / "projects"
        self.paths = DocumentationExpertPaths(home=self.home, repo=self.repo, claude_projects=self.projects)
        self.now = CLOCK
        self.answer: Any = "[]"
        self.answer_kind = "answered"
        self.sessions = 0
        self.asked: list[dict[str, Any]] = []  # each call to claude: command, prompt, timeout
        self.log: list[str] = []  # the programs called, in order
        self.gdocs: list[list[str]] = []
        self.posted: list[tuple[str, str, str]] = []  # doc, quote and text of each comment call
        self.messages: list[tuple[str, str]] = []
        self.claude_fails: str | None = None  # "exit" or "compacted"
        self.during_claude: Callable[[], None] | None = None
        self.comment_exit, self.lands = 0, True  # what nn-gdocs says about a comment, and whether it is in the doc after it
        self.message_exit, self.message_error = 0, "it is out of paper"
        self.unreadable: Callable[[str], bool] = lambda doc_id: False
        self.dies: str | None = None  # "before" or "after" a comment is added
        self.docs = {DOC_IDS[path]: self.doc(path, HEADER.format(owner="tools_manager") + FILES[path]) for path in DOC_IDS}

    # The repo and the expert

    def build_repo(self) -> None:
        subprocess.run(["git", "init", "-q", "--template=", "-b", "main", str(self.repo)], check=True)
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "test")
        self.commit(FILES)

    def git(self, *arguments: str) -> str:
        return subprocess.run(["git", "-C", str(self.repo), *arguments], check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files: dict[str, str | None], **manifest: Any) -> str:
        """Commits files (None deletes one) and a manifest of the pages in pages/, as the new origin/main."""
        for path, text in files.items():
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / path).unlink() if text is None else (self.repo / path).write_text(text, encoding="utf-8")
        listed = {str(path.relative_to(self.repo)): {"applied_suggestion_ids": []} for path in sorted((self.repo / "pages").glob("*.md"))}
        (self.repo / MANIFEST).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / MANIFEST).write_text(json.dumps({"files": listed, **manifest}))
        self.git("add", "-A")
        self.git("commit", "-qm", "x")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        return self.git("rev-parse", "HEAD")

    def refresh(self) -> None:
        fails, self.claude_fails = self.claude_fails, None  # only a check fails, not the refresh before it
        arguments: list[str] = ["--no-fetch"]
        assert documentation_expert_refresh.main(arguments, paths=self.paths, run=self.run, environment={}, clock=self.now.timestamp) == 0
        self.claude_fails = fails
        self.capsys.readouterr()
        self.asked.clear()
        self.log.clear()

    def change(self, files: dict[str, str | None] | None = None) -> str:
        """Commits a change and lets the expert read it."""
        commit = self.commit(files or {"README.md": f"# Readme\n\nA new line, number {len(self.git('log', '--format=%h').split())}.\n"})
        self.refresh()
        return commit

    @property
    def transcripts(self) -> Path:
        return self.projects / re.sub(r"[^A-Za-z0-9]", "-", str(self.home))

    # The fakes

    def run(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[Any]:
        words = [str(word) for word in command]
        text = bool(options.get("text") or options.get("encoding") or options.get("universal_newlines"))
        given = options.get("input") or ""
        given = given.decode() if isinstance(given, bytes) else given
        if words[0] == "git":
            assert "fetch" not in words  # refresh is told not to, and the check must never do it
            return subprocess.run(command, check=options.pop("check", False), **options)
        if words[0] == "claude":
            self.log.append("claude")
            code, out = self.claude(words, given, options)
        elif "nn.agent_systems.named_agents.send_named_agent_message" in words:
            self.log.append("message")
            assert words[words.index("--from") + 1] == "documentation_expert_check"
            if self.dies == "before":
                raise DiedError
            self.messages.append((words[words.index("--to") + 1], given))
            if self.dies == "after":
                raise DiedError
            code, out = self.message_exit, ""
        else:
            assert words[0] == str(self.folder / "nn-gdocs"), words
            code, out = self.nn_gdocs(words[1:])
        error = "" if code == 0 else self.message_error
        return subprocess.CompletedProcess(command, code, out if text else out.encode(), error if text else error.encode())

    def claude(self, command: list[str], prompt: str, options: dict[str, Any]) -> tuple[int, str]:
        copied = "--resume" in command
        self.asked.append({"command": command, "prompt": prompt, "timeout": options.get("timeout"), "environment": options.get("env") or {}})
        if copied and self.during_claude:
            during, self.during_claude = self.during_claude, None
            during()
        if copied and self.claude_fails == "exit":
            return 1, ""
        self.sessions += 1
        session = f"session-{self.sessions}"
        lines = (self.transcripts / f"{command[command.index('--resume') + 1]}.jsonl").read_text().splitlines() if copied else []
        usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 100_000, "cache_creation_input_tokens": 1000}
        lines.append(json.dumps({"type": "assistant", "message": {"id": f"message-{session}", "model": "claude-opus-5-6", "usage": usage}}))
        if copied and self.claude_fails == "compacted":
            lines.append(COMPACTED)
        self.transcripts.mkdir(parents=True, exist_ok=True)
        (self.transcripts / f"{session}.jsonl").write_text("\n".join(lines) + "\n")
        kind = {"kind": self.answer_kind, "answer": self.answer if isinstance(self.answer, str) else json.dumps(self.answer), "citations": []}
        return 0, json.dumps({"session_id": session, "is_error": False, "duration_ms": 1200, "structured_output": None if self.answer is None else kind})

    def nn_gdocs(self, words: list[str]) -> tuple[int, str]:
        self.gdocs.append(words)
        if words[0] in ("--account", "-a"):
            words = words[2:]
        command, doc_id = words[:2]
        doc = self.docs[doc_id]
        self.log.append(f"{command} {doc_id}")
        if command == "read":
            assert "--link_addresses" in words, "without it, a read shows links to NN docs without their addresses"
            if self.unreadable(doc_id):
                return 2, ""
            comments = [comment for comment in doc["comments"] if "--include-closed" in words or comment["status"] == "OPEN"]
            return 0, json.dumps({**doc, "comments": comments})
        assert command == "comment", words
        quote, text = words[words.index("--quote") + 1], words[words.index("--text") + 1]
        self.posted.append((doc_id, quote, text))
        found = visible(doc["text"]).count(quote)
        if found == 0 or (found > 1 and "--occurrence" not in words):
            return 1, ""
        if self.dies == "before":
            raise DiedError
        if self.lands:
            self.add_comment(doc_id, text)
        if self.dies == "after":
            raise DiedError
        return self.comment_exit, "{}"

    def add_comment(self, doc_id: str, text: str, me: bool = True, status: str = "OPEN") -> str:
        comments = self.docs[doc_id]["comments"]
        author = {"user": "users/2" if me else "users/3", **({"me": True} if me else {})}
        time = self.now.isoformat()
        head = {"author": author, "content": text, "createTime": time, "updateTime": time}
        comments.append({"commentId": f"comment-{len(comments) + 1}", "status": status, "plainTextQuote": "", "headPost": head, "replies": []})
        return comments[-1]["commentId"]

    @staticmethod
    def doc(path: str, markdown: str, suggestions: tuple[dict[str, Any], ...] = ()) -> dict[str, Any]:
        text = live(markdown)
        header = text.split("\n---\n")[0] if "\n---\n" in text else ""
        links = [{"text": words, "url": url} for words, url in re.findall(r"\[([^\]]*)\]\(([^)]*)\)", text)]
        return {
            "title": f"The page {Path(path).stem}",
            "text": text,
            "header_before_first_hr": header,
            "links": links,
            "suggestions": list(suggestions),
            "suggestion_threads": [],
            "comments": [],
        }

    # The command

    def check(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        self.log.clear()
        code = documentation_expert_check.main(
            ["--config", str(self.folder / "config.json"), "--nn-gdocs-bin", str(self.folder / "nn-gdocs"), *arguments],
            paths=self.paths,
            run=self.run,
            environment={},
            now=lambda: self.now,
            agents_config=self.folder / "agents.json",
        )
        captured = self.capsys.readouterr()
        output = json.loads(captured.out)
        assert output["output_state"] in {0: ["checked", "current"], 1: ["busy"], 2: ["error"]}[code]
        assert "Traceback" not in captured.err and (code != 2 or output["reasons"])
        return code, output

    def recorded(self) -> list[dict[str, Any]]:
        """Every finding in findings.json, whatever else that file holds around them."""
        path = self.home / "findings.json"
        if not path.exists():
            return []
        held = json.loads(path.read_text())
        return held if isinstance(held, list) else held["findings"]

    def checks(self) -> dict[str, Any]:
        path = self.home / "checks.json"
        return json.loads(path.read_text()) if path.exists() else {}

    def everything_in_home(self) -> dict[str, bytes]:
        """All but empty files: a lock is no record."""
        files = [path for folder in (self.home, self.projects) for path in folder.rglob("*") if path.is_file()]
        return {str(path): path.read_bytes() for path in files if path.stat().st_size}

    def comments(self, doc_id: str = "DOC_RULES") -> list[str]:
        return [comment["headPost"]["content"] for comment in self.docs[doc_id]["comments"]]


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> World:
    """Its repo is built once and never changed: each test works on a copy of its own."""
    built = World(tmp_path_factory.mktemp("built"))
    built.build_repo()
    return built


@pytest.fixture
def new_world(built: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> World:
    """An expert that has read today's files and has never checked anything."""
    world = World(tmp_path)
    world.capsys = capsys
    shutil.copytree(built.repo, world.repo)
    (tmp_path / "nn-gdocs").write_text("not a program: run answers for it")
    (tmp_path / "config.json").write_text(json.dumps({"account": "claude", "doc_export_map": {doc_id: path for path, doc_id in DOC_IDS.items()}}))
    (tmp_path / "agents.json").write_text(json.dumps({"agents": {name: {} for name in AGENTS}}))
    world.refresh()
    return world


@pytest.fixture
def world(new_world: World) -> World:
    """One that has recorded its first commit, and has since read a change that nobody has checked."""
    assert new_world.check("--apply")[1]["output_state"] == "current"
    new_world.change()
    return new_world


def statuses(output: dict[str, Any]) -> list[str]:
    return [entry["status"] for entry in output["findings"]]


# What it compares and asks (11.1)


def test_the_first_run_only_records_the_experts_commit(new_world: World) -> None:
    head = new_world.git("rev-parse", "HEAD")
    before = new_world.everything_in_home()
    code, output = new_world.check()
    assert (code, output["output_state"], output["dry_run"], output["changed"], output["asked"]) == (0, "current", True, True, False)
    assert new_world.everything_in_home() == before
    code, output = new_world.check("--apply")
    assert (code, output["output_state"], output["dry_run"], output["changed"], output["asked"]) == (0, "current", False, True, False)
    assert (new_world.checks()["checked_commit"], new_world.asked) == (head, [])
    code, output = new_world.check("--apply")
    assert (code, output["output_state"], output["changed"], new_world.asked) == (0, "current", False, [])


def test_a_change_is_checked_once(world: World) -> None:
    first, head = world.checks()["checked_commit"], world.git("rev-parse", "HEAD")
    code, output = world.check("--apply")
    assert (code, output["output_state"], output["asked"], output["findings"]) == (0, "checked", True, [])
    assert (output["from_commit"], output["to_commit"], world.checks()["checked_commit"]) == (first, head, head)
    assert output["cost_usd"] > 0 and output["changed"] is True
    assert (world.check("--apply")[1]["output_state"], len(world.asked)) == ("current", 1)


def test_the_prompt_shows_what_changed(world: World) -> None:
    world.change({"pages/rules.md": RULES.replace("code above** 2", "code above** 7"), "pages/new.md": "# New\n\nA page from nowhere.\n", "pages/old.md": None})
    world.check()
    (call,) = world.asked
    for words in ("above** 2", "above** 7", "A page from nowhere.", "pages/rules.md", "pages/new.md", "pages/old.md", "A new line, number"):
        assert words in call["prompt"]
    assert OTHER_QUOTE not in call["prompt"]


def test_a_diff_over_300_000_bytes_is_replaced_by_the_paths(world: World) -> None:
    world.change({"pages/big.md": "# Big\n\n" + "A long and rather dull line.\n" * 11_000})
    world.check()
    (call,) = world.asked
    assert "pages/big.md" in call["prompt"] and "README.md" in call["prompt"]
    assert "rather dull" not in call["prompt"] and len(call["prompt"]) < 100_000


def test_a_change_of_the_manifest_alone_counts_as_checked_without_a_question(new_world: World) -> None:
    new_world.check("--apply")
    commit = new_world.commit({}, new_field=1)
    new_world.refresh()
    code, output = new_world.check("--apply")
    assert (code, output["asked"], new_world.asked, new_world.checks()["checked_commit"]) == (0, False, [], commit)


def test_it_checks_only_what_the_experts_session_holds(new_world: World) -> None:
    new_world.check("--apply")
    held = new_world.git("rev-parse", "HEAD")
    new_world.commit({"README.md": "# Not read yet\n"})
    state = (new_world.home / "state.json").read_bytes()
    code, output = new_world.check("--apply")
    assert (code, output["output_state"], new_world.asked, new_world.checks()["checked_commit"]) == (0, "current", [], held)
    assert (new_world.home / "state.json").read_bytes() == state


def test_since_posts_what_it_finds_but_an_ordinary_run_still_checks_after_its_own_last_commit(world: World) -> None:
    since, own, head = world.git("rev-parse", "HEAD"), world.checks()["checked_commit"], world.change()
    before = (world.home / "checks.json").read_bytes()
    world.answer = [finding()]
    code, output = world.check("--apply", "--since", since)
    assert (code, output["from_commit"], output["to_commit"], statuses(output), len(world.comments())) == (0, since, head, ["posted"], 1)
    assert (world.home / "checks.json").read_bytes() == before and [saved["status"] for saved in world.recorded()] == ["posted"]
    code, output = world.check("--apply")
    assert (code, output["from_commit"], output["to_commit"], statuses(output), len(world.asked)) == (0, own, head, ["dropped"], 2)
    assert world.checks()["checked_commit"] == head


def test_since_before_any_ordinary_run_leaves_that_one_the_first(new_world: World) -> None:
    since = new_world.git("rev-parse", "HEAD")
    new_world.change()
    assert new_world.check("--apply", "--since", since)[1]["output_state"] == "checked"
    assert new_world.checks() == {}
    assert (new_world.check("--apply")[1]["output_state"], len(new_world.asked)) == ("current", 1)


def test_since_with_a_change_of_the_manifest_alone_records_no_commit(world: World) -> None:
    since, before = world.git("rev-parse", "HEAD"), world.checks()
    world.commit({}, new_field=1)
    world.refresh()
    assert (world.check("--apply", "--since", since)[0], world.asked, world.checks()) == (0, [], before)


def test_since_that_finds_nothing_changes_nothing(world: World) -> None:
    since = world.git("rev-parse", "HEAD~1")
    before = world.everything_in_home()
    for arguments in ((), ("--apply",)):
        code, output = world.check("--since", since, *arguments)
        assert (code, output["output_state"], output["asked"], output["changed"]) == (0, "checked", True, False)
    assert world.everything_in_home() == before and not (world.home / "findings.json").exists()


@pytest.mark.parametrize("commit", ["0123456789abcdef0123456789abcdef01234567", ""])
def test_an_unknown_or_empty_commit_is_an_error_before_a_waiting_finding_is_posted(world: World, commit: str) -> None:
    world.answer, world.comment_exit, world.lands = [finding()], 1, False
    assert statuses(world.check("--apply")[1]) == ["waiting"]
    world.comment_exit, world.lands = 0, True
    world.posted.clear()
    before = world.everything_in_home()
    assert world.check("--apply", "--since", commit)[0] == 2
    assert (world.posted, world.comments(), world.everything_in_home()) == ([], [], before)
    assert len(world.asked) == 1


def test_the_copy_is_started_like_the_one_for_a_question_and_leaves_no_transcript(world: World) -> None:
    world.check("--apply")
    kept = sorted(path.name for path in world.transcripts.iterdir())
    arguments = ["--no-refresh", "--no-pass-on", "q"]
    documentation_expert_ask.main(
        arguments,
        paths=world.paths,
        run=world.run,
        environment={},
        stdin=str,
        spawn=lambda *_: None,
        now=lambda: CLOCK,
        agents_config=world.folder / "agents.json",
    )
    check, question = world.asked
    assert check["command"] == question["command"] and "--fork-session" in check["command"]
    assert check["environment"]["DISABLE_AUTO_COMPACT"] == "1" and check["timeout"] == 600
    session = check["command"][check["command"].index("--resume") + 1]
    assert f"{session}.jsonl" in kept and f"session-{world.sessions - 1}.jsonl" not in kept


def test_another_check_at_the_same_time_is_busy(world: World) -> None:
    seen: list[tuple[int, dict[str, Any]]] = []
    world.answer = [finding()]
    world.during_claude = lambda: seen.append(world.check("--apply"))
    assert world.check("--apply")[0] == 0
    ((code, output),) = seen
    assert (code, output["output_state"], len(world.asked), len(world.posted)) == (1, "busy", 1, 1)


def without(name: str) -> dict[str, Any]:
    return {key: value for key, value in finding().items() if key != name}


BAD_ANSWERS = [
    None,
    "",
    "I found nothing.",
    "{}",
    '"[]"',
    "[1]",
    json.dumps([finding()])[:-20],
    *([finding("Start"), without(name)] for name in finding()),
    *([{**finding(), name: " \n"}] for name in finding() if name != "broken_now"),
    *([{**finding(), name: value}] for name, value in (("quote", 5), ("doc", None), ("other_quote", ["x"]), ("broken_now", "true"), ("broken_now", 1))),
]


@pytest.mark.parametrize("answer", BAD_ANSWERS, ids=lambda answer: str(answer)[-60:])
def test_an_answer_that_is_no_usable_list_is_a_failed_check(world: World, answer: Any) -> None:
    first = world.checks()["checked_commit"]
    world.answer = answer
    code, output = world.check("--apply")
    assert (code, world.posted, world.messages, world.recorded(), world.checks()["checked_commit"]) == (2, [], [], [], first)
    world.answer = "[]"
    code, output = world.check("--apply")
    assert (code, output["asked"], output["from_commit"]) == (0, True, first)


@pytest.mark.parametrize("fails", ["exit", "compacted"])
def test_a_failed_check_is_tried_three_times_and_then_given_up(world: World, fails: str) -> None:
    world.answer, world.claude_fails = [finding()], fails
    assert world.check()[0] == 2  # a dry run doesn't count
    for number in (1, 2, 3):
        code, output = world.check("--apply")
        assert (code, "given up" in " ".join(output["reasons"]), world.posted) == (2, number == 3, [])
        if number == 1:
            head = world.change()  # the count goes on when the expert's commit moves
    assert world.checks()["checked_commit"] == head
    world.claude_fails = None
    assert world.check("--apply")[1]["output_state"] == "current"


def test_the_count_of_failures_starts_again_after_a_good_check(world: World) -> None:
    for fails in ("exit", "exit", None, "exit", "exit"):
        world.claude_fails = fails
        code, output = world.check("--apply")
        assert code == (2 if fails else 0) and "given up" not in " ".join(output["reasons"])
        if not fails:
            world.change()
    assert "given up" in " ".join(world.check("--apply")[1]["reasons"])


@pytest.mark.parametrize("fails", ["exit", "compacted"])
def test_a_failed_check_with_since_never_counts_and_says_how_to_run_it_again(world: World, fails: str) -> None:
    before, since = world.checks(), world.git("rev-parse", "HEAD~1")
    world.claude_fails = fails
    for _ in range(4):
        code, output = world.check("--apply", "--since", since)
        reasons = " ".join(output["reasons"])
        assert (code, "given up" in reasons, "--since" in reasons, since in reasons) == (2, False, True, True)
        assert world.checks() == before
    for given_up in (False, False, True):  # an ordinary run still has its three tries at the same changes
        assert ("given up" in " ".join(world.check("--apply")[1]["reasons"])) is given_up
    assert len(world.asked) == 7


def no_session(world: World) -> list[str]:
    (world.home / "state.json").unlink()
    return []


def compacted_session(world: World) -> list[str]:
    for path in world.transcripts.iterdir():
        path.write_text(path.read_text() + COMPACTED + "\n")
    return []


def missing_transcript(world: World) -> list[str]:
    shutil.rmtree(world.transcripts)
    return []


def other_instructions(world: World) -> list[str]:
    """The session's record says that it was built with other instructions, or another reading list."""
    path = world.home / "state.json"
    state = json.loads(path.read_text())
    assert state["fingerprint"]
    path.write_text(json.dumps({**state, "fingerprint": "of-other-instructions"}))
    return []


def unknown_commit(world: World) -> list[str]:
    return ["--since", "0123456789abcdef0123456789abcdef01234567"]


@pytest.mark.parametrize("cause", [no_session, compacted_session, missing_transcript, other_instructions, unknown_commit])
def test_without_a_usable_session_or_commit_claude_is_not_called_and_no_failure_counts(world: World, cause: Callable[[World], list[str]]) -> None:
    arguments, before = cause(world), world.checks()
    for _ in range(3):
        code, output = world.check("--apply", *arguments)
        assert (code, "given up" in " ".join(output["reasons"])) == (2, False)
    assert world.asked == []
    assert (world.checks()["checked_commit"], world.checks().get("failed_tries", 0)) == (before["checked_commit"], before.get("failed_tries", 0))


def test_only_the_first_five_findings_count(world: World) -> None:
    page = "# Many\n\n" + "".join(f"Rule {number} says something of its own.\n\n" for number in range(7))
    world.docs["DOC_GUIDE"] = world.doc("pages/guide.md", page + OTHER_QUOTE)
    world.change({"pages/guide.md": page + OTHER_QUOTE + "\n"})
    world.answer = [finding(f"Rule {number} says something of its own.", "pages/guide.md") for number in range(7)]
    _, output = world.check("--apply")
    assert [entry["quote"][:6] for entry in output["findings"]] == [f"Rule {number}" for number in range(5)]
    assert len(world.posted) == len(world.recorded()) == 5


@pytest.mark.parametrize("kind", ["not-in-docs", "docs-conflict"])
def test_the_kind_of_the_answer_does_not_matter(world: World, kind: str) -> None:
    world.answer, world.answer_kind = [finding()], kind
    code, output = world.check("--apply")
    assert (code, statuses(output), len(world.posted)) == (0, ["posted"], 1)


def test_the_cut_to_five_comes_before_any_finding_is_dropped(world: World) -> None:
    head = world.git("rev-parse", "HEAD")
    world.answer = [*(finding(f"Nobody wrote rule {number}.") for number in range(5)), finding()]
    code, output = world.check("--apply")
    assert (code, statuses(output), world.posted, world.checks()["checked_commit"]) == (0, ["dropped"] * 5, [], head)
    assert world.check("--apply")[1]["output_state"] == "current"


def test_the_fields_of_findings_after_the_fifth_are_checked_too(world: World) -> None:
    first = world.checks()["checked_commit"]
    world.answer = [*(finding(f"Nobody wrote rule {number}.") for number in range(5)), without("fix")]
    code, output = world.check("--apply")
    assert (code, output["findings"], world.recorded(), world.checks()["checked_commit"]) == (2, [], [], first)


def test_the_prompt_names_the_findings_of_the_last_60_days(world: World) -> None:
    world.answer = [finding(problem="An old problem.")]
    world.check("--apply")
    world.now = CLOCK + timedelta(days=2)
    world.change()
    world.answer = [finding(LINKED, problem="A newer problem.")]
    world.check("--apply")
    world.now = CLOCK + timedelta(days=61)
    world.change()
    world.answer = [finding("a code above 2")]
    _, output = world.check("--apply")
    prompt = world.asked[-1]["prompt"]
    assert "A newer problem." in prompt and "exit codes" in prompt and "An old problem." not in prompt
    assert statuses(output) == ["dropped"]  # an old finding still makes this one a repeat


# Which findings are dropped (11.2)


def assert_dropped(world: World, reason: str, number: int = 0) -> None:
    code, output = world.check("--apply")
    entry = output["findings"][number]
    assert (code, entry["status"], reason in entry["why"]) == (0, "dropped", True), entry
    assert output["counts"]["dropped"] >= 1 and entry["id"] in [saved["id"] for saved in world.recorded()]


@pytest.mark.parametrize(
    "wrong",
    [
        {"quote": "Every tool uses a code above 2"},
        {"quote": "No tool uses a cod"},
        {"quote": "No tool uses a code above."},
        {"other_quote": "tool may use code 3 for a warn"},
        {"other_quote": "A tool may use code 4 for a warning."},
        {"doc": "pages/guide.md"},
        {"doc": "pages/missing.md"},
        {"other_doc": "src/unlisted.md"},
        {"quote": "**"},
        {"other_quote": "`_`"},
    ],
    ids=str,
)
def test_a_quote_that_is_not_in_its_file_is_dropped(world: World, wrong: dict[str, str]) -> None:
    world.answer = [{**finding(), **wrong}]
    assert_dropped(world, "not_in_files")
    assert (world.posted, world.messages) == ([], [])


@pytest.mark.parametrize("quote", [QUOTE, "no TOOL uses  a\n**code above** 2", "Read the [exit codes](https://example.com/codes) first", "exit codes"])
def test_a_quote_is_found_like_one_in_a_citation(world: World, quote: str) -> None:
    world.answer = [finding(quote)]
    code, output = world.check("--apply")
    assert (code, statuses(output), len(world.comments())) == (0, ["posted"], 1)


def test_a_quote_with_curly_marks_and_backslashes_is_found_in_the_live_doc(world: World) -> None:
    world.change({"pages/rules.md": RULES + "\nCall it \u201ca\\_name\u201d, don\u2019t guess.\n"})
    world.docs["DOC_RULES"] = world.doc("pages/rules.md", RULES + "\nCall it \u201ca_name\u201d, don\u2019t guess.\n")
    world.answer = [finding('Call it "a_name", don\'t guess.')]
    code, output = world.check("--apply")
    assert (code, statuses(output), len(world.comments())) == (0, ["posted"], 1)


@pytest.mark.parametrize("second", [QUOTE, "a code above 2", f"{QUOTE}. {LINKED}.", "no tool USES a **code** above 2"])
@pytest.mark.parametrize("together", [True, False])
def test_a_quote_that_contains_an_earlier_one_or_is_in_it_is_a_repeat(world: World, second: str, together: bool) -> None:
    again = finding(second, problem="Another problem.")
    world.answer = [finding(), again] if together else [finding()]
    if not together:
        world.check("--apply")
        world.change()
        world.answer = [again]
    assert_dropped(world, "repeat", 1 if together else 0)
    assert len(world.posted) == len(world.comments()) == 1


@pytest.mark.parametrize("wrong", [{"other_quote": "Nobody wrote this."}, {"quote": f"{QUOTE} or 3"}], ids=str)
@pytest.mark.parametrize("together", [True, False])
def test_a_finding_with_a_wrong_quote_does_not_hide_a_right_one(world: World, wrong: dict[str, str], together: bool) -> None:
    bad = {**finding(problem="A problem with a wrong quote."), **wrong}
    world.answer = [bad, finding()] if together else [bad]
    if not together:
        assert_dropped(world, "not_in_files")
        world.change()
        world.answer = [finding()]
    code, output = world.check("--apply")
    assert (code, statuses(output)[-1], len(world.comments())) == (0, "posted", 1)
    assert "A problem with a wrong quote." not in world.asked[-1]["prompt"]


def test_a_finding_that_was_dropped_for_a_suggestion_is_posted_once_that_is_rejected(world: World) -> None:
    doc_id, text, suggestions = LIVE["a suggestion deletes a word of it"]
    now, world.docs[doc_id] = world.docs[doc_id], world.doc("page", text, suggestions)
    world.answer = [finding(problem="A problem that may go away.")]
    assert_dropped(world, "changed_in_live_doc")
    world.docs[doc_id] = now
    world.change()
    _, output = world.check("--apply")
    assert (statuses(output), len(world.comments())) == (["posted"], 1)
    assert "A problem that may go away." not in world.asked[-1]["prompt"]


def test_a_finding_that_was_dropped_as_a_repeat_makes_no_later_one_a_repeat(world: World) -> None:
    world.answer = [finding("a code above 2"), finding(problem="A longer quote."), finding("No tool uses")]  # the third is only in the second
    _, output = world.check("--apply")
    assert statuses(output) == ["posted", "dropped", "posted"]
    world.change()
    world.check()
    assert "A longer quote." not in world.asked[-1]["prompt"]


def test_a_quote_that_is_only_part_of_a_word_in_an_earlier_one_is_a_repeat(world: World) -> None:
    world.answer = [finding("exit codes"), finding("code", problem="Another problem.")]
    assert_dropped(world, "repeat", 1)


def make_waiting(world: World) -> None:
    world.comment_exit, world.lands = 1, False


def make_failed(world: World) -> None:
    """A message fails at once if nobody can tell whether it arrived."""
    world.answer[0]["broken_now"], world.message_exit = True, 2


def make_messaged(world: World) -> None:
    world.answer[0]["broken_now"] = True


@pytest.mark.parametrize("status, prepare", [("waiting", make_waiting), ("failed", make_failed), ("messaged", make_messaged)])
def test_a_finding_that_was_not_dropped_makes_the_next_one_a_repeat(world: World, status: str, prepare: Callable[[World], None]) -> None:
    world.answer = [finding(problem="The first of two.")]
    prepare(world)
    assert statuses(world.check("--apply")[1]) == [status]
    world.change()
    world.answer = [finding("a code above 2")]
    last = world.check("--apply")[1]["findings"][-1]
    assert (last["status"], "repeat" in last["why"]) == ("dropped", True)
    assert "The first of two." in world.asked[-1]["prompt"]


def test_the_same_words_in_another_doc_or_after_a_quote_of_marks_alone_are_no_repeat(world: World) -> None:
    world.docs["DOC_GUIDE"] = world.doc("pages/guide.md", GUIDE + QUOTE)
    world.change({"pages/guide.md": GUIDE + QUOTE + "\n"})
    world.answer = [finding("**"), finding(), finding(QUOTE, "pages/guide.md")]
    _, output = world.check("--apply")
    assert statuses(output) == ["dropped", "posted", "posted"]


LIVE = {
    "the quote is gone": ("DOC_RULES", RULES.replace("above** 2", "above** 7"), ()),
    "the other quote is gone": ("DOC_GUIDE", GUIDE.replace("code 3", "code 4"), ()),
    "a suggestion adds a word to it": (
        "DOC_RULES",
        RULES.replace("No tool", "No [+SUGGESTED_INS:good] tool"),
        ({"ids": ["suggest.1"], "type": "insertion", "text": "good"},),
    ),
    "a suggestion deletes a word of it": (
        "DOC_RULES",
        RULES.replace("No tool", "[-SUGGESTED_DEL:No] tool"),
        ({"ids": ["suggest.1"], "type": "deletion", "text": "No"},),
    ),
    "a suggestion changes the other quote": (
        "DOC_GUIDE",
        GUIDE.replace("code 3", "code [-SUGGESTED_DEL:3][+SUGGESTED_INS:4]"),
        ({"ids": ["suggest.1"], "type": "deletion", "text": "3"}, {"ids": ["suggest.2"], "type": "insertion", "text": "4"}),
    ),
}


@pytest.mark.parametrize("case", LIVE)
def test_a_quote_that_the_live_doc_no_longer_has_or_may_lose_is_dropped(world: World, case: str) -> None:
    doc_id, text, suggestions = LIVE[case]
    world.docs[doc_id] = world.doc("page", text, suggestions)
    world.answer = [finding()]
    assert_dropped(world, "changed_in_live_doc")
    assert (world.posted, world.messages) == ([], [])


@pytest.mark.parametrize("case", ["the quote is gone", "the other quote is gone"])
def test_a_doc_that_changes_while_the_expert_thinks_is_judged_by_its_new_text(world: World, case: str) -> None:
    """The run has already read both docs by then, for findings that were still waiting."""
    world.answer = [finding(LINKED), finding("Guide", "pages/guide.md")]
    world.comment_exit, world.lands = 1, False
    assert statuses(world.check("--apply")[1]) == ["waiting", "waiting"]
    world.change()
    world.comment_exit, world.lands, world.answer = 0, True, [finding()]
    doc_id, text, _ = LIVE[case]

    def correct() -> None:
        world.docs[doc_id]["text"] = live(text)

    world.during_claude = correct
    _, output = world.check("--apply")
    assert {entry["quote"]: entry["status"] for entry in output["findings"]} == {LINKED: "posted", "Guide": "posted", QUOTE: "dropped"}
    assert "changed_in_live_doc" in next(entry["why"] for entry in output["findings"] if entry["quote"] == QUOTE)


def test_a_broken_finding_that_the_live_doc_no_longer_has_is_not_sent_either(world: World) -> None:
    doc_id, text, suggestions = LIVE["the quote is gone"]
    world.docs[doc_id] = world.doc("page", text, suggestions)
    world.answer = [finding(broken_now=True)]
    assert_dropped(world, "changed_in_live_doc")
    assert world.messages == []


def test_a_suggestion_elsewhere_in_the_doc_does_not_matter(world: World) -> None:
    world.docs["DOC_RULES"] = world.doc("page", RULES + "\nMore [+SUGGESTED_INS:words].\n", ({"ids": ["suggest.1"], "type": "insertion", "text": "words"},))
    world.answer = [finding()]
    assert statuses(world.check("--apply")[1]) == ["posted"]


STOPS = ("It never stops. Agents must restart it by hand.", "It never stops.[+SUGGESTED_INS: Agents must restart it by hand.]")
BACKUP = "The backup runs at [-SUGGESTED_DEL:noon each day][+SUGGESTED_INS:midnight on Sundays] on the Mac."
SUNDAYS, NOON = "The backup runs at midnight on Sundays on the Mac.", "The backup runs at noon each day on the Mac."
SUGGESTED = {  # what the file has, what nn-gdocs reads from the Google Doc, the quote, and the words that get the comment (None: the finding is dropped)
    "only suggested words": (*STOPS, "Agents must restart it by hand.", "Agents must restart it by hand."),
    "words on both sides of where a suggestion starts": (*STOPS, "It never stops. Agents must restart it", "It never stops. Agents must restart it"),
    "a replacement": (SUNDAYS, BACKUP, SUNDAYS, "midnight on Sundays on the Mac."),
    "the longest part is before the deletion": (SUNDAYS, BACKUP, "The backup runs at midnight", "The backup runs at"),
    "the words that are replaced": (NOON, BACKUP, NOON, None),
    "only words that are replaced": (NOON, BACKUP, "noon each day", None),
    "a new value in a cell": ("| Doors | 6 |", "| Doors | [-SUGGESTED_DEL:5][+SUGGESTED_INS:6] |", "| Doors | 6 |", "Doors"),
    "the old value in a cell": ("| Doors | 5 |", "| Doors | [-SUGGESTED_DEL:5][+SUGGESTED_INS:6] |", "| Doors | 5 |", None),
}


@pytest.mark.parametrize("as_other", [False, True])
@pytest.mark.parametrize("case", SUGGESTED)
def test_a_quote_is_compared_with_the_live_doc_as_if_its_suggestions_were_accepted(world: World, case: str, as_other: bool) -> None:
    in_git, in_doc, quote, commented = SUGGESTED[case]
    path = "pages/guide.md" if as_other else "pages/rules.md"
    world.change({path: f"{FILES[path]}\n{in_git}\n"})
    kinds = {"INS": "insertion", "DEL": "deletion"}
    found = re.findall(r"SUGGESTED_(INS|DEL):([^\]]*)\]", in_doc)
    suggestions = tuple({"ids": [f"suggest.{number}"], "type": kinds[kind], "text": text} for number, (kind, text) in enumerate(found))
    header = HEADER.format(owner="tools_manager")
    world.docs[DOC_IDS[path]] = world.doc(path, f"{header}{FILES[path]}\n{in_doc}\n", suggestions)
    world.answer = [finding(other_quote=quote) if as_other else finding(quote)]
    if commented is None:
        assert_dropped(world, "changed_in_live_doc")
        assert world.posted == []
        return
    code, output = world.check("--apply")
    assert (code, statuses(output), len(world.comments())) == (0, ["posted"], 1), output["findings"]
    assert [words.strip() for _, words, _ in world.posted] == [QUOTE if as_other else commented]


@pytest.mark.parametrize(
    "in_git, in_doc",
    [
        ("Clean up `~/NN-worktrees/*` first.", "Clean up ~/NN-worktrees/* first."),
        ("Run `ls *.md` to see them.", "Run ls *.md to see them."),
        ("Multiply 5 \\* 3 by hand.", "Multiply 5 * 3 by hand."),
        ("Use `~/NN-worktrees/*` or `ls *.md` **every** day.", "Use ~/NN-worktrees/* or ls *.md every day."),
        ("`~/NN-worktrees/*`", "~/NN-worktrees/*"),
    ],
)
def test_an_asterisk_that_is_part_of_the_text_hides_no_quote(world: World, in_git: str, in_doc: str) -> None:
    world.change({"pages/rules.md": f"{RULES}\n{in_git}\n"})
    world.docs["DOC_RULES"]["text"] += f"\n{in_doc}\n"
    world.answer = [finding(in_git)]
    code, output = world.check("--apply")
    assert (code, statuses(output), len(world.comments())) == (0, ["posted"], 1), output["findings"]


@pytest.mark.parametrize(
    "number, quote, status",
    [("1.", "{} Install", "posted"), ("1.", "| {} Install | Run the script |", "posted"), ("2.", "| {} Install | Run the script |", "dropped")],
)
def test_a_number_at_the_start_of_a_table_cell_counts(world: World, number: str, quote: str, status: str) -> None:
    world.change({"pages/rules.md": f"{RULES}\n| {number} Install | Run the script |\n"})
    world.docs["DOC_RULES"] = world.doc("pages/rules.md", f"{RULES}\n| 1. Install | Run the script |\n")
    world.answer = [finding(quote.format(number))]
    code, output = world.check("--apply")
    assert (code, statuses(output), len(world.comments())) == (0, [status], int(status == "posted")), output["findings"]


@pytest.mark.parametrize("kept", [True, False])
def test_each_cell_of_a_quoted_table_row_must_be_in_the_live_doc(world: World, kept: bool) -> None:
    row = "| Some tool | The longest cell of all is here |"
    world.change({"pages/guide.md": GUIDE.replace("| A | The longest cell of all is here |", row)})
    text = f"{OTHER_QUOTE}\n\n| Tool | Limit |\n| {'Some tool' if kept else 'No'} | The longest cell of all is here |\n"
    world.docs["DOC_GUIDE"] = world.doc("pages/guide.md", text)
    world.answer = [finding(row, "pages/guide.md")]
    _, output = world.check("--apply")
    assert statuses(output) == (["posted"] if kept else ["dropped"])
    assert [quote for _, quote, _ in world.posted] == (["The longest cell of all is here"] if kept else [])


SHOWN_OTHERWISE = {  # what the file has and the expert quotes, what the Google Doc shows instead, and the words that get the comment
    "a list number": ("3. List what you changed.", None, "List what you changed."),
    "a list mark": ("- Ask the owner first.", None, "Ask the owner first."),
    "italic marks": ("You *always* ask the owner.", None, "You always ask the owner."),
    "a list number and italic marks": ("12. *Always* ask the owner.", None, "Always ask the owner."),
    "two list items": ("1. Open the door.\n2. Walk through it slowly.", None, "Walk through it slowly."),
    "Drive only": ("See Big plan (Drive only) first.", "See [Big plan](https://docs.google.com/document/d/BIG/edit) first.", "See Big plan first."),
    "Drive only, in a table": ("| Big plan (Drive only) | 5 |", "| [Big plan](https://docs.google.com/document/d/BIG/edit) | 5 |", "Big plan"),
    "an escaped bar": ("| 5 | start\\|open the door |", None, "start|open the door"),
    "two table rows": ("| Doors | 5 |\n| Windows | 6 |", None, "Windows"),
    "a short cell twice": ("| 5 | 5 | Windows |", None, "Windows"),
}


@pytest.mark.parametrize("case", SHOWN_OTHERWISE)
def test_a_quote_is_found_although_the_live_doc_shows_it_without_what_the_export_adds(world: World, case: str) -> None:
    quote, shown, commented = SHOWN_OTHERWISE[case]
    world.change({"pages/rules.md": f"{RULES}\n{quote}\n\nThe end.\n"})
    world.docs["DOC_RULES"] = world.doc("pages/rules.md", f"{RULES}\n{shown or quote}\n\nThe end.\n")
    world.answer = [finding(quote)]
    code, output = world.check("--apply")
    assert (code, statuses(output)) == (0, ["posted"]), output["findings"]
    assert ([words for _, words, _ in world.posted], len(world.comments())) == ([commented], 1)


@pytest.mark.parametrize(
    "quote, commented",
    [("green ones only | 5 | red |", "green ones only"), ("| Doors | 5 | red and", "red and"), ("| Doors | 5 | red and green", "red and green")],
)
def test_a_cell_that_is_cut_off_at_the_start_or_end_of_the_quote_is_found(world: World, quote: str, commented: str) -> None:
    text = f"{RULES}\n| Big green ones only | 5 | red |\n| Doors | 5 | red and green ones |\n"
    world.change({"pages/rules.md": text})
    world.docs["DOC_RULES"] = world.doc("pages/rules.md", text)
    world.answer = [finding(quote)]
    code, output = world.check("--apply")
    assert (code, statuses(output), len(world.comments())) == (0, ["posted"], 1), output["findings"]
    assert world.posted[0][1] in (commented, "Doors")


CORRECTED = {  # the quoted lines, and what the Google Doc has now
    "the old value is in another row": ("| Doors | 5 |", "| Doors | 6 |\n| Windows | 5 |"),
    "the old value is in the text": ("| Doors | 5 |", "| Doors | 6 |\n\nThere were 5 before."),
    "the new value contains the old one": ("| Doors | 5 |", "| Doors | 15 |"),
    "the new value starts with the old one": ("| Doors | 10 |", "| Doors | 100 |"),
    "the new value has the old one as a word": ("| Doors | 5 | red |", "| Doors | 5 or 6 | red |"),
    "a number in plain text got longer": ("Use at most 5", "Use at most 50"),
    "a word in plain text got longer": ("able to open doors", "unable to open doors"),
    "two rows have changed places in part": ("| Doors | 5 |\n| Windows | 6 |", "| Doors | 6 |\n| Windows | 5 |"),
    "a cell with an escaped bar": ("| Doors | start\\|open |", "| Doors | start\\|close |"),
    "the second list item": ("1. Open the door.\n2. Walk through it.", "1. Open the door.\n2. Run through it."),
    "a list item": ("3. List what you changed.", "3. List whom you told."),
}


@pytest.mark.parametrize("case", CORRECTED)
def test_a_row_or_item_that_was_corrected_in_the_live_doc_is_dropped(world: World, case: str) -> None:
    quote, now = CORRECTED[case]
    world.change({"pages/rules.md": f"{RULES}\n{quote}\n\nThe end.\n"})
    world.docs["DOC_RULES"] = world.doc("pages/rules.md", f"{RULES}\n{now}\n\nThe end.\n")
    world.answer = [finding(quote)]
    assert_dropped(world, "changed_in_live_doc")
    assert world.posted == []


def test_the_first_reason_that_holds_is_the_one_given(world: World) -> None:
    world.answer = [finding(), finding(other_quote="Nobody wrote this.")]
    assert_dropped(world, "not_in_files", 1)
    world.docs["DOC_RULES"] = world.doc("page", "All new.")
    world.change()
    world.answer = [finding()]
    assert_dropped(world, "repeat")


# What --apply does (11.3)


def test_without_apply_it_asks_but_posts_sends_and_records_nothing(world: World) -> None:
    world.answer = [finding(), finding(LINKED, broken_now=True), finding("Not there")]
    before = world.everything_in_home()
    for arguments in ((), ("--dry-run",)):
        code, output = world.check(*arguments)
        assert (code, output["output_state"], output["dry_run"], output["changed"], output["asked"]) == (0, "checked", True, True, True)
        assert statuses(output) == ["waiting", "waiting", "dropped"]
    assert (world.posted, world.messages, world.everything_in_home()) == ([], [], before)
    code, output = world.check("--apply")
    assert (statuses(output), len(world.posted), len(world.messages)) == (["posted", "messaged", "dropped"], 1, 1)


def test_a_finding_becomes_one_comment_on_its_quote(world: World) -> None:
    world.answer = [finding()]
    code, output = world.check("--apply")
    ((doc_id, quote, text),) = world.posted
    assert (code, output["changed"], doc_id, quote, world.messages) == (0, True, "DOC_RULES", QUOTE, [])
    assert text.startswith("tools_manager:")
    assert all(
        part in text for part in ("They give different codes.", OTHER_QUOTE, "Allow code 3 in both.", "Found by documentation-expert", "Done", "Declined")
    )
    assert "guide" in text and "resolve" in text.lower()
    (entry,) = output["findings"]
    assert {name: entry[name] for name in finding()} == finding()
    assert entry["id"] in text.split("Found by documentation-expert")[1]
    assert (entry["status"], entry["owner"], entry["comment_id"], entry["corpus_commit"]) == ("posted", "tools_manager", "comment-1", output["to_commit"])
    assert "DOC_RULES" in entry["url"]
    assert datetime.fromisoformat(entry["found_at"]) == CLOCK
    assert {name: count for name, count in output["counts"].items() if count} == {"posted": 1}
    assert [saved["comment_id"] for saved in world.recorded()] == ["comment-1"]


@pytest.mark.parametrize(
    "header, owner",
    [
        (HEADER.format(owner="code_manager"), "code_manager"),
        (HEADER.format(owner="[code_manager](https://example.com/agents)"), "code_manager"),
        (HEADER.format(owner="somebody"), "prose_info_manager"),
        ("A page without an owner.\n\n---\n\n", "prose_info_manager"),
        ("", "prose_info_manager"),
        ("A page without an owner.\n\n---\n\nOwner: code_manager\n\n", "prose_info_manager"),
    ],
)
def test_the_owner_is_the_named_agent_in_the_docs_header(world: World, header: str, owner: str) -> None:
    world.docs["DOC_RULES"] = world.doc("pages/rules.md", header + RULES)
    world.answer = [finding(), finding(LINKED, broken_now=True)]
    _, output = world.check("--apply")
    assert [entry["owner"] for entry in output["findings"]] == [owner, owner]
    assert world.posted[0][2].startswith(f"{owner}:") and [to for to, _ in world.messages] == [owner]


def test_findings_that_differ_only_in_their_quote_each_get_a_comment(world: World) -> None:
    world.answer = [finding(), finding(LINKED), finding("Tool rules")]
    code, output = world.check("--apply")
    assert (code, statuses(output)) == (0, ["posted"] * 3)
    assert {entry["comment_id"] for entry in output["findings"]} == {"comment-1", "comment-2", "comment-3"}
    assert [quote for _, quote, _ in world.posted] == [QUOTE, "Read the exit codes first", "Tool rules"] and len(set(world.comments())) == 3
    assert (world.check("--apply")[1]["output_state"], len(world.comments())) == ("current", 3)


def test_words_that_occur_twice_get_their_comment_at_the_first_place(world: World) -> None:
    world.docs["DOC_RULES"] = world.doc("pages/rules.md", f"{RULES}\n{QUOTE}\n")
    world.answer = [finding()]
    code, output = world.check("--apply")
    assert (code, statuses(output)) == (0, ["posted"])
    (call,) = [words for words in world.gdocs if "comment" in words]
    assert call[call.index("--occurrence") + 1] == "1"


def test_each_finding_is_recorded_before_anything_is_posted_or_sent(world: World) -> None:
    seen, run = [], world.run

    def note(command: list[str], **options: Any) -> subprocess.CompletedProcess[Any]:
        if "comment" in command or any("send_named_agent_message" in str(word) for word in command):
            seen.append(len(world.recorded()))
        return run(command, **options)

    world.run = note  # type: ignore[method-assign]
    world.answer = [finding(), finding(LINKED, broken_now=True)]
    world.check("--apply")
    assert seen == [2, 2]


def test_broken_findings_go_to_each_owner_in_one_message(world: World) -> None:
    world.docs["DOC_GUIDE"] = world.doc("pages/guide.md", HEADER.format(owner="code_manager") + GUIDE)
    first, second = finding(broken_now=True, problem="Problem one."), finding(LINKED, broken_now=True, problem="Problem two.")
    third = finding(OTHER_QUOTE, "pages/guide.md", broken_now=True, problem="Problem three.")
    world.answer = [first, third, second]
    code, output = world.check("--apply")
    assert (code, statuses(output), world.posted) == (0, ["messaged"] * 3, [])
    texts = dict(world.messages)
    assert len(world.messages) == 2 and set(texts) == {"tools_manager", "code_manager"}
    assert "Problem one." in texts["tools_manager"] and "Problem two." in texts["tools_manager"] and "Problem three." not in texts["tools_manager"]
    assert "Problem three." in texts["code_manager"]


@pytest.mark.parametrize("broken", [True, False])
def test_a_finding_in_a_file_without_a_google_doc_goes_to_prose_info_manager(world: World, broken: bool) -> None:
    world.answer = [finding("Start every task here.", "AGENTS.md", broken_now=broken)]
    code, output = world.check("--apply")
    ((to, text),) = world.messages
    assert (code, statuses(output), output["findings"][0]["owner"], to, world.posted) == (0, ["messaged"], "prose_info_manager", "prose_info_manager", [])
    assert "They give different codes." in text


def test_the_other_file_may_have_no_google_doc(world: World) -> None:
    world.answer = [finding(other_doc="AGENTS.md", other_quote="Start every task here.")]
    assert statuses(world.check("--apply")[1]) == ["posted"]


# Deliveries that fail, are unclear, or are cut short


@pytest.mark.parametrize("says", [0, 1, 2])
def test_a_comment_that_is_there_counts_as_posted_whatever_nn_gdocs_said(world: World, says: int) -> None:
    world.answer, world.comment_exit = [finding()], says
    code, output = world.check("--apply")
    assert (code, statuses(output), output["findings"][0]["comment_id"]) == (0, ["posted"], "comment-1")
    assert (world.check("--apply")[1]["output_state"], len(world.comments())) == ("current", 1)


@pytest.mark.parametrize("says", [0, 1, 2])
def test_a_comment_that_is_not_there_is_tried_three_times(world: World, says: int) -> None:
    head = world.git("rev-parse", "HEAD")
    world.answer, world.comment_exit, world.lands = [finding()], says, False
    for tries, status in ((1, "waiting"), (2, "waiting"), (3, "failed")):
        code, output = world.check("--apply")
        (entry,) = output["findings"]
        assert (code, entry["status"], entry["tries"], len(world.posted), output["asked"]) == (2, status, tries, tries, tries == 1)
        assert world.checks()["checked_commit"] == head
    assert entry["why"]
    assert (world.check("--apply")[1]["output_state"], len(world.posted), len(world.asked)) == ("current", 3, 1)


def test_a_waiting_finding_is_posted_before_the_expert_is_asked_again(world: World) -> None:
    world.answer, world.lands = [finding()], False
    world.check("--apply")
    world.lands = True
    head = world.change()
    world.answer = [finding(LINKED)]
    code, output = world.check("--apply")
    assert (code, statuses(output), len(world.comments()), world.checks()["checked_commit"]) == (0, ["posted", "posted"], 2, head)
    assert world.log.index("comment DOC_RULES") < world.log.index("claude")


@pytest.mark.parametrize("broken_now", [False, True])
@pytest.mark.parametrize("case", ["the quote is gone", "the other quote is gone"])
def test_a_waiting_finding_is_dropped_if_the_live_doc_was_corrected_meanwhile(world: World, case: str, broken_now: bool) -> None:
    world.answer, world.lands, world.message_exit = [finding(broken_now=broken_now)], False, 1
    assert statuses(world.check("--apply")[1]) == ["waiting"]
    tried = (len(world.posted), len(world.messages))
    doc_id, text, _ = LIVE[case]
    world.docs[doc_id]["text"] = live(text)
    world.lands, world.message_exit = True, 0
    assert_dropped(world, "changed_in_live_doc")
    assert (len(world.posted), len(world.messages), world.comments()) == (*tried, [])


def test_a_waiting_finding_alone_is_dealt_with_without_a_question(world: World) -> None:
    world.answer, world.lands = [finding()], False
    world.check("--apply")
    world.lands = True
    before = world.everything_in_home()
    code, output = world.check()
    assert (code, output["output_state"], output["changed"], statuses(output), output["asked"]) == (0, "checked", True, ["waiting"], False)
    assert (world.everything_in_home(), world.comments()) == (before, [])
    code, output = world.check("--apply")
    assert (code, output["output_state"], output["asked"], statuses(output), len(world.asked)) == (0, "checked", False, ["posted"], 1)


def test_a_failed_delivery_does_not_stop_the_check_of_new_changes(world: World) -> None:
    world.answer, world.lands = [finding()], False
    world.check("--apply")
    head = world.change()
    world.answer = [finding(OTHER_QUOTE, "pages/guide.md", broken_now=True)]
    code, output = world.check("--apply")
    assert (code, output["asked"], statuses(output), world.checks()["checked_commit"]) == (2, True, ["waiting", "messaged"], head)


@pytest.mark.parametrize("says, lands", [(0, True), (0, False), (2, True), (2, False), (1, False)])
def test_when_the_doc_cannot_be_read_after_the_comment_the_next_run_looks_for_it_first(world: World, says: int, lands: bool) -> None:
    world.answer, world.comment_exit, world.lands = [finding()], says, lands
    world.unreadable = lambda doc_id: "comment DOC_RULES" in world.log  # in this run
    code, output = world.check("--apply")
    assert (code, statuses(output), output["findings"][0]["tries"]) == (2, ["waiting"], 1)
    world.unreadable, world.comment_exit, world.lands = lambda doc_id: False, 0, True
    code, output = world.check("--apply")
    assert (code, statuses(output), output["findings"][0]["comment_id"]) == (0, ["posted"], "comment-1")
    assert (len(world.posted), len(world.comments()), len(world.asked)) == (1 if lands else 2, 1, 1)


@pytest.mark.parametrize("says", [0, 2])
@pytest.mark.parametrize("before_too, lands, calls", [(False, False, 3), (True, False, 1), (True, True, 1)])
def test_a_comment_whose_result_stays_unclear_fails_after_three_tries(world: World, says: int, before_too: bool, lands: bool, calls: int) -> None:
    """before_too: from the first comment on, the doc can't be read at all, so no run can look for the comment and none may post it again."""
    world.answer, world.comment_exit, world.lands = [finding()], says, lands
    world.unreadable = lambda doc_id: doc_id == "DOC_RULES" and (bool(world.posted) if before_too else "comment DOC_RULES" in world.log)
    for tries, status in ((1, "waiting"), (2, "waiting"), (3, "failed")):
        code, output = world.check("--apply")
        assert (code, statuses(output), output["findings"][0]["tries"]) == (2, [status], tries)
    world.unreadable = lambda doc_id: False
    assert (world.check("--apply")[1]["output_state"], len(world.posted), len(world.comments())) == ("current", calls, int(lands))


def test_a_doc_that_cannot_be_read_leaves_its_finding_waiting(world: World) -> None:
    world.answer = [finding()]
    world.unreadable = lambda doc_id: True
    code, output = world.check("--apply")
    assert (code, statuses(output), world.posted) == (2, ["waiting"], [])
    world.unreadable = lambda doc_id: False
    code, output = world.check("--apply")
    assert (code, statuses(output), len(world.comments()), len(world.asked)) == (0, ["posted"], 1, 1)


@pytest.mark.parametrize("dies, comments", [("before", 0), ("after", 1)])
def test_a_run_that_dies_while_posting_never_leads_to_a_second_comment(world: World, dies: str, comments: int) -> None:
    world.answer, world.dies = [finding(), finding(LINKED)], dies
    with pytest.raises(DiedError):
        world.check("--apply")
    world.capsys.readouterr()
    assert len(world.comments()) == comments
    world.dies = None
    for _ in range(2):
        assert world.check("--apply")[0] == 0
    assert len(world.comments()) == len(set(world.comments())) == 2
    assert [saved["status"] for saved in world.recorded()] == ["posted", "posted"]


def test_a_new_owner_does_not_lead_to_a_second_comment_after_a_run_that_died(world: World) -> None:
    world.answer, world.dies = [finding()], "after"
    with pytest.raises(DiedError):
        world.check("--apply")
    world.capsys.readouterr()
    world.dies = None
    for name in ("text", "header_before_first_hr"):
        world.docs["DOC_RULES"][name] = world.docs["DOC_RULES"][name].replace("tools_manager", "code_manager")
    code, output = world.check("--apply")
    assert (code, statuses(output), output["findings"][0]["comment_id"], len(world.comments())) == (0, ["posted"], "comment-1", 1)


def test_its_own_comment_counts_even_if_somebody_resolved_it_after_the_run_died(world: World) -> None:
    world.answer, world.dies = [finding()], "after"
    with pytest.raises(DiedError):
        world.check("--apply")
    world.capsys.readouterr()
    world.dies = None
    world.docs["DOC_RULES"]["comments"][0]["status"] = "RESOLVED"
    code, output = world.check("--apply")
    assert (code, statuses(output), output["findings"][0]["comment_id"], len(world.comments())) == (0, ["posted"], "comment-1", 1)


@pytest.mark.parametrize("status", ["OPEN", "RESOLVED"])
def test_a_comment_by_another_with_the_same_text_is_not_its_own(world: World, status: str) -> None:
    world.answer, world.lands = [finding()], False
    world.check("--apply")
    world.add_comment("DOC_RULES", world.posted[0][2], me=False, status=status)
    world.lands = True
    _, output = world.check("--apply")
    assert (statuses(output), output["findings"][0]["comment_id"], len(world.posted)) == (["posted"], "comment-2", 2)


@pytest.mark.parametrize("error", ["it is out of paper", "claude exit 1: no answer, then claude exit 2: no answer"])
def test_a_message_that_surely_did_not_arrive_is_sent_again_and_an_unclear_one_is_not(world: World, error: str) -> None:
    world.answer, world.message_exit, world.message_error = [finding(broken_now=True)], 1, error
    for tries, status in ((1, "waiting"), (2, "waiting"), (3, "failed")):
        code, output = world.check("--apply")
        assert (code, statuses(output), output["findings"][0]["tries"], len(world.messages)) == (2, [status], tries, tries)
    world.change()
    world.answer, world.message_exit = [finding(LINKED, broken_now=True)], 2
    code, output = world.check("--apply")
    assert (code, statuses(output), bool(output["findings"][0]["why"]), len(world.messages)) == (2, ["failed"], True, 4)
    world.message_exit = 0
    assert (world.check("--apply")[1]["output_state"], len(world.messages)) == ("current", 4)


@pytest.mark.parametrize("dies, sent", [("before", 1), ("after", 2)])
def test_a_message_is_never_lost_when_the_run_dies(world: World, dies: str, sent: int) -> None:
    world.answer, world.dies = [finding(broken_now=True)], dies
    with pytest.raises(DiedError):
        world.check("--apply")
    world.capsys.readouterr()
    world.dies = None
    assert statuses(world.check("--apply")[1]) == ["messaged"]
    assert (world.check("--apply")[1]["output_state"], len(world.messages)) == ("current", sent)


def test_it_only_reads_docs_and_adds_comments(world: World) -> None:
    world.answer = [finding(), finding(OTHER_QUOTE, "pages/guide.md"), finding(LINKED, broken_now=True)]
    texts = {doc_id: doc["text"] for doc_id, doc in world.docs.items()}
    repo = (world.git("status", "--porcelain"), world.git("show-ref"))
    world.check("--apply")
    assert len(world.posted) == 2 and {doc_id: doc["text"] for doc_id, doc in world.docs.items()} == texts
    assert (world.git("status", "--porcelain"), world.git("show-ref")) == repo


# The files, the config and the arguments (11.4)


@pytest.mark.parametrize("name", ["findings.json", "checks.json"])
@pytest.mark.parametrize("content", ["{", "5", '{"x": '])
def test_a_damaged_record_is_an_error_that_names_the_file(world: World, name: str, content: str) -> None:
    world.answer, world.lands = [finding()], False
    world.check("--apply")
    world.posted.clear()
    world.change()
    (world.home / name).write_text(content)
    code, output = world.check("--apply")
    assert (code, name in " ".join(output["reasons"]), world.posted, world.messages) == (2, True, [], [])
    assert (world.home / name).read_text() == content


@pytest.mark.parametrize("arguments, account", [((), "claude"), (("--account", "codex"), "codex")])
def test_the_account_comes_from_the_config_unless_it_is_given(world: World, arguments: tuple[str, ...], account: str) -> None:
    world.answer = [finding()]
    world.check("--apply", *arguments)
    assert {tuple(words[:2]) for words in world.gdocs} == {("--account", account)}


@pytest.mark.parametrize("content", [None, "{", "[]", '{"account": "claude"}'])
def test_a_config_that_cannot_be_used_is_an_error_and_nothing_is_posted(world: World, content: str | None) -> None:
    world.answer = [finding()]
    config = world.folder / "config.json"
    config.write_text(content) if content else config.unlink()
    code, _ = world.check("--apply")
    assert (code, world.posted, world.messages, world.recorded()) == (2, [], [], [])


@pytest.mark.parametrize("arguments, code", [(["--help"], 0), (["--dry-run", "--apply"], 2), (["--no-such-option"], 2)])
def test_help_and_a_bad_argument_print_no_json_and_do_nothing(world: World, arguments: list[str], code: int) -> None:
    with pytest.raises(SystemExit) as stopped:
        world.check(*arguments)
    assert stopped.value.code == code and "output_state" not in world.capsys.readouterr().out
    assert (world.log, world.posted, world.messages) == ([], [], [])


def test_the_command_runs_as_a_module() -> None:
    command = [sys.executable, "-m", "nn.pinfo.docs_system.documentation_expert.documentation_expert_check", "--help"]
    assert "--since" in subprocess.run(command, check=True, capture_output=True, text=True, timeout=60).stdout
