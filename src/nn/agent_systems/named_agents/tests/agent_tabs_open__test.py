"""The promises in section 20 of agent_systems__contract, on a made-up Mac: one tab for each start of an agent's session."""

import json
import plistlib
import re
import subprocess
from pathlib import Path

import pytest

from nn.agent_systems.named_agents.agent_tabs_open import AgentTabsOpenPaths, main

EXIT_CODES = {"opened": 0, "timed_out": 0, "would_open": 0, "nothing_to_do": 0, "error": 2}
FIELDS = {"output_state", "dry_run", "changed", "opened", "timed_out", "reasons", "warnings"}
WITHOUT_A_TAB = [
    "trial-quiet-park", "one-trial", "outside_dependency_trial", "fleet-1", "mini-code-review-160000-a1b2c3",
    "tools_test_manager", "tools_test_manager_2", "tools_test_coder", "tools_test_coder_2", "docs_expert", "docs_expert_2",
    "nn-lifecycle-trial-wake-daemon", "outside_dependency_trial-wake-daemon",
]  # fmt: skip
TAB_COMMANDS = {
    "mac": re.compile(r"/opt/homebrew/bin/tmux attach -t =([\w-]+)"),
    "box": re.compile(r"/usr/bin/ssh -t ned-box 'tmux attach -t =([\w-]+)'"),
}
EXIT_1_AFTER_A_TIMEOUT = (1, "execution error: iTerm got an error: AppleEvent timed out. (-1712)")
EXIT_1 = (1, "execution error: iTerm got an error: Can’t get current window. (-1728)")


class Mac:
    """The sessions of the Mac and of ned-box, and the programs that agent_tabs_open runs."""

    def __init__(self, folder: Path, capsys) -> None:
        self.capsys = capsys
        self.paths = AgentTabsOpenPaths(agent_tabs_opened_file=folder / "agent-tabs-opened.txt", log_file=folder / "nn-follow-agent-tabs.log")
        self.sessions: dict[str, dict[str, int]] = {"mac": {}, "box": {}}  # the names, and when each session was created
        self.iterm_runs, self.is_locked, self.ned_box_answers = True, False, True
        self.osascript_fails: tuple[int, str] | Exception | None = None
        self.requests: list[str] = []  # the tabs that the last run asked for, such as mac:trial
        self.not_in_the_file: list[str] = []  # the starts that weren't there yet when the program asked for their tabs
        self.unlisted: list[list[str]] = []

    def run(self, command, **options):
        code, output, errors = self.answer([str(part) for part in command])
        if not (options.get("text") or options.get("encoding") or options.get("universal_newlines")):
            output, errors = output.encode(), errors.encode()
        return subprocess.CompletedProcess(command, code, output, errors)

    def answer(self, command: list[str]) -> tuple[int, str, str]:
        match command:
            case ["pgrep", "-q", "-x", "iTerm2"]:
                return (0 if self.iterm_runs else 1), "", ""
            case ["ioreg", "-n", "Root", "-d1", "-a"]:
                return 0, plistlib.dumps({"IOConsoleLocked": self.is_locked, "IORegistryEntryName": "Root"}).decode(), ""
            case ["/opt/homebrew/bin/tmux", "list-sessions", "-F", "#S #{session_created}"]:
                return 0, self.list_sessions("mac"), ""
            case ["osascript", "-e", script]:
                [tab] = {f"{machine}:{name}" for machine, tab_command in TAB_COMMANDS.items() for name in tab_command.findall(script)}
                self.requests.append(tab)
                machine, name = tab.split(":")
                start = f"{tab}:{self.sessions[machine][name]}"
                if not self.paths.agent_tabs_opened_file.exists() or start not in self.starts_in_the_file():
                    self.not_in_the_file.append(start)
                if isinstance(self.osascript_fails, Exception):
                    raise self.osascript_fails
                code, errors = self.osascript_fails or (0, "")
                return code, "", errors
        remote = " ".join(command[command.index("ned-box") + 1 :]) if "ned-box" in command else ""
        if Path(command[0]).name == "ssh" and remote == "tmux list-sessions -F '#S #{session_created}'":
            return (0, self.list_sessions("box"), "") if self.ned_box_answers else (255, "", "ssh: connect to host ned-box: Operation timed out")
        self.unlisted.append(command)
        raise AssertionError(f"the contract lists no such command: {command}")

    def list_sessions(self, machine: str) -> str:
        return "".join(f"{name} {created}\n" for name, created in self.sessions[machine].items())

    def open_tabs(self, *arguments: str) -> dict:
        """Runs the program. Checks what holds for every run."""
        self.requests.clear()
        code = main(list(arguments), paths=self.paths, run=self.run)
        output = json.loads(self.capsys.readouterr().out)
        assert self.not_in_the_file == []  # a program that is ended while it waits for iTerm2 would ask again
        assert self.unlisted == [] and output.keys() >= FIELDS and output["dry_run"] is ("--dry-run" in arguments)
        assert code == EXIT_CODES[output["output_state"]], output
        assert output["changed"] is (bool(self.requests) or output["output_state"] == "would_open"), output
        return output

    def starts_in_the_file(self) -> list[str]:
        return sorted(self.paths.agent_tabs_opened_file.read_text().splitlines())

    def files(self) -> list[bytes | None]:
        return [path.read_bytes() if path.exists() else None for path in (self.paths.agent_tabs_opened_file, self.paths.log_file)]


@pytest.fixture
def mac(tmp_path, capsys):
    return Mac(tmp_path, capsys)


def test_each_start_of_a_session_gets_one_tab(mac):
    mac.sessions["mac"] = {"trial": 100}
    mac.sessions["box"] = {"trial": 200, "trial_coder": 201, "test_systems_manager": 202, **dict.fromkeys(WITHOUT_A_TAB, 203)}
    output = mac.open_tabs()
    assert (output["output_state"], sorted(output["opened"])) == ("opened", ["test_systems_manager", "trial", "trial", "trial_coder"])
    assert sorted(mac.requests) == ["box:test_systems_manager", "box:trial", "box:trial_coder", "mac:trial"]
    assert mac.starts_in_the_file() == ["box:test_systems_manager:202", "box:trial:200", "box:trial_coder:201", "mac:trial:100"]
    assert mac.open_tabs()["output_state"] == "nothing_to_do" and mac.requests == []

    mac.sessions["box"]["trial"] = 300  # it ended, and started again
    assert mac.open_tabs()["opened"] == ["trial"] and mac.requests == ["box:trial"]

    for number, timeout in enumerate((EXIT_1_AFTER_A_TIMEOUT, subprocess.TimeoutExpired("osascript", 10))):
        new = {f"agent_{number}", f"agent_{number}_coder"}
        mac.sessions["box"].update(dict.fromkeys(new, 400))
        mac.osascript_fails = timeout
        output = mac.open_tabs()
        [late] = output["timed_out"]  # iTerm2 may still open its tab, so nobody may ask again
        assert (output["output_state"], output["opened"], mac.requests) == ("timed_out", [], [f"box:{late}"])
        mac.osascript_fails = None
        [other] = new - {late}
        assert mac.open_tabs()["opened"] == [other] and mac.requests == [f"box:{other}"]
        assert mac.open_tabs()["output_state"] == "nothing_to_do" and mac.requests == []

    mac.sessions["mac"]["docs_manager"] = 500
    mac.osascript_fails = EXIT_1
    output = mac.open_tabs()
    assert (output["output_state"], output["opened"], mac.requests) == ("error", [], ["mac:docs_manager"]) and output["reasons"]
    mac.osascript_fails = None
    assert mac.open_tabs()["opened"] == ["docs_manager"] and mac.requests == ["mac:docs_manager"]

    mac.sessions["mac"]["tools_manager"] = 600
    before, mac.is_locked = mac.files()[0], True
    assert mac.open_tabs()["output_state"] == "nothing_to_do" and mac.requests == [] and mac.files()[0] == before
    mac.is_locked = False
    assert mac.open_tabs()["opened"] == ["tools_manager"] and mac.requests == ["mac:tools_manager"]

    before, mac.ned_box_answers = mac.starts_in_the_file(), False
    output = mac.open_tabs()
    assert output["output_state"] == "nothing_to_do" and output["warnings"] and mac.starts_in_the_file() == before
    mac.ned_box_answers = True
    assert mac.open_tabs()["output_state"] == "nothing_to_do" and mac.requests == []

    mac.sessions["box"]["pinfo_manager"] = 700
    before, mac.iterm_runs = mac.files()[0], False
    assert mac.open_tabs()["output_state"] == "nothing_to_do" and mac.requests == [] and mac.files()[0] == before
    mac.iterm_runs = True

    before = mac.files()
    output = mac.open_tabs("--dry-run")
    assert output["output_state"] == "would_open" and "pinfo_manager" in str(output["planned_actions"])
    assert mac.requests == [] and mac.files() == before
