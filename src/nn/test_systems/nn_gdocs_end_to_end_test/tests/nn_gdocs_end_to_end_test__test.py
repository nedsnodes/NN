from __future__ import annotations

import fcntl
import io
import json
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

from nn.test_systems.nn_gdocs_end_to_end_test.google_doc import GoogleUnavailableError, MismatchError
from nn.test_systems.nn_gdocs_end_to_end_test.nn_gdocs_end_to_end_test import EPISODES, main
from nn.test_systems.nn_gdocs_end_to_end_test.random_edits__common import RandomEditsReport, run_random_edits, says_google_is_unavailable

HEAD = "0123456789abcdef" * 2 + "01234567"
ALL = list(range(EPISODES))
A_FEW = "any few episodes"  # the look at main
DOWN = "Google said 503 in private words"
REASON, STEP = "the doc says private words", "insert private words"


def _tar() -> bytes:
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w") as tar:
        text = b"[project]\nname = 'nn-gdocs'\n"
        member = tarfile.TarInfo("src/nn/tools/gdocs_tools/nn_gdocs/pyproject.toml")
        member.size = len(text)
        tar.addfile(member, io.BytesIO(text))
    return packed.getvalue()


class FakeWorld:
    """GitHub, git, uv, the message command, and the random edits.

    head and main hold what each run on that commit gives, in turn: the episodes that fail,
    DOWN for a run that isn't done to its end, or an exception. After the last one, every episode passes.
    """

    def __init__(self, home: Path, *, head=(), main=(), pull_request=None, broken: str = "", error: Exception | None = None):
        self.home, self.outcomes = home, {"head": list(head), "main": list(main)}
        self.pull_request = {"headRefOid": HEAD, "isCrossRepository": False, "state": "OPEN"} | (pull_request or {})
        self.broken, self.error = broken, error
        self.programs: list[str] = []
        self.comments: list[list[str]] = []
        self.messages: list[list[str]] = []
        self.edit_runs: list[tuple[str, list[int]]] = []
        self.limits: list[float] = []
        self.seeds: set[str] = set()

    def run(self, cmd, **kwargs):
        cmd = [str(part) for part in cmd]
        words = ("pr view", "pr comment", "fetch", "archive", "uv sync", "send_named_agent_message")
        [name] = [word for word in words if word in " ".join(cmd[:8])]
        self.programs.append(name)
        if name == self.broken:
            if self.error:
                raise self.error
            if kwargs.get("check"):
                raise subprocess.CalledProcessError(1, cmd, "", "broken")
            return subprocess.CompletedProcess(cmd, 1, b"" if name == "archive" else "", b"" if name == "archive" else "broken")
        if name == "pr comment":
            self.comments.append(cmd)
        if name == "send_named_agent_message":
            self.messages.append(cmd)
        stdout = {"pr view": json.dumps(self.pull_request), "archive": _tar()}.get(name, "")
        return subprocess.CompletedProcess(cmd, 0, stdout, b"" if name == "archive" else "")

    def edits(self, nn_gdocs, lanes, seed, episodes, limit_s):
        with (self.home / ".local/state/nn-tests/nn_gdocs_end_to_end_test.lock").open("a") as lock, pytest.raises(BlockingIOError):
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        [path] = nn_gdocs
        [commit] = [name for name, text in (("head", HEAD), ("main", "origin_main")) if text in path]
        self.edit_runs.append((commit, list(episodes)))
        self.limits.append(limit_s)
        self.seeds.add(seed)
        outcome = self.outcomes[commit].pop(0) if self.outcomes[commit] else ()
        if outcome == DOWN:
            started = [{"episode": episodes[0], "reason": REASON, "steps": [STEP]}]
            return RandomEditsReport(seed, episodes=1, seconds=1.0, failures=started, unavailable=DOWN)
        if isinstance(outcome, Exception):
            raise outcome
        failures = [{"episode": episode, "reason": REASON, "steps": [STEP]} for episode in episodes if episode in outcome]
        return RandomEditsReport(seed, episodes=len(episodes), seconds=1.0, failures=failures)

    def start(self, capsys, *options: str) -> tuple[int, dict]:
        code = main(["7", *options], home=self.home, run=self.run, edits=self.edits)
        return code, json.loads(capsys.readouterr().out)


def _episodes(failures: list[dict]) -> list[int]:
    return [failure["episode"] for failure in failures]


@pytest.mark.parametrize(
    ("head", "on_main", "state", "lists", "runs", "is_told"),
    [
        pytest.param([], [], "passed", ([], [], []), [("head", ALL)], False, id="nothing fails"),
        pytest.param(
            [{3, 5, 7}, {3, 5}],
            [{5}],
            "failed",
            ([3], [5], [7]),
            [("head", ALL), ("head", [3, 5, 7]), ("main", [3, 5])],
            True,
            id="one counts, one fails on main too, one fails once",
        ),
        pytest.param([{3}, {3}], [], "failed", ([3], [], []), [("head", ALL), ("head", [3]), ("main", [3])], False, id="one counts"),
        pytest.param([{3}, {3}], [{3}], "passed", ([], [3], []), [("head", ALL), ("head", [3]), ("main", [3])], True, id="main fails too"),
        pytest.param([{3}], [], "passed", ([], [], [3]), [("head", ALL), ("head", [3])], True, id="fails once"),
        pytest.param([DOWN], [], "passed", ([], [], []), [("head", ALL)] * 2, None, id="Google is back in the repetition"),
        pytest.param(
            [DOWN, DOWN], [DOWN], "google_unavailable", ([], [], []), [*[("head", ALL)] * 2, ("main", A_FEW)], True, id="Google stays away, for main too"
        ),
        pytest.param([DOWN, DOWN], [], "failed", ([], [], []), [*[("head", ALL)] * 2, ("main", A_FEW)], True, id="only the head can't reach Google"),
        pytest.param(
            [{3}, DOWN, {3}],
            [DOWN],
            "failed",
            ([3], [], []),
            [("head", ALL), *[("head", [3])] * 2, *[("main", [3])] * 2],
            None,
            id="Google is away for a moment in the later runs",
        ),
    ],
)
def test_the_result_and_its_comment(tmp_path, capsys, head, on_main, state, lists, runs, is_told) -> None:
    world = FakeWorld(tmp_path, head=head, main=on_main)
    code, out = world.start(capsys)
    assert (code, out["output_state"]) == ({"passed": 0, "failed": 1, "google_unavailable": 2}[state], state), out
    assert (_episodes(out["failures"]), _episodes(out["also_on_main"]), _episodes(out["only_once"])) == lists
    assert _episodes(out["unchecked"]) == ([0] if head == [DOWN, DOWN] else [])
    edit_runs = [
        (commit, A_FEW if commit == "main" and head == [DOWN, DOWN] and len(episodes) < len(ALL) else episodes) for commit, episodes in world.edit_runs
    ]
    assert edit_runs == runs and world.seeds == {HEAD[:12]}
    if ("main", A_FEW) in edit_runs:
        assert 0 < world.limits[-1] < world.limits[0]
    [comment] = world.comments
    body = comment[comment.index("--body") + 1]
    assert comment[: comment.index("--body")][:4] == ["gh", "pr", "comment", "7"]
    assert body.splitlines()[-1] == f"nn_gdocs_end_to_end_test: {'failure' if state == 'failed' else 'success'} {HEAD}"
    assert "private words" not in body
    assert (out["pull_request"], out["head"], out["seed"], out["warnings"]) == (7, HEAD, HEAD[:12], [])
    [line] = (tmp_path / ".local/state/NN_logs/test_systems/nn_gdocs_end_to_end_test.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(line).items() >= {key: out[key] for key in ("output_state", "head", "failures", "also_on_main", "only_once", "unchecked")}.items()
    if is_told is not None:
        assert len(world.messages) == int(is_told)
    for message in world.messages:
        assert message[message.index("--to") + 1] == "test_systems_manager" and "--can_wait" in message


def test_no_comment_posts_nothing(tmp_path, capsys) -> None:
    world = FakeWorld(tmp_path, head=[{3}, {3}])
    code, out = world.start(capsys, "--no_comment")
    assert (code, out["output_state"]) == (1, "failed") and not world.comments and "pr comment" not in world.programs


def test_a_message_that_cant_be_sent_is_a_warning(tmp_path, capsys) -> None:
    world = FakeWorld(tmp_path, head=[{3}], broken="send_named_agent_message")
    code, out = world.start(capsys)
    assert (code, out["output_state"], len(world.comments)) == (0, "passed", 1) and out["warnings"], out
    [line] = (tmp_path / ".local/state/NN_logs/test_systems/nn_gdocs_end_to_end_test.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(line)["warnings"] == out["warnings"]


def test_uv_never_gets_the_environment_of_the_nn_gdocs_that_everybody_uses(tmp_path, capsys, monkeypatch) -> None:
    shared = str(tmp_path / "nn-gdocs-venv")
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", shared)
    world, uv_calls = FakeWorld(tmp_path, head=[{3}, {3}]), []

    def run(cmd, **kwargs):
        if "uv" in map(str, cmd):
            uv_calls.append((cmd, kwargs.get("env") or dict(os.environ)))
        return world.run(cmd, **kwargs)

    assert main(["7"], home=tmp_path, run=run, edits=world.edits) == 1, capsys.readouterr().out
    assert len(uv_calls) == 2, "one for the head and one for main"
    assert [cmd for cmd, environment in uv_calls if environment.get("UV_PROJECT_ENVIRONMENT") == shared] == []


@pytest.mark.parametrize("change", [{"isCrossRepository": True}, {"state": "MERGED"}, {"state": "CLOSED"}], ids=str)
def test_a_pull_request_from_a_fork_or_not_open_is_never_fetched_or_run(tmp_path, capsys, change) -> None:
    world = FakeWorld(tmp_path, pull_request=change)
    code, out = world.start(capsys)
    assert (code, out["output_state"]) == (2, "error") and out["reasons"] and world.programs == ["pr view"] and not world.edit_runs, out


@pytest.mark.parametrize("error", [None, subprocess.TimeoutExpired("x", 1), FileNotFoundError("x")], ids=["exits 1", "too slow", "missing"])
@pytest.mark.parametrize("broken", ["pr view", "fetch", "archive", "uv sync", "pr comment"])
def test_a_program_that_fails_is_an_error_without_a_comment(tmp_path, capsys, broken, error) -> None:
    world = FakeWorld(tmp_path, broken=broken, error=error)
    code, out = world.start(capsys)
    assert (code, out["output_state"]) == (2, "error") and out["reasons"] and not world.comments, out


@pytest.mark.parametrize(
    ("head", "on_main"),
    [([{3}, DOWN, DOWN], []), ([{3}, {3}], [DOWN, DOWN]), ([RuntimeError("private words")], []), ([{3}, {3}], [RuntimeError("private words")])],
    ids=["the check on the head never ends", "the check on main never ends", "edits raises", "edits raises on main"],
)
def test_failures_that_cant_be_checked_are_an_error_without_a_comment(tmp_path, capsys, head, on_main) -> None:
    world = FakeWorld(tmp_path, head=head, main=on_main)
    code, out = world.start(capsys)
    assert (code, out["output_state"]) == (2, "error") and out["reasons"] and not world.comments, out


def test_main_that_cant_be_built_gives_no_result(tmp_path, capsys) -> None:
    world = FakeWorld(tmp_path, head=[{3}, {3}])
    syncs = []

    def run(cmd, **kwargs):
        answer = world.run(cmd, **kwargs)
        if world.programs[-1] == "uv sync":
            syncs.append(cmd)
            if len(syncs) == 2:
                raise subprocess.TimeoutExpired("uv", 1)
        return answer

    code = main(["7"], home=tmp_path, run=run, edits=world.edits)
    out = json.loads(capsys.readouterr().out)
    assert (code, out["output_state"]) == (2, "error") and not world.comments, out


def _google_error(details: str) -> str:
    return f"Google API docs.documents.get failed ({details})."


@pytest.mark.parametrize(
    ("exit_code", "reason", "expected"),
    [
        (2, _google_error("HTTP 429, status=RESOURCE_EXHAUSTED"), True),
        (2, _google_error("HTTP 500, status=INTERNAL"), True),
        (2, _google_error("HTTP 503, status=UNAVAILABLE"), True),
        (2, _google_error("HTTP 403, status=PERMISSION_DENIED, reason=userRateLimitExceeded"), True),
        (2, _google_error("HTTP 403, status=PERMISSION_DENIED, reason=rateLimitExceeded"), True),
        (2, _google_error("HTTP 403, status=PERMISSION_DENIED, reason=RATE_LIMIT_EXCEEDED"), True),
        (2, "The read operation timed out", True),
        (2, "[Errno 104] Connection reset by peer", True),
        (2, "[Errno -2] Name or service not known", True),
        (2, _google_error("HTTP 403, status=PERMISSION_DENIED, reason=forbidden"), False),
        (2, _google_error("HTTP 404, status=NOT_FOUND"), False),
        (2, _google_error("HTTP 400, status=INVALID_ARGUMENT, index 503"), False),
        (1, _google_error("HTTP 503, status=UNAVAILABLE"), False),
        (0, _google_error("HTTP 429, status=RESOURCE_EXHAUSTED"), False),
    ],
)
def test_which_answers_of_nn_gdocs_mean_that_google_is_unavailable(exit_code, reason, expected) -> None:
    answer = json.dumps({"output_state": "error", "reasons": [reason]})
    assert says_google_is_unavailable(exit_code, answer, "") is expected
    assert says_google_is_unavailable(exit_code, "", f"nn-gdocs: {reason}") is expected


class FakeDoc:
    def delete_comments(self) -> None:
        pass


@pytest.mark.parametrize(
    ("limit_s", "errors", "begun", "failed", "interrupted"),
    [
        pytest.param(60, {0: MismatchError(REASON)}, [0, 1, 2], [0], [], id="one fails and the lane goes on"),
        pytest.param(60, {0: MismatchError(REASON), 1: GoogleUnavailableError(DOWN)}, [0, 1], [0], [1], id="Google goes away after a failure"),
        pytest.param(0, {}, [], [], [], id="the time is over"),
    ],
)
def test_the_report_of_the_real_edits(limit_s, errors, begun, failed, interrupted) -> None:
    seeds = []

    class FakeEpisode:
        def __init__(self, nn_gdocs, doc, seed, folder):
            seeds.append(seed)
            self.error, self.log = errors.get(int(seed.rpartition("/")[2])), []

        def run(self) -> None:
            self.log.append(STEP)
            if self.error:
                raise self.error

    lanes = [("a_doc", "claude")]
    report = run_random_edits(["nn-gdocs"], lanes, "abc", [0, 1, 2], limit_s, open_doc=lambda doc_id, account: FakeDoc(), make_episode=FakeEpisode)
    assert seeds == [f"abc/{episode}" for episode in begun]
    assert report.failures == [{"episode": episode, "reason": REASON, "steps": [STEP]} for episode in failed]
    assert [(cut["episode"], cut["steps"]) for cut in report.interrupted] == [(episode, [STEP]) for episode in interrupted]
    assert bool(report.unavailable) is (len(begun) < 3)
