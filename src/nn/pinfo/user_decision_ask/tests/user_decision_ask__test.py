"""The program called through main, with a made-up home, stdin and claude. pinfo__contract, section 3, has the promises."""

import contextlib
import io
import json
import shlex
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from nn.common.tests.claude_output__common import claude_output
from nn.pinfo.docs_system.citation_check.citation_check import run_citation_check_cli
from nn.pinfo.docs_system.citation_check.session_search import SessionFolders
from nn.pinfo.tests.talk_records__common import PACIFIC, Record, agent, never_read, user
from nn.pinfo.user_decision_ask.user_decision_ask import main

LEADERS_FOLDER = "-Users-someone-NN-worktrees-nn-leader"
DAY = 24 * 60
QUESTION = "May the machines have public names?"


def session(number: int) -> str:
    return f"{number:08}-0000-4000-8000-000000000000"


def quote(words: str, when: str = "2027-01-12 12:00", speaker: str = "USER", holds: str = "yes") -> Record:
    return {"when": when, "speaker": speaker, "words": words, "holds": holds}


def reply(*quotes: Record, **fields: Any) -> str:
    """What the mini-agent answers. A field with ... is left out."""
    found = {"output_state": "answered", "decision": "yes", "answer": "ANSWER.", "quotes": list(quotes), "not_sure_about": None} | fields
    return json.dumps({name: value for name, value in found.items() if value is not ...})


@dataclass
class World:
    home: Path
    answer: Any = ""  # the mini-agent's text, or an exception, or claude's whole result
    price: float | None = 0.39
    briefs: list[str] = field(default_factory=list)
    files: dict[str, str] = field(default_factory=dict)  # what the mini-agent could read
    folder: Path | None = None

    def talk(self, *records: Record, number: int = 1, folder: str = LEADERS_FOLDER) -> Path:
        path = self.home / ".local/state/nn-agents/mac-transcripts" / folder / f"{session(number)}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as transcript:
            transcript.writelines(json.dumps(record, separators=(",", ":")) + "\n" for record in records)  # as claude writes them
        return path

    def run(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        """Called like subprocess.run, in text mode, and only for claude."""
        command = [str(part) for part in command]
        assert "--system-prompt-file" in command, f"unknown program: {command}"
        self.briefs.append(options["input"])
        self.folder = Path(options["cwd"])
        assert self.folder.stat().st_mode & 0o077 == 0, "only this Unix user may read the talks"
        self.files = {str(path.relative_to(self.folder)): path.read_text() for path in self.folder.rglob("*") if path.is_file()}
        if isinstance(self.answer, BaseException):
            raise self.answer
        if isinstance(self.answer, subprocess.CompletedProcess):
            return self.answer
        return subprocess.CompletedProcess(command, 0, claude_output(self.answer, total_cost_usd=self.price), "")

    def ask(self, answer: Any, question: str = QUESTION, typed_in: str | None = None) -> tuple[int, Record]:
        """typed_in is what stands in stdin. Without it, reading stdin fails the test, because a real caller would hang."""
        self.answer = answer

        def read() -> str:
            assert typed_in is not None, "stdin is read only for -"
            return typed_in

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = main([question], home=self.home, run=self.run, stdin=read)
        assert self.folder is None or not self.folder.exists(), "the talks are deleted"
        result = json.loads(stdout.getvalue())
        assert result["changed"] is False
        return exit_code, result


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def test_from_the_question_to_the_answer(world: World) -> None:
    first_day = [user("Yes, use public names.", 0), agent("I'll name them.", 1), user("Is it done?", 8 * 60 - 1), agent("Done.", 8 * 60)]
    transcript = world.talk(*first_day, user("No, take the names back.", DAY - 60))
    before = transcript.read_bytes()
    quotes = [quote("Yes, use public names.", holds="replaced"), quote("take the names back", "2027-01-13 11:00")]
    question = """Does "public names" hold, for $HOME
and `all`?"""

    exit_code, result = world.ask(reply(*quotes, decision="no", not_sure_about="THE SECOND MACHINE"), "-", typed_in=question)

    assert (exit_code, result["output_state"], result["decision"], result["answer"]) == (0, "answered", "no", "ANSWER.")
    fields = ("when", "speaker", "words", "holds", "found", "session_id", "pasted")
    assert [[found[name] for name in fields] for found in result["quotes"]] == [
        ["2027-01-12 12:00", "user", "Yes, use public names.", "replaced", True, session(1), False],
        ["2027-01-13 11:00", "user", "take the names back", "yes", True, session(1), False],
    ]
    assert (result["not_sure_about"], result["talks_until"], result["cost_usd"]) == ("THE SECOND MACHINE", "2027-01-13 11:00", 0.39)
    [brief] = world.briefs
    assert brief.rstrip().endswith(question)
    assert sorted(world.files) == ["dialog_2027-01-12.md", "dialog_2027-01-13.md"]
    first = world.files["dialog_2027-01-12.md"]
    parts = ("### 2027-01-12 12:00 USER\n", "Yes, use public names.", "### 2027-01-12 12:01 LEADER\n", "I'll name them.", "### 2027-01-12 20:00 LEADER\n")
    places = [first.find(part) for part in parts]
    assert -1 not in places and places == sorted(places)
    assert "### 2027-01-13 11:00 USER\n" in world.files["dialog_2027-01-13.md"]
    logs = [path.read_text() for path in (world.home / ".local/state/NN_logs").rglob("*") if path.is_file()]
    assert [log for log in logs if "public names" in log or "ANSWER." in log] == [], "the backups keep logs for ever"
    assert transcript.read_bytes() == before


PASTED = '<pasted_content id="220a">\nThe porter wants a bell. Both of us agree.\n</pasted_content id="220a">'
# the quote, whether it is found, and whether it is only pasted
QUOTES = {
    "other case, white space and quotation marks": (quote("put “the red list” in  the drawer"), True, False),
    "with the time zone": (quote("the red list", "2027-01-12 12:00 PST"), True, False),
    "the leader's": (quote("The key stays here", "2027-01-12 12:01", "LEADER"), True, False),
    "two parts in order": (quote("red list ... keep the key"), True, False),
    "two parts in the wrong order": (quote("keep the key ... red list"), False, False),
    "parts of two messages": (quote("keep the key ... The key stays"), False, False),
    "the leader's words as the user's": (quote("The key stays here", "2027-01-12 12:01"), False, False),
    "one minute off": (quote("the red list", "2027-01-12 12:01"), False, False),
    "never said": (quote("the blue list"), False, False),
    "no time": (quote("the red list", "yesterday"), False, False),
    "only dots": (quote("..."), False, False),
    "only pasted": (quote("The porter wants a bell", "2027-01-12 12:02"), True, True),
    "pasted and typed": (quote("Both of us agree", "2027-01-12 12:02"), True, False),
    "never read by its session": (quote("Paint the door", "2027-01-12 12:04"), True, False),
    "in summer time": (quote("Open the window", "2026-07-01 08:30 PDT"), True, False),
}


def test_which_quotes_are_found(world: World) -> None:
    world.talk(
        user("Open the window.", datetime(2026, 7, 1, 8, 30, tzinfo=PACIFIC)),
        user('Put "the red list" in the\n**drawer**, and keep the key.', 0),
        agent("The key stays here.", 1),
        user(f"See this:\n{PASTED}\nBoth of us agree, says the user.", 2),
        never_read("Paint the door.", 4),
    )
    _, result = world.ask(reply(*(asked for asked, _, _ in QUOTES.values())))
    found = {name: (given["found"], given["pasted"]) for name, given in zip(QUOTES, result["quotes"], strict=True)}
    assert found == {name: (is_found, is_pasted) for name, (_, is_found, is_pasted) in QUOTES.items()}
    assert [given["session_id"] for given in result["quotes"]] == [session(1) if is_found else None for _, is_found, _ in QUOTES.values()]


def test_the_note_warns_when_the_users_words_dont_prove_the_answer(world: World) -> None:
    world.talk(user(f"Put it in the drawer.\n{PASTED}", 0), agent("You decided on the drawer.", 1))
    by_user, pasted = quote("in the drawer"), quote("The porter wants a bell")
    by_leader, never_said = quote("You decided on the drawer", "2027-01-12 12:01", "LEADER"), quote("in the cellar")

    def note(*quotes: Record, **fields: Any) -> str:
        return world.ask(reply(*quotes, **fields))[1]["note"]

    proven = note(by_user)
    assert proven == note(never_said, pasted, by_leader, by_user) == note(decision="none")
    unproven = [note(never_said), note(pasted), note(by_leader), note(by_leader, pasted, decision="no")]
    assert min(map(len, unproven)) > len(proven) > 0


def test_the_command_in_the_note_finds_the_users_words(world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    words = 'pay $5 for "red" `tea`'  # as an argument in quotation marks, the shell would change them
    transcript = world.talk(agent(f"You'll {words}?", 0), user(f"Yes, {words}.", 1))
    _, result = world.ask(reply(quote(words, "2027-01-12 12:01")))
    before, command, rest = result["note"].partition("uv run --project ~/NN python -m nn.pinfo.docs_system.citation_check ")
    *arguments, redirect, file = shlex.split(rest[: rest.index("FILE") + len("FILE")])
    assert before and command and (redirect, file) == ("<", "FILE")
    [given] = result["quotes"]
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(f"{given['words']}\n".encode()), encoding="utf-8"))
    empty = world.home / "empty"
    empty.mkdir()
    (empty / "renames.txt").write_text("")
    folders = SessionFolders(projects=empty, mac_transcripts=transcript.parents[1], links=empty, agent_renames=empty / "renames.txt")

    exit_code = run_citation_check_cli(
        [given["session_id"] if argument == "SESSION_ID" else argument for argument in arguments], session_folders=folders, run=world.run
    )

    assert (exit_code, [spot["line"] for spot in json.loads(capsys.readouterr().out)["spots"]]) == (0, [2])


def test_a_decision_below_a_long_paste_is_searched(world: World) -> None:
    world.talk(user(f"{'word ' * 6000}\nUse the second one.", 0))
    _, result = world.ask(reply(quote("Use the second one")))
    assert "Use the second one." in "".join(world.files.values()) and result["quotes"][0]["found"]


GOOD = reply(quote("a yes"))


@pytest.mark.parametrize(
    ("answer", "decision"),
    [
        (f"I read {{both}} days.\n\n```json\n{GOOD}\n```\nThat's {{all}}.", "yes"),
        (f"{reply(quote('a yes'), decision='no')}\nNo, wait: {GOOD}", "yes"),
        (reply(decision="none", not_sure_about=...), "none"),
        (reply(quote("a yes", holds="whatever"), decision="partly", not_sure_about=" "), "partly"),
    ],
    ids=["in a code block", "the last object counts", "nothing found", "a blank doubt"],
)
def test_usable_answers(world: World, answer: str, decision: str) -> None:
    world.talk(user("I say a yes.", 0))
    exit_code, result = world.ask(answer)
    assert (exit_code, result["output_state"], result["decision"], result["not_sure_about"]) == (0, "answered", decision, None)


NO_WORDS = quote("a yes")
del NO_WORDS["words"]
FAILURES = {
    "no JSON": "The user said yes.",
    "another output_state": reply(quote("a yes"), output_state="error"),
    "another decision": reply(quote("a yes"), decision="maybe"),
    "a blank answer": reply(quote("a yes"), answer=" "),
    "yes without a quote": reply(),
    "quotes is a text": reply(quotes="a yes"),
    "a quote without words": reply(NO_WORDS),
    "a quote with blank words": reply(quote(" ")),
    "another speaker": reply(quote("a yes", speaker="AGENT")),
    "a doubt that is a list": reply(quote("a yes"), not_sure_about=["x"]),
    "too slow": subprocess.TimeoutExpired("claude", 300),
    "claude is at its limit": subprocess.CompletedProcess(["claude"], 1, claude_output("USAGE LIMIT REACHED", is_error=True), ""),
    "claude isn't there": FileNotFoundError("claude"),
}


@pytest.mark.parametrize("name", FAILURES)
def test_no_usable_answer_is_an_error(world: World, name: str) -> None:
    world.talk(user("I say a yes.", 0))
    exit_code, result = world.ask(FAILURES[name])
    assert (exit_code, result["output_state"]) == (2, "error") and result["reasons"]
    assert "decision" not in result and "answer" not in result
    if name == "claude is at its limit":
        assert "USAGE LIMIT REACHED" in "".join(result["reasons"])


@pytest.mark.parametrize("fault", ["no folder", "no word of the user's", "a transcript can't be read"])
def test_without_all_the_talks_nothing_is_asked(world: World, fault: str) -> None:
    if fault == "no word of the user's":
        world.talk(agent("Nobody is here.", 0))
    if fault == "a transcript can't be read":
        world.talk(user("I say a yes.", 0))
        world.talk(user("I take it back.", 5), number=2).chmod(0)
    exit_code, result = world.ask(GOOD)
    assert (exit_code, result["output_state"]) == (2, "error") and result["reasons"]
    assert world.briefs == []


def test_whose_talks_are_searched(world: World) -> None:
    first = [user("From nn-leader's own folder.", 0), agent("I hand off.", 1)]
    world.talk(*first)
    world.talk(*first, user("After the hand-off.", 2), number=2)
    world.talk(user("From the first folder.", 3), number=3, folder="-Users-someone-NN")
    world.talk(user("From the second folder.", 4), number=4, folder="-Users-someone-NN-worktrees")
    world.talk(user("To another agent.", 5), number=5, folder="-Users-someone-NN-worktrees-demo-test-manager")
    world.talk(user("A program's request.", 6, entrypoint="sdk-cli"), number=6)
    path = world.talk(user("The app's request.", 7, origin={}, hostSaysNotTyped=True, turnOrigin="host_synthetic"), number=7)
    world.talk(user("Start up as nn-leader.\n\nThe old launch text.", 8), number=7)
    path.write_text("{no JSON\n" + path.read_text())

    _, result = world.ask(reply(quote("own folder"), quote("the first folder", "2027-01-12 12:03")))

    [text] = world.files.values()
    texts = ("From nn-leader's own folder.", "I hand off.", "After the hand-off.", "From the first folder.", "From the second folder.")
    assert [text.count(part) for part in texts] == [1] * 5
    assert [part for part in ("To another agent.", "A program's request.", "The app's request.", "The old launch text.") if part in text] == []
    copied, only_once = (found["session_id"] for found in result["quotes"])
    assert copied in (session(1), session(2)) and only_once == session(3)


def test_a_secret_goes_nowhere(world: World) -> None:
    typed = "ghp_" + "a" * 20  # a part of a token, too short for the pre-push hook
    world.talk(user(f"The key is {typed} for now.", 0))
    _, result = world.ask(reply(quote("for now")))
    assert result["quotes"][0]["found"] and "The key is" in "".join(world.files.values())
    assert typed not in json.dumps([world.files, world.briefs, result])
    assert QUESTION in world.briefs[0]
