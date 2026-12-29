"""Tests what section 12 of agent_systems__contract promises: a named agent's session gets its current instructions after a compaction."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from nn.agent_systems.named_agents.named_agent_standing_text_hook import run_standing_text_hook
from nn.agent_systems.named_agents.named_agent_start import start_named_agent
from nn.pinfo.prose_review.reader_report.reader_report__common import half_of_session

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
    return box


@pytest.fixture
def hook(session):
    """Runs the hook as Claude Code does in trial's session, or with other input."""

    def run_hook(event, environment=None, **changes):
        environment = {"NN_AGENT_NAME": session.name} if environment is None else environment
        return run_standing_text_hook({"session_id": session.session_id, **event, **changes}, environment, session.start_paths, run=session.run)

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


def test_after_a_compaction_the_text_has_the_paragraph_of_the_advisor_trial_only_while_it_is_on_and_for_an_even_id(session, hook):
    paragraph = "ASK THE STRONGER MODEL before you begin."
    (session.start_paths.shared_texts / "advisor_trial_line__prompt.md").write_text(paragraph + "\n")
    parities = set()
    for _ in range(20):  # the start draws the session's ID, and its last digit decides who gets the paragraph
        session.write_config(advisor_trial_is_on=True)
        session.tmux.clear()
        session.session_id = start_named_agent(NAME, ACCOUNT, session.start_paths, run=session.run, fresh=True).session.session_id
        is_even = session.session_id[-1] in "02468ace"
        text = session.standing_text.read_text()
        assert (paragraph in text) is is_even
        printed = hook(COMPACTED)
        assert_says_unchanged(printed)
        assert paragraph not in printed
        session.docs[INSTRUCTIONS_ID] = CHANGED
        assert_replaces(hook(COMPACTED), text.replace("LASTING", "CHANGED"))  # with the paragraph if the session has it
        session.docs[INSTRUCTIONS_ID] = INSTRUCTIONS
        session.write_config(advisor_trial_is_on=False)
        printed = hook(COMPACTED)
        assert paragraph not in printed
        if is_even:
            assert_replaces(printed, standing_text_of_a_new_start(session))
        else:
            assert_says_unchanged(printed)
        parities.add(is_even)
        if len(parities) == 2:
            break
    assert parities == {True, False}


def test_after_a_compaction_only_a_session_with_the_paragraph_of_the_reader_reports_sees_that_their_trial_ended(session, hook):
    paragraph = "SAY WHAT MISLED YOU before you park."
    (session.start_paths.shared_texts / "reader_report_at_park__prompt.md").write_text(paragraph + "\n")
    halves = set()
    for _ in range(20):  # the start draws the session's ID, which decides its half
        session.write_reader_report_window(-1, 1)
        session.tmux.clear()
        session.session_id = start_named_agent(NAME, ACCOUNT, session.start_paths, run=session.run, fresh=True).session.session_id
        half = half_of_session(session.session_id)
        assert (paragraph in session.standing_text.read_text()) is (half == "B")
        assert_says_unchanged(hook(COMPACTED))
        session.write_reader_report_window(-2, -1)
        printed = hook(COMPACTED)
        assert paragraph not in printed
        if half == "B":
            assert_replaces(printed, standing_text_of_a_new_start(session))
        else:
            assert_says_unchanged(printed)
        halves.add(half)
        if len(halves) == 2:
            break
    assert halves == {"A", "B"}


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
    printed = hook(COMPACTED)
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
    printed = hook(COMPACTED)
    assert re.search(SAYS_THAT_IT_FAILED, printed) and "UNREACHABLE" not in printed
    if file_changed:
        assert "THE CHANGED PART." in printed and f"FOR ALL AGENTS: you are {NAME}." in printed and re.search(r"\breplaces?\b", printed)
    else:
        assert_says_unchanged(printed)


def test_without_a_shared_text_it_says_so_and_sends_the_agent_to_the_instructions_file(session, hook):
    session.shared_text("named_agent").unlink()
    printed = hook(COMPACTED)
    assert session.shared_text("named_agent").name in printed or re.search(SAYS_THAT_IT_FAILED + r"|\bmissing\b", printed)
    assert_sends_to_the_file(printed, session)


@pytest.mark.parametrize("agent_name", ["trial_coder"])
def test_an_output_of_more_than_10000_characters_only_sends_the_agent_to_the_files_that_hold_its_instructions(session, hook):
    def print_with(letters):
        session.docs[INSTRUCTIONS_ID] = CHANGED.replace("THE CHANGED PART.", "é" * letters)
        return hook(COMPACTED)

    fitting = 100 + 10_000 - len(print_with(100))
    longest = print_with(fitting)
    assert len(longest) == 10_000 and "é" * fitting in longest
    too_long = print_with(fitting + 1)
    assert "é" not in too_long
    assert_sends_to_the_file(too_long, session)
    named = {kind for kind in SHARED_KINDS if re.search(rf"(?<!\w){session.shared_text(kind).name}", too_long)}
    assert named == {"named_agent", "coder"}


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
    """There is something to do for each event: the doc has changed, and main has moved."""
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
    hook_input = json.dumps({"session_id": session.session_id, **event})
    result = subprocess.run(["sh", "-c", command], env=environment, cwd=session.worktree, input=hook_input, capture_output=True, text=True, check=False)
    assert result.returncode == 0
    return result.stdout


def test_claude_code_runs_the_hook_after_a_compaction(session, home):
    session.instructions.write_text(CHANGED)
    assert "THE CHANGED PART." in run_registered_hook(COMPACTED, session, home)


def test_claude_code_runs_the_hook_before_a_compaction(session, home):
    newest = session.move_main()
    assert run_registered_hook(COMPACTS_SOON, session, home) == ""
    assert session.git("rev-parse", "HEAD") == newest
