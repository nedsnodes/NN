"""Tests of ask_docs, the short command for documentation_expert_ask, against section 6 of docs_system__contract.

The script runs for real, through a link in a temporary home folder. hostname, ssh and uv are fakes, and so is the ask_docs on the other machine.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).parents[1] / "ask_docs.sh"
SEARCH = "grep -ril --include='*.md' -e WORD ~/NN/*.md ~/NN/src/nn ~/NN/.agents/skills/merge"
MODULE = "src/nn/pinfo/docs_system/documentation_expert/documentation_expert_ask.py"

HOSTNAME = """
import os, sys
print(os.environ["FAKE_HOST"] + ("" if sys.argv[1:] == ["-s"] else ".local"))
"""

# Like the real uv, it runs python with the nn package of the project, and changes folder only for --directory.
UV = """
import os, subprocess, sys
command = sys.argv.index("python")
words = [part for word in sys.argv[1:command] for part in word.split("=", 1)]
given = dict(zip(words, words[1:]))
os.chdir(given.get("--directory", "."))
project = os.path.abspath(given.get("--project", "."))
sys.exit(subprocess.run([sys.executable, *sys.argv[command + 1:]], env={**os.environ, "PYTHONPATH": project + "/src"}).returncode)
"""

# Both the documentation_expert_ask in ~/NN and the ask_docs that ssh reaches: it prints what it was given.
REPORTER = """
import json, os, sys
print(json.dumps({"program": sys.argv[0], "arguments": sys.argv[1:], "folder": os.getcwd(), "path": os.environ["PATH"], "stdin": sys.stdin.read(), "asker": os.environ.get("NN_AGENT_NAME")}))
print("a warning", file=sys.stderr)
sys.exit(int(os.environ["FAKE_EXIT"]))
"""

# Like the real one, it joins the words after the host into one string for the other machine's shell, reads all of stdin unless told not to,
# and doesn't pass on NN_AGENT_NAME.
SSH = """
import os, subprocess, sys
if os.environ["FAKE_SSH_ERROR"]:
    sys.exit(print(os.environ["FAKE_SSH_ERROR"], file=sys.stderr) or 255)
host = next(place for place, word in enumerate(sys.argv) if word.split("@")[-1] == "ned-box")
options = sys.argv[1:host]
unread = "StdinNull=yes" in " ".join(options) or any(word[0] == "-" and word[1:].isalpha() and word[1] != "o" and "n" in word for word in options)
stdin = b"" if unread else sys.stdin.buffer.read()
home = os.environ["FAKE_REMOTE_HOME"]
command = ["/bin/bash", "-c", " ".join(sys.argv[host + 1:])]
environment = {name: value for name, value in os.environ.items() if name != "NN_AGENT_NAME"}
sys.exit(subprocess.run(command, input=stdin, cwd=home, env={**environment, "HOME": home}).returncode)
"""


class Machine:
    def __init__(self, folder: Path) -> None:
        self.home, self.remote_home, self.programs = folder / "home", folder / "remote_home", folder / "programs"
        self.typed = folder / "typed"
        self.command = self.home / ".local/bin/ask_docs"
        fakes = {
            self.programs / "hostname": HOSTNAME,
            self.programs / "ssh": SSH,
            self.home / ".local/bin/uv": UV,
            self.home / "NN" / MODULE: REPORTER,
            self.remote_home / ".local/bin/ask_docs": REPORTER,
        }
        for path, code in fakes.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"#!{sys.executable}\n{code}", encoding="utf-8")
            path.chmod(0o755)
        self.command.symlink_to(SCRIPT)
        for folder_with_nn, code in ((self.home / "NN/src", ""), (folder, "raise SystemExit('the nn package of another folder')")):
            (folder_with_nn / "nn").mkdir(exist_ok=True)
            (folder_with_nn / "nn/__init__.py").write_text(code, encoding="utf-8")

    def run(
        self, *arguments: str, host: str, exits: int = 0, ssh_error: str = "", agent_name: str | None = None, folder: Path | None = None
    ) -> tuple[subprocess.CompletedProcess[str], str]:
        """Asks with "typed" on stdin, in folder or else beside the home folder, and also returns what is left unread of stdin."""
        self.typed.write_text("typed", encoding="utf-8")
        fake = {"FAKE_HOST": host, "FAKE_EXIT": str(exits), "FAKE_SSH_ERROR": ssh_error, "FAKE_REMOTE_HOME": str(self.remote_home)}
        environment = {"HOME": str(self.home), "PATH": f"{self.programs}:/usr/bin:/bin", "LANG": "C.UTF-8", **fake}
        environment |= {} if agent_name is None else {"NN_AGENT_NAME": agent_name}
        folder = folder or self.typed.parent
        folder.mkdir(parents=True, exist_ok=True)
        with self.typed.open("rb") as stdin:
            done = subprocess.run(
                [self.command, *arguments], check=False, stdin=stdin, capture_output=True, encoding="utf-8", env=environment, cwd=folder, timeout=30
            )
            return done, os.read(stdin.fileno(), 100).decode()


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    return Machine(tmp_path)


def report(done: subprocess.CompletedProcess[str], exits: int) -> dict[str, Any]:
    assert (done.returncode, done.stderr) == (exits, "a warning\n")
    return json.loads(done.stdout)


AWKWARD = [
    "Who's the owner?",
    'He said "no"',
    "$HOME ${HOME} `id` $(id) $(touch ran)",
    "; touch ran & touch ran | touch ran > ran",
    "a\\b \\\\ \\n \\",
    "two  spaces, a\ttab ",
    "line one\nline two",
    "a line break at the end\n",
    "",
    " ",
    "* ? ~ ~/x [a-z] {a,b} !! # %s é 你",
    "--timeout",
    "5",
    "-n",
]


@pytest.mark.parametrize("exits", [0, 1, 2])
def test_on_ned_box_it_runs_the_command_of_nn_in_the_folder_where_it_was_started(machine: Machine, exits: int) -> None:
    done, _ = machine.run(*AWKWARD, host="ned-box", exits=exits)
    got = report(done, exits)
    assert (got["program"], got["arguments"], got["stdin"]) == (str(machine.home / "NN" / MODULE), AWKWARD, "typed")
    assert got["path"].split(":")[0] == str(machine.home / ".local/bin")  # the PATH it was started with lacks that folder
    assert got["folder"] == str(machine.typed.parent)  # which has its own nn package


@pytest.mark.parametrize("exits", [0, 1, 2])
@pytest.mark.parametrize("host", ["Neds-Mac", "ned-box2"])
def test_on_another_machine_every_argument_reaches_ned_box_unchanged(machine: Machine, host: str, exits: int) -> None:
    done, unread = machine.run(*AWKWARD, host=host, exits=exits)
    got = report(done, exits)
    assert (got["program"], got["arguments"]) == (str(machine.remote_home / ".local/bin/ask_docs"), AWKWARD)
    assert (got["stdin"], unread) == ("", "typed")
    assert not list(machine.typed.parent.rglob("ran"))


@pytest.mark.parametrize(
    "arguments, passed_on",
    [(["-"], True), (["--timeout", "5", "-"], True), (["-", "--no-pass-on"], True), ([], False), (["--"], False), (["a - b"], False), (["- "], False)],
)
def test_stdin_is_passed_on_only_if_an_argument_is_a_hyphen(machine: Machine, arguments: list[str], passed_on: bool) -> None:
    done, unread = machine.run(*arguments, host="Neds-Mac")
    got = report(done, 0)
    assert (got["arguments"], got["stdin"], unread) == (arguments, *(("typed", "") if passed_on else ("", "typed")))


@pytest.mark.parametrize(
    "agent_name, folder, passed_on",
    [
        ("tools_manager", "NN-worktrees/docs_manager", "tools_manager"),
        (None, "NN-worktrees/docs_manager", "docs_manager"),
        ("tools_manager-2", "NN-worktrees/docs_manager", "tools_manager-2"),
        ("", "NN-worktrees/docs-manager2/src/nn", "docs"),
        (None, "NN-worktrees/tools_manager-fix-x/src", "tools_manager"),
        (None, "NN-worktrees/nn-leader", "nn-leader"),
        (None, "NN-worktrees/nn-leader-merge-skill", "nn-leader"),
        (None, "NN-worktrees/nn-leader2", "nn"),
        (None, "NN-worktrees", ""),
        (None, "NN-worktrees-old/docs_manager", ""),
        (None, "Projects/NN-worktrees/docs_manager", ""),
        (None, "NN-worktrees/docs manager", ""),
        ("$(touch ran)", "NN-worktrees/docs_manager", ""),
        ("tools_manager\ntouch ran", "NN-worktrees/docs_manager", ""),
    ],
)
def test_another_machine_passes_on_who_asks(machine: Machine, agent_name: str | None, folder: str, passed_on: str) -> None:
    done, _ = machine.run("Who?", host="Neds-Mac", agent_name=agent_name, folder=machine.home / folder)
    got = report(done, 0)
    assert (got["asker"], got["arguments"]) == (passed_on, ["Who?"])
    assert not list(machine.typed.parent.rglob("ran"))


def test_when_ssh_fails_the_asker_is_told_to_search_the_docs(machine: Machine) -> None:
    done, _ = machine.run("Who?", host="Neds-Mac", ssh_error='ssh: "ned-box"\\: No route\nto host')
    output = json.loads(done.stdout)
    (reason,) = output["reasons"]
    assert (done.returncode, output["output_state"]) == (2, "error")
    assert (output["passed_on"], output["refresh_action"]) == (None, None)
    assert "ssh to ned-box failed" in reason and "Search the docs yourself" in reason and SEARCH in reason
    assert f"ask_docs: {reason}" in done.stderr
