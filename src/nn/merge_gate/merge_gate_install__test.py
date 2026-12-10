from __future__ import annotations

import json
import os
import pwd
import subprocess
from pathlib import Path

import pytest

from nn.merge_gate import merge_gate_install as install

KEYS = install.MERGE_GATE_KEY_FILES


def test_sudoers_rule_allows_only_the_launcher_as_the_gate_user():
    text = install.build_merge_gate_sudoers_text("agentuser")
    rule = [line for line in text.splitlines() if not line.startswith("#")]
    assert rule == ["agentuser ALL=(nn-merge-gate) NOPASSWD: /usr/local/bin/nn-merge-gate"]
    assert "SETENV" not in text and "ALL=(ALL" not in text and "!env_reset" not in text


def build_installer(tmp_path: Path, monkeypatch, dry_run: bool = False) -> install.MergeGateInstaller:
    me = pwd.getpwuid(os.getuid()).pw_name
    calls: list[list[str]] = []

    def runner(cmd, **kwargs):
        calls.append(cmd)
        if cmd[0] == "install" and "-d" not in cmd:
            Path(cmd[-1]).parent.mkdir(parents=True, exist_ok=True)
            Path(cmd[-1]).write_bytes(Path(cmd[-2]).read_bytes())
        if cmd[0] == "install" and "-d" in cmd:
            Path(cmd[-1]).mkdir(parents=True, exist_ok=True)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    installer = install.MergeGateInstaller(me, dry_run, runner)
    installer.caller_home = tmp_path / "caller"
    installer.gate_home = tmp_path / "gate"
    monkeypatch.setattr(install, "MERGE_GATE_ROOT_KEY_BACKUP_FOLDER", tmp_path / "root-backup")
    installer.calls = calls
    source = install.find_merge_gate_key_folder(installer.caller_home)
    source.mkdir(parents=True)
    for name in KEYS:
        (source / name).write_text(f"secret {name}")
    return installer


def test_copy_keys_makes_three_copies_owned_and_private(tmp_path, monkeypatch):
    installer = build_installer(tmp_path, monkeypatch)
    installer.copy_keys()
    copies = [install.find_merge_gate_key_folder(tmp_path / "gate"), install.find_merge_gate_key_backup_folder(tmp_path / "gate"), tmp_path / "root-backup"]
    for folder in copies:
        assert sorted(p.name for p in folder.iterdir()) == sorted(KEYS)
    file_copies = [c for c in installer.calls if c[0] == "install" and "-d" not in c]
    assert len(file_copies) == 3 * len(KEYS) and all(c[c.index("-m") + 1] == "600" for c in file_copies)
    assert {c[c.index("-o") + 1] for c in file_copies} == {"nn-merge-gate", "root"}
    assert all((install.find_merge_gate_key_folder(tmp_path / "caller") / name).exists() for name in KEYS)


def test_remove_original_keys_needs_every_copy_to_match(tmp_path, monkeypatch):
    installer = build_installer(tmp_path, monkeypatch)
    with pytest.raises(install.MergeGateInstallError, match="run --copy-keys first"):
        installer.remove_original_keys()
    installer.copy_keys()
    (tmp_path / "root-backup" / "nn-merge.pem").write_text("different")
    with pytest.raises(install.MergeGateInstallError, match="doesn't match"):
        installer.remove_original_keys()
    assert all((install.find_merge_gate_key_folder(tmp_path / "caller") / name).exists() for name in KEYS)
    (tmp_path / "root-backup" / "nn-merge.pem").write_text("secret nn-merge.pem")
    installer.remove_original_keys()
    assert not any((install.find_merge_gate_key_folder(tmp_path / "caller") / name).exists() for name in KEYS)


def test_dry_run_lists_steps_and_runs_nothing(tmp_path, monkeypatch):
    installer = build_installer(tmp_path, monkeypatch, dry_run=True)
    installer.copy_keys()
    assert installer.calls == [] and len(installer.done) == 3 + 3 * len(KEYS)
    assert not (tmp_path / "root-backup").exists()


def test_cli_refuses_to_run_without_root(capsys, monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    assert install.run_merge_gate_install_cli([]) == 2
    assert "run it as root" in json.loads(capsys.readouterr().out)["reasons"][0]
