"""outside_dependency_test: the real Claude Code still shows its prompt, takes keys from tmux and writes its session files as NN expects.

agent_systems__contract, section 18, says what named_agents_reconnect_and_continue expects of the prompt, the keys and /rename, and section 1,
"Running sessions", what the entrypoint in a session's file tells. One throwaway session and one headless claude each answer one question on the
cheapest model.
Run it with: uv run pytest --tb=line -o addopts="--import-mode=importlib" FILE
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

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
ANSWER = re.compile(r"^● Paris\b", re.MULTILINE)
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


@contextmanager
def claude_in_tmux() -> Iterator[ClaudeInTmux]:
    """Ends the session in any case, and deletes its transcript."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    session_id = str(uuid.uuid4())
    claude = [
        "claude", f"--model={OUTSIDE_DEPENDENCY_CLAUDE_MODEL}", f"--name={SESSION_NAME}", f"--session-id={session_id}", "--tools=", "--setting-sources=", "--strict-mcp-config",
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

    headless = read_file_of_a_headless_claude()
    if headless.get("entrypoint") != HEADLESS:
        raise OutsideDependencyFailed(f"the file of a headless claude should have the entrypoint {HEADLESS}. Instead, it holds {headless}")
