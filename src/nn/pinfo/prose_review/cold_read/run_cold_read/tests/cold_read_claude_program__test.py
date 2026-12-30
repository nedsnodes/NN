"""How the readers run the claude program, and what each of its answers comes out as (prose_review__contract, section 1)."""

import functools
import json
import subprocess
import threading
from pathlib import Path

import pytest

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import run_mini_agent_job
from nn.common.tests.claude_output__common import claude_output
from nn.pinfo.prose_review.cold_read.run_cold_read.run_cold_read import run_cold_read_cli
from nn.pinfo.prose_review.tests.live_glossary__common import GLOSSARY_CALL, LIVE_MEANINGS, checkout_texts_in, live_glossary, nn_gdocs_result

REPO = next(parent for parent in Path(__file__).resolve().parents if (parent / "pyproject.toml").exists())
SETUPS = [json.loads(path.read_text(encoding="utf-8")) for path in (REPO / "src/nn/pinfo/prose_review/cold_read").glob("*__mini_agent_setup.json")]
GOOD = {"anchor": "Alpha beta", "problem": "unclear", "confidence": "sure"}


def reply(findings):
    return json.dumps({"output_state": "answered", "findings": findings})


def printed(result):
    return subprocess.CompletedProcess(["claude"], 0, claude_output(result, total_cost_usd=0.1), "")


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


def nn_gdocs(cmd, **kwargs):
    assert cmd[3:] == GLOSSARY_CALL
    return nn_gdocs_result(cmd, live_glossary())


@pytest.fixture
def run(tmp_path, capsys):
    def run(claude, *argv):
        argv = argv if "--reader" in argv else (*argv, "--reader", "sentence_restater")
        doc = tmp_path / "doc.md"
        doc.write_text("Alpha beta gamma.\n", encoding="utf-8")
        code = run_cold_read_cli(
            ["--file", str(doc), "--doc_change_list_file", str(tmp_path / "cl.json"), *argv],
            runner=nn_gdocs,
            job_runner=functools.partial(run_mini_agent_job, runner=claude),
            nn_gdocs_bin=Path("/fake/nn-gdocs"),
            pack_dir=tmp_path / "packs",
            cold_read_snapshots_dir=tmp_path / "snapshots",
            rounds_log=tmp_path / "cold_read_rounds.jsonl",
        )
        return code, json.loads(capsys.readouterr().out), json.loads((tmp_path / "cl.json").read_text(encoding="utf-8"))

    return run


def test_each_reader_is_one_claude_with_no_tools_in_its_own_empty_directory(run):
    claude = Claude(printed(reply([])))
    code, _, _ = run(claude, "--reader", "sentence_restater", "--reader", "defect_hunt")
    one, two = claude.calls
    assert code == 0 and one["cwd"] != two["cwd"]
    assert sorted(call["timeout"] for call in claude.calls) == sorted(setup["timeout_s"] for setup in SETUPS)
    for call in claude.calls:
        assert call["cmd"][0] == "claude" and call["cmd"][call["cmd"].index("--tools") + 1] == ""
        assert call["in_cwd"] == []
        assert "Alpha beta gamma." in call["input"] and all(meaning in call["context"] for meaning in LIVE_MEANINGS.values())
        assert checkout_texts_in(call["context"] + call["input"]) == []


@pytest.mark.parametrize(
    ("argv", "programs"),
    [([], ["codex"]), (["--full"], ["claude", "codex", "codex"]), (["--model", "gemini-some"], ["agy"])],
    ids=["defect_hunt", "a full read", "a gemini model"],
)
def test_the_program_that_each_reader_runs_in(tmp_path, capsys, monkeypatch, argv, programs):
    """With the real dispatch, and fake programs first on PATH that answer without a finding."""
    fakes, home = tmp_path / "bin", tmp_path / "home"
    fakes.mkdir()
    for sign_in in (".codex/auth.json", ".gemini/antigravity-cli/antigravity-oauth-token-unified"):
        (home / sign_in).parent.mkdir(parents=True)
        (home / sign_in).write_text("{}", encoding="utf-8")
    (tmp_path / "codex_reply").write_text(reply([]), encoding="utf-8")
    (tmp_path / "claude_reply").write_text(claude_output(reply([]), total_cost_usd=0.1), encoding="utf-8")
    (tmp_path / "agy_reply").write_text(json.dumps({"status": "SUCCESS", "response": reply([]), "usage": {"total_tokens": 9}}), encoding="utf-8")
    scripts = {
        "codex": f'while [ "$1" != "-o" ]; do shift; done; cp {tmp_path}/codex_reply "$2"',
        "claude": f"cat {tmp_path}/claude_reply",
        "agy": f"cat {tmp_path}/agy_reply",
    }
    for name, script in scripts.items():
        (fakes / name).write_text(f"#!/bin/sh\necho {name} >> {tmp_path}/started\n{'' if name == 'agy' else 'cat > /dev/null'}\n{script}\n", encoding="utf-8")
        (fakes / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{fakes}:/usr/bin:/bin")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    doc = tmp_path / "doc.md"
    doc.write_text("Alpha beta gamma.\n", encoding="utf-8")
    code = run_cold_read_cli(
        ["--file", str(doc), "--doc_change_list_file", str(tmp_path / "cl.json"), *argv],
        runner=nn_gdocs,
        nn_gdocs_bin=Path("/fake/nn-gdocs"),
        pack_dir=tmp_path / "packs",
        cold_read_snapshots_dir=tmp_path / "snapshots",
        rounds_log=tmp_path / "cold_read_rounds.jsonl",
    )
    assert code == 0, capsys.readouterr().out
    assert sorted((tmp_path / "started").read_text(encoding="utf-8").split()) == programs


def test_with_zero_context_claude_gets_no_context_file(run):
    claude = Claude(printed(reply([])))
    assert run(claude, "--zero_context")[0] == 0
    (call,) = claude.calls
    given = call["context"] + call["input"]
    assert checkout_texts_in(given) == [] and not [meaning for meaning in LIVE_MEANINGS.values() if meaning in given]


def test_what_claude_replies_becomes_the_doc_change_list_and_the_report(run):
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
        *[subprocess.CompletedProcess(["claude"], 0, stdout, "") for stdout in ("", "Please run /login\n")],
    ],
    ids=["missing", "too slow", "signed out, on stderr", "signed out, on stdout", "no stdout", "stdout is text"],
)
def test_when_claude_fails_the_reader_failed_without_a_reply(run, tmp_path, answer):
    code, result, changes = run(Claude(answer))
    (row,) = result["readers"]
    assert (code, result["output_state"], changes) == (2, "error", [])
    assert (row["output_state"], row["findings"]) == ("error", None) and "report_file" not in row
    assert "sentence_restater" in " ".join(result["reasons"]) and not list(tmp_path.glob("*__report.md"))


def test_a_reply_that_gives_another_output_state_is_judged_by_its_findings(run):
    code, result, changes = run(Claude(printed(json.dumps({"output_state": "error", "findings": [GOOD]}))))
    (row,) = result["readers"]
    assert (code, len(changes), row["output_state"], row["findings"]) == (1, 1, "answered", 1)


@pytest.mark.parametrize(
    "text",
    ["It all looks fine to me.", '```json\n{"findings": []}\n```'],
    ids=["no JSON", "no output_state"],
)
def test_a_reply_without_a_json_answer_is_unparsed(run, text):
    code, result, changes = run(Claude(printed(text)))
    (row,) = result["readers"]
    assert (code, changes, row["output_state"], row["findings"]) == (2, [], "unparsed_answer", None)
    assert text in Path(row["report_file"]).read_text(encoding="utf-8")
