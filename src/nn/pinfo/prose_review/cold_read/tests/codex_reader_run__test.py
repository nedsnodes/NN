"""How a reader runs the codex program, and what each of its answers comes out as. codex is a fake."""

import json
from pathlib import Path

import pytest

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentContextPack, read_mini_agent_setup
from nn.pinfo.prose_review.cold_read.codex_reader_run import run_codex_reader
from nn.pinfo.prose_review.cold_read.run_cold_read.run_cold_read import COLD_READ_CODEX_SETUP_FILE

SETUP = read_mini_agent_setup(COLD_READ_CODEX_SETUP_FILE)
REPLY = 'A report.\n\n```json\n{"output_state": "answered", "findings": []}\n```'
USAGE = {"input_tokens": 1_000_000, "cached_input_tokens": 200_000, "cache_write_input_tokens": 100_000, "output_tokens": 50_000}


def events(*items):
    return "\n".join(
        json.dumps(event) for event in [*({"type": "item.completed", "item": {"type": item}} for item in items), {"type": "turn.completed", "usage": USAGE}]
    )


class Codex:
    def __init__(self, code=0, reply=REPLY, stdout=None, stderr=""):
        self.code, self.reply, self.stderr, self.new_login = code, reply, stderr, None
        self.stdout = events("reasoning", "agent_message") if stdout is None else stdout

    def __call__(self, command, text, env, cwd, timeout_s):
        self.command, self.text, self.env, self.cwd, self.timeout_s = command, text, env, cwd, timeout_s
        self.home = Path(env["CODEX_HOME"])
        self.home_files = {path.name: path.read_text(encoding="utf-8") for path in self.home.iterdir()}
        if self.new_login:
            (self.home / "auth.json").write_text(self.new_login, encoding="utf-8")
        if isinstance(self.code, Exception):
            raise self.code
        if self.reply is not None:
            Path(command[command.index("-o") + 1]).write_text(self.reply, encoding="utf-8")
        return self.code, self.stdout, self.stderr


@pytest.fixture(autouse=True)
def login(tmp_path_factory, monkeypatch):
    home = tmp_path_factory.mktemp("codex")
    (home / "auth.json").write_text('{"token": "old"}', encoding="utf-8")
    (home / "AGENTS.md").write_text("Instructions for every session.", encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    return home / "auth.json"


def read(codex, tmp_path):
    return run_codex_reader(SETUP, MiniAgentContextPack("THE PACK", "abc"), "THE BRIEF", cwd=tmp_path, process_runner=codex)


def test_codex_gets_the_pack_and_the_brief_and_no_tools_settings_or_github_token(tmp_path, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "a token")
    codex = Codex()
    record = read(codex, tmp_path)
    assert (record["output_state"], record["answer"]["findings"], record["result"]) == ("answered", [], REPLY)
    assert codex.text == "THE PACK\n\nTHE BRIEF" and codex.cwd == tmp_path and codex.timeout_s == SETUP.timeout_s and "GH_TOKEN" not in codex.env
    assert codex.command[:2] == ["codex", "exec"] and codex.command[-1] == "-"
    assert {"--ephemeral", "--ignore-user-config", "--ignore-rules", "shell_tool", 'web_search="disabled"', SETUP.model} <= set(codex.command)
    assert codex.command[codex.command.index("--effort") + 1] == SETUP.effort


def test_codex_sees_no_home_instructions_and_a_login_that_it_refreshed_is_saved(tmp_path, login):
    codex = Codex()
    codex.new_login = '{"token": "new"}'
    assert read(codex, tmp_path)["output_state"] == "answered"
    assert codex.home_files == {"auth.json": '{"token": "old"}'} and not codex.home.exists()
    assert login.read_text(encoding="utf-8") == '{"token": "new"}'


def test_without_a_login_the_reader_failed(tmp_path, login):
    login.unlink()
    assert "signed in" in read(Codex(), tmp_path)["reasons"][0]


def test_the_cost_is_the_list_price_of_the_tokens(tmp_path):
    assert read(Codex(), tmp_path)["cost_usd"] == pytest.approx(0.7 * 2 + 0.2 * 0.1 + 0.1 * 2.5 + 0.05 * 10)


@pytest.mark.parametrize(
    ("codex", "cause"),
    [
        (Codex(FileNotFoundError(2, "No such file", "codex")), "PATH"),
        (Codex(None, reply=None), "timed out"),
        (Codex(1, reply=None, stdout='{"type": "turn.failed", "error": {"message": "You\'ve hit your usage limit."}}'), "usage limit"),
        (Codex(1, reply=None, stdout="", stderr="not logged in\n"), "not logged in"),
        (Codex(0, reply=" \n"), "no answer"),
        (Codex(stdout=events("command_execution", "agent_message")), "command_execution"),
    ],
    ids=["missing", "too slow", "no credits", "signed out", "empty answer", "used a tool"],
)
def test_a_failure_is_an_error_that_gives_the_cause(tmp_path, codex, cause):
    record = read(codex, tmp_path)
    assert record["output_state"] == "error" and cause in record["reasons"][0] and "answer" not in record


def test_a_reply_without_a_json_answer_is_unparsed(tmp_path):
    record = read(Codex(reply="It all looks fine."), tmp_path)
    assert (record["output_state"], record["result"]) == ("unparsed_answer", "It all looks fine.")


def test_a_run_writes_one_line_in_the_log_of_mini_agent_runs_and_its_result_stays_the_same(tmp_path, monkeypatch):
    """agent_systems__contract, section 9. The log is off while PYTEST_VERSION is set."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PYTEST_VERSION", "1")
    without_log = read(Codex(), tmp_path)
    assert list(home.iterdir()) == []
    monkeypatch.delenv("PYTEST_VERSION")
    record = read(Codex(), tmp_path)
    assert record | {"wall_s": 0} == without_log | {"wall_s": 0}  # how long each took may differ
    (log,) = (home / ".local/state/NN_logs/agent_systems/mini_agent_runs").iterdir()
    (line,) = log.read_text(encoding="utf-8").splitlines()
    logged = json.loads(line)
    tokens = {"input_tokens": 700_000, "cache_read_input_tokens": 200_000, "cache_creation_input_tokens": 100_000, "output_tokens": 50_000}
    assert {key: record[key] for key in tokens} == tokens
    from_result = ["kind", "model", "pack_sha256", "cost_usd", "output_state", *tokens]
    assert [logged[key] for key in from_result] == [record[key] for key in from_result]
    assert logged["effort"] == SETUP.effort
