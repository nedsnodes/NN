"""Find text of the user's private projects in what is about to leave NN for a public place.

The private projects of a machine are listed in ~/.config/nn-agents/private_projects.json, which external_projects_manager keeps:
    {"projects": [{"names": ["EXAMPLE"], "folders": ["~/Projects/EXAMPLE"], "false_alarms": ["a text that says nothing about the project"]}]}
A project may also have "repos": ["OWNER/REPO"], its own repos on GitHub, to which gh may write unchecked (gh_private_project_check.py).
A machine without that file has no private projects, and there nothing is found. The file, the names and the projects' text never go into this repo.

What counts, compared without regard to case, spaces and punctuation:
  - name: one of the project's names, also inside a longer word or a web address, or broken over two lines;
  - file name: a longer file name of the project, with its extension, or without it if it has four words or more;
  - copied words: WINDOW_WORDS words in a row from one of its files, WINDOW_CHARACTERS characters or more, not counting digits;
  - long identifier: an unbroken word of LONG_WORD_CHARACTERS characters or more, such as a key;
  - coordinates: two in a row, each from 10 to 180 without its sign, within about 100 m of a point of one of its tracks;
  - copied file: an exact copy of one of its files.
Lock files aren't read, because they name only other people's packages. What is already on NN's main (~/NN) doesn't count, because that is public,
nor what a text in false_alarms holds. There are two exceptions: a name always counts, and false_alarms can't clear a copied file. For these,
external_projects_manager changes the names or the folders. The check can't see the project's facts in someone's own words, code that was
translated or renamed, or a picture of the app.

    python3 private_project_check.py [--show_sources] < RECORDS
RECORDS has one JSON object per line: {"place": PLACE, "text": TEXT}, or {"place": PLACE, "blob": ID} for a file that Git stores under that ID.
It prints one JSON object: output_state, reasons (what to tell the agent) and places (each PLACE where something was found). Exit 0 if it found
nothing, 1 if it found something, 2 if it could not tell. The reasons name the kind and the place, never the text itself. --show_sources adds
the project's file that it is from, for external_projects_manager to judge a false alarm. git_hook_check runs this before each push, and
gh_private_project_check uses it before gh writes. It is stdlib only and runs on the Mac's own python3 (3.9).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import pickle
import re
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Iterator
from functools import cached_property
from pathlib import Path
from typing import Any, NamedTuple

PRIVATE_PROJECTS_FILE = Path(".config") / "nn-agents" / "private_projects.json"  # under the home folder
CACHE_FILE = Path(".cache") / "private_project_check" / "files.pickle"  # under the home folder; the hourly backup leaves ~/.cache out
WINDOW_WORDS = 8
WINDOW_CHARACTERS = 40
LONG_WORD_CHARACTERS = 20
FILE_NAME_CHARACTERS = 12  # of the name without its extension; shorter ones are too common
COPIED_FILE_BYTES = 200  # a smaller file can be the same by chance
SKIPPED_FOLDERS = {".git", ".venv", "__pycache__", "dist", "node_modules"}
LOCK_FILE = re.compile(r"package-lock\.json|npm-shrinkwrap\.json|pnpm-lock\.yaml|.+\.lockb?")
WORD = re.compile(r"[^\W_]+")
LETTERS = re.compile(r"[^\W\d_]+")  # without digits, or each point of a track would be new words
LONG_WORD = re.compile(rf"(?<![\w-])[\w-]{{{LONG_WORD_CHARACTERS},}}(?![\w-])")
COORDINATE = re.compile(r"(?<![\w.])-?\d{1,3}\.\d{3,}(?!\w|\.\d)")  # a full stop may follow
WRITTEN_WHITESPACE = re.compile(r"\\[nrt]")  # a line break or tab as JSON and program strings write it
MAX_FINDINGS_SHOWN = 20


class PrivateProjectCheckError(Exception):
    """Nobody can say whether a text is private; the message says what to do."""


class Finding(NamedTuple):
    kind: str
    key: Any  # what was found, in the form that it is compared in
    place: str  # where in the text that was checked
    source: str  # the private project's file


def without_written_whitespace(text: str) -> str:
    """The text with a space for each written \\n, \\r and \\t, whose letter would otherwise start the next word."""
    return WRITTEN_WHITESPACE.sub(" ", text)


def words_of(text: str) -> tuple[str, ...]:
    return tuple(WORD.findall(text.lower()))


def blob_id(content: bytes) -> str:
    """The ID under which Git stores a file with this content."""
    return hashlib.sha1(b"blob %d\0" % len(content) + content, usedforsecurity=False).hexdigest()


def coordinate_cell(first: float, second: float) -> tuple[int, int]:
    """The pair in whole thousandths of a degree, about 100 m, rounded down. Numbers up to one apart then differ by at most one."""
    return math.floor(round(first * 1000, 6)), math.floor(round(second * 1000, 6))  # the inner round takes out floating-point noise


def nearby_cells(first: float, second: float) -> Iterator[tuple[int, int]]:
    """The cells of a pair and its neighbors, in either order, since GPX writes latitude first and GeoJSON longitude."""
    a, b = coordinate_cell(first, second)
    for up in (0, -1, 1):
        for right in (0, -1, 1):
            yield a + up, b + right
            yield b + right, a + up


class TextStream:
    """Reads lines in order and gives what each one completes: a sentence or a pair of coordinates may go on in the next line."""

    def __init__(self) -> None:
        self.words: list[str] = []
        self.coordinate: float | None = None

    def windows(self, line: str) -> Iterator[str]:
        for word in LETTERS.findall(line.lower()):
            self.words = [*self.words[1 - WINDOW_WORDS :], word]
            window = " ".join(self.words)
            if len(self.words) == WINDOW_WORDS and len(window) >= WINDOW_CHARACTERS:
                yield window

    def coordinate_pairs(self, line: str) -> Iterator[tuple[float, float]]:
        for number in map(float, COORDINATE.findall(line)):
            is_coordinate = 10 <= abs(number) <= 180  # ordinary decimals are mostly smaller, and no place in the US is
            if is_coordinate and self.coordinate is not None:
                yield self.coordinate, number
            self.coordinate = number if is_coordinate else None


class FileText(NamedTuple):
    """What one file holds that counts. windows and the rest are empty for a file that isn't text."""

    version: tuple[int, int]  # size and time of the last change
    blob: str
    windows: set[str]
    long_words: set[str]
    cells: set[tuple[int, int]]


def read_file_text(path: Path) -> FileText:
    status, content = path.stat(), path.read_bytes()
    held = FileText((status.st_size, status.st_mtime_ns), blob_id(content) if len(content) >= COPIED_FILE_BYTES else "", set(), set(), set())
    if b"\0" in content[:8000]:
        return held
    stream = TextStream()
    for line in without_written_whitespace(content.decode(errors="replace")).splitlines():
        held.windows.update(stream.windows(line))
        held.long_words.update(LONG_WORD.findall(line.lower()))
        held.cells.update(coordinate_cell(*pair) for pair in stream.coordinate_pairs(line))
    return held


class FileCache:
    """What was read of the private files, so that a check reads only those that changed since."""

    def __init__(self, file: Path):
        self.file = file
        self.rules = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()  # other rules find other things in the same file
        self.old: dict[str, FileText] = {}
        self.new: dict[str, FileText] = {}
        try:
            rules, held = pickle.loads(file.read_bytes())
            if rules == self.rules:
                self.old = {path: FileText(*parts) for path, parts in held.items()}
        except Exception:  # noqa: BLE001 - missing or damaged in any way: then every file is read again
            self.old = {}

    def read(self, path: Path) -> FileText:
        status, held = path.stat(), self.old.get(str(path))
        if held is None or held.version != (status.st_size, status.st_mtime_ns):
            held = read_file_text(path)
        self.new[str(path)] = held
        return held

    def save(self) -> None:
        if self.new.keys() == self.old.keys() and all(self.new[path] is self.old[path] for path in self.new):
            return
        held = {path: tuple(text) for path, text in self.new.items()}  # no class: its module's name differs between the callers
        new_file = None
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            descriptor, name = tempfile.mkstemp(dir=self.file.parent)  # only its owner can read it
            new_file = Path(name)
            with open(descriptor, "wb") as opened:
                opened.write(pickle.dumps((self.rules, held)))
            os.replace(new_file, self.file)
        except OSError as error:
            sys.stderr.write(f"private_project_check: couldn't save its cache ({type(error).__name__}), so the next check is slow too.\n")
            if new_file:
                new_file.unlink(missing_ok=True)


def files_in(folder: Path) -> Iterator[Path]:
    """The files of a private folder that count. Agents work there, so what vanishes meanwhile is left out, but not the folder itself."""

    def fail(error: OSError) -> None:
        if not isinstance(error, FileNotFoundError) or not folder.is_dir():
            raise error

    for parent, folders, files in os.walk(folder, onerror=fail):
        folders[:] = sorted(set(folders) - SKIPPED_FOLDERS)
        for path in (Path(parent) / name for name in sorted(files) if not LOCK_FILE.fullmatch(name)):
            if path.is_file() and not path.is_symlink():
                yield path


class PrivateText:
    """What the private projects hold, each with the file where it stands."""

    def __init__(self) -> None:
        self.names: dict[str, str] = {}  # without spaces and punctuation
        self.file_names: dict[tuple[str, ...], str] = {}
        self.windows: dict[str, str] = {}
        self.long_words: dict[str, str] = {}
        self.cells: dict[tuple[int, int], str] = {}
        self.blobs: dict[str, str] = {}

    def add_file_name(self, path: Path) -> None:
        if len(path.stem) >= FILE_NAME_CHARACTERS and path.suffix:
            self.file_names.setdefault(words_of(path.name), str(path))
            if len(words_of(path.stem)) >= 4:
                self.file_names.setdefault(words_of(path.stem), str(path))

    def add_file(self, path: Path, held: FileText) -> None:
        self.add_file_name(path)
        if held.blob in self.blobs:  # the same file in another clone
            return
        if held.blob:
            self.blobs[held.blob] = str(path)
        self.windows.update(dict.fromkeys(held.windows, str(path)))
        self.long_words.update(dict.fromkeys(held.long_words, str(path)))
        self.cells.update(dict.fromkeys(held.cells, str(path)))

    def find(self, lines: Iterable[tuple[str, str]]) -> Iterator[Finding]:
        """Everything private in these (place, text) lines, in order."""
        lengths = sorted({len(words) for words in self.file_names})
        stream = TextStream()
        joined = ""  # without spaces and punctuation; it starts with the end of the lines before, where a name may begin
        for place, text in lines:
            line = without_written_whitespace(text)
            words = words_of(line)
            before = joined[-max(map(len, self.names), default=1) :]
            joined = before + "".join(words)
            for name, source in self.names.items():
                if joined.find(name, max(0, len(before) - len(name) + 1)) >= 0:  # it ends in this line
                    yield Finding("name", name, place, source)
            for start in range(len(words)):
                for length in lengths:
                    if source := self.file_names.get(words[start : start + length]):
                        yield Finding("file name", words[start : start + length], place, source)
            for window in stream.windows(line):
                if window in self.windows:
                    yield Finding("copied words", window, place, self.windows[window])
            for word in LONG_WORD.findall(line.lower()):
                if word in self.long_words:
                    yield Finding("long identifier", word, place, self.long_words[word])
            for pair in stream.coordinate_pairs(line):
                if cell := next((cell for cell in nearby_cells(*pair) if cell in self.cells), None):
                    yield Finding("coordinates", cell, place, self.cells[cell])

    def find_blobs(self, blobs: Iterable[tuple[str, str]]) -> Iterator[Finding]:
        """Every (place, ID) whose ID is that of a private file."""
        for place, blob in blobs:
            if blob in self.blobs:
                yield Finding("copied file", blob, place, self.blobs[blob])


def read_main(home: Path, *arguments: str) -> list[str]:
    """The lines that a git command prints about NN's main, which is public. ~/NN stays on main."""
    environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}  # a hook's point to another worktree
    done = subprocess.run(["git", "-C", str(home / "NN"), *arguments], capture_output=True, check=False, env=environment)
    if done.returncode != 0 and not (arguments[0] == "grep" and done.returncode == 1):  # grep: 1 means no line
        raise PrivateProjectCheckError(
            f"git {arguments[0]} failed in ~/NN, so the check can't tell what is already public. Tell identity_and_security_manager."
        )
    return done.stdout.decode(errors="replace").splitlines()


class PublicText:
    """What may be published although a private project holds it too: NN's main and the false alarms."""

    def __init__(self, home: Path, false_alarms: list[str]):
        stored = [line.split(maxsplit=3) for line in read_main(home, "ls-tree", "-r", "HEAD")]  # MODE TYPE ID PATH
        self.blobs = {entry[2] for entry in stored}
        lines = [*(entry[3] for entry in stored), *false_alarms, *read_main(home, "grep", "-hI", "-e", "", "HEAD")]
        self.text = without_written_whitespace("\n".join(lines)).lower()

    @cached_property
    def letters(self) -> str:
        return f" {' '.join(LETTERS.findall(self.text))} "

    @cached_property
    def words(self) -> str:
        return f" {' '.join(WORD.findall(self.text))} "

    @cached_property
    def cells(self) -> set[tuple[int, int]]:
        return {cell for pair in TextStream().coordinate_pairs(self.text) for cell in nearby_cells(*pair)}

    def holds(self, finding: Finding) -> bool:
        if finding.kind == "copied words":
            return f" {finding.key} " in self.letters
        if finding.kind == "file name":
            return f" {' '.join(finding.key)} " in self.words
        if finding.kind == "long identifier":
            return re.search(rf"(?<![\w-]){re.escape(finding.key)}(?![\w-])", self.text) is not None
        return finding.key in (self.cells if finding.kind == "coordinates" else self.blobs)


class PrivateProjects:
    """The private projects of a machine, and what doesn't count although they hold it."""

    def __init__(self, home: Path):
        self.home = home
        self.text = PrivateText()
        self.false_alarms: list[str] = []
        file = home / PRIVATE_PROJECTS_FILE
        cache = FileCache(home / CACHE_FILE)
        try:
            for project in json.loads(file.read_text(encoding="utf-8"))["projects"]:
                for name in project["names"]:
                    self.text.names["".join(words_of(name))] = str(file)
                for folder in project["folders"]:
                    for path in files_in(home / folder[2:] if folder.startswith("~/") else Path(folder)):
                        try:
                            self.text.add_file(path, cache.read(path))
                        except FileNotFoundError:  # it vanished just now
                            continue
                self.false_alarms += project["false_alarms"]
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            raise PrivateProjectCheckError(
                f"~/{PRIVATE_PROJECTS_FILE}, the list of the user's private projects, or a folder that it names can't be read ({type(error).__name__}), "
                "so nobody can say whether this text is private. Tell external_projects_manager, who keeps the list, and wait until it is put right."
            ) from error
        cache.save()
        if "" in self.text.names:
            raise PrivateProjectCheckError(f"~/{PRIVATE_PROJECTS_FILE} has a name without a letter or digit. Tell external_projects_manager.")

    def find(self, lines: Iterable[tuple[str, str]], blobs: Iterable[tuple[str, str]] = ()) -> list[Finding]:
        """What is private in these (place, text) lines and (place, ID) files, once for each kind and place."""
        found = [*self.text.find(lines), *self.text.find_blobs(blobs)]
        if any(finding.kind != "name" for finding in found):
            public = PublicText(self.home, self.false_alarms)
            found = [finding for finding in found if finding.kind == "name" or not public.holds(finding)]
        return list({(finding.kind, finding.place): finding for finding in reversed(found)}.values())[::-1]

    def without_private_name(self, place: str) -> str:
        """The place, cut short if it gives the project away itself, as a file's path can."""
        if not any(self.text.find([("", place)])):
            return place
        start = place.partition(", ")[0]
        return "a place whose own name counts too" if any(self.text.find([("", start)])) else f"{start}, in a place whose own name counts too"

    def build_refusal(self, findings: list[Finding], show_sources: bool = False) -> str:
        """What was found, without the text itself, and what to do."""
        shown = [
            f"  {finding.kind}: {self.without_private_name(finding.place)}" + (f" (from {finding.source})" if show_sources else "")
            for finding in findings[:MAX_FINDINGS_SHOWN]
        ]
        if len(findings) > MAX_FINDINGS_SHOWN:
            shown.append(f"  and {len(findings) - MAX_FINDINGS_SHOWN} more")
        return (
            "this would publish text of one of the user's private projects, and what is published can't be taken back:\n"
            + "\n".join(shown)
            + "\nDescribe the general case instead, without the project's name, files, text or places.\n"
            "If it is a false alarm, a text that says nothing about the project, ask external_projects_manager, who keeps the list of private projects, to correct the list.\n"
            "If it is from the project and has to be published, only the user can allow that: ask through external_projects_manager. Don't work around this check."
        )


def read_record(line: str) -> dict[str, str]:
    record = json.loads(line)
    if (
        not isinstance(record, dict)
        or set(record) not in ({"place", "text"}, {"place", "blob"})
        or not all(isinstance(value, str) for value in record.values())
    ):
        raise PrivateProjectCheckError(
            'a line on stdin isn\'t {"place": PLACE, "text": TEXT} or {"place": PLACE, "blob": ID}, so nothing was checked. Correct it.'
        )
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description="Exit 0 if the records on stdin hold nothing private, 1 if they do, 2 if it could not tell.")
    parser.add_argument("--show_sources", action="store_true", help="also name the private project's file that each one is from; never publish that")
    arguments = parser.parse_args()
    result = {"output_state": "nothing_found", "reasons": [], "places": []}
    try:
        home = Path.home()
        if (home / PRIVATE_PROJECTS_FILE).exists():
            records = [read_record(line) for line in sys.stdin]
            projects = PrivateProjects(home)
            findings = projects.find(
                ((record["place"], record["text"]) for record in records if "text" in record),
                ((record["place"], record["blob"]) for record in records if "blob" in record),
            )
            if findings:
                places = list(dict.fromkeys(finding.place for finding in findings))
                result = {"output_state": "found", "reasons": [projects.build_refusal(findings, arguments.show_sources)], "places": places}
    except Exception as error:  # noqa: BLE001 - the tool's one catch-all (tool_and_meta_tool_writing__AA, section 3)
        reason = (
            str(error) if isinstance(error, PrivateProjectCheckError) else f"the check failed ({type(error).__name__}). Tell identity_and_security_manager."
        )
        result = {"output_state": "error", "reasons": [reason], "places": []}
        sys.stderr.write(f"private_project_check: {reason}\n")
    print(json.dumps(result))
    return {"nothing_found": 0, "found": 1}.get(result["output_state"], 2)


if __name__ == "__main__":
    sys.exit(main())
