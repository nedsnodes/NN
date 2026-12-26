"""Tests of efficiency__contract section 1. IDs such as S2 are rows of efficiency__test_plan."""

import json
import os
import re
import shlex
import subprocess
import sys
from decimal import Decimal

import pytest

from nn.agent_systems.named_agents.send_named_agent_message import COMMAND as SEND_COMMAND
from nn.operations.efficiency.daily_spend_cap.daily_spend_cap import reserve_daily_spend, run_daily_spend_cap_cli

NOW = 1_000_000
DAY = 86_400
COMMAND = [sys.executable, "-m", "nn.operations.efficiency.daily_spend_cap"]


@pytest.fixture
def ledger(tmp_path):
    return tmp_path / "runs.jsonl"


@pytest.fixture
def reserve(tmp_path):
    def call(job, cost, cap="20", now=NOW):
        return reserve_daily_spend(job, Decimal(cost), Decimal(cap), ledger_dir=tmp_path, now=now)

    return call


@pytest.fixture
def command(tmp_path, capsys):
    """Run the command in this process. Returns exit code, stdout as JSON, and stderr."""

    def call(*argv):
        code = run_daily_spend_cap_cli(list(argv), ledger_dir=tmp_path)
        captured = capsys.readouterr()
        return code, json.loads(captured.out), captured.err

    return call


def line(job="batch", timestamp=NOW, cost_usd="1"):
    return json.dumps({"job": job, "timestamp": timestamp, "cost_usd": cost_usd}) + "\n"


def quoted_text_after(words, text):
    _, found, rest = text.partition(words)
    rest = rest.lstrip()
    assert found and rest[0] in "\"'"
    lexer = shlex.shlex(rest, posix=True)
    lexer.commenters = ""
    return lexer.get_token()


# S1, S4, S6: the cases, the output and the ledger


def test_recorded_run(command, ledger):
    code, out, err = command("batch", "3", "--cap-usd", "5")
    assert (code, out["output_state"], out["reasons"], out["warnings"], err) == (0, "recorded", [], [], "")
    assert isinstance(out["total_usd"], str) and isinstance(out["cap_usd"], str)
    assert (Decimal(out["total_usd"]), Decimal(out["cap_usd"])) == (3, 5)
    (entry,) = ledger.read_text().splitlines()
    entry = json.loads(entry)
    assert (entry["job"], Decimal(entry["cost_usd"])) == ("batch", 3)
    assert isinstance(entry["cost_usd"], str) and isinstance(entry["timestamp"], int | float)
    assert ledger.read_text().endswith("\n")


def test_run_over_the_cap_is_refused_and_not_recorded(command, ledger):
    command("batch", "41", "--cap-usd", "57")
    before = ledger.read_bytes()
    code, out, err = command("batch", "42", "--cap-usd", "57")
    assert (code, out["output_state"], out["warnings"]) == (1, "over_cap", [])
    assert (Decimal(out["total_usd"]), Decimal(out["cap_usd"])) == (83, 57)
    assert out["reasons"] and all(isinstance(reason, str) for reason in out["reasons"])
    reason = " ".join(out["reasons"])
    assert "Skip this run and message agent_systems_manager" in reason
    message = quoted_text_after("message agent_systems_manager:", reason)
    assert quoted_text_after(f"{SEND_COMMAND} --from YOUR-NAME --to agent_systems_manager ", reason) == message
    assert "batch" in message
    assert {83, 57} <= {Decimal(number) for number in re.findall(r"\d+(?:\.\d+)?", message)}
    assert len(err.splitlines()) == 1
    assert ledger.read_bytes() == before


def test_total_at_the_cap_is_recorded_and_the_default_cap_is_100(command):
    code, out, _ = command("batch", "100")
    assert (code, Decimal(out["cap_usd"])) == (0, 100)
    assert command("batch", "0")[0] == 0
    assert command("batch", "0.01")[0] == 1


def test_recording_adds_one_line_and_keeps_the_others(reserve, ledger):
    ledger.write_text(line("other") + line(timestamp=NOW - 2 * DAY))
    before = ledger.read_text()
    reserve("batch", "1")
    assert ledger.read_text().startswith(before)
    assert len(ledger.read_text().splitlines()) == 3


def test_ledger_and_its_directory_are_created_when_missing(tmp_path):
    target = tmp_path / "new" / "spend"
    assert reserve_daily_spend("batch", Decimal(1), ledger_dir=target)["output_state"] == "recorded"
    assert (target / "runs.jsonl").exists()


def test_unusable_ledger_is_an_error(command, ledger):
    ledger.mkdir()
    code, out, err = command("batch", "1")
    assert (code, out["output_state"], out["warnings"]) == (2, "error", [])
    assert out["reasons"] and len(err.splitlines()) == 1


@pytest.mark.parametrize("read_only", ["ledger", "folder"])
def test_ledger_that_can_be_read_but_not_written_is_an_error(command, reserve, ledger, read_only):
    if read_only == "ledger":
        ledger.write_text(line())
        ledger.chmod(0o400)
    else:
        ledger.parent.chmod(0o500)
    try:
        code, out, err = command("batch", "1")
        with pytest.raises(OSError):
            reserve("batch", "1")
    finally:
        ledger.parent.chmod(0o700)
    assert (code, out["output_state"], out["warnings"]) == (2, "error", [])
    assert out["reasons"] and len(err.splitlines()) == 1
    assert (ledger.read_text() if ledger.exists() else None) == (line() if read_only == "ledger" else None)


def test_function_raises_oserror_for_an_unusable_ledger(reserve, ledger):
    ledger.mkdir()
    with pytest.raises(OSError):
        reserve("batch", "1")


@pytest.mark.parametrize(
    "argv",
    [[], ["batch"], [" ", "1"], ["", "1"], ["batch", "-1"], ["batch", "nan"], ["batch", "Infinity"], ["batch", "bad"]]
    + [["batch", "1", "--cap-usd", cap] for cap in ("-1", "nan", "Infinity", "bad")],
)
def test_bad_arguments(tmp_path, ledger, capsys, argv):
    with pytest.raises(SystemExit) as stopped:
        run_daily_spend_cap_cli(argv, ledger_dir=tmp_path)
    assert stopped.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == "" and "usage" in captured.err.lower()
    assert not ledger.exists()


@pytest.mark.parametrize("job, cost, cap", [(" ", "1", "20"), ("batch", "-1", "20"), ("batch", "NaN", "20"), ("batch", "1", "Infinity"), ("batch", "1", "-1")])
def test_function_raises_valueerror_for_bad_arguments(reserve, ledger, job, cost, cap):
    with pytest.raises(ValueError):
        reserve(job, cost, cap)
    assert not ledger.exists()


def test_help_exits_0():
    with pytest.raises(SystemExit) as stopped:
        run_daily_spend_cap_cli(["--help"])
    assert stopped.value.code == 0


# S2, S3: the total


def test_only_the_same_job_in_the_last_24_hours_counts(reserve, ledger):
    ledger.write_text(
        line(timestamp=NOW - DAY, cost_usd="1000")
        + line(timestamp=NOW + 1, cost_usd="1000")
        + line("other", cost_usd="1000")
        + line(timestamp=NOW - DAY + 1, cost_usd="4")
        + line(timestamp=NOW, cost_usd="5")
    )
    result = reserve("batch", "2")
    assert (result["output_state"], Decimal(result["total_usd"])) == ("recorded", 11)


def test_negative_timestamp_is_valid(reserve, ledger):
    ledger.write_text(line(timestamp=-5, cost_usd="4"))
    assert Decimal(reserve("batch", "2", now=0)["total_usd"]) == 6


def test_refused_runs_do_not_count(reserve):
    reserve("batch", "15")
    assert reserve("batch", "10")["output_state"] == "over_cap"
    assert Decimal(reserve("batch", "5")["total_usd"]) == 20


def test_amounts_add_exactly(reserve):
    reserve("small", "0.1", cap="0.3")
    assert reserve("small", "0.2", cap="0.3")["output_state"] == "recorded"
    whole, tiny = "1234567890123456789012345.678", "0.001"  # 28 digits
    cap = "1234567890123456789012345.679"
    reserve("large", whole, cap=cap)
    result = reserve("large", tiny, cap=cap)
    assert (result["output_state"], Decimal(result["total_usd"])) == ("recorded", Decimal(cap))
    assert reserve("large", tiny, cap=cap)["output_state"] == "over_cap"


def test_amount_may_have_more_digits_than_a_sum_keeps(reserve, ledger):
    long = "1.0000000000000000000000000001"  # 29 digits
    reserve("batch", long)
    assert Decimal(json.loads(ledger.read_text())["cost_usd"]) == Decimal(long)
    assert Decimal(reserve("batch", "1")["total_usd"]) == 2


@pytest.mark.parametrize(
    "recorded, total",
    [("1.0000000000000000000000000005", "2"), ("1.0000000000000000000000000015", "2.000000000000000000000000002")],
    ids=["half goes down to even", "half goes up to even"],
)
def test_rounded_total_is_compared_with_the_cap(reserve, ledger, recorded, total):
    # Each exact sum has 29 digits and ends in 5.
    ledger.write_text(line(cost_usd=recorded))
    below = Decimal(total) - Decimal("0.000000000000000000000000001")
    result = reserve("batch", "1", cap=below)
    assert (result["output_state"], Decimal(result["total_usd"])) == ("over_cap", Decimal(total))
    result = reserve("batch", "1", cap=total)
    assert (result["output_state"], Decimal(result["total_usd"])) == ("recorded", Decimal(total))


# S5: calls at the same moment


def test_processes_running_together_cannot_pass_the_cap(ledger):
    code = (
        "import sys; from decimal import Decimal; from pathlib import Path\n"
        "from nn.operations.efficiency.daily_spend_cap.daily_spend_cap import reserve_daily_spend\n"
        "print('ready', flush=True); sys.stdin.readline()\n"
        "for _ in range(20): reserve_daily_spend('batch', Decimal(1), Decimal(30), ledger_dir=Path(sys.argv[1]))\n"
    )
    argv = [sys.executable, "-c", code, str(ledger.parent)]
    workers = [subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for _ in range(4)]
    try:
        for worker in workers:
            assert worker.stdout.readline() == "ready\n"
        for worker in workers:
            worker.stdin.write("go\n")
            worker.stdin.flush()
        for worker in workers:
            worker.communicate(timeout=60)
            assert worker.returncode == 0
    finally:
        for worker in workers:
            worker.kill()
            worker.communicate()
    assert len(ledger.read_text().splitlines()) == 30


# S7: an invalid line stops every call

BAD_LINES = {
    "not JSON": "{\n",
    "not an object": "[]\n",
    "blank": "\n",
    "no job": '{"timestamp": 1, "cost_usd": "1"}\n',
    "no timestamp": '{"job": "batch", "cost_usd": "1"}\n',
    "no cost": '{"job": "batch", "timestamp": 1}\n',
    "timestamp is text": line(timestamp="nan"),
    "timestamp is numeric text": line(timestamp="5"),
    "timestamp is true": line(timestamp=True),
    "timestamp is not finite": line(timestamp=float("inf")),
    "cost is a number": line(cost_usd=1),
    "cost is negative": line(cost_usd="-1"),
    "cost is not finite": line(cost_usd="NaN"),
    "job is a number": line(job=5),
    "no final newline": line().rstrip("\n"),
}


@pytest.mark.parametrize("bad", BAD_LINES.values(), ids=BAD_LINES.keys())
def test_invalid_line_stops_every_job_and_is_located(command, reserve, ledger, bad):
    ledger.write_text(line("other") + bad)
    before = ledger.read_bytes()
    code, out, err = command("unrelated", "1")
    assert (code, out["output_state"], out["warnings"]) == (2, "error", [])
    reason = " ".join(out["reasons"])
    assert str(ledger) in reason and "2" in reason.replace(str(ledger), "")
    assert len(err.splitlines()) == 1
    with pytest.raises(ValueError):
        reserve("unrelated", "1")
    assert ledger.read_bytes() == before


def test_unknown_field_in_a_ledger_line_is_ignored(reserve, ledger):
    ledger.write_text(json.dumps(json.loads(line(cost_usd="4")) | {"extra": [1]}) + "\n")
    assert Decimal(reserve("batch", "2")["total_usd"]) == 6


# S9: the real command and its default ledger


def test_real_command_uses_the_ledger_under_home_and_shows_no_traceback(tmp_path):
    env = os.environ | {"HOME": str(tmp_path)}

    def call():
        return subprocess.run([*COMMAND, "contract-test", "0"], check=False, capture_output=True, text=True, env=env, timeout=60)

    done = call()
    ledger = tmp_path / ".local/state/nn-agents/spend/runs.jsonl"
    assert (done.returncode, done.stderr) == (0, "")
    assert json.loads(ledger.read_text())["job"] == "contract-test"
    ledger.write_text("{\n")
    done = call()
    assert (done.returncode, json.loads(done.stdout)["output_state"]) == (2, "error")
    assert "Traceback" not in done.stderr
