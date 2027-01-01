"""Run only the tests that this worktree's changes can affect.

Usage, from the top directory of the worktree whose changes you want to test (not with --project, which would run another checkout's code):
    uv run python -m nn.test_systems.affected_tests_run [--base REF] [--dry-run] [--passed_too] [--then-others] [-- PYTEST_OPTIONS]

The changes are everything that differs from the commit where the branch left --base (origin/main): commits, uncommitted edits and new files.

A test file is selected if it changed, or if it reaches a changed file through any chain of these links, which are read from the text of
NN's Python files:
  - it imports a module, or names one in full, such as nn.common.prompt_file__common in a python -m command. The packages above it count too;
  - in a tests/ directory, it names only the start of a module, such as f"nn.operations.maintenance.{command}": it links to all that fit;
  - it names a file, such as "judge__prompt.md", in whatever directory. A README.md or SKILL.md, which many directories
    have, counts only when it was added or deleted, and only if its whole path is named, such as .agents/skills/merge/SKILL.md;
  - a conftest.py stands in its directory or above it;
  - a mini-agent's setup file (*__mini_agent_setup.json) names a file that isn't a page, such as its prompt.

A test that goes through NN's whole code (reads_all_code), such as one that checks each call of a function, is selected after a change of any Python
file in src/nn that is no test.

All tests run when a changed file sets up every test (is_setup_of_all_tests), or when no test reaches it and it isn't known to be harmless
(is_untested_by_design): then the links may have missed something. Other names that code puts together while it runs aren't seen, so
all_tests_timer_run still runs every test on main, every few hours. Before a merge, only the affected ones run.

A file in src/nn that was added or deleted, and that no test reaches, is harmless too. If a test used it before, or uses it now, a link on the
way to it is gone or new, so a file on that way changed as well, and that file selects the test. Links are read only from Python files
and setup files, so a file of another kind that names an added or deleted file counts as changed too. A test that lists
another folder isn't seen when a new file that nothing names appears there; only the run of every test on main shows it, after the merge.
nn_gdocs is a uv project of its own, so a change there, or to a file of NN that it links to, runs its own tests.

In a linked worktree, as agents have, a test file that has passed is left out until something that it depends on changes (passed_tests_memory.py).
--passed_too runs it all the same. The merge gate and GitHub test in a clone, which has no such memory.

With --then-others, every test runs once, but the affected ones first, so that a failure there shows early.

All this is for NN itself, whose project_settings.json has the test_selection NN_tests_by_links. In a project where it is "all", the command
chooses nothing and runs every test command of that file (project_tests_run.py). There it is started with --project ~/NN.

Why not record which code each test runs, as pytest-testmon does: such a record misses the programs that a test starts and the files it
reads that aren't Python, and would then silently select nothing.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path, PurePosixPath

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.project_settings__common import PROJECT_SETTINGS_FILE_NAME, ProjectSettings, ProjectSettingsError, parse_project_settings
from nn.test_systems.affected_tests_run.passed_tests_memory import (
    PASSED_TESTS_FILE_NAME,
    read_passed_tests,
    read_test_states,
    record_test_run,
    runs_every_test,
)
from nn.test_systems.affected_tests_run.project_tests_run import CommandRunner, run_project_command, run_project_tests
from nn.test_systems.test_temp_folder__common import find_test_memory_folder

AFFECTED_TESTS_TOOL_NAME = "affected_tests_run"
AFFECTED_TESTS_EXIT_CODES = {"passed": 0, "nothing_to_run": 0, "planned": 0, "failed": 1}
AFFECTED_TESTS_MAX_PROCESSES = 6  # more gain little on ned-box, and agents need the other CPUs (fast_test_runs__HLD)
AFFECTED_TESTS_LIMIT_S = 1200
AFFECTED_TESTS_SLOW_S = 120  # all of NN's and nn_gdocs' tests take about 60 to 80 seconds
FAILED_TESTS_SHOWN_MAX = 20
DEFAULT_BASE = "origin/main"
NN_GDOCS_PROJECT = "src/nn/tools/gdocs_tools/nn_gdocs"

MODULE_NAME = re.compile(r"\bnn(?:\.\w+)+")
MODULE_NAME_START = re.compile(r"\b(nn\.[\w.]*)\{|\b(nn\.[\w.]*\.)[\"']")
FILE_NAME = re.compile(r"[\w.-]*\w\.\w+")
SETUP_FILE_ENDING = "__mini_agent_setup.json"
SHARED_PAGE_NAMES = {"README.md", "SKILL.md"}
SHARED_FILE_NAMES = {"__init__.py", "__main__.py", "conftest.py"} | SHARED_PAGE_NAMES  # each of many directories has one

Runner = Callable[..., subprocess.CompletedProcess]
Turn = Callable[[], AbstractContextManager[None]]


class AffectedTestsError(Exception):
    """The changes couldn't be read, or the tests couldn't be run."""


def is_test(path: str) -> bool:
    """Whether a plain uv run pytest in NN would collect this file."""
    return path.startswith("src/") and path.endswith("__test.py") and not path.startswith(f"{NN_GDOCS_PROJECT}/")


def is_code(path: str) -> bool:
    return path.startswith("src/nn/") and path.endswith(".py") and "/tests/" not in path and not path.endswith("_test.py")


def reads_all_code(text: str) -> bool:
    """Whether a function of this test file goes through all of NN's code: from the folder of the package nn, it walks the folders below."""
    functions = re.split(r"^(?=\S)", text, flags=re.MULTILINE)
    return any("nn.__file__" in function and re.search(r"\bos\.walk\(|\.r?glob\(", function) for function in functions)


def is_setup_of_all_tests(path: str) -> bool:
    return path in ("pyproject.toml", "uv.lock", ".python-version", "src/conftest.py", "src/nn/conftest.py") or path.startswith(".github/")


def is_untested_by_design(path: str) -> bool:
    """Files that no test needs to reach: pages, systemd's job files, and code that pytest never collects or that has tests of its own."""
    return is_page(path) or path.endswith((".service", ".timer", "__outside_dependency_test.py")) or path.startswith(("experiments/", f"{NN_GDOCS_PROJECT}/"))


def is_page(path: str) -> bool:
    return path.endswith(".md") and not path.endswith("__prompt.md")


def read_imports(path: str, text: str) -> set[str]:
    """The full names that from ... import statements bring in. MODULE_NAME finds plain imports, and all there is in a file with a syntax error."""
    try:
        nodes = [node for node in ast.walk(ast.parse(text)) if isinstance(node, ast.ImportFrom)]
    except (SyntaxError, ValueError):
        return set()
    names = set()
    for node in nodes:
        above = PurePosixPath(path.removeprefix("src/")).parts[: -node.level] if node.level else ()  # one dot is the file's own package
        package = ".".join([*above, *filter(None, [node.module])])
        names |= {f"{package}.{alias.name}" for alias in node.names}
    return names


def read_links(sources: Mapping[str, str], files: Iterable[str]) -> dict[str, set[str]]:
    """For each Python or setup file, the files that it imports or names. sources maps its path to its text; files are all that a link can lead to."""
    modules: dict[str, str] = {}
    by_name = defaultdict(set)
    for path in files:
        by_name[PurePosixPath(path).name].add(path)
        if path.endswith(".py"):
            modules[path.removeprefix("src/").removesuffix(".py").removesuffix("/__init__").replace("/", ".")] = path
    unusual_names = [name for name in by_name if "." in name and not FILE_NAME.fullmatch(name)]  # such as one with a space
    links = {}
    for path, text in sources.items():
        found = {str(folder / "conftest.py") for folder in PurePosixPath(path).parents} & by_name["conftest.py"]
        names = set(MODULE_NAME.findall(text))
        names |= read_imports(path, text)
        if "/tests/" in path:
            for start in {"".join(groups) for groups in MODULE_NAME_START.findall(text)}:
                found |= {file for module, file in modules.items() if module.startswith(start) and not is_test(file)}
        for name in names:
            while name:
                found |= {modules[module] for module in (name, f"{name}.__main__") if module in modules}
                name = name.rpartition(".")[0]
        for name in set(FILE_NAME.findall(text)) - SHARED_FILE_NAMES:
            found |= by_name.get(name, set())
        for name in unusual_names:
            if name in text:
                found |= by_name[name]
        if path.endswith(SETUP_FILE_ENDING):  # the pages that a mini-agent gets decide no test
            found = {file for file in found if not is_page(file)}
        links[path] = found - {path}
    return links


def find_reached(start: str, links: Mapping[str, set[str]]) -> set[str]:
    reached, waiting = {start}, [start]
    while waiting:
        new = links.get(waiting.pop(), set()) - reached
        reached |= new
        waiting += new
    return reached


def select_affected_tests(
    changed: Iterable[str], sources: Mapping[str, str], files: Iterable[str], files_before: Iterable[str], other_texts: Mapping[str, str]
) -> tuple[dict[str, set[str]], list[str]]:
    """The affected test files, each with the files whose content it depends on, and why all are affected (empty when only some are).

    files_before are the files at the commit that the changes are counted from. other_texts maps each file that isn't Python, and that a test may
    need to reach, to its text.
    """
    changed = set(changed)
    added_or_deleted = changed - (set(files) & set(files_before))
    names = {PurePosixPath(path).name for path in added_or_deleted} - SHARED_FILE_NAMES
    naming = {path for path, text in other_texts.items() if any(name in text for name in names)}
    shared_pages = {path for path in added_or_deleted if PurePosixPath(path).name in SHARED_PAGE_NAMES}
    naming |= {path for path, text in {**sources, **other_texts}.items() if any(page in text for page in shared_pages)}
    setups = {path: text for path, text in other_texts.items() if path.endswith(SETUP_FILE_ENDING)}
    links = read_links({**sources, **setups}, {*files, *changed})  # a deleted file can still be named
    reached = {test: find_reached(test, links) for test in sources if is_test(test)}
    needed_by_all = set(files).difference(*reached.values())
    needed_by_all = {path for path in needed_by_all if not (is_test(path) or is_untested_by_design(path))} | set(filter(is_setup_of_all_tests, files))

    def affects_all_tests(path: str) -> bool:
        """An added file that no test reaches affects none of them yet. But a test that lists its folder depends on it, so it is in needed_by_all."""
        harmless = is_test(path) or is_untested_by_design(path) or (path in added_or_deleted and path.startswith("src/nn/"))
        return is_setup_of_all_tests(path) or not (harmless or any(path in files_reached for files_reached in reached.values()))

    everything = [
        f"{path} sets up every test" if is_setup_of_all_tests(path) else f"no test imports or names {path}, so it isn't known which tests it affects"
        for path in sorted(changed)
        if affects_all_tests(path)
    ]
    # Only now, because a file that no other test reaches must still select every test.
    code = {path for path in {*files, *changed} if is_code(path)}
    reached |= {test: reached[test] | code for test in reached if reads_all_code(sources[test])}
    affected = sorted(test for test, files_reached in reached.items() if everything or files_reached & (changed | naming))
    return {test: reached[test] | needed_by_all for test in affected}, everything


def git(root: Path, run: Runner, *arguments: str) -> list[str]:
    """The paths, or the one line, that git prints."""
    try:
        completed = run(["git", "-C", str(root), *arguments], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise AffectedTestsError(f"git {arguments[0]} failed to run: {error}") from error
    if completed.returncode != 0:
        raise AffectedTestsError(f"git {' '.join(arguments)} in {root} exited {completed.returncode}: {completed.stderr.strip()[-300:]}")
    return [part for part in completed.stdout.replace("\n", "\0").split("\0") if part]


def find_files_linked_into_nn_gdocs(root: Path, paths: Iterable[str]) -> set[str]:
    """The files of NN that nn_gdocs, which can't import nn, uses through a symlink, also those that were deleted."""
    links = [root / path for path in paths if path.startswith(f"{NN_GDOCS_PROJECT}/") and (root / path).is_symlink()]
    return {os.path.relpath(link.resolve(), root) for link in links}


def find_memory_file(root: Path, run: Runner) -> Path | None:
    """Where the worktree remembers its passed tests; None in a checkout that isn't a linked worktree, such as the merge gate's and GitHub's."""
    own, shared = (Path(root, folder).resolve() for folder in git(root, run, "rev-parse", "--git-dir", "--git-common-dir"))
    return None if own == shared else own / PASSED_TESTS_FILE_NAME


def read_project_settings(root: Path) -> ProjectSettings:
    try:
        return parse_project_settings((root / PROJECT_SETTINGS_FILE_NAME).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ProjectSettingsError) as error:
        raise AffectedTestsError(f"the settings of the project in {root} can't be used: {error}") from error


def is_code_of(root: Path, code: Path) -> bool:
    """Whether code belongs to the checkout at root, and not to another one inside its folder."""
    return next((folder for folder in code.resolve().parents if (folder / ".git").exists()), None) == root


def run_pytest(pytest: list[str], arguments: list[str], folder: Path, run: Runner) -> tuple[str, list[str]]:
    """passed or failed, and the names of the failed tests. The tests' output goes to stderr, because stdout holds only this tool's result."""
    # Runs that share pytest's usual folder in /tmp can delete each other's files.
    try:
        with tempfile.TemporaryDirectory(prefix="nn-affected-tests-", dir=find_test_memory_folder(), ignore_cleanup_errors=True) as temporary:
            cache = Path(temporary) / "cache"  # the worktree's own one also names tests that failed in earlier runs
            environment = {**os.environ, "PYTEST_DEBUG_TEMPROOT": temporary}
            command = [*pytest, "-o", f"cache_dir={cache}", *arguments]
            code = run(command, cwd=folder, env=environment, stdout=sys.stderr, timeout=AFFECTED_TESTS_LIMIT_S).returncode
            record = cache / "v/cache/lastfailed"
            failed_tests = list(json.loads(record.read_text(encoding="utf-8"))) if code and record.exists() else []
    except (OSError, subprocess.TimeoutExpired) as error:
        raise AffectedTestsError(f"pytest in {folder} didn't finish: {error}") from error
    if code not in (0, 1, 2):  # with -x, pytest-xdist exits 2 at the first failure
        raise AffectedTestsError(f"pytest in {folder} exited {code}, so there is no verdict: its output above says why")
    return "failed" if code else "passed", failed_tests


def run_affected_tests(
    root: Path, base: str, pytest_options: Sequence[str], run: Runner, turn: Turn, *, dry_run: bool, passed_too: bool, then_others: bool
) -> dict:
    start = git(root, run, "merge-base", base, "HEAD")[0]
    changed = git(root, run, "diff", "--name-only", "--no-renames", "-z", start)
    changed += git(root, run, "ls-files", "--others", "--exclude-standard", "-z")
    paths = {*git(root, run, "ls-files", "-z"), *changed}
    files = [path for path in paths if (root / path).is_file()]
    texts = {path: (root / path).read_text(encoding="utf-8", errors="replace") for path in files if path.endswith(".py") or not is_untested_by_design(path)}
    sources = {path: text for path, text in texts.items() if path.endswith(".py")}
    other_texts = {path: text for path, text in texts.items() if path not in sources}
    files_before = git(root, run, "ls-tree", "-r", "-z", "--name-only", "--full-tree", start)
    needed_files, everything = select_affected_tests(changed, sources, files, files_before, other_texts)
    tests = list(needed_files)
    nn_gdocs_files = {path for path in files if path.startswith(f"{NN_GDOCS_PROJECT}/")} | find_files_linked_into_nn_gdocs(root, paths)
    nn_gdocs = any(path.startswith(f"{NN_GDOCS_PROJECT}/") or path in nn_gdocs_files for path in changed)

    symlinks = [f"{path} -> {os.readlink(root / path)}" for path in paths if (root / path).is_symlink()]

    def read_states() -> dict[str, str]:
        states = read_test_states(root, needed_files, [*files, *symlinks])  # files leaves out a link to a folder
        return states | read_test_states(root, {"nn_gdocs": nn_gdocs_files}, ()) if nn_gdocs else states

    memory_file = find_memory_file(root, run)
    whole_files = runs_every_test(pytest_options)
    states = read_states() if memory_file else {}
    passed = read_passed_tests(memory_file) if memory_file and whole_files and not (passed_too or then_others) else {}
    passed_before = {test for test, state in states.items() if passed.get(test) == state}
    tests_to_run = [test for test in tests if test not in passed_before]
    output = {
        "output_state": "nothing_to_run",
        "dry_run": dry_run,
        "base_sha": start,
        "changed_file_count": len(set(changed)),
        "all_tests": bool(everything),
        "test_files": tests,
        "passed_before_count": len(tests) - len(tests_to_run),
        "nn_test_file_count": sum(map(is_test, files)),
        "nn_gdocs_tests": nn_gdocs,
        "reasons": everything,
    }
    others = then_others and len(tests) < output["nn_test_file_count"]  # without this, pytest would fail for want of a test
    if not tests and not nn_gdocs and not then_others:
        return output
    if dry_run:
        return output | {"output_state": "planned", "would_run": tests_to_run + ["nn_gdocs"] * (nn_gdocs and "nn_gdocs" not in passed_before)}
    # A few files start faster in fewer processes, but where all tests run anyway, one slow file would hold up the rest.
    processes = str(AFFECTED_TESTS_MAX_PROCESSES if then_others else min(AFFECTED_TESTS_MAX_PROCESSES, len(tests_to_run)))
    # The tests are always named, so a path among the options only adds to them, and named first, so an option without its value can't take one:
    # pytest would empty the folder that --basetemp names.
    paths = ["src"] if everything and tests_to_run == tests else tests_to_run
    nn_pytest = [sys.executable, "-m", "pytest"]
    nn_options = ["-q", "-n", processes]
    nn_gdocs_run = (["uv", "run", "--frozen", "pytest"], ["-q", "src", "tests", *pytest_options], root / NN_GDOCS_PROJECT)
    commands = {}
    if tests_to_run:
        commands["nn"] = (nn_pytest, [*nn_options, *paths, *pytest_options], root)
    if nn_gdocs and "nn_gdocs" not in passed_before:
        commands["nn_gdocs"] = nn_gdocs_run
    affected = set(commands)
    if others:
        commands["nn_others"] = (nn_pytest, [*nn_options, "src", *(f"--ignore={test}" for test in tests), *pytest_options], root)
    if then_others and not nn_gdocs:
        commands["nn_gdocs"] = nn_gdocs_run
    left_out = {"nn": bool(tests) and not tests_to_run, "nn_gdocs": "nn_gdocs" in passed_before}
    results = {name: "passed_before" for name, is_left_out in left_out.items() if is_left_out} | dict.fromkeys(commands, "not_run")
    output["results"] = results
    output["warnings"] = []
    output["failed_test_count"] = 0
    output["failed_tests"] = []
    with turn() if commands else nullcontext():
        started = time.monotonic()
        for name, (pytest, arguments, directory) in commands.items():
            if name not in affected and "failed" in results.values():
                break
            try:
                results[name], failed_tests = run_pytest(pytest, arguments, directory, run)
            except AffectedTestsError as error:
                results[name] = "error"
                return output | {"output_state": "error", "reasons": [str(error), *everything]}
            output["failed_test_count"] += len(failed_tests)
            output["failed_tests"] += [f"{NN_GDOCS_PROJECT}/{test}" if name == "nn_gdocs" else test for test in sorted(failed_tests)]
            output["failed_tests"] = output["failed_tests"][:FAILED_TESTS_SHOWN_MAX]
            if memory_file and name in affected and (whole_files or results[name] == "failed"):
                now = read_states()  # what changed while the tests ran may not be what they saw
                unchanged = {test: states[test] for test in (tests_to_run if name == "nn" else [name]) if now[test] == states[test]}
                record_test_run(memory_file, unchanged, passed=results[name] == "passed")
        seconds = time.monotonic() - started
    if seconds > AFFECTED_TESTS_SLOW_S:
        output["warnings"].append(
            f"the tests took {seconds:.0f} seconds, and even all of them normally take under {AFFECTED_TESTS_SLOW_S}, so too many test runs at once may be "
            "slowing each other down. If this held up your work, tell test_systems_manager when it happened and how long the tests took. "
            "If not, do nothing."
        )
    return output | {"output_state": "failed" if "failed" in results.values() else "passed"}


def build_affected_tests_run_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=AFFECTED_TESTS_TOOL_NAME,
        prog=f"uv run python -m nn.test_systems.{AFFECTED_TESTS_TOOL_NAME}",
        usage="%(prog)s [-h] [--base REF] [--dry-run] [--passed_too] [--then-others] [-- PYTEST_OPTIONS]",
        description=(
            "Exit 0 if the tests that this worktree's changes can affect passed, or there are none; 1 if one failed; 2 if it couldn't tell. "
            "With --then-others, exit 0 only if all the other tests passed too. "
            "Run it from the worktree's top directory. It chooses the tests itself, so it takes no paths; options for pytest go after --. It runs all tests when it can't tell which ones a change affects. "
            "In a linked worktree, it leaves out the tests that have passed there if nothing that they depend on has changed since, "
            "and passed_before_count says how many test files that were. "
            f"failed_tests names the failed tests, at most {FAILED_TESTS_SHOWN_MAX}, and failed_test_count says how many failed. "
            f"In a project other than NN, start it with uv run --project ~/NN: it runs every test command in the project's {PROJECT_SETTINGS_FILE_NAME}, "
            "and takes no option but --dry-run."
        ),
    )
    parser.add_argument("--base", metavar="REF", help=f"count the changes since the branch left this commit (default: {DEFAULT_BASE})")
    parser.add_argument("--dry-run", action="store_true", help="say which test files would run, and run none")
    parser.add_argument(
        "--passed_too", action="store_true", help="also run the tests that passed before in this worktree and depend on nothing that changed since"
    )
    parser.add_argument("--then-others", action="store_true", help="if the affected tests pass, run all the other tests too, those of nn_gdocs included")
    return parser


def main(
    arguments: Sequence[str],
    folder: Path | None = None,
    code: Path | None = None,
    run: Runner = subprocess.run,
    turn: Turn = nullcontext,
    run_command: CommandRunner = run_project_command,
) -> int:
    """folder is where the command is run (the current directory), code is this module's own file, and run stands in for subprocess.run.
    turn() is a context manager in which the tests run; it may first wait (test_run_turn.py). run_command runs a test command of another project."""
    arguments = list(arguments)
    split = arguments.index("--") if "--" in arguments else len(arguments)
    options = build_affected_tests_run_parser().parse_args(arguments[:split])  # a path here is refused: it would replace the tests to run
    pytest_options = arguments[split + 1 :]
    try:
        root = Path(git(folder or Path.cwd(), run, "rev-parse", "--show-toplevel")[0]).resolve()
        settings = read_project_settings(root)
        if settings.test_selection == "all":
            if options.base is not None or options.passed_too or options.then_others or "--" in arguments:
                raise AffectedTestsError(f"in {root}, only --dry-run is allowed: its test_selection is all, so every test command runs, and as it is written")
            if options.dry_run:
                commands = [{"folder": folder, "command": command} for folder, command in settings.tests]
                output = {"output_state": "planned", "dry_run": True, "reasons": [], "would_run": commands}
            else:
                output = run_project_tests(root, settings.tests, run_command, turn)
            return print_tool_output(AFFECTED_TESTS_TOOL_NAME, output, AFFECTED_TESTS_EXIT_CODES)
        if not is_code_of(root, code or Path(__file__)):
            raise AffectedTestsError(
                f"this code isn't the one in {root}, so its tests would check another checkout. Run this instead: "
                f"cd {root} && uv run python -m nn.test_systems.{AFFECTED_TESTS_TOOL_NAME}"
            )
        output = run_affected_tests(
            root,
            DEFAULT_BASE if options.base is None else options.base,
            pytest_options,
            run,
            turn,
            dry_run=options.dry_run,
            passed_too=options.passed_too,
            then_others=options.then_others,
        )
    except Exception as error:  # noqa: BLE001 - an uncaught exception would exit 1, which means that a test failed
        output = {"output_state": "error", "reasons": [str(error) or type(error).__name__]}
    return print_tool_output(AFFECTED_TESTS_TOOL_NAME, output, AFFECTED_TESTS_EXIT_CODES)


if __name__ == "__main__":
    print(f"{AFFECTED_TESTS_TOOL_NAME}: run uv run python -m nn.test_systems.{AFFECTED_TESTS_TOOL_NAME} instead", file=sys.stderr)
    sys.exit(2)
