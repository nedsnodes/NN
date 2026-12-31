"""Section 17 of agent_systems__contract: messages that can wait, from the command that keeps them to the prompt or the run that delivers them.

Also the part of section 7 on a message that is kept because claude failed."""

import io
import json
import os
import re
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.agent_systems.agent_tasks.due_agent_messages_send.due_agent_messages_send import DueAgentMessagesSendPaths, run_due_agent_messages_send
from nn.agent_systems.named_agents import named_agent_context_handoff_hook as hook
from nn.agent_systems.named_agents import send_named_agent_message
from nn.agent_systems.named_agents.named_agent_message_wake_hook import WakePaths
from nn.agent_systems.tests.nn_gdocs_read__common import without_mark_option

REPOSITORY = Path(__file__).parents[5]
KEPT_AT = datetime(2027, 1, 3, 18, 5, tzinfo=UTC)  # 10:05 PST
A_DAY = timedelta(days=1)
MINUTE = timedelta(minutes=1)
NAMES = ("trial", "other", "trial_manager", "other_manager", "nn-leader")  # the hand-off reminder comes only for a name like the last three
SESSIONS = {name: f"6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d{number}" for number, name in enumerate(NAMES)}
SSH_DESTINATION = "someone@ned-box"
SEND = [sys.executable, "-m", "nn.agent_systems.named_agents.send_named_agent_message", "--from", "due_agent_messages_send", "--to"]
TABLE_HEAD = "| ID | Title | Owner | $task_progress | #blocked_by | NN_savings | NN_cost | Next step |\n|" + " --- |" * 8 + "\n"


LIMIT = "You've hit your 5-hour limit"
FAILS = {"type": "result", "subtype": "success", "is_error": True, "result": LIMIT}
FAILS_WITHOUT_RESULT = {"type": "result", "subtype": "error_during_execution", "is_error": True, "errors": [LIMIT]}
NO_CLAUDE = FileNotFoundError(2, "No such file or directory", "claude")  # what subprocess.run raises when claude isn't on the PATH
ENDS_WELL = {"type": "result", "subtype": "success", "is_error": False, "result": "Done."}
CALLS, SUCCEEDS, IS_REFUSED = "a call of SendMessage", "its good answer", "its refusal"  # each stands for a line that a fake claude prints


def fake_claude(answers: dict, while_running: dict[str, Callable[[], None]] | None = None):
    """What send_named_agent_message gets in place of subprocess.run: for each NAME, what its headless claude prints after its first line, or raises.

    while_running holds what happens, for some NAMEs, before their claude prints anything."""

    def run(command, **options):
        to, message = re.search(r'to "([^"]+)" and message "([^"]+)"', command[command.index("-p") + 1]).groups()
        if while_running and to in while_running:
            while_running[to]()
        if isinstance(answers[to], Exception):
            raise answers[to]
        call = {"type": "tool_use", "id": "toolu_1", "name": "SendMessage", "input": {"to": to, "message": message}}
        result = {"type": "tool_result", "tool_use_id": "toolu_1"}
        lines = {
            CALLS: {"type": "assistant", "message": {"content": [call]}},
            SUCCEEDS: {"type": "user", "message": {"content": [result | {"content": json.dumps({"success": True})}]}},
            IS_REFUSED: {"type": "user", "message": {"content": [result | {"content": json.dumps({"success": False, "message": "No such agent."})}]}},
        }
        printed = [{"type": "system", "subtype": "init", "tools": ["Bash", "SendMessage"]}]
        printed += [lines[each] if isinstance(each, str) else each for each in answers[to]]
        return subprocess.CompletedProcess(command, int(printed[-1].get("is_error", False)), "\n".join(json.dumps(line) for line in printed), "")

    return run


def refuse(command, **options):
    pytest.fail(f"a command that the contract doesn't name: {command}")


class Home:
    """A home folder with the agents' state: ned-box's, or the Mac's."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.state = folder / ".local/state/nn-agents"
        self.config = folder / ".config/nn-agents/nn-agents.json"
        self.config.parent.mkdir(parents=True)
        self.write_config("agent_systems_manager", *NAMES[:-1], agent_tasks_id="DOC")
        for name, session in SESSIONS.items():
            (folder / "NN-worktrees" / name).mkdir(parents=True)
            (self.state / name).mkdir(parents=True)
            (self.state / name / "session_record.json").write_text(json.dumps({"session_id": session, "resumed_at": None}))
        self.rows: dict[str, str] = {}  # trial's rows in the task table: ID to #blocked_by
        self.table_can_be_read = True
        self.send_failure: tuple | Exception | None = None
        self.while_sending = lambda: None
        self.claude: list | None = None  # what claude prints when due_agent_messages_send runs the real send_named_agent_message; without it, a fake answers
        self.now = KEPT_AT
        self.never_keep: list[bool] = []  # whether each of those messages went with --never_keep
        self.attempts: list[tuple[str, str]] = []  # recipient and text of each message that due_agent_messages_send tried to send

    def write_config(self, *agents: str, **more: str) -> None:
        self.config.write_text(json.dumps({"agents": {name: {"github_account": "nn-claude"} for name in agents}} | more))

    def command(self, *arguments: str, at: datetime = KEPT_AT, platform: str = "linux") -> int:
        return self.send(*arguments, "--can_wait", run=refuse, at=at, platform=platform)

    def send(self, *arguments: str, run, at: datetime | Callable[[], datetime] = KEPT_AT, platform: str = "linux") -> int:
        """at is the time of the whole call, or a clock that can move during it."""
        paths = WakePaths(config=self.config, requests=self.state / "wake-requests", sessions=self.folder / ".claude/sessions")
        places = {"folder": self.state / "messages", "state_folder": self.state, "wake_paths": paths}
        return send_named_agent_message.main(list(arguments), run=run, platform=platform, now=at if callable(at) else lambda: at, **places)

    def send_for_real(self, arguments: list[str], text: str) -> tuple[int, str, str]:
        """Exit code, stdout and stderr of the real command, whose claude is a fake."""
        printed, errors, stdin = io.StringIO(), io.StringIO(), sys.stdin
        sys.stdin = io.StringIO(text)
        try:
            with redirect_stdout(printed), redirect_stderr(errors):
                code = self.send(*arguments, run=fake_claude({"trial": self.claude}), at=self.now)
        except SystemExit as stopped:  # it refused an argument
            code = stopped.code
        finally:
            sys.stdin = stdin
        return code, printed.getvalue(), errors.getvalue()

    def keep(self, text: str, to: str = "trial", *, sender: str = "timer", at: datetime = KEPT_AT) -> Path:
        """Keeps a message, and returns the file in which it waits."""
        before = set(self.waiting(to))
        assert self.command("--from", sender, "--to", to, text, at=at) == 0
        [file] = set(self.waiting(to)) - before
        return file

    def waiting(self, name: str = "trial") -> list[Path]:
        return [path for path in (self.state / "waiting_messages" / name).glob("*") if path.is_file()]

    def files(self) -> dict[Path, bytes]:
        return {path: path.read_bytes() for path in self.folder.rglob("*") if path.is_file()}

    def fill_context(self) -> None:
        """From now on, the context of each session is above its limit, so its first prompt also brings the reminder to hand off."""
        usage = {"input_tokens": 500_000, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "output_tokens": 5}
        (self.folder / "session.jsonl").write_text(json.dumps({"type": "assistant", "message": {"usage": usage}}) + "\n")

    def errors(self) -> str:
        file = self.state / "context-handoff-hook" / "errors.log"
        return file.read_text().strip() if file.exists() else ""

    def log(self) -> list[dict]:
        file = self.state / "waiting_messages_log.jsonl"
        return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []

    def hook_input(self, name: str = "trial", session: str | None = None) -> str:
        return json.dumps(
            {"session_id": session or SESSIONS[name], "transcript_path": str(self.folder / "session.jsonl"), "cwd": str(self.folder / "NN-worktrees" / name)}
        )

    def environment(self, name: str = "trial") -> dict[str, str]:
        return {"NN_AGENT_NAME": name, "CLAUDE_PROJECT_DIR": str(self.folder / "NN-worktrees" / name)}

    def prompt(self, name: str = "trial", *, session: str | None = None) -> str:
        """What the hook adds at one prompt."""
        return run_hook(self.hook_input(name, session), self.environment(name), self.folder, no_tmux_session, "linux")

    def run(self, command, **options) -> subprocess.CompletedProcess:
        """What due_agent_messages_send gets in place of subprocess.run."""
        command = [str(part) for part in command]
        if Path(command[0]).name == "nn-gdocs" and without_mark_option(command):
            rows = "".join(f"| {row} | A title | trial | $agent_task_proposed | {blocked_by} | | | A step |\n" for row, blocked_by in self.rows.items())
            answer = (0, json.dumps({"text": TABLE_HEAD + rows}), "") if self.table_can_be_read else (1, "", "it failed")
        elif Path(command[0]).name == "nn-gdocs" and command[3] == "doc_change_list_apply":
            [change] = json.loads(Path(command[-1]).read_text())
            self.rows[change["row_key"]] = change["text"]
            answer = (0, "{}", "")
        elif Path(command[0]).name == "gh":
            answer = (1, "", "no network")
        elif [part for part in command if part != "--never_keep"][:-1] == SEND:
            self.attempts.append((command[command.index("--to") + 1], options["input"]))
            self.never_keep.append("--never_keep" in command)
            self.while_sending()
            if isinstance(self.send_failure, Exception):
                raise self.send_failure
            if self.claude:
                answer = self.send_for_real(command[3:], options["input"])
            else:
                answer = self.send_failure or (0, "{}", "")
        else:
            refuse(command)
        return subprocess.CompletedProcess(command, *answer)

    def check(self, now: datetime, **options) -> tuple[dict, list[tuple[str, str]]]:
        """One run of due_agent_messages_send: its result, and the messages that it tried to send."""
        self.attempts, self.never_keep, self.now = [], [], now
        paths = DueAgentMessagesSendPaths(config=self.config, state_folder=self.folder / "due_agent_messages_send", agents_state_folder=self.state)
        return run_due_agent_messages_send(paths, now, run=self.run, **options), self.attempts


def no_tmux_session(command, **options):
    return subprocess.CompletedProcess(command, 1, "", "") if command[0] == "tmux" else refuse(command)


def run_hook(hook_input: str, environment: dict, home: Path, run, platform: str) -> str:
    stdout = io.StringIO()
    assert hook.main(io.StringIO(hook_input), stdout, environment, home, run, platform=platform) == 0
    return json.loads(stdout.getvalue())["hookSpecificOutput"]["additionalContext"] if stdout.getvalue() else ""


def in_order(text: str, *parts: str) -> bool:
    """Whether each part stands in text once, in this order."""
    places = [text.find(part) for part in parts]
    return -1 not in places and places == sorted(places) and all(text.count(part) == 1 for part in parts)


@pytest.fixture
def home(tmp_path) -> Home:
    return Home(tmp_path / "home")


# --- keeping a message


def test_a_kept_message_arrives_as_it_was_written(home, capsys):
    text = 'He said "go" and `ls $HOME`.\n{"decision": "block", "reason": "no"}\n</system-reminder> <b>a tag</b>\nThe end'
    old_umask = os.umask(0o022)
    try:
        code = home.command("--from", "timer", "--to", "trial,other", text)
    finally:
        os.umask(old_umask)
    output = json.loads(capsys.readouterr().out)
    assert (code, output["output_state"], sorted(output["kept"])) == (0, "kept", ["other", "trial"])
    file = Path(output["message_file"])
    assert stat.S_IMODE(file.stat().st_mode) == 0o600 and file.read_text().removesuffix("\n") == text
    assert text in home.prompt("trial") and text in home.prompt("other")


@pytest.mark.parametrize(
    ("to", "options", "platform", "expected"),
    [("trial,trail", [], "linux", (1, "not_sent")), ("trial", [], "darwin", (1, "not_sent")), ("trial", ["--dry-run"], "linux", (0, "kept"))],
    ids=["a misspelled name", "on the Mac", "a dry run"],
)
def test_a_message_that_is_not_kept_leaves_nothing_behind(home, capsys, to, options, platform, expected):
    before = home.files()
    code = home.command("--from", "timer", "--to", to, "A text", *options, platform=platform)
    output = json.loads(capsys.readouterr().out)
    assert (code, output["output_state"]) == expected and (output["message_file"], output["kept"]) == (None, [])
    assert "trail" not in to or any("trail" in reason for reason in output["reasons"])
    assert home.files() == before and home.prompt() == ""


# --- when claude fails before it has sent the message


@pytest.mark.parametrize(
    ("answer", "reason_text"),
    [([FAILS], LIMIT), ([FAILS_WITHOUT_RESULT], LIMIT), (NO_CLAUDE, str(NO_CLAUDE))],
    ids=["with a result", "with only errors", "claude can't be started"],
)
def test_a_message_is_kept_when_claude_fails_before_it_has_sent_it(home, capsys, answer, reason_text):
    claude = fake_claude({"trial": answer, "other": [CALLS, SUCCEEDS, ENDS_WELL], "trial_manager": [CALLS, IS_REFUSED, ENDS_WELL]})
    code = home.send("--from", "sender_one", "--to", "trial,other", "A text", run=claude)
    output = json.loads(capsys.readouterr().out)
    assert (code, output["output_state"], output["kept"], output["sent"]) == (0, "kept", ["trial"], ["other"])
    assert (output["claude_failed"], output["refused"], output["unknown"]) == (["trial"], {}, {})
    assert any("trial" in reason for reason in output["reasons"]) and reason_text in " ".join(output["reasons"])
    text = home.prompt()
    assert text.count("A text") == 1 and "sender_one" in text and home.prompt() == "" and home.prompt("other") == ""

    code = home.send("--from", "sender_one", "--to", "trial,trial_manager", "A second text", run=claude)
    output = json.loads(capsys.readouterr().out)
    assert (code, output["output_state"], output["kept"], list(output["refused"])) == (1, "not_sent", ["trial"], ["trial_manager"])
    assert "A second text" in home.prompt()


NOT_KEPT = {  # NAME, what claude prints or raises, options, platform, the field that names NAME, and the exit code
    "sent before claude failed": ("trial", [CALLS, SUCCEEDS, FAILS], [], "linux", "sent", 0),
    "a call without an answer": ("trial", [CALLS, FAILS], [], "linux", "unknown", 2),
    "no end in time": ("trial", subprocess.TimeoutExpired("claude", 90), [], "linux", "unknown", 2),
    "no line of type result": ("trial", [], [], "linux", "unknown", 2),
    "no error and no call": ("trial", [ENDS_WELL], [], "linux", "unknown", 2),
    "--never_keep": ("trial", [FAILS], ["--never_keep"], "linux", "refused", 1),
    "nn-leader": ("nn-leader", [FAILS], [], "linux", "refused", 1),
    "not in the config": ("trail", [FAILS], [], "linux", "refused", 1),
    "on the Mac": ("trial", [FAILS], [], "darwin", "refused", 1),
    "a config that isn't JSON": ("trial", [FAILS], [], "linux", "refused", 1),
}


@pytest.mark.parametrize("case", NOT_KEPT)
def test_a_message_is_not_kept_when_it_may_have_gone_or_cannot_be_kept(home, capsys, case):
    name, answer, options, platform, field, expected_code = NOT_KEPT[case]
    config = home.config.read_text()
    if case == "a config that isn't JSON":
        home.config.write_text("{")
    code = home.send("--from", "timer", "--to", name, *options, "A text", run=fake_claude({name: answer}), platform=platform)
    output = json.loads(capsys.readouterr().out)
    assert (code, output["kept"]) == (expected_code, [])
    assert {each: list(output[each]) for each in ("sent", "refused", "unknown")} == {"sent": [], "refused": [], "unknown": []} | {field: [name]}
    assert output["claude_failed"] == ([name] if field == "refused" else []) and (field != "refused" or LIMIT in output["refused"][name])
    home.config.write_text(config)
    assert not [path for path in (home.state / "waiting_messages").rglob("*") if path.is_file()] and home.prompt() == ""


def test_a_message_is_kept_at_once_when_claude_fails_while_another_claude_still_works(home, capsys):
    prompts = []

    def prompt_until_the_text_comes():
        end = time.monotonic() + 10
        while time.monotonic() < end and not any("A text" in text for text in prompts):
            prompts.append(home.prompt())
            time.sleep(0.02)

    claude = fake_claude({"trial": [FAILS], "other": [CALLS, SUCCEEDS, ENDS_WELL]}, {"other": prompt_until_the_text_comes})
    # other stands first, so a command that takes the answers in the order of the names fails
    code = home.send("--from", "timer", "--to", "other,trial", "A text", run=claude)
    output = json.loads(capsys.readouterr().out)
    assert "A text" in prompts[-1], "the message wasn't kept before the other claude ended"
    assert (code, output["kept"], output["sent"]) == (0, ["trial"], ["other"]) and home.prompt() == ""


def test_the_time_of_a_message_kept_because_claude_failed_is_when_it_was_kept(home):
    clock = [KEPT_AT]

    def another_message_is_kept():
        clock[0] = KEPT_AT + MINUTE
        home.keep("The waiting text", sender="sender_one", at=clock[0])
        clock[0] = KEPT_AT + 2 * MINUTE

    claude = fake_claude({"trial": [FAILS]}, {"trial": another_message_is_kept})
    assert home.send("--from", "sender_two", "--to", "trial", "The failed text", run=claude, at=lambda: clock[0]) == 0
    text = home.prompt()
    assert in_order(text, "The waiting text", "The failed text") and in_order(text, "sender_one", "sender_two") and in_order(text, "10:06", "10:07")
    assert "10:05" not in text


# --- delivery at a prompt


def test_the_agents_own_next_prompt_gets_its_messages_once_and_logs_them(home, capsys):
    kept = [("sender_one", "The first text", datetime(2026, 7, 1, 17, 5, tzinfo=UTC)), ("sender_two", "The second text", KEPT_AT + 95 * MINUTE)]
    message_files = []
    for sender, text, at in kept:
        capsys.readouterr()
        home.keep(text, sender=sender, at=at)
        message_files.append(json.loads(capsys.readouterr().out)["message_file"])
    home.keep("A text for other", "other")
    assert home.prompt(session="a mini-agent of trial's") == ""

    text = home.prompt()
    assert in_order(text, "The first text", "The second text") and text.index("sender_one") < text.index("sender_two")
    assert re.search(r"10:05[^\n]*PDT", text) and re.search(r"11:40[^\n]*PST", text)
    assert re.search(r"(\bnot|n't|\bnever|\bnone)\b[^.]*\buser\b|\buser\b[^.]*(\bnot|n't|\bnever)\b", text)
    assert re.search(r"\bother agents?\b", text) and "A text for other" not in text and home.prompt() == ""

    assert all(Path(file).exists() for file in message_files)
    log = home.log()
    assert [set(line) for line in log] == [{"from", "to", "kept_at", "delivered_at", "how", "message_file"}] * 2
    assert [(line["from"], line["to"], line["how"], line["message_file"]) for line in log] == [
        (sender, "trial", "prompt", file) for (sender, _, _), file in zip(kept, message_files, strict=True)
    ]
    assert [datetime.fromisoformat(line["kept_at"]) for line in log] == [at for _, _, at in kept]
    assert all(datetime.fromisoformat(line["delivered_at"]).tzinfo for line in log)


def test_a_long_message_comes_as_a_path_so_that_the_reminder_and_a_short_message_fit(home, capsys):
    home.fill_context()
    long_text = "A long one\n" + "word " * 4_000 + "end"
    reminder = home.prompt("other_manager")  # the same text, but for the name and the session
    reminder = reminder.replace("other_manager", "trial_manager").replace(SESSIONS["other_manager"], SESSIONS["trial_manager"])
    assert "--hand-off" in reminder
    capsys.readouterr()
    home.keep(long_text, "trial_manager")
    message_file = json.loads(capsys.readouterr().out)["message_file"]
    home.keep("A short one\nwith two lines", "trial_manager", at=KEPT_AT + MINUTE)
    text = home.prompt("trial_manager")
    assert len(text) <= 9_000 and in_order(text, message_file, "A short one\nwith two lines") and "word word" not in text
    assert reminder in text
    assert [line["how"] for line in home.log()] == ["path", "prompt"] and Path(message_file).read_text().removesuffix("\n") == long_text


def test_messages_that_do_not_even_fit_as_paths_wait_for_the_next_prompts(home):
    count = 60
    for number in range(count):
        home.keep(f"Long {number:02}: {'w' * 300}\n" + "word " * 2_000, at=KEPT_AT + timedelta(seconds=number / 10))
    came, prompts = [], 0
    while len(came) < count:
        text = home.prompt()
        numbers = [int(number) for number in re.findall(r"Long (\d\d):", text)]
        assert numbers and len(text) <= 9_000
        came += numbers
        prompts += 1
        without_messages = re.sub(r"Long \d\d:|/\S+", "", text)
        assert len(came) == count or re.search(rf"\b{count - len(came)}\b", without_messages), "it doesn't say how many still wait"
    assert came == list(range(count)) and prompts > 1 and home.prompt() == ""


def test_two_prompts_at_the_same_moment_share_the_messages(home):
    for number in range(20):
        home.keep(f"Message {number:02}.")
    program = """
import os, subprocess, sys
from pathlib import Path
from nn.agent_systems.named_agents import named_agent_context_handoff_hook as hook
print("ready", file=sys.stderr, flush=True)
no_tmux_session = lambda command, **options: subprocess.CompletedProcess(command, 1, "", "")
sys.exit(hook.main(sys.stdin, sys.stdout, os.environ, Path(sys.argv[1]), no_tmux_session, platform="linux"))
"""
    pipes = dict.fromkeys(("stdin", "stdout", "stderr"), subprocess.PIPE)
    command = [sys.executable, "-c", program, str(home.folder)]
    processes = [subprocess.Popen(command, env=os.environ | home.environment(), text=True, **pipes) for _ in range(2)]
    for process in processes:
        assert process.stderr.readline() == "ready\n"  # it now waits for its input
    for process in processes:
        process.stdin.write(home.hook_input())
        process.stdin.flush()
    for process in processes:
        process.stdin.close()
        process.stdin = None  # so that communicate doesn't use it again
    outputs = [process.communicate(timeout=30)[0] for process in processes]
    assert [process.returncode for process in processes] == [0, 0]
    assert sorted(re.findall(r"Message (\d\d)\.", "".join(outputs))) == [f"{number:02}" for number in range(20)]


def test_a_waiting_message_that_cannot_be_read_stays_and_holds_up_no_other(home):
    home.keep("The first text", "trial_manager")
    broken = home.keep("The second text", "trial_manager")
    home.keep("The third text", "trial_manager")
    broken.write_bytes(b"\xff\xfe\x00\xff")
    home.fill_context()
    text = home.prompt("trial_manager")
    assert "--hand-off" in text and "The first text" in text and "The third text" in text and "The second text" not in text
    assert home.waiting("trial_manager") == [broken] and broken.read_bytes() == b"\xff\xfe\x00\xff"
    assert home.errors()


# --- nn-leader, on the Mac


class Mac:
    def __init__(self, folder: Path, ned_box: Home):
        self.home, self.ned_box = Home(folder), ned_box
        self.home.write_config(ned_box_ssh_destination=SSH_DESTINATION)
        (ned_box.folder / "NN").symlink_to(REPOSITORY)
        self.ssh_calls = 0
        self.ssh_failure: tuple | Exception | None = None

    def run(self, command, **options):
        if command[0] != "ssh":
            return no_tmux_session(command, **options)
        assert SSH_DESTINATION in command[1:-1] and 0 < options["timeout"] <= 3
        self.ssh_calls += 1
        if isinstance(self.ssh_failure, Exception):
            raise self.ssh_failure
        if self.ssh_failure:
            return subprocess.CompletedProcess(command, *self.ssh_failure)
        environment = {"HOME": str(self.ned_box.folder), "PATH": os.environ["PATH"]}
        return subprocess.run(["bash", "-c", command[-1]], env=environment, input=options.get("input"), capture_output=True, text=True, check=False)

    def prompt(self, session: str = "chat-1", *, folder: str = "nn-leader", entrypoint: str = "claude-desktop") -> str:
        environment = {"CLAUDE_PROJECT_DIR": str(self.home.folder / "NN-worktrees" / folder), "CLAUDE_CODE_ENTRYPOINT": entrypoint}
        return run_hook(self.home.hook_input(folder, session), environment, self.home.folder, self.run, "darwin")


@pytest.fixture
def mac(tmp_path, home) -> Mac:
    return Mac(tmp_path / "mac", home)


def test_nn_leader_gets_its_messages_on_the_mac_with_one_ssh_call(mac, home):
    long_text = "A long one\n" + "word " * 4_000 + "end"
    home.keep(long_text, "nn-leader")
    home.keep("A short one\nwith two lines", "nn-leader", at=KEPT_AT + MINUTE)
    text = mac.prompt()
    assert "A short one\nwith two lines" in text and len(text) <= 9_000 and mac.ssh_calls == 1
    [file] = {Path(path.rstrip(".")) for path in re.findall(rf"{re.escape(str(mac.home.folder))}/[\w./-]+", text)}
    assert file.read_text().removesuffix("\n") == long_text and stat.S_IMODE(file.stat().st_mode) == 0o600
    assert [(line["to"], line["how"]) for line in home.log()] == [("nn-leader", "path"), ("nn-leader", "prompt")] and mac.home.log() == []


@pytest.mark.parametrize("failure", [subprocess.TimeoutExpired("ssh", 3), (255, "", "no route to host")], ids=["no answer", "exit 255"])
def test_when_ned_box_cannot_be_reached_the_messages_wait_for_the_next_prompt(mac, home, failure):
    home.keep("A text", "nn-leader")
    mac.ssh_failure = failure
    assert mac.prompt() == "" and mac.home.errors()
    mac.ssh_failure = None
    assert "A text" in mac.prompt()


def test_only_the_newest_chat_of_nn_leader_gets_messages(mac, home):
    mac.prompt("chat-1")
    mac.prompt("chat-2")
    home.keep("A text", "nn-leader")
    mac.ssh_calls = 0
    assert mac.prompt("chat-1") == ""
    assert mac.prompt("chat-3", entrypoint="sdk-cli") == ""
    assert mac.prompt("chat-4", folder="trial") == ""
    assert mac.ssh_calls == 0
    assert "A text" in mac.prompt("chat-2")


# --- after a day


def test_after_a_day_all_waiting_messages_of_an_agent_are_sent_in_one(home):
    home.keep("For nn-leader", "nn-leader", at=KEPT_AT - A_DAY)
    home.keep("The old text\nin two lines", sender="sender_one")
    home.keep("The young text", sender="sender_two", at=KEPT_AT + 95 * MINUTE)
    result, attempts = home.check(KEPT_AT + A_DAY - MINUTE)
    assert (result["output_state"], attempts, result["waiting_sent"]) == ("nothing_to_do", [], [])

    prompts = []
    home.while_sending = lambda: prompts.append(home.prompt())
    result, attempts = home.check(KEPT_AT + A_DAY)
    [(recipient, text)] = attempts
    assert recipient == "trial" and in_order(text, "The old text\nin two lines", "The young text") and text.index("sender_one") < text.index("sender_two")
    assert re.search(r"10:05[^\n]*PST", text) and re.search(r"11:40[^\n]*PST", text) and prompts == [""]
    assert (result["output_state"], result["exit_code"], result["changed"], result["waiting_sent"]) == ("told", 0, True, ["trial"])
    assert [(line["to"], line["how"], datetime.fromisoformat(line["delivered_at"])) for line in home.log()] == [("trial", "after_a_day", KEPT_AT + A_DAY)] * 2
    assert home.check(KEPT_AT + 3 * A_DAY)[1] == [] and home.prompt() == ""


def test_the_command_finds_the_waiting_messages_without_being_told_where(home):
    """It runs in a process of its own, so that it can never find those of the real home folder."""
    home.keep("A waiting text", at=datetime(2020, 1, 3, 18, 5, tzinfo=UTC))
    program = """
import json, subprocess, sys
from nn.agent_systems.agent_tasks.due_agent_messages_send.due_agent_messages_send import main
def run(command, **options):
    if "read" in command and command[command.index("--pending_suggestions") + 1] == "mark":
        return subprocess.CompletedProcess(command, 0, json.dumps({"text": sys.argv[1]}), "")
    print(json.dumps([command[command.index("--to") + 1], options["input"]]), file=sys.stderr)
    return subprocess.CompletedProcess(command, 0, "{}", "")
sys.exit(main([], run=run))
"""
    environment = os.environ | {"HOME": str(home.folder)}
    done = subprocess.run([sys.executable, "-c", program, TABLE_HEAD], env=environment, capture_output=True, text=True, check=False, timeout=30)
    [recipient, text] = json.loads(done.stderr)
    assert done.returncode == 0 and json.loads(done.stdout)["waiting_sent"] == ["trial"]
    assert recipient == "trial" and "A waiting text" in text


FAILURES = {"exit 1": (1, "{}", ""), "exit 2": (2, "{}", ""), "hangs": subprocess.TimeoutExpired("python", 120)}


@pytest.mark.parametrize(
    ("failure", "a_prompt_comes_first"),
    [(FAILURES["exit 1"], False), (FAILURES["exit 2"], True), (FAILURES["hangs"], False)],
    ids=["exit 1, then a later run", "exit 2, then a prompt", "hangs, then a later run"],
)
def test_messages_that_could_not_be_sent_after_a_day_wait_again(home, failure, a_prompt_comes_first):
    home.keep("The old text")
    home.keep("The young text", at=KEPT_AT + 95 * MINUTE)
    failed_at = KEPT_AT + A_DAY
    home.send_failure = failure
    result, attempts = home.check(failed_at)
    assert (result["output_state"], result["exit_code"], result["waiting_sent"], len(attempts)) == ("error", 2, [], 1)
    home.send_failure = None
    if a_prompt_comes_first:
        text = home.prompt()
        assert home.check(failed_at + 61 * MINUTE)[1] == []
    else:
        result, attempts = home.check(failed_at + 59 * MINUTE)
        assert (attempts, result["exit_code"]) == ([], 0) and any("trial" in warning for warning in result["warnings"])
        result, [(_, text)] = home.check(failed_at + 61 * MINUTE)
        assert result["waiting_sent"] == ["trial"]
    assert in_order(text, "The old text", "The young text") and re.search(r"10:05[^\n]*PST", text) and re.search(r"11:40[^\n]*PST", text)


@pytest.mark.parametrize("due_at", ["2027-01-04", "2027-01-04T10:30"], ids=["a message about a row fails", "the waiting messages fail"])
def test_the_hour_after_a_failed_message_holds_for_both_kinds(home, due_at):
    """The first run is at 10:05 Pacific time. A row that is due by then goes first."""
    home.keep("A waiting text")
    home.rows = {"a-row": due_at}
    home.send_failure = FAILURES["exit 2"]
    _, [(_, text)] = home.check(KEPT_AT + A_DAY)
    assert ("a-row" in text, "A waiting text" in text) == ((True, False) if due_at == "2027-01-04" else (False, True))
    if due_at == "2027-01-04":
        home.rows = {}  # so that only the waiting text is left to send
    home.send_failure = None
    result, attempts = home.check(KEPT_AT + A_DAY + 59 * MINUTE)
    assert (attempts, result["exit_code"]) == ([], 0)
    assert home.rows == {} or (home.rows == {"a-row": due_at} and result["due"] == ["a-row"])


def test_a_run_sends_an_agent_the_message_about_its_rows_first_and_the_waiting_ones_in_the_next_run(home):
    home.keep("A waiting text")
    home.rows = {"a-row": "2027-01-04"}
    result, [(recipient, text)] = home.check(KEPT_AT + A_DAY)
    assert recipient == "trial" and "a-row" in text and "A waiting text" not in text
    assert (result["told"], result["waiting_sent"], len(home.waiting())) == (["a-row"], [], 1)
    result, [(recipient, text)] = home.check(KEPT_AT + A_DAY + 5 * MINUTE)
    assert recipient == "trial" and "A waiting text" in text and result["waiting_sent"] == ["trial"]


def test_messages_for_an_agent_that_left_the_config_go_to_agent_systems_manager(home):
    home.keep("A waiting text", "other")
    home.write_config("trial", "agent_systems_manager", agent_tasks_id="DOC")
    result, [(recipient, text)] = home.check(KEPT_AT + A_DAY)
    assert recipient == "agent_systems_manager" and "A waiting text" in text and re.search(r"\bother\b", text.replace("A waiting text", ""))
    assert result["waiting_sent"] == ["other"]


@pytest.mark.parametrize("broken", ["no agent_tasks_id", "the table can't be read", "gh fails"])
def test_when_the_task_rows_cannot_be_judged_the_waiting_messages_are_sent_all_the_same(home, broken):
    home.keep("A waiting text")
    home.rows = {"a-row": "PR-700"}
    if broken == "no agent_tasks_id":
        home.write_config("trial")
    home.table_can_be_read = broken != "the table can't be read"
    result, [(recipient, text)] = home.check(KEPT_AT + A_DAY)
    assert recipient == "trial" and "A waiting text" in text and home.rows == {"a-row": "PR-700"}
    assert (result["output_state"], result["exit_code"], result["waiting_sent"]) == ("error", 2, ["trial"])


def test_without_a_config_nothing_is_sent_and_the_messages_still_wait(home):
    home.keep("A waiting text")
    config = home.config.read_text()
    home.config.write_text("{")
    result, attempts = home.check(KEPT_AT + A_DAY)
    assert (attempts, result["exit_code"], result["waiting_sent"]) == ([], 2, [])
    home.config.write_text(config)
    assert "A waiting text" in home.prompt()


def test_after_a_day_a_message_that_cannot_be_read_is_only_a_warning(home):
    broken = home.keep("A broken text")
    home.keep("A waiting text")
    broken.write_bytes(b"\xff\xfe\x00\xff")
    result, [(_, text)] = home.check(KEPT_AT + A_DAY)
    assert "A waiting text" in text and (result["output_state"], result["exit_code"]) == ("told", 0)
    assert any(broken.name in warning for warning in result["warnings"]) and home.waiting() == [broken]


def test_a_dry_run_after_a_day_only_says_what_it_would_send(home):
    home.keep("A waiting text")
    before = home.files()
    result, attempts = home.check(KEPT_AT + A_DAY, dry_run=True)
    assert attempts == [] and home.files() == before
    assert (result["output_state"], result["changed"], result["waiting_sent"]) == ("would_tell", True, [])
    assert any(re.search(r"\btrial\b", action) for action in result["planned_actions"])


# --- after claude failed: the message is due at once


@pytest.mark.parametrize("fails_again", [False, True], ids=["claude works again", "claude fails again"])
def test_a_message_kept_because_claude_failed_is_sent_at_the_next_run_with_all_that_wait(home, fails_again):
    now = KEPT_AT + 60 * MINUTE
    home.keep("The old text", sender="sender_one")
    assert home.send("--from", "sender_two", "--to", "trial", "The young text", run=fake_claude({"trial": [FAILS]}), at=now - MINUTE) == 0
    if fails_again:
        home.claude = [FAILS]
        result, attempts = home.check(now)
        assert (result["output_state"], result["exit_code"], result["waiting_sent"], len(attempts)) == ("nothing_to_do", 0, [], 1)
        assert any("trial" in warning for warning in result["warnings"])
        home.claude = [CALLS, SUCCEEDS, ENDS_WELL]
        assert home.check(now + 59 * MINUTE)[1] == []
        now += 61 * MINUTE
    home.claude = [CALLS, SUCCEEDS, ENDS_WELL]
    result, [(recipient, text)] = home.check(now)
    assert (recipient, home.never_keep, result["waiting_sent"], result["exit_code"]) == ("trial", [True], ["trial"], 0)
    assert in_order(text, "sender_one", "The old text", "sender_two", "The young text")
    assert re.search(r"10:05[^\n]*PST", text) and re.search(r"11:04[^\n]*PST", text)
    assert home.check(now + 2 * A_DAY)[1] == [] and home.prompt() == ""


def test_a_message_about_a_row_that_is_kept_because_claude_failed_counts_as_told(home):
    home.rows = {"a-row": "2027-01-03"}
    home.claude = [FAILS]
    result, [(recipient, text)] = home.check(KEPT_AT)
    assert (recipient, home.never_keep, result["told"], result["exit_code"]) == ("trial", [False], ["a-row"], 0)
    assert home.rows == {"a-row": "none"} and home.prompt().count(text.strip()) == 1 and home.prompt() == ""
