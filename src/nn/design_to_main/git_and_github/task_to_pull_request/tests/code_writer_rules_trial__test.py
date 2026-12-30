"""git_and_github__contract, section 4, "A trial of three rules". Delete this file together with the trial."""

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.design_to_main.git_and_github.task_to_pull_request.tests.trial_scratch_home__common import ME, URL, ScratchHome

SHOW, HIDE = '{"show_rules": true}', '{"show_rules": false}'


def half_of(session: str) -> str:
    return "no_rules" if hashlib.sha256(f"code_writer_rules_trial:{session}".encode()).digest()[0] % 2 else "rules"


SESSIONS = [f"6f1c2a52-0000-4000-8000-{number:012}" for number in range(20)]
SEES = next(session for session in SESSIONS if half_of(session) == "rules")
SEES_NOT = next(session for session in SESSIONS if half_of(session) == "no_rules")
BOTH = pytest.mark.parametrize("session", [SEES, SEES_NOT], ids=["one", "other"])


class Box(ScratchHome):
    """Its folder holds the settings and the log."""

    session = SEES
    hidden_words = ("trial", "no_rules")

    def __init__(self, home: Path, monkeypatch, capsys):
        super().__init__(home, monkeypatch, capsys)
        self.folder = home / ".local/state/nn-agents/code-review/code_writer_rules_trial"
        self.settings, self.log = self.folder / "trial.json", self.folder / "draws.jsonl"
        # The trial of simplifying new code warns if its log's folder is missing.
        (home / ".local/state/NN_logs/design_to_main/git_and_github/simplify_new_code_trial").mkdir(parents=True)

    def set_up(self, settings: str) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        self.settings.write_text(settings)


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("built")


@pytest.fixture
def box(tmp_path_factory, built, monkeypatch, capsys) -> Box:
    return Box.copy_of(built, tmp_path_factory.mktemp("home"), monkeypatch, capsys)  # tmp_path would hold the test's name, which the tool may print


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
        options = options | {"cwd": box.add_worktree("tools_test_coder")}
    code, result = box.start(**options)
    assert (code, result["warnings"]) == (0, []) and "before_review" not in result
    box.commit(options.get("cwd", box.worktree), "mine")
    code, result = box.open(**options)
    assert (code, result["warnings"]) == (0, [])
    assert box.lines() == [] and box.folder.exists() is bool(settings)


@pytest.mark.parametrize("agent", ["tools_coder", "test_coder_manager"])
def test_other_names_with_coder_in_them_take_part(box, agent):
    box.set_up(SHOW)
    worktree = box.add_worktree(agent)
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
    assert not box.folder.exists()
