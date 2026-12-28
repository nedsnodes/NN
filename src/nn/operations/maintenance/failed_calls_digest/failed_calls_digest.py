"""Digest a day of failed NN tool calls: group them, find the repeats, and post new ones to maintenance_manager and efficiency_manager.

Reads every tool call whose result came back with is_error in the last --hours (default 24) of ned-box and Mac NN
transcripts, through transcript_sweep's parser. Code gives each failure a kind and a signature (the tool or command,
the kind, and the error with its variable parts removed), and a repeat is a signature seen 2 or more times or from 2
or more agents. Routine kinds are only counted: lint and test failures (the normal edit loop), permission denials
(transcript_sweep already flags those) and commands that Claude Code killed as it shut down. A cheap model (the
failed-calls-digest mini-agent, NN Mini-Agent__hld) then merges signatures that are the same mistake, names each repeat, and suggests a fix: a tool change, or a line in the
agent's instructions. A repeat that it finds to be no mistake, such as a search without a match, is only logged.
Its answer is checked against the signatures it was given, and code recounts every repeat.

A known-repeats file (~/.local/state/nn-agents/maintenance_manager/failed-calls-known.json) keeps a repeat from being
posted again for KNOWN_KEEP. It holds a key coarser than the signature (build_known_key), and a repeat is new only when
most of its calls have keys not in it, so a mistake already posted stays quiet when its wording drifts. One message lists the new repeats,
and the transcripts with lines that couldn't be read, each once until its count changes or KNOWN_KEEP passes. It also
has what the daily search for the signs of solved root causes (root_cause_signs) finds. None is posted on a day without any of these. maintenance_manager forwards each repeat to its owner. Each run appends one
line to failed-calls-digest.jsonl in the same folder.
"""

from __future__ import annotations

import json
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
from nn.operations.maintenance.reported_items__common import read_reported_items
from nn.operations.maintenance.root_cause_signs.root_cause_signs import SIGNS_FILE, SignPaths, search_and_count
from nn.operations.maintenance.transcript_sweep.transcript_sweep import (
    FailedCall,
    default_roots,
    is_denial,
    is_user_interrupt,
    strip_heredocs,
    sweep_transcripts,
)

_TOOL_NAME = "failed_calls_digest"
SENDER = "failed-calls-digest"
FORWARDER = "maintenance_manager"  # forwards each repeat to its owner, so a digest it didn't get is sent again
RECIPIENTS = f"{FORWARDER},efficiency_manager"
REPO_ROOT = Path(__file__).resolve().parents[5]
SETUP_FILE = Path(__file__).resolve().parent / "failed_calls_digest__mini_agent_setup.json"
KNOWN_KEEP = timedelta(days=14)  # a repeat still happening two weeks after it was posted is posted again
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
_WRAPPERS = frozenset({"timeout", "env", "time", "nice", "sudo", "bash", "sh", "then", "do", "else", "!"})
_SHELL_SYNTAX = frozenset({"true", "false", "done", "fi", "for", "while", "if", "export", "set", "sleep"})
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


def normalize(text: str) -> str:
    for pattern, replacement in _VARIABLE:
        text = pattern.sub(replacement, text)
    return text.strip()[:120]


def name_command(tool: str, tool_input: str) -> str:
    """The tool name, or for Bash the program (or python -m module, or subcommand) of the last step that does more than read or print."""
    if tool != "Bash":
        return tool
    script = strip_heredocs(tool_input)
    values = {name: double or single or bare for name, double, single, bare in _VARIABLE_SET.findall(script)}
    script = _VARIABLE_USED.sub(lambda m: values.get(m.group(1) or m.group(2), m.group()), _QUOTED.sub("''", _QUOTED_VARIABLE.sub(r"\1", script)))
    script = re.sub(r"\S*python3?\s+-m\s+json\.tool", "json.tool", script)
    steps = [step.split() for step in re.split(r"&&|\|\||;|\||\n", script) if step.split()]
    if not steps:
        return "Bash"
    reader = ""  # the last step that only reads or prints, which names a command without any other step
    for words in reversed(steps):
        words = [w for w in words if w not in _WRAPPERS and not re.fullmatch(r"\w+=\S*|\d+|[(){}]", w)]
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
    if _TIMEOUT.search(error):
        return TIMEOUT, stable or "timed out"
    if tool_error:
        return OTHER, stable
    if code := _EXIT_CODE.match(error):
        body = error[code.end() :].strip(" ⏎")
        lines = [line for line in body.split("⏎") if line.strip()]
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


def build_brief(groups: dict[str, SignatureGroup], hours: int) -> str:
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
        f"Failed tool calls by NN agents in the last {hours} hours, grouped by signature (routine lint, test and permission "
        "failures are left out). Follow your prompt file, and answer with the JSON object it describes.\n\n" + json.dumps(listed, indent=1, ensure_ascii=False)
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
    new: bool = True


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


def build_entry(repeats: list[Repeat], counts: dict[str, Any], total_calls: int, hours: int, runs_log: Path, logged_at: str) -> str:
    new = [r for r in repeats if r.new]
    by_kind = ", ".join(f"{k} {n}" for k, n in counts["by_kind"].items())
    lines = [
        f"Failed-calls digest, last {hours} hours: {counts['failed_calls']} failed calls of {total_calls}. By kind: {by_kind}. "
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
    lines.append(
        f"maintenance_manager: forward each to its owner. efficiency_manager: for your waste tally. Full run: {runs_log} (the line with time {logged_at})."
    )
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
class DigestPaths:
    home: Path = field(default_factory=Path.home)
    signs_file: Path = SIGNS_FILE

    @property
    def state_folder(self) -> Path:
        return self.home / ".local" / "state" / "nn-agents" / "maintenance_manager"

    @property
    def runs_log(self) -> Path:
        return self.state_folder / "failed-calls-digest.jsonl"

    @property
    def known_file(self) -> Path:
        return self.state_folder / "failed-calls-known.json"

    @property
    def unsent_file(self) -> Path:
        """The digest FORWARDER didn't get, for the next run to send: its calls will be outside that run's window."""
        return self.known_file.with_name("failed-calls-digest-unsent.md")

    @property
    def pack_dir(self) -> Path:
        return self.home / ".local" / "state" / "nn-agents" / "mini-agent-packs"


def load_setup() -> tuple[MiniAgentSetup, MiniAgentContextPack]:
    setup = read_mini_agent_setup(SETUP_FILE)
    return setup, build_mini_agent_context_pack(setup, REPO_ROOT)


def run_failed_calls_digest(paths: DigestPaths, now: datetime, hours: int, run: Runner, job_runner: JobRunner, dry_run: bool) -> dict[str, Any]:
    sweep = sweep_transcripts(default_roots(paths.home), hours * 60, now, include_failed_calls=True)
    total_calls = sum(t["tool_calls"] for t in sweep["transcripts"])
    failures = build_failures(sweep["failed_calls"])
    counts = summarize_counts(failures)
    groups = group_failures([f for f in failures if f.kind not in ROUTINE_KINDS])
    known = read_reported_items(paths.known_file, now, KNOWN_KEEP)
    result: dict[str, Any] = {
        "dry_run": dry_run,
        "window": sweep["window"],
        "tool_calls": total_calls,
        **counts,
        "skipped_lines": sweep["skipped_lines"],
        "warnings": list(sweep["warnings"]),
    }
    repeats: list[Repeat] = []
    if any(g.is_repeat for g in groups.values()):
        setup, pack = load_setup()
        with tempfile.TemporaryDirectory() as empty:
            job = job_runner(setup, pack, build_brief(groups, hours), cwd=Path(empty), pack_dir=paths.pack_dir)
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
        keys = [f.known_key for sig in repeat.signatures for f in groups[sig].failures]
        mostly_unknown = sum(key not in known for key in keys) * 2 > len(keys)  # a known mistake in new wording stays quiet
        repeat.new = mostly_unknown and repeat.fix_place != NO_MISTAKE
    new = [r for r in repeats if r.new]
    new_skipped = [s for s in sweep["skipped_lines"] if skipped_lines_key(s) not in known]
    stamp = now.isoformat(timespec="seconds")
    skipped_entry = build_skipped_lines_entry(new_skipped) if new_skipped else None
    entry = build_entry(repeats, counts, total_calls, hours, paths.runs_log, stamp) if new else None
    unsent = paths.unsent_file.read_text(encoding="utf-8") if paths.unsent_file.exists() else ""
    try:
        signs_entry, result["sign_hits"] = search_and_count(SignPaths(paths.home, paths.signs_file), now, hours, dry_run)
    except Exception as error:  # noqa: BLE001 - the digest must go out without the signs
        signs_entry = f"The search for signs of solved root causes failed (maintenance_manager: find out why): {type(error).__name__}: {error}"
        result["warnings"].append(signs_entry)
    text = "\n\n".join(filter(None, [entry, skipped_entry, signs_entry, unsent and f"From an earlier run, whose message failed:\n{unsent}"]))
    result.update({"output_state": "posted" if text else "nothing_new", "repeats": [asdict(r) for r in repeats]})
    if dry_run:
        result["planned"] = [f"append a run line to {paths.runs_log}"]
        if new:
            result["planned"] += [f"post {len(new)} new repeats to {RECIPIENTS}", f"record their signatures in {paths.known_file}"]
        if new_skipped:
            result["planned"].append(f"post {len(new_skipped)} transcripts with unreadable lines to {RECIPIENTS}, and record them in {paths.known_file}")
        if "sign_hits" in result:
            result["planned"].append(f"add this search to {SignPaths(paths.home).counts_file}")
        if signs_entry:
            result["planned"].append(f"post what the signs of solved root causes found to {RECIPIENTS}")
        if unsent:
            result["planned"].append(f"post the digest an earlier run couldn't send to {RECIPIENTS}, then delete {paths.unsent_file}")
        if text:
            result["entry"] = text
        return result
    if text:
        outcome = run_send_named_agent_message(SENDER, RECIPIENTS, text, run)
        if FORWARDER in outcome.sent:
            paths.unsent_file.unlink(missing_ok=True)
            if outcome.problem:
                result["warnings"].append(f"not every recipient got the digest ({outcome.problem})")
        else:
            write_file_atomically(paths.unsent_file, text, 0o600)
            reason = f"couldn't send the digest to {FORWARDER} ({outcome.problem}); the next run sends it, from {paths.unsent_file}"
            result.update({"output_state": "error", "reasons": [reason]})
        # Known even if the send failed: the unsent file now holds these repeats and files, so a later run must not list them again.
        known.update({f.known_key: stamp for r in new for sig in r.signatures for f in groups[sig].failures})
        known.update({skipped_lines_key(s): stamp for s in new_skipped})
        write_file_atomically(paths.known_file, json.dumps(known, indent=1, ensure_ascii=False), 0o600)
    paths.runs_log.parent.mkdir(parents=True, exist_ok=True)
    with paths.runs_log.open("a", encoding="utf-8") as log:
        logged = {
            k: result.get(k)
            for k in ("output_state", "window", "tool_calls", "failed_calls", "by_kind", "by_agent", "model", "repeats", "skipped_lines", "sign_hits")
        }
        log.write(json.dumps({"time": stamp, **logged}, ensure_ascii=False) + "\n")
    return result


_EXIT_CODES = {"nothing_new": 0, "posted": 1}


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
            "Group the last day's failed tool calls in ned-box and Mac NN transcripts by agent and kind, have a cheap model name the "
            "repeats (the same mistake 2+ times or by 2+ agents), and post new repeats that need a fix, the number of transcript lines that couldn't be read in each file, and "
            "what the search for signs of solved root causes finds (root_cause_signs), "
            "to maintenance_manager and efficiency_manager. "
            "Exit 0 if there was nothing to post, 1 if new repeats, unreadable lines, signs, or a digest that an earlier run couldn't send, were posted "
            "(or, with --dry-run, would be), 2 if it could not digest or post."
        ),
    )
    parser.add_argument("--hours", type=int, default=24, help="how far back to look (default 24)")
    parser.add_argument("--dry-run", action="store_true", help="digest and show the entry, but write no files and post nothing (the model still runs)")
    args = parser.parse_args(argv)
    try:
        if args.hours <= 0:
            raise ValueError(f"--hours must be positive, got {args.hours}")
        result = run_failed_calls_digest(paths or DigestPaths(), now or datetime.now(UTC), args.hours, run, job_runner, args.dry_run)
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}
    return print_tool_output(_TOOL_NAME, result, _EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.failed_calls_digest\n")
    sys.exit(2)
