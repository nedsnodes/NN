"""program_run_log__common: which runs are logged, what a line holds and never holds, and that a program behaves the same as without the log."""

from __future__ import annotations

import json
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

import nn
from nn.design_to_main.git_and_github.git_hooks_install.git_hook_check import TOKEN_SHAPES

Json = dict[str, Any]


class LogTrial:
    """A home folder, and a script that imports nn and then does what a test says."""

    def __init__(self, folder: Path) -> None:
        self.folder, self.home = folder, folder / "home"
        self.home.mkdir()
        self.script = folder / "trial_script.py"

    def environment(self, **variables: str) -> dict[str, str]:
        return {"PATH": "/usr/bin:/bin", "HOME": str(self.home), "PYTHONDONTWRITEBYTECODE": "1", **variables}

    def start(self, body: str, *arguments: str | bytes, **variables: str) -> subprocess.Popen[str]:
        text = f"import nn, os, sys\n{body}\n"
        if not self.script.exists() or self.script.read_text() != text:  # a program that was just started may be reading it
            self.script.write_text(text)
        command = [sys.executable, str(self.script), *arguments]
        pipes: Json = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True, "start_new_session": True}  # a Ctrl-C in it can't reach pytest
        return subprocess.Popen(command, env=self.environment(**variables), cwd=self.folder, **pipes)

    def run(self, body: str, *arguments: str | bytes, **variables: str) -> tuple[int, str, str]:
        """The exit code, stdout and stderr."""
        process = self.start(body, *arguments, **variables)
        output, errors = process.communicate(timeout=60)
        return process.returncode, output, errors

    @property
    def log_folder(self) -> Path:
        return self.home / ".local/state/NN_logs/tools/program_runs"

    @property
    def lines(self) -> list[Json]:
        return [json.loads(line) for file in sorted(self.log_folder.glob("*")) for line in file.read_text().splitlines()]


@pytest.fixture
def trial(tmp_path: Path) -> LogTrial:
    return LogTrial(tmp_path)


def test_a_run_has_a_line_at_its_start_and_one_at_its_end(trial: LogTrial) -> None:
    body = """
import subprocess, time
burn = "import time\\nwhile time.process_time() < 0.3: pass"
subprocess.run([sys.executable, "-c", burn], check=True)
exec(burn)
time.sleep(0.2)
sys.exit(3)"""
    trial.run(body, "check", "--name", "red_car", NN_AGENT_NAME="red_car_manager", CLAUDE_CODE_SESSION_ID="red_session")
    first, last = trial.lines
    expected = {
        "program": "trial_script.py",
        "arguments": ["check", "--name", "red_car"],
        "started_by": "red_car_manager",
        "session": "red_session",
        "started_by_run": "",
        "checkout": str(Path(str(nn.__file__)).parents[2]),
    }
    assert first == expected | {"at": first["at"], "run": first["run"]}
    assert set(last) == {"at", "run", "seconds", "cpu_seconds", "cpu_seconds_of_children", "exit_code"}
    assert (last["run"], last["exit_code"]) == (first["run"], 3)
    assert last["cpu_seconds"] >= 0.25
    assert last["cpu_seconds_of_children"] >= 0.25
    assert last["seconds"] >= 0.5
    assert all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", line["at"]) for line in (first, last))
    files = list(trial.log_folder.iterdir())
    assert {file.name for file in files} == {f"{line['at'][:10]}.jsonl" for line in (first, last)}
    assert {stat.S_IMODE(file.stat().st_mode) for file in files} == {0o600}


def test_without_an_agent_the_unit_of_the_process_started_it(trial: LogTrial) -> None:
    trial.run("")
    cgroup = Path("/proc/self/cgroup")  # a Mac has none
    assert trial.lines[0]["started_by"] == (cgroup.read_text().splitlines()[-1].rsplit("/", 1)[-1] if cgroup.exists() else "")


@pytest.mark.parametrize(
    ("session", "session_of_the_second", "is_told"),
    [("red_session", "red_session", True), ("red_session", "blue_session", False), ("", "", True)],
    ids=["same_session", "another_session", "no_session"],
)
def test_a_run_names_the_nearest_run_above_it_in_the_same_session(trial: LogTrial, session: str, session_of_the_second: str, is_told: bool) -> None:
    second = {"CLAUDE_CODE_SESSION_ID": session_of_the_second} if session_of_the_second else {}
    body = f"""
import subprocess
def start(name, **variables):
    subprocess.run(["bash", "-c", '"$@"; exit $?', "bash", sys.executable, __file__, name], env=dict(os.environ) | variables, check=True)
if len(sys.argv) == 1:
    start("second", **{second})
elif sys.argv[1] == "second":
    start("third")"""
    code, _, errors = trial.run(body, **({"CLAUDE_CODE_SESSION_ID": session} if session else {}))
    assert (code, errors) == (0, "")
    first_run, second_run, third_run = [line for line in trial.lines if "program" in line]
    assert (second_run["arguments"], third_run["arguments"]) == (["second"], ["third"])
    assert (first_run["session"], first_run["started_by_run"]) == (session, "")
    assert (second_run["session"], second_run["started_by_run"]) == (session_of_the_second, first_run["run"] if is_told else "")
    assert (third_run["session"], third_run["started_by_run"]) == (session_of_the_second, second_run["run"])


# Python's own options and the module or script, with the program and the arguments of the line.
STARTS: dict[str, tuple[list[str], str, list[str]]] = {
    "package": (["-m", "trial_tool", "now"], "trial_tool", ["now"]),
    "module": (["-m", "trial_tool.part", "now"], "trial_tool.part", ["now"]),
    "module_joined": (["-mtrial_tool.part", "now"], "trial_tool.part", ["now"]),
    "options_joined": (["-Bm", "trial_tool.part", "now"], "trial_tool.part", ["now"]),
    "option_with_a_value": (["-X", "dev", "-m", "trial_tool.part", "now"], "trial_tool.part", ["now"]),
    "option_with_a_joined_value": (["-Wignore", "-m", "trial_tool.part", "now"], "trial_tool.part", ["now"]),
    "module_with_options_like_python's": (["-m", "trial_tool.part", "-c", "now"], "trial_tool.part", ["-c", "now"]),
    "script": (["-B", "-W", "ignore", "trial_tool/part.py", "-m", "now"], "part.py", ["-m", "now"]),
}


@pytest.mark.parametrize("start", STARTS)
def test_the_program_and_its_arguments_are_told_from_pythons_options(trial: LogTrial, start: str) -> None:
    options, program, arguments = STARTS[start]
    package = trial.folder / "trial_tool"
    package.mkdir()
    for name in ("__init__.py", "__main__.py", "part.py"):
        (package / name).write_text("" if name == "__init__.py" else "import nn\n")
    subprocess.run([sys.executable, *options], env=trial.environment(), cwd=trial.folder, check=True)
    first, _ = trial.lines
    assert (first["program"], first["arguments"]) == (program, arguments)


CODE_WITHOUT_A_FILE = {
    "c": ["-c", "import nn"],
    "c_joined": ["-Bc", "import nn"],
    "c_with_arguments": ["-c", "import nn", "-m", "trial_tool"],
    "dash": ["-"],
    "stdin": [],
    "interactive": ["-i"],
}


@pytest.mark.parametrize("start", CODE_WITHOUT_A_FILE)
def test_code_without_a_file_is_not_logged(trial: LogTrial, start: str) -> None:
    command = [sys.executable, *CODE_WITHOUT_A_FILE[start]]
    subprocess.run(command, env=trial.environment(), input="import nn\n", text=True, capture_output=True, check=True)
    assert trial.lines == []


def test_what_pytest_starts_is_not_logged(trial: LogTrial) -> None:
    assert trial.run("print(1)", PYTEST_VERSION="8.0.0") == (0, "1\n", "")
    assert trial.lines == []


# Presses Ctrl-C, also where whoever started pytest has it ignored.
CTRL_C = "import signal\nsignal.signal(signal.SIGINT, signal.default_int_handler)\nos.kill(os.getpid(), signal.SIGINT)"
CAUGHT_CTRL_C = f"try:\n    exec({CTRL_C!r})\n    import time\n    time.sleep(60)\nexcept KeyboardInterrupt:\n    print('caught')"

# How a program can end, with the exit_code of its second line.
ENDS: dict[str, tuple[str, int | None]] = {
    "number": ("sys.exit(3)", 3),
    "over_255": ("sys.exit(256 + 7)", 7),
    "negative": ("sys.exit(-1)", 255),
    "none": ("sys.exit()", 0),
    "text": ("sys.exit('it failed')", 1),
    "exception": ("raise ValueError('it failed')", 1),
    "own_excepthook": ("sys.excepthook = lambda *_: print('own hook')\nraise ValueError('it failed')", 1),
    "ctrl_c": (f"{CTRL_C}\nimport time\ntime.sleep(60)", 130),
    "caught_ctrl_c": (CAUGHT_CTRL_C, None),
    "argparse": ("import argparse\nargparse.ArgumentParser(prog='trial').parse_args(['--unknown'])", 2),
    "end": ("print('done')", None),
    "raise": ("raise SystemExit(4)", None),
    "thread": ("import threading\nthread = threading.Thread(target=lambda: 1 / 0, name='worker')\nthread.start()\nthread.join()", None),
}


@pytest.mark.parametrize("end", ENDS)
def test_a_program_ends_as_without_the_log(trial: LogTrial, end: str) -> None:
    body, exit_code = ENDS[end]
    assert trial.run(body) == trial.run(body, PYTEST_VERSION="8.0.0")
    assert len(trial.lines) == 2
    assert trial.lines[1]["exit_code"] == exit_code


@pytest.mark.parametrize("body", ["os._exit(5)", "os.execvp('true', ['true'])", "os.kill(os.getpid(), 15)"], ids=["_exit", "exec", "killed"])
def test_a_run_that_cannot_end_itself_has_one_line(trial: LogTrial, body: str) -> None:
    assert trial.run(body) == trial.run(body, PYTEST_VERSION="8.0.0")
    assert ["exit_code" in line for line in trial.lines] == [False]


def test_a_run_has_its_first_line_while_it_goes_on(trial: LogTrial) -> None:
    process = trial.start("print('started', flush=True)\nimport time\ntime.sleep(60)")
    assert process.stdout
    assert process.stdout.readline() == "started\n"
    assert len(trial.lines) == 1
    process.send_signal(signal.SIGKILL)
    process.communicate(timeout=60)
    assert len(trial.lines) == 1


# Texts and tokens


def shortest(parts: Any) -> list[str]:
    """The shortest text of each alternative of a parsed regular expression."""
    texts = [""]
    for kind, value in parts:
        name = str(kind)
        if name == "LITERAL":
            endings = [chr(value)]
        elif name == "IN":
            first, characters = value[0]
            endings = ["b" if str(first) == "CATEGORY" else chr(characters if isinstance(characters, int) else characters[0])]
        elif name == "BRANCH":
            endings = [text for branch in value[1] for text in shortest(branch)]
        elif name == "SUBPATTERN":
            endings = shortest(value[-1])
        elif name == "MAX_REPEAT":
            endings = [text * value[0] for text in shortest(value[2])]
        else:
            raise ValueError(f"a part of a regular expression that this test doesn't know: {name}")
        texts = [text + ending for text in texts for ending in endings]
    return texts


def test_no_token_is_in_the_log(trial: LogTrial) -> None:
    tokens = []
    for _, shape in TOKEN_SHAPES:
        found = shortest(re._parser.parse(shape.decode()))  # type: ignore[attr-defined]
        assert found
        assert all(re.fullmatch(shape, token.encode()) for token in found)
        tokens += found
    names = [option for token in tokens for option in (f"--{token}", f"--{token}=1")]
    trial.run("", *tokens, *names, *(f"--token={token}" for token in tokens))
    counts = [f"<{len(token)} characters>" for token in tokens]
    assert trial.lines[0]["arguments"] == [*counts, *(f"<{len(name)} characters>" for name in names), *(f"--token={count}" for count in counts)]


def test_long_values_and_texts_are_only_counted(trial: LogTrial) -> None:
    shown = {
        "a" * 30: "a" * 30,
        "a" * 31: "<31 characters>",
        "two words": "<9 characters>",
        "two\nlines": "<9 characters>",
        "": "",
        "é" * 30: "é" * 30,
        f"--body={'a' * 30}": f"--body={'a' * 30}",
        f"--body={'a' * 31}": "--body=<31 characters>",
        "--body=two words": "--body=<9 characters>",
        "--body=x=two words": "--body=<11 characters>",
        "--two words": "<11 characters>",
        f"--{'a' * 28}=1": f"--{'a' * 28}=1",
        f"--{'a' * 31}=1": "<35 characters>",
    }
    trial.run("", *shown)
    assert trial.lines[0]["arguments"] == list(shown.values())


def test_a_text_that_looks_like_an_option_is_not_in_the_log(trial: LogTrial) -> None:
    trial.run("", "--dashes begin this secret sentence=yes", "- a secret sentence", "a secret sentence=yes")
    assert "secret" not in json.dumps(trial.lines)


# Whatever goes wrong with the log, the program goes on


def make_the_log_impossible(trial: LogTrial, hindrance: str) -> None:
    if hindrance == "home_not_writable":
        trial.home.chmod(0o500)
    elif hindrance == "no_home_folder":
        trial.home.rmdir()
        trial.home.write_text("")
    elif hindrance == "file_in_place_of_the_folder":
        trial.log_folder.parent.mkdir(parents=True)
        trial.log_folder.write_text("")
    else:
        trial.log_folder.mkdir(parents=True)
        trial.log_folder.chmod(0o500)


@pytest.mark.parametrize(
    ("hindrance", "end"),
    [("home_not_writable", "number"), ("no_home_folder", "exception"), ("file_in_place_of_the_folder", "number"), ("folder_not_writable", "exception")],
)
def test_a_log_that_cannot_be_written_changes_nothing(trial: LogTrial, hindrance: str, end: str) -> None:
    make_the_log_impossible(trial, hindrance)
    body = f"print('working')\n{ENDS[end][0]}"
    assert trial.run(body) == trial.run(body, PYTEST_VERSION="8.0.0")


def test_an_argument_that_is_no_text_changes_nothing(trial: LogTrial) -> None:
    body = "print(ascii(sys.argv[1:]))\nsys.exit(3)"
    assert trial.run(body, b"caf\xe9") == trial.run(body, b"caf\xe9", PYTEST_VERSION="8.0.0")


BROKEN = {
    "syntax": "def (",
    "exception": "raise RuntimeError('broken')",
    "no_function": "",
    "function_fails": "def log_this_run(*_, **__):\n    raise RuntimeError('broken')",
}


@pytest.mark.parametrize("broken", BROKEN)
def test_a_broken_program_run_log_stops_no_program(trial: LogTrial, broken: str) -> None:
    package, copy = Path(str(nn.__file__)).parent, trial.folder / "copy/nn"
    (copy / "common").mkdir(parents=True)
    for name in ("__init__.py", "common/__init__.py"):
        if (package / name).exists():
            shutil.copy(package / name, copy / name)
    (copy / "common/program_run_log__common.py").write_text(BROKEN[broken])
    code, output, errors = trial.run("print(nn.__file__)\nsys.exit(3)", PYTHONPATH=str(copy.parent))
    assert (code, output, errors) == (3, f"{copy / '__init__.py'}\n", "")


def test_lines_of_many_programs_never_mix(trial: LogTrial) -> None:
    arguments = [f"{number:030}" for number in range(400)]  # more than 4,096 bytes a line
    start = str(time.time() + 2)
    body = f"import time\ntime.sleep(max(0, {start} - time.time()))\nsys.exit(0)"  # so that the last lines come at the same moment
    processes = [trial.start(body, *arguments) for _ in range(30)]
    assert {process.wait(timeout=60) for process in processes} == {0}
    for process in processes:
        process.communicate()
    lines = trial.lines
    runs = [line["run"] for line in lines if "arguments" in line]
    assert len(set(runs)) == len(processes)
    assert sorted(runs) == sorted(line["run"] for line in lines if "exit_code" in line)
    assert all(line["arguments"] == arguments for line in lines if "arguments" in line)
    assert sum(file.stat().st_size for file in trial.log_folder.iterdir()) > 30 * 4096
