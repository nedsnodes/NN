from __future__ import annotations

import fcntl
import io
import json
import os
import re
import subprocess
import tarfile
from pathlib import Path

import pytest

from nn.test_systems.nn_gdocs_end_to_end_test.google_doc import GoogleUnavailableError, MismatchError
from nn.test_systems.nn_gdocs_end_to_end_test.nn_gdocs_end_to_end_test import EPISODES, main
from nn.test_systems.nn_gdocs_end_to_end_test.random_edits__common import RandomEditsReport, run_random_edits

HEAD = "0123456789abcdef" * 2 + "01234567"
ALL = list(range(EPISODES))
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


def _failure(episode: int, *, run: int, no_answer: bool = False) -> dict:
    """What the edits report of an episode that failed in the first, second or third run."""
    return {"episode": episode, "reason": f"{REASON} in run {run}", "steps": [f"{STEP} in run {run}"], "no_answer": no_answer}


class FakeWorld:
    """GitHub, git, uv, the message command, and the random edits.

    head and main hold what each run on that commit gives, in turn: the episodes that fail, each with
    whether it got no answer, or an exception. After the last one, every episode passes.
    """

    def __init__(self, home: Path, *, head=(), main=(), pull_request=None, broken: str = "", error: Exception | None = None):
        self.home, self.outcomes = home, {"head": list(head), "main": list(main)}
        self.pull_request = {"headRefOid": HEAD, "isCrossRepository": False, "state": "OPEN"} | (pull_request or {})
        self.broken, self.error = broken, error
        self.programs: list[str] = []
        self.comments: list[list[str]] = []
        self.messages: list[list[str]] = []
        self.edit_runs: list[tuple[str, list[int]]] = []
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
        self.seeds.add(seed)
        outcome = self.outcomes[commit].pop(0) if self.outcomes[commit] else {}
        if isinstance(outcome, Exception):
            raise outcome
        failures = [_failure(episode, run=len(self.edit_runs), no_answer=no_answer) for episode, no_answer in outcome.items()]
        return RandomEditsReport(seed, episodes=len(episodes), seconds=1.0, failures=failures)

    def start(self, capsys, *options: str) -> tuple[int, dict]:
        code = main(["7", *options], home=self.home, run=self.run, edits=self.edits)
        return code, json.loads(capsys.readouterr().out)


WRONG, NO_ANSWER = False, True  # why an episode failed


@pytest.mark.parametrize(
    ("head", "on_main", "counts", "also_on_main", "only_once", "not_tried"),
    [
        pytest.param([], [], [], [], [], [], id="nothing fails"),
        pytest.param(
            [{3: WRONG, 5: WRONG, 7: WRONG}, {3: WRONG, 5: WRONG}], [{5: WRONG}], [3], [5], [7], [], id="one counts, one fails on main too, one fails once"
        ),
        pytest.param([{3: WRONG}, {3: WRONG}], [], [3], [], [], [], id="one counts"),
        pytest.param([{3: NO_ANSWER}, {3: NO_ANSWER}], [], [3], [], [], [], id="only the head gets no answer"),
        pytest.param([{3: WRONG}, {3: NO_ANSWER}], [], [3], [], [], [], id="no answer the second time"),
        pytest.param([{3: NO_ANSWER}, {3: WRONG}], [{3: WRONG}], [], [3], [], [], id="no answer the first time, and main fails too"),
        pytest.param([{3: WRONG}, {3: WRONG}], [{3: WRONG}], [], [3], [], [], id="main fails too"),
        pytest.param([{3: WRONG}], [], [], [], [3], [], id="fails once"),
        pytest.param([dict.fromkeys(ALL, NO_ANSWER)], [], [], [], ALL, [], id="Google is back in the second run"),
        pytest.param([{3: NO_ANSWER, 5: WRONG, 7: NO_ANSWER}], [], [], [], [3, 5, 7], [], id="each fails once, one of them with an answer"),
        pytest.param([dict.fromkeys(ALL, NO_ANSWER)] * 2, [dict.fromkeys(ALL, NO_ANSWER)], [], ALL, [], ALL, id="Google stays away"),
        pytest.param([{3: WRONG, 5: WRONG}] * 2, [{5: NO_ANSWER}], [3], [5], [], [5], id="one counts, one isn't tried on main"),
    ],
)
def test_the_result_and_its_comment(tmp_path, capsys, head, on_main, counts, also_on_main, only_once, not_tried) -> None:
    world = FakeWorld(tmp_path, head=head, main=on_main)
    code, out = world.start(capsys)
    assert (code, out["output_state"]) == ((1, "failed") if counts else (0, "passed")), out

    first, second = [*head, {}, {}][:2]
    third = on_main[0] if on_main else {}

    def shown(episode: int) -> dict:
        """The second run's failure, or the first run's if the second got no answer."""
        return _failure(episode, run=1, no_answer=first[episode]) if second[episode] else _failure(episode, run=2)

    assert out["failures"] == [shown(episode) for episode in counts]
    reason_on_main = {"reason_on_main": f"{REASON} in run 3"}
    assert out["also_on_main"] == [shown(episode) | reason_on_main for episode in also_on_main]
    assert out["only_once"] == [_failure(episode, run=1, no_answer=first[episode]) for episode in only_once]
    assert len(out["reasons"]) == len(counts)
    assert not_tried == [episode for episode in third if third[episode]]
    assert bool(out["not_tried_on_main"]) is bool(not_tried)
    if len(not_tried) == 1:
        assert re.findall(r"\d+", out["not_tried_on_main"]) == ["5"], "it names the episode"

    runs = [("head", ALL), ("head", sorted(first)), ("main", sorted(second))]
    assert world.edit_runs == [run for run in runs if run[1]] and world.seeds == {HEAD[:12]}
    [comment] = world.comments
    body = comment[comment.index("--body") + 1]
    assert comment[: comment.index("--body")][:4] == ["gh", "pr", "comment", "7"]
    assert body.splitlines()[-1] == f"nn_gdocs_end_to_end_test: {'failure' if counts else 'success'} {HEAD}"
    assert "private words" not in body
    assert (out["pull_request"], out["head"], out["seed"], out["warnings"]) == (7, HEAD, HEAD[:12], [])
    [line] = (tmp_path / ".local/state/NN_logs/test_systems/nn_gdocs_end_to_end_test.jsonl").read_text(encoding="utf-8").splitlines()
    logged = ("output_state", "head", "failures", "also_on_main", "only_once", "not_tried_on_main")
    assert json.loads(line).items() >= {key: out[key] for key in logged}.items()
    # An episode that got no answer and then passed shows no fault, so nobody is told.
    tells = also_on_main or any(first[episode] == WRONG for episode in only_once)
    assert len(world.messages) == (1 if tells else 0)
    for message in world.messages:
        assert message[message.index("--to") + 1] == "test_systems_manager" and "--can_wait" in message


def test_no_comment_posts_nothing(tmp_path, capsys) -> None:
    world = FakeWorld(tmp_path, head=[{3: WRONG}] * 2)
    code, out = world.start(capsys, "--no_comment")
    assert (code, out["output_state"]) == (1, "failed") and not world.comments and "pr comment" not in world.programs


def test_a_message_that_cant_be_sent_is_a_warning(tmp_path, capsys) -> None:
    world = FakeWorld(tmp_path, head=[{3: WRONG}], broken="send_named_agent_message")
    code, out = world.start(capsys)
    assert (code, out["output_state"], len(world.comments)) == (0, "passed", 1) and out["warnings"], out
    [line] = (tmp_path / ".local/state/NN_logs/test_systems/nn_gdocs_end_to_end_test.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(line)["warnings"] == out["warnings"]


def test_uv_never_gets_the_environment_of_the_nn_gdocs_that_everybody_uses(tmp_path, capsys, monkeypatch) -> None:
    shared = str(tmp_path / "nn-gdocs-venv")
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", shared)
    world, uv_calls = FakeWorld(tmp_path, head=[{3: WRONG}] * 2), []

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
    [([RuntimeError("private words")], []), ([{3: WRONG}] * 2, [RuntimeError("private words")])],
    ids=["on the head", "on main"],
)
def test_edits_that_raise_are_an_error_without_a_comment(tmp_path, capsys, head, on_main) -> None:
    world = FakeWorld(tmp_path, head=head, main=on_main)
    code, out = world.start(capsys)
    assert (code, out["output_state"]) == (2, "error") and out["reasons"] and not world.comments, out


def test_main_that_cant_be_built_gives_no_result(tmp_path, capsys) -> None:
    world = FakeWorld(tmp_path, head=[{3: WRONG}] * 2)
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


class FakeDoc:
    def delete_comments(self) -> None:
        pass


OPENED = "opened"


@pytest.mark.parametrize(
    ("limit_s", "opening_errors", "errors", "calls", "failed"),
    [
        pytest.param(
            60,
            [],
            {0: MismatchError(REASON), 1: GoogleUnavailableError(DOWN), 2: KeyError("text")},
            [OPENED, "abc/0", "abc/1", "abc/2", "abc/3"],
            {0: (REASON, [STEP], False), 1: (DOWN, [STEP], True), 2: ("text", [STEP], False)},
            id="after each failure the lane goes on",
        ),
        pytest.param(
            60,
            [GoogleUnavailableError(DOWN)],
            {},
            [OPENED, OPENED, "abc/1", "abc/2", "abc/3"],
            {0: (DOWN, [], True)},
            id="the doc can't be opened at first",
        ),
        pytest.param(0, [], {}, None, dict.fromkeys(range(4), ("", [], True)), id="the time is over"),
    ],
)
def test_the_report_of_the_real_edits(limit_s, opening_errors, errors, calls, failed) -> None:
    done, opening_errors = [], list(opening_errors)

    def open_doc(doc_id, account):
        done.append(OPENED)
        if opening_errors:
            raise opening_errors.pop(0)
        return FakeDoc()

    class FakeEpisode:
        def __init__(self, nn_gdocs, doc, seed, folder):
            self.seed, self.log = seed, []

        def run(self) -> None:
            done.append(self.seed)
            self.log.append(STEP)
            if error := errors.get(int(self.seed.rpartition("/")[2])):
                raise error

    report = run_random_edits(["nn-gdocs"], [("a_doc", "claude")], "abc", [0, 1, 2, 3], limit_s, open_doc=open_doc, make_episode=FakeEpisode)
    if calls is None:
        assert [call for call in done if call != OPENED] == []
    else:
        assert done == calls
    assert report.episodes == 4
    found = {failure["episode"]: failure for failure in report.failures}
    assert len(report.failures) == len(found) and found.keys() == failed.keys()
    for episode, (reason, steps, no_answer) in failed.items():
        assert reason in found[episode]["reason"] and (found[episode]["steps"], found[episode]["no_answer"]) == (steps, no_answer)


@pytest.mark.parametrize("error", [RuntimeError("a fault in the test itself"), KeyError("a field of the account's file")], ids=["any", "KeyError"])
def test_another_exception_while_a_doc_is_opened_goes_to_the_caller(error) -> None:
    def open_doc(doc_id, account):
        raise error

    with pytest.raises(type(error)):
        run_random_edits(["nn-gdocs"], [("a_doc", "claude")], "abc", [0], 60, open_doc=open_doc, make_episode=None)
