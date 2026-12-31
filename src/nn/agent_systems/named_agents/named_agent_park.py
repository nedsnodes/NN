"""Park a named NN agent, or hand it off (park, then start a fresh session), as its last act.

Usage (the agent runs it as its last tool call, from any folder):
    uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_park NAME GITHUB_ACCOUNT [--hand-off] [--note -] [--config PATH] [--dry-run]

With --note -, it first saves the session handoff note, which it reads on standard input, to the running session's note file, whatever the
checks then find. It checks, in plain code, and refuses unless every check passes:
  - NAME's tmux session is running and no park helper is ending it (NAME-park);
  - NAME's instructions file and GITHUB_ACCOUNT's token file exist, so the session can be started again;
  - the worktree ~/NN-worktrees/NAME has no uncommitted changes, and neither its HEAD nor any NAME/* branch has a
    commit missing from origin's branches and pull requests (other agents' branches in the shared repository don't count);
  - NAME isn't nn-leader, unless --hand-off: nn-leader hands off but never parks.
It then tells the agent to write its session handoff note to a file, unless --note saved it, and to end its turn; the next session gets the note
(named_agent_session_handoff_note.py), the agent's talk with the user, and the beginnings of its last messages with other agents. It starts a helper tmux session, which
outlives the agent, waits for the right moment, and ends NAME's session (named_agent_park_helper.py).

The config, ~/.config/nn-agents/nn-agents.json, may hold "park_quiet_wait_s", a whole number, 0 or more. --config PATH reads
another file instead, as end_to_end_tests do; the helper gets the same --config, so its failure alert goes only to a manager
that this config lists.

Output is one JSON object on stdout: output_state "parking" or "handing_off" (the helper started),
"not_ready_to_park" (a check failed; reasons say what to fix; only a waiting helper was ended), or "error". next says what the agent does now. Exit 0 for parking or
handing_off, 1 for not_ready_to_park, 2 for error. --dry-run runs every check and starts nothing.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_context_handoff_hook import (
    QUIET_PARK_SESSION_SUFFIX,
)
from nn.agent_systems.named_agents.named_agent_message_wake_hook import PARK_SESSION_SUFFIX
from nn.agent_systems.named_agents.named_agent_page_corrections_start import (
    find_smallest_checked_context,
)
from nn.agent_systems.named_agents.named_agent_park_helper import (
    NAMED_AGENT_PARK_HELPER_DELAY_S,
    NAMED_AGENT_PARK_TOOL_NAME,
    NN_LEADER,
    NamedAgentParkPaths,
    find_running_session_id,
    find_unsaved_work,
    plays_hand_off_chime,
    report_named_agent_park_helper_failure,
    run_named_agent_park_helper,
)
from nn.agent_systems.named_agents.named_agent_park_helper_start import (
    NAMED_AGENT_PARK_COMMAND,
    NAMED_AGENT_PARK_HELPER_FLAG,
    NamedAgentParkError,
    Runner,
    build_named_agent_park_helper_command,
    end_waiting_park_helpers,
    read_named_agent_park_config,
    read_named_agent_park_quiet_wait_s,
    run_named_agent_park_command,
    start_named_agent_park_helper,
)
from nn.agent_systems.named_agents.named_agent_start_inputs import (
    NamedAgentStartError,
    build_argparse_type,
    check_named_agent_start_argument,
    check_named_agent_start_inputs,
)
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.prompt_file__common import read_prompt_file

NEXT_PROMPT_FILE = Path(__file__).with_name("named_agent_park_next__prompt.md")
NEXT_NOTE_SAVED_PROMPT_FILE = Path(__file__).with_name("named_agent_park_next_note_saved__prompt.md")
NEXT_HAND_OFF_PROMPT_FILE = Path(__file__).with_name("named_agent_park_next_hand_off__prompt.md")
NAMED_AGENT_PARK_EXIT_CODES = {"parking": 0, "handing_off": 0, "not_ready_to_park": 1}
NAMED_AGENT_NEVER_PARKS = frozenset({NN_LEADER})  # it stays live, and only hands off


def check_named_agent_park(name: str, account: str, *, hand_off: bool, paths: NamedAgentParkPaths, run: Runner) -> list[str]:
    """Run every check and return a reason for each that failed, so the agent fixes them in one pass."""
    reasons: list[str] = []
    if name in NAMED_AGENT_NEVER_PARKS and not hand_off:
        reasons.append(f"{name} never parks; hand off instead with --hand-off")
    if run_named_agent_park_command(["tmux", "has-session", "-t", f"={name}"], run).returncode != 0:
        reasons.append(f"tmux session {name} isn't running, so there is nothing to park")
    if run_named_agent_park_command(["tmux", "has-session", "-t", f"={name}{PARK_SESSION_SUFFIX}"], run).returncode == 0:
        reasons.append(build_already_runs_reason(name, paths))
    worktree = paths.worktree(name)
    if not worktree.is_dir():
        raise NamedAgentParkError(f"no worktree {worktree}")
    try:
        check_named_agent_start_inputs(name, account, paths)
    except NamedAgentStartError as error:
        reasons.append(f"the session couldn't be started again: {error}")
    return reasons + find_unsaved_work(name, worktree, run)


def check_named_agent_park_name(argument: str) -> str:
    """Return argument if it is a plain word not ending in -park, which names the park helper's own session."""
    check_named_agent_start_argument(argument)
    if argument.lower().endswith(PARK_SESSION_SUFFIX):
        raise ValueError(f"{argument!r} ends in '-park', which is reserved for park helper sessions; it can't be a named agent")
    return argument


def build_named_agent_park_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=NAMED_AGENT_PARK_TOOL_NAME,
        prog=NAMED_AGENT_PARK_COMMAND,
        description="Exit 0 if parking or handing off started (with --dry-run: if it would), 1 if a check found it not ready to park, 2 if it could not tell. Parks a named agent, or hands it off with --hand-off. "
        "If nn-agents.json switches it on, this also starts the check of Pinfo pages in the background, once the turn has ended: a copy of the session says "
        "which sentences on NN's pages are wrong. It goes on after the session has ended, and doesn't check coders and test_coders.",
    )
    parser.add_argument("name", metavar="NAME", type=build_argparse_type(check_named_agent_park_name))
    parser.add_argument("account", metavar="GITHUB_ACCOUNT", type=build_argparse_type(check_named_agent_start_argument))
    parser.add_argument("--hand-off", action="store_true", help="hand off: start a fresh session after this one ends")
    parser.add_argument(
        "--note",
        choices=["-"],
        help="read your session handoff note on standard input and save it for your next session, also if a check then fails, "
        "so that you need no further step after this command; with --dry-run, only say where it would be saved",
    )
    parser.add_argument(
        "--config",
        type=absolute_path,
        help="the config to read instead of ~/.config/nn-agents/nn-agents.json, e.g. an end_to_end_test's nn-agents__test.json",
    )
    parser.add_argument("--dry-run", action="store_true", help="run every check; start nothing")
    return parser


def build_named_agent_park_helper_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(tool_name=NAMED_AGENT_PARK_TOOL_NAME, prog=f"{NAMED_AGENT_PARK_COMMAND} {NAMED_AGENT_PARK_HELPER_FLAG}")
    parser.add_argument("name")
    parser.add_argument("account")
    parser.add_argument("--config", type=absolute_path)
    parser.add_argument("--quiet-wait-s", type=int, default=0)
    parser.add_argument("--automatic", action="store_true")
    parser.add_argument("--hand-off", action="store_true")
    return parser


def absolute_path(argument: str) -> Path:
    """Expand ~ and make the path absolute, because the helper session runs from the home folder."""
    return Path(argument).expanduser().absolute()


def with_config(paths: NamedAgentParkPaths, config: Path | None) -> NamedAgentParkPaths:
    return paths if config is None else dataclasses.replace(paths, config=config)


def main(arguments: Sequence[str], paths: NamedAgentParkPaths | None = None, run: Runner = subprocess.run, python: str = sys.executable) -> int:
    paths = paths or NamedAgentParkPaths()
    if arguments and arguments[0] == NAMED_AGENT_PARK_HELPER_FLAG:
        helper = build_named_agent_park_helper_parser().parse_args(arguments[1:])
        paths = with_config(paths, helper.config)
        paths.log(helper.name).parent.mkdir(parents=True, exist_ok=True)
        with paths.log(helper.name).open("a", encoding="utf-8") as log_file:

            def log(line: str) -> None:
                log_file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
                log_file.flush()

            try:
                return run_named_agent_park_helper(
                    helper.name,
                    helper.account,
                    hand_off=helper.hand_off,
                    paths=paths,
                    quiet_wait_s=helper.quiet_wait_s,
                    automatic=helper.automatic,
                    run=run,
                    log=log,
                )
            except Exception as error:  # noqa: BLE001 - the helper runs detached, so every failure must reach the log and a manager
                return report_named_agent_park_helper_failure(helper.name, f"unexpected {type(error).__name__}: {error}", paths, run, log)
    args = build_named_agent_park_parser().parse_args(arguments)
    paths = with_config(paths, args.config)
    output: dict = {
        "output_state": "error",
        "name": args.name,
        "hand_off": args.hand_off,
        "dry_run": args.dry_run,
        "changed": False,
        "reasons": [],
        "warnings": [],
    }
    saved_note = None
    try:
        if args.note:  # before anything that can fail
            note_file, warning = save_session_handoff_note(args.name, sys.stdin.read(), paths, dry_run=args.dry_run)
            saved_note = None if args.dry_run else note_file
            output.update(changed=saved_note is not None, warnings=[warning] if warning else [], note_file=str(note_file) if note_file else None)
        if not args.dry_run:
            end_waiting_park_helpers(args.name, run)
        config = read_named_agent_park_config(paths.config)  # a hand-off needs a usable config too, for the helper's alerts
        quiet_wait_s = 0 if args.hand_off else read_named_agent_park_quiet_wait_s(paths.config)
        reasons = check_named_agent_park(args.name, args.account, hand_off=args.hand_off, paths=paths, run=run)
        if reasons:
            already_runs = build_already_runs_reason(args.name, paths) in reasons
            next_step = build_next_step_after_failure(args.name, saved_note, already_runs=already_runs)
            output.update(output_state="not_ready_to_park", reasons=reasons, next=next_step)
            return print_tool_output(NAMED_AGENT_PARK_TOOL_NAME, output, NAMED_AGENT_PARK_EXIT_CODES)
        command = build_named_agent_park_helper_command(
            args.name,
            args.account,
            hand_off=args.hand_off,
            quiet_wait_s=quiet_wait_s,
            config=paths.config,
            python=python,
        )
        state = "handing_off" if args.hand_off else "parking"
        output.update(output_state=state, changed=args.dry_run or saved_note is not None, helper_command=command, log=str(paths.log(args.name)))
        if args.dry_run:
            plays_chime = plays_hand_off_chime(args.name, hand_off=args.hand_off, platform=sys.platform)
            output["planned_actions"] = [
                f"start a helper tmux session, which ends session {args.name} "
                + (
                    f"once it has been quiet for {quiet_wait_s}s, or longer if the user wrote to it lately or, for a manager, if the trial long_park_wait keeps it open"
                    if quiet_wait_s
                    else f"in {NAMED_AGENT_PARK_HELPER_DELAY_S}s"
                )
                + (f", plays a chime and watches for {NAMED_AGENT_PARK_HELPER_DELAY_S}s more before that," if plays_chime else "")
                + (" and starts a fresh one" if args.hand_off else "")
            ]
            smallest_context = find_smallest_checked_context(args.name, config)
            if smallest_context is not None:
                output["planned_actions"].append(
                    "once the turn that parks has ended, start the check of Pinfo pages in the background, "
                    f"if the session's context has at least {smallest_context:,} tokens and the session wasn't resumed"
                )
            return print_tool_output(NAMED_AGENT_PARK_TOOL_NAME, output, NAMED_AGENT_PARK_EXIT_CODES)
        note = saved_note or find_running_session_note(args.name, paths)
        next_step = build_named_agent_park_next_step(args.name, note, is_note_saved=saved_note is not None, hand_off=args.hand_off, quiet_wait_s=quiet_wait_s)
        start_named_agent_park_helper(command, run)
        output["changed"] = True
        output["next"] = next_step
        if note:
            with contextlib.suppress(OSError):  # the agent then finds out itself when it writes the file
                note.parent.mkdir(parents=True, exist_ok=True)
        return print_tool_output(NAMED_AGENT_PARK_TOOL_NAME, output, NAMED_AGENT_PARK_EXIT_CODES)
    except NamedAgentParkError as error:
        output.update(output_state="error", reasons=[str(error)], next=build_next_step_after_failure(args.name, saved_note))
        return print_tool_output(NAMED_AGENT_PARK_TOOL_NAME, output, NAMED_AGENT_PARK_EXIT_CODES)
    except Exception as error:  # noqa: BLE001 - the required top-level catch
        output.update(
            output_state="error",
            changed=True if saved_note else None,
            reasons=[
                f"unexpected {type(error).__name__}: {error}; check tmux ls for {args.name}-park, {args.name}-quiet-park and {args.name}-automatic-park before retrying"
            ],
            next=build_next_step_after_failure(args.name, saved_note),
        )
        return print_tool_output(NAMED_AGENT_PARK_TOOL_NAME, output, NAMED_AGENT_PARK_EXIT_CODES)


def find_running_session_note(name: str, paths: NamedAgentParkPaths) -> Path | None:
    """The file for the running session's note; None if nothing tells which session NAME runs."""
    try:
        return paths.session_handoff_note(name, find_running_session_id(name, paths))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_session_handoff_note(name: str, text: str, paths: NamedAgentParkPaths, *, dry_run: bool) -> tuple[Path | None, str]:
    """Write text as the running session's note; return (its file, or None if nothing was saved, then why not). With dry_run, write nothing."""
    if not text.strip():
        return None, "no session handoff note was saved, because standard input was empty"
    note = find_running_session_note(name, paths)
    if note is None:
        return None, f"no session handoff note was saved, because it isn't known which session {name} runs"
    if not dry_run:
        try:
            write_file_atomically(note, text, 0o600)
        except OSError as error:
            return None, f"no session handoff note was saved, because {note} can't be written: {error}"
    return note, ""


def describe_saved_note(note: Path) -> str:
    return f"Your session handoff note is saved in {note}; if what is open changes before your session ends, correct that file."


def build_already_runs_reason(name: str, paths: NamedAgentParkPaths) -> str:
    helper = f"{name}{PARK_SESSION_SUFFIX}"
    return (
        f"a park or hand-off of {name} already runs (tmux session {helper}, log {paths.log(name)}) and goes on by itself once this turn has ended, "
        "so don't start another one: bring your note up to date and end your turn. "
        "If it is a park, and you still have work that you can do now, or you are waiting for a job that you started yourself, "
        f"cancel it (tmux kill-session -t '={helper}'), and run the command again when that is done. "
        "If it is a hand-off, don't cancel it for unfinished work: write that work in your note, and your next session, which starts at once, does it"
    )


def build_next_step_after_failure(name: str, saved_note: Path | None, *, already_runs: bool = False) -> str:
    """What the agent must do when no park or hand-off has started now; already_runs: an earlier one is about to end the session."""
    note_saved = f"{describe_saved_note(saved_note)} " if saved_note else ""
    if already_runs:
        return (
            f"{note_saved}Before your turn ends, fix anything else that reasons names. "
            "Then do what it says about the park or hand-off that already runs, and don't run the command again unless you have cancelled that one."
        )
    who = "the user" if name == NN_LEADER else NN_LEADER
    without_note = " without --note, unless the note has to change" if saved_note else ""
    return (
        f"{note_saved}Fix what reasons names, and run the command again{without_note}. "
        f"If you can't fix it, or it fails the same way again, tell {who}, and don't end your turn as if you had parked or handed off."
    )


def build_named_agent_park_next_step(name: str, note: Path | None, *, is_note_saved: bool, hand_off: bool, quiet_wait_s: int) -> str:
    """What the agent must do once its park or hand-off has started; is_note_saved: --note has just written note."""
    if note and is_note_saved:
        note_step = describe_saved_note(note)
    elif note:
        note_step = f"write your session handoff note to {note} now, or bring it up to date if it is there already."
    else:
        note_step = "your session handoff note belongs in your last message, because no file can be named for it: it isn't known which session you run."
    park_or_hand_off = "hand-off" if hand_off else "park"
    last_message = (
        "Don't put the note in the chat: end with what the user still needs to hear, or with one short line."
        if note
        else "Write the note as your last message."
    )
    end_step = f"When you have done all of this that applies, end your turn, unless you have cancelled the {park_or_hand_off}. {last_message}"
    later_turn = " A later turn does not cancel the park: it goes on by itself once you have been quiet long enough again."
    next_step = read_prompt_file(
        NEXT_NOTE_SAVED_PROMPT_FILE if is_note_saved else NEXT_PROMPT_FILE,
        note_step=note_step,
        park_or_hand_off=park_or_hand_off,
        helper=f"{name}{QUIET_PARK_SESSION_SUFFIX if quiet_wait_s else PARK_SESSION_SUFFIX}",
        later_turn=later_turn if quiet_wait_s else "",
    )
    if not hand_off:
        return f"{next_step} {end_step}"
    add_to_note = " Where the next sentences say to write something in the note, add it to the saved file if it isn't there yet." if is_note_saved else ""
    return f"{next_step}{add_to_note} {read_prompt_file(NEXT_HAND_OFF_PROMPT_FILE, name=name)} {end_step}"


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
