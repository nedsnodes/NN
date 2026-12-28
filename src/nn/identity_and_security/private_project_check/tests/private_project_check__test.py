"""Tests private_project_check and the gh wrapper through what the contract names (section 6). Every project here is made up."""

from __future__ import annotations

import hashlib
import json
import os
import pickle
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

PROGRAMS = Path(__file__).resolve().parents[1]
CHECK = PROGRAMS / "private_project_check.py"
GH_WRAPPER = PROGRAMS / "gh_private_project_check.py"

NAME = "Zorblat Fen"
COPIED_WORDS = "heron counts every second lantern along the quay"
SPLIT_WORDS = "seven brass kettles whistle beneath our crooked pantry"
IGNORED_WORDS = "grandmother painted nineteen turnips purple before breakfast yesterday"
UNCOMMITTED_WORDS = "marble otters juggle walnuts behind every abandoned lighthouse"
NN_WORDS = "winter ferry timetable lists eleven crossings every weekday"
FALSE_ALARM_WORDS = "please install the package before running any example"
FALSE_ALARM_TEXT = f"{FALSE_ALARM_WORDS}\n" * 4
LINKED_WORDS = "copper beetles rehearse opera inside grandfather's empty piano"
MODULE_WORDS = "velvet tractors plough diagonal furrows across frozen meadows"
LOCK_WORDS = "timid accountants polish seventeen trombones every rainy thursday"
BINARY_WORDS = "patient snails deliver scented letters around the monastery"
NUMBERS = "10482 20593 30614 40725 50836 60947 71058 81169"
SHORT_WORDS = "we go up to it as he is"
LONG_IDENTIFIER = "qz7_Lantern-Tally_Xw"
SHORT_IDENTIFIER = "qz8_Lantern-Tally_X"
NN_IDENTIFIER = "vk3_Ferry-Timetable_Quarterly"
FALSE_ALARM_IDENTIFIER = "hj5_Install-Package_Example"
NN_COORDINATES = "52.11111, 13.22222"
FALSE_ALARM_COORDINATES = "61.33333, 24.44444"
CONTENT_200 = b"k" * 199 + b"\n"
CONTENT_199 = b"m" * 198 + b"\n"
NN_CONTENT = b"p" * 300 + b"\n"
BINARY_CONTENT = b"\0" + BINARY_WORDS.encode() + b"\0" * 200


def write_files(folder: Path, files: dict[str, str | bytes]) -> None:
    for name, content in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())


def blob_id(content: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(content) + content).hexdigest()


def list_files(folder: Path) -> dict[str, tuple[int, int]]:
    return {str(path): (path.lstat().st_mtime_ns, path.lstat().st_size) for path in folder.rglob("*") if not path.is_dir()}


class Machine:
    """A HOME with a list, two listed folders and NN, and a PATH on which the only gh is a stand-in."""

    def __init__(self, home: Path):
        self.home = home
        self.list_path = home / ".config/nn-agents/private_projects.json"
        self.first_folder = home / "Projects/first"
        self.second_folder = home / "elsewhere/second"
        self.stand_in = home / "real_bin/gh"
        self.log = home / "gh_log"
        self.cache = home / ".cache/private_project_check/files.pickle"
        self.python = sys.executable

    def read_list(self) -> dict:
        return json.loads(self.list_path.read_text())

    def write_list(self, content: object) -> None:
        self.list_path.write_text(json.dumps(content))

    def environment(self) -> dict[str, str]:
        folders = [".local/bin", ".local/state/shims", "real_bin", "tools"]
        return {"HOME": str(self.home), "PATH": ":".join(str(self.home / folder) for folder in folders), "LANG": "C.UTF-8", "KEPT": "as it was"}

    def run(self, command: list[str | Path], stdin: bytes, folder: str = ".", GH_REPO: str | None = None) -> subprocess.CompletedProcess[bytes]:
        environment = self.environment() | ({"GH_REPO": GH_REPO} if GH_REPO else {})
        before = list_files(self.home)
        done = subprocess.run(command, input=stdin, capture_output=True, check=False, env=environment, cwd=self.home / folder, timeout=60)
        after = {path: state for path, state in list_files(self.home).items() if not path.startswith(str(self.log))}
        before.pop(str(self.cache), None)
        if after.pop(str(self.cache), None):
            assert self.cache.stat().st_mode & 0o077 == 0, "others can open the cache"
        assert after == before, "a run changed a file other than its cache"
        return done

    def check(self, *lines: dict | str, options: tuple[str, ...] = ()) -> tuple[int, dict]:
        stdin = "".join((line if isinstance(line, str) else json.dumps(line)) + "\n" for line in lines)
        done = self.run([self.python, CHECK, *options], stdin.encode())
        return done.returncode, json.loads(done.stdout)

    def gh(self, *arguments: str, stdin: bytes = b"", folder: str = ".", GH_REPO: str | None = None) -> subprocess.CompletedProcess[bytes]:
        shutil.rmtree(self.log, ignore_errors=True)
        self.log.mkdir()
        return self.run([self.home / ".local/bin/gh", *arguments], stdin, folder, GH_REPO)

    def gh_calls(self) -> list[str]:
        return sorted(path.name for path in self.log.iterdir())


@pytest.fixture(scope="session")
def machine_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    home = tmp_path_factory.mktemp("template") / "home"
    write_files(
        home / "Projects/first",
        {
            "deep/er/notes.txt": f"The {COPIED_WORDS} tonight.\n\n{SPLIT_WORDS}\n\n{UNCOMMITTED_WORDS}\n\n{SHORT_WORDS}\n\n{NUMBERS}\n",
            "code.py": f"{LONG_IDENTIFIER} = 1\n{SHORT_IDENTIFIER} = 2\nwm4_Kettle-Drumming_Quayside_9 = 3\n{NN_IDENTIFIER} = 4\n{FALSE_ALARM_IDENTIFIER} = 5\n",
            "place.txt": f"camp at 41.23456, -151.65432 by the rock\nboat at 35.63750, -122.00253 by the reef\npier at {NN_COORDINATES} by the mill\n",
            "barn.txt": f"barn at {FALSE_ALARM_COORDINATES} by the lake\n",
            ".gitignore": "ignored.txt\n",
            "ignored.txt": IGNORED_WORDS,
            "shared.txt": f"{NN_WORDS}\n\n{FALSE_ALARM_WORDS}\n",
            "node_modules/a/b.txt": MODULE_WORDS,
            "yarn.lock": LOCK_WORDS,
        },
    )
    write_files(
        home / "elsewhere/second",
        {
            "quarterly_heron_lantern_survey.txt": "a",
            "lanternsurvey.txt": "b",
            "heron_quays.txt": "c",
            "public_timetable_of_ferries.txt": "d",
            "k.dat": CONTENT_200,
            "m.dat": CONTENT_199,
            "p.dat": NN_CONTENT,
            "z.dat": BINARY_CONTENT,
            "false_alarm.txt": FALSE_ALARM_TEXT,
        },
    )
    write_files(home, {"outside.txt": LINKED_WORDS})
    (home / "Projects/first/link.txt").symlink_to("../../outside.txt")
    write_files(home / "NN", {"docs/public_timetable_of_ferries.txt": f"{NN_WORDS}\n{NAME}\n{NN_IDENTIFIER}\n{NN_COORDINATES}\n", "p.dat": NN_CONTENT})
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
    for arguments in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "start"]):
        subprocess.run([*git, *arguments], cwd=home / "NN", check=True, env={**os.environ, "HOME": str(home)})
    write_files(home / "NN", {"uncommitted.txt": UNCOMMITTED_WORDS})

    for folder in (".local/bin", ".local/state/shims", "real_bin", "tools"):
        (home / folder).mkdir(parents=True)
    (home / ".local/bin/gh").symlink_to(GH_WRAPPER)
    write_files(home, {".local/state/shims/gh": '#!/bin/bash\n: > "$HOME/gh_log/shim"\n'})
    script = '#!/bin/bash\nprintf "%s\\0" "$@" > "$HOME/gh_log/arguments"\n/bin/cat > "$HOME/gh_log/stdin"\nprintf "%s" "$KEPT" > "$HOME/gh_log/kept"\nexit 7\n'
    write_files(home, {"real_bin/gh": script})
    for path in (home / ".local/state/shims/gh", home / "real_bin/gh"):
        path.chmod(0o755)
    (home / "tools/python3").symlink_to(sys.executable)
    (home / "tools/git").symlink_to(shutil.which("git") or "git")
    return home


@pytest.fixture
def machine(machine_template: Path, tmp_path: Path) -> Machine:
    home = tmp_path / "home"
    shutil.copytree(machine_template, home, symlinks=True)
    result = Machine(home)
    result.list_path.parent.mkdir(parents=True)
    false_alarms = [FALSE_ALARM_TEXT, f"a {NAME}", f"call {FALSE_ALARM_IDENTIFIER}()", f"at {FALSE_ALARM_COORDINATES}"]
    project = {"names": [NAME], "folders": ["~/Projects/first", str(result.second_folder)], "false_alarms": false_alarms}
    result.write_list({"projects": [project]})
    return result


PRIVATE_TEXTS = {
    "name": "about zorblat fen today",
    "name in a longer word": "myZORBLATFENtool",
    "name in an address": "https://example.com/a/zorblat-fen/b",
    "name with other punctuation": "Z.o.r.b.l.a.t_F e n",
    "name on two lines": "zorblat.\n> fen",
    "file name": "see LanternSurvey.txt there",
    "file name of four words": "the Quarterly heron-lantern survey says",
    "copied words": COPIED_WORDS.upper(),
    "copied words joined by _": COPIED_WORDS.replace(" ", "_"),
    "copied words broken into lines": COPIED_WORDS.replace(" ", ",\n", 3),
    "copied words with numbers between them": COPIED_WORDS.replace("every", "12 every3"),
    "words in a file that Git ignores": IGNORED_WORDS,
    "words in an uncommitted file of NN": UNCOMMITTED_WORDS,
    "long identifier": f"call {LONG_IDENTIFIER}()",
    "coordinates at the end of a sentence": "They camped at 41.23456, -151.65432.",
    "coordinates in the other order, close by": "-151.6549 41.2341",
    "coordinates halfway between two thousandths": "35.6375, -122.0025",
    "coordinates 0.001 higher and lower": "41.23556, -151.65532",
    "coordinates 0.001 lower and higher": "35.6365, -122.00153",
    "copied words after a written line break": f'{{"a": "b\\n{COPIED_WORDS}"}}',
    "file name after a written carriage return": "b\\rlanternsurvey.txt",
    "long identifier after a written tab": f"b\\t{LONG_IDENTIFIER}",
    "coordinates after a written line break": "b\\n41.23456, -151.65432",
    "coordinates on two lines": "lat: 41.2346\nlon: -151.6543",
}
HARMLESS_TEXTS = {
    "file name of three words, no extension": "lanternsurvey",
    "file name under 12 characters": "heron_quays.txt",
    "file name that NN has": "public_timetable_of_ferries.txt",
    "seven words": " ".join(COPIED_WORDS.split()[:7]),
    "words from two files": "purple before breakfast yesterday the heron counts every",
    "part of an identifier": "Kettle-Drumming_Quayside",
    "eight short words": SHORT_WORDS,
    "eight numbers": NUMBERS,
    "words in NN": NN_WORDS,
    "false alarm": FALSE_ALARM_WORDS,
    "long identifier in NN": NN_IDENTIFIER,
    "long identifier in a false alarm": FALSE_ALARM_IDENTIFIER,
    "coordinates in NN": NN_COORDINATES,
    "coordinates in a false alarm": FALSE_ALARM_COORDINATES,
    "words behind a link": LINKED_WORDS,
    "words in node_modules": MODULE_WORDS,
    "words in a lock file": LOCK_WORDS,
    "words in a binary file": BINARY_WORDS,
    "identifier of 19 characters": SHORT_IDENTIFIER,
    "coordinates 0.002 away": "41.23656, -151.65432",
    "coordinates with two decimals": "41.23, -151.65",
}
PRIVATE_FILES = {"copied file": CONTENT_200, "copied binary file": BINARY_CONTENT, "copied file that is a false alarm": FALSE_ALARM_TEXT.encode()}
HARMLESS_FILES = {"copied file under 200 bytes": CONTENT_199, "copied file that NN has": NN_CONTENT, "own file": b"q" * 300}


def test_exactly_the_private_texts_and_files_are_found(machine: Machine):
    """All in one run. The texts between them keep one from joining the next, because the check reads all texts as one."""
    lines: list[dict | str] = []
    for place, text in {**PRIVATE_TEXTS, **HARMLESS_TEXTS}.items():
        lines += [{"place": place, "text": text}, {"place": "between", "text": "\nunrelated 5 filler 5 sentence\n"}]
    lines += [{"place": place, "blob": blob_id(content)} for place, content in {**PRIVATE_FILES, **HARMLESS_FILES}.items()]
    code, answer = machine.check(*lines)
    assert (code, answer["output_state"]) == (1, "found")
    assert sorted(answer["places"]) == sorted([*PRIVATE_TEXTS, *PRIVATE_FILES])


def test_a_harmless_text_passes(machine: Machine):
    code, answer = machine.check(*({"place": place, "text": text + "\n5 filler 5\n"} for place, text in HARMLESS_TEXTS.items()))
    assert (code, answer["output_state"], answer["places"]) == (0, "nothing_found", [])


def test_words_split_over_two_texts_are_found(machine: Machine):
    first, second = SPLIT_WORDS[:30].rsplit(" ", 1)[0], SPLIT_WORDS[len(SPLIT_WORDS[:30].rsplit(" ", 1)[0]) :]
    code, answer = machine.check({"place": "a", "text": first}, {"place": "b", "text": second})
    assert (code, answer["output_state"]) == (1, "found")


def test_the_place_of_a_name_on_two_lines_is_the_line_where_it_ends(machine: Machine):
    code, answer = machine.check({"place": "a", "text": "zorblat\n"}, {"place": "b", "text": "fen\n"})
    assert (code, answer["places"]) == (1, ["b"])


def test_the_reasons_help_without_showing_what_was_found(machine: Machine):
    lines = [{"place": f"file_{number}", "text": f"{NAME}\n"} for number in range(23)]
    code, answer = machine.check(*lines, lines[0])
    reasons = " ".join(answer["reasons"])
    assert code == 1
    assert sorted(answer["places"]) == sorted(line["place"] for line in lines)
    assert "file_1" in reasons
    assert "external_projects_manager" in reasons
    assert "zorblat" not in reasons.lower()

    places = [f"commit abc, {NAME}.txt", f"{NAME}, line 3"]
    code, answer = machine.check(*({"place": place, "text": f"{COPIED_WORDS}\n"} for place in places))
    reasons = " ".join(answer["reasons"])
    assert code == 1
    assert sorted(answer["places"]) == sorted(places)
    assert "commit abc" in reasons
    assert "zorblat" not in reasons.lower()


def test_show_sources_names_the_file(machine: Machine):
    text = {"place": "a", "text": COPIED_WORDS}
    assert "notes.txt" not in " ".join(machine.check(text)[1]["reasons"])
    code, answer = machine.check(text, options=("--show_sources",))
    assert code == 1
    assert "notes.txt" in " ".join(answer["reasons"])


def test_the_cache_changes_no_answer(machine: Machine):
    def find(words: str) -> int:
        return machine.check({"place": "a", "text": words})[0]

    assert (find(COPIED_WORDS), find(COPIED_WORDS)) == (1, 1)
    notes = machine.first_folder / "deep/er/notes.txt"
    same_size, same_time = COPIED_WORDS.replace("heron", "robin"), COPIED_WORDS.replace("heron", "sparrow")
    notes.write_text(notes.read_text().replace(COPIED_WORDS, same_size))
    assert (find(COPIED_WORDS), find(same_size)) == (0, 1)
    times = (notes.stat().st_atime_ns, notes.stat().st_mtime_ns)
    notes.write_text(notes.read_text().replace(same_size, same_time))
    os.utime(notes, ns=times)
    assert (find(same_size), find(same_time)) == (0, 1)

    whole = machine.cache.read_bytes()
    for damaged in (b"", whole[: len(whole) // 2], pickle.dumps({"a": 1})):
        machine.cache.write_bytes(damaged)
        assert find(same_time) == 1, damaged[:20]
        machine.cache.write_bytes(damaged)
        assert find(COPIED_WORDS) == 0, damaged[:20]

    shutil.rmtree(machine.home / ".cache")
    (machine.home / ".cache").write_text("a file where the folder should be")
    for words, code in ((same_time, 1), (COPIED_WORDS, 0)):
        done = machine.run([machine.python, CHECK], json.dumps({"place": "a", "text": words}).encode())
        assert done.returncode == code
        assert done.stderr


def test_files_and_folders_that_vanish_during_a_check_are_left_out(machine: Machine, tmp_path: Path):
    """A thread keeps moving files and folders out of a listed folder and back while the checks run."""
    busy, away = tmp_path / "busy", tmp_path / "away"
    away.mkdir()
    names = [f"file_{number}" for number in range(300)] + [f"folder_{number}" for number in range(30)]
    write_files(busy, {name if name.startswith("file") else f"{name}/file": f"some text in {name}\n" for name in names})
    content = machine.read_list()
    content["projects"][0]["folders"].append(str(busy))
    machine.write_list(content)
    stop = threading.Event()

    def move() -> None:
        while not stop.is_set():
            for start, end in ((busy, away), (away, busy)):
                for name in names:
                    (start / name).rename(end / name)

    mover = threading.Thread(target=move)
    mover.start()
    try:
        answers = [machine.check({"place": "a", "text": COPIED_WORDS}) for _ in range(5)]
    finally:
        stop.set()
        mover.join()
    assert [(code, answer["places"]) for code, answer in answers] == [(1, ["a"])] * 5


def break_list(machine: Machine, problem: str) -> None:
    content = machine.read_list()
    project = content["projects"][0]
    if problem == "not JSON":
        machine.list_path.write_text("{")
        return
    if problem == "unreadable":
        machine.list_path.chmod(0)
        return
    if problem == "missing folder":
        project["folders"].append("~/Projects/gone")
    elif problem == "unreadable folder":
        machine.first_folder.chmod(0)
    elif problem == "name without a letter":
        project["names"].append("--")
    elif problem == "no projects":
        del content["projects"]
    else:
        del project[problem]
    machine.write_list(content)


@pytest.mark.parametrize(
    "problem", ["not JSON", "unreadable", "no projects", "names", "folders", "false_alarms", "name without a letter", "missing folder", "unreadable folder"]
)
def test_a_damaged_list_stops_the_check_and_every_writing_gh_call(machine: Machine, problem: str):
    break_list(machine, problem)
    try:
        code, answer = machine.check({"place": "a", "text": "harmless"})
        written = machine.gh("issue", "create", "--title", "harmless")
        calls = machine.gh_calls()
        read = machine.gh("issue", "list")
    finally:
        machine.first_folder.chmod(0o755)
    assert (code, answer["output_state"]) == (2, "error")
    assert "external_projects_manager" in " ".join(answer["reasons"])
    assert (written.returncode, calls) == (1, [])
    assert b"external_projects_manager" in written.stderr
    assert read.returncode == 7


@pytest.mark.parametrize("line", ["{", "[]", '{"text": "a"}', '{"place": "a"}', '{"place": "a", "text": 5}'])
def test_a_bad_line_is_an_error(machine: Machine, line: str):
    code, answer = machine.check({"place": "a", "text": "harmless"}, line)
    assert (code, answer["output_state"]) == (2, "error")


def test_without_NN_a_finding_is_an_error_and_stops_gh(machine: Machine):
    shutil.rmtree(machine.home / "NN")
    code, answer = machine.check({"place": "a", "text": COPIED_WORDS})
    assert (code, answer["output_state"]) == (2, "error")
    assert machine.gh("issue", "create", "--title", COPIED_WORDS).returncode == 1
    assert machine.gh_calls() == []


def test_without_a_list_nothing_is_checked(machine: Machine):
    machine.list_path.unlink()
    code, answer = machine.check({"place": "a", "text": NAME})
    assert (code, answer["output_state"]) == (0, "nothing_found")
    assert machine.gh("issue", "create", "--title", NAME).returncode == 7


READING_CALLS = [
    [],
    ["search", "code", NAME],
    ["api", "repos/o/zorblatfen/issues"],
    ["--version", NAME],
    ["pr", "view", "zorblatfen"],
    ["issue", "list", "--search", NAME],
]


@pytest.mark.parametrize("arguments", READING_CALLS, ids=" ".join)
def test_a_call_that_only_reads_goes_through(machine: Machine, arguments: list[str]):
    done = machine.gh(*arguments, stdin=NAME.encode())
    assert done.returncode == 7
    assert machine.gh_calls() == ["arguments", "kept", "stdin"]
    assert (machine.log / "stdin").read_bytes() == NAME.encode()


# FILE stands for a file with a harmless name that holds the project's name.
PRIVATE_CALLS = [
    ["pr", "create", "--title", "a", "--body", f"for {NAME}"],
    ["issue", "comment", "5", f"--body={NAME}"],
    ["repo", "create", "zorblat-fen"],
    ["api", "repos/o/r/issues", "-f", f"title={NAME}"],
    ["api", "repos/o/r/issues", "--raw-field", f"title={NAME}"],
    ["api", "repos/o/r/issues", "-F", "body=@FILE"],
    ["api", "repos/o/r/issues", "--field", "body=@FILE"],
    ["api", "-X", "POST", "repos/o/r/zorblatfen"],
    ["api", "--method", "POST", "repos/o/r/zorblatfen"],
    ["api", "repos/o/r/issues", "--input", "FILE"],
    ["api", "repos/o/r/issues", f"-ftitle={NAME}"],
    ["api", "repos/o/r/issues", "-Fbody=@FILE"],
    ["api", "-XPOST", "repos/o/r/zorblatfen"],
    ["api", "-iXPOST", "repos/o/r/zorblatfen"],
    ["api", "--method=POST", "repos/o/r/zorblatfen"],
    ["api", "repos/o/r/issues", "--input=FILE"],
    ["gist", "create", "FILE"],
    ["pr", "create", "--body-file=FILE"],
    ["pr", "create", "-FFILE"],
    ["workflow", "run", "w", "body=FILE"],
    ["release", "upload", "v1", "elsewhere/second/quarterly_heron_lantern_survey.txt"],
    ["release", "upload", "v1", "copy.bin"],
]


@pytest.mark.parametrize("arguments", PRIVATE_CALLS, ids=" ".join)
def test_a_call_that_would_publish_something_private_is_refused(machine: Machine, arguments: list[str]):
    write_files(machine.home, {"body.md": f"text\n{NAME}\n", "copy.bin": BINARY_CONTENT})
    done = machine.gh(*(argument.replace("FILE", "body.md") for argument in arguments))
    assert (done.returncode, machine.gh_calls()) == (1, [])
    assert b"external_projects_manager" in done.stderr
    assert b"zorblat" not in (done.stdout + done.stderr).lower()


STDIN_CALLS = [["pr", "create", "--body-file", "-"], ["pr", "create", "-F-"], ["pr", "create", "--body-file=-"], ["api", "r", "-F", "body=@-"]]


@pytest.mark.parametrize("arguments", STDIN_CALLS, ids=" ".join)
def test_stdin_is_checked_and_passed_on_unchanged(machine: Machine, arguments: list[str]):
    done = machine.gh(*arguments, stdin=f"text {NAME}".encode())
    assert (done.returncode, machine.gh_calls()) == (1, [])
    harmless = b"harmless \xff\x00\r\ntext without a last line break"
    assert machine.gh(*arguments, stdin=harmless).returncode == 7
    assert (machine.log / "stdin").read_bytes() == harmless


@pytest.mark.parametrize("version", ["3.9", "this one"])
def test_a_harmless_call_runs_the_real_gh_as_it_was_given(machine: Machine, version: str):
    if version == "3.9":
        found = subprocess.run(["uv", "python", "find", "--no-project", "3.9"], check=False, capture_output=True, text=True).stdout.strip()
        if not found:
            pytest.skip("no Python 3.9 installed (uv python install 3.9)")
        machine.python = found
        (machine.home / "tools/python3").unlink()
        (machine.home / "tools/python3").symlink_to(found)
        assert machine.check({"place": "a", "text": COPIED_WORDS})[0] == 1
    arguments = ["pr", "create", "--title", "two  words", "--body", "line\nline", ""]
    assert machine.gh(*arguments).returncode == 7
    assert (machine.log / "arguments").read_bytes() == b"".join(argument.encode() + b"\0" for argument in arguments)
    assert (machine.log / "kept").read_text() == "as it was"
    assert machine.gh_calls() == ["arguments", "kept", "stdin"]


@pytest.mark.parametrize("arguments", [["pr", "view", "5"], ["pr", "create", "--title", "harmless"]], ids=" ".join)
def test_without_a_real_gh_the_exit_is_127(machine: Machine, arguments: list[str]):
    machine.stand_in.unlink()
    done = machine.gh(*arguments)
    assert (done.returncode, machine.gh_calls()) == (127, [])
    assert done.stderr


OWN, OWN_2, OTHER = "OwnOrg/Lantern", "OwnOrg/Quay.site", "someone/public"
REMOTES = {
    "own": [f"git@github.com:{OWN}.git"],
    "two_own": [f"https://github.com/{OWN}.git", f"https://github.com/{OWN_2}"],
    "other": [f"https://github.com/{OTHER}.git"],
    "own_and_other": [f"https://github.com/{OWN}.git", f"git@github.com:{OTHER}.git"],
    "no_remote": [],
}


@pytest.fixture(scope="session")
def clones_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One Git repo for each entry of REMOTES, with those remotes."""
    clones = tmp_path_factory.mktemp("clones")
    for name, urls in REMOTES.items():
        subprocess.run(["git", "init", "-q", "--template=", str(clones / name)], check=True)
        for number, url in enumerate(urls):
            subprocess.run(["git", "remote", "add", f"remote_{number}", url], cwd=clones / name, check=True)
    return clones


@pytest.fixture
def machine_with_own_repos(machine: Machine, clones_template: Path) -> Machine:
    shutil.copytree(clones_template, machine.home / "clones")
    content = machine.read_list()
    content["projects"][0]["repos"] = [OWN]
    content["projects"].append({"names": ["Quibble Marsh"], "folders": [], "false_alarms": [], "repos": [OWN_2]})
    machine.write_list(content)
    return machine


# Each call also gets a private title. The second value is the folder: "." isn't in a Git repo. The third is GH_REPO.
CALLS_TO_OWN_REPOS = [
    (["issue", "create", "--repo", OWN], "clones/other", OTHER),
    (["issue", "create", f"--repo={OWN.lower()}"], "clones/other", None),
    (["pr", "create", "-R", OWN], "clones/other", None),
    (["pr", "create", f"-R{OWN}"], "clones/other", None),
    (["pr", "create", f"-R={OWN}"], "clones/other", None),
    (["pr", "create", "-dR", OWN], "clones/other", None),
    (["pr", "create", f"-dR{OWN}"], "clones/other", None),
    (["release", "create", "v1", "--repo", f"https://github.com/{OWN}"], ".", None),
    (["label", "create", "a", "--repo", f"github.com/{OWN}"], ".", None),
    (["workflow", "run", "w", "--repo", OWN_2], ".", None),
    (["run", "rerun", "5", "--repo", OWN], ".", None),
    (["issue", "comment", f"https://github.com/{OWN_2}/issues/5"], "clones/own", None),
    (["issue", "comment", f"https://github.com/{OWN_2}/issues/5", "--repo", OWN], ".", None),
    (["api", f"repos/{OWN}/issues"], "clones/other", None),
    (["api", f"/repos/{OWN.upper()}/issues/5/comments"], "clones/other", None),
    (["api", "-X", "PATCH", f"repos/{OWN}"], "clones/other", None),
    (["pr", "create"], "clones/other", OWN),
    (["pr", "create"], "clones/own", None),
    (["pr", "create"], "clones/two_own", None),
]


@pytest.mark.parametrize(("arguments", "folder", "GH_REPO"), CALLS_TO_OWN_REPOS, ids=str)
def test_a_call_to_the_projects_own_repos_runs_unchecked(machine_with_own_repos: Machine, arguments: list[str], folder: str, GH_REPO: str | None):
    machine = machine_with_own_repos
    call = [*arguments, "-f" if arguments[0] == "api" else "--title", f"title={NAME}"]
    assert machine.gh(*call, folder=folder, GH_REPO=GH_REPO).returncode == 7
    assert (machine.log / "arguments").read_bytes() == b"".join(argument.encode() + b"\0" for argument in call)


# Most run in a clone of an own repo, so that a target that the wrapper overlooks lets the call through and fails the test.
CALLS_THAT_MAY_GO_ELSEWHERE = [
    (["issue", "create", "--repo", OTHER], "clones/own", OWN),
    (["issue", "create", f"--repo={OTHER}"], "clones/own", None),
    (["issue", "create", "--repo", f"https://github.com/{OTHER}"], "clones/own", None),
    (["issue", "create", "--repo", f"{OWN}-public"], "clones/own", None),
    (["issue", "create", "--repo", f"someone/{OWN.split('/')[1]}"], "clones/own", None),
    (["issue", "--repo", OTHER, "create"], "clones/own", None),
    (["pr", "create", "-R", OTHER], "clones/own", None),
    (["pr", "create", f"-R{OTHER}"], "clones/own", None),
    (["pr", "create", f"-R={OTHER}"], "clones/own", None),
    (["pr", "create", "-dR", OTHER], "clones/own", None),
    (["pr", "create", f"-dR{OTHER}"], "clones/own", None),
    (["pr", "create", "--repo", OWN, "-R", OTHER], "clones/own", None),
    (["pr", "create", "--repo", OTHER, "-R", OWN], "clones/own", None),
    (["issue", "comment", f"https://github.com/{OTHER}/issues/5", "--repo", OWN], "clones/own", None),
    (["pr", "comment", f"http://github.com/{OTHER}/pull/5#issuecomment-1"], "clones/own", OWN),
    (["issue", "comment", f"https://github.com/{OWN}/issues/5", f"https://github.com/{OTHER}/issues/5"], "clones/own", None),
    (["issue", "transfer", "5", OTHER, "--repo", OWN], "clones/own", None),
    (["issue", "--repo", OWN, "transfer", "5", OTHER], "clones/own", None),
    (["issue", "transfer", "5", OWN_2, "--repo", OWN], "clones/own", None),
    (["gist", "create", "a.txt"], "clones/own", OWN),
    (["repo", "edit", OWN], "clones/own", OWN),
    (["project", "item-create", "1"], "clones/own", OWN),
    (["secret", "set", "a", "--repo", OWN], "clones/own", OWN),
    (["api", "gists"], "clones/own", OWN),
    (["api", "graphql"], "clones/own", OWN),
    (["api", f"repos/{OTHER}/issues"], "clones/own", OWN),
    (["api", f"repos/{OWN}-public/issues"], "clones/own", None),
    (["api", f"https://api.github.com/repos/{OTHER}/issues"], "clones/own", OWN),
    (["api", f"repos/{OWN}/issues", f"/repos/{OTHER}/issues"], "clones/own", None),
    (["pr", "create"], "clones/own", OTHER),
    (["pr", "create"], "clones/other", None),
    (["pr", "create"], "clones/own_and_other", None),
    (["pr", "create"], "clones/no_remote", None),
    (["pr", "create"], ".", None),
    (["issue", "create", "--body", f"https://github.com/{OWN}/issues/3"], "clones/other", None),
    (["issue", "create", "--body", f"https://github.com/{OWN}/issues/3"], ".", OTHER),
    (["issue", "comment", f"https://github.com/{OWN}/issues/5"], "clones/no_remote", None),
]


@pytest.mark.parametrize(("arguments", "folder", "GH_REPO"), CALLS_THAT_MAY_GO_ELSEWHERE, ids=str)
def test_a_call_that_may_go_to_another_repo_is_checked(machine_with_own_repos: Machine, arguments: list[str], folder: str, GH_REPO: str | None):
    machine = machine_with_own_repos
    done = machine.gh(*arguments, "-f" if arguments[0] == "api" else "--title", f"title={NAME}", folder=folder, GH_REPO=GH_REPO)
    assert (done.returncode, machine.gh_calls()) == (1, [])


@pytest.mark.parametrize("problem", ["not JSON", "unreadable"])
def test_with_an_unreadable_list_no_repo_is_exempt(machine_with_own_repos: Machine, problem: str):
    machine = machine_with_own_repos
    break_list(machine, problem)
    assert machine.gh("issue", "create", "--repo", OWN, "--title", "harmless").returncode == 1
    assert machine.gh_calls() == []
