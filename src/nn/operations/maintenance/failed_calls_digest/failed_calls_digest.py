"""Count NN's failed tool calls once a week, and tell maintenance_manager which mistakes are new or have clearly grown.

An hourly timer starts it. Once in 7 days it reads every tool call whose result came back with is_error since the last count, in ned-box's and the Mac's
NN transcripts, through transcript_sweep's parser. Code gives each failure a kind and a key (build_key: the program or tool, and what went wrong,
without what varies), and compares how often each key comes per tool call with the count before. Lint and test failures (the normal edit loop), commands
that Claude Code killed as it shut down, and calls that the user rejected are only counted by kind. No model is asked.

Once a day it has what recurrence_patterns finds: signs of recurring problems, and calls of what was cut from NN's programs. Each start also tells the
owners of the code about new places in the log of unusual events (unusual_events_report). What there is to say goes to maintenance_manager in one message,
which waits for its next prompt. failed-calls-known.json remembers which transcripts with unreadable lines, and which failed searches, were reported in
the last 14 days. Each run that counted, or searched for signs, appends one line to failed-calls-digest.jsonl.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import run_mini_agent_job
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.json_file__common import append_json_line
from nn.common.transcript_read__common import hide_secrets
from nn.operations.maintenance.failed_calls_digest.failed_calls_digest_pace__common import COUNT_WAIT, SIGNS_WAIT, DigestPace, DigestPaths, is_over
from nn.operations.maintenance.recurrence_patterns.recurrence_patterns import SignPaths, search_and_count
from nn.operations.maintenance.reported_items__common import read_reported_items
from nn.operations.maintenance.transcript_sweep.transcript_sweep import (
    FailedCall,
    default_roots,
    is_denial,
    is_user_interrupt,
    strip_heredocs,
    sweep_transcripts,
)
from nn.tools.unusual_events.unusual_events__common import UnusualEventPaths
from nn.tools.unusual_events.unusual_events_report import RECORD_FILE, report_unusual_events

_TOOL_NAME = "failed_calls_digest"
SENDER = "failed-calls-digest"
RECIPIENT = "maintenance_manager"
KNOWN_KEEP = timedelta(days=14)
# A mistake is reported when it comes at least this often, and at least this many times as often per tool call as in the count before.
MIN_CALLS = 10
MIN_GROWTH = 2
MAX_MISTAKES_POSTED = 12
MAX_SKIPPED_FILES_POSTED = 12

# Kinds. ROUTINE_KINDS are counted, never compared or posted.
LINT, TEST, SHUTDOWN, USER_INTERRUPT = "lint", "test", "shutdown", "user_interrupt"
ROUTINE_KINDS = frozenset({LINT, TEST, SHUTDOWN, USER_INTERRUPT})
DENIAL = "denial"
CLI_USAGE, TOOL_INPUT, STALE_EDIT, TRACEBACK, TIMEOUT, BLOCKED, EXIT_STATUS, OTHER = (
    "cli_usage",
    "tool_input",
    "stale_edit",
    "traceback",
    "timeout",
    "blocked",
    "exit_status",
    "other",
)

_NEWLINE = " ⏎ "
_LINT = re.compile(r"(^|⏎ )\s*[A-Z]{1,4}\d{3,4} \[?|Found \d+ errors?\b|would reformat|ruff\b.*\berror")
_TEST = re.compile(r"\b\d+ failed\b|\bFAILED [\w/.-]+::|short test summary info|=+ (ERRORS|FAILURES) =+")
_CLI_USAGE = re.compile(r"(?:^|⏎ )\s*(?:usage: \S+.*?)?([\w./ -]{0,160}): error: ([^⏎]{0,160})")
# The same with the usage's own lines, of which argparse indents all but the first.
_USAGE_AND_ERROR = re.compile(r"\busage: [^⏎]*(?:⏎ {2}[^⏎]*)*⏎ ([\w./ -]{0,160}: error: [^⏎]{0,160})")
_TOOL_INPUT = re.compile(r"InputValidationError|<tool_use_error>(?!File has been modified)|No such tool available|Unknown tool")
_STALE_EDIT = re.compile(r"File has been modified since read|String to replace not found|Found \d+ matches of the string to replace|File has not been read yet")
_TRACEBACK_LAST = re.compile(r"(?:^|⏎ )\s*([A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Warning)\b)(?::\s*([^⏎]{0,160}))?")
# The second part is how NN's own tools say it.
_TIMEOUT = re.compile(
    r"timed out|TimeoutExpired|(?:ran past|took longer than|didn't finish within|did not return within) (?:--timeout )?[\d.]+ ?s(?:econds)?\b"
)
_BLOCKED = re.compile(r"^Blocked:|is blocked\b|not allowed in this|Foreground `?sleep`? is blocked", re.IGNORECASE)
# Claude Code's wording for a command that its own shutdown killed.
_SHUTDOWN = re.compile(r"This command was cut off: it was killed while Claude Code was shutting down")
_EXIT_CODE = re.compile(r"^Exit code (\d+)")
_ERROR_START_CHARS = 1000  # normalize cuts the text again, after a long path in it has become one word
# Variable parts removed from an error before it joins a signature.
_VARIABLE = [
    (re.compile(r"(/[\w.@~+-]+)+/?"), "PATH"),
    (re.compile(r"\b[0-9a-f]{7,}\b|\b[\w-]{25,}\b"), "ID"),
    (re.compile(r"'[^']{0,80}'|\"[^\"]{0,80}\""), "'X'"),
    (re.compile(r"\$\w+"), "$X"),
    (re.compile(r"\d+"), "N"),
    (re.compile(r"\s+"), " "),
]
_WRAPPERS = frozenset({"timeout", "env", "time", "nice", "sudo", "bash", "sh", "if", "elif", "then", "else", "while", "until", "do", "!"})
_SHELL_SYNTAX = frozenset(
    {"true", "false", "done", "fi", "for", "case", "esac", "read", "export", "set", "unset", "shift", "wait", "sleep", "exit", "return", "break", "continue"}
)
_PRINTERS = frozenset({"cd", "echo", "printf", "test", "["})
_READERS = frozenset({"tail", "head", "grep", "jq", "sed", "awk", "wc", "sort", "uniq", "cat", "tr", "cut", "xargs", "json.tool"})
_VALUE_FLAGS = frozenset({"--account", "-a", "--repo", "-R", "-C", "--project", "--directory"})
# The start of a hook's refusal before its reason. It would take most of a signature, so that refusals for different reasons look alike.
# Claude Code records a refusal by the hook on SendMessage without "PreToolUse:", and an agent's name comes before its reason.
_HOOK_REFUSAL_START = re.compile(
    r"^(?:PreToolUse:\S+ hook error: (?:Refused by NN's agent_tool_call_check, and nothing was run: )?|Message not sent\. [\w-]+ )"
)
_QUOTED = re.compile(r"\"(?:[^\"\\]|\\.)*\"|'[^']*'", re.DOTALL)
# NAME=PROGRAM, NAME="PROGRAM OPTIONS" or NAME='PROGRAM OPTIONS', as in G="$HOME/bin/nn-gdocs --account claude".
_VARIABLE_SET = re.compile(r"(?:^|[;&|\s])(\w+)=(?:\"([^\"\n]*)\"|'([^'\n]*)'|([^\s;&|\"']+))")
# NAME=$(COMMAND) or NAME="$(COMMAND)", alone or in front of a program.
_VARIABLE_FROM_COMMAND = re.compile(r"(?<!\S)\w+=(\"?)\$\(([^()]*)\)\1")
_QUOTED_VARIABLE = re.compile(r"\"(\$\{?\w+\}?)\"")
_VARIABLE_USED = re.compile(r"\$(?:(\w+)|\{(\w+)\})(?=\s|$)")


@dataclass
class Failure:
    agent: str
    time: str
    tool: str
    command: str  # the tool name, or for Bash the program and subcommand that failed
    kind: str
    key: str  # the program or tool, and what went wrong; coarse, so that it stays the same when the wording drifts
    tool_input: str
    error: str  # head and tail of the result, so a compound command's failing end and a traceback's last line survive


def remove_variable_parts(text: str) -> str:
    for pattern, replacement in _VARIABLE:
        text = pattern.sub(replacement, text)
    return text.strip()


def normalize(text: str) -> str:
    return remove_variable_parts(text)[:120]


def name_command(tool: str, tool_input: str) -> str:
    """The tool name, or for Bash the program (or python -m module, or subcommand) of the last step that does more than read or print."""
    if tool != "Bash":
        return tool
    script = strip_heredocs(tool_input).replace("\\\n", " ")
    values = {name: double or single or bare for name, double, single, bare in _VARIABLE_SET.findall(script)}
    # The command that sets a variable becomes a step of its own. This is done before quoted texts are blanked out, which would hide a quoted
    # $(...), and again after it, because a bracket in a quoted text hides where $(...) ends.
    script = _VARIABLE_FROM_COMMAND.sub(r"; \2 ;", script)
    script = _VARIABLE_USED.sub(lambda m: values.get(m.group(1) or m.group(2), m.group()), _QUOTED.sub("''", _QUOTED_VARIABLE.sub(r"\1", script)))
    script = _VARIABLE_FROM_COMMAND.sub(r"; \2 ;", script)
    script = re.sub(r"\S*python3?\s+-m\s+json\.tool", "json.tool", script)
    steps = [step.split() for step in re.split(r"&&|\|\||;|\||\n", script) if step.split()]
    if not steps:
        return "Bash"
    reader = ""  # the last step that only reads or prints, which names a command without any other step
    for words in reversed(steps):
        words = [w for w in words if w not in _WRAPPERS and not re.fullmatch(r"\w+=\S*|\d+[smhd]?|[(){}]", w)]
        while words and words[0].startswith("-"):
            words = words[1:]
        if words and words[0] in _READERS | _PRINTERS:
            reader = reader or words[0]
        elif module := re.search(r"python3?\s+-m\s+([\w.]+)", " ".join(words)):
            return f"python -m {module.group(1)}"
        elif words and words[0] not in _SHELL_SYNTAX and re.fullmatch(r"(?!\$\w+$)[$\w./~-]+", words[0]):
            program = words[0].rsplit("/", 1)[-1]
            args = [w for i, w in enumerate(words[1:]) if not w.startswith("-") and not (i and words[i] in _VALUE_FLAGS)]
            subs = [w for w in args if re.fullmatch(r"[a-z][a-z_-]+", w)]
            if program in ("nn-gdocs", "gh", "git", "systemctl", "tmux") and subs:
                return f"{program} {subs[0]}"
            if program == "uv" and len(subs) >= 2:
                return f"uv {subs[0]} {subs[1]}"
            if program.startswith("python") and "-c" in words:
                return "python -c"
            return program
    return reader or "shell"


def classify(tool: str, error: str) -> tuple[str, str]:
    """(kind, the error's stable part) for one failed call's result text."""
    if start := _HOOK_REFUSAL_START.match(error):  # before the kinds below, whose words its reason may hold
        return OTHER, normalize(error[start.end() :])
    if is_user_interrupt(error):
        return USER_INTERRUPT, ""
    if is_denial(error):
        return DENIAL, ""
    if _SHUTDOWN.search(error):
        return SHUTDOWN, ""
    if _STALE_EDIT.search(error[:300]):
        return STALE_EDIT, normalize(_STALE_EDIT.search(error[:300]).group(0))
    if _TOOL_INPUT.search(error[:300]):
        return TOOL_INPUT, normalize(error[:_ERROR_START_CHARS])
    if _BLOCKED.search(error[:200]):
        return BLOCKED, normalize(error[:_ERROR_START_CHARS])
    if _LINT.search(error):
        return LINT, ""
    if _TEST.search(error):
        return TEST, ""
    if match := _USAGE_AND_ERROR.search(error):
        return CLI_USAGE, normalize(match.group(1))
    # Without a usage line, only a whole name marks a usage error: print_tool_output starts the line of any other error with "TOOL: error: ".
    tool_error = _CLI_USAGE.search(error)
    stable = normalize(f"{tool_error.group(1).strip()}: error: {tool_error.group(2)}") if tool_error else ""
    if tool_error and not re.fullmatch(r"\w+", tool_error.group(1).strip()):
        return CLI_USAGE, stable
    lasts = list(_TRACEBACK_LAST.finditer(error)) if "Traceback" in error or "Error:" in error else []
    if lasts:
        last = lasts[-1]
        return TRACEBACK, normalize(f"{last.group(1)}: {last.group(2) or ''}")
    if match := _TIMEOUT.search(error):
        line = error[error.rfind("⏎", 0, match.start()) + 1 :].split("⏎", 1)[0]
        return TIMEOUT, stable or normalize(line)
    if tool_error:
        return OTHER, stable
    if code := _EXIT_CODE.match(error):
        return EXIT_STATUS, f"exit {code.group(1)}"
    return OTHER, normalize(error[:_ERROR_START_CHARS])


def build_key(command: str, kind: str, stable: str) -> str:
    """An exception class whatever ran it, a program and exit code, or a program, the kind and the start of the error."""
    if kind == TRACEBACK:
        return f"{kind} | {stable.split(':', 1)[0]}"
    if kind == EXIT_STATUS:
        return f"{command} | {stable}"
    if kind in (OTHER, TIMEOUT):  # "TOOL: error: " would take most of the start, so that different errors of a tool look alike
        stable = stable.split(": error: ", 1)[-1]
    return f"{command} | {kind} | {stable[:40]}".rstrip(" |")


def head_and_tail(text: str, each: int = 400) -> str:
    return text if len(text) <= 2 * each + 5 else f"{text[:each]} … {text[-each:]}"


def build_failures(calls: list[FailedCall]) -> list[Failure]:
    """One Failure per distinct tool_use_id (a forked or resumed session repeats its source's records), oldest first."""
    seen: set[str] = set()
    failures: list[Failure] = []
    for call in sorted(calls, key=lambda c: c.time):
        key = call.tool_use_id or f"{call.agent}|{call.time}|{call.tool_input[:80]}"
        if key in seen:
            continue
        seen.add(key)
        command = name_command(call.tool, call.tool_input)
        # Before the key is made from it: the key goes into the message and the log too.
        error = hide_secrets(call.error.replace(_NEWLINE, "\n")).replace("\n", _NEWLINE)
        kind, stable = classify(call.tool, error)
        failures.append(
            Failure(
                agent=call.agent.split(" subagent ")[0],
                time=call.time,
                tool=call.tool,
                command=command,
                kind=kind,
                key=build_key(command, kind, stable),
                tool_input=head_and_tail(hide_secrets(call.tool_input, is_shell_command=call.tool == "Bash").replace("\n", _NEWLINE), 200),
                error=head_and_tail(error),
            )
        )
    return failures


@dataclass
class GrownMistake:
    key: str
    failures: list[Failure]
    count_before: int
    calls_per_1000: float
    calls_per_1000_before: float

    def to_json(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "count": len(self.failures),
            "count_before": self.count_before,
            "agents": sorted({failure.agent for failure in self.failures}),
            "calls_per_1000": round(self.calls_per_1000, 2),
            "calls_per_1000_before": round(self.calls_per_1000_before, 2),
        }


def group_by_key(failures: list[Failure]) -> dict[str, list[Failure]]:
    groups: dict[str, list[Failure]] = {}
    for failure in failures:
        if failure.kind not in ROUTINE_KINDS:
            groups.setdefault(failure.key, []).append(failure)
    return groups


def find_grown_mistakes(groups: dict[str, list[Failure]], tool_calls: int, before: dict[str, Any]) -> list[GrownMistake]:
    """The mistakes that are new or have clearly grown since the count before (its line in the run log), most calls first."""
    grown: list[GrownMistake] = []
    for key, failures in groups.items():
        count_before = before["mistakes"].get(key, 0)
        rate, rate_before = 1000 * len(failures) / max(tool_calls, 1), 1000 * count_before / max(before["tool_calls"], 1)
        if len(failures) >= MIN_CALLS and rate >= MIN_GROWTH * rate_before:
            grown.append(GrownMistake(key, failures, count_before, rate, rate_before))
    return sorted(grown, key=lambda mistake: (-len(mistake.failures), mistake.key))


def summarize_counts(failures: list[Failure]) -> dict[str, Any]:
    by_agent: dict[str, Counter[str]] = defaultdict(Counter)
    for f in failures:
        by_agent[f.agent][f.kind] += 1
    return {
        "failed_calls": len(failures),
        "by_kind": dict(Counter(f.kind for f in failures).most_common()),
        "by_agent": {agent: dict(kinds.most_common()) for agent, kinds in sorted(by_agent.items(), key=lambda kv: -kv[1].total())},
    }


def _short_time(stamp: str) -> str:
    """2026-12-09T23:08:48.589Z as 12-09 23:08Z."""
    return f"{stamp[5:10]} {stamp[11:16]}Z" if len(stamp) >= 16 else stamp


def build_entry(grown: list[GrownMistake], counts: dict[str, Any], total_calls: int, since: datetime, runs_log: Path, logged_at: str) -> str:
    by_kind = ", ".join(f"{k} {n}" for k, n in counts["by_kind"].items())
    lines = [
        f"Failed calls since {since:%m-%d %H:%MZ}: {counts['failed_calls']} of {total_calls}. By kind: {by_kind}.",
        f"{len(grown)} mistakes are new or came at least {MIN_GROWTH} times as often per tool call as in the count before:",
    ]
    for mistake in grown[:MAX_MISTAKES_POSTED]:
        last = mistake.failures[-1]
        agents = Counter(failure.agent for failure in mistake.failures).most_common(4)
        lines.append(
            f"- {mistake.key}: {len(mistake.failures)} calls ({mistake.count_before} before), most by {', '.join(f'{agent} {n}' for agent, n in agents)}. "
            f"The last one, {_short_time(last.time)}: {head_and_tail(last.tool_input, 100)} --> {head_and_tail(last.error, 200)}"
        )
    if len(grown) > MAX_MISTAKES_POSTED:
        lines.append(f"- … and {len(grown) - MAX_MISTAKES_POSTED} more")
    lines += [
        "One line can join calls that failed for different reasons. Many are no mistake, such as a search without a match.",
        "To see more of its calls, search for words from one line of the error (without ⏎), or, if it says only an exit code, for the command with --kinds call:",
        f"    uv run --project ~/NN python -m nn.operations.maintenance.transcript_search TEXT --kinds failed --days {COUNT_WAIT.days + 1}",
        "Check whether a fix was merged after the last call (times are UTC). Otherwise fix the cause of each that costs agents something, or tell its owner.",
        "For a denial or a refusal by a hook, never loosen the rule or the hook, unless the user has approved that, and never have agents get the same done",
        "in another way: have them do what the refusal says, or ask for approval.",
        f"All counts: {runs_log} (the line with time {logged_at}).",
    ]
    return "\n".join(lines)


def skipped_lines_key(skipped: dict[str, Any]) -> str:
    """The known-file key of a transcript's unreadable lines. It holds the count, so the file is reported again when it has more."""
    return f"skipped_lines | {skipped['file']} | {skipped['lines']}"


def build_skipped_lines_entry(skipped: list[dict[str, Any]]) -> str:
    lines = ["Transcript lines that couldn't be read, so any calls or flags in them were missed (maintenance_manager: find out why):"]
    lines += [f"- {s['file']}: {s['lines']} skipped" for s in skipped[:MAX_SKIPPED_FILES_POSTED]]
    if len(skipped) > MAX_SKIPPED_FILES_POSTED:
        lines.append(f"- … and {len(skipped) - MAX_SKIPPED_FILES_POSTED} more files")
    return "\n".join(lines)


Runner = Callable[..., subprocess.CompletedProcess]
JobRunner = Callable[..., dict]


@dataclass
class Message:
    """What this run has to say, and the keys under which it is remembered, so that it is said only once."""

    known: dict[str, str]  # what was said lately
    parts: list[str] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)
    planned: list[str] = field(default_factory=list)  # for --dry-run

    def add(self, text: str, planned: str, keys: list[str] | None = None) -> None:
        self.parts.append(text)
        self.planned.append(planned)
        self.keys += keys or []


def send_message(message: Message, paths: DigestPaths, run: Runner, result: dict[str, Any]) -> None:
    text = "\n\n".join(message.parts)
    outcome = run_send_named_agent_message(SENDER, RECIPIENT, text, run, can_wait=True)
    if outcome.reached:
        paths.unsent_file.unlink(missing_ok=True)
        return
    # What it says still counts as known: the kept text has it, so a later run mustn't say it again.
    write_file_atomically(paths.unsent_file, text, 0o600)
    reason = f"couldn't send the digest to {RECIPIENT} ({outcome.problem}); the next run sends it, from {paths.unsent_file}"
    result.update({"output_state": "error", "reasons": [reason]})


def search_signs_if_due(
    paths: DigestPaths, pace: DigestPace, now: datetime, job_runner: JobRunner, dry_run: bool, message: Message, result: dict[str, Any]
) -> None:
    """Once a day, from the moment where the last search ended, so that no hit counts twice."""
    last = pace.find_last_signs_search()
    if last and not is_over(last + SIGNS_WAIT, now):
        return
    signs = SignPaths(paths.home, paths.signs_file, paths.cut_names_file)
    try:
        entry, result["sign_hits"] = search_and_count(signs, last or now - SIGNS_WAIT, now, dry_run, job_runner)
    except Exception as error:  # noqa: BLE001 - the digest must go out without the signs
        problem = f"The search for signs of recurring problems failed: {type(error).__name__}: {error}"
        result["warnings"].append(problem)
        key = remove_variable_parts(problem)  # an error can name a transcript or a time, which differ each time
        if key not in message.known:
            message.add(f"{problem}\nFind out why. Until it works again, each hourly run tries it.", "report that the search for signs failed", [key])
        return
    message.planned.append(f"add this search to {signs.counts_file}")
    if entry:
        message.add(entry, "report what the signs of recurring problems found")


def report_events(paths: DigestPaths, now: datetime, run: Runner, dry_run: bool, message: Message, result: dict[str, Any]) -> None:
    """Tell the owners of new places in the log of unusual events, each in a message of its own."""
    try:
        result["unusual_events"] = report_unusual_events(UnusualEventPaths(paths.home, paths.merge_gate_events_folder), now, run, dry_run)
    except Exception as error:  # noqa: BLE001 - the digest must go out without the events
        problem = f"The report of unusual events failed: {type(error).__name__}: {error}"
        result["warnings"].append(problem)
        key = remove_variable_parts(problem)  # a failed send can quote IDs and durations, which differ each time
        if key not in message.known:
            message.add(f"{problem}\nFind out why. Until it works again, each hourly run tries it.", "say that the report of unusual events failed", [key])
        return
    if result["unusual_events"]:
        message.planned.append(
            f"tell the owners of {len(result['unusual_events'])} places in the log of unusual events, and record them in {paths.home / RECORD_FILE}"
        )


def run_failed_calls_digest(paths: DigestPaths, now: datetime, run: Runner, job_runner: JobRunner, dry_run: bool) -> dict[str, Any]:
    pace = DigestPace(paths)
    known = read_reported_items(paths.known_file, now, KNOWN_KEEP)
    stamp = now.isoformat(timespec="seconds")
    message = Message(known)
    result: dict[str, Any] = {"output_state": "nothing_new", "dry_run": dry_run, "warnings": []}
    last_count = pace.find_last_count()
    is_count = last_count is None or is_over(last_count + COUNT_WAIT, now)
    if is_count:
        count_failed_calls(paths, pace, last_count or now - COUNT_WAIT, now, message, result)
    search_signs_if_due(paths, pace, now, job_runner, dry_run, message, result)
    report_events(paths, now, run, dry_run, message, result)
    is_logged = is_count or "sign_hits" in result
    if is_logged:
        message.planned.append(f"append a run line to {paths.runs_log}")
    if paths.unsent_file.exists():
        unsent = paths.unsent_file.read_text(encoding="utf-8")
        message.add(
            f"From an earlier run, whose message failed:\n{unsent}", f"send the message that an earlier run couldn't send, then delete {paths.unsent_file}"
        )
    if message.keys:
        message.planned.append(f"record what was reported in {paths.known_file}")
    if message.parts:
        result["output_state"] = "posted"
    elif not is_logged:
        result["output_state"] = "not_due"
    result["changed"] = bool(message.planned)
    mistakes = result.pop("mistakes", None)  # hundreds of counts, which only the run log needs
    if dry_run:
        result["planned"] = message.planned
        if message.parts:
            result["entry"] = "\n\n".join(message.parts)
        return result
    if message.parts:
        send_message(message, paths, run, result)
    if message.keys:
        known.update(dict.fromkeys(message.keys, stamp))
        write_file_atomically(paths.known_file, json.dumps(known, indent=1, ensure_ascii=False), 0o600)
    if is_logged:
        logged = ("output_state", "window", "tool_calls", "failed_calls", "by_kind", "by_agent", "grown", "skipped_lines", "sign_hits")
        append_json_line(paths.runs_log, {"time": stamp, **{k: result.get(k) for k in logged}, "mistakes": mistakes})
    return result


def count_failed_calls(paths: DigestPaths, pace: DigestPace, since: datetime, now: datetime, message: Message, result: dict[str, Any]) -> None:
    """Put the counts, and what has grown, into message and result."""
    sweep = sweep_transcripts(default_roots(paths.home), math.ceil((now - since) / timedelta(minutes=1)), now, include_failed_calls=True)
    failures = build_failures(sweep["failed_calls"])
    counts = summarize_counts(failures)
    total_calls = sum(t["tool_calls"] for t in sweep["transcripts"])
    groups = group_by_key(failures)
    result |= {"window": sweep["window"], "tool_calls": total_calls, **counts, "skipped_lines": sweep["skipped_lines"]}
    result["mistakes"] = {key: len(group) for key, group in sorted(groups.items())}
    result["warnings"] += sweep["warnings"]
    before = pace.find_last_mistakes()
    grown = find_grown_mistakes(groups, total_calls, before) if before else []
    result["grown"] = [mistake.to_json() for mistake in grown]
    if grown:
        entry = build_entry(grown, counts, total_calls, since, paths.runs_log, now.isoformat(timespec="seconds"))
        message.add(entry, f"send {len(grown)} mistakes that are new or have grown to {RECIPIENT}")
    if skipped := [s for s in sweep["skipped_lines"] if skipped_lines_key(s) not in message.known]:
        planned = f"report {len(skipped)} transcripts with unreadable lines"
        message.add(build_skipped_lines_entry(skipped), planned, [skipped_lines_key(s) for s in skipped])


_EXIT_CODES = {"nothing_new": 0, "not_due": 0, "posted": 1}


def run_failed_calls_digest_cli(
    argv: list[str] | None = None,
    paths: DigestPaths | None = None,
    now: datetime | None = None,
    run: Runner = subprocess.run,
    job_runner: JobRunner = run_mini_agent_job,
) -> int:
    parser = ToolArgumentParser(
        tool_name=_TOOL_NAME,
        prog="uv run python -m nn.operations.maintenance.failed_calls_digest",
        description=(
            "Once in 7 days, count the failed tool calls in ned-box and Mac NN transcripts since the last count, and tell maintenance_manager which "
            f"mistakes came at least {MIN_CALLS} times and at least {MIN_GROWTH} times as often per tool call as in the count before, or are new, and "
            "which transcripts have lines that couldn't be read. Once a day, tell it what the search for signs of recurring problems finds "
            "(recurrence_patterns). Each run also tells the owners of the code about new places in the log of unusual events (unusual_events_report). "
            "Exit 0 if there was nothing to send to maintenance_manager, 1 if something was sent to it (or, with --dry-run, would be), "
            "2 if it could not count, search, send or record."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="show the message, but record and send nothing (if the search for signs is due, its model still runs, and its request and answer are saved)",
    )
    args = parser.parse_args(argv)
    paths = paths or DigestPaths()
    now = (now or datetime.now(UTC)).replace(microsecond=0)  # as the log has it, so that the next search for signs starts exactly where this one ended
    try:
        result = run_failed_calls_digest(paths, now, run, job_runner, args.dry_run)
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}
    return print_tool_output(_TOOL_NAME, result, _EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.failed_calls_digest\n")
    sys.exit(2)
