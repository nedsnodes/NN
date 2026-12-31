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
    DigestPaths,
    build_failures,
    check_answer,
    classify,
    group_failures,
    load_setup,
    name_command,
    run_failed_calls_digest_cli,
)
from nn.operations.maintenance.tests import command_failure__common as command_failure
from nn.operations.maintenance.tests.command_output__common import read_command_output
from nn.operations.maintenance.tests.recurrence_sign__common import Judge, make_cut, make_sign, read_brief_items, read_counts, write_signs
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
        ("The user doesn't want to proceed with this tool use. The tool use was rejected.", DENIAL, ""),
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
        ("Exit code 1 ⏎ 29 passed in 0.4s ⏎ All checks passed!", EXIT_STATUS, "exit 1: All checks passed!"),
        ("Exit code 1", EXIT_STATUS, "exit 1: no output"),
    ],
)
def test_classify_names_kind_and_stable_error(error, kind, stable):
    got_kind, got_stable = classify("Bash", error)
    assert got_kind == kind
    if stable is not None:
        assert got_stable == stable


def test_classify_removes_paths_and_numbers_so_variants_share_a_signature():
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
    assert failures[0].signature == failures[1].signature == "ls | exit_status | exit 2: ls: cannot access"


def test_build_failures_keeps_the_tail_of_a_long_error():
    failures = build_failures([_call("a", "Exit code 1 ⏎ " + "x" * 2000 + " ⏎ KeyError: 'k'", tool_use_id="t")])
    assert failures[0].error.endswith("KeyError: 'k'")
    assert failures[0].kind == TRACEBACK or "KeyError" in failures[0].error


def test_a_repeat_needs_two_calls_or_two_agents():
    groups = group_failures(build_failures([_call("a", "Exit code 9 ⏎ boom", tool_use_id="1"), _call("b", "Exit code 9 ⏎ bang", tool_use_id="2")]))
    assert not any(g.is_repeat for g in groups.values())
    groups = group_failures(build_failures([_call("a", "Exit code 9 ⏎ boom", tool_use_id="1"), _call("b", "Exit code 9 ⏎ boom", tool_use_id="2")]))
    assert all(g.is_repeat for g in groups.values())


def _groups():
    return group_failures(
        build_failures(
            [
                _call("a", "Traceback ⏎ KeyError: 'x'", command="python3 -c 'a'", tool_use_id="1"),
                _call("b", "Traceback ⏎ KeyError: 'y'", command="python3 -c 'b'", tool_use_id="2"),
                _call("a", "Exit code 9 ⏎ boom", tool_use_id="3"),
                _call("c", "Exit code 9 ⏎ bang", command="pgrep -f x", tool_use_id="4"),
            ]
        )
    )


def test_check_answer_recounts_drops_invented_signatures_and_keeps_missed_repeats():
    groups = _groups()
    boom = "ls | exit_status | exit 9: boom"
    bang = "pgrep | exit_status | exit 9: bang"
    answer = {
        "output_state": "answered",
        "repeats": [
            {"name": "merged exits", "signatures": [boom, bang, "made | up"], "count": 99, "fix_place": "instructions", "owner": "a", "fix": "do X"},
            {"name": "lonely", "signatures": [boom], "fix_place": "tool"},
            "junk",
        ],
    }
    repeats, warnings = check_answer(answer, groups)
    by_name = {r.name: r for r in repeats}
    assert by_name["merged exits"].count == 2
    assert by_name["merged exits"].agents == ["a", "c"]
    assert "lonely" not in by_name  # its only signature was already claimed
    assert "python -c | traceback | KeyError: 'X'" in by_name  # the model missed it; code keeps it
    assert any("invented" in w for w in warnings)
    assert any("not an object" in w for w in warnings)


def test_setup_loads_and_its_pack_is_the_prompt():
    setup, pack = load_setup()
    assert setup.kind == "failed-calls-digest"
    assert setup.tools == ()
    assert "Copy each signature exactly as given" in pack.text
    assert "fix_place" in pack.text and "fix_kind" not in pack.text  # else every real answer would count as unsure


# --- the whole run, with transcripts on disk, a fake model and a fake nn-gdocs ---


def _records(errors):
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
        result = {"type": "tool_result", "tool_use_id": f"t{i}", "content": error, "is_error": True}
        record = {"type": "user", "uuid": f"r{i}", "timestamp": IN_WINDOW, "message": {"content": [result]}}
        if error.startswith(("PreToolUse:", "Message not sent.")):  # Claude Code records a hook's refusal this way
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


REPEATED = [
    ("ls ~/a", "Exit code 2 ⏎ ls: cannot access"),
    ("ls ~/b", "Exit code 2 ⏎ ls: cannot access"),
    ("ruff check", "Exit code 1 ⏎ F401 x ⏎ Found 1 error."),
]
LS_SIGNATURE = "ls | exit_status | exit 2: ls: cannot access"


class _Runner:
    def __init__(self, returncode=0, stdout="{}"):
        self.calls = []
        self.returncode, self.stdout = returncode, stdout

    def __call__(self, argv, **kwargs):
        self.calls.append([*argv, *filter(None, [kwargs.get("input")])])  # a message's text comes on stdin
        return subprocess.CompletedProcess(argv, self.returncode, stdout=self.stdout, stderr="" if self.returncode == 0 else "Drive said no")


class _Model:
    def __init__(self, answer=None, state="answered"):
        self.briefs = []
        self.answer = (
            answer
            if answer is not None
            else {
                "output_state": "answered",
                "repeats": [{"name": "guessed paths", "signatures": [LS_SIGNATURE], "fix_place": "instructions", "owner": "a", "fix": "ls first"}],
            }
        )
        self.state = state

    def __call__(self, setup, pack, brief, *, cwd, pack_dir):
        self.briefs.append(brief)
        job = {"model": setup.model, "cost_usd": 0.02, "wall_s": 1.0, "output_state": self.state}
        return {**job, "answer": self.answer} if self.state == "answered" else {**job, "reasons": ["claude exited 1"]}


SEARCH = ("--hours", "24")  # search whether or not a search is due: most tests are about what a search finds


def _run(paths, capsys, *argv, runner=None, model=None):
    """Search the last 24 hours, or the hours that argv gives."""
    argv = argv if "--hours" in argv else (*SEARCH, *argv)
    code = run_failed_calls_digest_cli(list(argv), paths=paths, now=NOW, run=runner or _Runner(), job_runner=model or _Model())
    return code, read_command_output("failed_calls_digest", code, *capsys.readouterr())


def test_run_posts_new_repeats_once_and_logs_each_run(tmp_path, capsys):
    paths, runner, model = _home(tmp_path, REPEATED), _Runner(), _Model()
    code, result = _run(paths, capsys, runner=runner, model=model)
    assert (code, result["output_state"]) == (1, "posted")
    assert result["failed_calls"] == 3
    assert result["by_kind"] == {"exit_status": 2, LINT: 1}
    assert "F401" not in model.briefs[0]  # routine lint stays out of the brief
    argv = runner.calls[0]
    assert argv[2] == "nn.agent_systems.named_agents.send_named_agent_message"
    assert argv[argv.index("--from") + 1] == SENDER
    assert argv[argv.index("--to") + 1] == "maintenance_manager" and "--can_wait" in argv
    assert "guessed paths: 2 calls by ned-box:a, 12-09 12:00Z to 12-09 12:00Z." in argv[-1]
    assert "check whether a fix merged after its last call" in argv[-1]
    assert "Forward each to its owner" in argv[-1]
    assert "ls | exit 2" in json.loads(paths.known_file.read_text())

    code, result = _run(paths, capsys, runner=runner, model=model)
    assert (code, result["output_state"]) == (0, "nothing_new")
    assert len(runner.calls) == 1
    assert len(paths.runs_log.read_text().splitlines()) == 2


def test_a_posted_mistake_in_new_wording_stays_quiet_but_a_new_mistake_posts(tmp_path, capsys):
    paths, runner = _home(tmp_path, REPEATED), _Runner()
    _run(paths, capsys, runner=runner)
    drifted = [("ls ~/c", "Exit code 2 ⏎ ls: cannot open directory"), ("ls ~/d", "Exit code 2 ⏎ ls: cannot open directory")]
    other_home = tmp_path / "next-day"
    later = _home(other_home, drifted)
    later.home.joinpath(".local/state/nn-agents/maintenance_manager").mkdir(parents=True)
    paths.known_file.replace(later.known_file)
    any_repeat = _Model(answer={"output_state": "answered", "repeats": []})
    code, result = _run(later, capsys, runner=runner, model=any_repeat)
    assert (code, result["output_state"]) == (0, "nothing_new")
    assert len(runner.calls) == 1

    fresh = _home(tmp_path / "fresh", [("ls ~/c", "Exit code 3 ⏎ boom"), ("ls ~/d", "Exit code 3 ⏎ boom")])
    fresh.known_file.parent.mkdir(parents=True)
    later.known_file.replace(fresh.known_file)
    code, result = _run(fresh, capsys, runner=runner, model=any_repeat)
    assert (code, result["output_state"]) == (1, "posted")


def test_build_known_key_drops_the_command_for_tracebacks_and_the_text_for_exits():
    failures = build_failures(
        [
            _call("a", "Traceback ⏎ KeyError: 'x'", command="python3 -c 'a'", tool_use_id="1"),
            _call("a", "Traceback ⏎ KeyError: 'y'", command="cat x | python3 -", tool_use_id="2"),
            _call("a", "Exit code 2 ⏎ ls: one", tool_use_id="3"),
            _call("a", "Exit code 2 ⏎ ls: two", tool_use_id="4"),
        ]
    )
    assert [f.known_key for f in failures] == ["traceback | KeyError", "traceback | KeyError", "ls | exit 2", "ls | exit 2"]


def test_claude_code_permission_wording_is_a_routine_denial():
    error = "Permission to use Bash with command cd /x && rm -rf y && git clone z has been denied."
    assert classify("Bash", error) == (DENIAL, "")


def test_run_without_repeats_calls_no_model_and_posts_nothing(tmp_path, capsys):
    paths, runner, model = _home(tmp_path, [("ls ~/a", "Exit code 2 ⏎ ls: cannot access")]), _Runner(), _Model()
    code, result = _run(paths, capsys, runner=runner, model=model)
    assert (code, result["output_state"]) == (0, "nothing_new")
    assert model.briefs == [] and runner.calls == []
    assert "model" not in result


def test_dry_run_shows_the_entry_and_writes_nothing(tmp_path, capsys):
    paths, runner = _home(tmp_path, REPEATED), _Runner()
    code, result = _run(paths, capsys, "--dry-run", runner=runner)
    assert (code, result["dry_run"]) == (1, True)
    assert "guessed paths" in result["entry"]
    assert runner.calls == []
    assert not paths.runs_log.exists() and not paths.known_file.exists()
    assert not (tmp_path / STATE / ROUNDS).exists()  # else the next search would come later


def test_a_digest_that_no_one_got_is_sent_the_next_day(tmp_path, capsys):
    paths = _home(tmp_path, REPEATED)
    code, result = _run(paths, capsys, runner=_Runner(returncode=1))
    assert (code, result["output_state"]) == (2, "error")
    assert "Drive said no" in result["reasons"][0] and "the next run sends it" in result["reasons"][0]
    assert paths.runs_log.exists()
    code, result = _run(paths, capsys, "--dry-run")  # the same calls again: only the unsent digest is left to send
    assert (code, result["output_state"]) == (1, "posted")
    assert result["entry"].startswith("From an earlier run, whose message failed:") and result["entry"].count("guessed paths") == 1
    assert any(str(paths.unsent_file) in action for action in result["planned"]) and paths.unsent_file.exists()
    runner = _Runner()
    for days, state in ((1, "posted"), (2, "nothing_new")):  # both runs' windows are past the calls
        code = run_failed_calls_digest_cli(list(SEARCH), paths=paths, now=NOW + timedelta(days=days), run=runner, job_runner=_Model())
        assert read_command_output("failed_calls_digest", code, *capsys.readouterr())["output_state"] == state
    (message,) = runner.calls
    assert message[-1].startswith("From an earlier run, whose message failed:") and "guessed paths" in message[-1]


def test_fresh_repeats_join_an_unsent_digest_and_each_is_sent_once(tmp_path, capsys):
    paths = _home(tmp_path / "first", REPEATED)
    _run(paths, capsys, runner=_Runner(returncode=1))
    later = _home(tmp_path / "later", [("ls ~/c", "Exit code 3 ⏎ boom"), ("ls ~/d", "Exit code 3 ⏎ boom")])
    later.state_folder.mkdir(parents=True)
    paths.known_file.replace(later.known_file)
    paths.unsent_file.replace(later.unsent_file)
    by_signature = _Model(answer={"output_state": "answered", "repeats": []})
    code, _ = _run(later, capsys, runner=_Runner(returncode=1), model=by_signature)
    assert code == 2
    runner = _Runner()
    code, result = _run(later, capsys, runner=runner, model=by_signature)
    assert (code, result["output_state"]) == (1, "posted")
    text = runner.calls[0][-1]
    assert text.count("guessed paths") == 1 and text.count("Failed-calls digest since") == 2
    assert f"the line with time {NOW.isoformat(timespec='seconds')}" in text and not later.unsent_file.exists()


def test_a_failed_model_still_posts_repeats_by_signature(tmp_path, capsys):
    paths, runner = _home(tmp_path, REPEATED), _Runner()
    code, result = _run(paths, capsys, runner=runner, model=_Model(state="error"))
    assert code == 1
    assert any("didn't answer (error: claude exited 1)" in w for w in result["warnings"])
    assert LS_SIGNATURE in runner.calls[0][-1]
    assert datetime.fromisoformat(result["next_search_at"]) == NOW + HOUR  # it is a round, so the model isn't asked again at once


def test_bad_hours_and_a_corrupt_known_file_exit_2(tmp_path, capsys):
    paths = _home(tmp_path, REPEATED)
    with pytest.raises(SystemExit) as usage_error:
        run_failed_calls_digest_cli(["--hours", "0"], paths=paths, now=NOW, run=_Runner(), job_runner=_Model())
    assert usage_error.value.code == 2 and capsys.readouterr().out == ""
    paths.known_file.parent.mkdir(parents=True, exist_ok=True)
    paths.known_file.write_text("[]")
    code, result = _run(paths, capsys)
    assert code == 2 and "delete it to start fresh" in result["reasons"][0]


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
    ("reasons", "repeats"),
    [
        (("the server answered 503", "the server answered 503"), 1),
        (("NnGdocsError: the server is busy", "KeyError: no such page"), 0),
        (("NnGdocsError: the page could not be read, because the server is busy", "NnGdocsError: the page could not be read, because it is gone"), 0),
    ],
    ids=["same", "different", "same start"],
)
def test_two_runtime_errors_of_a_command_are_a_repeat_only_with_the_same_text(tmp_path, capsys, reasons, repeats):
    failures = [(command_failure.COMMAND, f"Exit code 2\n{command_failure.runtime_error(capsys, reason)}") for reason in reasons]
    _, output = _digest(_home(tmp_path, failures), capsys, model=_Model(state="error"))
    assert (output["failed_calls"], len(output["repeats"])) == (2, repeats)


def _tool_result(state: str, found: int) -> str:
    """What a tool of NN prints when it exits 1: a line with its name and state, and then its JSON object."""
    return f"transcript_search: {state}\n" + json.dumps({"output_state": state, "found": found, "warnings": []}, indent=2)


def _json_alone(state: str, *reasons: str) -> str:
    """What nn-gdocs prints when it exits 1 without a line before its JSON object."""
    return "Exit code 1\n" + json.dumps({"output_state": state, "changes": [{"index": 0, "status": "refused"}], "reasons": reasons, "warnings": []}, indent=2)


# A tool's JSON object, and then what a later command of the same call printed
_THEN_FAILED = _json_alone("partly_applied", "the text is gone").replace("{", "{{").replace("}", "}}") + "\n{}"


@pytest.mark.parametrize(
    ("errors", "kind", "repeats"),
    [
        (("Exit code 1\nthe boiler is cold\n}\n---", "Exit code 1\nthe door is open\n}\n---"), EXIT_STATUS, 0),
        (("Exit code 1\nfirst try\nthe boiler is cold\n}", "Exit code 1\nsecond go\nthe boiler is cold\n---"), EXIT_STATUS, 1),
        (("Exit code 1\n" + _tool_result("not_sent", 1), "Exit code 1\n" + _tool_result("refused", 1)), EXIT_STATUS, 0),
        (("Exit code 1\n" + _tool_result("refused", 1), "Exit code 1\n" + _tool_result("refused", 22)), EXIT_STATUS, 1),
        ((_json_alone("partly_applied", "the text is gone"), _json_alone("conflict", "the text is gone")), EXIT_STATUS, 0),
        ((_json_alone("partly_applied", "the text is gone"), _json_alone("partly_applied", "the table is locked")), EXIT_STATUS, 0),
        ((_json_alone("partly_applied", "the text is gone"), _json_alone("partly_applied", "the text is gone", "the table is locked")), EXIT_STATUS, 1),
        ((_THEN_FAILED.format("the boiler is cold"), _THEN_FAILED.format("the door is open")), EXIT_STATUS, 0),
        ((_THEN_FAILED.format("the boiler is cold"), _json_alone("conflict", "the page is gone") + "\nthe boiler is cold"), EXIT_STATUS, 1),
        (("Exit code 1\nthe upload timed out\nbye", "Exit code 1\nthe calendar search timed out\nbye"), "timeout", 0),
        (("Exit code 1\nthe upload timed out\nbye", "Exit code 1\nthe upload timed out\nsee the log"), "timeout", 1),
    ],
    ids=[
        "other last words",
        "same last words",
        "other state of a tool",
        "same state of a tool",
        "other state in JSON alone",
        "other first reason in JSON alone",
        "same state and first reason in JSON alone",
        "other last words after the JSON",
        "same last words after other JSON",
        "other timeout",
        "same timeout",
    ],
)
def test_failures_of_a_command_are_a_repeat_only_if_the_line_that_tells_them_apart_is_the_same(tmp_path, capsys, errors, kind, repeats):
    paths = _home(tmp_path, [("deploy x", error) for error in errors])
    _, output = _digest(paths, capsys, model=_Model(state="error"))  # no model joins them
    assert (output["by_kind"], len(output["repeats"])) == ({kind: 2}, repeats)


@pytest.mark.parametrize("second", ["NnGdocsError: the page is gone", "KeyError: no such page"])
def test_another_runtime_error_of_a_command_is_new_after_the_first_was_reported(tmp_path, capsys, second):
    first, other = ((command_failure.COMMAND, f"Exit code 2\n{command_failure.runtime_error(capsys, r)}") for r in ("NnGdocsError: the server is busy", second))
    paths = _home(tmp_path, [first, first])
    assert _digest(paths, capsys)[0] == 1
    _replace_failures(tmp_path, [other, other])
    assert _digest(paths, capsys)[0] == 1


# --- skipped transcript lines ---

ONE_FAILURE = [("true", "Exit code 1")]  # no repeat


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
    code = run_failed_calls_digest_cli(list(SEARCH), paths=paths, now=now, run=runner, job_runner=_Model())
    return code, read_command_output("failed_calls_digest", code, *capsys.readouterr())


def test_skipped_lines_are_sent_even_with_no_repeat_and_each_file_only_once(tmp_path, capsys):
    paths, runner, model = _home(tmp_path, ONE_FAILURE), _Runner(), _Model()
    file = _add_unusable_lines(tmp_path, "bad.jsonl", 37)
    code, result = _run(paths, capsys, runner=runner, model=model)
    assert (code, result["output_state"], result["repeats"]) == (1, "posted", [])
    assert result["skipped_lines"] == [{"file": file, "lines": 37}]
    assert model.briefs == []
    (message,) = runner.calls
    assert message[message.index("--from") + 1] == "failed-calls-digest"
    assert message[message.index("--to") + 1] == "maintenance_manager"
    assert file in message[-1] and "37" in message[-1].replace(file, "")

    code, result = _run(paths, capsys, runner=runner, model=model)
    assert (code, result["output_state"]) == (0, "nothing_new")
    assert result["skipped_lines"] == [{"file": file, "lines": 37}]
    assert len(runner.calls) == 1


def test_a_file_is_reported_again_when_its_number_of_skipped_lines_changes(tmp_path, capsys):
    paths, runner = _home(tmp_path, ONE_FAILURE), _Runner()
    changed, same = _add_unusable_lines(tmp_path, "changed.jsonl", 37), _add_unusable_lines(tmp_path, "same.jsonl", 41)
    _run(paths, capsys, runner=runner)
    _add_unusable_lines(tmp_path, "changed.jsonl", 38)
    code, _ = _run(paths, capsys, runner=runner)
    assert code == 1 and len(runner.calls) == 2
    assert changed in runner.calls[1][-1] and "38" in runner.calls[1][-1].replace(changed, "")
    assert same not in runner.calls[1][-1]


def test_a_file_with_the_same_skipped_lines_is_reported_again_only_after_14_days(tmp_path, capsys):
    paths, runner = _home(tmp_path, ONE_FAILURE), _Runner()
    file = _add_unusable_lines(tmp_path, "bad.jsonl", 37)
    assert _run_at(paths, capsys, NOW, runner)[0] == 1
    assert _run_at(paths, capsys, NOW + timedelta(days=13), runner)[0] == 0
    assert len(runner.calls) == 1
    assert _run_at(paths, capsys, NOW + timedelta(days=15), runner)[0] == 1
    assert len(runner.calls) == 2 and file in runner.calls[1][-1]


def test_skipped_lines_and_new_repeats_go_in_one_message(tmp_path, capsys):
    paths, runner = _home(tmp_path, REPEATED), _Runner()
    file = _add_unusable_lines(tmp_path, "bad.jsonl", 37)
    assert _run(paths, capsys, runner=runner)[0] == 1
    (message,) = runner.calls
    assert "guessed paths" in message[-1] and file in message[-1]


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
    assert _run(paths, capsys, runner=runner)[0] == 0 and len(runner.calls) == 1  # those not listed count as reported too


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
    assert runner.calls[0][-1].count(file) == 1  # in the kept text, and not listed again
    assert _run(paths, capsys, runner=runner)[0] == 0 and len(runner.calls) == 1


@pytest.mark.parametrize("line", ["{oops", "[1, 2]", '{"type": "user", "timestamp": "2026-12-09T12:00:00"}'])
def test_an_unusable_line_does_not_hide_the_repeats_in_its_file(tmp_path, capsys, line):
    paths, runner = _home(tmp_path, REPEATED), _Runner()
    (transcript,) = tmp_path.glob(".claude/projects/*/s.jsonl")
    transcript.write_text(line + "\n" + transcript.read_text())
    code, result = _run(paths, capsys, runner=runner)
    assert (code, result["failed_calls"], [r["count"] for r in result["repeats"]]) == (1, 3, [2])
    assert result["skipped_lines"] == [{"file": str(transcript), "lines": 1}]


# --- malformed answers, denials, owners and a broken known file ---


GOOD_REPEAT = {"name": "guessed paths", "signatures": [LS_SIGNATURE], "cause": "c", "fix_place": "instructions", "fix": "ls first", "owner": "a"}

UNUSABLE_ANSWERS = {
    "no repeats": {},
    "null repeats": {"repeats": None},
    "text repeats": {"repeats": "none"},
    "object repeats": {"repeats": {"name": "x"}},
    "an answer that is a list": [],
    "an answer that is text": "none",
    "a repeat that is text": {"repeats": ["junk"]},
    **{
        f"signatures {signatures!r}": {"repeats": [{**GOOD_REPEAT, "signatures": signatures}]}
        for signatures in (None, 3, LS_SIGNATURE, {LS_SIGNATURE: 1}, [None], [3], [[LS_SIGNATURE]], [{"signature": LS_SIGNATURE}])
    },
}


@pytest.mark.parametrize("answer", UNUSABLE_ANSWERS.values(), ids=UNUSABLE_ANSWERS.keys())
def test_a_repeat_that_an_unusable_answer_hides_is_reported_under_its_signature(tmp_path, capsys, answer):
    paths, runner = _home(tmp_path, REPEATED), _Runner()
    code, result = _run(paths, capsys, runner=runner, model=_Model(answer=answer))
    assert (code, result["output_state"]) == (1, "posted")
    assert [(repeat["signatures"], repeat["count"]) for repeat in result["repeats"]] == [([LS_SIGNATURE], 2)]
    assert result["warnings"] and LS_SIGNATURE in runner.calls[0][-1]
    (repeat,) = result["repeats"]
    assert [repeat[field] for field in ("name", "cause", "fix", "fix_place", "owner")] == [LS_SIGNATURE, "", "", "unsure", "unsure"]


def test_a_good_answer_gives_no_warning(tmp_path, capsys):
    _, result = _run(_home(tmp_path, REPEATED), capsys, runner=_Runner(), model=_Model(answer={"repeats": [GOOD_REPEAT]}))
    assert not result["warnings"]


@pytest.mark.parametrize(
    ("repeats", "expected"),
    [
        *(([{**GOOD_REPEAT, "fix_place": place}], place) for place in ("tool", "instructions", "unsure", "none")),
        ([], "unsure"),  # the model left the repeat out
        ([{**GOOD_REPEAT, "fix_place": "elsewhere"}], "unsure"),
    ],
    ids=["tool", "instructions", "unsure", "none", "left out", "another word"],
)
def test_the_output_and_the_log_say_where_the_fix_belongs(tmp_path, capsys, repeats, expected):
    _, result = _run(_home(tmp_path, REPEATED), capsys, runner=_Runner(), model=_Model(answer={"repeats": repeats}))
    (line,) = (tmp_path / ".local/state/nn-agents/maintenance_manager/failed-calls-digest.jsonl").read_text().splitlines()
    for (repeat,) in (result["repeats"], json.loads(line)["repeats"]):
        assert repeat["fix_place"] == expected and "fix_kind" not in repeat


TWO_REPEATS = [*REPEATED, ("cp a b", "Exit code 9 ⏎ boom"), ("cp c d", "Exit code 9 ⏎ boom")]


def test_a_repeat_that_is_no_mistake_is_logged_but_not_posted(tmp_path, capsys):
    paths, runner = _home(tmp_path, REPEATED), _Runner()
    model = _Model(answer={"repeats": [{**GOOD_REPEAT, "fix_place": "none"}]})
    code, result = _run(paths, capsys, runner=runner, model=model)
    assert (code, result["output_state"], runner.calls) == (0, "nothing_new", [])
    (logged,) = json.loads(paths.runs_log.read_text())["repeats"]
    assert (logged["signatures"], logged["new"]) == ([LS_SIGNATURE], False)
    assert _run(paths, capsys, runner=runner)[0] == 0  # it counts as judged, so the model isn't asked about it again


def test_after_calls_that_were_no_mistake_only_those_with_the_same_signature_are_left_out(tmp_path, capsys):
    no_match, wrong = ("grep x a", "Exit code 1"), ("grep x b", "Exit code 1 ⏎ grep: b: binary file matches")
    paths = _home(tmp_path, [no_match, no_match])
    assert _digest(paths, capsys, model=_JoinAll(fix_place="none"))[0] == 0
    model, runner = _JoinAll(), _Runner()
    _replace_failures(tmp_path, [no_match, no_match])
    assert (_digest(paths, capsys, model=model, runner=runner)[0], model.briefs) == (0, [])
    _replace_failures(tmp_path, [no_match, no_match, wrong, wrong])  # the same program and exit code
    code, result = _digest(paths, capsys, model=model, runner=runner)
    assert (code, len(model.briefs), [repeat["count"] for repeat in result["repeats"]]) == (1, 1, [2])
    assert "binary file matches" in runner.calls[0][-1]


def test_a_malformed_repeat_does_not_hide_the_good_one_beside_it(tmp_path, capsys):
    paths, runner = _home(tmp_path, TWO_REPEATS), _Runner()
    answer = {"repeats": [{"name": "bad", "signatures": 3}, GOOD_REPEAT]}
    code, result = _run(paths, capsys, runner=runner, model=_Model(answer=answer))
    by_name = {repeat["name"]: repeat for repeat in result["repeats"]}
    assert (code, len(by_name), by_name["guessed paths"]["signatures"]) == (1, 2, [LS_SIGNATURE])
    (other,) = [repeat for name, repeat in by_name.items() if name != "guessed paths"]
    assert other["count"] == 2 and other["signatures"][0] in runner.calls[0][-1]
    assert result["warnings"]


@pytest.mark.parametrize("field", ["name", "cause", "fix_place", "fix", "owner"])
@pytest.mark.parametrize("value", [None, 3, ["x"], {"x": 1}], ids=repr)
def test_a_wrong_type_in_a_repeats_other_fields_does_not_lose_the_repeat(tmp_path, capsys, field, value):
    paths, runner = _home(tmp_path, REPEATED), _Runner()
    code, result = _run(paths, capsys, runner=runner, model=_Model(answer={"repeats": [{**GOOD_REPEAT, field: value}]}))
    assert (code, len(runner.calls)) == (1, 1)
    (repeat,) = result["repeats"]
    assert (repeat["signatures"], repeat["count"]) == ([LS_SIGNATURE], 2)
    assert repeat["fix_place"] in ("tool", "instructions", "unsure")


def test_an_owner_made_of_many_names_is_never_cut(tmp_path, capsys):
    owner = ", ".join(f"{name}_manager" for name in ("maintenance", "efficiency", "code_review", "agent_systems", "git_and_github", "docs", "test_systems"))
    paths, runner = _home(tmp_path, REPEATED), _Runner()
    _, result = _run(paths, capsys, runner=runner, model=_Model(answer={"repeats": [{**GOOD_REPEAT, "owner": owner}]}))
    assert result["repeats"][0]["owner"] == owner
    assert owner in runner.calls[0][-1]


def test_the_models_text_is_cut(tmp_path, capsys):
    limits = {"name": 120, "cause": 300, "fix": 400}
    for extra in (0, 1, 500):
        paths, runner = _home(tmp_path / str(extra), REPEATED), _Runner()
        texts = {field: letter * (limit + extra) for (field, limit), letter in zip(limits.items(), "QXZ", strict=True)}
        _, result = _run(paths, capsys, runner=runner, model=_Model(answer={"repeats": [{**GOOD_REPEAT, **texts}]}))
        for field, limit in limits.items():
            letter, text = texts[field][0], result["repeats"][0][field]
            assert len(text) == limit and text.startswith(letter * (limit if extra == 0 else limit - 5)), field  # it may end in dots
            assert letter * (limit - 5) in runner.calls[0][-1] and letter * (limit + 1) not in runner.calls[0][-1], field


def test_a_long_list_of_signatures_is_cut_in_the_message_only(tmp_path, capsys):
    programs = [f"prog{letter}" for letter in "abcdefghijkl"]
    paths, runner = _home(tmp_path, [(f"{program} x", "Exit code 9 ⏎ boom") for program in programs for _ in range(2)]), _Runner()
    _, result = _digest(paths, capsys, runner=runner)
    (repeat,) = result["repeats"]
    assert len(repeat["signatures"]) == 12
    (line,) = [line for line in runner.calls[0][-1].splitlines() if repeat["signatures"][0] in line]
    listed = line[line.index(repeat["signatures"][0]) :].removesuffix("]")
    assert len(listed) == 200
    logged = json.loads(paths.runs_log.read_text())["repeats"][0]["signatures"]
    assert logged == repeat["signatures"]


def test_the_fields_of_a_line_in_the_run_log(tmp_path, capsys):
    paths = _home(tmp_path, REPEATED)
    fields = ["output_state", "window", "tool_calls", "failed_calls", "by_kind", "by_agent", "model", "repeats", "skipped_lines"]
    _, result = _run(paths, capsys)
    (line,) = map(json.loads, paths.runs_log.read_text().splitlines())
    assert datetime.fromisoformat(line.pop("time")) == NOW
    assert {field: line[field] for field in fields} == {field: result[field] for field in fields}
    assert set(line) <= {*fields, "sign_hits"}
    _replace_failures(tmp_path, ONE_FAILURE)
    _run(paths, capsys)
    assert json.loads(paths.runs_log.read_text().splitlines()[-1])["model"] is None  # it wasn't asked


def test_denials_by_the_built_in_safety_check_are_counted_but_never_reported(tmp_path, capsys):
    denial = "Permission for this command was denied by a built-in Claude Code safety check: sleep 900 could time out."
    paths, runner, model = _home(tmp_path, [("sleep 900", denial), ("sleep 900", denial)]), _Runner(), _Model()
    code, result = _run(paths, capsys, runner=runner, model=model)
    assert (code, result["output_state"], result["by_kind"]) == (0, "nothing_new", {"denial": 2})
    assert model.briefs == [] and runner.calls == []


@pytest.mark.parametrize("argv", [[], ["--dry-run"]])
@pytest.mark.parametrize("content", [b"[]", b"null", b"{oops", b"", b"\xff\xfe"])
def test_a_broken_known_file_stops_the_digest_and_is_named(tmp_path, capsys, content, argv):
    paths, runner = _home(tmp_path, REPEATED), _Runner()
    known = tmp_path / ".local/state/nn-agents/maintenance_manager/failed-calls-known.json"
    known.parent.mkdir(parents=True)
    known.write_bytes(content)
    code, result = _run(paths, capsys, *argv, runner=runner)
    assert (code, result["output_state"], runner.calls) == (2, "error", [])
    assert any(str(known) in reason for reason in result["reasons"])
    assert known.read_bytes() == content


# --- the rest of the digest's promises ---


class _JoinAll:
    """A fake model that calls every signature it is given the same mistake."""

    def __init__(self, fix_place="tool"):
        self.briefs = []
        self.fix_place = fix_place

    def __call__(self, setup, pack, brief, *, cwd, pack_dir):
        self.briefs.append(brief)
        signatures = [item["signature"] for item in read_brief_items(brief)]
        repeat = {"name": "all", "signatures": signatures, "cause": "c", "fix_place": self.fix_place, "fix": "f", "owner": "o"}
        return {"output_state": "answered", "model": setup.model, "cost_usd": 0.02, "wall_s": 1.0, "answer": {"repeats": [repeat]}}


def _replace_failures(home, failures, now=NOW):
    (transcript,) = home.glob(".claude/projects/*/s.jsonl")
    at = (now - timedelta(hours=1)).isoformat()
    transcript.write_text("".join(json.dumps(record).replace(IN_WINDOW, at) + "\n" for record in _records(failures)))
    os.utime(transcript, (now.timestamp(), now.timestamp()))


def _digest(paths, capsys, model=None, runner=None, now=NOW):
    code = run_failed_calls_digest_cli(list(SEARCH), paths=paths, now=now, run=runner or _Runner(), job_runner=model or _JoinAll())
    return code, read_command_output("failed_calls_digest", code, *capsys.readouterr())


HOOK_REFUSAL = "PreToolUse:Bash hook error: "
NN_REFUSAL = f"{HOOK_REFUSAL}Refused by NN's agent_tool_call_check, and nothing was run: "
STARTED_TOO_OFTEN = "it was started 6 times in the last hour, which is the cap for one agent. Send again in 3 min."
TOO_MANY_AGENTS = "30 agents are running, which is the most allowed at once. Send again when one of them has parked."


def _unsent(agent, reason):
    return ("SendMessage", {"to": agent, "message": "hi"}), f"Message not sent. {agent} isn't running and couldn't be started: {reason}"


OLD, NEW = ("ls ~/a", "Exit code 2 ⏎ ls: cannot access"), ("cp a b", "Exit code 9 ⏎ boom")


def test_the_model_gets_no_call_that_matches_a_judged_mistake(tmp_path, capsys):
    paths = _home(tmp_path, [OLD, OLD])
    assert _digest(paths, capsys)[0] == 1
    _replace_failures(tmp_path, [OLD, OLD, OLD, NEW, NEW])
    model = _JoinAll()
    code, result = _digest(paths, capsys, model=model)
    assert (code, [(r["count"], r["new"]) for r in result["repeats"]]) == (1, [(2, True)])
    assert [item["signature"].split()[0] for item in read_brief_items(model.briefs[0])] == ["cp"]


@pytest.mark.parametrize(
    ("first", "second", "is_new"),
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
def test_what_makes_a_call_match_a_reported_mistake(tmp_path, capsys, first, second, is_new):
    paths = _home(tmp_path, [first, first])
    assert _digest(paths, capsys)[0] == 1
    _replace_failures(tmp_path, [second, second])
    assert _digest(paths, capsys)[0] == int(is_new)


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
def test_refusals_by_a_hook_that_differ_only_in_a_variable_part_are_one_repeat(tmp_path, capsys, failures):
    _, output = _digest(_home(tmp_path, failures), capsys, model=_Model(state="error"))  # no model joins them
    assert (output["by_kind"], [repeat["count"] for repeat in output["repeats"]]) == ({"other": 2}, [2])


def test_a_reported_mistake_is_new_again_after_14_days(tmp_path, capsys):
    paths = _home(tmp_path, [OLD, OLD])
    _digest(paths, capsys)
    for days, code in ((13, 0), (15, 1)):
        now = NOW + timedelta(days=days)
        _replace_failures(tmp_path, [OLD, OLD], now)
        assert _digest(paths, capsys, now=now)[0] == code


def test_a_message_lists_the_12_repeats_with_most_calls_and_the_rest_count_as_reported(tmp_path, capsys):
    programs = [f"prog{letter}" for letter in "abcdefghijklmno"]
    failures = [(f"{program} x", "Exit code 9 ⏎ boom") for i, program in enumerate(programs) for _ in range(2 + (i >= 13))]
    paths, runner = _home(tmp_path, failures), _Runner()
    by_signature = _Model(answer={"repeats": []})
    _, result = _digest(paths, capsys, model=by_signature, runner=runner)
    assert len(result["repeats"]) == 15
    text = runner.calls[0][-1]
    assert sum(program in text for program in programs) == 12
    rest = "\n".join(line for line in text.splitlines() if not any(program in line for program in programs))
    assert re.search(r"\b3\b", rest.replace(str(tmp_path), ""))
    first = sorted((text.index(program), program) for program in programs if program in text)[:2]
    assert {program for _, program in first} == {"progn", "progo"}  # the two with most calls
    log = (tmp_path / ".local/state/nn-agents/maintenance_manager/failed-calls-digest.jsonl").read_text()
    assert all(program in log for program in programs)
    assert _digest(paths, capsys, model=by_signature, runner=runner)[0] == 0 and len(runner.calls) == 1


def test_the_model_gets_every_signature_but_routine_ones_and_no_token(tmp_path, capsys):
    token = "ghp_" + "a1B2" * 9
    failures = [*REPEATED, NEW, (f"T={token} cat x", "Exit code 4 ⏎ no"), ("pytest", "Exit code 1 ⏎ FAILED a__test.py::t - x ⏎ 1 failed")]
    failures.append(("rm x", "Permission for this action was denied"))
    model, runner = _JoinAll(), _Runner()
    _digest(_home(tmp_path, failures), capsys, model=model, runner=runner)
    assert sorted(item["count"] for item in read_brief_items(model.briefs[0])) == [1, 1, 2]
    log = (tmp_path / ".local/state/nn-agents/maintenance_manager/failed-calls-digest.jsonl").read_text()
    assert token not in model.briefs[0] + runner.calls[0][-1] + log


def test_a_signature_the_model_made_up_is_dropped_with_a_warning(tmp_path, capsys):
    answer = {"repeats": [{**GOOD_REPEAT, "signatures": [LS_SIGNATURE, "made | up"]}]}
    _, result = _run(_home(tmp_path, REPEATED), capsys, model=_Model(answer=answer))
    assert [(r["signatures"], r["count"]) for r in result["repeats"]] == [([LS_SIGNATURE], 2)] and result["warnings"]


def test_a_forked_call_counts_once_and_a_subagents_calls_count_as_its_agents(tmp_path, capsys):
    paths = _home(tmp_path, [OLD])
    (folder,) = tmp_path.glob(".claude/projects/*")
    text = (folder / "s.jsonl").read_text()
    (folder / "fork.jsonl").write_text(text)
    subagent = folder / "s" / "subagents" / "agent-abcdef12.jsonl"
    subagent.parent.mkdir(parents=True)
    subagent.write_text(re.sub(r'"([tcmr]0)"', r'"other-\1"', text))
    _, result = _digest(paths, capsys)
    assert (result["tool_calls"], result["failed_calls"]) == (2, 2) and set(result["by_agent"]) == {"ned-box:a"}
    assert [(r["count"], r["agents"]) for r in result["repeats"]] == [(2, ["ned-box:a"])]


def test_missing_transcripts_are_an_error(tmp_path, capsys):
    code, result = _digest(DigestPaths(home=tmp_path, merge_gate_events_folder=tmp_path / "gate"), capsys)
    assert (code, result["output_state"]) == (2, "error") and result["reasons"]


@pytest.mark.parametrize("error", [FileNotFoundError("python"), subprocess.TimeoutExpired("python", 60)], ids=["missing", "timeout"])
def test_a_send_tool_that_is_missing_or_hangs_means_that_nobody_got_the_digest(tmp_path, capsys, error):
    def run(argv, **kwargs):
        raise error

    paths = _home(tmp_path, REPEATED)
    code = run_failed_calls_digest_cli([], paths=paths, now=NOW, run=run, job_runner=_Model())
    assert (code, read_command_output("failed_calls_digest", code, *capsys.readouterr())["output_state"]) == (2, "error")
    runner = _Runner()
    code, result = _digest(paths, capsys, runner=runner, now=NOW + timedelta(days=2))  # the failures have left the window
    assert (code, result["failed_calls"], len(runner.calls)) == (1, 0, 1) and "guessed paths" in runner.calls[0][-1]


# --- when a search is due ---

HOUR = timedelta(hours=1)
STATE = ".local/state/nn-agents/maintenance_manager"
ROUNDS, RUNS = "failed-calls-digest-rounds.jsonl", "failed-calls-digest.jsonl"


def _pace(paths, capsys, now, *argv, runner=None, model=None):
    """Run the digest as its timer does, or with argv."""
    code = run_failed_calls_digest_cli(list(argv), paths=paths, now=now, run=runner or _Runner(), job_runner=model or _JoinAll())
    return code, read_command_output("failed_calls_digest", code, *capsys.readouterr())


def _assert_not_due(paths, capsys, now):
    """A run without a due search writes nothing, sends nothing, asks no model, and doesn't miss the transcripts, which are away."""
    projects, runner, model = paths.home / ".claude/projects", _Runner(), _JoinAll()
    before = {path: path.read_bytes() for path in (paths.home / STATE).iterdir()}
    projects.rename(paths.home / "away")
    for argv in ((), ("--dry-run",)):
        code, result = _pace(paths, capsys, now, *argv, runner=runner, model=model)
        assert (code, result["output_state"]) == (0, "not_due")
    (paths.home / "away").rename(projects)
    assert (runner.calls, model.briefs) == ([], [])
    assert {path: path.read_bytes() for path in (paths.home / STATE).iterdir()} == before


def _new_mistake(number):
    return [(f"prog{number} x", "Exit code 9 ⏎ boom")] * 2


def test_the_wait_grows_with_empty_rounds_and_a_judgment_changes_it_at_once(tmp_path, capsys):
    paths, now = _home(tmp_path, []), NOW
    for number, hours in enumerate((2, 4, 8)):
        _replace_failures(tmp_path, _new_mistake(number), now)
        code, result = _pace(paths, capsys, now, model=_JoinAll(fix_place="none"))
        assert (code, result["output_state"], datetime.fromisoformat(result["next_search_at"])) == (0, "nothing_new", now + hours * HOUR)
        _assert_not_due(paths, capsys, now + hours * HOUR - timedelta(minutes=6))
        now += hours * HOUR - timedelta(minutes=5)  # this early counts as in time
    runner = _Runner()
    _replace_failures(tmp_path, _new_mistake("found"), now)
    code, result = _pace(paths, capsys, now, runner=runner)
    assert (code, datetime.fromisoformat(result["next_search_at"])) == (1, now + 8 * HOUR)  # nobody has judged it yet
    commands = [line.split("failed_calls_digest ")[1].split() for line in runner.calls[0][-1].splitlines() if "--judged" in line]
    assert [command[-1] for command in commands] == ["found", "empty"]
    for command, changed, hours in ((commands[0], True, 4), (commands[0], False, 4), (commands[1], True, 16)):
        code, result = _pace(paths, capsys, now + HOUR, *command)
        assert (code, result["output_state"], result["changed"]) == (0, "recorded", changed)
        assert datetime.fromisoformat(result["next_search_at"]) == now + hours * HOUR
    _assert_not_due(paths, capsys, now + 9 * HOUR)


def test_a_search_goes_back_to_the_last_run_and_one_that_asks_no_model_is_no_round(tmp_path, capsys):
    paths = _home(tmp_path, [])
    code, result = _pace(paths, capsys, NOW)
    assert (code, result["output_state"], result["next_search_at"]) == (0, "nothing_new", None)
    _replace_failures(tmp_path, REPEATED, NOW + 2 * HOUR)
    code, result = _pace(paths, capsys, NOW + 40 * HOUR)
    assert (code, [repeat["count"] for repeat in result["repeats"]]) == (1, [2])
    model = _JoinAll()
    _replace_failures(tmp_path, [NEW, NEW], NOW + 41 * HOUR)
    _pace(paths, capsys, NOW + 40.5 * HOUR, "--hours", "3", model=model)  # not due yet, but --hours searches in any case
    assert len(model.briefs) == 1


def test_a_mistake_made_once_before_and_once_after_the_last_search_is_a_repeat(tmp_path, capsys):
    paths = _home(tmp_path, [OLD])
    assert _pace(paths, capsys, NOW)[1]["output_state"] == "nothing_new"
    (transcript,) = tmp_path.glob(".claude/projects/*/s.jsonl")
    later = re.sub(r'"([tcmr]\d)"', r'"later-\1"', transcript.read_text()).replace(IN_WINDOW, (NOW + HOUR).isoformat())
    transcript.with_name("later.jsonl").write_text(later)
    for path in transcript.parent.glob("*.jsonl"):
        os.utime(path, ((NOW + HOUR).timestamp(),) * 2)
    code, result = _pace(paths, capsys, NOW + 2 * HOUR)
    assert (code, [repeat["count"] for repeat in result["repeats"]]) == (1, [2])


def test_a_mistake_made_once_is_given_to_the_model_only_if_it_is_newer_than_the_last_round(tmp_path, capsys):
    paths, model = _home(tmp_path, [OLD, OLD]), _JoinAll()
    _digest(paths, capsys)
    _replace_failures(tmp_path, [("before x", "Exit code 9 ⏎ boom")], NOW)
    (transcript,) = tmp_path.glob(".claude/projects/*/s.jsonl")
    earlier = transcript.read_text()
    _replace_failures(tmp_path, [("after x", "Exit code 9 ⏎ boom"), ("twice x", "Exit code 9 ⏎ boom"), ("twice x", "Exit code 9 ⏎ boom")], NOW + 2 * HOUR)
    transcript.with_name("earlier.jsonl").write_text(re.sub(r'"([tcmr]\d)"', r'"earlier-\1"', earlier))
    os.utime(transcript.with_name("earlier.jsonl"), (NOW.timestamp(),) * 2)
    _, result = _pace(paths, capsys, NOW + 2 * HOUR, model=model)
    assert result["failed_calls"] == 4
    assert sorted(item["signature"].split()[0] for item in read_brief_items(model.briefs[0])) == ["after", "twice"]


def test_a_run_without_a_due_search_sends_what_an_earlier_one_could_not(tmp_path, capsys):
    paths, runner, model = _home(tmp_path, REPEATED), _Runner(), _JoinAll()
    assert _pace(paths, capsys, NOW, runner=_Runner(returncode=1), model=_Model())[0] == 2
    code, result = _pace(paths, capsys, NOW + HOUR / 2, runner=runner, model=model)
    assert (code, result["output_state"], model.briefs) == (1, "posted", [])
    assert runner.calls[0][-1].count("guessed paths") == 1 and not paths.unsent_file.exists()
    _assert_not_due(paths, capsys, NOW + HOUR / 2)


def test_a_judgment_of_an_unknown_round_is_refused(tmp_path, capsys):
    paths = _home(tmp_path, REPEATED)
    _pace(paths, capsys, NOW)
    rounds = tmp_path / STATE / ROUNDS
    before = rounds.read_text()
    code, result = _pace(paths, capsys, NOW, "--judged", "2026-12-01T00:00:00+00:00", "empty")
    assert (code, result["output_state"]) == (1, "refused")
    reasons = " ".join(result["reasons"])
    assert "2026-12-01T00:00:00+00:00" in reasons and json.loads(before)["round"] in reasons
    assert rounds.read_text() == before


@pytest.mark.parametrize("argv", [["--judged", "R", "good"], ["--judged", "R", "found", "--dry-run"], ["--judged", "R", "found", "--hours", "3"]])
def test_a_judgment_in_a_wrong_form_is_a_usage_error(tmp_path, capsys, argv):
    with pytest.raises(SystemExit) as usage_error:
        run_failed_calls_digest_cli(argv, paths=_home(tmp_path, []), now=NOW, run=_Runner(), job_runner=_JoinAll())
    assert usage_error.value.code == 2 and capsys.readouterr().out == ""


@pytest.mark.parametrize(
    ("name", "argv"),
    [(ROUNDS, []), (ROUNDS, ["--dry-run"]), (ROUNDS, ["--judged", "R", "found"]), (RUNS, []), (RUNS, ["--dry-run"])],
    ids=["rounds", "rounds, dry run", "rounds, judgment", "runs", "runs, dry run"],
)
def test_a_broken_record_of_rounds_or_runs_stops_the_digest(tmp_path, capsys, name, argv):
    paths, runner, model = _home(tmp_path, REPEATED), _Runner(), _JoinAll()
    broken = tmp_path / STATE / name
    broken.parent.mkdir(parents=True)
    broken.write_text("{oops\n")
    code, result = _pace(paths, capsys, NOW, *argv, runner=runner, model=model)
    assert (code, result["output_state"], runner.calls, model.briefs) == (2, "error", [], [])
    reasons = " ".join(result["reasons"])
    assert str(broken) in reasons and re.search(r"\bline 1\b", reasons.replace(str(broken), ""))
    assert broken.read_text() == "{oops\n"


# --- the search for signs of root causes ---

BACK = make_sign("back_sign", pattern="Exit code 1")  # hit once by ONE_FAILURE
COSTLY = make_sign("costly_sign", pattern="Exit code 1", fixed=None, fix_cost=1)


def _with_signs(tmp_path, failures, *signs):
    paths = _home(tmp_path, failures)
    write_signs(paths.signs_file, *signs)
    return paths


def test_a_fixed_problem_that_is_back_is_sent_even_with_no_repeat(tmp_path, capsys):
    paths, runner = _with_signs(tmp_path, ONE_FAILURE, BACK, make_sign("quiet_sign")), _Runner()
    code, result = _run(paths, capsys, runner=runner)
    assert (code, result["output_state"], result["repeats"], result["sign_hits"]) == (1, "posted", [], {"back_sign": 1})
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
        _pace(paths, capsys, now, *SEARCH)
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


def _sign_search(paths, capsys, days, *argv, **fakes):
    """A search that many days after NOW, with a call an hour before that the signs find."""
    now = NOW + timedelta(days=days)
    _replace_failures(paths.home, ONE_FAILURE, now)
    return _pace(paths, capsys, now, *(argv or SEARCH), **fakes)


def test_each_event_is_counted_once_by_the_daily_searches_for_signs(tmp_path, capsys):
    paths, runner = _with_signs(tmp_path, [], COSTLY), _Runner()
    folder = next(tmp_path.glob(".claude/projects/*"))
    # when the failures were, in days after NOW: in each search's time, and one exactly where the first ended
    for number, day in enumerate((-0.5, 0, 0.5, 1.5, 2.4)):
        failure = "".join(json.dumps(record) + "\n" for record in _records(ONE_FAILURE))
        text = re.sub(r'"([tcmr])0"', rf'"\g<1>-{number}"', failure).replace(IN_WINDOW, (NOW + timedelta(days=day)).isoformat())
        (folder / f"failure-{number}.jsonl").write_text(text)
        os.utime(folder / f"failure-{number}.jsonl", ((NOW + timedelta(days=3)).timestamp(),) * 2)
    # when the digest searches, whether it searches for signs too, and the days counted by then
    for days, searches, counted_days in ((0, True, 1), (0.9, False, 1), (1, True, 2), (2.5, True, 3.5)):
        code, result = _pace(paths, capsys, NOW + timedelta(days=days), "--hours", "72", runner=runner, model=_JoinAll(fix_place="none"))
        assert (code, "sign_hits" in result) == (0, searches)
        assert json.loads(paths.runs_log.read_text().splitlines()[-1])["sign_hits"] == result.get("sign_hits")
        assert read_counts(tmp_path)["costly_sign"]["days"] == counted_days
    assert read_counts(tmp_path)["costly_sign"]["hits"] == 5


def test_early_hits_of_a_fix_are_not_counted(tmp_path, capsys):
    paths = _with_signs(tmp_path, ONE_FAILURE, make_sign("back_sign", pattern="Exit code 1", fixed="2026-12-09T10:00:01Z"))
    code, result = _run(paths, capsys)
    assert (code, result["sign_hits"], read_counts(tmp_path)["back_sign"]["hits"]) == (0, {}, 0)


def test_signs_are_searched_for_once_a_day_while_the_digest_waits(tmp_path, capsys):
    paths, runner, model = _with_signs(tmp_path, ONE_FAILURE, BACK), _Runner(), _JoinAll(fix_place="none")
    rounds = [json.dumps({"round": f"r{number}", "at": (NOW - HOUR).isoformat(), "result": "empty"}) for number in range(5)]
    (tmp_path / STATE).mkdir(parents=True)
    (tmp_path / STATE / ROUNDS).write_text("".join(f"{line}\n" for line in rounds))
    _replace_failures(tmp_path, [OLD, OLD], NOW)
    _, result = _pace(paths, capsys, NOW, "--hours", "24", model=model)
    assert datetime.fromisoformat(result["next_search_at"]) == NOW + 64 * HOUR
    log = paths.runs_log.read_text()
    _replace_failures(tmp_path, [NEW, NEW, ("true", "Exit code 1")], NOW + 10 * HOUR)
    code, result = _pace(paths, capsys, NOW + 24 * HOUR, runner=runner, model=model)
    assert (code, result["output_state"], result["sign_hits"], len(model.briefs)) == (1, "posted", {"back_sign": 1}, 1)
    assert "back_sign" in runner.calls[0][-1]
    line = json.loads(paths.runs_log.read_text().removeprefix(log))
    assert (line["window"], line["model"], line["sign_hits"]) == (None, None, {"back_sign": 1})
    _assert_not_due(paths, capsys, NOW + 47 * HOUR)
    code, result = _pace(paths, capsys, NOW + 48 * HOUR, runner=runner, model=model)
    assert (code, result["output_state"], len(model.briefs), len(runner.calls)) == (0, "nothing_new", 1, 1)
    code, result = _pace(paths, capsys, NOW + 64 * HOUR, runner=runner)  # it goes back to the last search of the failed calls
    assert (code, [repeat["count"] for repeat in result["repeats"]]) == (1, [3])  # the model joins all three


def test_the_cost_of_an_unfixed_problem_is_sent_once(tmp_path, capsys):
    paths, runner = _with_signs(tmp_path, ONE_FAILURE, COSTLY), _Runner()
    for day in range(6):
        assert _sign_search(paths, capsys, day, runner=runner)[0] == 0
    counts = read_counts(tmp_path)
    code, result = _sign_search(paths, capsys, 6, "--dry-run", *SEARCH, runner=runner)
    assert code == 1 and "costly_sign" in result["entry"] and read_counts(tmp_path) == counts
    assert _sign_search(paths, capsys, 6, runner=runner)[0] == 1  # the saved 6 days and this one make 7
    (message,) = runner.calls
    assert "costly_sign" in message[-1]
    assert _sign_search(paths, capsys, 7, runner=runner)[0] == 0 and len(runner.calls) == 1


def test_a_dry_run_leaves_the_counts_alone(tmp_path, capsys):
    paths = _with_signs(tmp_path, ONE_FAILURE, BACK)
    _run(paths, capsys)
    before = read_counts(tmp_path)
    code, result = _sign_search(paths, capsys, 1, "--dry-run", *SEARCH)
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
    paths, runner = _with_signs(tmp_path, REPEATED, BACK), _Runner()
    counts = tmp_path / ".local/state/nn-agents/maintenance_manager/recurrence_patterns_counts.json"
    counts.parent.mkdir(parents=True, exist_ok=True)
    counts.write_text("[]" if broken == "counts" else "{}")
    if broken == "signs":
        paths.signs_file.write_text("{oops")
    before = counts.read_text()
    code, result = _run(paths, capsys, runner=runner)
    name = "signs.json" if broken == "signs" else counts.name
    assert (code, result["output_state"]) == (1, "posted") and "sign_hits" not in result
    assert any(name in warning for warning in result["warnings"])
    assert "guessed paths" in runner.calls[0][-1] and name in runner.calls[0][-1]
    assert counts.read_text() == before
    if broken == "signs":
        paths.signs_file.write_text("\n\n\n{oops")  # the same error, on another line
    code, result = _run(paths, capsys, runner=runner)  # it is tried again, and the same error isn't told again
    assert (code, len(runner.calls)) == (0, 1) and any(name in warning for warning in result["warnings"])
    counts.write_text("{}")
    write_signs(paths.signs_file, BACK)
    code, result = _run(paths, capsys, runner=runner)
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
    """A home whose digest has just had a round, so that no search is due for an hour, and which then gets an unusual event, as does the merge gate."""
    paths = _home(tmp_path, REPEATED)
    (tmp_path / ".config/nn-agents/nn-agents.json").write_text(json.dumps({"agents": {"boiler_manager": {}, "maintenance_manager": {}}}))
    assert _pace(paths, capsys, NOW)[1]["unusual_events"] == []
    empty = dict.fromkeys(("agent", "session", "run", "program", "error", "error_at"), "")
    event = {"time": f"{NOW:%Y-%m-%dT%H:%M:%SZ}", "kind": "warning", "message": "The boiler is cold", "values": {}, "checkout": str(tmp_path / "NN")}
    place = {name: PLACE[name] for name in ("owner", "id", "file")}
    for folder in (tmp_path / ".local/state/NN_logs/tools/unusual_events", paths.merge_gate_events_folder):
        folder.mkdir(parents=True)
        (folder / f"{NOW:%Y-%m-%d}.jsonl").write_text(json.dumps({**empty, **event, **place, "function": "heat", "line": 7}) + "\n")
    return paths


def test_the_owner_of_an_unusual_event_is_told_once_though_no_search_is_due(tmp_path, capsys):
    paths, runner, model = _with_an_event(tmp_path, capsys), _EventRunner(), _JoinAll()
    before = {path: path.read_bytes() for path in (tmp_path / STATE).iterdir()}
    at = NOW + HOUR / 2
    code, result = _pace(paths, capsys, at, "--dry-run", runner=runner, model=model)
    assert (code, result["output_state"], result["changed"], result["unusual_events"], runner.calls) == (0, "not_due", True, [PLACE], [])
    _, result = _pace(paths, capsys, at, "--judged", json.loads(before[tmp_path / STATE / ROUNDS])["round"], "found", runner=runner)
    assert (result["output_state"], runner.calls) == ("recorded", [])
    before[tmp_path / STATE / ROUNDS] = (tmp_path / STATE / ROUNDS).read_bytes()
    for changed, places in ((True, [PLACE]), (False, [])):
        code, result = _pace(paths, capsys, at, runner=runner, model=model)
        assert (code, result["output_state"], result["changed"], result["unusual_events"]) == (0, "not_due", changed, places)
    (message,) = runner.calls
    assert runner.recipients() == ["boiler_manager"] and "The boiler is cold" in message[-1] and "--can_wait" not in message
    assert model.briefs == [] and {path: path.read_bytes() for path in (tmp_path / STATE).iterdir()} == before


def test_a_failed_report_of_unusual_events_is_told_once_for_the_same_error(tmp_path, capsys):
    paths, runner = _with_an_event(tmp_path, capsys), _EventRunner()
    log, at = paths.runs_log.read_text(), NOW + HOUR / 2
    runner.refusal = "claude 4711 stopped at '/home/a/one' with 'red'"
    code, result = _pace(paths, capsys, at, "--dry-run", runner=runner)  # a dry run sends nothing, so nothing fails
    assert (code, result["unusual_events"]) == (0, [PLACE])
    same = "claude 52 stopped at '/srv/b/two/three' with 'green'"
    for number, (refusal, is_new) in enumerate(((runner.refusal, True), (same, False), ("the box is asleep", True)), start=1):
        runner.refusal, told = refusal, len(runner.calls)
        code, result = _pace(paths, capsys, at, runner=runner)
        assert (code, result["output_state"], len(runner.calls) - told) == ((1, "posted", 1) if is_new else (0, "not_due", 0)), number
        assert "unusual_events" not in result and any("boiler_manager" in warning for warning in result["warnings"])
    assert set(runner.recipients()) == {"maintenance_manager"} and all("boiler_manager" in call[-1] and "--can_wait" in call for call in runner.calls)
    assert paths.runs_log.read_text() == log
    runner.refusal = ""
    assert _pace(paths, capsys, at, runner=runner)[1]["unusual_events"] == [PLACE]  # still due


def test_a_failed_report_of_unusual_events_does_not_stop_the_digest(tmp_path, capsys):
    paths, runner = _home(tmp_path, REPEATED), _Runner()
    record = tmp_path / ".local/state/nn-agents/tools_manager/unusual_events_reported.json"
    record.parent.mkdir(parents=True)
    record.write_text("[]")
    code, result = _run(paths, capsys, "--dry-run")
    assert (code, any(paths.known_file.name in action for action in result["planned"])) == (1, True) and record.name in result["entry"]
    code, result = _run(paths, capsys, runner=runner)
    assert (code, result["output_state"], "unusual_events" in result) == (1, "posted", False)
    (message,) = runner.calls
    assert "guessed paths" in message[-1] and record.name in message[-1] and any(record.name in warning for warning in result["warnings"])
