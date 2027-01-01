"""outside_dependency_test: the real Claude Code still shows its prompt, takes keys from tmux and writes its session files as NN expects.

agent_systems__contract, section 18, says what named_agents_reconnect_and_continue expects of the prompt, the keys and /rename and, under
"Forgotten menu", what Claude Code does with a message while a menu is open. Section 1, "Running sessions", says what the entrypoint in a
session's file tells, and section 7 how a message arrives that send_named_agent_message writes to a session's messaging socket. Each test has a
throwaway session on the cheapest model, which answers a few short questions.
Run it with: uv run pytest --tb=line -o addopts="--import-mode=importlib" FILE
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_message_wake_hook import WakePaths
from nn.agent_systems.named_agents.send_named_agent_message import main as send_named_agent_message
from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import (
    OUTSIDE_DEPENDENCY_CLAUDE_MODEL,
    OutsideDependencyFailed,
    OutsideDependencyStepMalfunctioned,
)

SESSION_NAME = "outside_dependency_trial"  # not the name of an agent
NEW_NAME = "outside_dependency_trial_renamed"  # nor is this
FOLDER = Path.home() / ".local" / "state" / "nn-tests" / "claude_terminal_keys"  # always the same one, so that Claude Code asks only once whether to trust it
TRANSCRIPTS = Path.home() / ".claude" / "projects"
SESSION_FILES = Path.home() / ".claude" / "sessions"
HEADLESS = "sdk-cli"  # the entrypoint in the file of a headless claude
TEXT = (  # about as long as the line to go on
    "This is a check by a program: Claude Code gets this text through tmux, to show whether a long line that takes up more than one row of the "
    "screen stays in the prompt or is sent. Nothing else is needed, so please answer with only one word. Which city is the capital of France?"
)
QUESTION = "Answer with only one word. Which city is the capital of France?"
LONG_TASK = "Write the numbers from 1 to 300 as English words, one on each line, and nothing else."
SENDER = "outside_dependency_trial_sender"
ANSWER = re.compile(r"^● Paris\b", re.MULTILINE)
CLOSING_WORDS = ("esc to close", "esc to go back", "esc to clear")  # of a menu such as /plugins
COLOR = re.compile(r"\x1b\[[0-9;]*m")
EMPTY_PROMPT = re.compile(r"\x1b\[39m❯\N{NO-BREAK SPACE}")
GREY_PROMPT = re.compile(r"\x1b\[39m❯\N{NO-BREAK SPACE}\x1b\[38;5;240m[^\x1b]+(\x1b\[39m)?")  # tmux doesn't always print the last code


def environment_for_claude() -> dict[str, str]:
    """Without what a Claude Code session that runs this test would hand down."""
    return {name: value for name, value in os.environ.items() if not name.startswith(("CLAUDE", "TMUX", "NN_AGENT"))}


def read_session_file(session_id: str) -> dict:
    """What Claude Code's file of this running session holds, or nothing if there is none."""
    for file in SESSION_FILES.glob("*.json"):
        try:
            record = json.loads(file.read_text())
        except (OSError, ValueError):  # that session has just ended, or its file is being written
            continue
        if record.get("sessionId") == session_id:
            return record
    return {}


def delete_transcripts(session_id: str) -> None:
    for transcript in TRANSCRIPTS.glob(f"*/{session_id}.jsonl"):
        transcript.unlink()


class ClaudeInTmux:
    """A session of Claude Code in a tmux server of its own, so that no key can reach a real session."""

    def __init__(self, socket: Path, session_id: str) -> None:
        self.socket, self.session_id = socket, session_id
        self.environment = environment_for_claude()

    def tmux(self, *arguments: str) -> str:
        command = ["tmux", "-S", str(self.socket), "-f", "/dev/null", *arguments]
        try:
            completed = subprocess.run(command, capture_output=True, text=True, check=False, timeout=20, env=self.environment)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise OutsideDependencyStepMalfunctioned(f"tmux {arguments[0]} couldn't run: {type(error).__name__}") from None
        if completed.returncode:
            raise OutsideDependencyStepMalfunctioned(f"tmux {arguments[0]} failed, so claude or tmux may have ended: {completed.stderr.strip()[:200]}")
        return completed.stdout

    def press(self, *keys: str) -> None:
        self.tmux("send-keys", "-t", SESSION_NAME, *keys)

    def lines(self) -> list[str]:
        """The screen, with its colors."""
        return self.tmux("capture-pane", "-e", "-p", "-t", SESSION_NAME).splitlines()

    def screen(self) -> str:
        """The screen, without its colors."""
        return COLOR.sub("", "\n".join(self.lines()))

    def line_above_the_prompt(self) -> str:
        """Without its colors."""
        plain = self.screen().splitlines()
        starts = [number for number, line in enumerate(plain) if line.startswith("❯")]
        return plain[starts[-1] - 1] if starts and starts[-1] else ""

    def prompt_rows(self) -> list[str]:
        """The rows of the prompt, with their colors: from the last line that starts with ❯ to the rule below it."""
        lines = self.lines()
        plain = [COLOR.sub("", line) for line in lines]
        starts = [number for number, line in enumerate(plain) if line.startswith("❯")]
        if not starts:
            return []
        end = next((number for number in range(starts[-1], len(plain)) if plain[number].startswith("──")), len(plain))
        return lines[starts[-1] : end]

    def prompt_text(self) -> str:
        """What stands in the prompt, in one line. The grey text counts too."""
        return " ".join(COLOR.sub("", row).removeprefix("❯").strip() for row in self.prompt_rows()).strip()

    def shows(self, prompt: re.Pattern[str]) -> bool:
        rows = self.prompt_rows()
        return len(rows) == 1 and prompt.fullmatch(rows[0]) is not None


def happens(condition: Callable[[], bool], seconds: float) -> bool:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            return False
        time.sleep(0.2)
    return True


def is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


NO_SETTINGS = ("--setting-sources=",)
REAL_SETTINGS = ("--setting-sources=user", '--settings={"remoteControlAtStartup": false}')  # ned-box's own, but the session doesn't show up in the Claude app


@contextmanager
def claude_in_tmux(settings: tuple[str, ...] = NO_SETTINGS) -> Iterator[ClaudeInTmux]:
    """Ends the session in any case, and deletes its transcript."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    session_id = str(uuid.uuid4())
    claude = [
        "claude", f"--model={OUTSIDE_DEPENDENCY_CLAUDE_MODEL}", f"--name={SESSION_NAME}", f"--session-id={session_id}", "--tools=", *settings, "--strict-mcp-config",
    ]  # fmt: skip
    with tempfile.TemporaryDirectory() as folder:
        session = ClaudeInTmux(Path(folder) / "tmux", session_id)
        pid = None
        try:
            session.tmux("new-session", "-d", "-s", SESSION_NAME, "-x", "120", "-y", "40", "-c", str(FOLDER), *claude)
            pid = int(session.tmux("display-message", "-p", "-t", SESSION_NAME, "#{pane_pid}"))
            yield session
        finally:
            subprocess.run(["tmux", "-S", str(session.socket), "kill-server"], capture_output=True, check=False, timeout=20)
            if pid:
                happens(lambda: not is_running(pid), 10)
            delete_transcripts(session_id)


def read_file_of_a_headless_claude() -> dict:
    """What Claude Code's file of a claude -p holds while it runs."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    session_id = str(uuid.uuid4())
    command = [
        "claude",
        "-p",
        f"--model={OUTSIDE_DEPENDENCY_CLAUDE_MODEL}",
        f"--session-id={session_id}",
        "--tools=",
        "--setting-sources=",
        "--strict-mcp-config",
        QUESTION,
    ]
    record: dict = {}

    def has_an_entrypoint_or_ended() -> bool:
        record.update(read_session_file(session_id))
        return "entrypoint" in record or process.poll() is not None

    with tempfile.TemporaryFile("w+") as printed:
        try:
            process = subprocess.Popen(command, cwd=FOLDER, env=environment_for_claude(), stdin=subprocess.DEVNULL, stdout=printed, stderr=subprocess.STDOUT)
        except OSError as error:
            raise OutsideDependencyStepMalfunctioned(f"claude -p couldn't start: {type(error).__name__}") from None
        try:
            happens(has_an_entrypoint_or_ended, 60)
            if not record and process.poll() != 0:
                printed.seek(0)
                how = "hangs" if process.poll() is None else "failed"
                raise OutsideDependencyStepMalfunctioned(f"claude -p {how}, and wrote no session file: {printed.read().strip()[-300:]}")
        finally:
            process.terminate()  # so that claude deletes its file in ~/.claude/sessions
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            delete_transcripts(session_id)
    return record


def wait_for_the_prompt(session: ClaudeInTmux) -> None:
    def is_ready() -> bool:
        return "shift+tab" in session.screen()  # stands below the prompt

    def asks_for_trust() -> bool:
        return "trust this folder?" in session.screen().lower()

    if happens(lambda: is_ready() or asks_for_trust(), 60) and asks_for_trust():
        for _ in range(3):
            if re.search(r"❯ Yes", session.screen()):
                session.press("Enter")
                break
            session.press("Up")
            time.sleep(0.5)
    if not happens(is_ready, 30):
        raise OutsideDependencyStepMalfunctioned(f"claude didn't come to its prompt. Its screen ends with: {session.screen().strip()[-300:]}")


def check(is_right: bool, session: ClaudeInTmux, expected: str) -> None:
    if is_right:
        return
    if re.search(r"not logged in|run /login", session.screen(), re.IGNORECASE):
        raise OutsideDependencyStepMalfunctioned("claude isn't logged in")
    raise OutsideDependencyFailed(f"{expected}. Instead, the rows of the prompt are {session.prompt_rows()}")


def check_line_above_the_prompt(session: ClaudeInTmux) -> None:
    line = session.line_above_the_prompt()
    if not line.startswith("─"):
        raise OutsideDependencyFailed(f"the line right above the prompt should start with ─. Instead, it is {line!r}")


def start_long_turn(session: ClaudeInTmux) -> None:
    session.press("-l", LONG_TASK)
    time.sleep(0.5)
    session.press("Enter")
    if not happens(lambda: read_session_file(session.session_id).get("status") == "busy", 20):
        raise OutsideDependencyStepMalfunctioned("the turn with the long task didn't start")


def read_answers(session_id: str) -> list[dict]:
    return [record for record in read_transcript(session_id) if record.get("type") == "assistant"]


def is_renamed_while_busy(session: ClaudeInTmux, name: str) -> bool:
    """False if the turn had ended before the name was seen, which shows nothing about Claude Code."""
    record: dict = {}

    def is_renamed_or_idle() -> bool:
        record.clear()
        record.update(read_session_file(session.session_id))
        return record.get("name") == name or record.get("status") == "idle"

    def turn_went_to_its_end() -> bool:
        answers = read_answers(session.session_id)[answers_before:]
        if answers and answers[-1].get("error"):  # such as rate_limit, when the usage limit is reached
            raise OutsideDependencyStepMalfunctioned(f"the turn with the long task ended with the error {answers[-1]['error']}")
        return bool(answers) and answers[-1]["message"].get("stop_reason") == "end_turn"

    answers_before = len(read_answers(session.session_id))
    start_long_turn(session)
    session.press("-l", f"/rename {name}")
    time.sleep(0.5)
    session.press("Enter")
    happens(is_renamed_or_idle, 15)
    seen_during_the_turn = record.get("name") == name and record.get("status") == "busy"
    still_missing_during_the_turn = record.get("name") != name and record.get("status") == "busy"
    if not happens(lambda: read_session_file(session.session_id).get("status") == "idle", 120):
        raise OutsideDependencyStepMalfunctioned("the turn with the long task never ended")
    if not happens(turn_went_to_its_end, 5):
        raise OutsideDependencyFailed(f"/rename during a turn should let the turn go on to its end. The screen ends with: {session.screen().strip()[-300:]}")
    if still_missing_during_the_turn or not happens(lambda: read_session_file(session.session_id).get("name") == name, 15):
        raise OutsideDependencyFailed(f"/rename {name}, typed during a turn, should set the name within 15 seconds")
    return seen_during_the_turn


def check_rename_during_a_turn(session: ClaudeInTmux) -> None:
    """Claude Code carries out the command while the turn runs, and the turn goes on to its end."""
    if not any(is_renamed_while_busy(session, f"{NEW_NAME}_{number}") for number in range(1, 4)):
        raise OutsideDependencyStepMalfunctioned(
            "in three turns, each turn had ended before the new name was seen. Does /rename now wait for the end of a turn?"
        )


def test_claude_code_shows_its_prompt_takes_keys_and_writes_its_session_files_as_nn_expects() -> None:
    with claude_in_tmux() as session:
        wait_for_the_prompt(session)
        check(happens(lambda: session.shows(GREY_PROMPT), 15), session, "a new session should show grey text in the bytes of the contract")
        check_line_above_the_prompt(session)

        session.press("-l", TEXT)
        stands_there = happens(lambda: session.prompt_text() == TEXT and len(session.prompt_rows()) > 1, 5)
        check(stands_there, session, "a long text without Enter should stand in the prompt, in several rows")

        session.press(*["C-u"] * 20)
        check(happens(lambda: session.shows(GREY_PROMPT) or session.shows(EMPTY_PROMPT), 5), session, "C-u 20 times should empty the prompt")

        session.press("-l", TEXT)
        time.sleep(0.5)
        session.press("Enter")
        check(happens(lambda: TEXT[:40] not in session.prompt_text(), 10), session, "Enter in a second call, half a second later, should send the text")
        if not happens(lambda: ANSWER.search(session.screen()) is not None, 90):
            raise OutsideDependencyStepMalfunctioned(f"the model didn't answer. The screen ends with: {session.screen().strip()[-400:]}")
        check(happens(lambda: session.shows(EMPTY_PROMPT), 15), session, "after an answer, the empty prompt should have the bytes of the contract")
        check_line_above_the_prompt(session)

        file = read_session_file(session.session_id)
        if file.get("entrypoint") in (None, HEADLESS):
            raise OutsideDependencyFailed(f"the file of a session in tmux should have an entrypoint other than {HEADLESS}. Instead, it holds {file}")
        session.press("-l", f"/rename {NEW_NAME}")
        time.sleep(0.5)
        session.press("Enter")
        if not happens(lambda: read_session_file(session.session_id).get("name") == NEW_NAME, 15):
            name = read_session_file(session.session_id).get("name")
            raise OutsideDependencyFailed(f"/rename {NEW_NAME} should set the name in the session's file within 15 seconds. Instead, the name is {name!r}")
        check_rename_during_a_turn(session)

    headless = read_file_of_a_headless_claude()
    if headless.get("entrypoint") != HEADLESS:
        raise OutsideDependencyFailed(f"the file of a headless claude should have the entrypoint {HEADLESS}. Instead, it holds {headless}")


def read_transcript(session_id: str) -> list[dict]:
    records = []
    for transcript in TRANSCRIPTS.glob(f"*/{session_id}.jsonl"):
        for line in transcript.read_text(encoding="utf-8").splitlines():
            try:
                records.append(json.loads(line))
            except ValueError:  # it is being written
                continue
    return records


def find_message(session_id: str, word: str) -> tuple[dict, str] | None:
    """The origin and the text of the message with this word, as the session got it: at the start of a turn, or during one."""
    for record in read_transcript(session_id):
        attachment = record.get("attachment") or {}
        if record.get("type") == "user" and "origin" in record:
            origin, text = record["origin"], record["message"]["content"]
        elif attachment.get("type") == "queued_command":
            origin, text = attachment.get("origin"), attachment["prompt"]
        else:
            continue
        text = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
        if word in text:
            return origin or {}, text
    return None


def came_during_a_turn(session_id: str, word: str) -> bool:
    """Whether the message with this word came while a turn ran: the turn took it up, or its answer stands between the queueing and the arrival."""
    was_queued = was_answered_since = False
    for record in read_transcript(session_id):
        kind = record.get("type")
        if kind == "assistant":
            was_answered_since = was_queued
        elif word in json.dumps(record):
            if kind == "queue-operation":
                was_queued = True
            elif kind == "user":
                return was_answered_since
            elif (record.get("attachment") or {}).get("type") == "queued_command":
                return True
    return False


def read_queue_operations(session_id: str) -> list[str]:
    return [str(record.get("operation")) for record in read_transcript(session_id) if record.get("type") == "queue-operation"]


def check_message_waits_while_a_menu_is_open(session: ClaudeInTmux, send: Callable[[str], None], text: str, word: str) -> None:
    """The session is idle. Sends the text while /plugins is open, and closes the menu with one Escape."""

    def last_lines() -> str:
        return "\n".join([line for line in session.screen().splitlines() if line.strip()][-3:])

    def shows_closing_words() -> bool:
        return any(words in last_lines().lower() for words in CLOSING_WORDS)

    def is_waiting_at_a_menu() -> bool:
        record = read_session_file(session.session_id)
        return (record.get("status"), record.get("waitingFor")) == ("waiting", "dialog open")

    def check_menu(is_right: bool, expected: str) -> None:
        if not is_right:
            record = read_session_file(session.session_id)
            seen = {"status": record.get("status"), "waitingFor": record.get("waitingFor"), "queue": read_queue_operations(session.session_id)[before:]}
            raise OutsideDependencyFailed(f"{expected}. Instead, there is {seen}, and the screen ends with: {last_lines()}")

    before = len(read_queue_operations(session.session_id))
    session.press("-l", "/plugins")
    time.sleep(0.5)
    session.press("Enter")
    check_menu(happens(is_waiting_at_a_menu, 15), "while /plugins is open, the session's file should have status waiting and waitingFor dialog open")
    check_menu(happens(shows_closing_words, 15), f"one of the last 3 lines of /plugins that aren't empty should hold one of {CLOSING_WORDS}")

    send(text)
    check_menu(happens(lambda: read_queue_operations(session.session_id)[before:] == ["enqueue"], 15), "a message sent while /plugins is open should be queued")
    left_the_queue = happens(
        lambda: read_queue_operations(session.session_id)[before:] != ["enqueue"] or find_message(session.session_id, word) is not None, 10
    )
    check_menu(not left_the_queue, "the message should stay in the queue while /plugins is open")
    check_menu(is_waiting_at_a_menu() and shows_closing_words(), "a message in the queue should leave /plugins open, with the same status and closing words")

    session.press("Escape")
    check_menu(
        happens(lambda: find_message(session.session_id, word) is not None, 30), "after one Escape in /plugins, the message should be taken out of the queue"
    )
    check_menu(read_queue_operations(session.session_id)[before:][-1] != "enqueue", "a line with another operation should show that the message was taken out")


def test_a_message_that_the_tool_writes_to_the_socket_arrives_as_one_from_another_session() -> None:
    """The tool runs in this process, never in a child of the session, whose messages Claude Code would take whatever the settings say."""

    def has_status(status: str) -> bool:
        record = read_session_file(session.session_id)
        return record.get("status") == status and bool(record.get("messagingSocketPath"))

    def send(text: str) -> None:
        """Again for 10 seconds while the tool finds no session, because one look can miss it, and here no daemon makes the tool look again."""
        arguments = ["--from", SENDER, "--to", SESSION_NAME, text]
        code, printed = None, io.StringIO()

        def is_sent_or_in_doubt() -> bool:
            nonlocal code, printed
            printed = io.StringIO()
            with redirect_stdout(printed), redirect_stderr(io.StringIO()):
                code = send_named_agent_message(arguments, folder=folder / "messages", wake_paths=paths, platform="linux")
            return code != 1  # with 1, the session surely doesn't have the message

        happens(is_sent_or_in_doubt, 10)
        if code:
            raise OutsideDependencyFailed(f"the message should be written to the session's socket. Instead, the tool says: {printed.getvalue()[-500:]}")

    def check_arrival(text: str, first_word: str) -> None:
        if not happens(lambda: find_message(session.session_id, first_word) is not None, 90):
            raise OutsideDependencyFailed(f"the message {first_word} should stand in the transcript. The screen ends with: {session.screen().strip()[-300:]}")
        origin, shown = find_message(session.session_id, first_word) or ({}, "")
        if (origin.get("kind"), origin.get("name")) != ("peer", f"message_from_{SENDER}") or text not in shown:
            raise OutsideDependencyFailed(
                f"the message should be whole, with the origin peer and the name message_from_{SENDER}. It is {origin}: {shown[:500]}"
            )

    def write_text(question: str) -> tuple[str, str]:
        first, last = (uuid.uuid4().hex[:12] for _ in range(2))
        return f"{first} {question}\n\nThis is a check by a program. {last}", first

    with tempfile.TemporaryDirectory() as name, claude_in_tmux(REAL_SETTINGS) as session:
        folder = Path(name)
        paths = WakePaths(config=folder / "nn-agents.json", requests=folder / "wake-requests", sessions=SESSION_FILES, worktrees=folder / "worktrees")
        paths.config.write_text(json.dumps({"agents": {SESSION_NAME: {"github_account": "nn-claude"}}}))
        wait_for_the_prompt(session)
        if not happens(lambda: has_status("idle"), 30):
            raise OutsideDependencyStepMalfunctioned(f"the session never got idle. Its file holds {read_session_file(session.session_id)}")

        while_idle, word = write_text(QUESTION)
        send(while_idle)
        check_arrival(while_idle, word)
        if not happens(lambda: any(record.get("type") == "assistant" for record in read_transcript(session.session_id)), 90):
            raise OutsideDependencyFailed("a message to an idle session should start a turn")
        if not happens(lambda: has_status("idle"), 60):
            raise OutsideDependencyStepMalfunctioned("the turn that the first message started never ended")

        start_long_turn(session)
        during_a_turn, word = write_text("Which city is the capital of Italy?")
        send(during_a_turn)
        check_arrival(during_a_turn, word)
        if not came_during_a_turn(session.session_id, word):
            raise OutsideDependencyStepMalfunctioned("no turn was running any more when the second message was sent")
        if not happens(lambda: has_status("idle"), 120):
            raise OutsideDependencyStepMalfunctioned("the turn with the second message never ended")

        check_message_waits_while_a_menu_is_open(session, send, *write_text(QUESTION))
