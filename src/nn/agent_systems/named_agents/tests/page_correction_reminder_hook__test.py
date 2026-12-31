"""Tests what section 22 of agent_systems__contract promises: about every 50,000 new tokens, an agent is reminded to correct wrong pages, and no Bash call shows an error."""

import io
import json
import os
import re
import subprocess
import sys
import uuid
from dataclasses import fields
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.agent_systems.named_agents.page_correction_reminder_hook import PageCorrectionReminderPaths, main, run_page_correction_reminder_hook
from nn.common.prompt_file__common import read_prompt_file
from nn.common.trial_share__common import find_trial_number

REPOSITORY = next(folder for folder in Path(__file__).resolve().parents if (folder / ".claude" / "settings.json").is_file())
TRIAL, NAME, LEADER = "page_correction_reminder", "trial", "nn-leader"
TEXT = read_prompt_file(REPOSITORY / "src/nn/agent_systems/named_agents/page_correction_reminder__prompt.md").strip()
NOW = datetime(2026, 12, 30, 20, tzinfo=UTC)
FIRST_TIMESTAMP = NOW - timedelta(minutes=20)


def entry(context, moment=NOW, **more):
    """An assistant entry whose own numbers give this context in use."""
    new = min(context, 1_003)
    usage = {"input_tokens": min(new, 3), "cache_creation_input_tokens": max(new - 3, 0), "cache_read_input_tokens": context - new, "output_tokens": 700}
    message = {"role": "assistant", "content": [{"type": "text", "text": "Done."}], "usage": usage}
    return {"type": "assistant", "isSidechain": False, "timestamp": stamp(moment), "message": message, **more}


def stamp(moment):
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Session:
    """One session of an agent, whose Bash calls end one after the other."""

    def __init__(self, agents, name=NAME, session_id=None, *, first_timestamp=FIRST_TIMESTAMP):
        self.agents, self.session_id = agents, session_id or str(uuid.uuid4())
        worktree = agents.paths.worktrees_folder / name
        self.environment = {"NN_AGENT_NAME": name, "CLAUDE_PROJECT_DIR": str(worktree), "CLAUDE_CODE_ENTRYPOINT": "cli"}
        self.transcript = agents.paths.claude_projects_folder / "-worktree" / f"{self.session_id}.jsonl"
        self.transcript.parent.mkdir(exist_ok=True)
        prompt = {"type": "user", "timestamp": stamp(first_timestamp), "message": {"role": "user", "content": "Start up."}, "origin": {"kind": "human"}}
        self.write({"type": "mode", "mode": "normal"}, prompt)
        self.hook_input = {
            "session_id": self.session_id,
            "transcript_path": str(self.transcript),
            "cwd": str(worktree),
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "ls"},
            "tool_response": {"stdout": "README.md\n"},
            "tool_use_id": "toolu_1",
        }
        if name != LEADER:
            record = agents.paths.state_folder / name / "session_record.json"
            record.parent.mkdir(exist_ok=True)
            record.write_text(json.dumps({"session_id": self.session_id, "resumed_at": None}))

    def write(self, *records):
        with self.transcript.open("a") as file:
            file.writelines(json.dumps(record) + "\n" for record in records)

    def call(self, context=None, *, command="ls", now=NOW):
        """What the hook prints after a Bash call, and the lines that it adds to the log. With a context, that is what is in use from now on."""
        if context is not None:
            self.write(entry(context))
        self.hook_input["tool_input"]["command"] = command
        logged = len(self.agents.log())
        printed = run_page_correction_reminder_hook(self.hook_input, self.environment, self.agents.paths, now=now.timestamp())
        return printed or None, self.agents.log()[logged:]


class Agents:
    """The temporary machine, and the paths of the hook in it."""

    def __init__(self, box):
        self.box = box
        park_fields = {field.name: getattr(box.park_paths, field.name) for field in fields(box.park_paths)}
        self.paths = PageCorrectionReminderPaths(**park_fields, home=box.folder / "home")
        self.set_percentage(100)

    def set_percentage(self, percentage):
        """None leaves the trial out of the config."""
        names = (NAME, "trial_coder", "trial_test_coder", "trial_coder_2")
        shares = {"another_trial": 100} | ({} if percentage is None else {TRIAL: percentage})
        self.box.write_config(agents={name: {"github_account": "test-account"} for name in names}, trial_percentages=shares)

    def log(self):
        file = self.paths.state_folder / "page_correction_reminders.jsonl"
        return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []

    def add_nn_leader(self, **changes):
        """A session of nn-leader's in the desktop app. No session record names it."""
        session = Session(self, LEADER)
        folder = str(self.paths.home / "NN-worktrees" / LEADER)
        session.environment = {"CLAUDE_PROJECT_DIR": folder, "CLAUDE_CODE_ENTRYPOINT": "claude-desktop"} | changes
        session.hook_input["cwd"] = folder
        return session


@pytest.fixture
def agents(box_without_git):
    return Agents(box_without_git)


def is_reminder(printed):
    output = json.loads(printed)["hookSpecificOutput"]
    return output == {"hookEventName": "PostToolUse", "additionalContext": TEXT}


NOTHING = (None, [])

FOUR_CALLS_AT_ONCE = """
import json, sys
from pathlib import Path
from nn.agent_systems.named_agents.page_correction_reminder_hook import PageCorrectionReminderPaths, run_page_correction_reminder_hook
call = json.loads(sys.argv[1])
paths = PageCorrectionReminderPaths(**{name: Path(path) for name, path in call["paths"].items()})
print("ready", flush=True)
sys.stdin.readline()
print(json.dumps(run_page_correction_reminder_hook(call["hook_input"], call["environment"], paths, now=call["now"])))
"""


def call_four_times_at_once(session):
    """Each call in a process of its own. Returns what the four print."""
    paths = {field.name: str(getattr(session.agents.paths, field.name)) for field in fields(session.agents.paths)}
    call = json.dumps({"paths": paths, "hook_input": session.hook_input, "environment": session.environment, "now": NOW.timestamp()})
    command = [sys.executable, "-c", FOUR_CALLS_AT_ONCE, call]
    processes = [subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(4)]
    assert [process.stdout.readline() for process in processes] == ["ready\n"] * 4
    for process in processes:
        process.stdin.write("go\n")
        process.stdin.flush()
    answers = [process.communicate(timeout=60) for process in processes]
    assert [process.returncode for process in processes] == [0] * 4, answers
    return [json.loads(printed) for printed, _ in answers]


def test_the_reminder_comes_once_for_every_50_000_new_tokens(agents):
    session = Session(agents)

    def assert_reminds(call, context, since):
        printed, [line] = call
        assert is_reminder(printed)
        expected = {"agent": NAME, "session_id": session.session_id, "context_tokens": context, "tokens_since_mark": since, "shown": True}
        assert {field: line[field] for field in expected} == expected and line["at"]

    assert session.call(30_000, now=FIRST_TIMESTAMP + timedelta(seconds=599)) == NOTHING
    assert session.call(90_000, now=FIRST_TIMESTAMP + timedelta(seconds=600)) == NOTHING  # it only sets the mark
    assert session.call(40_000) == NOTHING  # as after a compaction, so the mark moves down
    assert session.call(89_999) == NOTHING
    assert_reminds(session.call(90_000), 90_000, 50_000)
    assert [session.call() for _ in range(5)] == [NOTHING] * 5

    session.write(entry(900_000, isSidechain=True))
    assert session.call() == NOTHING
    two_requests = entry(180_000)
    two_requests["message"]["usage"]["iterations"] = [{"type": "message", **entry(90_000)["message"]["usage"]} for _ in range(2)]
    session.write(two_requests)
    assert session.call() == NOTHING

    assert_reminds(session.call(310_000), 310_000, 220_000)
    assert session.call() == NOTHING
    assert session.call(40_000) == NOTHING
    assert session.call(89_999) == NOTHING
    assert_reminds(session.call(90_000), 90_000, 50_000)
    assert session.call(140_000, command="uv run python -m nn.agent_systems.named_agents.named_agent_park trial nn-claude --note -") == NOTHING
    assert_reminds(session.call(), 140_000, 50_000)

    session.write(entry(190_000))
    logged = len(agents.log())
    printed = [text for text in call_four_times_at_once(session) if text]
    assert len(printed) == 1 and is_reminder(printed[0]) and len(agents.log()) == logged + 1

    another = Session(agents)
    assert another.call(0) == NOTHING
    assert another.call(100_000) == NOTHING
    assert another.call(149_999) == NOTHING


def find_id(is_right):
    """A session ID whose number in the trial is right."""
    return next(
        session_id for session_id in (str(uuid.UUID(int=number, version=4)) for number in range(10_000)) if is_right(find_trial_number(TRIAL, session_id))
    )


def test_who_is_reminded_and_whose_calls_change_nothing(agents):
    def call_twice(session):
        """The first call sets the mark, and at the second one 50,000 tokens are new."""
        assert session.call(100_000) == NOTHING
        return session.call(150_000)

    def assert_is_shown(call, name):
        printed, [line] = call
        assert is_reminder(printed) and (line["agent"], line["shown"]) == (name, True)

    assert_is_shown(call_twice(Session(agents)), NAME)

    agents.set_percentage(0)
    elsewhere = str(agents.box.folder / "elsewhere")
    by_project_folder, by_cwd = agents.add_nn_leader(), agents.add_nn_leader()
    by_project_folder.hook_input["cwd"] = elsewhere
    del by_cwd.environment["CLAUDE_PROJECT_DIR"]
    for session in (by_project_folder, by_cwd):
        assert_is_shown(call_twice(session), LEADER)
    older, newer = agents.add_nn_leader(), agents.add_nn_leader()
    assert older.call(100_000) == newer.call(100_000) == NOTHING
    assert_is_shown(older.call(150_000), LEADER)

    for percentage, session_id in ((50, find_id(lambda number: number >= 50)), (0, find_id(lambda number: number < 50))):
        agents.set_percentage(percentage)
        session = Session(agents, session_id=session_id)
        printed, [line] = call_twice(session)
        assert printed is None and (line["agent"], line["session_id"], line["shown"]) == (NAME, session_id, False)
        assert session.call() == NOTHING

    def assert_changes_nothing(session):
        session.write(entry(100_000))
        before = agents.box.files_and_contents()
        assert session.call() == NOTHING and agents.box.files_and_contents() == before
        session.write(entry(150_000))
        before = agents.box.files_and_contents()
        assert session.call() == NOTHING and agents.box.files_and_contents() == before

    agents.set_percentage(100)
    of_a_subagent = Session(agents)
    of_a_subagent.hook_input |= {"agent_id": "a1b2c3d4", "agent_type": "general-purpose"}
    assert_changes_nothing(of_a_subagent)
    for name in ("trial_coder", "trial_test_coder", "trial_coder_2"):
        assert_changes_nothing(Session(agents, name))
    of_nobody = Session(agents)
    of_nobody.hook_input["cwd"] = elsewhere
    of_nobody.environment = {"CLAUDE_PROJECT_DIR": elsewhere, "CLAUDE_CODE_ENTRYPOINT": "cli"}
    assert_changes_nothing(of_nobody)
    not_its_own = Session(agents)
    Session(agents)  # now the session record names this one
    assert_changes_nothing(not_its_own)
    assert_changes_nothing(agents.add_nn_leader(CLAUDE_CODE_ENTRYPOINT="sdk-cli"))
    for percentage in (None, "50"):
        agents.set_percentage(percentage)
        assert_changes_nothing(Session(agents))
        assert_changes_nothing(agents.add_nn_leader())


def test_the_command_prints_the_reminder_and_stays_silent_about_errors(agents, tmp_path):
    session = Session(agents)

    def run_main(stdin=None):
        printed = io.StringIO()
        assert main(io.StringIO(json.dumps(session.hook_input) if stdin is None else stdin), printed, session.environment, agents.paths) == 0
        return printed.getvalue()

    # main has no time of its own, so this session began 20 minutes before the real now
    session.transcript.unlink()
    session = Session(agents, first_timestamp=datetime.now(UTC) - timedelta(minutes=20))
    session.write(entry(100_000))
    assert run_main() == ""
    session.write(entry(150_000))
    assert is_reminder(run_main())
    assert run_main() == ""

    session.write(entry(200_000))
    good_transcript, good_config = session.transcript.read_text(), agents.paths.config.read_text()
    assert run_main("{") == ""
    session.transcript.unlink()
    assert run_main() == ""
    session.transcript.write_bytes(b"\xff\xfe\x00\x81\n")
    assert run_main() == ""
    session.transcript.write_text(good_transcript)
    agents.paths.config.write_text("{")
    assert run_main() == ""
    agents.paths.config.write_text(good_config)
    state = [agents.paths.state_folder, *agents.paths.state_folder.rglob("*")]
    modes = {path: path.stat().st_mode for path in state}
    for path in state:
        path.chmod(0o500 if path.is_dir() else 0o400)
    try:
        assert run_main() == ""
    finally:
        for path, mode in modes.items():
            path.chmod(mode)
    assert is_reminder(run_main())  # it was due all the time

    groups = json.loads((REPOSITORY / ".claude" / "settings.json").read_text())["hooks"]["PostToolUse"]
    [(group, command)] = [(group, hook["command"]) for group in groups for hook in group["hooks"] if "page_correction_reminder_hook" in hook["command"]]
    assert group.get("matcher", "") in ("", "*") or re.fullmatch(group["matcher"], "Bash")

    def run_registered_hook(home, project, path):
        environment = {"PATH": path, "HOME": str(home), "CLAUDE_PROJECT_DIR": str(project), "NN_AGENT_NAME": NAME, "CLAUDE_CODE_ENTRYPOINT": "cli"}
        hook_input = json.dumps(session.hook_input)
        return subprocess.run(["/bin/sh", "-c", command], env=environment, cwd=project, input=hook_input, capture_output=True, text=True, check=False)

    home = tmp_path / "home_with_nn"
    links = {
        "NN/.venv": Path(sys.prefix),
        "NN/src": REPOSITORY / "src",
        ".config/nn-agents": agents.paths.instructions_folder,
        ".local/state/nn-agents": agents.paths.state_folder,
    }
    for link, target in links.items():
        (home / link).parent.mkdir(parents=True, exist_ok=True)
        (home / link).symlink_to(target)
    project = home / "NN-worktrees" / NAME
    project.mkdir(parents=True)
    session = Session(agents, first_timestamp=datetime.now(UTC) - timedelta(minutes=20))
    session.hook_input["cwd"] = str(project)
    session.write(entry(100_000))
    first = run_registered_hook(home, project, os.environ["PATH"])
    assert (first.returncode, first.stdout, first.stderr) == (0, "", "")
    session.write(entry(150_000))
    second = run_registered_hook(home, project, os.environ["PATH"])
    assert second.returncode == 0 and is_reminder(second.stdout)

    empty_home, empty_project, programs = (tmp_path / name for name in ("empty_home", "empty_project", "programs"))
    for folder in (empty_home, empty_project, programs):
        folder.mkdir()
    for program in ("sh", "cat", "printf", "echo", "grep", "sed", "head", "tr", "test", "true", "env"):
        [found, *_] = [folder / program for folder in (Path("/bin"), Path("/usr/bin")) if (folder / program).exists()]
        (programs / program).symlink_to(found)
    for path in (os.environ["PATH"], str(programs)):
        result = run_registered_hook(empty_home, empty_project, path)
        assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
