"""How the readers run the claude program, and what each of its answers comes out as (prose_review__contract, section 1)."""

import functools
import json
import subprocess
import threading
from pathlib import Path

import pytest

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import run_mini_agent_job
from nn.PIA.prose_review.cold_read.cold_read_change_list_write.cold_read_change_list_write import run_cold_read_change_list_write_cli

REPO = next(parent for parent in Path(__file__).resolve().parents if (parent / "pyproject.toml").exists())
SETUP = json.loads((REPO / "src/nn/PIA/prose_review/cold_read/cold_read__mini_agent_setup.json").read_text(encoding="utf-8"))
AGENTS_MD = (REPO / "AGENTS.md").read_text(encoding="utf-8").strip()
GOOD = {"anchor": "Alpha beta", "problem": "unclear", "confidence": "sure"}


def reply(findings):
    return json.dumps({"output_state": "answered", "findings": findings})


def printed(result):
    return subprocess.CompletedProcess(["claude"], 0, json.dumps({"result": result, "total_cost_usd": 0.1}), "")


class Claude:
    """A fake claude. answer is what it returns, or an exception that it raises."""

    def __init__(self, answer):
        self.answer, self.calls, self.lock = answer, [], threading.Lock()

    def __call__(self, cmd, **kwargs):
        context = Path(cmd[cmd.index("--system-prompt-file") + 1]).read_text(encoding="utf-8")
        cwd = Path(kwargs["cwd"])
        with self.lock:
            self.calls.append({"cmd": cmd, "context": context, "cwd": cwd, "in_cwd": list(cwd.iterdir()), **{key: kwargs[key] for key in ("input", "timeout")}})
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def run(tmp_path, capsys):
    def run(claude, *argv):
        doc = tmp_path / "doc.md"
        doc.write_text("Alpha beta gamma.\n", encoding="utf-8")
        code = run_cold_read_change_list_write_cli(
            ["--file", str(doc), "--change-list-file", str(tmp_path / "cl.json"), *argv],
            runner=lambda *args, **kwargs: pytest.fail("nn-gdocs has no part in this"),
            job_runner=functools.partial(run_mini_agent_job, runner=claude),
            nn_gdocs_bin=Path("/fake/nn-gdocs"),
            pack_dir=tmp_path / "packs",
            snapshots_dir=tmp_path / "snapshots",
        )
        return code, json.loads(capsys.readouterr().out), json.loads((tmp_path / "cl.json").read_text(encoding="utf-8"))

    return run


def test_each_reader_is_one_claude_with_no_tools_in_its_own_empty_directory(run):
    claude = Claude(printed(reply([])))
    code, _, _ = run(claude, "--reader", "fast-clarify", "--reader", "defect-hunt")
    one, two = claude.calls
    assert code == 0 and one["cwd"] != two["cwd"]
    for call in claude.calls:
        assert call["cmd"][0] == "claude" and call["cmd"][call["cmd"].index("--tools") + 1] == ""
        assert call["in_cwd"] == [] and call["timeout"] == SETUP["timeout_s"]
        assert "Alpha beta gamma." in call["input"] and AGENTS_MD in call["context"]


def test_with_zero_context_claude_gets_no_context_file(run):
    claude = Claude(printed(reply([])))
    assert run(claude, "--zero-context")[0] == 0
    (call,) = claude.calls
    assert AGENTS_MD not in call["context"] and AGENTS_MD not in call["input"]


def test_what_claude_replies_becomes_the_change_list_and_the_report(run):
    text = f"What it says.\n\n```json\n{reply([GOOD])}\n```"
    code, result, changes = run(Claude(printed(text)))
    (row,) = result["readers"]
    assert code == 1 and [change["find"] for change in changes] == ["Alpha beta"]
    assert (row["output_state"], row["findings"], row["cost_usd"]) == ("answered", 1, 0.1)
    assert text in Path(row["report_file"]).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "answer",
    [
        FileNotFoundError(2, "No such file or directory", "claude"),
        subprocess.TimeoutExpired("claude", 900),
        subprocess.CompletedProcess(["claude"], 1, "", "Please run /login\n"),
        subprocess.CompletedProcess(["claude"], 1, "Please run /login\n", ""),
        *[subprocess.CompletedProcess(["claude"], 0, stdout, "") for stdout in ("", "Please run /login\n", "[]", "null")],
    ],
    ids=["missing", "too slow", "signed out, on stderr", "signed out, on stdout", "no stdout", "stdout is text", "stdout is a list", "stdout is null"],
)
def test_when_claude_fails_the_reader_failed_without_a_reply(run, tmp_path, answer):
    code, result, changes = run(Claude(answer))
    (row,) = result["readers"]
    assert (code, result["output_state"], changes) == (2, "error", [])
    assert (row["output_state"], row["findings"]) == ("error", None) and "report_file" not in row
    assert "fast-clarify" in " ".join(result["reasons"]) and not list(tmp_path.glob("*__report.md"))


def test_a_reply_that_gives_another_output_state_is_judged_by_its_findings(run):
    code, result, changes = run(Claude(printed(json.dumps({"output_state": "error", "findings": [GOOD]}))))
    (row,) = result["readers"]
    assert (code, len(changes), row["output_state"], row["findings"]) == (1, 1, "answered", 1)


@pytest.mark.parametrize(
    "text",
    ["It all looks fine to me.", '```json\n{"findings": []}\n```', '{"output_state": " ", "findings": []}'],
    ids=["no JSON", "no output_state", "a blank output_state"],
)
def test_a_reply_without_a_json_answer_is_unparsed(run, text):
    code, result, changes = run(Claude(printed(text)))
    (row,) = result["readers"]
    assert (code, changes, row["output_state"], row["findings"]) == (2, [], "unparsed_answer", None)
    assert text in Path(row["report_file"]).read_text(encoding="utf-8")


@pytest.mark.parametrize("text", [json.dumps({"output_state": "answered"}), reply("none"), reply(["not an object"]), reply([GOOD, {**GOOD, "problem": " "}])])
def test_findings_that_cannot_be_used_are_invalid_findings(run, text):
    code, result, changes = run(Claude(printed(text)))
    (row,) = result["readers"]
    assert (code, changes, row["output_state"], row["findings"]) == (2, [], "invalid_findings", None)
    assert text in Path(row["report_file"]).read_text(encoding="utf-8")
