"""Tests of documentation_expert_ask and documentation_expert_refresh against sections 6 to 8 of docs_system__contract.

git runs for real on a test repo. claude and tmux are fakes that act as section 8 says.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from typing import Any

import pytest

from nn.pinfo.docs_system.documentation_expert import documentation_expert_ask, documentation_expert_refresh
from nn.pinfo.docs_system.documentation_expert.documentation_expert_shared import DOCUMENTATION_EXPERT_CONFIG, DocumentationExpertPaths

MANIFEST = "src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json"
RULES = "# Tool rules\n\n## 3. Exit Codes\n\nNo tool uses a **code above** 2,\nand it says \u201cwhy\u201d.\n"
FILES = {
    "AGENTS.md": "# Agents\n",
    ".agents/skills/merge/SKILL.md": "# Merge skill\n",
    "docs/rules.md": RULES,
    "docs/glossary.md": "# Glossary\n\n## Terms\n\nA page is a page. A new\\_page is a page.\n",
}
OUTSIDE = {"src/unlisted.md": "# Never read by the expert\n", "README.md": "# Never read by the expert\n"}
REPO = next(folder for folder in Path(__file__).resolve().parents if (folder / "pyproject.toml").is_file())
CLOCK = 1_800_000_000.0
CACHE_LASTS = 55 * 60
SAID = "claude is out of ink" + "." * 280  # exactly 300 characters
ERRORS = ["claude is out of paper", "the tray" + "." * 260 + "is empty"]
JOINED_ERRORS = "; ".join(ERRORS)  # exactly 300 characters
COMPACTED = json.dumps({"type": "system", "subtype": "compact_boundary"})


def cite(doc: str = "docs/rules.md", section: str = "3. Exit Codes", **quote: str) -> dict[str, str]:
    return {"doc": doc, "section": section, **quote}


def answer(kind: str = "answered", *citations: dict[str, str], **more: str) -> dict[str, Any]:
    return {"kind": kind, "answer": "Only 0, 1 and 2.", "citations": list(citations), **more}


class World:
    """A clone of NN, an expert's home, and claude's transcripts. run stands in for subprocess.run."""

    capsys: pytest.CaptureFixture[str]

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.repo, self.home, self.projects = folder / "NN", folder / "expert.home", folder / "projects"
        self.paths = DocumentationExpertPaths(home=self.home, repo=self.repo, claude_projects=self.projects)
        self.origin = folder / "origin.git"
        self.files: dict[str, str] = {}
        self.answer: Any = answer()
        self.asker: str | None = None  # the agent in whose tmux session the question is asked
        self.agent_name: str | None = None  # NN_AGENT_NAME
        self.agents = ["tools_manager", "docs_manager"]
        self.clock = CLOCK
        self.sessions = count(1)
        self.prompts: list[str] = []
        self.commands: list[list[str]] = []
        self.environments: list[dict[str, str]] = []
        self.spawned: list[list[str]] = []
        self.build_tokens = 200_000
        self.more_usage: dict[str, int] = {}  # tokens of the other kinds, for the calls that follow
        self.compact: str | None = None  # "build" or "copy"
        self.fails: str | None = None  # "build", "copy", or a program's name, which is then missing
        self.slow = False
        self.during_call: Callable[[], None] | None = None  # runs once, during the next call of claude

    def build_repos(self) -> None:
        subprocess.run(["git", "init", "-q", "--template=", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "init", "-q", "--template=", "-b", "main", str(self.repo)], check=True)
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "test")
        self.git("remote", "add", "origin", str(self.origin))
        self.commit({**FILES, **OUTSIDE})

    def copy_repos(self, built: World) -> None:
        shutil.copytree(built.origin, self.origin)
        shutil.copytree(built.repo, self.repo)
        config = self.repo / ".git/config"
        config.write_text(config.read_text().replace(str(built.origin), str(self.origin)))
        self.files = dict(built.files)

    def git(self, *arguments: str) -> str:
        return subprocess.run(["git", "-C", str(self.repo), *arguments], check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files: dict[str, str | None]) -> str:
        """Commits files (None deletes one) and a manifest of every file in docs/, and puts it all on origin/main."""
        for path, text in files.items():
            if text is None:
                (self.repo / path).unlink()
                del self.files[path]
            else:
                (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
                (self.repo / path).write_text(text, encoding="utf-8")
                self.files[path] = text
        listed = {path: {"applied_suggestion_ids": []} for path in sorted(self.files) if path.startswith("docs/")}
        (self.repo / MANIFEST).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / MANIFEST).write_text(json.dumps({"files": listed}))
        self.git("add", "-A")
        self.git("commit", "-qm", "x")
        self.git("push", "-q", "origin", "main")
        return self.git("rev-parse", "HEAD")

    @property
    def transcripts(self) -> Path:
        return self.projects / re.sub(r"[^A-Za-z0-9]", "-", str(self.home))

    def run(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[Any]:
        if command[0] == self.fails:
            raise FileNotFoundError(command[0])
        if command[0] == "git":
            return subprocess.run(command, check=False, **options)
        if command[0] == "tmux":
            assert self.asker
            return subprocess.CompletedProcess(command, 0, f"{self.asker}\n", "")
        assert command[0] == "claude"
        kind = "copy" if "--resume" in command else "build"
        self.commands.append(command)
        self.environments.append(options.get("env") or {})
        self.prompts.append(options["input"])
        if self.during_call:
            during, self.during_call = self.during_call, None
            during()
        if self.slow and kind == "copy":
            raise subprocess.TimeoutExpired(command, options["timeout"])
        if self.fails == kind == "copy":
            said = {"type": "result", "is_error": True, "result": f"{SAID}CUT OFF"}
            return subprocess.CompletedProcess(command, 1, json.dumps(said), "a mere note")
        if self.fails == kind:
            said = {"type": "result", "is_error": True, "result": " ", "errors": [*ERRORS[:-1], f"{ERRORS[-1]}CUT OFF"]}
            return subprocess.CompletedProcess(command, 1, json.dumps(said), "a mere note")
        session = f"session-{next(self.sessions)}"
        lines, usage = [], {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": self.build_tokens}
        if kind == "copy":
            assert "--fork-session" in command
            lines = (self.transcripts / f"{command[command.index('--resume') + 1]}.jsonl").read_text().splitlines()
            usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": self.build_tokens, "cache_creation_input_tokens": 0}
        model = command[command.index("--model") + 1] if "--model" in command else "claude-opus-5-6"
        usage |= self.more_usage
        lines.append(json.dumps({"type": "assistant", "message": {"id": f"synthetic-{session}", "model": "<synthetic>", "usage": {}}}))
        lines.append(json.dumps({"type": "assistant", "message": {"id": f"message-{session}", "model": model, "usage": usage}}))
        if self.compact == kind:
            lines.append(COMPACTED)
        self.transcripts.mkdir(parents=True, exist_ok=True)
        (self.transcripts / f"{session}.jsonl").write_text("\n".join(lines) + "\n")
        output = {"session_id": session, "is_error": False, "duration_ms": 1200, "structured_output": self.answer, "unknown": 1}
        return subprocess.CompletedProcess(command, 0, json.dumps(output), "")

    def output(self, code: int) -> tuple[int, dict[str, Any]]:
        captured = self.capsys.readouterr()
        output = json.loads(captured.out)
        assert (code == 2) == (output["output_state"] == "error")
        if code == 2:
            assert output["reasons"] and captured.err.strip() and "Traceback" not in captured.err
        return code, output

    def refresh(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        code = documentation_expert_refresh.main(list(arguments), paths=self.paths, run=self.run, environment={}, clock=lambda: self.clock)
        return self.output(code)

    def ask(self, *arguments: str, stdin: str = "") -> tuple[int, dict[str, Any]]:
        config = self.folder / "agents.json"
        config.write_text(json.dumps({"agents": {name: {} for name in self.agents}}))
        code = documentation_expert_ask.main(
            list(arguments),
            paths=self.paths,
            run=self.run,
            environment=({"TMUX_PANE": "%1"} if self.asker else {}) | ({} if self.agent_name is None else {"NN_AGENT_NAME": self.agent_name}),
            spawn=self.spawn,
            stdin=lambda: stdin,
            now=lambda: datetime.fromtimestamp(self.clock, UTC),
            agents_config=config,
        )
        code, output = self.output(code)
        logged = json.loads((self.home / "asks.jsonl").read_text(encoding="utf-8").rstrip("\n").split("\n")[-1])
        asker = self.asker if self.asker in self.agents and self.fails != "tmux" else None
        if self.asker is None and self.agent_name in ("nn-leader", *self.agents):
            asker = self.agent_name
        assert (logged["output_state"], logged["asker"], logged["answer"]) == (output["output_state"], asker, output.get("answer"))
        assert "asker" not in output
        return code, output

    def spawn(self, command: list[str], log: Path) -> None:
        self.spawned.append([str(part) for part in command])

    def everything_in_home(self) -> dict[str, bytes]:
        """All but empty files: a lock is no session or record."""
        files = [path for folder in (self.home, self.projects) for path in folder.rglob("*") if path.is_file()]
        return {str(path): path.read_bytes() for path in files if path.stat().st_size}

    def resumed(self) -> str:
        return self.commands[-1][self.commands[-1].index("--resume") + 1]


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> World:
    """Its repos are built once and never changed: each test works on a copy of its own, because copying is faster."""
    built = World(tmp_path_factory.mktemp("built"))
    built.build_repos()
    return built


@pytest.fixture
def world(built: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> World:
    world = World(tmp_path)
    world.capsys = capsys
    world.copy_repos(built)
    return world


@pytest.fixture
def expert(world: World) -> World:
    """A world whose expert has read today's files. Nothing has been asked yet."""
    assert world.refresh()[1]["output_state"] == "refreshed"
    world.commands.clear()
    world.prompts.clear()
    return world


# refresh (section 7)


def test_the_first_refresh_reads_every_file_and_the_next_finds_nothing_new(world: World) -> None:
    code, output = world.refresh()
    assert (code, output["output_state"], output["action"], output["corpus_commit"]) == (0, "refreshed", "rebuild", world.git("rev-parse", "HEAD"))
    assert "no warm session exists" in output["why"]
    (prompt,) = world.prompts
    assert all(text in prompt for text in FILES.values()) and "Never read by the expert" not in prompt
    code, output = world.refresh()
    assert (code, output["output_state"], output["action"], len(world.prompts)) == (0, "current", "current", 1)


def test_a_change_outside_the_reading_list_is_not_news(expert: World) -> None:
    read = expert.git("rev-parse", "HEAD")
    expert.commit({"src/unlisted.md": "# Changed\n"})
    _, output = expert.refresh()
    assert (output["output_state"], output["corpus_commit"], expert.prompts) == ("current", read, [])


def test_a_diff_gives_the_new_text_of_changed_files_and_the_names_of_deleted_ones(expert: World) -> None:
    renamed = {"docs/glossary.md": None, "docs/words.md": FILES["docs/glossary.md"]}
    commit = expert.commit({**renamed, "docs/rules.md": RULES + "\nA new line.\n", "docs/new.md": "# A new page\n"})
    code, output = expert.refresh()
    assert (code, output["output_state"], output["action"], output["corpus_commit"]) == (0, "refreshed", "diff", commit)
    assert sorted(output["changed_files"]) == ["A docs/new.md", "A docs/words.md", "D docs/glossary.md", "M docs/rules.md"]
    assert expert.resumed() == "session-1"
    (prompt,) = expert.prompts
    assert all(text in prompt for text in (RULES + "\nA new line.\n", "# A new page\n", FILES["docs/glossary.md"], "docs/glossary.md"))
    assert "# Merge skill" not in prompt


def test_after_a_diff_questions_go_to_the_newer_session(expert: World) -> None:
    expert.commit({"docs/rules.md": RULES + "More.\n"})
    expert.refresh()
    code, output = expert.ask("q")
    assert (code, output["stale_files"], expert.resumed()) == (0, [], "session-2")
    assert expert.refresh()[1]["output_state"] == "current"


def test_after_a_diff_citations_are_checked_against_the_new_files(expert: World) -> None:
    expert.commit({"docs/rules.md": RULES.replace("above** 2", "above** 7") + "A newer line.\n", "docs/glossary.md": None, "docs/words.md": "# Words\n"})
    expert.refresh()
    new, moved = cite(quote="A newer line."), cite("docs/words.md", "Words")
    replaced, deleted = cite(quote="No tool uses a code above 2"), cite("docs/glossary.md", "Terms", quote="A page is a page.")
    expert.answer = answer("answered", new, moved, replaced, deleted)
    _, output = expert.ask("q")
    assert [citation["verified"] for citation in output["citations"]] == [True, True, False, False]


def test_it_fetches_main_unless_told_not_to(expert: World, tmp_path: Path) -> None:
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(expert.origin), str(other)], check=True)
    (other / "AGENTS.md").write_text("# Agents, from elsewhere\n")
    commit = ["git", "-C", str(other), "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-qam", "x"]
    push = ["git", "-C", str(other), "push", "-q"]
    subprocess.run(commit, check=True)
    subprocess.run(push, check=True)
    head, seen = expert.git("rev-parse", "HEAD"), expert.git("rev-parse", "origin/main")
    assert expert.ask("--no-refresh", "q")[1]["stale_files"] == [] and expert.git("rev-parse", "origin/main") == seen
    assert expert.refresh("--no-fetch")[1]["output_state"] == "current"
    assert expert.refresh()[1]["changed_files"] == ["M AGENTS.md"]
    (other / ".agents/skills/merge/SKILL.md").write_text("# Merge skill, from elsewhere\n")
    subprocess.run(commit, check=True)
    subprocess.run(push, check=True)
    fetched = expert.git("rev-parse", "origin/main")
    for arguments in (("--no-fetch",), ("--dry-run",)):
        expert.refresh("--keep_warm", *arguments)
        assert expert.git("rev-parse", "origin/main") == fetched
    expert.refresh("--keep_warm")
    assert expert.git("rev-parse", "origin/main") == expert.git("ls-remote", "origin", "refs/heads/main").split()[0] != fetched
    assert expert.ask("--no-refresh", "q")[1]["stale_files"] == [".agents/skills/merge/SKILL.md"]
    assert (expert.git("rev-parse", "HEAD"), expert.git("status", "--porcelain")) == (head, "")
    assert (expert.repo / "AGENTS.md").read_text() == "# Agents\n"


def other_model(world: World) -> tuple[str, ...]:
    return ("--model", "claude-sonnet-5-6")


def asked_to_rebuild(world: World) -> tuple[str, ...]:
    return ("--rebuild",)


def other_instructions(world: World) -> tuple[str, ...]:
    """The session's record says that it was built with other instructions, or another reading list."""
    path = world.home / "state.json"
    state = json.loads(path.read_text())
    assert state["fingerprint"]
    path.write_text(json.dumps({**state, "fingerprint": "of-other-instructions"}))
    return ()


def compacted(world: World) -> tuple[str, ...]:
    with (world.transcripts / "session-1.jsonl").open("a") as transcript:
        transcript.write(COMPACTED + "\n")
    return ()


def too_much_changed(world: World) -> tuple[str, ...]:
    """About 500,000 tokens, which pass the limit only together with the 200,000 that the session holds."""
    world.commit({"docs/big.md": "word " * 250_000})
    return ()


def expired_cache(world: World) -> tuple[str, ...]:
    world.commit({"docs/rules.md": RULES + "More.\n"})
    world.clock += CACHE_LASTS
    return ()


@pytest.mark.parametrize(
    "cause, words",
    [
        (other_model, "reading list changed"),
        (other_instructions, "reading list changed"),
        (asked_to_rebuild, "--rebuild was given"),
        (compacted, "compacted"),
        (too_much_changed, "past 600000"),
        (expired_cache, "cache of the warm session has expired"),
    ],
)
def test_each_cause_of_a_rebuild(expert: World, cause: Callable[[World], tuple[str, ...]], words: str) -> None:
    arguments = cause(expert)
    before = expert.everything_in_home()
    code, planned = expert.refresh(*arguments, "--dry-run")
    assert (code, planned["output_state"], planned["action"], planned["changed"]) == (0, "refreshed", "rebuild", True)
    assert planned["planned_actions"] and expert.commands == [] and expert.everything_in_home() == before
    code, output = expert.refresh(*arguments)
    assert (code, output["output_state"], output["action"]) == (0, "refreshed", "rebuild")
    assert words in planned["why"] and words in output["why"]
    (command,) = expert.commands
    assert "--resume" not in command and "# Merge skill" in expert.prompts[0]


@pytest.mark.parametrize("first", ["refresh", "ask"])
def test_a_manifest_that_moved_rebuilds_once_and_stops_nothing(world: World, monkeypatch: pytest.MonkeyPatch, first: str) -> None:
    """As when its folder is renamed: the commit that the session has read doesn't hold the manifest's new path."""
    before = "old/docs_export_manifest.json"
    (world.repo / before).parent.mkdir()
    world.git("mv", MANIFEST, before)
    world.git("commit", "-qm", "x")
    world.git("push", "-q", "origin", "main")
    with monkeypatch.context() as earlier:
        earlier.setattr(documentation_expert_refresh, "DOCUMENTATION_EXPERT_CONFIG", replace(DOCUMENTATION_EXPERT_CONFIG, corpus_manifest=before))
        assert world.refresh()[1]["output_state"] == "refreshed"
    (world.repo / before).unlink()
    commit = world.commit({})
    code, output = world.refresh() if first == "refresh" else world.ask("q")
    assert (code, output["output_state"]) == (0, "refreshed" if first == "refresh" else "answered")
    code, output = world.refresh()
    assert (code, output["output_state"], output["corpus_commit"]) == (0, "current", commit)
    assert ["--resume" in command for command in world.commands].count(False) == 2


def test_a_model_is_not_remembered_by_a_later_refresh_but_is_used_by_ask(expert: World) -> None:
    expert.refresh("--model", "claude-sonnet-5-6")
    assert expert.ask("q")[1]["model"] == "claude-sonnet-5-6"
    _, output = expert.refresh()
    assert (output["action"], expert.ask("q")[1]["model"]) == ("rebuild", "claude-opus-5-6")


def test_a_dry_run_of_a_diff_or_a_first_build_changes_nothing(world: World) -> None:
    code, output = world.refresh("--dry-run")
    assert (code, output["output_state"], output["action"], output["changed"]) == (0, "refreshed", "rebuild", True)
    assert output["planned_actions"] and world.commands == [] and world.everything_in_home() == {}
    world.refresh()
    world.commit({"docs/rules.md": RULES + "More.\n"})
    before = world.everything_in_home()
    code, output = world.refresh("--dry-run")
    assert (code, output["output_state"], output["action"], output["changed"]) == (0, "refreshed", "diff", True)
    assert output["planned_actions"] and len(world.commands) == 1 and world.everything_in_home() == before


@pytest.mark.parametrize("arguments, fails", [((), "copy"), ((), "slow"), ((), "unusable"), (("--rebuild",), "build")])
def test_when_a_refresh_fails_the_old_session_still_answers(expert: World, arguments: tuple[str, ...], fails: str) -> None:
    expert.commit({"docs/rules.md": RULES.replace("above** 2", "above** 7")})
    expert.fails, expert.slow = fails, fails == "slow"
    if fails == "unusable":
        expert.answer = {}
    assert expert.refresh(*arguments)[0] == 2
    expert.fails, expert.slow, expert.answer = None, False, answer("answered", cite(quote="No tool uses a code above 2"))
    code, output = expert.ask("q", "--no-refresh")
    assert (code, output["stale_files"], expert.resumed()) == (0, ["docs/rules.md"], "session-1")
    assert output["citations"][0]["verified"] is True
    assert expert.refresh(*arguments)[1]["output_state"] == "refreshed"


@pytest.mark.parametrize("program", ["git", "claude"])
@pytest.mark.parametrize("command", ["ask", "refresh"])
def test_a_missing_program_is_an_error(world: World, program: str, command: str) -> None:
    world.fails = program
    assert (world.ask("q") if command == "ask" else world.refresh())[0] == 2


@pytest.mark.parametrize("command", ["ask", "refresh"])
def test_a_missing_clone_is_an_error(world: World, command: str) -> None:
    world.repo.rename(world.folder / "moved")
    assert (world.ask("q") if command == "ask" else world.refresh())[0] == 2


def test_a_fresh_build_that_is_compacted_is_an_error_for_refresh_and_for_ask(world: World) -> None:
    world.compact = "build"
    reasons = world.refresh()[1]["reasons"]
    for _ in range(2):
        code, output = world.ask("q")
        assert code == 2 and "answer" not in output
        assert any(reason in " ".join(output["reasons"]) for reason in reasons)
    assert all("--resume" not in command for command in world.commands)
    world.compact = None
    world.refresh("--rebuild")
    assert world.ask("q")[0] == 0


def test_a_compacted_build_is_not_built_again_until_the_files_change(world: World) -> None:
    world.compact = "build"
    reasons = world.refresh()[1]["reasons"]
    assert world.refresh() == (2, {**world.refresh()[1], "reasons": reasons}) and len(world.commands) == 1
    world.compact = None
    world.commit({"docs/glossary.md": None})
    assert world.refresh()[1]["action"] == "rebuild" and world.ask("q")[0] == 0


def test_when_the_copy_of_a_diff_is_compacted_the_same_refresh_rebuilds(expert: World) -> None:
    commit = expert.commit({"docs/rules.md": RULES + "More.\n"})
    expert.compact = "copy"
    code, output = expert.refresh()
    assert (code, output["output_state"], output["action"], output["corpus_commit"]) == (0, "refreshed", "rebuild", commit)
    assert "compacted" in output["why"] and "--resume" not in expert.commands[-1]
    expert.compact = None
    assert expert.ask("q")[1]["stale_files"] == [] and expert.resumed() == "session-3"


@pytest.mark.parametrize("tokens, warns", [(580_000, False), (620_000, True)])
def test_a_build_over_the_limit_warns_and_is_not_repeated(world: World, tokens: int, warns: bool) -> None:
    world.build_tokens = tokens
    code, output = world.refresh()
    assert (code, any("past the 600000-token rebuild line" in warning for warning in output["warnings"])) == (0, warns)
    assert world.refresh()[1]["output_state"] == "current" and len(world.commands) == 1


def test_a_change_of_the_manifest_alone_needs_no_call_to_claude(expert: World) -> None:
    manifest = json.loads((expert.repo / MANIFEST).read_text())
    (expert.repo / MANIFEST).write_text(json.dumps({**manifest, "new_field": 1}))
    expert.git("commit", "-qam", "x")
    expert.git("push", "-q", "origin", "main")
    expert.clock += CACHE_LASTS  # even an expired cache is no reason for a call
    code, output = expert.refresh()
    assert (code, output["output_state"], output["action"], output["changed_files"], expert.commands) == (0, "refreshed", "diff", [], [])
    assert output["corpus_commit"] == expert.git("rev-parse", "HEAD")
    assert expert.refresh()[1]["output_state"] == "current"


def test_claude_never_compacts_by_itself_and_has_no_tools(expert: World) -> None:
    expert.commit({"docs/rules.md": RULES + "More.\n"})
    expert.refresh()
    expert.ask("q")
    expert.clock += 45 * 60
    expert.refresh("--keep_warm")
    expert.refresh("--rebuild")
    assert [environment["DISABLE_AUTO_COMPACT"] for environment in expert.environments] == ["1"] * 5
    assert [("--strict-mcp-config" in command, command[command.index("--tools") + 1]) for command in expert.commands] == [(True, "")] * 4


def test_of_two_refreshes_at_once_the_second_is_busy(world: World) -> None:
    seen = []
    world.during_call = lambda: seen.append(world.refresh())
    assert world.refresh()[1]["output_state"] == "refreshed"
    ((code, output),) = seen
    assert (code, output["output_state"], len(world.commands)) == (1, "busy", 1)


def test_keep_warm_calls_claude_only_for_two_hours_after_an_ask_and_never_refreshes(expert: World) -> None:
    def keep_warm(minute: int, *arguments: str) -> tuple[str, bool]:
        expert.clock = CLOCK + minute * 60
        calls = len(expert.commands)
        code, output = expert.refresh("--keep_warm", *arguments)
        assert (code, output["output_state"]) == (0, "current")
        return output["action"], len(expert.commands) > calls

    def ask(minute: int) -> str | None:
        expert.clock = CLOCK + minute * 60
        return expert.ask("q")[1]["refresh_action"]

    assert keep_warm(45) == ("none", False)  # nobody has asked yet
    assert ask(50) is None
    assert keep_warm(89) == ("none", False)
    assert keep_warm(90, "--dry-run") == ("keep_warm", False)
    expert.fails = "copy"
    assert expert.refresh("--keep_warm")[0] == 2
    expert.fails = None
    assert keep_warm(90) == ("keep_warm", True)
    assert expert.resumed() == "session-1" and [path.stem for path in expert.transcripts.iterdir()] == ["session-1"]
    assert keep_warm(130) == ("keep_warm", True)
    assert keep_warm(171) == ("none", False)  # the last question was at 50
    assert ask(184) is None  # the call at 130 renewed the cache
    expert.commit({"docs/rules.md": RULES + "More.\n"})
    assert keep_warm(239) == ("none", False)  # too late: the cache has expired
    assert ask(239) == "rebuild"


def test_keep_warm_fetches_after_any_error_and_a_failed_fetch_changes_nothing_else(expert: World) -> None:
    newest = expert.commit({"src/unlisted.md": "# Changed\n"})

    def keep_warm(fetch_works: bool) -> tuple[int, dict[str, Any], str]:
        """The exit code, the output, and all reasons. The clone's origin/main starts one commit behind, and is newest if the fetch worked."""
        expert.git("update-ref", "refs/remotes/origin/main", "HEAD~1")
        expert.git("remote", "set-url", "origin", str(expert.origin if fetch_works else expert.folder / "nowhere"))
        code, output = expert.refresh("--keep_warm")
        assert (expert.git("rev-parse", "origin/main") == newest) is fetch_works
        return code, output, " ".join(output["reasons"])

    def result(output: dict[str, Any]) -> list[Any]:
        return [output.get(field) for field in ("action", "why", "changed", "cost_usd")]

    expert.ask("q")
    expert.clock += 45 * 60
    expert.fails = "copy"
    for fetch_works in (True, False):
        code, output, reasons = keep_warm(fetch_works)
        assert (code, output["changed"], "next ask rebuilds" in reasons, "fetch" in reasons) == (2, False, True, not fetch_works)
    expert.fails = None
    code, renewed, reasons = keep_warm(fetch_works=False)
    assert (code, renewed["action"], renewed["changed"], "fetch" in reasons) == (2, "keep_warm", True, True)
    code, not_due, _ = keep_warm(fetch_works=False)
    assert (code, not_due["action"]) == (2, "none")  # the call before renewed the cache, though its fetch failed
    code, output, _ = keep_warm(fetch_works=True)
    assert (code, result(output)) == (0, result(not_due))
    expert.clock += 45 * 60
    code, output, _ = keep_warm(fetch_works=True)
    assert (code, output["action"], output["cost_usd"]) == (0, "keep_warm", renewed["cost_usd"])
    (expert.home / "state.json").write_text("{")
    assert keep_warm(fetch_works=True)[0] == 2


@pytest.mark.parametrize("rebuild", [True, False])
def test_a_diff_or_a_rebuild_deletes_transcripts_over_an_hour_old_but_not_the_one_in_use(expert: World, rebuild: bool) -> None:
    ages = {expert.transcripts / "old.jsonl": 3700, expert.transcripts / "young.jsonl": 3500, expert.projects / "-another-folder" / "old.jsonl": 9000}
    for path, age in ages.items():
        path.parent.mkdir(exist_ok=True)
        path.touch()
        os.utime(path, (CLOCK - age, CLOCK - age))
    old, young, elsewhere = ages
    expert.refresh()
    assert old.exists()
    if rebuild:
        expert.refresh("--rebuild")
    else:
        expert.commit({"docs/rules.md": RULES + "More.\n"})
        expert.refresh()
    assert (old.exists(), young.exists(), elsewhere.exists()) == (False, True, True)
    assert expert.ask("q")[0] == 0 and expert.resumed() == "session-2"


@pytest.mark.parametrize("manifest", ["{", "[]", "{}", '{"files": null}', None])
def test_a_manifest_that_cannot_be_used_is_an_error(expert: World, manifest: str | None) -> None:
    path = expert.repo / MANIFEST
    path.write_text(manifest) if manifest else path.unlink()
    expert.git("commit", "-qam", "x")
    expert.git("push", "-q", "origin", "main")
    code, output = expert.refresh()
    assert (code, expert.commands) == (2, [])
    assert manifest is None or "isn't a docs export manifest" in " ".join(output["reasons"])


def test_a_failed_fetch_or_a_damaged_record_is_named(expert: World) -> None:
    expert.git("remote", "set-url", "origin", str(expert.folder / "nowhere"))
    assert "fetch" in " ".join(expert.refresh()[1]["reasons"])
    expert.clock += CACHE_LASTS
    code, output = expert.ask("q")  # goes on with the origin/main that the clone has
    assert (code, output["refresh_action"]) == (0, "rebuild") and "fetch" in " ".join(output["warnings"])
    for damaged in ("{", "{}"):
        (expert.home / "state.json").write_text(damaged)
        code, output = expert.refresh("--no-fetch")
        assert code == 2 and "--rebuild" in " ".join(output["reasons"])
    assert expert.refresh("--no-fetch", "--rebuild")[1]["output_state"] == "refreshed"


# ask (section 6)


def no_session(world: World) -> None:
    world.fails = "build"


def failed_question(world: World) -> None:
    world.refresh()
    world.fails = "copy"


def slow_question(world: World) -> None:
    world.refresh()
    world.slow = True


def no_answer(world: World) -> None:
    world.refresh()
    world.answer = None


def compacted_session(world: World) -> None:
    world.refresh()
    compacted(world)
    world.fails = "build"


def compacted_copy(world: World) -> None:
    world.refresh()
    world.compact = "copy"


def compacted_build(world: World) -> None:
    world.compact = "build"


def damaged_record(world: World) -> None:
    world.refresh()
    (world.home / "state.json").write_text("{")


def no_git(world: World) -> None:
    world.fails = "git"


def failed_git(world: World) -> None:
    world.refresh()
    world.git("update-ref", "-d", "refs/remotes/origin/main")


@pytest.mark.parametrize(
    "cause, words",
    [
        (no_session, JOINED_ERRORS),
        (failed_question, SAID),
        (slow_question, "no answer within 5s"),
        (no_answer, "no structured answer"),
        (compacted_session, JOINED_ERRORS),  # why the rebuild failed
        (compacted_copy, "compacted"),
        (compacted_build, "compacted"),
        (damaged_record, "--rebuild"),
        (no_git, ""),
        (failed_git, ""),
    ],
)
def test_every_error_says_why_and_to_search_the_files(world: World, cause: Callable[[World], None], words: str) -> None:
    world.asker = "tools_manager"
    cause(world)
    code, output = world.ask("--timeout", "5", "q")
    reasons = " ".join(output["reasons"])
    assert code == 2
    assert "Search the docs yourself" in reasons and "grep -ril --include='*.md' -e WORD ~/NN/*.md ~/NN/src/nn ~/NN/.agents/skills/merge" in reasons
    assert words in reasons
    assert f"{JOINED_ERRORS}C" not in reasons and f"{SAID}C" not in reasons  # not a character more than 300


@pytest.mark.parametrize("kind, code, state", [("answered", 0, "answered"), ("not-in-docs", 1, "not_in_docs"), ("docs-conflict", 1, "docs_conflict")])
def test_each_kind_of_answer(expert: World, kind: str, code: int, state: str) -> None:
    expert.answer = answer(kind, cite(), **({"conflict": "One says 2, one says 3."} if kind == "docs-conflict" else {}))
    result, output = expert.ask("Which codes?")
    assert (result, output["output_state"], output["answer"], output["question"]) == (code, state, "Only 0, 1 and 2.", "Which codes?")
    assert output.get("conflict") == ("One says 2, one says 3." if kind == "docs-conflict" else None)
    why = {"not-in-docs": "the docs don't answer this", "docs-conflict": "the docs disagree with themselves"}
    assert output["reasons"] == [] if kind == "answered" else why[kind] in output["reasons"][0]
    assert (output["corpus_commit"], output["model"], output["duration_ms"]) == (expert.git("rev-parse", "HEAD"), "claude-opus-5-6", 1200)
    assert (output["fork_session_id"], output["refresh_action"], output["stale_files"]) == ("session-2", None, [])
    assert expert.resumed() == "session-1"


@pytest.mark.parametrize("question", ["-x is what?", "--rebuild", 'He said "no"\nand `why`; $HOME \u00e9', "  two  spaces "])
def test_a_question_reaches_the_expert_as_it_is(expert: World, question: str) -> None:
    expert.ask("-", stdin=question)
    assert question.strip() in expert.prompts[0]
    expert.ask("--", question)
    assert question.strip() in expert.prompts[1]


@pytest.mark.parametrize("arguments, stdin", [(("",), ""), ((" \n",), ""), (("-",), " \n")])
def test_a_blank_question_is_an_error(expert: World, arguments: tuple[str, ...], stdin: str) -> None:
    expert.asker = "tools_manager"
    code, output = expert.ask(*arguments, stdin=stdin)
    assert (code, expert.commands) == (2, [])
    assert "blank" in " ".join(output["reasons"])


@pytest.mark.parametrize(
    "citation, why_not",
    [
        (cite(quote="No tool uses a code above 2"), None),
        (cite(quote='no TOOL uses   a code\nabove 2, and it says "why".'), None),
        (cite(section="Nowhere", quote="Every tool"), "does not contain the quote"),
        (cite(quote="Every tool uses a code above 2"), "does not contain the quote"),
        (cite(quote="...tool uses a code above..."), None),
        (cite(quote="\u00a0...\ttool uses a code above\t...\u00a0"), None),
        (cite(quote="No tool uses a cod"), "does not contain the quote"),
        (cite(quote="o tool uses a code..."), "does not contain the quote"),
        (cite(), None),
        (cite("./docs/rules.md"), None),
        (cite("docs/glossary.md", "Terms", quote="A new_page is a page"), None),
        (cite(section="4. Something Else"), "no quote to check"),
        (cite("docs/missing.md", quote="No tool uses a code above 2"), "not in the corpus"),
        (cite("src/unlisted.md", quote="Never read by the expert"), "not in the corpus"),
        (cite("src/unlisted.md", "Never read by the expert"), "not in the corpus"),
        (cite("../NN/docs/rules.md", quote="No tool uses a code above 2"), "not in the corpus"),
    ],
)
def test_a_citation_is_verified_only_if_the_expert_read_it_there(expert: World, citation: dict[str, str], why_not: str | None) -> None:
    expert.answer = answer("answered", citation, cite("AGENTS.md", "Agents"))
    code, output = expert.ask("q")
    first, second = output["citations"]
    assert (code, first["verified"], second["verified"]) == (0, why_not is None, True)
    assert {name: first[name] for name in citation} == citation
    if why_not is None:
        assert output["warnings"] == []
    else:
        (warning,) = output["warnings"]
        assert all(words in warning for words in ("unverified citation", citation["doc"], why_not))
        assert why_not != "does not contain the quote" or "Look in that doc" in warning


def test_a_citation_of_a_file_that_is_no_md_file_needs_its_exact_words(expert: World) -> None:
    code_file = "docs/review.py"
    expert.commit({code_file: "# MAX_ROUNDS\nMAX_ROUNDS = 3\nprint(args, 2 ** 3)\n"})
    expert.refresh()
    verified = {"MAX_ROUNDS = 3": True, "MAX_ROUNDS = 3.": True, "**": True, "...\targs\u00a0...": True}
    verified |= dict.fromkeys(("max_rounds = 3", "`MAX_ROUNDS` = 3", "*args", "`args`"), False)
    expert.answer = answer("answered", *(cite(code_file, "MAX_ROUNDS", quote=quote) for quote in verified))
    assert {citation["quote"]: citation["verified"] for citation in expert.ask("q")[1]["citations"]} == verified
    expert.answer = answer("answered", cite(code_file, "MAX_ROUNDS"))
    output = expert.ask("q")[1]
    (warning,) = output["warnings"]
    assert output["citations"][0]["verified"] is False and "unverified citation" in warning and "no quote to check" in warning


def test_a_citation_is_checked_against_what_the_expert_read_not_against_newer_text(expert: World) -> None:
    expert.answer = answer("answered", cite(quote="No tool uses a code above 2"))
    expert.commit({"docs/rules.md": "# All new\n"})
    assert expert.ask("--no-refresh", "q")[1]["citations"][0]["verified"] is True


def test_an_ask_refreshes_first_and_if_that_fails_the_old_session_answers(expert: World) -> None:
    expert.commit({"docs/rules.md": RULES + "More.\n", "docs/glossary.md": None, "docs/new.md": "# New\n", "src/unlisted.md": "x\n"})
    expert.clock += CACHE_LASTS  # so the refresh is a rebuild, which can fail without the question
    expert.fails = "build"
    for arguments, failed in (((), True), (("--no-refresh",), False)):
        code, output = expert.ask(*arguments, "q")
        assert (code, sorted(output["stale_files"]), expert.resumed()) == (0, ["docs/glossary.md", "docs/new.md", "docs/rules.md"], "session-1")
        assert output["refresh_action"] is None and "refresh_cost_usd" not in output
        assert any(JOINED_ERRORS in warning for warning in output["warnings"]) is failed
    expert.fails = None
    code, output = expert.ask("q")
    assert (code, output["stale_files"], output["warnings"], output["refresh_action"]) == (0, [], [], "diff")  # the questions renewed the cache
    assert output["refresh_cost_usd"] > 0 and expert.resumed() != "session-1" and expert.spawned == []


@pytest.mark.parametrize("cause, action", [("no session", "rebuild"), ("changed files", "diff"), ("expired cache", "rebuild")])
def test_of_two_asks_at_once_only_one_refreshes_and_both_answer_from_the_new_session(
    world: World, monkeypatch: pytest.MonkeyPatch, cause: str, action: str
) -> None:
    if cause != "no session":
        world.refresh()
    if cause == "changed files":
        world.commit({"docs/rules.md": RULES + "More.\n"})
    if cause == "expired cache":
        world.clock += CACHE_LASTS
    world.commands.clear()

    def ask() -> None:
        documentation_expert_ask.main(
            ["q"], paths=world.paths, run=world.run, environment={}, spawn=world.spawn, now=lambda: datetime.fromtimestamp(world.clock, UTC)
        )

    second = threading.Thread(target=ask, daemon=True)
    met_the_lock = threading.Event()
    real_flock = fcntl.flock

    def watched_flock(file: Any, operation: int) -> None:
        """Tells when the second ask finds a lock held, whether or not it then waits for it."""
        if threading.current_thread() is not second or operation & fcntl.LOCK_UN:
            return real_flock(file, operation)
        try:
            real_flock(file, operation | fcntl.LOCK_NB)
        except BlockingIOError:
            met_the_lock.set()
            real_flock(file, operation)

    monkeypatch.setattr(fcntl, "flock", watched_flock)

    def ask_again() -> None:
        second.start()
        met_the_lock.wait(timeout=30)

    world.during_call = ask_again  # the first call is the refresh of the first ask
    ask()
    second.join(timeout=30)
    assert met_the_lock.is_set() and not second.is_alive()
    logged = [json.loads(line) for line in (world.home / "asks.jsonl").read_text().splitlines()]
    assert [line["output_state"] for line in logged] == ["answered", "answered"]
    assert sorted(line["refresh_action"] or "" for line in logged) == ["", action]
    _refresh, *questions = world.commands
    new_session = "session-1" if cause == "no session" else "session-2"
    assert [command[command.index("--resume") + 1] for command in questions] == [new_session] * 2


@pytest.mark.parametrize("asker, agents", [("tools_manager", ["tools_manager"]), ("tools_manager", []), (None, ["tools_manager"])])
@pytest.mark.parametrize("kind", ["not-in-docs", "docs-conflict"])
def test_an_open_question_goes_to_the_manager_with_what_was_found(expert: World, kind: str, asker: str | None, agents: list[str]) -> None:
    expert.answer = answer(kind, cite(), **({"conflict": "One says 2."} if kind == "docs-conflict" else {}))
    expert.asker, expert.agents = asker, agents
    code, output = expert.ask("Where do logs go?")
    assert (code, output["passed_on"], len(expert.spawned)) == (1, True, 1)
    _python, *options, message = expert.spawned[0]  # Python's path holds the worktree's name, which can be an agent's
    assert "docs_manager" in options
    found = ["Only 0, 1 and 2.", "docs/rules.md", "3. Exit Codes", *(["One says 2."] if kind == "docs-conflict" else [])]
    assert all(part in message for part in ("Where do logs go?", *found))
    will_come = asker in agents
    assert ("tools_manager" in message) is will_come
    assert ("will message you" in output["reasons"][-1], "You will get no message" in output["reasons"][-1]) == (will_come, not will_come)


def test_a_question_is_not_passed_on_when_answered_or_unwanted_or_the_managers_own(expert: World) -> None:
    assert expert.ask("q")[1]["passed_on"] is False
    expert.answer, expert.asker = answer("not-in-docs"), "tools_manager"
    assert expert.ask("--no-pass-on", "q")[1]["passed_on"] is False
    expert.asker = "docs_manager"
    output = expert.ask("q")[1]
    assert output["passed_on"] is False and "Settle it" in output["reasons"][-1]
    assert expert.spawned == []


@pytest.mark.parametrize(
    "in_tmux, agent_name, asker",
    [
        (None, "nn-leader", "nn-leader"),
        (None, "tools_manager", "tools_manager"),
        (None, "someone", None),
        (None, "", None),
        ("tools_manager", "nn-leader", "tools_manager"),
    ],
)
def test_without_a_tmux_pane_the_asker_is_the_agent_that_the_environment_names(expert: World, in_tmux: str | None, agent_name: str, asker: str | None) -> None:
    expert.answer, expert.asker, expert.agent_name = answer("not-in-docs"), in_tmux, agent_name
    code, output = expert.ask("q")  # which also checks the asker in the log line
    assert (code, output["passed_on"], len(expert.spawned)) == (1, True, 1)
    assert [name for name in ("nn-leader", "tools_manager", "someone") if name in expert.spawned[0][-1]] == ([asker] if asker else [])
    assert ("will message you" in output["reasons"][-1]) is (asker is not None)


def test_without_tmux_the_asker_is_told_that_no_message_comes(expert: World) -> None:
    expert.answer, expert.asker, expert.fails = answer("not-in-docs"), "tools_manager", "tmux"
    code, output = expert.ask("q")
    assert (code, output["passed_on"]) == (1, True) and "You will get no message" in output["reasons"][-1]


@pytest.mark.parametrize("error", [OSError("no more processes"), ValueError("embedded null byte")])
def test_an_answer_stands_when_it_cannot_be_passed_on(expert: World, error: Exception) -> None:
    def broken(command: list[str], log: Path) -> None:
        raise error

    expert.answer, expert.asker, expert.spawn = answer("not-in-docs"), "tools_manager", broken
    code, output = expert.ask("q")
    assert (code, output["output_state"], output["answer"], output["passed_on"]) == (1, "not_in_docs", "Only 0, 1 and 2.", False)
    assert "Couldn't pass it on" in output["reasons"][-1]


def test_an_ask_without_a_session_builds_one_first_and_says_so(world: World) -> None:
    code, output = world.ask("--no-refresh", "q")
    assert (code, output["output_state"], len(world.commands), world.resumed()) == (0, "answered", 2, "session-1")
    assert output["refresh_action"] == "rebuild"
    assert world.ask("q")[1]["refresh_action"] is None and len(world.commands) == 3


def test_an_ask_of_a_session_with_other_instructions_builds_a_new_one_first_on_the_default_model(expert: World) -> None:
    expert.refresh("--model", "claude-sonnet-5-6")
    other_instructions(expert)
    expert.commands.clear()
    code, output = expert.ask("--no-refresh", "q")
    assert (code, output["output_state"], len(expert.commands), expert.resumed()) == (0, "answered", 2, "session-3")
    assert (output["refresh_action"], output["model"]) == ("rebuild", "claude-opus-5-6")


def test_an_ask_rebuilds_on_the_new_default_model_when_the_default_changes(expert: World, monkeypatch: pytest.MonkeyPatch) -> None:
    changed = replace(DOCUMENTATION_EXPERT_CONFIG, default_model="claude-sonnet-5-6")
    for module in (documentation_expert_ask, documentation_expert_refresh):
        monkeypatch.setattr(module, "DOCUMENTATION_EXPERT_CONFIG", changed)
    code, output = expert.ask("q")
    assert (code, output["refresh_action"], output["model"], expert.resumed()) == (0, "rebuild", "claude-sonnet-5-6", "session-2")
    assert expert.ask("q")[1]["refresh_action"] is None


def test_ask_gives_its_own_timeout_to_the_question_and_600_seconds_to_a_build(world: World) -> None:
    limits = []
    run = world.run

    def note(command: list[str], **options: Any) -> subprocess.CompletedProcess[Any]:
        if command[0] == "claude":
            limits.append(options["timeout"])
        return run(command, **options)

    world.run = note  # type: ignore[method-assign]
    world.ask("--timeout", "7", "q")
    world.ask("q")
    assert limits == [600, 7, 180]


@pytest.mark.parametrize("bad", [None, {}, "text", {"kind": "maybe", "answer": "x", "citations": []}, {"kind": "answered", "citations": []}])
def test_an_answer_that_is_missing_or_unusable_is_an_error(expert: World, bad: Any) -> None:
    expert.answer = bad
    assert expert.ask("q")[0] == 2
    assert expert.spawned == []


@pytest.mark.parametrize("command", ["ask", "refresh"])
def test_an_unexpected_failure_is_an_error_like_any_other(expert: World, command: str) -> None:
    def explode(arguments: list[str], **options: Any) -> subprocess.CompletedProcess[Any]:
        raise RuntimeError("kaboom")

    expert.run = explode  # type: ignore[method-assign]
    code, output = expert.ask("q") if command == "ask" else expert.refresh()
    assert code == 2 and "kaboom" in " ".join(output["reasons"])
    assert command == "refresh" or "Search the docs yourself" in " ".join(output["reasons"])


def test_a_compacted_session_or_copy_never_answers(expert: World) -> None:
    expert.compact = "copy"
    assert "answer" not in expert.ask("q")[1]
    expert.compact = None
    assert expert.ask("q")[0] == 0
    compacted(expert)
    asked = len(expert.commands)
    code, output = expert.ask("q", "--no-refresh")
    assert code == 2 and "answer" not in output and len(expert.commands) == asked
    code, output = expert.ask("q")
    assert (code, output["refresh_action"]) == (0, "rebuild") and expert.resumed() != "session-1"


def test_a_question_costs_only_itself_and_leaves_no_transcript(expert: World) -> None:
    costs = []
    for tokens in (100_000, 200_000):
        expert.build_tokens = tokens
        costs.append(expert.ask("q")[1]["cost_usd"])
    assert 0 < costs[0] and costs[1] == pytest.approx(2 * costs[0], rel=0.01)
    for kind in ("input_tokens", "output_tokens"):
        expert.more_usage = {kind: 100_000}
        assert expert.ask("q")[1]["cost_usd"] > costs[1]
    assert [path.stem for path in expert.transcripts.iterdir()] == ["session-1"]
    kept = expert.ask("--keep-transcript", "q")[1]["fork_session_id"]
    assert (expert.transcripts / f"{kept}.jsonl").exists()


def test_the_cost_is_null_when_the_models_price_is_unknown(expert: World) -> None:
    expert.refresh("--model", "claude-of-tomorrow")
    code, output = expert.ask("q")
    assert (code, output["model"], output["cost_usd"]) == (0, "claude-of-tomorrow", None)


def test_each_question_is_logged_once_and_each_conflict_once(expert: World) -> None:
    both = (cite(), cite("docs/glossary.md", "Terms"))
    for citations in (both, both, (cite(), cite("AGENTS.md", "Agents"))):
        expert.answer = answer("docs-conflict", *citations, conflict="They disagree.")
        expert.ask("q")
    expert.answer, expert.asker = {**answer(), "answer": 'Two "lines":\n caf\u00e9'}, "tools_manager"
    expert.ask("the last one")
    lines = (expert.home / "asks.jsonl").read_text().splitlines()
    last = json.loads(lines[-1])
    assert (len(lines), last["question"], last["asker"], last["answer"]) == (4, "the last one", "tools_manager", 'Two "lines":\n caf\u00e9')
    assert len((expert.home / "conflicts.jsonl").read_text().splitlines()) == 2


def test_ask_changes_nothing_in_the_repo(expert: World) -> None:
    before = (expert.git("status", "--porcelain", "--ignored"), expert.git("show-ref"))
    expert.ask("q")
    assert (expert.git("status", "--porcelain", "--ignored"), expert.git("show-ref")) == before


# The commands' arguments, and as real processes with the default paths


@pytest.mark.parametrize("module, question", [(documentation_expert_ask, ["q"]), (documentation_expert_refresh, [])])
@pytest.mark.parametrize(
    "arguments, code, named", [(["--help"], 0, ""), (["--no-such-option"], 2, "--no-such-option"), (["--expert", "documentation"], 2, "--expert")]
)
def test_help_exits_0_and_a_bad_argument_2_with_no_json(
    module: Any,
    question: list[str],
    arguments: list[str],
    code: int,
    named: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    for name in ("HOME", "PATH"):  # so that a command which goes on by mistake finds no real session and no claude
        monkeypatch.setenv(name, str(tmp_path))
    with pytest.raises(SystemExit) as stopped:
        module.main([*arguments, *question])
    captured = capsys.readouterr()
    assert stopped.value.code == code and named in captured.err
    assert bool(captured.out) is (code == 0) and not captured.out.startswith("{")


@pytest.mark.parametrize("argument", ["--help", "--no-such-option"])
def test_the_usage_line_and_the_help_name_ask_docs_instead_of_the_long_command(argument: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        documentation_expert_ask.main([argument])
    shown = "".join(capsys.readouterr())
    (usage,) = [line for line in shown.splitlines() if line.startswith("usage:")]
    assert "ask_docs" in usage and "documentation_expert_ask" not in usage and "python -m" not in shown


FAKE_CLAUDE = """#!{python}
import json, os, pathlib, re, sys
sys.stdin.buffer.read()
folder = pathlib.Path.home() / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", os.getcwd())
folder.mkdir(parents=True, exist_ok=True)
session = "copy" if "--resume" in sys.argv else "first"
usage = dict.fromkeys(["input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"], 1)
line = {{"type": "assistant", "message": {{"id": session, "model": "claude-opus-5-6", "usage": usage}}}}
(folder / (session + ".jsonl")).write_text(json.dumps(line) + "\\n")
answer = {{"kind": "answered", "answer": "Yes.", "citations": []}}
print(json.dumps({{"session_id": session, "is_error": False, "duration_ms": 1, "structured_output": answer}}))
"""


def test_the_commands_as_real_processes_use_the_promised_places(world: World, tmp_path: Path) -> None:
    expert_home = tmp_path / "user/.local/state/nn-agents/documentation-expert"
    home, programs = tmp_path / "user", tmp_path / "programs"
    home.mkdir()
    programs.mkdir()
    (home / "NN").symlink_to(world.repo)
    (programs / "claude").write_text(FAKE_CLAUDE.format(python=sys.executable))
    (programs / "claude").chmod(0o755)
    environment = {name: value for name, value in os.environ.items() if name != "TMUX_PANE"}
    environment |= {"HOME": str(home), "PATH": f"{programs}{os.pathsep}{os.environ['PATH']}"}
    outputs = []
    not_utf8 = "Is \udcff a code?"  # the byte 0xFF, as Python has it in an argument
    for command in (["refresh"], ["ask", "--no-refresh", "q"], ["ask", "--no-refresh", not_utf8]):
        module = f"nn.pinfo.docs_system.documentation_expert.documentation_expert_{command[0]}"
        call = [sys.executable, "-m", module, *command[1:]]
        done = subprocess.run(call, check=False, cwd=REPO, env=environment, capture_output=True, timeout=60)
        outputs.append(json.loads(done.stdout.decode("utf-8")))
        assert done.returncode == (2 if outputs[-1]["output_state"] == "error" else 0)
        assert (expert_home / "state.json").exists()
    assert [output["output_state"] for output in outputs[:2]] == ["refreshed", "answered"]
    assert outputs[2]["output_state"] in ("answered", "error")  # never that the docs don't say
    assert outputs[1]["warnings"] == []  # it built no second session
    (log,) = (home / ".local/state/nn-agents").rglob("asks.jsonl")
    assert log.parent == expert_home
    assert [json.loads(line)["question"] for line in log.read_text(encoding="utf-8").splitlines()] == ["q", not_utf8]


def test_the_files_that_the_expert_reads_by_name_are_in_the_repo() -> None:
    assert all((REPO / path).is_file() for path in ("AGENTS.md", ".agents/skills/merge/SKILL.md", MANIFEST))
