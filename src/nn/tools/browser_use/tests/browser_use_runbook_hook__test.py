import contextlib
import io
import json
import re
from pathlib import Path

import pytest

from nn.tools.browser_use import browser_use_runbook_hook as hook

SETTINGS = Path(__file__).parents[5] / ".claude" / "settings.json"
STATE = Path(".local/state/nn-agents/browser_use_runbook_hook")
NOT_RECORDED = re.compile(r"(\bnot|n't) recorded\b")


def run(home: Path, session: str = "s1", tool: str = "navigate", **fields: str) -> str:
    """What the hook prints for one browser call."""
    call = {"hook_event_name": "PreToolUse", "tool_name": f"mcp__claude-in-chrome__{tool}", "tool_input": {}, "session_id": session}
    stdout = io.StringIO()
    assert hook.main(io.StringIO(json.dumps(call | fields)), stdout, home) == 0
    return stdout.getvalue()


def denial(printed: str) -> str:
    """The text of what the hook printed, which must stop the call."""
    decision = json.loads(printed)["hookSpecificOutput"]
    assert (decision["hookEventName"], decision["permissionDecision"]) == ("PreToolUse", "deny")
    return " ".join(decision["permissionDecisionReason"].split())


@pytest.fixture
def config(tmp_path: Path) -> Path:
    path = tmp_path / ".config" / "nn-agents" / "browser_use.json"
    path.parent.mkdir(parents=True)
    return path


def test_only_the_first_browser_call_is_denied(tmp_path: Path) -> None:
    assert denial(run(tmp_path, tool="list_connected_browsers"))
    assert [run(tmp_path, tool="list_connected_browsers"), run(tmp_path)] == ["", ""]
    changed = [path.relative_to(tmp_path) for path in tmp_path.rglob("*") if path.is_file()]
    assert changed and all(path.is_relative_to(STATE) for path in changed), changed


def test_each_session_and_each_subagent_is_stopped_once(tmp_path: Path) -> None:
    agents = [
        {"session": "s1", "agent_id": "a1"},
        {"session": "s1"},
        {"session": "s1", "agent_id": "a2"},
        {"session": "s2"},
        {"session": "s2", "agent_id": "a1"},
    ]
    assert all(denial(run(tmp_path, **agent)) for agent in agents)
    assert [run(tmp_path, **agent) for agent in agents] == [""] * 5


def test_the_text_tells_the_rules(tmp_path: Path) -> None:
    text = denial(run(tmp_path))
    needed = ("browser_use__runbook", "Brave", "Chrome", "list_connected_browsers", "deviceId", r"\bconnect\b", "tell the user", r"\bwait\b")
    assert [words for words in needed if not re.search(words, text)] == [], text


def test_the_text_gives_the_id_of_the_users_chrome(tmp_path: Path, config: Path) -> None:
    config.write_text(json.dumps({"user_chrome_device_id": "chrome-1"}))
    text = denial(run(tmp_path))
    assert "chrome-1" in text and not NOT_RECORDED.search(text), text


@pytest.mark.parametrize("content", [None, "{}", "{damaged", "[]"], ids=["missing", "without_the_id", "damaged", "not_an_object"])
def test_without_the_id_the_call_is_stopped_all_the_same(tmp_path: Path, config: Path, content: str | None) -> None:
    if content is not None:
        config.write_text(content)
    assert NOT_RECORDED.search(denial(run(tmp_path)))
    assert run(tmp_path) == ""


@pytest.mark.parametrize("given", ["", "{damaged", "[]", "{}"], ids=["empty", "damaged", "not_an_object", "without_a_session"])
def test_damaged_input_blocks_nothing(tmp_path: Path, given: str) -> None:
    assert _printed_even_if_it_fails(given, tmp_path) == ""


def test_a_hook_that_can_not_remember_the_agent_blocks_nothing(tmp_path: Path) -> None:
    """Otherwise it would block every call of the agent."""
    (tmp_path / STATE.parent).mkdir(parents=True)
    (tmp_path / STATE).write_text("a file where the folder should be")
    assert _printed_even_if_it_fails(json.dumps({"session_id": "s1"}), tmp_path) == ""


def _printed_even_if_it_fails(given: str, home: Path) -> str:
    """main may raise an error here, because the command in settings.json hides it."""
    stdout = io.StringIO()
    with contextlib.suppress(Exception):
        hook.main(io.StringIO(given), stdout, home)
    return stdout.getvalue()


def test_settings_json_runs_the_hook_on_browser_tools_only() -> None:
    entries = json.loads(SETTINGS.read_text())["hooks"]["PreToolUse"]
    [(matcher, command)] = [
        (entry["matcher"], item["command"]) for entry in entries for item in entry["hooks"] if "browser_use_runbook_hook" in item["command"]
    ]
    script = re.search(r"~/NN/(\S+)", command)
    assert script and (SETTINGS.parents[1] / script.group(1)).samefile(hook.__file__), command
    assert command.endswith("|| true"), command
    assert all(re.fullmatch(matcher, f"mcp__claude-in-chrome__{tool}") for tool in ("list_connected_browsers", "navigate"))
    assert not re.fullmatch(matcher, "mcp__nn-gdocs__gdocs_read")
