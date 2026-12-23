import json
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest

from nn.operations.efficiency.daily_spend_cap import daily_spend_cap as tool


def test_reserves_by_job_for_rolling_24_hours_and_leaves_refusals_out(tmp_path):
    now = 100_000
    assert tool.reserve_daily_spend("batch", Decimal(20), Decimal(20), ledger_dir=tmp_path, now=now - 86_400)["output_state"] == "recorded"
    assert tool.reserve_daily_spend("timer", Decimal(20), Decimal(20), ledger_dir=tmp_path, now=now - 1)["output_state"] == "recorded"
    assert tool.reserve_daily_spend("batch", Decimal("19.90"), Decimal(20), ledger_dir=tmp_path, now=now)["output_state"] == "recorded"
    assert tool.reserve_daily_spend("batch", Decimal("0.10"), Decimal(20), ledger_dir=tmp_path, now=now)["output_state"] == "recorded"

    result = tool.reserve_daily_spend("batch", Decimal("0.01"), Decimal(20), ledger_dir=tmp_path, now=now)
    assert result["output_state"] == "over_cap"
    assert "USD 20.01" in result["reasons"][0] and "USD 20 cap" in result["reasons"][0]
    assert "Skip this run and tell nn-leader" in result["reasons"][0] and "entry-post SCRATCHPAD-ID" in result["reasons"][0]
    assert len((tmp_path / "runs.jsonl").read_text().splitlines()) == 4


def test_concurrent_runs_cannot_both_claim_remaining_budget(tmp_path):
    with ThreadPoolExecutor(max_workers=2) as executor:
        requests = [executor.submit(tool.reserve_daily_spend, "batch", Decimal(51), ledger_dir=tmp_path) for _ in range(2)]

    assert sorted(request.result()["output_state"] for request in requests) == ["over_cap", "recorded"]
    assert json.loads((tmp_path / "runs.jsonl").read_text())["cost_usd"] == "51"


def test_cli_records_and_reports_over_cap(tmp_path, capsys):
    assert tool.run_daily_spend_cap_cli(["batch", "3", "--cap-usd", "5"], ledger_dir=tmp_path) == 0
    assert json.loads(capsys.readouterr().out)["output_state"] == "recorded"
    assert tool.run_daily_spend_cap_cli(["batch", "3", "--cap-usd", "5"], ledger_dir=tmp_path) == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out)["output_state"] == "over_cap"
    assert "USD 6" in captured.err and "USD 5 cap" in captured.err


def test_default_cap_is_a_runaway_guard_well_above_normal_spend(tmp_path):
    assert tool.reserve_daily_spend("judge", Decimal("11.08"), ledger_dir=tmp_path)["cap_usd"] == "100"


@pytest.mark.parametrize("argv", [[], [" ", "1"], ["batch", "-1"], ["batch", "nan"], ["batch", "1", "--cap-usd", "Infinity"], ["batch", "bad"]])
def test_cli_rejects_bad_arguments(tmp_path, capsys, argv):
    with pytest.raises(SystemExit, match="2"):
        tool.run_daily_spend_cap_cli(argv, ledger_dir=tmp_path)
    captured = capsys.readouterr()
    assert not captured.out
    assert "daily_spend_cap: error:" in captured.err
    assert not (tmp_path / "runs.jsonl").exists()


@pytest.mark.parametrize("corrupt", ["{", "{}\n", '{"job":"batch","timestamp":"nan","cost_usd":"2"}\n'])
def test_invalid_ledger_fails_closed(tmp_path, capsys, corrupt):
    ledger = tmp_path / "runs.jsonl"
    ledger.write_text(corrupt)
    assert tool.run_daily_spend_cap_cli(["batch", "1"], ledger_dir=tmp_path) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["output_state"] == "error"
    assert f"{ledger}:1" in result["reasons"][0]
    assert ledger.read_text() == corrupt


def test_unusable_ledger_dir_is_error(tmp_path, capsys):
    path = tmp_path / "file"
    path.touch()
    assert tool.run_daily_spend_cap_cli(["batch", "1"], ledger_dir=path) == 2
    assert json.loads(capsys.readouterr().out)["output_state"] == "error"


def test_short_append_rolls_back(tmp_path, monkeypatch, capsys):
    tool.reserve_daily_spend("batch", Decimal(2), ledger_dir=tmp_path)
    ledger = tmp_path / "runs.jsonl"
    before = ledger.read_bytes()
    write = tool.os.write

    def short_write(fd, data):
        return write(fd, data[:3])

    with monkeypatch.context() as patch:
        patch.setattr(tool.os, "write", short_write)
        assert tool.run_daily_spend_cap_cli(["batch", "1"], ledger_dir=tmp_path) == 2
    assert "Incomplete append" in json.loads(capsys.readouterr().out)["reasons"][0]
    assert ledger.read_bytes() == before
