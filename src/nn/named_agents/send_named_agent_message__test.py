import io
import json
import re
import subprocess
from datetime import datetime

import pytest

from nn.named_agents.send_named_agent_message import build_send_named_agent_message_command, main, run_send_named_agent_message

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


def send(tmp_path, capsys, run, *extra, to="a"):
    code = main(["--from", "timer", "--to", to, *extra], folder=tmp_path / "messages", run=run, now=lambda: NOW)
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
    assert "python -m nn.named_agents.named_agent_start b GITHUB_ACCOUNT, then send again to b only" in output["reasons"][0]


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


def test_dry_run_writes_and_sends_nothing(tmp_path, capsys):
    def tmux(command, **options):
        return subprocess.CompletedProcess(command, 0 if command[-1] == "=a" else 1)

    code, output = send(tmp_path, capsys, tmux, "hi", "--dry-run")
    assert (code, output["output_state"], output["dry_run"], output["changed"]) == (0, "sent", True, True)
    code, output = send(tmp_path, capsys, tmux, "hi", "--dry-run", to="a,b")
    assert (code, output["output_state"]) == (1, "not_sent")
    assert "named_agent_start b GITHUB_ACCOUNT" in output["reasons"][0]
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


@pytest.mark.parametrize("arguments", [["--to", "a", "hi"], ["--from", "t", "--to", "a b", "hi"], ["--from", "t", "--to", "a", "  "]])
def test_bad_arguments_exit_2_with_nothing_on_stdout(arguments, capsys):
    with pytest.raises(SystemExit) as stopped:
        main(arguments)
    assert stopped.value.code == 2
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


def test_the_command_other_tools_run_is_one_this_tool_accepts(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("- text that starts with a dash"))
    command = build_send_named_agent_message_command("timer", "a,b")
    code = main(command[3:], folder=tmp_path / "messages", run=fake_claude({"a": OK, "b": OK}), now=lambda: NOW)
    output = json.loads(capsys.readouterr().out)
    assert (code, output["sent"]) == (0, ["a", "b"])
    with open(output["message_file"], encoding="utf-8") as file:
        assert file.read() == "- text that starts with a dash\n"
