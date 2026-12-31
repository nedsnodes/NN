"""Digest NN's failed tool calls: group them, find the repeats, and send new ones to maintenance_manager.

An hourly timer starts it, and it searches when failed_calls_digest_pace__common says so. It then reads every tool call whose result came back with is_error
in the last 24 hours, or since its last run if that is longer, of ned-box and Mac NN transcripts, through transcript_sweep's parser. Code gives each
failure a kind and a signature (the tool or command, the kind, and the error with its variable parts removed), and a repeat is a signature seen 2 or
more times or from 2 or more agents. Routine kinds are only counted: lint and test failures (the normal edit loop), permission denials
(transcript_sweep already flags those) and commands that Claude Code killed as it shut down. A cheap model (the failed-calls-digest mini-agent, NN
Mini-Agent__hld) then merges signatures that are the same mistake, names each repeat, and suggests a fix: a tool change, or a line in the agent's
instructions. A repeat that it finds to be no mistake, such as a search without a match, is only logged. Its answer is checked against the signatures
it was given, and code recounts every repeat.

A known-repeats file (failed-calls-known.json) keeps the model from judging a repeat again for KNOWN_KEEP. For a mistake it holds a key coarser than
the signature (build_known_key), so that it stays quiet when its wording drifts; for a result that is no mistake, the signature. One message lists the
new repeats, and the transcripts with lines that couldn't be read, each once until its count changes or KNOWN_KEEP passes. Once a day, also when no
search is due, it has what recurrence_patterns finds: signs of recurring problems, and calls of what was cut from NN's programs. maintenance_manager forwards each repeat to its
owner, and records with --judged whether one was worth fixing, which sets the pace. The message waits for its next prompt. Each start also tells the
owners of the code about new places in the log of unusual events (unusual_events_report). Each run that searched for failed calls or signs appends one line to
failed-calls-digest.jsonl.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    MiniAgentContextPack,
    MiniAgentSetup,
    build_mini_agent_context_pack,
    read_mini_agent_setup,
    run_mini_agent_job,
)
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.json_file__common import append_json_line
from nn.common.reviewed_items__common import RoundResult
from nn.operations.maintenance.failed_calls_digest.failed_calls_digest_pace__common import SIGNS_WAIT, DigestPace, DigestPaths, is_over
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
PROGRAM = f"uv run --project ~/NN python -m nn.operations.maintenance.{_TOOL_NAME}"
REPO_ROOT = Path(__file__).resolve().parents[5]
SETUP_FILE = Path(__file__).resolve().parent / "failed_calls_digest__mini_agent_setup.json"
KNOWN_KEEP = timedelta(days=14)  # a repeat still happening two weeks after it was judged is judged again
SHORTEST_LOOK_BACK = timedelta(days=1)  # a mistake counts as a repeat if it was made twice in this time
MAX_REPEATS_POSTED = 12
MAX_SKIPPED_FILES_POSTED = 12
MAX_CALLS_PER_SIGNATURE = 3  # examples per signature in the model's brief

# Kinds. ROUTINE_KINDS are counted, never sent to the model or posted.
LINT, TEST, DENIAL, SHUTDOWN = "lint", "test", "denial", "shutdown"
ROUTINE_KINDS = frozenset({LINT, TEST, DENIAL, SHUTDOWN})
NO_MISTAKE = "none"  # the model's fix_place for a repeat that needs no fix: logged, never posted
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
_TOOL_OUTPUT_START = re.compile(r"(?:^|⏎ )\{ ⏎ +\"output_state\": \"")
_REASON = re.compile(r"\"reasons?\": (?:\[ ⏎ +)?\"((?:[^\"\\]|\\.)+)\"")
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
    signature: str
    tool_input: str
    error: str  # head and tail of the result, so a compound command's failing end and a traceback's last line survive
    known_key: str = ""  # coarser than signature, so a repeat already posted stays known when its wording drifts

    def brief_json(self) -> dict[str, str]:
        return {"agent": self.agent, "time": self.time, "input": self.tool_input, "error": self.error}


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
    if is_denial(error) or is_user_interrupt(error):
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
        body = error[code.end() :].strip(" ⏎")
        # The end of our tools' JSON output is the same for every state. Most tools print "TOOL: STATE: reason" before it.
        # If the result goes on after that output, a later command of the same call failed.
        before, *output = _TOOL_OUTPUT_START.split(body, maxsplit=1) if body.endswith("}") else [body]
        if output and not before.strip():
            state, reason = output[0].split('"', 1)[0], _REASON.search(output[0])
            before = f"{state}: {reason.group(1)}" if reason else state
        lines = [line for line in before.split("⏎") if re.search(r"\w", line)]
        return EXIT_STATUS, f"exit {code.group(1)}: " + (normalize(lines[-1])[:60] if lines else "no output")
    return OTHER, normalize(error[:_ERROR_START_CHARS])


def build_known_key(command: str, kind: str, stable: str) -> str:
    """The key the known-repeats file holds: an exception class whatever ran it, a program and exit code, else the signature's start."""
    if kind == TRACEBACK:
        return f"{kind} | {stable.split(':', 1)[0]}"
    if kind == EXIT_STATUS:
        return f"{command} | {stable.split(':', 1)[0]}"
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
        kind, stable = classify(call.tool, call.error)
        failures.append(
            Failure(
                agent=call.agent.split(" subagent ")[0],
                time=call.time,
                tool=call.tool,
                command=command,
                kind=kind,
                signature=f"{command} | {kind} | {stable}".rstrip(" |"),
                known_key=build_known_key(command, kind, stable),
                tool_input=head_and_tail(call.tool_input.replace("\n", _NEWLINE), 200),
                error=head_and_tail(call.error),
            )
        )
    return failures


@dataclass
class SignatureGroup:
    signature: str
    kind: str
    failures: list[Failure] = field(default_factory=list)

    @property
    def agents(self) -> list[str]:
        return sorted({f.agent for f in self.failures})

    @property
    def is_repeat(self) -> bool:
        return len(self.failures) >= 2 or len(self.agents) >= 2


def group_failures(failures: list[Failure]) -> dict[str, SignatureGroup]:
    groups: dict[str, SignatureGroup] = {}
    for failure in failures:
        groups.setdefault(failure.signature, SignatureGroup(failure.signature, failure.kind)).failures.append(failure)
    return groups


def build_brief(groups: dict[str, SignatureGroup], since: datetime) -> str:
    listed = [
        {
            "signature": g.signature,
            "count": len(g.failures),
            "agents": g.agents,
            "examples": [f.brief_json() for f in g.failures[:MAX_CALLS_PER_SIGNATURE]],
        }
        for g in sorted(groups.values(), key=lambda g: (-len(g.failures), g.signature))
    ]
    return (
        f"Failed tool calls by NN agents since {since:%Y-%m-%d %H:%MZ}, grouped by signature (routine lint, test and permission "
        "failures, and repeats judged before, are left out). Follow your prompt file, and answer with the JSON object it describes.\n\n"
        + json.dumps(listed, indent=1, ensure_ascii=False)
    )


@dataclass
class Repeat:
    name: str
    signatures: list[str]
    count: int
    agents: list[str]
    cause: str
    fix_place: str
    fix: str
    owner: str
    first_seen: str = ""
    last_seen: str = ""
    new: bool = True  # needs a fix, or may need one


def check_answer(answer: Any, groups: dict[str, SignatureGroup]) -> tuple[list[Repeat], list[str]]:
    """Repeats from the model's answer, recounted by code, then those it left out; and warnings for parts of the answer that were dropped."""
    warnings: list[str] = []
    raw = answer.get("repeats") if isinstance(answer, dict) else None
    if not isinstance(raw, list):
        warnings.append("the mini-agent's answer has no repeats list; repeats are listed by signature only")
        raw = []
    repeats: list[Repeat] = []
    claimed: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            warnings.append(f"dropped a repeat that is not an object: {str(item)[:80]}")
            continue
        named = item.get("signatures")
        if not isinstance(named, list) or not all(isinstance(s, str) for s in named):
            warnings.append(f"dropped a repeat whose signatures aren't a list of strings: {str(item)[:80]}")
            continue
        signatures = [s for s in dict.fromkeys(named) if s in groups and s not in claimed]
        unknown = [s for s in named if s not in groups]
        if unknown:
            warnings.append(f"dropped signatures the mini-agent invented or misspelled: {unknown[:3]}")
        failures = [f for s in signatures for f in groups[s].failures]
        agents = sorted({f.agent for f in failures})
        if len(failures) < 2 and len(agents) < 2:
            continue
        claimed.update(signatures)
        times = sorted(f.time for f in failures)
        fix_place = item.get("fix_place") if item.get("fix_place") in ("tool", "instructions", NO_MISTAKE) else "unsure"
        repeats.append(
            Repeat(
                name=str(item.get("name") or signatures[0])[:120],
                signatures=signatures,
                count=len(failures),
                agents=agents,
                cause=str(item.get("cause") or "")[:300],
                fix_place=fix_place,
                fix=str(item.get("fix") or "")[:400],
                owner=str(item.get("owner") or "unsure"),
                first_seen=times[0],
                last_seen=times[-1],
            )
        )
    for group in groups.values():  # a repeat the model missed still counts
        if group.is_repeat and group.signature not in claimed:
            times = sorted(f.time for f in group.failures)
            repeats.append(Repeat(group.signature, [group.signature], len(group.failures), group.agents, "", "unsure", "", "unsure", times[0], times[-1]))
    repeats.sort(key=lambda r: (-r.count, r.name))
    return repeats, warnings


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


def build_entry(repeats: list[Repeat], counts: dict[str, Any], total_calls: int, since: datetime, runs_log: Path, logged_at: str) -> str:
    new = [r for r in repeats if r.new]
    by_kind = ", ".join(f"{k} {n}" for k, n in counts["by_kind"].items())
    lines = [
        f"Failed-calls digest since {since:%m-%d %H:%MZ}: {counts['failed_calls']} failed calls of {total_calls}. By kind: {by_kind}. "
        + f"{len(new)} new repeats (the same mistake 2+ times or by 2+ agents):"
    ]
    for r in new[:MAX_REPEATS_POSTED]:
        fix = f" Fix ({r.fix_place}, owner {r.owner}): {r.fix}" if r.fix else ""
        cause = f" Cause: {r.cause}" if r.cause else ""
        seen = f"{_short_time(r.first_seen)} to {_short_time(r.last_seen)}"
        lines.append(f"- {r.name}: {r.count} calls by {', '.join(r.agents)}, {seen}.{cause}{fix} [{'; '.join(r.signatures)[:200]}]")
    if len(new) > MAX_REPEATS_POSTED:
        lines.append(f"- … and {len(new) - MAX_REPEATS_POSTED} more")
    lines.append("Before fixing one, check whether a fix merged after its last call (times are UTC).")
    lines.append(f"Forward each to its owner. Full run: {runs_log} (the line with time {logged_at}).")
    lines.append("Then record whether at least one was worth fixing (found) or none was (empty), because that sets how soon the next search comes:")
    lines.append(f"    {PROGRAM} --judged {logged_at} found")
    lines.append(f"    {PROGRAM} --judged {logged_at} empty")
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


def load_setup() -> tuple[MiniAgentSetup, MiniAgentContextPack]:
    setup = read_mini_agent_setup(SETUP_FILE)
    return setup, build_mini_agent_context_pack(setup, REPO_ROOT)


def choose_groups_to_judge(failures: list[Failure], known: dict[str, str], last_round: datetime | None) -> dict[str, SignatureGroup]:
    """The signatures that the model hasn't judged lately. One that failed once comes along, because it can be the same mistake as another, but
    only in the first round after it."""
    groups = group_failures([f for f in failures if f.kind not in ROUTINE_KINDS and f.known_key not in known and f.signature not in known])
    return {
        name: group for name, group in groups.items() if group.is_repeat or last_round is None or datetime.fromisoformat(group.failures[-1].time) > last_round
    }


def judge_groups(groups: dict[str, SignatureGroup], since: datetime, paths: DigestPaths, job_runner: JobRunner, result: dict[str, Any]) -> list[Repeat]:
    """Ask the model, and put what it cost and what went wrong into result."""
    setup, pack = load_setup()
    with tempfile.TemporaryDirectory() as empty:
        job = job_runner(setup, pack, build_brief(groups, since), cwd=Path(empty), pack_dir=paths.pack_dir)
    result["model"] = {k: job.get(k) for k in ("model", "cost_usd", "wall_s", "output_state")}
    if job.get("output_state") == "answered":
        repeats, warnings = check_answer(job.get("answer"), groups)
        result["warnings"] += warnings
    else:
        repeats, _ = check_answer({"repeats": []}, groups)
        result["warnings"].append(
            f"the mini-agent didn't answer ({job.get('output_state')}: {'; '.join(job.get('reasons', []))[:300]}); repeats are listed by signature only"
        )
    for repeat in repeats:
        repeat.new = repeat.fix_place != NO_MISTAKE
    return repeats


@dataclass
class Message:
    """What this run has to say, and the keys under which it is remembered, so that it is said only once."""

    known: dict[str, str]  # what was judged or said lately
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


def run_failed_calls_digest(paths: DigestPaths, now: datetime, hours: int | None, run: Runner, job_runner: JobRunner, dry_run: bool) -> dict[str, Any]:
    """hours: search now and look that far back, whatever the pace says."""
    pace = DigestPace(paths)
    known = read_reported_items(paths.known_file, now, KNOWN_KEEP)
    stamp = now.isoformat(timespec="seconds")
    message = Message(known)
    result: dict[str, Any] = {"output_state": "nothing_new", "dry_run": dry_run, "warnings": []}
    round_result: RoundResult | None = None
    is_search = hours is not None or is_over(pace.find_wait_end(), now)
    if is_search:
        round_result = search_failed_calls(paths, pace, now, hours, job_runner, dry_run, message, result)
    search_signs_if_due(paths, pace, now, job_runner, dry_run, message, result)  # whatever the pace says
    report_events(paths, now, run, dry_run, message, result)
    is_logged = is_search or "sign_hits" in result
    if is_logged:
        message.planned.append(f"append a run line to {paths.runs_log}")
    if paths.unsent_file.exists():
        unsent = paths.unsent_file.read_text(encoding="utf-8")
        message.add(
            f"From an earlier run, whose message failed:\n{unsent}", f"send the message that an earlier run couldn't send, then delete {paths.unsent_file}"
        )
    if message.keys:
        message.planned.append(f"record what was judged or reported in {paths.known_file}")
    if message.parts:
        result["output_state"] = "posted"
    elif not is_logged:
        result["output_state"] = "not_due"
    result["changed"] = bool(message.planned)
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
    if round_result:
        pace.rounds.set_round_result(stamp, round_result, now)
    if is_logged:
        logged = ("output_state", "window", "tool_calls", "failed_calls", "by_kind", "by_agent", "model", "repeats", "skipped_lines", "sign_hits")
        line = {"time": stamp, **{k: result.get(k) for k in logged}}
        append_json_line(paths.runs_log, line)
        pace.runs.append(line)
    next_search = pace.find_wait_end()
    result["next_search_at"] = next_search.isoformat(timespec="seconds") if next_search else None
    return result


def search_failed_calls(
    paths: DigestPaths,
    pace: DigestPace,
    now: datetime,
    hours: int | None,
    job_runner: JobRunner,
    dry_run: bool,
    message: Message,
    result: dict[str, Any],
) -> RoundResult | None:
    """Put what the search finds into message and result, and return the round's result, or None if there was nothing to judge."""
    since = now - timedelta(hours=hours) if hours is not None else min(now - SHORTEST_LOOK_BACK, pace.find_last_search() or now)
    sweep = sweep_transcripts(default_roots(paths.home), math.ceil((now - since) / timedelta(minutes=1)), now, include_failed_calls=True)
    failures = build_failures(sweep["failed_calls"])
    counts = summarize_counts(failures)
    total_calls = sum(t["tool_calls"] for t in sweep["transcripts"])
    result |= {"window": sweep["window"], "tool_calls": total_calls, **counts, "skipped_lines": sweep["skipped_lines"]}
    result["warnings"] += sweep["warnings"]
    groups = choose_groups_to_judge(failures, message.known, pace.find_last_round())
    has_repeat = any(group.is_repeat for group in groups.values())
    repeats = judge_groups(groups, since, paths, job_runner, result) if has_repeat else []
    result["repeats"] = [asdict(repeat) for repeat in repeats]
    for repeat in repeats:
        # A result that is no mistake is remembered by its exact signature: a real mistake can have the same coarse key, such as grep's exit 1.
        message.keys += [f.known_key if repeat.new else f.signature for signature in repeat.signatures for f in groups[signature].failures]
    new = [repeat for repeat in repeats if repeat.new]
    if repeats:
        message.planned.append(f"record this round, with {len(repeats)} repeats, in {paths.rounds_file}")
    if new:
        stamp = now.isoformat(timespec="seconds")
        message.add(build_entry(repeats, counts, total_calls, since, paths.runs_log, stamp), f"send {len(new)} new repeats to {RECIPIENT}")
    if skipped := [s for s in sweep["skipped_lines"] if skipped_lines_key(s) not in message.known]:
        planned = f"report {len(skipped)} transcripts with unreadable lines"
        message.add(build_skipped_lines_entry(skipped), planned, [skipped_lines_key(s) for s in skipped])
    if not has_repeat:
        return None
    return "open" if new else "empty"


def record_round_result(paths: DigestPaths, round_id: str, round_result: RoundResult, now: datetime) -> dict[str, Any]:
    pace = DigestPace(paths)
    rounds = pace.rounds.rounds
    if round_id not in rounds:
        still_open = [name for name, past in rounds.items() if past.result == "open"]
        reason = f"no round {round_id} is in {paths.rounds_file}. Nothing was recorded. Rounds without a result yet: {', '.join(still_open) or 'none'}"
        return {"output_state": "refused", "changed": False, "reasons": [reason]}
    changed = rounds[round_id].result != round_result
    if changed:
        pace.rounds.set_round_result(round_id, round_result, now)
    next_search = pace.find_wait_end()
    return {"output_state": "recorded", "changed": changed, "next_search_at": next_search.isoformat(timespec="seconds") if next_search else None}


_EXIT_CODES = {"nothing_new": 0, "not_due": 0, "recorded": 0, "posted": 1, "refused": 1}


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
            "Group the failed tool calls of the last 24 hours, or since the last run if that is longer, in ned-box and Mac NN transcripts, have a "
            "cheap model name the repeats (the same mistake 2+ times or by 2+ agents) that it hasn't judged in the last 14 days, and send those that "
            "need a fix to maintenance_manager. The message also has the number of transcript lines that couldn't be read in each file and, once a "
            "day, what the search for signs of recurring problems finds (recurrence_patterns). Each run also tells the owners of the code about new places in the "
            "log of unusual events (unusual_events_report). It searches the failed calls only when its wait is over: 1 hour at "
            "first, twice as long after each round without a real find, half as long after each round with one. "
            "Exit 0 if there was nothing to send to maintenance_manager, no search is due, or a round's result was recorded; 1 if something was sent "
            "to maintenance_manager (or, with --dry-run, would be), or --judged named an unknown round; 2 if it could not search, send or record."
        ),
    )
    parser.add_argument("--hours", type=int, help="search now, whatever the wait says, and look this far back")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="show the message, but record and send nothing (if a search is due, the model still runs, and its request and answer are saved)",
    )
    parser.add_argument(
        "--judged", nargs=2, metavar=("ROUND", "RESULT"), help="record that a round, named by its time, was 'found' (a repeat worth fixing) or 'empty'"
    )
    args = parser.parse_args(argv)
    if args.hours is not None and args.hours <= 0:
        parser.error(f"--hours must be positive, got {args.hours}")
    if args.judged and args.judged[1] not in ("found", "empty"):
        parser.error(f"RESULT must be found or empty, got {args.judged[1]}")
    if args.judged and (args.hours is not None or args.dry_run):
        parser.error("--judged goes with no other option")
    paths = paths or DigestPaths()
    now = (now or datetime.now(UTC)).replace(microsecond=0)  # as the log has it, so that the next search for signs starts exactly where this one ended
    try:
        if args.judged:
            result = record_round_result(paths, *args.judged, now)
        else:
            result = run_failed_calls_digest(paths, now, args.hours, run, job_runner, args.dry_run)
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}
    return print_tool_output(_TOOL_NAME, result, _EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.failed_calls_digest\n")
    sys.exit(2)
