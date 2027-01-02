"""Tests what section 12 of agent_systems__contract promises: after a compaction, a named agent gets its current instructions and its talk with the user."""

import dataclasses
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from nn.agent_systems.named_agents import named_agent_context_handoff_hook
from nn.agent_systems.named_agents.named_agent_standing_text_hook import run_standing_text_hook
from nn.agent_systems.named_agents.named_agent_start import start_named_agent
from nn.agent_systems.named_agents.tests.transcript_records__common import (
    A_CALL,
    A_SENT_MESSAGE,
    AN_INTERRUPTION,
    hears,
    is_compacted,
    is_never_read,
    is_read_at_work,
    types,
    works,
    writes,
)

REPOSITORY = next(folder for folder in Path(__file__).resolve().parents if (folder / ".claude" / "settings.json").is_file())
NAME, ACCOUNT, INSTRUCTIONS_ID = "trial", "test-account", "INSTRUCTIONS"
INSTRUCTIONS = "THE INTRODUCTION.\n\n## At the Start\n\nTHE FIRST READS.\n\n## Durable\n\nTHE LASTING PART.\n"
CHANGED = INSTRUCTIONS.replace("LASTING", "CHANGED")
SHARED_KINDS = ("named_agent", "test_manager", "coder", "test_coder")
COMPACTED = {"hook_event_name": "SessionStart", "source": "compact"}
COMPACTS_SOON = {"hook_event_name": "PreCompact", "trigger": "auto"}


@pytest.fixture
def session(box):
    """trial's session, as a real start leaves it: its session record, its standing text and a worktree on main."""
    box.instruct(INSTRUCTIONS)
    box.session_id = start_named_agent(box.name, ACCOUNT, box.start_paths, run=box.run).session.session_id
    box.commands.clear()
    box.talk = box.record.parent / "talk_with_user.md"
    has_in_its_transcript(box, hears("Please review."), writes("Reviewed."))
    return box


def has_in_its_transcript(box, *records):
    box.transcript = box.write_transcript(box.session_id, text="".join(json.dumps(record) + "\n" for record in records))


@pytest.fixture
def hook(session):
    """Runs the hook as Claude Code does in trial's session, or with other input."""

    def run_hook(event, environment=None, **changes):
        environment = {"NN_AGENT_NAME": session.name} if environment is None else environment
        hook_input = {"session_id": session.session_id, "transcript_path": str(session.transcript), **event, **changes}
        return run_standing_text_hook(hook_input, environment, session.start_paths, run=session.run)

    return run_hook


def standing_text_of_a_new_start(box):
    """What a start would now make of the instructions. The hook must print the same."""
    old = box.standing_text.read_text() if box.standing_text.exists() else None
    box.tmux.clear()
    record = box.record.read_text()
    start_named_agent(box.name, ACCOUNT, box.start_paths, run=box.run, fresh=True)
    text = box.standing_text.read_text()
    box.record.write_text(record)
    box.standing_text.unlink() if old is None else box.standing_text.write_text(old)
    return text


def assert_replaces(printed, text):
    """A line that says so, and then the whole new text."""
    assert printed.strip().endswith(text.strip())
    before = printed.strip().removesuffix(text.strip())
    assert re.search(r"\breplaces?\b", before) and re.search(r"\bsystem prompt\b", before)
    # If the session is reopened later, its system prompt is newer again, and it counts, not this text. The exact words aren't promised.
    reopened = before[re.search(r"\breopen(s|ed)?\b", before).start() :]
    counts = r"\b[^.]*(?<!not )(?<!n't )\b(counts?|applies|wins)\b"
    assert re.search(r"\bsystem prompt\b[^.]*\bnewer\b", reopened) and re.search(r"\b(system prompt|it)" + counts, reopened), before
    assert not re.search(r"\b(this|the) text( below)?\b[^.]*\b(newer|counts?|applies|wins)\b", reopened), before


def assert_says_unchanged(printed):
    assert re.search(r"\bunchanged\b", printed) and not any(text in printed for text in ("LASTING PART", "FIRST READS", "FOR ALL AGENTS"))


def assert_sends_to_the_file(printed, box):
    assert re.search(r"\bread\b", printed, re.IGNORECASE) and box.instructions.name in printed
    assert not any(text in printed for text in ("LASTING PART", "FOR ALL AGENTS"))


def assert_sends_to_the_talk(printed, box):
    """What the hook prints begins with the line that gives the file, whatever comes after it about the instructions."""
    line = printed.splitlines()[0]
    assert str(box.talk) in line and re.search(r"\bread\b", line, re.IGNORECASE), printed


SAYS_THAT_IT_FAILED = r"\b(could not|couldn't|cannot|can't|failed)\b"


@pytest.mark.parametrize(
    "instructions", [INSTRUCTIONS, INSTRUCTIONS.replace("THE FIRST READS", "OTHER READS")], ids=["same doc", "only the start's part changed"]
)
def test_after_a_compaction_unchanged_instructions_are_only_said_to_be_so(session, hook, instructions):
    session.docs[INSTRUCTIONS_ID] = instructions
    before = session.standing_text.read_text()
    printed = hook(COMPACTED)
    assert_says_unchanged(printed)
    assert not re.search(SAYS_THAT_IT_FAILED, printed) and session.standing_text.read_text() == before


@pytest.mark.parametrize("instructions", [CHANGED, CHANGED.replace("## Durable", "## Something else")], ids=["changed", "no durable part any more"])
def test_after_each_compaction_changed_instructions_are_printed_whole(session, hook, instructions):
    session.docs[INSTRUCTIONS_ID] = instructions
    before = session.standing_text.read_text()
    printed = [hook(COMPACTED), hook(COMPACTED)]
    assert session.standing_text.read_text() == before  # it still holds what is in the system prompt
    text = standing_text_of_a_new_start(session)
    assert "THE CHANGED PART." in text and text != before
    for each in printed:
        assert_replaces(each, text)


@pytest.mark.parametrize("agent_name", ["trial_coder"])
@pytest.mark.parametrize("kind", ["named_agent", "coder"])
def test_after_each_compaction_a_changed_shared_text_counts_as_changed_instructions(session, hook, kind):
    session.shared_text(kind).write_text("THIS IS NEW, {name}.\n")
    before = session.standing_text.read_text()
    printed = [hook(COMPACTED), hook(COMPACTED)]
    assert session.standing_text.read_text() == before
    text = standing_text_of_a_new_start(session)
    assert "THIS IS NEW, trial_coder." in text
    for each in printed:
        assert_replaces(each, text)


def test_an_older_sessions_standing_text_does_not_count_as_what_is_in_the_system_prompt(session, hook):
    """The new session's shared text is missing, so its system prompt holds the instructions file itself."""
    text, shared = session.standing_text.read_text(), session.shared_text("named_agent").read_text()
    session.shared_text("named_agent").unlink()
    session.tmux.clear()
    session.session_id = start_named_agent(NAME, ACCOUNT, session.start_paths, run=session.run, fresh=True).session.session_id
    session.shared_text("named_agent").write_text(shared)
    assert_replaces(hook(COMPACTED), text)


def test_without_the_file_with_the_standing_text_the_text_is_printed(session, hook):
    session.standing_text.unlink()
    has_in_its_transcript(session, types("Go."), writes("Done."))
    printed = hook(COMPACTED)
    assert_sends_to_the_talk(printed, session)
    assert not session.standing_text.exists()
    assert_replaces(printed, standing_text_of_a_new_start(session))


def fails(match, error=None):
    def respond(command):
        if not match(command):
            return None
        if error:
            raise error
        return subprocess.CompletedProcess(command, 1, "", "it failed")

    return respond


def is_gdocs(command):
    return command[0].endswith("nn-gdocs")


@pytest.mark.parametrize("error", [None, subprocess.TimeoutExpired("nn-gdocs", 10)], ids=["fails", "hangs"])
@pytest.mark.parametrize("file_changed", [False, True])
def test_when_the_export_fails_it_says_so_and_goes_by_the_instructions_file(session, hook, error, file_changed):
    session.docs[INSTRUCTIONS_ID] = INSTRUCTIONS.replace("LASTING", "UNREACHABLE")
    if file_changed:
        session.instructions.write_text(CHANGED)
    session.answers.append(fails(is_gdocs, error))
    has_in_its_transcript(session, types("Go."), writes("Done."))
    printed = hook(COMPACTED)
    assert_sends_to_the_talk(printed, session)
    assert re.search(SAYS_THAT_IT_FAILED, printed) and "UNREACHABLE" not in printed
    if file_changed:
        assert "THE CHANGED PART." in printed and f"FOR ALL AGENTS: you are {NAME}." in printed and re.search(r"\breplaces?\b", printed)
    else:
        assert_says_unchanged(printed)


def test_without_a_shared_text_it_says_so_and_sends_the_agent_to_the_instructions_file(session, hook):
    session.shared_text("named_agent").unlink()
    has_in_its_transcript(session, types("Go."), writes("Done."))
    printed = hook(COMPACTED)
    assert_sends_to_the_talk(printed, session)
    assert "Done." in session.talk.read_text()
    assert session.shared_text("named_agent").name in printed or re.search(SAYS_THAT_IT_FAILED + r"|\bmissing\b", printed)
    assert_sends_to_the_file(printed, session)


@pytest.mark.parametrize("agent_name", ["trial_coder"])
def test_an_output_of_more_than_10000_characters_only_sends_the_agent_to_the_files_that_hold_its_instructions(session, hook):
    """The line about the talk with the user counts too, and always stands there."""
    has_in_its_transcript(session, types("Go."), writes("Done."))

    def print_with(letters):
        session.docs[INSTRUCTIONS_ID] = CHANGED.replace("THE CHANGED PART.", "é" * letters)
        return hook(COMPACTED)

    fitting = 100 + 10_000 - len(print_with(100))
    longest = print_with(fitting)
    assert len(longest) == 10_000 and "é" * fitting in longest
    assert_sends_to_the_talk(longest, session)
    too_long = print_with(fitting + 1)
    assert "é" not in too_long
    assert_sends_to_the_talk(too_long, session)
    assert_sends_to_the_file(too_long, session)
    named = {kind for kind in SHARED_KINDS if re.search(rf"(?<!\w){session.shared_text(kind).name}", too_long)}
    assert named == {"named_agent", "coder"}


# --- After a compaction, the talk with the user


TALK = [  # the file holds the texts that begin with KEPT, in the order of their numbers, and none with GONE
    hears("GONE"), works("GONE"), writes("KEPT 1 Shall I merge it?"),
    types("KEPT 2 Yes"), A_SENT_MESSAGE, writes("KEPT 3 Merged."),
    *is_compacted("GONE"),
    hears("GONE"), works("GONE"), is_read_at_work("KEPT 4 Now the docs."), works("GONE"), works("KEPT 5 I start with the first one."), A_CALL,
    is_never_read("GONE"),
    *is_compacted("GONE"),
]  # fmt: skip


@pytest.mark.parametrize("has_previous_dialog", [True, False])
def test_after_a_compaction_in_the_middle_of_a_turn_the_file_holds_the_sessions_talk_with_the_user(session, hook, has_previous_dialog):
    """Also what was said before an earlier compaction. An older file, which others could read, is replaced."""
    session.write_state(session.talk, "GONE, from an earlier compaction")
    session.talk.chmod(0o644)
    session.dialog.unlink(missing_ok=True)
    if has_previous_dialog:
        session.write_state(session.dialog, "THE TALK OF THE SESSION BEFORE")
    has_in_its_transcript(session, *TALK)
    printed = hook(COMPACTED)
    assert_sends_to_the_talk(printed, session)
    assert_says_unchanged(printed)
    talk = session.talk.read_text()
    assert re.findall(r"KEPT \d|GONE", talk) == [f"KEPT {number}" for number in range(1, 6)], talk
    first_lines = talk[: talk.index("KEPT 1")]
    assert str(session.transcript) in first_lines and (str(session.dialog) in first_lines) is has_previous_dialog
    assert session.talk.stat().st_mode & 0o777 == 0o600


def message(number):
    """1,000 characters that are 2,000 bytes, and a part of them is easy to tell from the whole."""
    return f"<{number:03}" + "é" * 992 + f"{number:03}>"


def assert_says_how_much_is_left_out(talk, box, gone):
    """The number may count the line above each message too."""
    first_lines = talk[: talk.index("<")].replace(str(box.transcript), "").replace(str(box.dialog), "")
    numbers = [int(number.replace(",", "")) for number in re.findall(r"\d[\d,]*", first_lines)]
    assert any(1_000 * gone <= number <= 1_100 * gone for number in numbers), first_lines


def test_a_long_talk_loses_its_oldest_messages_until_the_file_has_50000_characters(session, hook):
    messages = [message(number) for number in range(100)]
    has_in_its_transcript(session, *((types, writes)[number % 2](text) for number, text in enumerate(messages)))
    session.write_state(session.dialog, "THE TALK OF AN EARLIER SESSION")
    hook(COMPACTED)
    talk = session.talk.read_text()
    first = next(number for number, text in enumerate(messages) if text in talk)
    places = [talk.find(text) for text in messages[first:]]
    assert -1 not in places and places == sorted(places) and talk.count("é") == 992 * (100 - first)
    assert 48_500 <= len(talk) <= 50_000  # one more message wouldn't fit
    assert_says_how_much_is_left_out(talk, session, first)
    assert str(session.dialog) not in talk  # the first message here doesn't answer what stands at its end


def test_the_users_newest_message_and_what_follows_it_stay_whole_however_long_they_are(session, hook):
    """What follows it is the agent's answer, and the line that says that the user then interrupted the agent, which isn't a typed message."""
    newest, answer = "<ä" + "ä" * 30_000 + ">", "<ö" + "ö" * 30_000 + ">"
    [interruption] = AN_INTERRUPTION["message"]["content"]
    has_in_its_transcript(session, types(message(0)), writes(message(1)), types(newest), works(answer), A_CALL, AN_INTERRUPTION)
    hook(COMPACTED)
    talk = session.talk.read_text()
    places = [talk.find(text) for text in (newest, answer, interruption["text"])]
    assert -1 not in places and places == sorted(places) and "é" not in talk
    assert_says_how_much_is_left_out(talk, session, 2)


NOTHING_READ = {
    "only another agent's message": [hears("GONE"), writes("GONE"), *is_compacted("GONE")],
    "a message of the user's that is still to come": [hears("GONE"), writes("GONE"), is_never_read("GONE"), *is_compacted("GONE")],
}


@pytest.mark.parametrize("records", NOTHING_READ.values(), ids=NOTHING_READ)
def test_without_a_message_of_the_users_that_the_session_read_nothing_is_said_of_a_talk(session, hook, records):
    session.write_state(session.talk, "GONE, from an earlier compaction")
    has_in_its_transcript(session, *records)
    printed = hook(COMPACTED)
    assert_says_unchanged(printed)
    assert not session.talk.exists() and session.talk.name not in printed and str(session.transcript) not in printed


@pytest.mark.parametrize("case", ["no transcript", "the file can't be written"])
def test_when_the_talk_cannot_be_given_the_line_names_the_transcript_and_the_instructions_follow(session, hook, case):
    has_in_its_transcript(session, types("Go."), writes("Done."))
    if case == "no transcript":
        session.write_state(session.talk, "from an earlier compaction")
        session.transcript.unlink()
    else:
        session.talk.mkdir()
        (session.talk / "file").write_text("in the way")
    session.docs[INSTRUCTIONS_ID] = CHANGED
    printed = hook(COMPACTED)
    line = printed.splitlines()[0]
    assert str(session.transcript) in line and re.search(SAYS_THAT_IT_FAILED, line), printed
    assert "THE CHANGED PART." in printed and not session.talk.is_file()


def test_nn_leaders_newest_session_in_the_desktop_app_gets_only_its_talk(box):
    """No tool started it, so it has no session record and no NN_AGENT_NAME. An old chat stays open there after a hand-off."""
    home = box.folder / "mac"
    folder, state_folder = home / "NN-worktrees" / "nn-leader", home / ".local" / "state" / "nn-agents"
    for each in (folder, state_folder, home / ".config" / "nn-agents"):
        each.mkdir(parents=True)
    (home / ".config" / "nn-agents" / "nn-agents.json").write_text("{}")
    paths = dataclasses.replace(box.start_paths, worktrees_folder=folder.parent, state_folder=state_folder)
    talk = state_folder / "nn-leader" / "talk_with_user.md"
    old, new = "11111111-2222-4333-8444-555555555555", "66666666-2222-4333-8444-555555555555"

    def run_in(session_id, run_hook, entrypoint="claude-desktop"):
        box.session_id = session_id
        has_in_its_transcript(box, types("Go."), writes("Done."))
        hook_input = {"session_id": session_id, "transcript_path": str(box.transcript), "cwd": str(folder)}
        return run_hook(hook_input, {"CLAUDE_PROJECT_DIR": str(folder), "CLAUDE_CODE_ENTRYPOINT": entrypoint})

    def prompt(hook_input, environment):  # the hook that notes which session is the newest
        named_agent_context_handoff_hook.main(io.StringIO(json.dumps(hook_input)), io.StringIO(), environment, home, box.run, platform="darwin")

    def compact(event):
        return lambda hook_input, environment: run_standing_text_hook({**hook_input, **event}, environment, paths, run=box.run, home=home, platform="darwin")

    for session_id in (old, new):
        run_in(session_id, prompt)
    box.commands.clear()
    assert run_in(old, compact(COMPACTED)) is None
    assert run_in(new, compact(COMPACTED), entrypoint="sdk-cli") is None and not talk.exists()
    printed = run_in(new, compact(COMPACTED))
    assert str(talk) in printed and len(printed.strip().splitlines()) == 1 and "Done." in talk.read_text()
    assert run_in(new, compact(COMPACTS_SOON)) is None
    assert box.commands == []  # no export of the instructions, and no move of the worktree


def merge(box):
    """GitHub lists the worktree's own commit in a pull request that was merged into main."""
    box.pull_requests[box.commit("local")] = [{"merged_at": "2026-12-08T10:00:00Z", "base": {"ref": "main"}}]


@pytest.mark.parametrize("change", [lambda box: None, merge], ids=["on main", "merged"])
def test_before_a_compaction_the_worktree_moves_to_the_newest_main(session, hook, change):
    change(session)
    newest = session.move_main()
    assert hook(COMPACTS_SOON) is None
    assert session.git("rev-parse", "HEAD") == newest and session.git("branch", "--show-current") == ""


STAYS = {
    "a branch without own commits": lambda box: box.git("switch", "-q", "-c", "trial/task"),
    "edited": lambda box: (box.worktree / "first").write_text("edited"),
    "staged": lambda box: ((box.worktree / "first").write_text("edited"), box.git("add", "first")),
    "untracked": lambda box: (box.worktree / "untracked").write_text("new"),
    "own commit": lambda box: box.commit("local"),
    "origin can't be reached": lambda box: box.git("remote", "set-url", "origin", str(box.folder / "gone"), folder=box.repository),
}


def worktree_state(box):
    return box.git("rev-parse", "HEAD"), box.git("status", "--porcelain", "--branch"), (box.worktree / "first").read_text()


@pytest.mark.parametrize("change", STAYS.values(), ids=STAYS)
def test_before_a_compaction_any_other_worktree_stays_as_it_was(session, hook, change):
    session.move_main()
    change(session)
    before = worktree_state(session)
    assert hook(COMPACTS_SOON) is None
    assert worktree_state(session) == before


NOT_ITS_OWN = {
    "no agent": (lambda box: None, {"environment": {}}),
    "another session": (lambda box: None, {"session_id": "11111111-2222-4333-8444-555555555555"}),
    "no record": (lambda box: box.record.unlink(), {}),
    "damaged record": (lambda box: box.record.write_text("{damaged"), {}),
}


def assert_does_nothing(box, run_hook):
    """There is something to do for each event: the doc has changed, the user has talked with the agent, and main has moved."""
    has_in_its_transcript(box, types("Go."), writes("Done."))
    box.docs[INSTRUCTIONS_ID] = CHANGED
    box.move_main()
    before = box.files_and_contents(), worktree_state(box)
    assert run_hook() is None
    assert box.gdocs_commands() == [] and (box.files_and_contents(), worktree_state(box)) == before


@pytest.mark.parametrize("event", [COMPACTED, COMPACTS_SOON], ids=["after", "before"])
@pytest.mark.parametrize(("change", "options"), NOT_ITS_OWN.values(), ids=NOT_ITS_OWN)
def test_in_a_session_that_is_not_the_agents_own_nothing_happens(session, hook, event, change, options):
    change(session)
    assert_does_nothing(session, lambda: hook(event, **options))


@pytest.mark.parametrize("source", ["startup", "resume", "clear"])
def test_when_a_session_starts_in_another_way_nothing_happens(session, hook, source):
    assert_does_nothing(session, lambda: hook(COMPACTED, source=source))


def test_without_git_gh_and_nn_gdocs_the_hook_still_works(session, hook):
    session.answers.append(fails(lambda command: True, FileNotFoundError("no such program")))
    assert hook(COMPACTS_SOON) is None
    assert_says_unchanged(hook(COMPACTED))


def test_input_that_is_not_json_is_no_error(tmp_path):
    command = [sys.executable, "-m", "nn.agent_systems.named_agents.named_agent_standing_text_hook"]
    environment = {**os.environ, "HOME": str(tmp_path), "NN_AGENT_NAME": NAME}
    result = subprocess.run(command, env=environment, input="{damaged", capture_output=True, text=True, check=False)
    assert (result.returncode, result.stdout) == (0, "")


@pytest.fixture
def home(session):
    """A home folder in which the tools' default paths lead to the temporary machine, and ~/NN to this checkout. It has no nn-gdocs."""
    home = session.folder / "home"
    links = {
        "NN/.venv": Path(sys.prefix),
        "NN/src": REPOSITORY / "src",
        "NN-worktrees": session.start_paths.worktrees_folder,
        ".config/nn-agents": session.start_paths.instructions_folder,
        ".local/state/nn-agents": session.start_paths.state_folder,
    }
    for link, target in links.items():
        (home / link).parent.mkdir(parents=True, exist_ok=True)
        (home / link).symlink_to(target)
    return home


def run_registered_hook(event, session, home):
    """Runs the command in .claude/settings.json, which may hide errors, so that only its effect shows whether it worked."""
    groups = json.loads((REPOSITORY / ".claude" / "settings.json").read_text())["hooks"][event["hook_event_name"]]
    [(group, command)] = [(group, hook["command"]) for group in groups for hook in group["hooks"] if "named_agent_standing_text_hook" in hook["command"]]
    for reason in [event["source"]] if "source" in event else ["auto", "manual"]:
        assert group.get("matcher", "") in ("", "*") or re.fullmatch(group["matcher"], reason)
    environment = {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "CLAUDE_PROJECT_DIR": str(REPOSITORY),
        "NN_AGENT_NAME": NAME,
        "GIT_CONFIG_GLOBAL": "/dev/null",
    }
    hook_input = json.dumps({"session_id": session.session_id, "transcript_path": str(session.transcript), **event})
    result = subprocess.run(["sh", "-c", command], env=environment, cwd=session.worktree, input=hook_input, capture_output=True, text=True, check=False)
    assert result.returncode == 0
    return result.stdout


def test_claude_code_runs_the_hook_after_a_compaction(session, home):
    session.instructions.write_text(CHANGED)
    has_in_its_transcript(session, types("Go."), writes("Done."))
    printed = run_registered_hook(COMPACTED, session, home)
    assert "THE CHANGED PART." in printed and session.talk.name in printed.splitlines()[0] and "Done." in session.talk.read_text()


def test_claude_code_runs_the_hook_before_a_compaction(session, home):
    newest = session.move_main()
    assert run_registered_hook(COMPACTS_SOON, session, home) == ""
    assert session.git("rev-parse", "HEAD") == newest
