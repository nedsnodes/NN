from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from nn.design_to_main.merge.merge_gate import merge_gate_install as install

KEYS = install.MERGE_GATE_KEY_FILES


class FakeSystem:
    """A runner that does what install, mkdir, chmod, mv, ln and git clone would do, inside tmp_path; visudo answers visudo_exit."""

    def __init__(self, visudo_exit: int = 0) -> None:
        self.calls: list[list[str]] = []
        self.visudo_exit = visudo_exit

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd)
        if cmd[:2] == ["runuser", "-u"]:
            cmd = cmd[4:]
        if cmd[0] == "install" and "-d" in cmd:
            Path(cmd[-1]).mkdir(parents=True, exist_ok=True)
        elif cmd[0] == "install":
            Path(cmd[-1]).parent.mkdir(parents=True, exist_ok=True)
            Path(cmd[-1]).write_bytes(Path(cmd[-2]).read_bytes())
        elif cmd[0] == "mkdir":
            Path(cmd[-1]).mkdir(parents=True, exist_ok=True)
        elif cmd[0] == "chmod":
            if cmd[1] != "-R":
                Path(cmd[-1]).chmod(int(cmd[1], 8))
        elif cmd[:2] == ["mv", "-T"]:  # GNU only, so not run for real: the tests run on the Mac too
            try:
                os.rename(cmd[2], cmd[3])
            except OSError as exc:
                return subprocess.CompletedProcess(cmd, 1, "", f"mv: {exc}\n")
        elif cmd[:2] == ["ln", "-s"]:
            Path(cmd[3]).symlink_to(cmd[2])
        elif cmd[:2] == ["git", "clone"]:
            (Path(cmd[-1]) / ".git").mkdir(parents=True)
        elif cmd[0] == "visudo":
            return subprocess.CompletedProcess(cmd, self.visudo_exit, "bad rule" if self.visudo_exit else "parsed OK", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def kinds(self) -> list[str]:
        return [c[4] if c[0] == "runuser" else c[0] for c in self.calls]


def build_installer(tmp_path: Path, system: FakeSystem, dry_run: bool = False, user_present: bool = False) -> install.MergeGateInstaller:
    caller_home = tmp_path / "caller"
    (caller_home / ".local" / "bin").mkdir(parents=True)
    for name in install.MERGE_GATE_BINARIES:
        binary = caller_home / ".local" / "bin" / name
        binary.write_text(f"#!/bin/sh\necho {name}\n")
        binary.chmod(0o755)
    keys = install.find_merge_gate_key_folder(caller_home)
    keys.mkdir(parents=True)
    for name in KEYS:
        (keys / name).write_text(f"secret {name}")
    (tmp_path / "gate").mkdir()
    (tmp_path / "test").mkdir()
    (tmp_path / "sudoers.d").mkdir()
    return install.MergeGateInstaller(
        "agentuser",
        dry_run,
        system,
        caller_home=caller_home,
        gate_home=tmp_path / "gate",
        launcher_path=tmp_path / "bin" / "nn-merge-gate",
        sudoers_path=tmp_path / "sudoers.d" / "nn-merge-gate",
        root_key_backup_folder=tmp_path / "root-backup",
        review_log_folder=tmp_path / "shared" / "code-review",
        test_home=tmp_path / "test",
        is_user_present=lambda _user: user_present,
    )


def test_sudoers_rules_allow_only_the_launcher_as_the_gate_user_and_the_gate_as_the_test_user():
    text = install.build_merge_gate_sudoers_text("agentuser")
    rule = [line for line in text.splitlines() if not line.startswith("#")]
    assert rule == ["agentuser ALL=(nn-merge-gate) NOPASSWD: /usr/local/bin/nn-merge-gate", "nn-merge-gate ALL=(nn-merge-test) NOPASSWD: ALL"]
    assert "SETENV" not in text and "ALL=(ALL" not in text and "!env_reset" not in text


def test_install_does_every_step_then_a_rerun_changes_nothing(tmp_path):
    system = FakeSystem()
    installer = build_installer(tmp_path, system)
    installer.install()
    users = ["useradd", "passwd", "chmod", "mkdir", "install", "install", "useradd", "passwd", "chmod", "mkdir", "install"]
    assert system.kinds() == [*users, "git", "git", "install", "visudo", "install", "mkdir", "ln"]
    assert [path.name for path in (tmp_path / "test" / ".local" / "bin").iterdir()] == ["uv"]
    assert (tmp_path / "sudoers.d" / "nn-merge-gate").read_text() == install.build_merge_gate_sudoers_text("agentuser", tmp_path / "bin" / "nn-merge-gate")
    assert (tmp_path / "bin" / "nn-merge-gate").read_bytes() == installer.launcher_source.read_bytes()
    assert list((tmp_path / "sudoers.d").iterdir()) == [tmp_path / "sudoers.d" / "nn-merge-gate"]

    again = build_installer_again(tmp_path, FakeSystem())
    again.install()
    assert again.done == [] and again.runner.calls == []


def test_review_logs_move_to_the_shared_folder_and_later_lines_land_there(tmp_path):
    installer = build_installer(tmp_path, FakeSystem())
    link = install.find_merge_gate_review_log_link(tmp_path / "gate")
    link.mkdir(parents=True)
    (link / "reviews.jsonl").write_text("old\n")
    installer.share_review_logs()
    link.mkdir(parents=True, exist_ok=True)  # as the review tools do before each append
    with (link / "reviews.jsonl").open("a") as log:
        log.write("new\n")
    assert (tmp_path / "shared" / "code-review" / "reviews.jsonl").read_text() == "old\nnew\n"
    again = build_installer_again(tmp_path, FakeSystem())
    again.share_review_logs()
    assert again.done == []


def test_review_logs_never_overwrite_logs_already_shared(tmp_path):
    installer = build_installer(tmp_path, FakeSystem())
    link, shared = install.find_merge_gate_review_log_link(tmp_path / "gate"), tmp_path / "shared" / "code-review"
    for folder, text in ((link, "private"), (shared, "shared")):
        folder.mkdir(parents=True)
        (folder / "reviews.jsonl").write_text(text)
    with pytest.raises(install.MergeGateInstallError, match="couldn't move the review logs"):
        installer.share_review_logs()
    assert (link / "reviews.jsonl").read_text() == "private" and (shared / "reviews.jsonl").read_text() == "shared"


def build_installer_again(tmp_path: Path, system: FakeSystem) -> install.MergeGateInstaller:
    return install.MergeGateInstaller(
        "agentuser",
        False,
        system,
        caller_home=tmp_path / "caller",
        gate_home=tmp_path / "gate",
        launcher_path=tmp_path / "bin" / "nn-merge-gate",
        sudoers_path=tmp_path / "sudoers.d" / "nn-merge-gate",
        root_key_backup_folder=tmp_path / "root-backup",
        review_log_folder=tmp_path / "shared" / "code-review",
        test_home=tmp_path / "test",
        is_user_present=lambda _user: True,
    )


def test_rejected_sudoers_rule_installs_nothing_and_removes_the_staged_file(tmp_path):
    installer = build_installer(tmp_path, FakeSystem(visudo_exit=1))
    with pytest.raises(install.MergeGateInstallError, match="visudo rejected the sudoers rule \\(bad rule\\); nothing was installed"):
        installer.install_sudoers()
    assert list((tmp_path / "sudoers.d").iterdir()) == []
    assert installer.done == []


def test_copy_keys_makes_three_private_copies_and_keeps_the_originals(tmp_path):
    system = FakeSystem()
    installer = build_installer(tmp_path, system)
    installer.copy_keys()
    copies = [install.find_merge_gate_key_folder(tmp_path / "gate"), install.find_merge_gate_key_backup_folder(tmp_path / "gate"), tmp_path / "root-backup"]
    for folder in copies:
        assert sorted(p.name for p in folder.iterdir()) == sorted(KEYS)
    file_copies = [c for c in system.calls if c[0] == "install" and "-d" not in c]
    assert len(file_copies) == 3 * len(KEYS) and all(c[c.index("-m") + 1] == "600" for c in file_copies)
    assert {c[c.index("-o") + 1] for c in file_copies} == {"nn-merge-gate", "root"}
    assert all((install.find_merge_gate_key_folder(tmp_path / "caller") / name).exists() for name in KEYS)
    # The gate's folders are made by the gate user first, so their missing parents aren't root's.
    gate_folders = [str(folder) for folder in copies[:2]]
    made_as_gate = [c[-1] for c in system.calls if c[:5] == ["runuser", "-u", "nn-merge-gate", "--", "mkdir"]]
    assert made_as_gate == gate_folders
    root_made = [c[-1] for c in system.calls if c[0] == "install" and "-d" in c]
    assert root_made == [*gate_folders, str(tmp_path / "root-backup")]
    assert system.calls.index(next(c for c in system.calls if c[-1] == gate_folders[0])) < system.calls.index(
        next(c for c in system.calls if c[0] == "install" and c[-1] == gate_folders[0])
    )
    rerun = build_installer_again(tmp_path, FakeSystem())
    rerun.copy_keys()
    assert rerun.done == []


def test_copy_keys_refuses_when_a_key_is_missing(tmp_path):
    installer = build_installer(tmp_path, FakeSystem())
    (install.find_merge_gate_key_folder(tmp_path / "caller") / "nn-merge.pem").unlink()
    with pytest.raises(install.MergeGateInstallError, match="nn-merge.pem missing; nothing was copied"):
        installer.copy_keys()
    assert installer.done == []


def test_remove_original_keys_needs_every_copy_to_match(tmp_path):
    installer = build_installer(tmp_path, FakeSystem())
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


def test_dry_run_lists_steps_and_runs_nothing(tmp_path):
    system = FakeSystem()
    installer = build_installer(tmp_path, system, dry_run=True)
    installer.install()
    installer.copy_keys()
    assert system.calls == [] and len(installer.done) == 18 + 2 + 3 + 3 * len(KEYS)
    assert not (tmp_path / "root-backup").exists() and list((tmp_path / "sudoers.d").iterdir()) == []


@pytest.mark.parametrize("argv", [[], ["--dry-run"], ["--copy-keys", "--dry-run"]])
def test_cli_refuses_to_run_without_root(capsys, monkeypatch, argv):
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    assert install.run_merge_gate_install_cli(argv) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["reasons"][0].endswith(" ".join(["merge_gate_install.py", *argv])) and out["changed"] is False


def test_cli_unexpected_error_prints_json_and_exits_2(capsys, monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setenv("SUDO_USER", "agentuser")

    def broken(*_args, **_kwargs):
        raise ValueError("surprise")

    monkeypatch.setattr(install, "MergeGateInstaller", broken)
    assert install.run_merge_gate_install_cli([]) == 2
    assert "unexpected ValueError: surprise" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_failing_step_stops_and_reports_it(tmp_path):
    def runner(cmd, **kwargs):
        if cmd[0] == "passwd":
            return subprocess.CompletedProcess(cmd, 1, "", "passwd: user is busy\n")
        return FakeSystem()(cmd, **kwargs)

    installer = build_installer(tmp_path, FakeSystem())
    installer.runner = runner
    with pytest.raises(install.MergeGateInstallError, match="couldn't lock nn-merge-gate's password \\(exit 1: passwd: user is busy\\)"):
        installer.install()
    assert installer.done == ["create the user nn-merge-gate"]  # the step that failed is not reported as done


@pytest.mark.parametrize("error", [OSError("no such file"), subprocess.TimeoutExpired("useradd", 600)])
def test_step_that_cannot_run_is_an_error(tmp_path, error):
    def runner(cmd, **kwargs):
        raise error

    installer = build_installer(tmp_path, FakeSystem())
    installer.runner = runner
    with pytest.raises(install.MergeGateInstallError, match=f"couldn't create the user nn-merge-gate: {type(error).__name__}"):
        installer.install()
    assert installer.done == []


class RecordingInstaller:
    """Stands in for MergeGateInstaller in CLI tests: records which action ran; fail_in names one that raises."""

    def __init__(self, fail_in: str | None = None) -> None:
        self.fail_in = fail_in
        self.ran: list[str] = []

    def __call__(self, caller, dry_run, runner):
        self.caller, self.dry_run, self.done = caller, dry_run, []
        return self

    def act(self, name):
        self.ran.append(name)
        self.done.append(f"step of {name}")
        if name == self.fail_in:
            raise install.MergeGateInstallError(f"{name} failed partway")

    def install(self):
        self.act("install")

    def copy_keys(self):
        self.act("copy_keys")

    def remove_original_keys(self):
        self.act("remove_original_keys")


@pytest.mark.parametrize(
    ("argv", "action", "state"),
    [
        ([], "install", "done"),
        (["--copy-keys"], "copy_keys", "done"),
        (["--remove-original-keys"], "remove_original_keys", "done"),
        (["--copy-keys", "--dry-run"], "copy_keys", "planned"),
    ],
)
def test_cli_runs_the_chosen_action(capsys, monkeypatch, argv, action, state):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setenv("SUDO_USER", "agentuser")
    fake = RecordingInstaller()
    monkeypatch.setattr(install, "MergeGateInstaller", fake)
    assert install.run_merge_gate_install_cli(argv) == 0
    out = json.loads(capsys.readouterr().out)
    assert fake.ran == [action] and fake.caller == "agentuser" and fake.dry_run == ("--dry-run" in argv)
    assert out["output_state"] == state and out["changed"] is True and out["steps"] == [f"step of {action}"]


def test_cli_reports_steps_done_before_a_failure(capsys, monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setenv("SUDO_USER", "agentuser")
    monkeypatch.setattr(install, "MergeGateInstaller", RecordingInstaller(fail_in="copy_keys"))
    assert install.run_merge_gate_install_cli(["--copy-keys"]) == 2
    captured = capsys.readouterr()
    out = json.loads(captured.out)
    assert out["output_state"] == "error" and out["changed"] is True and out["steps"] == ["step of copy_keys"]
    assert captured.err.startswith("merge_gate_install: error: copy_keys failed partway")


def test_cli_refuses_a_root_caller(capsys, monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setenv("SUDO_USER", "root")
    assert install.run_merge_gate_install_cli([]) == 2
    assert "SUDO_USER" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_visudo_that_cannot_run_installs_nothing(tmp_path):
    def runner(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 60)

    installer = build_installer(tmp_path, FakeSystem())
    installer.runner = runner
    with pytest.raises(install.MergeGateInstallError, match="couldn't run visudo -cf: TimeoutExpired; nothing was installed"):
        installer.install_sudoers()
    assert list((tmp_path / "sudoers.d").iterdir()) == []


def test_missing_binary_to_copy_is_an_error(tmp_path):
    installer = build_installer(tmp_path, FakeSystem(), user_present=True)
    (tmp_path / "caller" / ".local" / "bin" / "claude").unlink()
    with pytest.raises(install.MergeGateInstallError, match="agentuser has no claude in ~/.local/bin to copy"):
        installer.install()


def test_copy_that_does_not_match_stops_and_keeps_the_original(tmp_path):
    def corrupting(cmd, **kwargs):
        done = FakeSystem()(cmd, **kwargs)
        if cmd[0] == "install" and "-d" not in cmd:
            Path(cmd[-1]).write_text("corrupted")
        return done

    installer = build_installer(tmp_path, FakeSystem())
    installer.runner = corrupting
    with pytest.raises(install.MergeGateInstallError, match="doesn't match .* after copying; the original is untouched"):
        installer.copy_keys()
    assert (install.find_merge_gate_key_folder(tmp_path / "caller") / "nn-merge.pem").read_text() == "secret nn-merge.pem"


def test_dry_run_remove_original_keys_lists_removals_and_keeps_the_originals(tmp_path):
    build_installer(tmp_path, FakeSystem()).copy_keys()
    dry = build_installer_again(tmp_path, FakeSystem())
    dry.dry_run = True
    dry.remove_original_keys()
    originals = install.find_merge_gate_key_folder(tmp_path / "caller")
    assert all((originals / name).exists() for name in KEYS)
    assert dry.done == [f"remove {originals / name} (all three copies match)" for name in KEYS] and dry.runner.calls == []


def test_remove_original_keys_refuses_while_set_aside_copies_remain(tmp_path):
    installer = build_installer(tmp_path, FakeSystem())
    installer.copy_keys()
    originals = install.find_merge_gate_key_folder(tmp_path / "caller")
    (originals / "nn-merge.pem").rename(originals / "nn-merge.pem.aside")
    with pytest.raises(install.MergeGateInstallError, match="still holds nn-merge.pem.aside: give the set-aside keys their names back"):
        installer.remove_original_keys()
    assert (originals / "nn-merge.pem.aside").exists() and (originals / "nn-review1.pem").exists()
    (originals / "nn-merge.pem.aside").rename(originals / "aside-nn-merge-key.pem")
    with pytest.raises(install.MergeGateInstallError, match="still holds aside-nn-merge-key.pem"):
        installer.remove_original_keys()
