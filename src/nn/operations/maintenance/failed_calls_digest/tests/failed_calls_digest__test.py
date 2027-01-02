import json
import os
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.operations.maintenance.failed_calls_digest.failed_calls_digest import (
    CLI_USAGE,
    DENIAL,
    EXIT_STATUS,
    LINT,
    SENDER,
    SHUTDOWN,
    STALE_EDIT,
    TEST,
    TOOL_INPUT,
    TRACEBACK,
    USER_INTERRUPT,
    DigestPaths,
    build_failures,
    classify,
    name_command,
    run_failed_calls_digest_cli,
)
from nn.operations.maintenance.tests import command_failure__common as command_failure
from nn.operations.maintenance.tests.command_output__common import read_command_output
from nn.operations.maintenance.tests.recurrence_sign__common import Judge, make_cut, make_sign, read_counts, write_signs
from nn.operations.maintenance.transcript_sweep.transcript_sweep import FailedCall

NOW = datetime(2026, 12, 9, 20, 0, tzinfo=UTC)
IN_WINDOW = "2026-12-09T12:00:00.000Z"


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("cd ~/NN && uv run --project ~/NN pytest -q", "uv run pytest"),
        ("H=1; ~/.local/share/nn-gdocs-venv/bin/nn-gdocs --account claude read $H --section X", "nn-gdocs read"),
        ("gh pr view 3 --repo a/b", "gh pr"),
        ("uv run python -m nn.operations.maintenance.transcript_sweep --minutes 90 | jq .flags", "python -m nn.operations.maintenance.transcript_sweep"),
        ("python3 -c \"import json; print(json.load(open('x'))['k'])\"", "python -c"),
        ("for a in x y; do\n  ls ~/foo/$a\ndone", "ls"),
        ("cd x && python3 - <<'EOF'\nimport os; os.listdir('a && b')\nEOF", "python3"),
        ("echo hi; true", "echo"),
        ("git push || exit 1", "git push"),
        ("git push || return 1", "git push"),
        ("for a in x y; do git push || break; done", "git push"),
        ("for a in x y; do git push || continue; done", "git push"),
        ("nn-gdocs edit-replace DOC \\\n  --account claude", "nn-gdocs edit-replace"),
        ("state=$(gh pr view 5 --json state)", "gh pr"),
        ("while ! gh pr checks 5; do sleep 30; done", "gh pr"),
        ("until gh pr checks 5; do sleep 30; done", "gh pr"),
        ("if false; then true; elif ! gh pr checks 5; then sleep 30; fi", "gh pr"),
        ("if ! gh pr checks 5; then sleep 30; fi", "gh pr"),
        ("PYTHONPATH=$(pwd) pytest -q", "pytest"),
        ("HOME=$(mktemp -d) git push", "git push"),
        ("while true; do s=$(gh pr view 5); case $s in MERGED|CLOSED) break;; esac; sleep 30; done", "gh pr"),
        ("git push &\nwait", "git push"),
        ("git push; unset TOKEN", "git push"),
        ("git push; shift", "git push"),
        ('state="$(gh pr view 5)"; echo "$state"', "gh pr"),
    ],
)
def test_name_command_names_the_program_that_ran(command, expected):
    assert name_command("Bash", command) == expected


def test_name_command_does_not_name_the_read_of_a_loop():
    assert name_command("Bash", "cat FILE | while read line; do echo $line; done") != "read"


def test_name_command_keeps_non_bash_tool_names():
    assert name_command("mcp__nn-gdocs__gdocs_read", "{}") == "mcp__nn-gdocs__gdocs_read"


@pytest.mark.parametrize(
    ("error", "kind", "stable"),
    [
        ("Permission for this action was denied by the user", DENIAL, ""),
        ("Permission to use Bash with command cd /x && rm -rf y && git clone z has been denied.", DENIAL, ""),
        ("The user doesn't want to proceed with this tool use. The tool use was rejected.", USER_INTERRUPT, ""),
        ("The user doesn't want to take this action right now. STOP what you are doing.", USER_INTERRUPT, ""),
        ("<tool_use_error>File has been modified since read, either by the user", STALE_EDIT, "File has been modified since read"),
        ("<tool_use_error>InputValidationError: gdocs_read failed", TOOL_INPUT, None),
        ("Exit code 137 ⏎ This command was cut off: it was killed while Claude Code was shutting down, so any", SHUTDOWN, ""),
        ("Exit code 1 ⏎ F401 [*] `os` imported but unused ⏎ Found 1 error.", LINT, ""),
        ("Exit code 1 ⏎ FAILED src/a__test.py::test_x - assert 1 ⏎ 1 failed, 3 passed", TEST, ""),
        (
            "Exit code 2 ⏎ usage: nn-gdocs read ⏎ nn-gdocs: error: unrecognized arguments: --tail-chars 400",
            CLI_USAGE,
            "nn-gdocs: error: unrecognized arguments: --tail-chars N",
        ),
        ("Exit code 1 ⏎ Traceback (most recent call last): ⏎   File x ⏎ KeyError: 'scratchpad'", TRACEBACK, "KeyError: 'X'"),
        ("Exit code 1 ⏎ 29 passed in 0.4s ⏎ All checks passed!", EXIT_STATUS, None),
        ("Exit code 1", EXIT_STATUS, None),
    ],
)
def test_classify_names_kind_and_stable_error(error, kind, stable):
    got_kind, got_stable = classify("Bash", error)
    assert got_kind == kind
    if stable is not None:
        assert got_stable == stable


def test_classify_removes_paths_and_numbers_so_variants_are_the_same_mistake():
    first = classify("Bash", "Traceback ⏎ FileNotFoundError: [Errno 2] No such file or directory: '/home/a/x.json'")
    second = classify("Bash", "Traceback ⏎ FileNotFoundError: [Errno 2] No such file or directory: '/home/b/y/z.json'")
    assert first == second


def _call(agent, error, command="ls ~/nope", tool_use_id="", time=IN_WINDOW):
    return FailedCall(agent, time, tool_use_id, "Bash", command, error)


def test_build_failures_dedupes_forked_records_and_folds_subagents_into_their_agent():
    calls = [
        _call("ned-box:a", "Exit code 2 ⏎ ls: cannot access", tool_use_id="t1"),
        _call("ned-box:a-fork", "Exit code 2 ⏎ ls: cannot access", tool_use_id="t1"),
        _call("ned-box:a subagent 1234abcd", "Exit code 2 ⏎ ls: cannot access", tool_use_id="t2"),
    ]
    failures = build_failures(calls)
    assert [f.agent for f in failures] == ["ned-box:a", "ned-box:a"]
    assert failures[0].key == failures[1].key == "ls | exit 2"


# --- the whole run, with transcripts on disk and a fake message sender ---


def _records(errors):
    """A call and its result for each error. None is a call that worked."""
    records = []
    for i, (command, error) in enumerate(errors):
        name, tool_input = command if isinstance(command, tuple) else ("Bash", {"command": command})
        tool_use = {"type": "tool_use", "id": f"t{i}", "name": name, "input": tool_input}
        usage = {"input_tokens": 10, "output_tokens": 10}
        records.append(
            {
                "type": "assistant",
                "uuid": f"c{i}",
                "timestamp": IN_WINDOW,
                "message": {"id": f"m{i}", "model": "claude-opus-5-5", "usage": usage, "content": [tool_use]},
            }
        )
        result = {"type": "tool_result", "tool_use_id": f"t{i}", "content": error or "ok", "is_error": error is not None}
        record = {"type": "user", "uuid": f"r{i}", "timestamp": IN_WINDOW, "message": {"content": [result]}}
        if error and error.startswith(("PreToolUse:", "Message not sent.")):  # Claude Code records a hook's refusal this way
            record["permissionDecision"] = {"decision": "reject", "source": "hook", "reasonType": "hook"}
        records.append(record)
    return records


def _home(tmp_path: Path, errors) -> DigestPaths:
    folder = tmp_path / ".claude" / "projects" / f"-{str(tmp_path).strip('/').replace('/', '-')}-NN-worktrees-a"
    folder.mkdir(parents=True)
    (folder / "s.jsonl").write_text("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in _records(errors)))
    config = tmp_path / ".config" / "nn-agents" / "nn-agents.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"scratchpad_id": "PAD"}))
    (tmp_path / ".local/state/nn-agents/mac-transcripts").mkdir(parents=True)  # a missing one is a warning of its own
    signs = write_signs(tmp_path / "signs.json")  # none, unless a test writes some
    cuts = write_signs(tmp_path / "cuts.json")
    return DigestPaths(home=tmp_path, signs_file=signs, cut_names_file=cuts, merge_gate_events_folder=tmp_path / "gate")


HOUR, WEEK = timedelta(hours=1), timedelta(days=7)
STATE = ".local/state/nn-agents/maintenance_manager"
RUNS = "failed-calls-digest.jsonl"
BOOM = ("prog x", "Exit code 9 ⏎ boom")


class _Runner:
    def __init__(self, returncode=0, stdout="{}"):
        self.calls = []
        self.returncode, self.stdout = returncode, stdout

    def __call__(self, argv, **kwargs):
        self.calls.append([*argv, *filter(None, [kwargs.get("input")])])  # a message's text comes on stdin
        return subprocess.CompletedProcess(argv, self.returncode, stdout=self.stdout, stderr="" if self.returncode == 0 else "Drive said no")


def _no_model(*_, **__):
    raise AssertionError("no model is asked about failed calls")


def _replace_failures(home, failures, now=NOW):
    """The only transcript has just these calls, an hour before now."""
    (transcript,) = home.glob(".claude/projects/*/s.jsonl")
    ids = f"{now:%m%d%H%M}"  # each time new calls, not copies of the earlier ones
    text = "".join(json.dumps(record) + "\n" for record in _records(failures)).replace(IN_WINDOW, (now - HOUR).isoformat())
    transcript.write_text(re.sub(r'"([tcmr]\d+)"', rf'"{ids}-\1"', text))
    os.utime(transcript, (now.timestamp(), now.timestamp()))


def _run(paths, capsys, *argv, now=NOW, runner=None, model=_no_model):
    """Run the digest as its timer does. The first run always counts the failed calls of the last 7 days."""
    code = run_failed_calls_digest_cli(list(argv), paths=paths, now=now, run=runner or _Runner(), job_runner=model)
    return code, read_command_output("failed_calls_digest", code, *capsys.readouterr())


def _log(paths):
    return [json.loads(line) for line in (paths.home / STATE / RUNS).read_text().splitlines()]


def _count_mistakes(tmp_path, capsys, failures):
    """The number of calls of each mistake, and of each kind, in a first count."""
    paths = _home(tmp_path, failures)
    _, output = _run(paths, capsys)
    assert output["failed_calls"] == len(failures) and output["grown"] == []
    return _log(paths)[-1]["mistakes"], output["by_kind"]


def _with_a_first_count(tmp_path, capsys, failures=()):
    """A home with a count at NOW, with which the next one is compared."""
    paths = _home(tmp_path, failures)
    code, output = _run(paths, capsys)
    assert (code, output["output_state"]) == (0, "nothing_new")
    return paths


# --- which mistakes are reported ---


def test_a_count_reports_the_mistakes_that_are_new_or_came_twice_as_often_per_call(tmp_path, capsys):
    never = {
        "lint": ("ruff check", "Exit code 1 ⏎ F401 x ⏎ Found 1 error."),
        "test": ("pytest", "Exit code 1 ⏎ FAILED a__test.py::t - x ⏎ 1 failed"),
        "shutdown": ("sleep 5", "Exit code 137 ⏎ This command was cut off: it was killed while Claude Code was shutting down, so any"),
        "user_interrupt": ("ls", "The user doesn't want to proceed with this tool use. The tool use was rejected."),
    }

    def failures(calls, **counts):
        made = [(f"{name} x", "Exit code 9 ⏎ boom") for name, count in counts.items() for _ in range(count)]
        made += [failure for failure in never.values() for _ in range(counts["doubled"])]
        return made + [("true", None)] * (calls - len(made))

    # The second count has twice as many calls, so a mistake must come four times as often to have doubled.
    paths = _with_a_first_count(tmp_path, capsys, failures(100, doubled=5, almost=5, steady=20, rare=1))
    _replace_failures(tmp_path, failures(200, doubled=20, almost=19, steady=40, rare=9, fresh=10, few=9), NOW + WEEK)
    runner = _Runner()
    dry = _run(paths, capsys, "--dry-run", now=NOW + WEEK, runner=runner)
    assert runner.calls == [] and len(_log(paths)) == 1
    code, output = _run(paths, capsys, now=NOW + WEEK, runner=runner)
    assert (code, output["output_state"], output["tool_calls"], output["changed"]) == (1, "posted", 200, True)
    assert (dry[0], dry[1]["output_state"], dry[1]["grown"]) == (code, "posted", output["grown"])
    assert {kind: output["by_kind"][kind] for kind in never} == dict.fromkeys(never, 20)
    grown = {item["key"].split()[0]: item for item in output["grown"]}
    numbers = {name: [item[field] for field in ("count", "count_before", "calls_per_1000", "calls_per_1000_before")] for name, item in grown.items()}
    assert numbers == {"doubled": [20, 5, 100, 50], "fresh": [10, 0, 50, 0]}
    (message,) = runner.calls
    assert "nn.agent_systems.named_agents.send_named_agent_message" in message
    assert message[message.index("--from") + 1] == SENDER == "failed-calls-digest"
    assert message[message.index("--to") + 1] == "maintenance_manager" and "--can_wait" in message
    assert all(item["key"] in message[-1] for item in output["grown"]) and dry[1]["entry"] == message[-1]
    assert not any(word in message[-1].replace(str(tmp_path), "") for word in ("almost", "steady", "rare", "few x", "ruff", "pytest", "sleep 5"))
    mistakes = {key.split()[0]: count for key, count in _log(paths)[-1]["mistakes"].items()}
    assert mistakes.items() >= {"doubled": 20, "almost": 19, "steady": 40, "rare": 9, "fresh": 10, "few": 9}.items()


def test_a_count_is_due_7_days_after_the_last_one_and_goes_back_to_it(tmp_path, capsys):
    paths, runner = _with_a_first_count(tmp_path, capsys), _Runner()
    _replace_failures(tmp_path, [BOOM] * 10, NOW + 2 * HOUR)  # soon after the first count
    (transcript,) = tmp_path.glob(".claude/projects/*/s.jsonl")
    os.utime(transcript, ((NOW + WEEK).timestamp(),) * 2)  # its session goes on
    almost = NOW + WEEK - timedelta(minutes=6)
    _run(paths, capsys, now=almost - 2 * HOUR)  # it searches only for signs, which is no count
    _assert_not_due(paths, capsys, almost)
    code, output = _run(paths, capsys, now=almost + timedelta(minutes=1), runner=runner)
    assert (code, output["failed_calls"], [item["count"] for item in output["grown"]]) == (1, 10, [10])
    assert datetime.fromisoformat(output["window"]["since"]) == NOW
    _assert_not_due(paths, capsys, NOW + WEEK + HOUR)
    assert len(runner.calls) == 1


def _assert_not_due(paths, capsys, now):
    """A run with nothing to do writes nothing, sends nothing, and doesn't miss the transcripts, which are away."""
    projects, runner = paths.home / ".claude/projects", _Runner()
    before = {path: path.read_bytes() for path in (paths.home / STATE).iterdir()}
    projects.rename(paths.home / "away")
    for argv in ((), ("--dry-run",)):
        code, output = _run(paths, capsys, *argv, now=now, runner=runner)
        assert (code, output["output_state"], output["changed"], runner.calls) == (0, "not_due", False, [])
    (paths.home / "away").rename(projects)
    assert {path: path.read_bytes() for path in (paths.home / STATE).iterdir()} == before


def test_lines_of_the_old_form_count_as_counts_but_nothing_is_compared_with_them(tmp_path, capsys):
    paths = _home(tmp_path, [BOOM] * 10)
    old = {"output_state": "posted", "window": {"minutes": 1440}, "tool_calls": 50, "failed_calls": 2, "by_kind": {}, "by_agent": {}, "skipped_lines": []}
    old |= {"model": {"cost_usd": 0.02}, "repeats": [{"name": "boom", "signatures": ["prog | exit_status | exit 9: boom"], "count": 2}], "sign_hits": {}}
    only_signs = {"time": (NOW - HOUR).isoformat(), "window": None, "model": None, "repeats": None, "sign_hits": {}}
    (tmp_path / STATE).mkdir(parents=True)

    def run_after(*lines, argv=()):
        (tmp_path / STATE / RUNS).write_text("".join(json.dumps(line) + "\n" for line in lines))
        return _run(paths, capsys, *argv)[1]

    assert run_after(old | {"time": (NOW - WEEK + HOUR).isoformat()}, only_signs)["output_state"] == "not_due"
    old["time"] = (NOW - WEEK).isoformat()
    output = run_after(old, only_signs)
    assert (output["output_state"], output["failed_calls"], output["grown"]) == ("nothing_new", 10, [])
    (key,) = _log(paths)[-1]["mistakes"]
    new = {"time": (NOW - 2 * WEEK).isoformat(), "window": {"minutes": 10080}, "tool_calls": 100, "sign_hits": {}}
    for before, reported in ((50, [50]), (51, [])):  # it is now all of 10 calls, exactly twice as often as 50 of 100
        output = run_after(new | {"mistakes": {key: before}}, old, only_signs, argv=["--dry-run"])
        assert [item["count_before"] for item in output["grown"]] == reported


def test_a_message_lists_12_mistakes_most_calls_first_and_the_log_has_all(tmp_path, capsys):
    paths, runner = _with_a_first_count(tmp_path, capsys), _Runner()
    programs = [f"prog{letter}" for letter in "abcdefghijklmno"]
    _replace_failures(tmp_path, [(f"{program} x", "Exit code 9 ⏎ boom") for i, program in enumerate(programs) for _ in range(10 + i)], NOW + WEEK)
    _, output = _run(paths, capsys, now=NOW + WEEK, runner=runner)
    text = runner.calls[0][-1]
    listed = sorted((text.index(program), program) for program in programs if program in text)
    assert [program for _, program in listed] == programs[:2:-1]
    rest = "\n".join(line for line in text.splitlines() if not any(program in line for program in programs))
    assert re.search(r"\b3\b", rest.replace(str(tmp_path), ""))
    line = _log(paths)[-1]
    assert len(output["grown"]) == len(line["mistakes"]) == 15 and line["grown"] == output["grown"]


def test_what_a_message_says_of_a_mistake(tmp_path, capsys):
    paths, runner = _with_a_first_count(tmp_path, capsys), _Runner()
    now, token = NOW + WEEK, "ghp_" + "a1B2" * 9
    (folder,) = tmp_path.glob(".claude/projects/*")
    for agent, calls in (("busy", 6), ("second", 5), ("third", 4), ("fourth", 3), ("quiet", 2)):
        path = folder.with_name(folder.name.removesuffix("a") + agent) / "s.jsonl"
        path.parent.mkdir()
        call = (f"T={token} prog walrus --file /srv/heron", f"Exit code 9\n{token} ostrich")
        text = "".join(json.dumps(record) + "\n" for record in _records([call] * calls))
        at = "2026-12-16T03:14:15Z" if agent == "quiet" else "2026-12-15T11:00:00Z"
        path.write_text(re.sub(r'"([tcmr]\d)"', rf'"{agent}-\1"', text).replace(IN_WINDOW, at))
        os.utime(path, (now.timestamp(),) * 2)
    _, output = _run(paths, capsys, now=now, runner=runner)
    ((item,), (message,)) = output["grown"], runner.calls
    text = message[-1]
    assert (item["count"], item["count_before"]) == (20, 0) and re.search(r"\b20\b", text)
    assert "12-15 19:14" in text  # Pacific time, on the day before the UTC one
    # The four agents with the most calls, and quiet, the fifth, only as the one that made the last call.
    assert [text.count(f"ned-box:{agent}") for agent in ("busy", "second", "third", "fourth", "quiet")] == [1] * 5
    log = (tmp_path / STATE / RUNS).read_text()
    assert [word for word in ("walrus", "--file", "heron", "ostrich", token) if word in text + log + json.dumps(output)] == []


def test_a_password_is_in_neither_the_message_nor_the_output_nor_the_run_log(tmp_path, capsys):
    """It has no shape of its own, so only the name before it tells that it is one."""
    paths, runner, secret = _with_a_first_count(tmp_path, capsys), _Runner(), "DB_PASSWORD=hunter2"
    # The keys of the last two hold the start of the error: once the whole value, once one that the key's 40 characters cut.
    long_secret = 'refused: DB_PASSWORD="hunter of the great white north"'
    failures = [(f"{secret} prog x", f"Exit code 9\n{secret}\nboom")]
    failures += [((tool, {"url": "https://walrus.test"}), error) for tool, error in (("WebFetch", f"{secret} was refused"), ("Fetch", long_secret))]
    _replace_failures(tmp_path, failures * 10, NOW + WEEK)
    _, planned = _run(paths, capsys, "--dry-run", now=NOW + WEEK)
    _, output = _run(paths, capsys, now=NOW + WEEK, runner=runner)
    ((*_, text),) = runner.calls
    assert sorted("DB_PASSWORD=[REDACTED]" in item["key"] for item in output["grown"]) == [False, True, True]
    assert "entry" in planned
    for shown in (text, json.dumps(planned), json.dumps(output), (tmp_path / STATE / RUNS).read_text()):
        assert "hunter" not in shown and "walrus" not in shown  # without the 2, because a key has no digits


def test_the_fields_of_a_line_in_the_run_log(tmp_path, capsys):
    paths = _with_a_first_count(tmp_path, capsys)
    _replace_failures(tmp_path, [BOOM] * 10, NOW + WEEK)
    _, output = _run(paths, capsys, now=NOW + WEEK)
    line = _log(paths)[-1]
    assert datetime.fromisoformat(line.pop("time")) == NOW + WEEK
    assert list(line.pop("mistakes").values()) == [10] and "mistakes" not in output
    fields = {"output_state", "window", "tool_calls", "failed_calls", "by_kind", "by_agent", "grown", "skipped_lines", "sign_hits"}
    assert line == {field: output[field] for field in fields}


# --- a message that nobody got, and files that can't be read ---


def test_a_digest_that_nobody_got_is_sent_once_by_the_next_run_and_with_newer_ones(tmp_path, capsys):
    paths = _with_a_first_count(tmp_path, capsys)
    _replace_failures(tmp_path, [BOOM] * 10, NOW + WEEK)
    code, output = _run(paths, capsys, now=NOW + WEEK, runner=_Runner(returncode=1))
    assert (code, output["output_state"]) == (2, "error")
    assert "Drive said no" in output["reasons"][0] and "the next run sends it" in output["reasons"][0]
    key = _log(paths)[-1]["grown"][0]["key"]
    _replace_failures(tmp_path, [("other x", "Exit code 9 ⏎ boom")] * 10, NOW + 2 * WEEK)
    code, output = _run(paths, capsys, now=NOW + 2 * WEEK, runner=_Runner(returncode=1))  # a second one joins it
    assert code == 2 and len(_log(paths)) == 3
    later, runner = NOW + 2 * WEEK + HOUR, _Runner()  # no count is due
    code, output = _run(paths, capsys, "--dry-run", now=later, runner=runner)
    assert (code, output["output_state"], output["entry"].count(key)) == (1, "posted", 1) and paths.unsent_file.exists() and output["planned"]
    code, output = _run(paths, capsys, now=later, runner=runner)
    assert (code, output["output_state"], output["changed"]) == (1, "posted", True)
    (message,) = runner.calls
    assert message[-1].count(key) == 1 and message[-1].count("other | exit 9") == 1 and not paths.unsent_file.exists()
    _assert_not_due(paths, capsys, later)


@pytest.mark.parametrize("error", [FileNotFoundError("python"), subprocess.TimeoutExpired("python", 60)], ids=["missing", "timeout"])
def test_a_send_tool_that_is_missing_or_hangs_means_that_nobody_got_the_digest(tmp_path, capsys, error):
    def fail(argv, **kwargs):
        raise error

    paths, runner = _with_a_first_count(tmp_path, capsys), _Runner()
    _replace_failures(tmp_path, [BOOM] * 10, NOW + WEEK)
    code, output = _run(paths, capsys, now=NOW + WEEK, runner=fail)
    assert (code, output["output_state"]) == (2, "error")
    code, _ = _run(paths, capsys, now=NOW + WEEK + HOUR, runner=runner)
    assert (code, len(runner.calls)) == (1, 1) and output["grown"][0]["key"] in runner.calls[0][-1]


@pytest.mark.parametrize("argv", [[], ["--dry-run"]])
@pytest.mark.parametrize("content", [b"[]", b"null", b"{oops", b"", b"\xff\xfe"])
def test_a_broken_known_file_stops_the_digest_and_is_named(tmp_path, capsys, content, argv):
    paths, runner = _home(tmp_path, ONE_FAILURE), _Runner()
    known = tmp_path / STATE / "failed-calls-known.json"
    known.parent.mkdir(parents=True)
    known.write_bytes(content)
    code, result = _run(paths, capsys, *argv, runner=runner)
    assert (code, result["output_state"], runner.calls) == (2, "error", [])
    assert any(str(known) in reason for reason in result["reasons"])
    assert known.read_bytes() == content


@pytest.mark.parametrize("argv", [[], ["--dry-run"]])
def test_a_broken_run_log_stops_the_digest_and_its_line_is_named(tmp_path, capsys, argv):
    paths, runner = _with_a_first_count(tmp_path, capsys), _Runner()
    log = tmp_path / STATE / RUNS
    broken = log.read_text() + "{oops\n"
    log.write_text(broken)
    code, result = _run(paths, capsys, *argv, now=NOW + WEEK, runner=runner)
    assert (code, result["output_state"], runner.calls) == (2, "error", [])
    reasons = " ".join(result["reasons"])
    assert str(log) in reasons and re.search(r"\bline 2\b", reasons.replace(str(log), ""))
    assert log.read_text() == broken


def test_missing_transcripts_are_an_error(tmp_path, capsys):
    code, result = _run(DigestPaths(home=tmp_path, merge_gate_events_folder=tmp_path / "gate"), capsys)
    assert (code, result["output_state"]) == (2, "error") and result["reasons"]


def test_a_forked_call_counts_once_and_a_subagents_calls_count_as_its_agents(tmp_path, capsys):
    paths = _home(tmp_path, [BOOM])
    (folder,) = tmp_path.glob(".claude/projects/*")
    text = (folder / "s.jsonl").read_text()
    (folder / "fork.jsonl").write_text(text)
    subagent = folder / "s" / "subagents" / "agent-abcdef12.jsonl"
    subagent.parent.mkdir(parents=True)
    subagent.write_text(re.sub(r'"([tcmr]0)"', r'"other-\1"', text))
    _, output = _run(paths, capsys)
    assert (output["tool_calls"], output["failed_calls"], set(output["by_agent"])) == (2, 2, {"ned-box:a"})
    assert list(_log(paths)[-1]["mistakes"].values()) == [2]


# --- the kind of a failure ---


def test_a_usage_error_from_a_deeply_nested_module_keeps_its_kind_and_whole_name():
    prog = "uv run --project PATH python -m nn.operations.maintenance.instructions_export_drift_check.instructions_export_drift_check"
    errors = ("unrecognized arguments: --x", "the following arguments are required: --y")
    (kind, stable), (other_kind, other_stable) = (classify("Bash", f"Exit code 2 ⏎ usage: {prog} [-h] ⏎ {prog}: error: {error}") for error in errors)
    assert kind == other_kind == CLI_USAGE and errors[0].split(":")[0] in stable and stable != other_stable


@pytest.mark.parametrize(
    ("result", "is_usage"),
    [
        ("usage: python -m nn.x.transcript_sweep [-h]\ntranscript_sweep: error: unrecognized arguments: --x", True),
        ("usage: python -m nn.x.transcript_sweep\n       [-h]\n       [--minutes N]\ntranscript_sweep: error: unrecognized arguments: --x", True),
        ("python -m nn.x.transcript_sweep: error: unrecognized arguments: --x", True),
        ("transcript_sweep: error: NnGdocsError: the server answered 503", False),
    ],
    ids=["after a usage line", "usage over several lines", "whole name", "no usage line"],
)
def test_an_error_line_is_a_usage_error_after_a_usage_line_or_with_the_whole_name(tmp_path, capsys, result, is_usage):
    paths = _home(tmp_path, [("python -m nn.x.transcript_sweep", f"Exit code 2\n{result}")])
    _, output = _run(paths, capsys)
    assert output["failed_calls"] == 1 and (output["by_kind"].get(CLI_USAGE, 0) == 1) is is_usage


@pytest.mark.parametrize("command", ["git push", "uv run python -m nn.x.y"])
def test_a_long_usage_text_without_an_error_line_is_handled_at_once_and_is_no_usage_error(tmp_path, capsys, command):
    paths = _home(tmp_path, [(f"{command} -h", f"Exit code 129\n{command_failure.long_usage(command)}")])
    with command_failure.time_limit():
        _, output = _run(paths, capsys)
    assert output["failed_calls"] == 1 and CLI_USAGE not in output["by_kind"]


def _nn_gdocs_timeout() -> str:
    """What a tool reports when nn-gdocs, run through NN's shared wrapper, is still running at its time limit."""

    def never_finishes(command, *, timeout, **_):
        raise subprocess.TimeoutExpired(command, timeout)

    with pytest.raises(NnGdocsError) as raised:
        run_nn_gdocs(["read", "X"], nn_gdocs="/x/nn-gdocs", run=never_finishes)
    return f"NnGdocsError: {raised.value}"


@pytest.mark.parametrize(
    ("reason", "is_timeout"),
    [
        ("TimeoutExpired: Command '['git', 'fetch']' timed out after 60 seconds", True),
        (_nn_gdocs_timeout(), True),
        ("the job ran past --timeout 600s and was stopped", True),
        ("git fetch took longer than 60 seconds", True),
        ("git fetch didn't finish within 20 seconds", True),
        ("the server did not return within 30s", True),
        ("the page ran past 3 sections", False),
    ],
    ids=["python's words", "nn-gdocs wrapper", "ran past an option", "took longer", "didn't finish", "did not return", "no time"],
)
def test_an_error_line_of_a_tool_that_names_a_timeout_is_a_timeout(tmp_path, capsys, reason, is_timeout):
    tool = "instructions_export_drift_check"
    _, output = _run(_home(tmp_path, [(f"python -m nn.operations.maintenance.{tool}", f"Exit code 2\n{tool}: error: {reason}")]), capsys)
    assert output["failed_calls"] == 1 and (output["by_kind"].get("timeout", 0) == 1) is is_timeout


@pytest.mark.parametrize("case", command_failure.RESULTS)
def test_what_a_command_really_prints_is_a_usage_error_only_if_it_has_one(tmp_path, capsys, case):
    result, is_usage = command_failure.results(capsys)[case]
    _, output = _run(_home(tmp_path, [(command_failure.COMMAND, f"Exit code 2\n{result}")]), capsys)
    assert output["failed_calls"] == 1 and (output["by_kind"].get(CLI_USAGE, 0) == 1) is is_usage


@pytest.mark.parametrize(
    ("reasons", "same"),
    [
        (("the server answered 503", "the server answered 503"), True),
        (("NnGdocsError: the server is busy", "KeyError: no such page"), False),
        (("NnGdocsError: the page could not be read, because the server is busy", "NnGdocsError: the page could not be read, because it is gone"), True),
    ],
    ids=["same", "different", "same start"],
)
def test_two_runtime_errors_of_a_command_are_the_same_mistake_only_with_the_same_text(tmp_path, capsys, reasons, same):
    failures = [(command_failure.COMMAND, f"Exit code 2\n{command_failure.runtime_error(capsys, reason)}") for reason in reasons]
    mistakes, _ = _count_mistakes(tmp_path, capsys, failures)
    assert len(mistakes) == (1 if same else 2)


@pytest.mark.parametrize(
    ("errors", "same"),
    [
        (("Exit code 1\nthe upload timed out\nbye", "Exit code 1\nthe calendar search timed out\nbye"), False),
        (("Exit code 1\nthe upload timed out\nbye", "Exit code 1\nthe upload timed out\nsee the log"), True),
    ],
    ids=["other", "same"],
)
def test_two_timeouts_are_the_same_mistake_only_if_the_line_that_says_so_is_the_same(tmp_path, capsys, errors, same):
    mistakes, by_kind = _count_mistakes(tmp_path, capsys, [("deploy x", error) for error in errors])
    assert (by_kind, len(mistakes)) == ({"timeout": 2}, 1 if same else 2)


# --- skipped transcript lines ---

ONE_FAILURE = [("true", "Exit code 1")]


def _add_unusable_lines(home: Path, name: str, count: int) -> str:
    """Write a transcript with this many unusable lines and one good call, and return its path."""
    (folder,) = home.glob(".claude/projects/*")
    path = folder / name
    good = re.sub(r'"([tcm]0)"', rf'"{name}-\1"', json.dumps(_records(ONE_FAILURE)[0]))  # a record of its own, not a copy
    path.write_text("{oops\n" * count + good + "\n")
    return str(path)


def _run_at(paths, capsys, now, runner):
    """Run the digest at a time when every transcript has just changed, so that all are read."""
    for path in paths.home.glob(".claude/projects/*/*.jsonl"):
        os.utime(path, (now.timestamp(), now.timestamp()))
    return _run(paths, capsys, now=now, runner=runner)


def test_skipped_lines_are_sent_even_with_no_mistake_and_each_file_only_once(tmp_path, capsys):
    paths, runner = _home(tmp_path, ONE_FAILURE), _Runner()
    file = _add_unusable_lines(tmp_path, "bad.jsonl", 37)
    code, result = _run(paths, capsys, runner=runner)
    assert (code, result["output_state"], result["grown"]) == (1, "posted", [])
    assert result["skipped_lines"] == [{"file": file, "lines": 37}]
    (message,) = runner.calls
    assert message[message.index("--from") + 1] == "failed-calls-digest"
    assert message[message.index("--to") + 1] == "maintenance_manager"
    assert file in message[-1] and "37" in message[-1].replace(file, "")

    code, result = _run_at(paths, capsys, NOW + WEEK, runner)
    assert (code, result["output_state"]) == (0, "nothing_new")
    assert result["skipped_lines"] == [{"file": file, "lines": 37}]
    assert len(runner.calls) == 1


def test_a_file_is_reported_again_when_its_number_of_skipped_lines_changes(tmp_path, capsys):
    paths, runner = _home(tmp_path, ONE_FAILURE), _Runner()
    changed, same = _add_unusable_lines(tmp_path, "changed.jsonl", 37), _add_unusable_lines(tmp_path, "same.jsonl", 41)
    _run(paths, capsys, runner=runner)
    _add_unusable_lines(tmp_path, "changed.jsonl", 38)
    code, _ = _run_at(paths, capsys, NOW + WEEK, runner)
    assert code == 1 and len(runner.calls) == 2
    assert changed in runner.calls[1][-1] and "38" in runner.calls[1][-1].replace(changed, "")
    assert same not in runner.calls[1][-1]


def test_a_file_with_the_same_skipped_lines_is_reported_again_only_after_14_days(tmp_path, capsys):
    paths, runner = _home(tmp_path, ONE_FAILURE), _Runner()
    file = _add_unusable_lines(tmp_path, "bad.jsonl", 37)
    assert _run_at(paths, capsys, NOW, runner)[0] == 1
    assert _run_at(paths, capsys, NOW + timedelta(days=7), runner)[0] == 0
    assert len(runner.calls) == 1
    assert _run_at(paths, capsys, NOW + timedelta(days=15), runner)[0] == 1
    assert len(runner.calls) == 2 and file in runner.calls[1][-1]


def test_skipped_lines_and_new_mistakes_go_in_one_message(tmp_path, capsys):
    paths, runner = _with_a_first_count(tmp_path, capsys), _Runner()
    _replace_failures(tmp_path, [BOOM] * 10, NOW + WEEK)
    file = _add_unusable_lines(tmp_path, "bad.jsonl", 37)
    code, output = _run_at(paths, capsys, NOW + WEEK, runner)
    (message,) = runner.calls
    assert code == 1 and output["grown"][0]["key"] in message[-1] and file in message[-1]


@pytest.mark.parametrize(("files", "listed", "more"), [(12, 12, None), (15, 12, "3")])
def test_a_message_lists_12_files_with_skipped_lines_and_says_how_many_more(tmp_path, capsys, files, listed, more):
    paths, runner = _home(tmp_path, ONE_FAILURE), _Runner()
    names = [_add_unusable_lines(tmp_path, f"bad-{chr(ord('a') + i)}.jsonl", 40 + i) for i in range(files)]
    _, result = _run(paths, capsys, runner=runner)
    assert {item["file"] for item in result["skipped_lines"]} == set(names)
    text = runner.calls[0][-1]
    assert sum(name in text for name in names) == listed
    if more:
        rest = "\n".join(line for line in text.splitlines() if not any(name in line for name in names))
        assert re.search(rf"\b{more}\b", rest)
    log = (tmp_path / ".local/state/nn-agents/maintenance_manager/failed-calls-digest.jsonl").read_text()
    assert all(name in log for name in names)
    assert _run_at(paths, capsys, NOW + WEEK, runner)[0] == 0 and len(runner.calls) == 1  # those not listed count as reported too


def test_a_dry_run_shows_skipped_lines_but_does_not_record_them_as_reported(tmp_path, capsys):
    paths, runner = _home(tmp_path, ONE_FAILURE), _Runner()
    file = _add_unusable_lines(tmp_path, "bad.jsonl", 37)
    code, result = _run(paths, capsys, "--dry-run", runner=runner)
    assert (code, result["output_state"], runner.calls) == (1, "posted", [])
    assert file in result["entry"] and any(paths.known_file.name in action for action in result["planned"])
    code, _ = _run(paths, capsys, runner=runner)
    assert code == 1 and file in runner.calls[0][-1]


def test_skipped_lines_whose_message_failed_are_sent_by_the_next_run(tmp_path, capsys):
    paths = _home(tmp_path, ONE_FAILURE)
    file = _add_unusable_lines(tmp_path, "bad.jsonl", 37)
    code, result = _run(paths, capsys, runner=_Runner(returncode=1))
    assert (code, result["output_state"]) == (2, "error")
    runner = _Runner()
    code, result = _run(paths, capsys, runner=runner)
    assert (code, result["output_state"]) == (1, "posted")
    assert runner.calls[0][-1].count(file) == 1  # in the kept text
    assert _run_at(paths, capsys, NOW + WEEK, runner)[0] == 0 and len(runner.calls) == 1  # and not listed again


@pytest.mark.parametrize("line", ["{oops", "[1, 2]", '{"type": "user", "timestamp": "2026-12-09T12:00:00"}'])
def test_an_unusable_line_does_not_hide_the_mistakes_in_its_file(tmp_path, capsys, line):
    paths = _with_a_first_count(tmp_path, capsys)
    _replace_failures(tmp_path, [BOOM] * 10, NOW + WEEK)
    (transcript,) = tmp_path.glob(".claude/projects/*/s.jsonl")
    transcript.write_text(line + "\n" + transcript.read_text())
    code, result = _run_at(paths, capsys, NOW + WEEK, _Runner())
    assert (code, result["failed_calls"], [item["count"] for item in result["grown"]]) == (1, 10, [10])
    assert result["skipped_lines"] == [{"file": str(transcript), "lines": 1}]


# --- which failures are the same mistake ---


def test_denials_by_the_built_in_safety_check_are_denials(tmp_path, capsys):
    denial = "Permission for this command was denied by a built-in Claude Code safety check: sleep 900 could time out."
    mistakes, by_kind = _count_mistakes(tmp_path, capsys, [("sleep 900", denial)] * 2)
    assert (by_kind, list(mistakes.values())) == ({"denial": 2}, [2])


HOOK_REFUSAL = "PreToolUse:Bash hook error: "
NN_REFUSAL = f"{HOOK_REFUSAL}Refused by NN's agent_tool_call_check, and nothing was run: "
STARTED_TOO_OFTEN = "it was started 6 times in the last hour, which is the cap for one agent. Send again in 3 min."
TOO_MANY_AGENTS = "30 agents are running, which is the most allowed at once. Send again when one of them has parked."


def _unsent(agent, reason):
    return ("SendMessage", {"to": agent, "message": "hi"}), f"Message not sent. {agent} isn't running and couldn't be started: {reason}"


@pytest.mark.parametrize(
    ("first", "second", "differ"),
    [
        (("python3 a.py", "Traceback ⏎ KeyError: 'x'"), ("cp a", "Traceback ⏎ KeyError: other words"), False),
        (("python3 a.py", "Traceback ⏎ KeyError: 'x'"), ("python3 a.py", "Traceback ⏎ ValueError: 'x'"), True),
        (("ls a", "Exit code 2 ⏎ one"), ("ls b", "Exit code 2 ⏎ two words"), False),
        (("ls a", "Exit code 2 ⏎ one"), ("ls a", "Exit code 3 ⏎ one"), True),
        (("ls a", "Exit code 2 ⏎ one"), ("cp a", "Exit code 2 ⏎ one"), True),
        # which program a Bash call counts under
        (("uv run python -m nn.x.y read a", "Exit code 2 ⏎ one"), ("cd ~/NN && python3 -m nn.x.y write b | tail -5", "Exit code 2 ⏎ two"), False),
        (("python -m nn.x.y", "Exit code 2 ⏎ one"), ("python -m nn.x.z", "Exit code 2 ⏎ one"), True),
        (("python -m nn.x.y; python -m nn.x.z", "Exit code 2 ⏎ one"), ("python -m nn.x.z", "Exit code 2 ⏎ two"), False),
        (("gh api x | python3 -m json.tool", "Exit code 2 ⏎ one"), ("gh api y", "Exit code 2 ⏎ two"), False),
        (("git push", "Exit code 2 ⏎ one"), ("cd ~/NN && git push origin x | tail -3; echo done", "Exit code 2 ⏎ two"), False),
        (("git push", "Exit code 2 ⏎ one"), ("export A=1; timeout 60 env B=2 git push; sleep 5", "Exit code 2 ⏎ two"), False),
        (("timeout 60s git push", "Exit code 2 ⏎ one"), ("timeout -k 5s 1m git push", "Exit code 2 ⏎ two"), False),
        (("git push", "Exit code 2 ⏎ one"), ("git fetch", "Exit code 2 ⏎ one"), True),
        (("python3 - <<'EOF'\nEOF = 1\ngit push\nEOF", "Exit code 2 ⏎ one"), ("python3 a.py", "Exit code 2 ⏎ two"), False),
        (("git push; gh pr view 1", "Exit code 2 ⏎ one"), ("gh pr view 2", "Exit code 2 ⏎ two"), False),
        (("cd a && cat b", "Exit code 2 ⏎ one"), ("cat c", "Exit code 2 ⏎ two"), False),
        (("cd a && cat b", "Exit code 2 ⏎ one"), ("cd a && grep x b", "Exit code 2 ⏎ one"), True),
        (
            ("nn-gdocs read DOC", "Exit code 2 ⏎ one"),
            ('G="$HOME/bin/nn-gdocs --account claude"; $G read DOC', "Exit code 2 ⏎ two"),
            False,
        ),
        (
            ('G="$HOME/bin/nn-gdocs --account claude"; $G read DOC', "Exit code 2 ⏎ one"),
            ('G="$HOME/bin/nn-gdocs --account claude"; $G export DOC', "Exit code 2 ⏎ one"),
            True,
        ),
        (("nn-gdocs read DOC", "Exit code 2 ⏎ one"), ('G=~/bin/nn-gdocs; "$G" -a claude read DOC', "Exit code 2 ⏎ two"), False),
        (('G=~/bin/nn-gdocs; "$G" read DOC', "Exit code 2 ⏎ one"), ('G=~/bin/nn-gdocs; "$G" export DOC', "Exit code 2 ⏎ one"), True),
        (("nn-gdocs -a claude read DOC", "Exit code 2 ⏎ one"), ("nn-gdocs -a claude export DOC", "Exit code 2 ⏎ one"), True),
        (("nn-gdocs doc_draft_save DOC", "Exit code 2 ⏎ one"), ("nn-gdocs doc_draft_apply DOC", "Exit code 2 ⏎ one"), True),
        (
            ("nn-gdocs read", "Exit code 2 ⏎ nn-gdocs: error: unrecognized arguments: --x"),
            ("nn-gdocs read", "Exit code 2 ⏎ nn-gdocs: error: the following arguments are required: DOC"),
            True,
        ),
        # a command whose name alone is longer than the 40 characters
        (
            (
                "python -m nn.operations.maintenance.transcript_sweep_timer_run",
                "Exit code 2 ⏎ python -m nn.operations.maintenance.transcript_sweep_timer_run: error: unrecognized arguments: --x",
            ),
            (
                "python -m nn.operations.maintenance.transcript_sweep_timer_run",
                "Exit code 2 ⏎ python -m nn.operations.maintenance.transcript_sweep_timer_run: error: the following arguments are required: FILE",
            ),
            True,
        ),
        (("rm a", f"{NN_REFUSAL}if $S were empty, this rm could delete from /."), ("rm a", f"{NN_REFUSAL}this would change PATH"), True),
        (
            ("rm a", f"{NN_REFUSAL}if $S were empty, this rm could delete from /."),
            ("rm b", f"{NN_REFUSAL}if $S were empty, this rm could delete from the home folder."),
            False,
        ),
        (
            ("rm a", f"{NN_REFUSAL}if $S were empty, this rm could delete from /."),
            ("rm a", f"{NN_REFUSAL}if $TMPDIR were empty, this rm could delete from /."),
            False,
        ),
        (
            ("rm a", f"{NN_REFUSAL}git status failed: TimeoutExpired: git timed out after 5 seconds"),
            ("rm a", f"{NN_REFUSAL}the rules can't be read: TimeoutExpired: cat timed out after 5 seconds"),
            True,
        ),
        (
            ("python -m nn.x", "Exit code 2 ⏎ x: error: calendar search timed out"),
            ("python -m nn.x", "Exit code 2 ⏎ x: error: upload of the file timed out"),
            True,
        ),
        (("ls a", "sed from '/a' was blocked by a rule"), ("ls a", f"sed from '{'/a_long_folder_name' * 8}' was blocked by a rule"), False),
        (_unsent("tools_manager", STARTED_TOO_OFTEN), _unsent("tools_manager", TOO_MANY_AGENTS), True),
        (_unsent("tools_manager", STARTED_TOO_OFTEN), _unsent("prose_review_system_test_manager", STARTED_TOO_OFTEN), False),
        (("rm a", f"{HOOK_REFUSAL}This command would delete a folder"), ("rm a", f"{HOOK_REFUSAL}This command would change PATH"), True),
    ],
)
def test_which_two_failures_are_the_same_mistake(tmp_path, capsys, first, second, differ):
    mistakes, _ = _count_mistakes(tmp_path, capsys, [first, second])
    assert len(mistakes) == (2 if differ else 1)


def _edit_refusal(path):
    reason = (
        f"this would change {path}. /home/x/NN is the shared checkout, which stays on main and is never edited: other agents and running tools use its files."
    )
    return ("Edit", {"file_path": path}), NN_REFUSAL.replace("Bash", "Edit") + reason


@pytest.mark.parametrize(
    "failures",
    [
        [_edit_refusal("/home/x/NN/a.md"), _edit_refusal(f"/home/x/NN/{'a_long_folder_name/' * 12}a.md")],
        [("rm a", f"{NN_REFUSAL}if ${name} were empty, this rm could delete from /.") for name in ("S", "TMPDIR")],
        [("rm a", f"{HOOK_REFUSAL}Permission for this action was denied by the rules for {path}") for path in ("/home/x/a", "/srv/b/c")],
        [_unsent(agent, TOO_MANY_AGENTS) for agent in ("tools_manager", "prose_review_system_test_manager")],
    ],
    ids=["path", "shell variable", "denial wording", "agent"],
)
def test_refusals_by_a_hook_that_differ_only_in_a_variable_part_are_one_mistake(tmp_path, capsys, failures):
    mistakes, by_kind = _count_mistakes(tmp_path, capsys, failures)
    assert (by_kind, list(mistakes.values())) == ({"other": 2}, [2])


# --- the search for signs of root causes ---

BACK = make_sign("back_sign", pattern="Exit code 1")  # hit once by ONE_FAILURE
COSTLY = make_sign("costly_sign", pattern="Exit code 1", fixed=None, fix_cost=1)


def _with_signs(tmp_path, failures, *signs):
    paths = _home(tmp_path, failures)
    write_signs(paths.signs_file, *signs)
    return paths


def test_a_fixed_problem_that_is_back_is_sent_even_with_no_mistake(tmp_path, capsys):
    paths, runner = _with_signs(tmp_path, ONE_FAILURE, BACK, make_sign("quiet_sign")), _Runner()
    code, result = _run(paths, capsys, runner=runner)
    assert (code, result["output_state"], result["grown"], result["sign_hits"]) == (1, "posted", [], {"back_sign": 1})
    (message,) = runner.calls
    for part in ("back_sign", "the boiler bursts", "PR 98765", "boiler_manager"):
        assert part in message[-1], part
    assert "quiet_sign" not in message[-1]
    assert json.loads(paths.runs_log.read_text())["sign_hits"] == {"back_sign": 1}


CUT_CALL = ("nn-gdocs read X --min-col 3", "Exit code 2 ⏎ nn-gdocs: error: unrecognized arguments: --min-col 3")


def test_the_counts_of_a_cut_stay_once_its_60_days_are_over(tmp_path, capsys):
    paths = _home(tmp_path, [])
    write_signs(paths.cut_names_file, make_cut(cut=(NOW - timedelta(days=59)).isoformat()))
    counts = []
    for days in (0, 2, 3):  # the second still covers the last day of the 60, the third none of them
        now = NOW + timedelta(days=days)
        _replace_failures(tmp_path, [CUT_CALL], now)
        _run(paths, capsys, now=now)
        counts.append(read_counts(tmp_path)["cut:nn-gdocs:--min-col"])
    assert counts[2] == counts[1] and [count["hits"] for count in counts] == [1, 1, 1] and counts[0]["days"] == 1


def test_a_call_of_what_was_cut_is_sent_and_counted(tmp_path, capsys):
    paths, runner = _home(tmp_path, [CUT_CALL]), _Runner()
    write_signs(paths.cut_names_file, make_cut(), make_cut(name="--quiet"))
    code, result = _run(paths, capsys, runner=runner)
    cut = "cut:nn-gdocs:--min-col"
    assert (code, result["output_state"], result["sign_hits"], read_counts(tmp_path)[cut]["hits"]) == (1, "posted", {cut: 1}, 1)
    (message,) = runner.calls
    assert all(part in message[-1] for part in (f"--judged {cut}", "PR 87654", "valve_manager")) and "--quiet" not in message[-1]


@pytest.mark.parametrize(("judge", "hits"), [(Judge(), 1), (Judge(lambda hit: "no"), 0), (Judge(failed_calls=(0,)), 1)], ids=["yes", "no", "no answer"])
def test_the_digest_asks_the_model_about_the_hits_of_a_sign_with_a_question(tmp_path, capsys, judge, hits):
    paths, runner = _with_signs(tmp_path, ONE_FAILURE, {**BACK, "question": "Is it back?"}), _Runner()
    code, result = _run(paths, capsys, runner=runner, model=judge)
    assert (code, result["sign_hits"], len(judge.calls)) == (hits, {"back_sign": 1} if hits else {}, 1)
    assert read_counts(tmp_path)["back_sign"]["hits"] == hits
    assert ["back_sign" in message[-1] for message in runner.calls] == [True] * hits
    assert not judge.failed_calls or "claude exited 1" in runner.calls[0][-1]


def _sign_search(paths, capsys, days, *argv, runner=None):
    """A search that many days after NOW, with a call an hour before that the signs find."""
    now = NOW + timedelta(days=days)
    _replace_failures(paths.home, ONE_FAILURE, now)
    return _run(paths, capsys, *argv, now=now, runner=runner)


def test_each_event_is_counted_once_by_the_daily_searches_for_signs(tmp_path, capsys):
    paths, runner = _with_signs(tmp_path, [], COSTLY), _Runner()
    folder = next(tmp_path.glob(".claude/projects/*"))
    # when the failures were, in days after NOW: in each search's time, and one exactly where the first ended
    for number, day in enumerate((-0.5, 0, 0.5, 1.5, 2.4)):
        failure = "".join(json.dumps(record) + "\n" for record in _records(ONE_FAILURE))
        text = re.sub(r'"([tcmr])0"', rf'"\g<1>-{number}"', failure).replace(IN_WINDOW, (NOW + timedelta(days=day)).isoformat())
        (folder / f"failure-{number}.jsonl").write_text(text)
        os.utime(folder / f"failure-{number}.jsonl", ((NOW + timedelta(days=3)).timestamp(),) * 2)
    # when the digest runs, whether it searches for signs, and the days counted by then
    for days, searches, counted_days in ((0, True, 1), (0.9, False, 1), (1, True, 2), (2.5, True, 3.5)):
        code, result = _run(paths, capsys, now=NOW + timedelta(days=days), runner=runner)
        assert (code, "sign_hits" in result, result["output_state"]) == (0, searches, "nothing_new" if searches else "not_due")
        assert read_counts(tmp_path)["costly_sign"]["days"] == counted_days
    assert read_counts(tmp_path)["costly_sign"]["hits"] == 5


def test_early_hits_of_a_fix_are_not_counted(tmp_path, capsys):
    paths = _with_signs(tmp_path, ONE_FAILURE, make_sign("back_sign", pattern="Exit code 1", fixed="2026-12-09T10:00:01Z"))
    code, result = _run(paths, capsys)
    assert (code, result["sign_hits"], read_counts(tmp_path)["back_sign"]["hits"]) == (0, {}, 0)


def test_signs_are_searched_for_once_a_day_between_two_counts(tmp_path, capsys):
    paths, runner = _with_a_first_count(tmp_path, capsys), _Runner()
    write_signs(paths.signs_file, BACK)
    _replace_failures(tmp_path, [BOOM] * 10 + ONE_FAILURE, NOW + 10 * HOUR)
    code, result = _run(paths, capsys, now=NOW + 24 * HOUR, runner=runner)
    assert (code, result["output_state"], result["sign_hits"], "window" in result) == (1, "posted", {"back_sign": 1}, False)
    assert "back_sign" in runner.calls[0][-1]
    line = _log(paths)[-1]
    assert (line["window"], line["mistakes"], line["grown"], line["sign_hits"]) == (None, None, None, {"back_sign": 1})
    _assert_not_due(paths, capsys, NOW + 47 * HOUR)
    code, result = _run(paths, capsys, now=NOW + 48 * HOUR, runner=runner)
    assert (code, result["output_state"], len(runner.calls)) == (0, "nothing_new", 1)
    (transcript,) = tmp_path.glob(".claude/projects/*/s.jsonl")
    os.utime(transcript, ((NOW + WEEK).timestamp(),) * 2)
    code, result = _run(paths, capsys, now=NOW + WEEK, runner=runner)  # the count goes back to the last count, not to the last search for signs
    assert (code, result["failed_calls"], [item["count"] for item in result["grown"]]) == (1, 11, [10])


def test_the_cost_of_an_unfixed_problem_is_sent_once(tmp_path, capsys):
    paths, runner = _with_signs(tmp_path, ONE_FAILURE, COSTLY), _Runner()
    for day in range(6):
        assert _sign_search(paths, capsys, day, runner=runner)[0] == 0
    counts = read_counts(tmp_path)
    code, result = _sign_search(paths, capsys, 6, "--dry-run", runner=runner)
    assert code == 1 and "costly_sign" in result["entry"] and read_counts(tmp_path) == counts
    assert _sign_search(paths, capsys, 6, runner=runner)[0] == 1  # the saved 6 days and this one make 7
    (message,) = runner.calls
    assert "costly_sign" in message[-1]
    assert _sign_search(paths, capsys, 7, runner=runner)[0] == 0 and len(runner.calls) == 1


def test_a_dry_run_leaves_the_counts_alone(tmp_path, capsys):
    paths = _with_signs(tmp_path, ONE_FAILURE, BACK)
    _run(paths, capsys)
    before = read_counts(tmp_path)
    code, result = _sign_search(paths, capsys, 1, "--dry-run")
    assert code == 1 and "back_sign" in result["entry"] and read_counts(tmp_path) == before != {}


@pytest.mark.parametrize(
    ("signs", "counts", "post"), [([BACK], True, True), ([COSTLY], True, False), (None, False, True)], ids=["entry", "no entry", "search fails"]
)
def test_a_dry_run_plans_the_counts_file_and_the_post(tmp_path, capsys, signs, counts, post):
    paths = _with_signs(tmp_path, ONE_FAILURE, *(signs or []))
    if signs is None:
        paths.signs_file.write_text("{oops")
    code, result = _run(paths, capsys, "--dry-run")
    planned = "\n".join(result["planned"])
    assert ("recurrence_patterns_counts.json" in planned) is counts
    assert (code, any("signs" in action and "counts.json" not in action for action in result["planned"])) == (int(post), post)
    _run(paths, capsys)
    assert (paths.known_file.name in planned) == paths.known_file.exists() == (signs is None)  # it keeps the error that was told


def test_a_digest_that_was_not_sent_keeps_its_signs_and_counts(tmp_path, capsys):
    paths, runner = _with_signs(tmp_path, ONE_FAILURE, COSTLY), _Runner()
    codes = [_sign_search(paths, capsys, day, runner=_Runner(returncode=1))[0] for day in range(7)]
    assert codes == [0] * 6 + [2]
    counts = read_counts(tmp_path)["costly_sign"]
    assert (counts["hits"], counts["days"]) == (7, 7)
    assert _sign_search(paths, capsys, 7, runner=runner)[0] == 1
    assert runner.calls[0][-1].count("costly_sign") == 1  # in the kept text, and not again


@pytest.mark.parametrize("broken", ["signs", "counts"])
def test_a_search_that_fails_does_not_stop_the_digest(tmp_path, capsys, broken):
    paths, runner = _with_a_first_count(tmp_path, capsys), _Runner()
    write_signs(paths.signs_file, BACK)
    counts = tmp_path / STATE / "recurrence_patterns_counts.json"
    counts.write_text("[]" if broken == "counts" else "{}")
    if broken == "signs":
        paths.signs_file.write_text("{oops")
    before = counts.read_text()
    _replace_failures(tmp_path, [BOOM] * 10 + ONE_FAILURE, NOW + WEEK)
    code, result = _run(paths, capsys, now=NOW + WEEK, runner=runner)
    name = "signs.json" if broken == "signs" else counts.name
    assert (code, result["output_state"]) == (1, "posted") and "sign_hits" not in result
    assert any(name in warning for warning in result["warnings"])
    assert result["grown"][0]["key"] in runner.calls[0][-1] and name in runner.calls[0][-1]
    assert counts.read_text() == before and _log(paths)[-1]["sign_hits"] is None
    if broken == "signs":
        paths.signs_file.write_text("\n\n\n{oops")  # the same error, on another line
    code, result = _run(paths, capsys, now=NOW + WEEK + HOUR, runner=runner)  # it is tried again, and the same error isn't told again
    assert (code, len(runner.calls)) == (0, 1) and any(name in warning for warning in result["warnings"])
    counts.write_text("{}")
    write_signs(paths.signs_file, BACK)
    code, result = _run(paths, capsys, now=NOW + WEEK + 2 * HOUR, runner=runner)
    assert (code, result["sign_hits"]) == (1, {"back_sign": 1})


def test_a_digest_that_stops_before_the_search_leaves_the_counts_alone(tmp_path, capsys):
    paths = _with_signs(tmp_path, ONE_FAILURE, BACK)
    paths.known_file.parent.mkdir(parents=True, exist_ok=True)
    paths.known_file.write_text("[]")
    assert _run(paths, capsys)[0] == 2 and read_counts(tmp_path) == {}


# --- the report of unusual events ---

EVENT_FILE = "src/nn/boiler/boiler.py"
PLACE = {"owner": "boiler_manager", "id": "0a" * 16, "file": EVENT_FILE, "events": 2}


class _EventRunner(_Runner):
    """A fake send tool that refuses the messages about unusual events for this reason, if there is one."""

    refusal = ""

    def __call__(self, argv, **kwargs):
        if not (self.refusal and "unusual-events-report" in argv):
            return super().__call__(argv, **kwargs)
        answer = json.dumps({"output_state": "not_sent", "sent": [], "refused": {argv[-1]: self.refusal}, "unknown": {}})
        return subprocess.CompletedProcess(argv, 1, stdout=answer, stderr=self.refusal)

    def recipients(self):
        return [call[call.index("--to") + 1] for call in self.calls]


def _with_an_event(tmp_path, capsys):
    """A home whose digest has just counted, so that nothing is due for a day, and which then gets an unusual event, as does the merge gate."""
    paths = _home(tmp_path, ONE_FAILURE)
    (tmp_path / ".config/nn-agents/nn-agents.json").write_text(json.dumps({"agents": {"boiler_manager": {}, "maintenance_manager": {}}}))
    assert _run(paths, capsys)[1]["unusual_events"] == []
    empty = dict.fromkeys(("agent", "session", "run", "program", "error", "error_at"), "")
    event = {"time": f"{NOW:%Y-%m-%dT%H:%M:%SZ}", "kind": "warning", "message": "The boiler is cold", "values": {}, "checkout": str(tmp_path / "NN")}
    place = {name: PLACE[name] for name in ("owner", "id", "file")}
    for folder in (tmp_path / ".local/state/NN_logs/tools/unusual_events", paths.merge_gate_events_folder):
        folder.mkdir(parents=True)
        (folder / f"{NOW:%Y-%m-%d}.jsonl").write_text(json.dumps({**empty, **event, **place, "function": "heat", "line": 7}) + "\n")
    return paths


def test_the_owner_of_an_unusual_event_is_told_once_though_no_count_is_due(tmp_path, capsys):
    paths, runner = _with_an_event(tmp_path, capsys), _EventRunner()
    before = {path: path.read_bytes() for path in (tmp_path / STATE).iterdir()}
    at = NOW + HOUR / 2
    code, result = _run(paths, capsys, "--dry-run", now=at, runner=runner)
    assert (code, result["output_state"], result["changed"], result["unusual_events"], runner.calls) == (0, "not_due", True, [PLACE], [])
    for changed, places in ((True, [PLACE]), (False, [])):
        code, result = _run(paths, capsys, now=at, runner=runner)
        assert (code, result["output_state"], result["changed"], result["unusual_events"]) == (0, "not_due", changed, places)
    (message,) = runner.calls
    assert runner.recipients() == ["boiler_manager"] and "The boiler is cold" in message[-1] and "--can_wait" not in message
    assert {path: path.read_bytes() for path in (tmp_path / STATE).iterdir()} == before


def test_a_failed_report_of_unusual_events_is_told_once_for_the_same_error(tmp_path, capsys):
    paths, runner = _with_an_event(tmp_path, capsys), _EventRunner()
    log, at = paths.runs_log.read_text(), NOW + HOUR / 2
    runner.refusal = "claude 4711 stopped at '/home/a/one' with 'red'"
    code, result = _run(paths, capsys, "--dry-run", now=at, runner=runner)  # a dry run sends nothing, so nothing fails
    assert (code, result["unusual_events"]) == (0, [PLACE])
    same = "claude 52 stopped at '/srv/b/two/three' with 'green'"
    for number, (refusal, is_new) in enumerate(((runner.refusal, True), (same, False), ("the box is asleep", True)), start=1):
        runner.refusal, told = refusal, len(runner.calls)
        code, result = _run(paths, capsys, now=at, runner=runner)
        assert (code, result["output_state"], len(runner.calls) - told) == ((1, "posted", 1) if is_new else (0, "not_due", 0)), number
        assert "unusual_events" not in result and any("boiler_manager" in warning for warning in result["warnings"])
    assert set(runner.recipients()) == {"maintenance_manager"} and all("boiler_manager" in call[-1] and "--can_wait" in call for call in runner.calls)
    assert paths.runs_log.read_text() == log
    runner.refusal = ""
    assert _run(paths, capsys, now=at, runner=runner)[1]["unusual_events"] == [PLACE]  # still due


def test_a_failed_report_of_unusual_events_does_not_stop_the_digest(tmp_path, capsys):
    paths, runner = _with_a_first_count(tmp_path, capsys), _Runner()
    record = tmp_path / ".local/state/nn-agents/tools_manager/unusual_events_reported.json"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text("[]")
    now = NOW + WEEK
    _replace_failures(tmp_path, [BOOM] * 10, now)
    code, result = _run(paths, capsys, "--dry-run", now=now)
    assert (code, any(paths.known_file.name in action for action in result["planned"])) == (1, True) and record.name in result["entry"]
    code, result = _run(paths, capsys, now=now, runner=runner)
    assert (code, result["output_state"], "unusual_events" in result) == (1, "posted", False)
    (message,) = runner.calls
    assert result["grown"][0]["key"] in message[-1] and record.name in message[-1] and any(record.name in warning for warning in result["warnings"])
