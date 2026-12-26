"""Tests what section 10 of agent_systems__contract promises: a session's shell commands get XDG_RUNTIME_DIR and TMPDIR."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from nn.agent_systems.named_agents.named_agent_shell_environment_hook import run_shell_environment_hook

REPOSITORY = next(folder for folder in Path(__file__).resolve().parents if (folder / ".claude" / "settings.json").is_file())
ODD_NAME = 'it\'s $HOME `id` "a" \\ ü'


class Machine:
    def __init__(self, folder: Path) -> None:
        self.runtime, self.temporary, self.env_file = folder / "runtime", folder / "temporary", folder / "session.env"
        self.runtime.mkdir()
        self.temporary.mkdir()
        self.environment = {"CLAUDE_ENV_FILE": str(self.env_file), "CLAUDE_CODE_TMPDIR": str(self.temporary)}

    def shell_variables(self, *names: str) -> dict[str, str]:
        """The variables that a shell command gets once Claude Code has loaded the file."""
        script = '. "$0" && env -0'
        result = subprocess.run(["sh", "-c", script, str(self.env_file)], env={"PATH": os.environ["PATH"]}, capture_output=True, text=True, check=True)
        variables = dict(item.split("=", 1) for item in result.stdout.split("\0") if item)
        return {name: variables[name] for name in names or ("XDG_RUNTIME_DIR", "TMPDIR") if name in variables}


@pytest.fixture
def machine(tmp_path):
    return Machine(tmp_path)


def test_shell_commands_get_both_folders_and_nothing_is_printed(machine, capfd):
    machine.env_file.touch()
    run_shell_environment_hook(machine.environment, machine.runtime)
    assert machine.shell_variables() == {"XDG_RUNTIME_DIR": str(machine.runtime), "TMPDIR": str(machine.temporary)}
    lines = machine.env_file.read_text().splitlines()
    assert [line.split("=")[0] for line in sorted(lines)] == ["export TMPDIR", "export XDG_RUNTIME_DIR"]
    assert capfd.readouterr() == ("", "")


def test_a_folder_name_is_quoted_for_the_shell(tmp_path):
    folder = tmp_path / ODD_NAME
    folder.mkdir()
    machine = Machine(folder)
    run_shell_environment_hook(machine.environment, machine.runtime)
    assert machine.shell_variables() == {"XDG_RUNTIME_DIR": str(machine.runtime), "TMPDIR": str(machine.temporary)}


def test_what_the_file_already_holds_stays(machine):
    held = "export OTHER=kept\n"
    machine.env_file.write_text(held)
    run_shell_environment_hook(machine.environment, machine.runtime)
    assert machine.env_file.read_text().startswith(held)
    assert machine.shell_variables("OTHER", "TMPDIR") == {"OTHER": "kept", "TMPDIR": str(machine.temporary)}


@pytest.mark.parametrize("name", ["XDG_RUNTIME_DIR", "TMPDIR"])
@pytest.mark.parametrize("value", ["/given", ""], ids=["set", "empty"])
def test_only_a_variable_that_is_set_and_not_empty_gets_no_line(machine, name, value):
    run_shell_environment_hook({**machine.environment, name: value}, machine.runtime)
    expected = {"XDG_RUNTIME_DIR": str(machine.runtime), "TMPDIR": str(machine.temporary)}
    if value:
        del expected[name]
    assert machine.shell_variables() == expected


def test_without_a_runtime_folder_only_tmpdir_is_given(machine):
    machine.runtime.rmdir()
    run_shell_environment_hook(machine.environment, machine.runtime)
    assert machine.shell_variables() == {"TMPDIR": str(machine.temporary)}


@pytest.mark.parametrize("case", ["no such folder", "empty", "not set"])
def test_without_claude_codes_folder_only_the_runtime_folder_is_given(machine, case):
    if case == "no such folder":
        machine.temporary.rmdir()
    elif case == "empty":
        machine.environment["CLAUDE_CODE_TMPDIR"] = ""  # as a path this would be the current folder, which exists
    else:
        del machine.environment["CLAUDE_CODE_TMPDIR"]
    run_shell_environment_hook(machine.environment, machine.runtime)
    assert machine.shell_variables() == {"XDG_RUNTIME_DIR": str(machine.runtime)}


def test_without_claude_env_file_nothing_is_written(machine, tmp_path, monkeypatch, capfd):
    monkeypatch.chdir(tmp_path)
    del machine.environment["CLAUDE_ENV_FILE"]
    run_shell_environment_hook(machine.environment, machine.runtime)
    assert sorted(tmp_path.rglob("*")) == [machine.runtime, machine.temporary]
    assert capfd.readouterr() == ("", "")


def test_claude_code_runs_the_hook_when_a_session_starts(machine):
    """Runs the command in .claude/settings.json, which hides errors, so that only the file shows whether it worked."""
    groups = json.loads((REPOSITORY / ".claude" / "settings.json").read_text())["hooks"]["SessionStart"]
    (group, command) = next((group, hook["command"]) for group in groups for hook in group["hooks"] if "named_agent_shell_environment_hook" in hook["command"])
    assert group.get("matcher", "") in ("", "*")  # every session, also a resumed one
    environment = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "CLAUDE_PROJECT_DIR": str(REPOSITORY), **machine.environment}
    result = subprocess.run(["sh", "-c", command], env=environment, input="{}", capture_output=True, text=True, check=False)
    assert (result.returncode, result.stdout) == (0, "")
    runtime = Path(f"/run/user/{os.getuid()}")
    expected = {"TMPDIR": str(machine.temporary)} | ({"XDG_RUNTIME_DIR": str(runtime)} if runtime.is_dir() else {})
    assert machine.shell_variables() == expected
