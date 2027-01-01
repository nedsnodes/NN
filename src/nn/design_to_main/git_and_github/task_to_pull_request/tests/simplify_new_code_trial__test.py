"""git_and_github__contract, section 4, "A trial of simplifying new code". Delete this file together with the trial."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.common.trial_share__common import find_trial_number
from nn.design_to_main.git_and_github.task_to_pull_request.tests.trial_scratch_home__common import ME, URL, ScratchHome

SESSIONS = [f"6f1c2a52-0000-4000-8000-{number:012}" for number in range(50)]
IN = next(session for session in SESSIONS if find_trial_number("simplify_new_code", session) < 50)
OUT = next(session for session in SESSIONS if find_trial_number("simplify_new_code", session) >= 50)
FIELD = "simplify_before_review"


class Box(ScratchHome):
    """Half of the sessions are in the trial. Its log's folder is missing, as before the first run."""

    session = IN

    def __init__(self, home: Path, monkeypatch, capsys):
        super().__init__(home, monkeypatch, capsys)
        self.log = home / ".local/state/NN_logs/design_to_main/git_and_github/simplify_new_code_trial/draws.jsonl"
        self.config = home / ".config/nn-agents/nn-agents.json"
        self.config.parent.mkdir(parents=True)
        self.config.write_text(json.dumps({"trial_percentages": {"simplify_new_code": 50}}))
        # The trial of three rules warns if it has no settings. This goes when that trial goes.
        rules = home / ".local/state/nn-agents/code-review/code_writer_rules_trial"
        rules.mkdir(parents=True)
        (rules / "trial.json").write_text('{"show_rules": false}')


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("built")


@pytest.fixture
def box(tmp_path_factory, built, monkeypatch, capsys) -> Box:
    return Box.copy_of(built, tmp_path_factory.mktemp("home"), monkeypatch, capsys)  # tmp_path would hold the test's name, which the tool may print


@pytest.mark.parametrize("session", [IN, OUT], ids=["one", "other"])
def test_every_run_is_logged_and_only_start_in_a_drawn_session_shows_the_text(box, session):
    runs = [box.start(session=session), box.start(session=session)]  # the second only resumes the branch
    box.commit(box.worktree, "mine")
    runs.append(box.open(session=session))
    assert [result["warnings"] for _, result in runs] == [[], [], []]
    box.open_prs = [{"number": 7, "url": URL}]
    runs.append(box.open(session=session))
    drawn = session == IN
    assert [(code, result["output_state"], FIELD in result) for code, result in runs] == [
        (0, "started", drawn),
        (0, "started", drawn),
        (0, "opened", False),
        (0, "opened", False),
    ]
    if drawn:
        assert isinstance(runs[0][1][FIELD], str) and runs[0][1][FIELD].strip()
    lines, now = box.lines(), datetime.now(UTC)
    for line in lines:
        time = datetime.fromisoformat(line.pop("time"))
        assert time.utcoffset() == timedelta(0) and now - timedelta(minutes=5) < time <= now
    same = {"agent": ME, "branch": f"{ME}/fix", "session_id": session, "in_trial": drawn}
    assert lines == [same | {"command": command, "shown": drawn and command == "start"} for command in ("start", "start", "open", "open")]


def test_without_a_percentage_nobody_is_in_and_the_line_is_still_written(box):
    box.config.unlink()
    code, result = box.start()
    assert (code, result["warnings"]) == (0, []) and FIELD not in result
    assert [(line["in_trial"], line["shown"]) for line in box.lines()] == [(False, False)]


@pytest.mark.parametrize(
    "options",
    [{"session": None}, {"session": ""}, {"platform": "darwin"}, {"agent": "tools_test_coder"}, {"agent": "tools-test-coder-2"}],
    ids=["no session ID", "empty session ID", "Mac", "test_coder", "numbered test-coder"],
)
def test_nothing_happens_in_sessions_that_are_left_out(box, options):
    cwd = box.add_worktree(options["agent"]) if "agent" in options else box.worktree
    code, result = box.start(cwd=cwd, **options)
    assert (code, result["output_state"], result["warnings"]) == (0, "started", []) and FIELD not in result
    box.commit(cwd, "mine")
    code, result = box.open(cwd=cwd, **options)
    assert (code, result["output_state"], result["warnings"]) == (0, "opened", [])
    assert box.lines() == []


def test_dry_blocked_and_failed_runs_do_nothing(box):
    outcomes = [box.start("--dry-run"), box.tool("start", "Not valid")]
    box.failing = ["bash"]
    outcomes.append(box.start())
    box.failing = None
    box.commit(box.worktree, "mine")
    outcomes.append(box.open("--dry-run"))
    box.failing = ["gh", "pr", "create"]
    outcomes.append(box.open())
    assert [result["output_state"] for _, result in outcomes] == ["started", "blocked", "error", "opened", "error"]
    assert box.lines() == [] and not any(FIELD in result for _, result in outcomes)


def test_when_the_line_cannot_be_written_the_work_is_done_and_every_session_gets_the_same_warning(box):
    box.log.parent.parent.mkdir(parents=True)
    box.log.parent.write_text("")  # a file in the folder's place
    runs = [box.tool("start", "one", session=IN), box.tool("start", "two", session=OUT)]
    box.commit(box.worktree, "mine")
    runs.append(box.open(session=IN))
    assert [(code, result["output_state"], result["changed"]) for code, result in runs] == [(0, "started", True)] * 2 + [(0, "opened", True)]
    assert not any(FIELD in result for _, result in runs)
    [first], [second], [third] = [result["warnings"] for _, result in runs]
    assert first == second and "maintenance_manager" in first and "maintenance_manager" in third
