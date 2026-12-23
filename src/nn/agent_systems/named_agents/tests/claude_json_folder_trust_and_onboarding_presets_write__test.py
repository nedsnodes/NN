import json
import os

import pytest

from nn.agent_systems.named_agents.claude_json_folder_trust_and_onboarding_presets_write import (
    ClaudeJsonNotAJsonObjectError,
    write_claude_json_folder_trust_and_onboarding_presets,
)


def test_missing_file_is_created_with_all_presets_and_mode_0600(tmp_path):
    claude_json = tmp_path / ".claude.json"
    folder = tmp_path / "worktree"
    folder.mkdir()
    assert write_claude_json_folder_trust_and_onboarding_presets(claude_json, folder) is True
    settings = json.loads(claude_json.read_text())
    assert settings["projects"][str(folder.resolve())] == {"hasTrustDialogAccepted": True}
    assert settings["hasCompletedOnboarding"] is True
    assert settings["theme"] == "light"
    assert claude_json.stat().st_mode & 0o777 == 0o600


def test_existing_settings_and_theme_are_kept_and_mode_is_carried_over(tmp_path):
    claude_json = tmp_path / ".claude.json"
    claude_json.write_text(json.dumps({"theme": "dark", "oauthAccount": {"id": "x"}}))
    os.chmod(claude_json, 0o640)
    assert write_claude_json_folder_trust_and_onboarding_presets(claude_json, tmp_path) is True
    settings = json.loads(claude_json.read_text())
    assert settings["theme"] == "dark"
    assert settings["oauthAccount"] == {"id": "x"}
    assert claude_json.stat().st_mode & 0o777 == 0o640


def test_file_already_holding_the_presets_is_not_rewritten(tmp_path):
    claude_json = tmp_path / ".claude.json"
    write_claude_json_folder_trust_and_onboarding_presets(claude_json, tmp_path)
    before = claude_json.stat().st_mtime_ns
    assert write_claude_json_folder_trust_and_onboarding_presets(claude_json, tmp_path) is False
    assert claude_json.stat().st_mtime_ns == before


@pytest.mark.parametrize("content", ["{not json", "[1, 2]", b"\xff\xfe"])
def test_unreadable_or_non_object_file_is_left_unchanged(tmp_path, content):
    claude_json = tmp_path / ".claude.json"
    if isinstance(content, bytes):
        claude_json.write_bytes(content)
    else:
        claude_json.write_text(content)
    before = claude_json.read_bytes()
    with pytest.raises(ClaudeJsonNotAJsonObjectError):
        write_claude_json_folder_trust_and_onboarding_presets(claude_json, tmp_path)
    assert claude_json.read_bytes() == before


def test_unwritable_folder_raises_os_error_and_leaves_no_temporary_file(tmp_path):
    folder = tmp_path / "home"
    folder.mkdir()
    claude_json = folder / ".claude.json"
    claude_json.write_text("{}")
    os.chmod(folder, 0o500)
    try:
        with pytest.raises(OSError):
            write_claude_json_folder_trust_and_onboarding_presets(claude_json, tmp_path)
        assert [path.name for path in folder.iterdir()] == [".claude.json"]
        assert claude_json.read_text() == "{}"
    finally:
        os.chmod(folder, 0o700)


def test_failed_replace_removes_the_temporary_file(tmp_path, monkeypatch):
    claude_json = tmp_path / ".claude.json"
    claude_json.write_text("{}")

    def failing_replace(source, target):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", failing_replace)
    with pytest.raises(OSError, match="disk full"):
        write_claude_json_folder_trust_and_onboarding_presets(claude_json, tmp_path)
    assert [path.name for path in tmp_path.iterdir()] == [".claude.json"]


def test_dry_run_reports_the_change_without_writing(tmp_path):
    claude_json = tmp_path / ".claude.json"
    assert write_claude_json_folder_trust_and_onboarding_presets(claude_json, tmp_path, dry_run=True) is True
    assert not claude_json.exists()
    write_claude_json_folder_trust_and_onboarding_presets(claude_json, tmp_path)
    before = claude_json.read_bytes()
    assert write_claude_json_folder_trust_and_onboarding_presets(claude_json, tmp_path, dry_run=True) is False
    assert claude_json.read_bytes() == before
