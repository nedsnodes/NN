from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from nn.operations.setup.codex_update.codex_update import CodexUpdatePaths, find_codex_update_paths, run_codex_update_cli


class Box:
    """A temporary ned-box. Every program is a fake; those that change files do it with Python."""

    def __init__(self, root: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.capsys = capsys
        self.paths = CodexUpdatePaths(root / "bin/codex", root / "versions", root / "state/log.jsonl")
        self.newest = "0.2.0"
        self.processes = ""
        self.broken = False  # whether npm installs a codex that doesn't start
        global_codex = root / "global/codex.js"
        self._write_codex(global_codex, "0.1.0")
        self.paths.link.parent.mkdir()
        self.paths.link.symlink_to(global_codex)

    def _write_codex(self, path: Path, version: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("broken" if self.broken else version)

    def _run(self, command: list[str], **options: Any) -> subprocess.CompletedProcess:
        command = command[2:] if command[:2] == ["sudo", "-n"] else command
        code, output = 0, ""
        match command:
            case ["npm", "view", *_]:
                output = f"{self.newest}\n"
            case ["npm", "install", "--prefix", folder, *_, package]:
                self._write_codex(Path(folder) / "node_modules/.bin/codex", package.rpartition("@")[2])
            case ["ps", *_]:
                output = self.processes
            case ["mkdir", "-p", folder]:
                Path(folder).mkdir(parents=True, exist_ok=True)
            case ["ln", "-sfn", target, link]:
                Path(link).symlink_to(target)
            case ["mv", "-f", source, target]:
                Path(source).replace(target)
            case ["rm", "-rf", *folders]:
                for folder in folders:
                    shutil.rmtree(folder)
            case [program, "--version"]:
                version = Path(program).read_text()
                code, output = (3, "") if version == "broken" else (0, f"codex-cli {version}\n")
            case _:
                raise AssertionError(f"unexpected command: {command}")
        return subprocess.CompletedProcess(command, code, output, "")

    def update(self, *argv: str) -> tuple[int, dict[str, Any]]:
        code = run_codex_update_cli(list(argv), self.paths, self._run, lambda: datetime(2026, 1, 2, tzinfo=UTC))
        return code, json.loads(self.capsys.readouterr().out)

    def update_to(self, version: str) -> dict[str, Any]:
        self.newest = version
        code, result = self.update()
        assert (code, result["output_state"], self.version) == (0, "updated", version)
        return result

    @property
    def version(self) -> str:
        return self.paths.link.read_text()

    @property
    def installed(self) -> set[str]:
        return {folder.name for folder in self.paths.versions.iterdir()} if self.paths.versions.exists() else set()


@pytest.fixture
def box(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Box:
    return Box(tmp_path, capsys)


def test_a_newer_version_is_installed_switched_to_and_logged(box: Box) -> None:
    result = box.update_to("0.2.0")
    assert (result["changed"], result["old_version"], result["new_version"]) == (True, "0.1.0", "0.2.0")
    assert [json.loads(line) for line in box.paths.log.read_text().splitlines()] == [
        {"time": "2026-01-02T00:00:00+00:00", "old_version": "0.1.0", "new_version": "0.2.0"}
    ]


def test_a_second_run_changes_nothing(box: Box) -> None:
    box.update_to("0.2.0")
    code, result = box.update()
    assert (code, result["output_state"], result["changed"]) == (0, "up_to_date", False)
    assert len(box.paths.log.read_text().splitlines()) == 1


def test_the_same_version_outside_the_versions_folder_is_replaced(box: Box) -> None:
    box.update_to("0.1.0")
    assert box.paths.link.resolve().is_relative_to(box.paths.versions)


def test_a_version_that_does_not_start_is_not_switched_to(box: Box) -> None:
    box.broken = True
    code, result = box.update()
    assert (code, result["output_state"], box.version) == (2, "error", "0.1.0")
    assert "exited 3" in result["reasons"][0]
    assert not box.paths.log.exists()


def test_the_version_before_is_kept_and_an_older_one_deleted(box: Box) -> None:
    box.update_to("0.2.0")
    box.update_to("0.3.0")
    assert box.installed == {"0.2.0", "0.3.0"}
    assert box.update_to("0.4.0")["deleted_versions"] == ["0.2.0"]
    assert box.installed == {"0.3.0", "0.4.0"}


def test_an_older_version_in_use_is_deleted_only_after_its_process_ends(box: Box) -> None:
    box.update_to("0.2.0")
    box.update_to("0.3.0")
    box.processes = f"{box.paths.versions}/0.2.0/node_modules/x/bin/codex exec\n"
    assert box.update_to("0.4.0")["deleted_versions"] == []
    box.processes = ""
    code, result = box.update()
    assert (code, result["output_state"], result["changed"], result["deleted_versions"]) == (0, "up_to_date", True, ["0.2.0"])
    assert box.installed == {"0.3.0", "0.4.0"}


def test_after_a_switch_back_the_bad_version_is_held_until_a_newer_one_is_out(box: Box) -> None:
    box.update_to("0.2.0")
    box.update_to("0.3.0")
    assert box.update("--version", "0.2.0")[1]["output_state"] == "updated"
    code, result = box.update()
    assert (code, result["output_state"], box.version) == (0, "held", "0.2.0")
    assert "--version 0.3.0" in result["reasons"][0]
    box.update_to("0.4.0")


def test_a_switch_back_that_is_the_first_switch_is_held_too(box: Box) -> None:
    box.newest = "0.1.0"  # what the link already points at, outside the versions folder
    box.update("--version", "0.0.9")
    code, result = box.update()
    assert (code, result["output_state"], box.version) == (0, "held", "0.0.9")


def test_a_dry_run_changes_nothing(box: Box) -> None:
    code, result = box.update("--dry-run")
    assert (code, result["output_state"], result["changed"], result["dry_run"]) == (0, "updated", True, True)
    assert (box.version, box.installed, box.paths.log.exists()) == ("0.1.0", set(), False)


def test_a_version_that_is_not_a_number_is_refused(box: Box) -> None:
    with pytest.raises(SystemExit) as stop:
        box.update("--version", "latest")
    assert (stop.value.code, box.version) == (2, "0.1.0")


def test_the_mac_needs_no_sudo_and_ned_box_does() -> None:
    assert (find_codex_update_paths("darwin").as_owner, find_codex_update_paths("linux").as_owner) == ((), ("sudo", "-n"))
