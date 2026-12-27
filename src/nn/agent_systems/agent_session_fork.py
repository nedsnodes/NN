"""Fork a warm agent session and run one prompt in the fork, for realistic A/B tests.

Usage (from any folder):
    uv run --project ~/NN python -m nn.agent_systems.agent_session_fork (--agent NAME | --transcript PATH) --prompt TEXT
        [--allow-docs] [--keep] [--timeout SECONDS] [--dry-run] [-- CLAUDE-ARGS...]

A fork starts with the source session's whole context (a named agent's real,
messy context, often 200K tokens or more) and costs little, because its prefix
matches the source's prompt cache. The source session and its transcript are
never changed. Steps:
  1. picks the source transcript: with --agent NAME, the newest one Claude Code
     wrote in ~/NN-worktrees/NAME, but not of a session that claude -p started; with --transcript, that file;
  2. adds a throwaway worktree of ~/NN at the source worktree's HEAD (origin/main
     if it has none) under ~/.local/state/nn-agents/forks/, so the fork's edits
     never touch the source agent's worktree;
  3. copies the transcript into that folder's ~/.claude/projects dir, because
     Claude Code finds sessions by working folder;
  4. runs claude -p --resume SOURCE-ID --fork-session --output-format json there,
     with PROMPT on stdin, adding any CLAUDE-ARGS given after --, with GitHub cut off (no
     GH_TOKEN, an empty GH_CONFIG_DIR, so no push, PR or merge) and, unless
     --allow-docs, Google Docs cut off too (an empty NN_GDOCS_CONFIG_DIR);
  5. removes the throwaway worktree unless --keep. With --cwd FOLDER it skips
     steps 2 and 5 and runs in FOLDER as it is, for read-only forks that need
     low latency (for example a docs expert answering many questions). The fork's transcript stays
     in ~/.claude/projects, so it can be read or resumed later.

Output is one JSON object on stdout: output_state "forked" (exit 0; with the
fork's session ID, result, usage and the source's context size),
"fork_failed" (exit 1; claude ran but reported an error or exited non-zero) or
"error" (exit 2). --dry-run reports the source and the command and writes nothing.

Cost: claude's total_cost_usd (passed through as is) also counts the source
session's earlier responses, so it overstates a fork's cost many times over.
fork_own_usage is the fork's own: tokens and cost_usd of the responses in the
fork transcript that the source transcript doesn't have, each counted once.
Subagent responses are in their own transcripts and are not counted. A fork
stays cheap only when its cached prefix matches the source's: build the source
with the same --tools, --system-prompt and --json-schema as its forks (a
--json-schema adds a tool, so a fork that adds one rewrites the whole context).
So a fork of a session that was started or resumed with --system-prompt-snapshot=off isn't
cheap: a coder's or test_coder's, and any session that was resumed after a crash.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import NoReturn

from nn.agent_systems.named_agents.named_agent_session_record import find_claude_project_folder, find_newest_session_transcript
from nn.common.claude_api_price__common import price_turn
from nn.identity_and_security.github_tokens__common import GITHUB_CREDENTIAL_VARIABLES

AGENT_SESSION_FORK_TOOL_NAME = "agent_session_fork"
AGENT_SESSION_FORK_COMMAND = "uv run --project ~/NN python -m nn.agent_systems.agent_session_fork"
AGENT_SESSION_FORK_EXIT_CODES = {"forked": 0, "fork_failed": 1}
DEFAULT_FORK_TIMEOUT_S = 1800
GIT_TIMEOUT_S = 120

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class AgentSessionForkPaths:
    """Where the tool reads and writes; tests point these at a temporary folder."""

    repo: Path = field(default_factory=lambda: Path.home() / "NN")
    worktrees_folder: Path = field(default_factory=lambda: Path.home() / "NN-worktrees")
    claude_projects: Path = field(default_factory=lambda: Path.home() / ".claude" / "projects")
    forks_folder: Path = field(default_factory=lambda: Path.home() / ".local" / "state" / "nn-agents" / "forks")

    def project_dir(self, folder: Path) -> Path:
        """Claude Code's transcript folder for a working folder."""
        return find_claude_project_folder(self.claude_projects, folder)


class AgentSessionForkError(Exception):
    """An input or a called program was unusable; the message says what to do."""


def find_newest_agent_transcript(name: str, paths: AgentSessionForkPaths) -> Path:
    worktree = paths.worktrees_folder / name
    transcript = find_newest_session_transcript(paths.claude_projects, worktree)
    if transcript is None:
        folder = paths.project_dir(worktree)
        raise AgentSessionForkError(
            f"no transcripts in {folder}, except of sessions that claude -p started: has {name} run in ~/NN-worktrees/{name} on this machine? Pass --transcript PATH instead."
        )
    return transcript


def measure_transcript_context_tokens(transcript: Path) -> int:
    """The context size at the transcript's last model call: input plus cache-read plus cache-write tokens."""
    usage: dict = {}
    with transcript.open(encoding="utf-8") as lines:
        for line in lines:
            try:
                message = json.loads(line).get("message")
            except (json.JSONDecodeError, AttributeError):
                continue
            if isinstance(message, dict) and isinstance(message.get("usage"), dict):
                usage = message["usage"]
    return sum(int(usage.get(key) or 0) for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))


def read_assistant_responses(transcript: Path) -> dict[str, tuple[str | None, dict]]:
    """Each API response in transcript, by message id: its model and the usage on its last record (the final count)."""
    responses: dict[str, tuple[str | None, dict]] = {}
    with transcript.open(encoding="utf-8") as lines:
        for line in lines:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            message = record.get("message") if isinstance(record, dict) and record.get("type") == "assistant" else None
            if isinstance(message, dict) and message.get("id") and isinstance(message.get("usage"), dict):
                responses[message["id"]] = (message.get("model"), message["usage"])
    return responses


def measure_fork_own_usage(fork_transcript: Path, source_transcript: Path | None) -> tuple[dict, list[str]]:
    """The fork's own tokens and cost: responses in the fork transcript that the source transcript doesn't have.

    claude's total_cost_usd for a fork also counts the source session's earlier
    responses, which the fork transcript replays; this counts only the new ones.
    Without a source transcript, every response counts.
    Returns the usage and any warnings (a model with no known price is counted as $0).
    """
    source_ids = set(read_assistant_responses(source_transcript)) if source_transcript else set()
    usage = dict.fromkeys(("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"), 0)
    usage.update(requests=0, cost_usd=0.0)
    unpriced: set[str] = set()
    for message_id, (model, response_usage) in read_assistant_responses(fork_transcript).items():
        if message_id in source_ids or model == "<synthetic>":  # Claude Code's placeholder messages make no model call
            continue
        usage["requests"] += 1
        for key in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"):
            usage[key] += int(response_usage.get(key) or 0)
        if price_turn(model, {"output_tokens": 1_000_000}) == 0:
            unpriced.add(str(model))
        usage["cost_usd"] += price_turn(model, response_usage)
    usage["cost_usd"] = round(usage["cost_usd"], 4)
    warnings = [f"no price known for model {model}; its responses count as $0 in fork_own_usage.cost_usd" for model in sorted(unpriced)]
    return usage, warnings


def find_source_commit(transcript: Path, paths: AgentSessionForkPaths, run: Runner) -> str:
    """The HEAD of the worktree the transcript came from, or origin/main when that worktree is gone or isn't one."""
    for worktree in paths.worktrees_folder.iterdir() if paths.worktrees_folder.is_dir() else []:
        if paths.project_dir(worktree) == transcript.parent:
            done = run(["git", "-C", str(worktree), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=GIT_TIMEOUT_S)
            if done.returncode == 0:
                return done.stdout.strip()
    return "origin/main"


def build_fork_environment(environment: Mapping[str, str], empty_folder: Path, *, allow_docs: bool) -> dict[str, str]:
    # Also drop what lets a named agent's session mint its App's tokens: NN_GITHUB_APP (the gh shim mints only when it
    # is set) and the environment git config that holds the credential helper (named_agent_github_app.py).
    child = {
        key: value
        for key, value in environment.items()
        if key not in GITHUB_CREDENTIAL_VARIABLES and key != "NN_GITHUB_APP" and not key.startswith("GIT_CONFIG_")
    }
    child["GH_CONFIG_DIR"] = str(empty_folder)
    if not allow_docs:
        child["NN_GDOCS_CONFIG_DIR"] = str(empty_folder)
    return child


def build_fork_claude_command(source_session_id: str, claude_arguments: Sequence[str]) -> list[str]:
    """The fork's claude command; the prompt goes on stdin, so one starting with '-' is never read as an option."""
    return ["claude", "-p", "--resume", source_session_id, "--fork-session", "--output-format", "json", *claude_arguments]


def copy_transcript_into(transcript: Path, project_dir: Path) -> None:
    """Copy transcript into project_dir atomically, so a parallel fork never reads half a file; nothing to do if it is already there."""
    target = project_dir / transcript.name
    if target.resolve() == transcript.resolve():
        return
    project_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=project_dir, prefix=f".{transcript.stem}.", suffix=".copying", delete=False) as temporary:
        temporary_path = Path(temporary.name)
    try:
        shutil.copy2(transcript, temporary_path)
        os.replace(temporary_path, target)
    finally:
        temporary_path.unlink(missing_ok=True)


def run_git(command: list[str], run: Runner) -> None:
    try:
        done = run(command, capture_output=True, text=True, timeout=GIT_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise AgentSessionForkError(f"{' '.join(command)} failed to run: {error}") from error
    if done.returncode != 0:
        raise AgentSessionForkError(f"{' '.join(command)} exited {done.returncode}: {done.stderr.strip()[-300:]}")


def fork_agent_session(
    transcript: Path,
    prompt: str,
    label: str,
    paths: AgentSessionForkPaths,
    output: dict,
    *,
    claude_arguments: Sequence[str] = (),
    allow_docs: bool = False,
    keep: bool = False,
    timeout: float = DEFAULT_FORK_TIMEOUT_S,
    dry_run: bool = False,
    cwd: Path | None = None,
    run: Runner = subprocess.run,
    environment: Mapping[str, str] = os.environ,
) -> str:
    """Fork transcript's session in a throwaway worktree (or in cwd) and run prompt there; fill output and return its output_state."""
    source_session_id = transcript.stem
    worktree = cwd if cwd is not None else paths.forks_folder / label
    command = build_fork_claude_command(source_session_id, claude_arguments)
    commit = None if cwd is not None else find_source_commit(transcript, paths, run)
    output.update(
        source_transcript=str(transcript),
        source_session_id=source_session_id,
        source_context_tokens=measure_transcript_context_tokens(transcript),
        fork_worktree=str(worktree),
        fork_commit=commit,
        claude_command=command,
        docs_allowed=allow_docs,
    )
    throwaway = cwd is None
    if cwd is not None and not cwd.is_dir():
        raise AgentSessionForkError(f"--cwd {cwd} is not a folder")
    if dry_run:
        output["planned_actions"] = (
            ([f"add worktree {worktree} at {commit}"] if throwaway else [])
            + [
                f"copy {transcript.name} into {paths.project_dir(worktree)}",
                "run the claude command there with GitHub" + ("" if allow_docs else " and Google Docs") + " cut off",
            ]
            + ([f"remove worktree {worktree}"] if throwaway and not keep else [])
        )
        return "forked"
    if throwaway and worktree.exists():
        raise AgentSessionForkError(f"{worktree} already exists: pass another --label, or remove it with git -C ~/NN worktree remove --force {worktree}")
    if throwaway:
        run_git(["git", "-C", str(paths.repo), "worktree", "add", "--detach", str(worktree), commit], run)
    output["changed"] = True
    try:
        copy_transcript_into(transcript, paths.project_dir(worktree))
        with tempfile.TemporaryDirectory() as empty_folder:
            child_environment = build_fork_environment(environment, Path(empty_folder), allow_docs=allow_docs)
            try:
                done = run(command, input=prompt, capture_output=True, text=True, cwd=worktree, env=child_environment, timeout=timeout)
            except subprocess.TimeoutExpired as error:
                raise AgentSessionForkError(f"the fork ran past --timeout {timeout:g}s and was stopped; give a larger --timeout or a smaller task") from error
            except OSError as error:
                raise AgentSessionForkError(f"claude failed to run: {error}") from error
    finally:
        if throwaway and not keep:
            try:
                run_git(["git", "-C", str(paths.repo), "worktree", "remove", "--force", str(worktree)], run)
                output["fork_worktree_removed"] = True
            except AgentSessionForkError as error:  # a leftover worktree must not hide the fork's result
                output["fork_worktree_removed"] = False
                output["warnings"].append(f"{error}; remove the leftover with git -C ~/NN worktree remove --force {worktree}")
    try:
        result = json.loads(done.stdout)
    except json.JSONDecodeError:
        result = {}
    fork_session_id = result.get("session_id")
    output.update(
        fork_session_id=fork_session_id,
        fork_transcript=str(paths.project_dir(worktree) / f"{fork_session_id}.jsonl") if fork_session_id else None,
        result=result.get("result"),
        total_cost_usd=result.get("total_cost_usd"),
        fork_own_usage=None,
        duration_ms=result.get("duration_ms"),
        num_turns=result.get("num_turns"),
        usage=result.get("usage"),
        structured_output=result.get("structured_output"),
    )
    fork_transcript = paths.project_dir(worktree) / f"{fork_session_id}.jsonl" if fork_session_id else None
    if fork_transcript is not None:
        try:
            output["fork_own_usage"], warnings = measure_fork_own_usage(fork_transcript, transcript)
            output["warnings"].extend(warnings)
        except OSError as error:
            output["warnings"].append(f"could not read the fork transcript to measure its own cost: {error}")
    if done.returncode != 0 or result.get("is_error") or not fork_session_id:
        output["reasons"].append(f"claude exited {done.returncode}: {(done.stderr or done.stdout).strip()[-500:]}")
        return "fork_failed"
    return "forked"


class AgentSessionForkArgumentParser(argparse.ArgumentParser):
    """argparse, with its error line starting with the tool's name."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"{AGENT_SESSION_FORK_TOOL_NAME}: error: {message}\n")


def build_agent_session_fork_parser() -> argparse.ArgumentParser:
    parser = AgentSessionForkArgumentParser(
        prog=AGENT_SESSION_FORK_COMMAND,
        allow_abbrev=False,
        description=(
            "Exit 0 if the fork ran, 1 if claude reported an error, 2 if the fork could not be set up. Forks a warm agent "
            "session in a throwaway worktree and runs one prompt there, with GitHub (and, unless --allow-docs, Google Docs) cut off."
        ),
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--agent", metavar="NAME", help="fork NAME's newest session (from ~/NN-worktrees/NAME), but not one that claude -p started")
    source.add_argument("--transcript", type=Path, metavar="PATH", help="fork the session in this .jsonl transcript")
    parser.add_argument("--prompt", required=True, help="the prompt the fork runs; '-' reads it from stdin")
    parser.add_argument("--label", help="the throwaway worktree's folder name (default fork-SOURCE8-TIME)")
    parser.add_argument("--allow-docs", action="store_true", help="keep the Google Docs login; point the prompt at test copies, never master docs")
    parser.add_argument("--keep", action="store_true", help="keep the throwaway worktree after the run")
    parser.add_argument(
        "--cwd",
        type=Path,
        metavar="FOLDER",
        help="run the fork in this existing folder instead of a throwaway worktree (no git); only for forks that don't edit files",
    )
    parser.add_argument("--timeout", type=float, default=DEFAULT_FORK_TIMEOUT_S, help=f"seconds before the fork is stopped (default {DEFAULT_FORK_TIMEOUT_S})")
    parser.add_argument("--dry-run", action="store_true", help="report the source and the command; write nothing")
    parser.add_argument("claude_arguments", nargs=argparse.REMAINDER, help="after --: more arguments for claude, e.g. -- --model sonnet")
    return parser


def print_agent_session_fork_output(output: dict, summary: str | None = None) -> int:
    if summary is not None:
        print(f"{AGENT_SESSION_FORK_TOOL_NAME}: {' '.join(summary.split())}", file=sys.stderr)
    json.dump(output, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return AGENT_SESSION_FORK_EXIT_CODES.get(output["output_state"], 2)


def main(
    arguments: Sequence[str],
    paths: AgentSessionForkPaths | None = None,
    run: Runner = subprocess.run,
    stdin: Callable[[], str] = sys.stdin.read,
    now: Callable[[], datetime] = datetime.now,
) -> int:
    paths = paths or AgentSessionForkPaths()
    args = build_agent_session_fork_parser().parse_args(arguments)
    claude_arguments = args.claude_arguments[1:] if args.claude_arguments[:1] == ["--"] else args.claude_arguments
    output: dict = {"output_state": "error", "dry_run": args.dry_run, "changed": False, "reasons": [], "warnings": []}
    try:
        try:
            transcript = args.transcript if args.transcript else find_newest_agent_transcript(args.agent, paths)
            if not transcript.is_file():
                raise AgentSessionForkError(f"no transcript {transcript}")
            prompt = stdin() if args.prompt == "-" else args.prompt
            if not prompt.strip():
                raise AgentSessionForkError("the prompt is blank")
            label = args.label or f"fork-{transcript.stem[:8]}-{now():%Y%m%d-%H%M%S}-{os.getpid()}-{secrets.token_hex(2)}"
            state = fork_agent_session(
                transcript,
                prompt,
                label,
                paths,
                output,
                claude_arguments=claude_arguments,
                allow_docs=args.allow_docs,
                keep=args.keep,
                timeout=args.timeout,
                dry_run=args.dry_run,
                cwd=args.cwd.expanduser().resolve() if args.cwd else None,
                run=run,
            )
        except AgentSessionForkError as error:
            output["reasons"].append(str(error))
            return print_agent_session_fork_output(output, f"error: {error}")
        output["output_state"] = state
        return print_agent_session_fork_output(output, f"fork_failed: {output['reasons'][-1]}" if state == "fork_failed" else None)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        reason = f"unexpected {type(error).__name__}: {error}. Check {paths.forks_folder} for a worktree left behind (git -C ~/NN worktree list)."
        output.update(output_state="error", reasons=[*output["reasons"], reason])
        return print_agent_session_fork_output(output, f"error: {reason}")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
