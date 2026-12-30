"""The reminder to try a text on its kept cases (prose_review__contract, section 1, Kept cases): the cases, and what the reminder's commands do."""

import shlex
import subprocess
from pathlib import Path

NEW_TEXT = 'A line of the mended text.\n\n  "$HOME" and `it\'s` stay as they are: 100% \\n\nIts last line.\n'  # what the fake nn-gdocs prints
OLD_TEXT = "The text before it was mended.\n" * 20
NN_GDOCS = """#!/bin/sh
printf '%s\\n' "$@" > '{folder}/arguments'
cat '{folder}/new_text'
"""


def keep_cases(home, *titles):
    """Creates the folder of kept cases, with a file for each title. The tool may not open a file, so none holds JSON. Returns the files."""
    folder = home / ".local/state/nn-agents/prose_review_system_manager/misled_text_cases"
    folder.mkdir(parents=True)
    files = [folder / f"{title}__agent_eval.json" for title in titles]
    for file in files:
        file.write_text("not JSON", encoding="utf-8")
    return files


def read_of(doc, account):
    """What nn-gdocs must be given to print the whole new text of a doc."""
    return ["read", doc], {"--account": account, "--format": "text", "--pending_suggestions": "apply"}


def sort_arguments(arguments):
    """The arguments without options, and the options with their values, whose order doesn't matter."""
    plain, options, words = [], {}, iter(arguments)
    for word in words:
        if word.startswith("--"):
            name, is_joined, value = word.partition("=")
            options[name] = value if is_joined else next(words, None)
        else:
            plain.append(word)
    return plain, options


def run_line(line, folder, old_text):
    """Runs one line in a shell, in an empty folder, or in one whose temp/tried_text.md holds old_text. Returns what that file then holds, and what
    nn-gdocs was given."""
    programs, start = folder / "programs", folder / "start"
    for new in (programs, start):
        new.mkdir(parents=True)
    (folder / "new_text").write_text(NEW_TEXT, encoding="utf-8")
    (programs / "nn-gdocs").write_text(NN_GDOCS.format(folder=folder), encoding="utf-8")
    (programs / "nn-gdocs").chmod(0o755)
    saved, arguments = start / "temp/tried_text.md", folder / "arguments"
    if old_text is not None:
        saved.parent.mkdir()
        saved.write_text(old_text, encoding="utf-8")
    env = {"PATH": f"{programs}:/usr/bin:/bin", "HOME": str(folder)}
    subprocess.run(["bash", "-c", line], check=False, cwd=start, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    given = sort_arguments(arguments.read_text(encoding="utf-8").splitlines()) if arguments.exists() else None
    return saved.read_text(encoding="utf-8") if saved.exists() else None, given


def saving_lines(steps, folder):
    """The lines of steps_after_the_read that save a text as temp/tried_text.md, by the number of the line: the text and what nn-gdocs was given.

    Each line that names the file is run twice, without the file and with an old one there. A line that changes nothing is prose. One that does
    something else the second time gives both, so it equals nothing that a test expects."""
    found = {}
    for number, line in enumerate(steps.splitlines()):
        if "tried_text.md" in line:
            first = run_line(line, folder / f"line_{number}_new", None)
            second = run_line(line, folder / f"line_{number}_old", OLD_TEXT)
            if (first, second) != ((None, None), (OLD_TEXT, None)):
                assert "`" not in line, "a command stands on its line without anything else"
                found[number] = first if first == second else (first, second)
    return found


def trying_line(steps, cases_file):
    """The number of the one line that tries temp/tried_text.md on the kept cases."""
    [(number, line)] = [(number, line) for number, line in enumerate(steps.splitlines()) if "agent_eval_run" in line]
    assert shlex.split(line) == ["uv", "run", "python", "-m", "nn.test_systems.agent_eval_run", str(Path(cases_file).absolute()), "--runs", "3"]
    return number
