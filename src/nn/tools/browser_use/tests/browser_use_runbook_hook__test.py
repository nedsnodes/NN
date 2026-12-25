import io
import json
import re
from pathlib import Path

from nn.tools.browser_use import browser_use_runbook_hook as hook

SETTINGS = Path(__file__).parents[5] / ".claude" / "settings.json"


def run(home: Path, session: str = "s1", **fields: str) -> str:
    stdout = io.StringIO()
    assert hook.main(io.StringIO(json.dumps({"session_id": session, **fields})), stdout, home) == 0
    return stdout.getvalue()


def test_only_a_sessions_first_browser_call_is_denied(tmp_path):
    decision = json.loads(run(tmp_path))["hookSpecificOutput"]
    assert (decision["hookEventName"], decision["permissionDecision"]) == ("PreToolUse", "deny")
    shown = " ".join(decision["permissionDecisionReason"].split())
    needed = ("browser_use__runbook", "list_connected_browsers", "Brave", "tell the user", "ask the user to connect it", "wait for their answer")
    assert [words for words in needed if words not in shown] == []
    assert run(tmp_path) == ""
    assert run(tmp_path, session="s2") != ""


def test_a_subagent_is_stopped_once_too(tmp_path):
    assert run(tmp_path) != "" and run(tmp_path) == ""
    assert run(tmp_path, agent_id="a1") != "" and run(tmp_path, agent_id="a1") == ""


def test_the_reminder_names_the_users_chrome_or_says_it_is_not_recorded(tmp_path):
    assert "not recorded on this machine" in run(tmp_path)
    config = tmp_path / ".config" / "nn-agents" / "browser_use.json"
    config.parent.mkdir(parents=True)
    config.write_text("{}")
    assert "not recorded on this machine" in run(tmp_path, session="s3")
    config.write_text(json.dumps({"user_chrome_device_id": "chrome-1"}))
    assert "The user's Chrome is: chrome-1." in run(tmp_path, session="s2")


def test_settings_json_runs_the_hook_on_browser_tools_only():
    entries = json.loads(SETTINGS.read_text())["hooks"]["PreToolUse"]
    entry = next(item for item in entries if "browser_use_runbook_hook" in item["hooks"][0]["command"])
    script = re.search(r"~/NN/(\S+)", entry["hooks"][0]["command"]).group(1)
    assert (SETTINGS.parents[1] / script).samefile(hook.__file__)
    assert re.fullmatch(entry["matcher"], "mcp__claude-in-chrome__navigate")
    assert not re.fullmatch(entry["matcher"], "mcp__nn-gdocs__gdocs_read")
