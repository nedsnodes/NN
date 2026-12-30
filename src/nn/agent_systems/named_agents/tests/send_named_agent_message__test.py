import io
import itertools
import json
import os
import re
import shlex
import stat
import subprocess
from datetime import datetime

import pytest

from nn.agent_systems.named_agents.named_agent_message_wake_hook import WakePaths
from nn.agent_systems.named_agents.send_named_agent_message import build_send_named_agent_message_command, main, run_send_named_agent_message

NOW = datetime(2026, 12, 22, 18, 0, 0)


def claude_output(to, message, result):
    call = {"type": "tool_use", "id": "t1", "name": "SendMessage", "input": {"to": to, "message": message}}
    answer = {"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": result}]}
    lines = [{"type": "system"}, {"message": {"content": [call]}}, {"message": {"content": [answer]}}, {"type": "result", "result": "done"}]
    return "\n".join(json.dumps(line) for line in lines)


def fake_claude(results, *, change_message=False):
    """A runner answering for each recipient with its SendMessage result text, or raising it if it's an exception."""

    def run(command, **options):
        to, message = re.search(r'to "([^"]+)" and message "([^"]+)"', command[2]).groups()
        result = results[to]
        if isinstance(result, Exception):
            raise result
        stdout = claude_output(to, "something else" if change_message else message, result)
        return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

    return run


OK = json.dumps({"success": True, "message": "in that session's inbox"})
REFUSED = json.dumps({"success": False, "message": "No agent named 'b' is reachable."})


def send(tmp_path, capsys, run, *extra, to="a", agents=(), sender="timer"):
    """agents: the names in nn-agents.json, which can be started."""
    config = tmp_path.parent / f"{tmp_path.name}-nn-agents.json"  # outside tmp_path, which a dry run must leave empty
    config.write_text(json.dumps({"agents": {name: {} for name in agents}}))
    wake_paths = WakePaths(config=config, requests=tmp_path / "requests", sessions=tmp_path / "sessions")
    code = main(["--from", sender, "--to", to, *extra], folder=tmp_path / "messages", run=run, now=lambda: NOW, wake_paths=wake_paths)
    return code, json.loads(capsys.readouterr().out)


def test_the_text_is_saved_and_the_agent_is_told_where(tmp_path, capsys):
    text = 'Line one\nsays "quoted" things'
    code, output = send(tmp_path, capsys, fake_claude({"a": OK}), text)
    assert (code, output["output_state"], output["sent"]) == (0, "sent", ["a"])
    with open(output["message_file"], encoding="utf-8") as file:
        assert file.read() == text + "\n"


def test_a_refusal_exits_1_and_still_sends_to_the_others(tmp_path, capsys):
    code, output = send(tmp_path, capsys, fake_claude({"a": OK, "b": REFUSED}), "hi", to="a,b,a")
    assert (code, output["output_state"], output["sent"]) == (1, "not_sent", ["a"])
    assert "No agent named 'b' is reachable." in output["reasons"][0]
    assert output["message_file"] in output["reasons"][0]
    assert "send it to b only" in output["reasons"][0]


def test_a_hooks_denial_is_the_reason_for_the_refusal(tmp_path, capsys):
    denial = "Message not sent. a isn't running and couldn't be started: the cap. Send again in 5 min."
    code, output = send(tmp_path, capsys, fake_claude({"a": denial, "b": OK}), "hi", to="a,b")
    assert (code, output["output_state"], output["sent"]) == (1, "not_sent", ["b"])
    assert output["refused"] == {"a": denial}


def test_the_headless_claude_runs_the_wake_hook_and_outlasts_it(tmp_path, capsys):
    answer, runs = fake_claude({"a": OK}), []

    def run(command, **options):
        runs.append((command, options["timeout"]))
        return answer(command, **options)

    assert send(tmp_path, capsys, run, "hi")[0] == 0
    ((command, timeout),) = runs
    (matcher,) = json.loads(command[command.index("--settings") + 1])["hooks"]["PreToolUse"]
    (hook,) = matcher["hooks"]
    assert matcher["matcher"] == "SendMessage" and hook["timeout"] < timeout
    script = shlex.split(hook["command"])
    assert script[1].endswith("named_agent_message_wake_hook.py") and script[script.index("--requests-folder") + 1] == str(tmp_path / "requests")
    assert script[script.index("--sender") + 1] == "timer"
    event = json.dumps({"tool_input": {"to": "main", "message": "hi"}})
    done = subprocess.run(script, input=event, capture_output=True, text=True, check=False)
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


@pytest.mark.parametrize("answer", ["InputValidationError", "", "null"])
def test_an_answer_that_is_not_json_counts_as_refused(tmp_path, capsys, answer):
    code, output = send(tmp_path, capsys, fake_claude({"a": answer}), "hi")
    assert (code, output["refused"]) == (1, {"a": answer})


@pytest.mark.parametrize("failure", [FileNotFoundError("claude"), subprocess.TimeoutExpired("claude", 90)])
def test_a_claude_that_fails_is_unknown(tmp_path, capsys, failure):
    code, output = send(tmp_path, capsys, fake_claude({"a": OK, "b": failure}), "hi", to="a,b")
    assert (code, output["output_state"], output["sent"], list(output["unknown"])) == (2, "error", ["a"], ["b"])
    assert "sending again may repeat it" in output["reasons"][0]


def test_a_changed_message_is_not_counted_as_sent(tmp_path, capsys):
    code, output = send(tmp_path, capsys, fake_claude({"a": OK}, change_message=True), "hi")
    assert (code, output["sent"]) == (2, [])


def test_dry_run_writes_and_sends_nothing(tmp_path, capsys, monkeypatch):
    def tmux(command, **options):
        return subprocess.CompletedProcess(command, 0 if command[-1] == "=a" else 1)

    code, output = send(tmp_path, capsys, tmux, "hi", "--dry-run")
    assert (code, output["output_state"], output["dry_run"], output["changed"]) == (0, "sent", True, True)
    code, output = send(tmp_path, capsys, tmux, "hi", "--dry-run", to="a,b")
    assert (code, output["output_state"]) == (1, "not_sent")
    assert "b would be refused" in output["reasons"][0]
    code, output = send(tmp_path, capsys, tmux, "hi", "--dry-run", to="a,b", agents=["b"])
    assert (code, output["output_state"]) == (1, "not_sent") and "named_agent_wake_daemon isn't running" in output["reasons"][0]
    monkeypatch.setattr("nn.agent_systems.named_agents.send_named_agent_message.is_daemon_running", lambda requests: True)
    code, output = send(tmp_path, capsys, tmux, "hi", "--dry-run", to="a,b", agents=["b"])
    assert (code, output["output_state"]) == (2, "would_start")
    assert "start b, through named_agent_wake_daemon" in output["planned_actions"]
    assert "b is parked" in output["reasons"][0]
    code, output = send(tmp_path, capsys, tmux, "hi", "--dry-run", to="b,c", agents=["b"])
    assert (code, output["output_state"]) == (1, "not_sent")
    assert list(tmp_path.iterdir()) == []


def test_the_text_can_come_on_stdin_and_undecodable_text_is_an_error(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO("piped é".encode()), encoding="utf-8"))
    code, output = send(tmp_path, capsys, fake_claude({"a": OK}))
    assert (code, output["changed"]) == (0, True)
    with open(output["message_file"], encoding="utf-8") as file:
        assert file.read() == "piped é\n"
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"cut \xc3"), encoding="utf-8"))
    code, output = send(tmp_path, capsys, fake_claude({"a": OK}))
    assert (code, output["output_state"]) == (2, "error")


def test_an_unwritable_folder_is_an_error(tmp_path, capsys):
    (tmp_path / "messages").write_text("a file, not a folder")
    code, output = send(tmp_path, capsys, fake_claude({"a": OK}), "hi")
    assert (code, output["output_state"]) == (2, "error")


@pytest.mark.parametrize(
    "arguments",
    [
        ["--to", "a", "hi"], ["--from", "t", "--to", "a b", "hi"], ["--from", "t", "--to", "a", "  "],
        ["--from", "t", "--to", "a", "--never_keep", "--can_wait", "hi"],
    ],
)  # fmt: skip
def test_bad_arguments_exit_2_with_nothing_on_stdout(arguments, tmp_path, capsys):
    commands = []
    with pytest.raises(SystemExit) as stopped:
        main(arguments, folder=tmp_path / "messages", state_folder=tmp_path, run=lambda command, **options: commands.append(command))
    assert stopped.value.code == 2 and commands == [] and list(tmp_path.iterdir()) == []
    printed = capsys.readouterr()
    assert printed.out == ""
    assert "\nsend_named_agent_message: error: " in printed.err


def test_a_program_learns_who_was_reached_and_why_another_was_not(tmp_path, capsys, monkeypatch):
    long_refusal = json.dumps({"success": False, "message": "x" * 1000})

    def run_tool(command, **options):
        monkeypatch.setattr("sys.stdin", io.StringIO(options["input"]))
        code = main(command[3:], folder=tmp_path / "messages", run=fake_claude({"a": OK, "b": REFUSED, "long": long_refusal}), now=lambda: NOW)
        printed = capsys.readouterr()
        return subprocess.CompletedProcess(command, code, printed.out, printed.err)

    alone = run_send_named_agent_message("timer", "a", "a NUL \0 and - a dash", run_tool)
    assert (alone.sent, alone.problem) == (("a",), None)
    both = run_send_named_agent_message("timer", "a,b", "hi", run_tool)
    assert both.sent == ("a",) and both.reached and "No agent named 'b' is reachable." in both.problem
    refused = run_send_named_agent_message("timer", "b", "hi", run_tool)
    assert not refused.reached and "No agent named 'b' is reachable." in refused.problem
    neither = run_send_named_agent_message("timer", "long,b", "hi", run_tool)
    assert "long: xxx" in neither.problem and "b: No agent named 'b' is reachable." in neither.problem


@pytest.mark.parametrize("failure", [FileNotFoundError("python"), subprocess.TimeoutExpired("python", 120)])
def test_a_program_learns_that_the_tool_did_not_finish(failure):
    def broken(command, **options):
        raise failure

    outcome = run_send_named_agent_message("timer", "a", "hi", broken)
    assert not outcome.reached and "failed to finish" in outcome.problem
    waiting = run_send_named_agent_message("timer", "a", "hi", broken, can_wait=True)
    assert (waiting.sent, waiting.reached) == ((), False) and "failed to finish" in waiting.problem


@pytest.mark.parametrize(
    ("code", "state", "kept"), [(0, "kept", ["a", "b"]), (1, "not_sent", []), (2, "error", ["a"])], ids=["all kept", "none kept", "only a kept"]
)
def test_a_program_learns_for_whom_a_message_that_can_wait_was_kept(code, state, kept):
    commands, reason = [], "b's text couldn't be kept"

    def run_tool(command, **options):
        commands.append(command)
        output = {"output_state": state, "message_file": "/a/file" if kept else None, "kept": kept, "reasons": [reason] if code else []}
        return subprocess.CompletedProcess(command, code, json.dumps(output), f"send_named_agent_message: {state}: {reason}\n" if code else "")

    outcome = run_send_named_agent_message("timer", "a,b", "hi", run_tool, can_wait=True)
    assert (outcome.sent, outcome.reached) == (tuple(kept), bool(kept))
    assert reason in outcome.problem if code else outcome.problem is None
    assert ["--can_wait" in command for command in commands] == [True]


@pytest.mark.parametrize(
    ("code", "fields", "sent", "claude_failed"),
    [
        (0, {"output_state": "kept", "sent": ["b"], "kept": ["a"], "claude_failed": ["a"]}, {"a", "b"}, True),
        (1, {"output_state": "not_sent", "sent": ["a"], "refused": {"b": "THE REASON"}, "claude_failed": ["b"]}, {"a"}, True),
        (2, {"output_state": "error", "sent": ["a"], "unknown": {"b": "THE REASON"}}, {"a"}, False),
        (1, None, set(), False),
    ],
    ids=["one kept", "one refused", "one unknown", "no JSON"],
)
def test_a_program_learns_whether_claude_failed_and_that_a_kept_message_needs_no_repeat(code, fields, sent, claude_failed):
    commands = []

    def run_tool(command, **options):
        commands.append(command)
        output = {"message_file": "/a/file", "sent": [], "kept": [], "refused": {}, "unknown": {}, "claude_failed": [], "reasons": ["THE REASON"] * bool(code)}
        stdout = json.dumps(output | fields) if fields else "no JSON"
        return subprocess.CompletedProcess(command, code, stdout, "send_named_agent_message: THE REASON\n" if code else "")

    for options in ({}, {"never_keep": True}):
        outcome = run_send_named_agent_message("timer", "a,b", "hi", run_tool, **options)
        assert (set(outcome.sent), outcome.refused, outcome.claude_failed) == (sent, code == 1, claude_failed)
        assert "THE REASON" in outcome.problem if code else outcome.problem is None
    assert [("--can_wait" in command, "--never_keep" in command) for command in commands] == [(False, False), (False, True)]
    with pytest.raises(ValueError):
        run_send_named_agent_message("timer", "a,b", "hi", run_tool, can_wait=True, never_keep=True)
    assert len(commands) == 2


def test_the_command_other_tools_run_is_one_this_tool_accepts(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("- text that starts with a dash"))
    command = build_send_named_agent_message_command("timer", "a,b")
    code = main(command[3:], folder=tmp_path / "messages", run=fake_claude({"a": OK, "b": OK}), now=lambda: NOW)
    output = json.loads(capsys.readouterr().out)
    assert (code, output["sent"]) == (0, ["a", "b"])
    with open(output["message_file"], encoding="utf-8") as file:
        assert file.read() == "- text that starts with a dash\n"


# --- The promises in section 7 of agent_systems__contract


@pytest.mark.parametrize(
    ("result", "field"),
    [(OK, "sent"), (REFUSED, "refused"), (subprocess.TimeoutExpired("claude", 90), "unknown")],
    ids=["sent", "refused", "unknown"],
)
def test_only_the_user_can_read_the_saved_message(tmp_path, capsys, result, field):
    answer, modes_while_sending = fake_claude({"a": result}), []

    def run(command, **options):
        modes_while_sending.extend(stat.S_IMODE(file.stat().st_mode) for file in (tmp_path / "messages").iterdir())
        return answer(command, **options)

    old_umask = os.umask(0o022)
    try:
        _, output = send(tmp_path, capsys, run, "the user's words")
    finally:
        os.umask(old_umask)
    assert list(output[field]) == ["a"]
    assert modes_while_sending == [0o600]
    assert stat.S_IMODE(os.stat(output["message_file"]).st_mode) == 0o600


def test_the_session_that_sends_is_not_named_like_the_sender_even_if_an_agent_writes_to_itself(tmp_path, capsys):
    answer, commands = fake_claude({"trial": OK}), []

    def run(command, **options):
        commands.append(command)
        return answer(command, **options)

    code, output = send(tmp_path, capsys, run, "hi", to="trial", agents=["trial"], sender="trial")
    assert (code, output["sent"]) == (0, ["trial"])
    [command] = commands
    names = [value for option, value in itertools.pairwise(command) if option in ("--name", "-n")]
    names += [part.removeprefix("--name=") for part in command if part.startswith("--name=")]
    assert names == ["message_from_trial"]
    [message] = re.findall(r'and message "([^"]+)"', command[2])
    assert re.search(r"\btrial\b", message.replace(output["message_file"], ""))  # message_from_trial doesn't match


@pytest.mark.parametrize("options", [[], ["--can_wait"]], ids=["sent now", "can wait"])
def test_a_dash_as_text_means_the_text_on_stdin_and_a_blank_message_is_a_bad_argument(tmp_path, capsys, monkeypatch, options):
    config = tmp_path / "nn-agents.json"
    config.write_text(json.dumps({"agents": {"a": {}}}))
    state = tmp_path / "state"
    state.mkdir()
    paths = WakePaths(config=config, requests=state / "wake-requests", sessions=tmp_path / "sessions")
    answer, commands = fake_claude({"a": OK}), []

    def run(command, **more):
        commands.append(command)
        return answer(command, **more)

    def send_with_stdin(text, *arguments):
        monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(text.encode()), encoding="utf-8"))
        places = {"folder": state / "messages", "state_folder": state, "wake_paths": paths}
        return main(["--from", "timer", "--to", "a", *arguments, *options], run=run, platform="linux", now=lambda: NOW.astimezone(), **places)

    for text_on_stdin, arguments in [("", ["-"]), (" \n\t\n", ["-"]), ("", []), (" \n\t\n", []), ("not used", [""])]:
        with pytest.raises(SystemExit) as stopped:
            send_with_stdin(text_on_stdin, *arguments)
        assert stopped.value.code == 2
        assert commands == [] and not [path for path in state.rglob("*") if path.is_file()]
    capsys.readouterr()
    assert send_with_stdin("piped é", "-") == 0
    output = json.loads(capsys.readouterr().out)
    assert output["kept" if options else "sent"] == ["a"] and len(commands) == (0 if options else 1)
    with open(output["message_file"], encoding="utf-8") as file:
        assert file.read().removesuffix("\n") == "piped é"
