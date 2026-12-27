"""git_and_github__contract, section 4, "A trial of three rules". Delete this file together with the trial."""

import hashlib
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.design_to_main.git_and_github.task_to_pull_request.task_to_pull_request import run_task_to_pull_request_cli
from nn.design_to_main.git_and_github.tests.scratch_repo_copy__common import copy_scratch_repos

ME = "tools_manager"
URL = "https://github.com/nedsnodes/NN/pull/7"
SHOW, HIDE = '{"show_rules": true}', '{"show_rules": false}'


def half_of(session: str) -> str:
    return "no_rules" if hashlib.sha256(f"code_writer_rules_trial:{session}".encode()).digest()[0] % 2 else "rules"


SESSIONS = [f"6f1c2a52-0000-4000-8000-{number:012}" for number in range(20)]
SEES = next(session for session in SESSIONS if half_of(session) == "rules")
SEES_NOT = next(session for session in SESSIONS if half_of(session) == "no_rules")
BOTH = pytest.mark.parametrize("session", [SEES, SEES_NOT], ids=["one", "other"])


class Box:
    """A scratch home with GitHub's repo, the shared checkout, ME's worktree and the folder that holds the settings and the log."""

    def __init__(self, home: Path, monkeypatch, capsys):
        for key in [key for key in os.environ if key.startswith("GIT_") and key != "GIT_CONFIG_SYSTEM"]:
            monkeypatch.delenv(key)
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / "gitconfig"))
        (home / "gitconfig").write_text("[user]\n\tname = nn-claude\n\temail = t@example.invalid\n[init]\n\tdefaultBranch = main\n")
        self.home, self.capsys, self.nn, self.worktree = home, capsys, home / "NN", home / "NN-worktrees" / ME
        self.folder = home / ".local/state/nn-agents/code-review/code_writer_rules_trial"
        self.settings, self.log = self.folder / "trial.json", self.folder / "draws.jsonl"
        self.body = home / "body.md"
        self.body.write_text("why\n")
        self.open_prs, self.failing, self.errors = [], None, ""

    def build(self) -> None:
        self.git(self.home, "init", "-q", "--template=", "--bare", "origin.git")
        self.git(self.home, "clone", "-q", "--template=", str(self.home / "origin.git"), str(self.nn))
        self.commit(self.nn, "f")
        self.git(self.nn, "push", "-q", "-u", "origin", "main")
        self.git(self.nn, "worktree", "add", "-q", "--detach", str(self.worktree))

    def git(self, cwd: Path, *arguments: str) -> None:
        subprocess.run(["git", *arguments], cwd=cwd, capture_output=True, check=True)

    def commit(self, cwd: Path, name: str) -> None:
        (cwd / name).write_text("x\n")
        self.git(cwd, "add", name)
        self.git(cwd, "commit", "-qm", name)

    def set_up(self, settings: str) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        self.settings.write_text(settings)

    def run(self, command, **options):
        if command[0] == "git":
            return subprocess.run(command, **options)  # noqa: PLW1510 - the tool passes check
        if self.failing and command[: len(self.failing)] == self.failing:
            return subprocess.CompletedProcess(command, 1, "", "boom")
        if command[:3] == ["gh", "pr", "list"]:
            answer = json.dumps(self.open_prs if "--head" in command else [])
        else:
            answer = {"api": "nn-claude", "pr": URL}.get(command[1], "")
        return subprocess.CompletedProcess(command, 0, answer, "")

    def tool(self, *arguments: str, session: str | None = SEES, agent: str | None = ME, cwd: Path | None = None, platform: str = "linux"):
        environment = {"NN_AGENT_NAME": agent, "CLAUDE_CODE_SESSION_ID": session}
        environment = {name: value for name, value in environment.items() if value is not None}
        self.capsys.readouterr()
        code = run_task_to_pull_request_cli(list(arguments), cwd or self.worktree, self.home, environment, self.run, platform)
        printed = self.capsys.readouterr()
        self.errors = printed.err
        for word in ("trial", "no_rules"):
            assert word not in printed.out.lower() and word not in printed.err.lower()
        return code, json.loads(printed.out)

    def start(self, *more: str, **options):
        return self.tool("start", "fix", *more, **options)

    def open(self, *more: str, **options):
        return self.tool("open", "--title", "T", "--body-file", str(self.body), *more, **options)

    def lines(self) -> list[dict]:
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("built")


@pytest.fixture
def box(tmp_path_factory, built, monkeypatch, capsys) -> Box:
    if not any(built.iterdir()):
        Box(built, monkeypatch, capsys).build()
    home = tmp_path_factory.mktemp("home")  # tmp_path would hold the test's name, which the tool may print
    copy_scratch_repos(built, home)
    return Box(home, monkeypatch, capsys)


@pytest.mark.parametrize("session", SESSIONS[:8])
def test_the_session_decides_the_half_and_start_shows_the_rules_to_one_half(box, session):
    box.set_up(SHOW)
    code, result = box.start(session=session)
    assert (code, result["output_state"], result["changed"], result["warnings"]) == (0, "started", True, [])
    [line] = box.lines()
    now, sees = datetime.now(UTC), half_of(session) == "rules"
    time = datetime.fromisoformat(line.pop("time"))
    assert time.utcoffset() == timedelta(0) and now - timedelta(minutes=5) < time <= now
    expected = {"command": "start", "agent": ME, "branch": f"{ME}/fix", "session_id": session, "half": half_of(session), "shown": sees}
    assert line == expected
    assert ("before_review" in result) is sees
    if sees:
        assert isinstance(result["before_review"], str) and result["before_review"].strip()


@BOTH
def test_every_run_appends_a_line_and_only_start_shows_the_rules(box, session):
    box.set_up(SHOW)
    results = [box.start(session=session)[1], box.start(session=session)[1]]  # the second only resumes the branch
    box.commit(box.worktree, "mine")
    results.append(box.open(session=session)[1])
    box.open_prs = [{"number": 7, "url": URL}]
    results.append(box.open(session=session)[1])
    sees = session == SEES
    assert [(line["command"], line["shown"], line["half"]) for line in box.lines()] == [
        ("start", sees, half_of(session)),
        ("start", sees, half_of(session)),
        ("open", False, half_of(session)),
        ("open", False, half_of(session)),
    ]
    assert ["before_review" in result for result in results] == [sees, sees, False, False]


@BOTH
def test_with_show_rules_false_the_line_is_written_and_nothing_is_shown(box, session):
    box.set_up(HIDE)
    code, result = box.start(session=session)
    assert (code, result["warnings"]) == (0, []) and "before_review" not in result
    assert [(line["half"], line["shown"]) for line in box.lines()] == [(half_of(session), False)]


# Where it doesn't apply


@pytest.mark.parametrize("settings", [SHOW, None])
@pytest.mark.parametrize(
    "options",
    [{"session": None}, {"session": ""}, {"platform": "darwin"}, {"agent": "tools_test_coder"}, {"agent": "tools-test-coder"}, {"agent": None}],
    ids=["no session ID", "empty session ID", "Mac", "test_coder", "test-coder", "test_coder by its folder"],
)
def test_nothing_happens_outside_it(box, settings, options):
    if settings:
        box.set_up(settings)
    if "agent" in options:
        options = options | {"cwd": box.home / "NN-worktrees/tools_test_coder"}
        box.git(box.nn, "worktree", "add", "-q", "--detach", str(options["cwd"]))
    code, result = box.start(**options)
    assert (code, result["warnings"]) == (0, []) and "before_review" not in result
    box.commit(options.get("cwd", box.worktree), "mine")
    code, result = box.open(**options)
    assert (code, result["warnings"]) == (0, [])
    assert box.lines() == [] and box.folder.exists() is bool(settings)


@pytest.mark.parametrize("agent", ["tools_coder", "test_coder_manager"])
def test_other_names_with_coder_in_them_take_part(box, agent):
    box.set_up(SHOW)
    worktree = box.home / "NN-worktrees" / agent
    box.git(box.nn, "worktree", "add", "-q", "--detach", str(worktree))
    assert "before_review" in box.start(agent=agent, cwd=worktree)[1]
    assert [line["agent"] for line in box.lines()] == [agent]


def test_dry_blocked_and_failed_runs_do_nothing(box):
    box.set_up(SHOW)
    outcomes = [box.start("--dry-run"), box.tool("start", "Not valid")]
    box.failing = ["uv"]
    outcomes.append(box.start())
    box.failing = None
    outcomes.append(box.open())  # no commit yet
    box.commit(box.worktree, "mine")
    outcomes.append(box.open("--dry-run"))
    box.failing = ["gh", "pr", "create"]
    outcomes.append(box.open())
    assert [result["output_state"] for _, result in outcomes] == ["started", "blocked", "error", "blocked", "opened", "error"]
    assert box.lines() == [] and not any("before_review" in result for _, result in outcomes)


# When something is wrong with its folder

BROKEN = [None, "", "{", "[]", "{}", '{"show_rules": "true"}', '{"show_rules": 1}', '{"show_rules": null}', b"\xff"]


def assert_one_warning(box: Box, outcome: tuple[int, dict], output_state: str) -> str:
    """The run did its work, and one warning says what to do."""
    code, result = outcome
    assert (code, result["output_state"], result["changed"]) == (0, output_state, True) and "before_review" not in result
    [warning] = result["warnings"]
    assert "code_review_system_manager" in warning and "Traceback" not in box.errors
    return warning


@pytest.mark.parametrize("settings", BROKEN)
def test_without_good_settings_the_line_is_still_written_and_both_halves_get_the_same_warning(box, settings):
    box.folder.mkdir(parents=True)
    if settings is not None:
        box.settings.write_bytes(settings if isinstance(settings, bytes) else settings.encode())
    first = assert_one_warning(box, box.tool("start", "one", session=SEES), "started")
    assert first == assert_one_warning(box, box.tool("start", "two", session=SEES_NOT), "started")
    box.commit(box.worktree, "mine")
    assert_one_warning(box, box.open(), "opened")
    assert [(line["command"], line["half"], line["shown"]) for line in box.lines()] == [
        ("start", "rules", False),
        ("start", "no_rules", False),
        ("open", "rules", False),
    ]


@pytest.mark.parametrize("settings", [SHOW, HIDE, None])
def test_when_the_line_cannot_be_written_nothing_is_shown_and_both_halves_get_the_same_warning(box, settings):
    box.log.mkdir(parents=True)  # a folder in the log's place
    if settings:
        box.set_up(settings)
    first = assert_one_warning(box, box.tool("start", "one", session=SEES), "started")
    assert first == assert_one_warning(box, box.tool("start", "two", session=SEES_NOT), "started")
    box.commit(box.worktree, "mine")
    assert_one_warning(box, box.open(), "opened")


@BOTH
def test_a_missing_folder_is_never_made(box, session):
    assert_one_warning(box, box.start(session=session), "started")
    box.commit(box.worktree, "mine")
    assert_one_warning(box, box.open(session=session), "opened")
    assert not (box.home / ".local").exists()
