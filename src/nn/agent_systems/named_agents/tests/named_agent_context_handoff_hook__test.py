import io
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.agent_systems.named_agents import named_agent_context_handoff_hook as hook
from nn.agent_systems.named_agents.named_agent_context_handoff_hook import build_park_waits_reminder
from nn.agent_systems.named_agents.named_agent_create import NAMED_AGENT_NAME_PATTERN
from nn.agent_systems.named_agents.tests.transcript_records__common import is_compacted

LIMITS = {
    **dict.fromkeys(("trial-manager", "trial_coder", "trial_test_coder", "trial_coder_2", "nn-leader"), 45),
    **dict.fromkeys(("trial-expert", "trial_expert", "trial_expert_2"), 50),
}


def assistant(tokens: int, sidechain: bool = False) -> str:
    usage = {"input_tokens": 2, "cache_read_input_tokens": tokens - 2 - 10, "cache_creation_input_tokens": 10, "output_tokens": 50}
    return json.dumps({"type": "assistant", "isSidechain": sidechain, "message": {"usage": usage}})


def assistant_after_advice(first: int, last: int) -> str:
    """An entry that covers two requests, with a question to the advisor between them. Its usage holds the sum of the two."""
    one, two = (json.loads(assistant(tokens))["message"]["usage"] for tokens in (first, last))
    advisor = {"input_tokens": first + 5_000, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "output_tokens": 7_000}
    requests = [{"type": "message", **one}, {"type": "advisor_message", **advisor}, {"type": "message", **two}]
    usage = {key: one[key] + two[key] for key in one} | {"iterations": requests}
    return json.dumps({"type": "assistant", "isSidechain": False, "message": {"usage": usage}})


@pytest.fixture
def home(tmp_path: Path) -> Path:
    for name in LIMITS:
        (tmp_path / "NN-worktrees" / name).mkdir(parents=True)
    return tmp_path


def write_transcript(home: Path, *lines: str) -> Path:
    transcript = home / "session.jsonl"
    transcript.write_text("\n".join(lines) + "\n")
    return transcript


def run(home: Path, transcript: Path, project: str = "trial-manager", session: str = "s1", tmux: str | None = "/tmp/tmux-1000/default,1,0") -> str:
    stdin = io.StringIO(json.dumps({"session_id": session, "transcript_path": str(transcript), "cwd": "/elsewhere"}))
    stdout = io.StringIO()
    environ = {"CLAUDE_PROJECT_DIR": str(home / "NN-worktrees" / project)} | ({} if tmux is None else {"TMUX": tmux})
    assert hook.main(stdin, stdout, environ, home) == 0
    return stdout.getvalue()


def test_name_pattern_matches_named_agent_create():
    assert hook.NAMED_AGENT_NAME_PATTERN.pattern == NAMED_AGENT_NAME_PATTERN.pattern


@pytest.mark.parametrize(("agent", "limit"), LIMITS.items())
def test_each_kind_of_agent_is_reminded_just_above_its_limit(home, agent, limit):
    assert run(home, write_transcript(home, assistant(limit * 10_000 - 1)), project=agent) == ""
    assert run(home, write_transcript(home, assistant(limit * 10_000)), project=agent) != ""


@pytest.mark.parametrize(("agent", "limit"), LIMITS.items())
def test_the_reminder_names_the_percentage_the_limit_and_the_command(home, agent, limit):
    transcript = write_transcript(home, assistant((limit + 2) * 10_000))
    reminder = json.loads(run(home, transcript, project=agent))["hookSpecificOutput"]["additionalContext"]
    assert f"{limit + 2}%" in reminder and f"{limit}%" in reminder
    assert "desktop app" not in reminder
    command = rf"named_agent_park {agent} \S+ --hand-off"
    assert re.search(command, reminder)
    # An agent with no work left leaves out --hand-off, and nn-leader keeps it. The exact words aren't promised.
    said = [sentence for sentence in re.split(r"(?<=[.;:])\s+", re.sub(command, "", reminder)) if "--hand-off" in sentence]
    of_nn_leader = [sentence for sentence in said if "nn-leader" in sentence]
    leaves_out = re.compile(r"\b(without|leaves? out|omits?|drops?)\b.*--hand-off")
    assert any(leaves_out.search(sentence) for sentence in said if sentence not in of_nn_leader)
    assert any(re.search(r"\b(keeps?|still|always)\b", sentence) for sentence in of_nn_leader) and not any(
        leaves_out.search(sentence) for sentence in of_nn_leader
    )
    assert_says_to_finish_the_task_first(reminder)


def assert_says_to_finish_the_task_first(reminder):
    assert re.search(r"\b[Ff]inish\b[^.]*\btask\b[^.]*\bfirst\b", reminder)
    assert any("compact" in sentence and re.search(r"\bgo(es)? on\b", sentence) for sentence in re.split(r"(?<=[.;])\s+", reminder))


@pytest.mark.parametrize("tmux", [None, ""], ids=["no TMUX", "empty TMUX"])
def test_the_reminder_says_what_nn_leader_does_in_the_desktop_app_where_the_command_cannot_run(home, tmux):
    transcript = write_transcript(home, assistant(470_000))
    reminder = json.loads(run(home, transcript, project="nn-leader", session="s7", tmux=tmux))["hookSpecificOutput"]["additionalContext"]
    assert "47%" in reminder and "45%" in reminder
    assert not re.search(r"named_agent_park nn-leader|python -m|--hand-off", reminder)  # it may say that the command doesn't work there
    assert_says_to_finish_the_task_first(reminder)
    note = str(home / ".local" / "state" / "nn-agents" / "nn-leader" / "session_handoff_notes" / "s7.md")
    assert note in reminder
    text = reminder.replace(note, "THE-NOTE")
    assert re.search(r"\b[Ww]rites?\b[^.]*\bTHE-NOTE\b", text)
    assert re.search(r"\bstarts?\b[^.]*\b(next|new|fresh) (session|chat)\b", text)
    refused = text[re.search(r"\b(refus|den(y|ie))", text).start() :]  # what comes after that is about it
    assert re.search(r"\b(go(es)? on|carr(y|ies) on|continues?|keeps? working)\b", refused) and re.search(r"\bup to date\b", refused)
    assert re.search(r"\bagain\b", refused) and re.search(r"\bonce\b[^.]*\bturn\b", refused)
    assert re.search(r"\bagain\b[^.]*\buser\b[^.]*\btype[sd]?\b", refused)  # and not at another agent's message
    asking = [sentence for sentence in text.split(". ") if re.search(r"\bask(s|ing)?\b", sentence)]
    assert all(re.search(r"\b(nothing|not|never|without)\b|n't\b", sentence) for sentence in asking), asking


def test_an_entry_with_several_requests_counts_only_the_last_one(home):
    assert run(home, write_transcript(home, assistant_after_advice(283_355, 284_175))) == ""
    assert run(home, write_transcript(home, assistant_after_advice(449_999, 450_000))) != ""


def test_past_threshold_reminds_once_per_session(home):
    transcript = write_transcript(home, assistant(100_000), assistant(473_572))
    reminder = json.loads(run(home, transcript))["hookSpecificOutput"]
    assert reminder["hookEventName"] == "UserPromptSubmit"
    assert "47% of the 1M window, past the 45%" in reminder["additionalContext"]
    assert "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_park trial-manager nn-claude --hand-off" in reminder["additionalContext"]
    assert run(home, transcript) == ""
    assert run(home, transcript, session="s2") != ""


def test_after_a_compaction_the_reminder_comes_again_once_the_context_is_large_again(home):
    def compacted(at):
        """Claude Code can make the summary some time before the compaction itself, and the summary keeps that time."""
        times = [at, at, at - timedelta(hours=2)]
        records = zip(is_compacted("The summary."), times, strict=True)
        return [json.dumps({**record, "timestamp": time.isoformat().replace("+00:00", "Z")}) for record, time in records]

    now = datetime.now(UTC)
    reminded = home / ".local" / "state" / "nn-agents" / "context-handoff-hook" / "s1.reminded"
    lines = [assistant(470_000), *compacted(now - timedelta(hours=3)), assistant(460_000)]
    assert run(home, write_transcript(home, *lines)) != ""
    os.utime(reminded, ((now - timedelta(hours=2)).timestamp(),) * 2)
    assert run(home, write_transcript(home, *lines)) == ""  # that compaction was before the reminder
    lines += compacted(now - timedelta(hours=1))
    for session in ("s1", "s2"):  # s2 was never reminded
        assert run(home, write_transcript(home, *lines), session=session) == ""  # the large context is from before the compaction
        assert run(home, write_transcript(home, *lines, assistant(449_999)), session=session) == ""
        large_again = write_transcript(home, *lines, assistant(449_999), assistant(450_000))
        assert run(home, large_again, session=session) != ""
        assert run(home, large_again, session=session) == ""


def test_sidechain_and_zero_usage_entries_are_skipped(home):
    zero = json.dumps({"type": "assistant", "message": {"usage": {"input_tokens": 0}}})
    transcript = write_transcript(home, assistant(100_000), assistant(500_000, sidechain=True), zero, '{"type":"user"}')
    assert run(home, transcript) == ""
    # An entry copied from before a compaction: its own numbers are 0, but iterations still holds the old ones.
    old = json.loads(assistant(498_084))["message"]["usage"]
    copied = json.dumps({"type": "assistant", "message": {"usage": dict.fromkeys(old, 0) | {"iterations": [{"type": "message", **old}]}}})
    assert run(home, write_transcript(home, assistant(54_808), copied)) == ""


@pytest.mark.parametrize("project_dir", ["forks/trial-manager", "NN-worktrees/agent_systems_manager-some-task", "NN-test"])
def test_outside_named_agent_worktrees_is_silent(home, project_dir):
    folder = home / project_dir
    folder.mkdir(parents=True)
    transcript = write_transcript(home, assistant(900_000))
    stdin = io.StringIO(json.dumps({"session_id": "s1", "transcript_path": str(transcript)}))
    stdout = io.StringIO()
    assert hook.main(stdin, stdout, {"CLAUDE_PROJECT_DIR": str(folder)}, home) == 0
    assert stdout.getvalue() == ""


def test_falls_back_to_cwd_without_project_dir_variable(home):
    transcript = write_transcript(home, assistant(500_000))
    stdin = io.StringIO(json.dumps({"session_id": "s1", "transcript_path": str(transcript), "cwd": str(home / "NN-worktrees" / "trial-manager")}))
    stdout = io.StringIO()
    hook.main(stdin, stdout, {}, home)
    assert "past the 45%" in stdout.getvalue()


def test_cut_first_line_of_the_tail_is_skipped(home, monkeypatch):
    last = assistant(400_000)
    monkeypatch.setattr(hook, "TRANSCRIPT_TAIL_BYTES", len(last) + 20)
    transcript = write_transcript(home, assistant(100_000), assistant(200_000), last)
    assert hook.context_tokens_or_none(transcript) == 400_000
    monkeypatch.setattr(hook, "TRANSCRIPT_TAIL_BYTES", len(last) - 5)
    assert hook.context_tokens_or_none(transcript) is None


@pytest.mark.parametrize(
    "stdin_text",
    ["not json", json.dumps({"session_id": "s1", "transcript_path": "/no/such/file.jsonl"}), json.dumps({"session_id": "s1"})],
)
def test_errors_fail_open(home, stdin_text):
    stdout = io.StringIO()
    environ = {"CLAUDE_PROJECT_DIR": str(home / "NN-worktrees" / "trial-manager")}
    assert hook.main(io.StringIO(stdin_text), stdout, environ, home) == 0
    assert stdout.getvalue() == ""


def test_missing_transcript_is_silent_and_not_an_error(home):
    environ = {"CLAUDE_PROJECT_DIR": str(home / "NN-worktrees" / "trial-manager")}
    stdout = io.StringIO()
    hook.main(io.StringIO(json.dumps({"session_id": "s1", "transcript_path": str(home / "none.jsonl")})), stdout, environ, home)
    assert stdout.getvalue() == ""
    assert not (home / ".local" / "state" / "nn-agents" / "context-handoff-hook" / "errors.log").exists()


def test_errors_are_logged(home):
    environ = {"CLAUDE_PROJECT_DIR": str(home / "NN-worktrees" / "trial-manager")}
    hook.main(io.StringIO(json.dumps({"session_id": "s1", "transcript_path": str(home)})), io.StringIO(), environ, home)
    log = home / ".local" / "state" / "nn-agents" / "context-handoff-hook" / "errors.log"
    assert "IsADirectoryError" in log.read_text()


def test_settings_json_registers_the_hook():
    settings = json.loads((Path(__file__).parents[5] / ".claude" / "settings.json").read_text())
    commands = [h["command"] for group in settings["hooks"]["UserPromptSubmit"] for h in group["hooks"]]
    assert any("named_agent_context_handoff_hook.py" in command and command.endswith("|| true") for command in commands)


def test_settings_command_never_exits_2_when_the_script_is_missing(tmp_path):
    """Exit 2 from a UserPromptSubmit hook blocks the prompt, so a missing script must still exit 0."""
    settings = json.loads((Path(__file__).parents[5] / ".claude" / "settings.json").read_text())
    command = settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
    done = subprocess.run(
        ["bash", "-c", command],
        input="{}",
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
        env={"HOME": str(tmp_path), "CLAUDE_PROJECT_DIR": str(tmp_path)},
    )
    assert done.returncode == 0


def test_a_broken_reminder_file_fails_open_and_keeps_the_sessions_reminder(home, monkeypatch):
    transcript = write_transcript(home, assistant(500_000))
    monkeypatch.setattr(hook, "REMINDER_FILE", home / "missing__prompt.md")
    assert run(home, transcript) == ""
    state = home / ".local" / "state" / "nn-agents" / "context-handoff-hook"
    assert "missing__prompt.md" in (state / "errors.log").read_text()
    monkeypatch.undo()
    assert "50% of the 1M window" in run(home, transcript)


# --- While a park waits: the second promise in section 11 of agent_systems__contract

NAME, SESSION_ID = "trial", "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8"
REPOSITORY = Path(__file__).parents[5]


@pytest.fixture
def remind(box_without_git):
    """What the hook says about a waiting park at a prompt in trial's session, or with other input."""
    box = box_without_git
    box.write_record(SESSION_ID)
    box.tmux.add(NAME)

    def run_in_time(command, **options):
        assert command[0] != "tmux" or 0 < options["timeout"] <= 2
        return box.run(command, **options)

    def build(environment=None, session_id=SESSION_ID):
        environment = {"NN_AGENT_NAME": NAME} if environment is None else environment
        return build_park_waits_reminder({"session_id": session_id}, environment, box.start_paths, run=run_in_time)

    return build


NOT = r"(\bnot|n't|\bnever|\bwithout|\bno need)\b[^,.;:]*"  # in one clause, so that "when no work is left, run it" is no prohibition


def cancels(text, helper):
    """Whether the text gives the tmux command that ends this helper."""
    return re.search(rf"tmux kill-session -t ['\"]?={helper}(?![\w-])", text)


DO_CANCEL = r"(?<!don't )(?<!not )(?<!never )\bcancel\b"
RAN_BEFORE = r"\balready\b|\bran when\b|\b(was|were) (still )?running\b"
STOP_WHAT_NEVER_ENDS = [r"\bstop\b", r"\bnever ends?\b|\b(doesn't|won't|does not) end\b|\bwatchers?\b"]
A_WAITING_PARK = {  # what one sentence of the text must hold, each as patterns that all fit it
    "don't cancel a park for what starts in this turn": [NOT + r"\bcancel\b", r"\bbackground commands?\b", r"\bsubagents?\b"],
    "stop a command that never ends": STOP_WHAT_NEVER_ENDS,
    "cancel a park for a timer": [DO_CANCEL, r"\btimers?\b", r"\bwake-?ups?\b"],
    "cancel it for a command if one already ran": [DO_CANCEL, r"\bbackground commands?\b", RAN_BEFORE, r"\bneed\b"],
    "don't cancel a hand-off for work": [NOT + r"\bcancel\b", r"\bhand-off\b", r"\bwork\b"],
    "write the work in the note": [r"(?<!don't )(?<!not )\bwrite\b", r"\bnote\b", r"\bnext session\b"],
    "commit and push": [r"\bcommit\b", r"\bpush\b"],
    "correct the note": [r"\b(correct|update|change|fix)\b", r"\bnote\b"],
    "what waits is enough": [r"\b(no|without) work\b", r"\benough\b"],
}
REASONS_TO_CANCEL = rf"\btimers?\b|\bwake-?ups?\b|{RAN_BEFORE}|\bstay\b"  # the last one if the user or nn-leader asks for it


def missing_rules(rules, sentences):
    return [rule for rule, patterns in rules.items() if not any(all(re.search(each, part, re.IGNORECASE) for each in patterns) for part in sentences)]


@pytest.mark.parametrize("helper", [f"{NAME}-quiet-park", f"{NAME}-park"])
def test_while_a_park_waits_each_prompt_says_so_and_what_to_do(box_without_git, remind, helper):
    box_without_git.tmux.add(helper)
    text = remind()
    assert re.search(r"\bpark\b", text) and re.search(r"\b(by itself|on its own)\b[^.]*\bthis turn\b", text)
    assert cancels(text, helper) and str(box_without_git.note_file(SESSION_ID)) in text
    sentences = re.split(r"(?<=\.)\s+", text)
    assert missing_rules(A_WAITING_PARK, sentences) == [], text
    to_cancel = [part for part in sentences if re.search(DO_CANCEL, part, re.IGNORECASE)]
    assert [part for part in to_cancel if not re.search(REASONS_TO_CANCEL, part)] == [], text  # so for nothing that starts in this turn
    after_the_cancel = text.split(f"={helper}", 1)[1]
    # It names the park and not only the tmux command, and a hand-off stays one.
    assert re.search(r"\b(park|named_agent_park|hand off)\b[^.]*\bagain\b[^.]*\b(same|--hand-off)\b", after_the_cancel)
    assert remind() == text


AN_AUTOMATIC_PARK = {  # what one sentence of the text must hold, each as patterns that all fit it
    "it parks by itself": [r"\bparks?\b", r"\b(by itself|on its own)\b"],
    "end the turn": [r"\bend\b[^.;]*\bturn\b"],
    "don't run the command": [NOT + r"\bnamed_agent_park\b"],
    "write no note": [NOT + r"\bnote\b|\bno note\b"],
    "what the park waits for": [r"\bwaits?\b", r"\bbackground commands?\b", r"\bsubagents?\b"],
    "don't cancel it for that": [NOT + r"\bcancel\b"],
    "stop a command that never ends": STOP_WHAT_NEVER_ENDS,
    "cancel it for a timer": [r"\bcancel\b", r"\b(only|if|when)\b", r"\btimers?\b", r"\bwake-?ups?\b"],
    "a reminder to hand off goes first": [r"\bhand(ing)?[ -]off\b", r"\bdo what\b|\bfollow\b|\bdo that\b|\bfirst\b"],
}


def test_while_an_automatic_park_waits_the_agent_just_ends_its_turn_and_cancels_only_for_a_timer(box_without_git, remind):
    helper = f"{NAME}-automatic-park"
    box_without_git.tmux.add(helper)
    text = remind()
    sentences = re.split(r"(?<=\.)\s+", text)
    assert missing_rules(AN_AUTOMATIC_PARK, sentences) == [], text
    assert cancels(text, helper) and re.search(r"\bnamed_agent_park\b[^.]*\bwork\b", text.split(f"={helper}", 1)[1]), text  # after a cancel
    assert "session_handoff_notes" not in text and remind() == text


def fails(**result):
    def respond(command):
        if command[0] != "tmux":
            return None
        if "error" in result:
            raise result["error"]
        return subprocess.CompletedProcess(command, 2, "", "it failed")

    return respond


NOTHING_TO_SAY = {
    "no park": (lambda box: None, {}),
    "a cancelled park": (lambda box: box.tmux.add(f"{NAME}-cancelled-park"), {}),
    "another agent's park": (lambda box: box.tmux.update({f"{NAME}2-quiet-park", f"{NAME}_coder-park"}), {}),
    "another session": (lambda box: box.tmux.add(f"{NAME}-quiet-park"), {"session_id": "11111111-2222-4333-8444-555555555555"}),
    "no session record": (lambda box: (box.tmux.add(f"{NAME}-quiet-park"), box.record.unlink()), {}),
    "no agent": (lambda box: box.tmux.add(f"{NAME}-quiet-park"), {"environment": {}}),
    "tmux fails": (lambda box: box.answers.append(fails()), {}),
    "tmux hangs": (lambda box: box.answers.append(fails(error=subprocess.TimeoutExpired("tmux", 2))), {}),
    "no tmux": (lambda box: box.answers.append(fails(error=FileNotFoundError("tmux"))), {}),
}


@pytest.mark.parametrize(("change", "options"), NOTHING_TO_SAY.values(), ids=NOTHING_TO_SAY)
def test_without_a_waiting_park_of_this_session_the_hook_says_nothing_about_one(box_without_git, remind, change, options):
    change(box_without_git)
    assert remind(**options) is None


@pytest.mark.parametrize("tmux_works", [True, False])
def test_claude_code_prints_both_texts_and_later_only_the_one_about_the_park(home, tmux_works):
    """Runs the command in .claude/settings.json, which hides errors, so that only its output shows whether it worked."""
    agent, project = "trial-manager", home / "NN-worktrees" / "trial-manager"
    record = home / ".local/state/nn-agents" / agent / "session_record.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"session_id": SESSION_ID, "resumed_at": None}))
    (home / "NN").mkdir()
    for link, target in ((home / "NN/.venv", Path(sys.prefix)), (home / "NN/src", REPOSITORY / "src"), (project / "src", REPOSITORY / "src")):
        link.symlink_to(target)
    (home / "bin").mkdir()
    works = f'[ "$1 $2 $3" = "has-session -t ={agent}-quiet-park" ]'
    (home / "bin/tmux").write_text(f"#!/bin/sh\n{works if tmux_works else 'exit 3'}\n")
    (home / "bin/tmux").chmod(0o755)
    groups = json.loads((REPOSITORY / ".claude" / "settings.json").read_text())["hooks"]["UserPromptSubmit"]
    [command] = [each["command"] for group in groups for each in group["hooks"] if "named_agent_context_handoff_hook" in each["command"]]
    environment = {"HOME": str(home), "PATH": f"{home / 'bin'}{os.pathsep}{os.environ['PATH']}", "CLAUDE_PROJECT_DIR": str(project), "NN_AGENT_NAME": agent}
    hook_input = json.dumps({"session_id": SESSION_ID, "transcript_path": str(write_transcript(home, assistant(470_000))), "cwd": str(project)})

    def prompt():
        result = subprocess.run(["sh", "-c", command], env=environment, input=hook_input, capture_output=True, text=True, check=False)
        assert result.returncode == 0
        text = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"] if result.stdout else ""
        return "47%" in text, f"{agent}-quiet-park" in text

    assert [prompt(), prompt()] == ([(True, True), (False, True)] if tmux_works else [(True, False), (False, False)])
