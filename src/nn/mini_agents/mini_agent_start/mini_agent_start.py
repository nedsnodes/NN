"""Run one mini-agent job: a context pack built from a recipe, plus a task brief, in a headless claude.

Usage:
    uv run python -m nn.mini_agents.mini_agent_start RECIPE --brief-file BRIEF --answer-file ANSWER
        [--base-dir DIR] [--cwd DIR] [--model MODEL] [--detach]
        [--post-to DOC --post-account ACCOUNT [--post-from SENDER] [--post-to-handles HANDLES]] [--dry-run]

A recipe (NODE__mini_agent_recipe.json) is a JSON object with exactly these keys (tools, timeout_s and effort are optional):
    {"kind": "code-review", "model": "claude-sonnet-5-5", "files": ["AGENTS.md", "docs/naming-rules.md"],
     "tools": ["Read", "Grep", "Glob"], "timeout_s": 900, "effort": "high"}
Its files are relative paths inside --base-dir (default: the current folder), read in the listed order and joined
into the context pack, whose sha256 names it. Byte-identical packs let the provider's cache serve the pack cheaply
on every start after the first (NN Mini-Agent__hld). Without effort, how hard the model works is up to the claude version and login.

The pack becomes claude's system prompt (--system-prompt-file) and the brief goes on stdin. The mini-agent is
read-only and isolated: claude runs with --safe-mode and --restricted, so no CLAUDE.md, hooks, skills, plugins or
user, project and local settings load, and its file tools stay inside --cwd; only the recipe's read-only tools
(Read, Grep, Glob) exist, all pre-approved, so it never waits on a permission prompt; MCP servers and session
files are off, and GitHub tokens are removed from its environment. The brief should ask for a JSON object with an
output_state field as the answer.

The answer file holds one JSON object: output_state "answered" (the mini-agent's answer parsed as JSON with an
output_state), "unparsed_answer" (it finished, but its answer isn't such an object) or "error" (claude failed, timed
out, or an input was unusable), plus the pack's sha256, the model, cost, tokens and time. Whenever the mini-agent
finished, answered or unparsed, result holds its whole reply text, so prose written before the JSON block (such as a
cold reader's restatement) is kept. If the answer file can't be written, the run is an error and the answer stays in the stdout JSON.
--post-to also posts a one-line scratchpad entry, as the nn-gdocs account --post-account, naming the answer file,
so a caller that handed off in the meantime still hears about it.

--detach runs the same job in its own detached tmux session (mini-KIND-HHMMSS-RANDOM) and returns at once, so the
job survives the caller's session ending. --dry-run checks every input, builds the pack, and lists the planned
actions and the command, and writes and runs nothing.

Stdout is one JSON object. Exit 0 if answered (or, with --detach, started), 1 if the answer was unparsed, 2 on
any error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import NoReturn

from nn.prompt_file__shared import PromptFileError, read_prompt_file

MINI_AGENT_START_TOOL_NAME = "mini_agent_start"
MINI_AGENT_START_MODULE = "nn.mini_agents.mini_agent_start"
MINI_AGENT_START_EXIT_CODES = {"answered": 0, "started": 0, "unparsed_answer": 1, "error": 2}
MINI_AGENT_PACK_DIR = Path.home() / ".local" / "state" / "nn-agents" / "mini-agent-packs"
MINI_AGENT_DEFAULT_TIMEOUT_S = 900
MINI_AGENT_KIND_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]*")
MINI_AGENT_RECIPE_KEYS = frozenset({"kind", "model", "files", "tools", "timeout_s", "effort"})
MINI_AGENT_EFFORTS = ("low", "medium", "high", "xhigh", "max")  # claude --effort's levels
MINI_AGENT_TMUX_TIMEOUT_S = 30
# The pack's opening line, with {kind}; its master is in NN Agent Instructions. It is part of the pack's sha256.
MINI_AGENT_START_PROMPT_FILE = Path(__file__).with_name("mini_agent_start__prompt.md")
NN_GDOCS_DEFAULT_BIN = Path.home() / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"
MINI_AGENT_SCRUBBED_ENV_NAMES = frozenset({"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"})
# A mini-agent only reads (NN Mini-Agent__hld): claude's tools that run commands, write, or reach the web are refused.
CLAUDE_READ_ONLY_TOOL_NAMES = frozenset({"Read", "Grep", "Glob"})
# Never readable by a mini-agent, on top of --restricted keeping file tools in its cwd: credentials and keys (the merge
# gate's App keys among them). A reviewer reads attacker-controlled PR text and its answer is posted on GitHub.
# /proc is denied too: /proc/self/environ and /proc/PID/environ hold the environment, and in the merge gate that
# can include the reviewer's own claude login (CLAUDE_CODE_OAUTH_TOKEN). ~/.claude and ~/.claude.json hold a normal
# sign-in's tokens and the account's email address.
# /mnt and /media hold mounted disks, such as a backup with copies of all of these; /var/tmp holds others' temporary files.
# In Claude Code's rules ~/ is the home folder and // an absolute path (a single / is relative to the project).
MINI_AGENT_DENIED_PATHS = (
    "~/.config/**",
    "~/.ssh/**",
    "~/.claude/**",
    "~/.claude.json",
    "~/.local/share/**",
    "//root/**",
    "//etc/**",
    "//proc/**",
    "//mnt/**",
    "//media/**",
    "//var/tmp/**",
)

Runner = Callable[..., subprocess.CompletedProcess]


class MiniAgentStartError(ValueError):
    """An input (recipe, pack file, brief, folder) is unusable, or tmux failed; the message says which and what to do."""


@dataclass(frozen=True)
class MiniAgentRecipe:
    kind: str
    model: str
    files: tuple[str, ...]
    tools: tuple[str, ...]
    timeout_s: int
    effort: str | None = None  # None: whatever claude defaults to


@dataclass(frozen=True)
class MiniAgentContextPack:
    text: str
    sha256: str


def check_mini_agent_model(model: object) -> str | None:
    """Return why model can't be passed to claude --model, or None if it can."""
    if not isinstance(model, str) or not model.strip():
        return "model must be a non-empty string"
    if model.startswith("-") or model != model.strip():
        return f"model {model!r} must not start with '-' or have surrounding spaces"
    return None


def check_mini_agent_recipe_file_path(name: str) -> str | None:
    """Return why a recipe file path could reach outside --base-dir, or None if it is a plain relative path."""
    path = PurePosixPath(name)
    if path.is_absolute() or Path(name).is_absolute() or ".." in path.parts:
        return f"file {name!r} must be a relative path inside --base-dir, with no '..'"
    return None


def read_mini_agent_recipe(path: Path) -> MiniAgentRecipe:
    """Read and validate a NODE__mini_agent_recipe.json recipe."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise MiniAgentStartError(f"can't read recipe {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise MiniAgentStartError(f"recipe {path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise MiniAgentStartError(f"recipe {path} must be a JSON object")
    unknown_keys = sorted(set(data) - MINI_AGENT_RECIPE_KEYS)
    if unknown_keys:
        raise MiniAgentStartError(f"recipe {path}: unknown keys {unknown_keys}; the keys are {sorted(MINI_AGENT_RECIPE_KEYS)}")
    kind, model = data.get("kind"), data.get("model")
    if not isinstance(kind, str) or not MINI_AGENT_KIND_PATTERN.fullmatch(kind):
        raise MiniAgentStartError(f"recipe {path}: kind must be lowercase letters, digits and hyphens, got {kind!r}")
    model_problem = check_mini_agent_model(model)
    if model_problem:
        raise MiniAgentStartError(f"recipe {path}: {model_problem}")
    files, tools = data.get("files"), data.get("tools", [])
    if not isinstance(files, list) or not files or not all(isinstance(f, str) and f for f in files):
        raise MiniAgentStartError(f"recipe {path}: files must be a non-empty list of paths")
    for name in files:
        file_problem = check_mini_agent_recipe_file_path(name)
        if file_problem:
            raise MiniAgentStartError(f"recipe {path}: {file_problem}")
    if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
        raise MiniAgentStartError(f"recipe {path}: tools must be a list of claude tool names")
    refused = sorted(set(tools) - CLAUDE_READ_ONLY_TOOL_NAMES)
    if refused:
        raise MiniAgentStartError(
            f"recipe {path}: tools {refused} are refused, because a mini-agent only reads; use only {sorted(CLAUDE_READ_ONLY_TOOL_NAMES)}"
        )
    timeout_s = data.get("timeout_s", MINI_AGENT_DEFAULT_TIMEOUT_S)
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, int) or timeout_s <= 0:
        raise MiniAgentStartError(f"recipe {path}: timeout_s must be a positive integer")
    effort = data.get("effort")
    if effort is not None and effort not in MINI_AGENT_EFFORTS:
        raise MiniAgentStartError(f"recipe {path}: effort must be one of {list(MINI_AGENT_EFFORTS)}, got {effort!r}")
    return MiniAgentRecipe(kind=kind, model=model, files=tuple(files), tools=tuple(tools), timeout_s=timeout_s, effort=effort)


def build_mini_agent_context_pack(recipe: MiniAgentRecipe, base_dir: Path) -> MiniAgentContextPack:
    """Join the recipe's files, in order, into a byte-stable pack named by its sha256."""
    root = base_dir.resolve()
    parts = []
    for name in recipe.files:
        path = (root / name).resolve()
        if not path.is_relative_to(root):
            raise MiniAgentStartError(f"context-pack file {name} resolves to {path}, outside --base-dir {root}; a recipe may only read inside it")
        try:
            content = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise MiniAgentStartError(f"can't read context-pack file {path}: {exc}; check --base-dir (now {root})") from exc
        if not content.strip():
            raise MiniAgentStartError(f"context-pack file {path} is empty; fill it or remove it from the recipe")
        parts.append(f"===== FILE: {name} =====\n{content.rstrip()}\n")
    body = "\n".join(parts)
    try:
        header = read_prompt_file(MINI_AGENT_START_PROMPT_FILE, kind=recipe.kind) + "\n\n"
    except PromptFileError as exc:
        raise MiniAgentStartError(str(exc)) from exc
    text = header + body
    return MiniAgentContextPack(text=text, sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())


def build_mini_agent_env(environ: dict[str, str]) -> dict[str, str]:
    """The caller's environment minus GitHub tokens: a mini-agent reads; it never acts on GitHub as its caller."""
    return {k: v for k, v in environ.items() if k not in MINI_AGENT_SCRUBBED_ENV_NAMES}


def build_claude_command(recipe: MiniAgentRecipe, pack_file: Path) -> list[str]:
    """--safe-mode drops CLAUDE.md, hooks, skills and plugins; --restricted drops settings files and keeps file tools in the cwd."""
    cmd = ["claude", "-p", "--safe-mode", "--restricted", "--output-format", "json", "--model", recipe.model]
    cmd += ["--system-prompt-file", str(pack_file), "--tools", ",".join(recipe.tools)]
    cmd += ["--strict-mcp-config", "--no-session-persistence", "--permission-mode", "dontAsk"]
    if recipe.effort:
        cmd += ["--effort", recipe.effort]
    if recipe.tools:
        cmd += ["--allowedTools", ",".join(recipe.tools)]
        cmd += ["--disallowedTools", ",".join(f"{tool}({path})" for tool in recipe.tools for path in MINI_AGENT_DENIED_PATHS)]
    return cmd


def _write_mini_agent_file_atomically(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=f".{path.name}.", delete=False, encoding="utf-8") as tf:
        temp_path = Path(tf.name)
        try:
            tf.write(text)
        except BaseException:
            tf.close()
            temp_path.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp_path, path)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise


def parse_mini_agent_answer(result_text: str) -> dict | None:
    """Return the answer's JSON object with a non-blank output_state: from the last fenced block that has one, else the whole text."""
    fenced = re.findall(r"```(?:json)?[ \t]*\n(.*?)\n[ \t]*```", result_text, flags=re.DOTALL | re.IGNORECASE)
    for candidate in [*reversed(fenced), result_text]:
        try:
            value = json.loads(candidate.strip())
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and isinstance(value.get("output_state"), str) and value["output_state"].strip():
            return value
    return None


def run_mini_agent_job(
    recipe: MiniAgentRecipe,
    pack: MiniAgentContextPack,
    brief: str,
    *,
    cwd: Path,
    pack_dir: Path,
    runner: Runner = subprocess.run,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """Run claude once on the pack and brief; return the answer record (never raises for a claude failure)."""
    pack_file = pack_dir / f"{recipe.kind}__{pack.sha256}.txt"
    if not pack_file.exists():
        _write_mini_agent_file_atomically(pack_file, pack.text)
    record: dict = {"kind": recipe.kind, "model": recipe.model, "pack_sha256": pack.sha256, "pack_file": str(pack_file)}
    t0 = clock()
    try:
        proc = runner(
            build_claude_command(recipe, pack_file),
            input=brief,
            capture_output=True,
            text=True,
            timeout=recipe.timeout_s,
            cwd=str(cwd),
            check=False,
            env=build_mini_agent_env(dict(os.environ)),
        )
    except subprocess.TimeoutExpired:
        return {
            **record,
            "output_state": "error",
            "wall_s": round(clock() - t0, 1),
            "reasons": [f"claude timed out after {recipe.timeout_s}s; raise timeout_s in the recipe or shorten the brief"],
        }
    except OSError as exc:
        return {**record, "output_state": "error", "reasons": [f"could not start claude: {exc}; check that claude is on PATH"]}
    record["wall_s"] = round(clock() - t0, 1)
    stderr_tail = proc.stderr.strip().splitlines()[-1:] or ["(no stderr)"]
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {**record, "output_state": "error", "reasons": [f"claude exited {proc.returncode} without JSON output: {stderr_tail[0]}"]}
    if not isinstance(out, dict):
        return {
            **record,
            "output_state": "error",
            "reasons": [f"claude exited {proc.returncode} with JSON that is not an object ({type(out).__name__}): {stderr_tail[0]}"],
        }
    usage = out.get("usage") if isinstance(out.get("usage"), dict) else {}
    record.update(
        {
            "session_id": out.get("session_id"),
            "cost_usd": out.get("total_cost_usd"),
            "num_turns": out.get("num_turns"),
            "input_tokens": usage.get("input_tokens"),
            "cache_read_input_tokens": usage.get("cache_read_input_tokens"),
            "cache_creation_input_tokens": usage.get("cache_creation_input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "thinking_tokens": (usage.get("output_tokens_details") or {}).get("thinking_tokens"),
            "permission_denials": len(out.get("permission_denials") or []),
        }
    )
    result_text = out.get("result") if isinstance(out.get("result"), str) else ""
    if proc.returncode != 0 or out.get("is_error"):
        return {
            **record,
            "output_state": "error",
            "reasons": [f"claude reported an error (exit {proc.returncode}, subtype {out.get('subtype')!r}): {result_text[:300] or stderr_tail[0]}"],
        }
    answer = parse_mini_agent_answer(result_text)
    if answer is None:
        return {
            **record,
            "output_state": "unparsed_answer",
            "result": result_text,
            "reasons": ["the mini-agent's answer is not a JSON object with a non-blank output_state; read result, and tighten the brief's answer format"],
        }
    return {**record, "output_state": "answered", "answer": answer, "result": result_text}


def post_mini_agent_entry(
    record: dict,
    answer_file: Path,
    *,
    answer_written: bool,
    doc: str,
    account: str,
    sender: str,
    handles: str,
    nn_gdocs_bin: Path,
    runner: Runner,
) -> str | None:
    """Post a one-line scratchpad entry about the finished job; return a warning on failure."""
    if answer_written:
        text = f"mini-agent {record['kind']} finished: {record['output_state']}. Answer file: {answer_file}"
    else:
        text = (
            f"mini-agent {record['kind']} finished: {record['output_state']}, and its answer file {answer_file} could not be written; see the job's stdout JSON"
        )
    cmd = [str(nn_gdocs_bin), "--account", account, "entry-post", doc, "--from", sender, "--to", handles, text]
    file_note = f"the answer file {answer_file} is written" if answer_written else f"the answer file {answer_file} was not written either"
    try:
        proc = runner(cmd, capture_output=True, text=True, check=False, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"scratchpad post failed ({exc}); {file_note}"
    if proc.returncode != 0:
        return f"scratchpad post exited {proc.returncode}: {proc.stderr.strip()[:200]}; {file_note}"
    return None


def build_mini_agent_inner_argv(args: argparse.Namespace) -> list[str]:
    """The same job's argv for the detached run, rebuilt from the parsed args: absolute paths, no --detach or --dry-run."""
    argv = [
        str(args.recipe.resolve()),
        f"--brief-file={args.brief_file.resolve()}",
        f"--answer-file={args.answer_file.resolve()}",
        f"--base-dir={args.base_dir.resolve()}",
        f"--cwd={args.cwd.resolve()}",
    ]
    for flag, value in (
        ("--model", args.model),
        ("--post-to", args.post_to),
        ("--post-account", args.post_account),
        ("--post-from", args.post_from),
        ("--post-to-handles", args.post_to_handles),
    ):
        if value is not None:
            argv.append(f"{flag}={value}")
    return argv


def build_mini_agent_tmux_command(args: argparse.Namespace, session: str, python: str) -> list[str]:
    """tmux runs the argv tokens directly, with no shell in between."""
    return [
        "tmux",
        "new-session",
        "-d",
        "-s",
        session,
        "-c",
        str(args.cwd.resolve()),
        python,
        "-m",
        MINI_AGENT_START_MODULE,
        *build_mini_agent_inner_argv(args),
    ]


class MiniAgentStartArgumentParser(argparse.ArgumentParser):
    """argparse, with its error line starting with the tool's name."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"{MINI_AGENT_START_TOOL_NAME}: error: {message}\n")


def build_mini_agent_start_parser() -> argparse.ArgumentParser:
    p = MiniAgentStartArgumentParser(
        prog=MINI_AGENT_START_TOOL_NAME,
        description="Exit 0 if the mini-agent answered (with --detach: if its job started), 1 if its answer was unparsed, 2 on error. "
        "Runs one read-only mini-agent job (context pack + task brief) in an isolated headless claude.",
        allow_abbrev=False,
    )
    p.add_argument("recipe", type=Path, help="NODE__mini_agent_recipe.json recipe")
    p.add_argument("--brief-file", type=Path, required=True, help="the task brief (stdin for claude)")
    p.add_argument("--answer-file", type=Path, required=True, help="where to write the answer record (JSON)")
    p.add_argument("--base-dir", type=Path, default=Path.cwd(), help="folder the recipe's files are inside (default: current folder)")
    p.add_argument("--cwd", type=Path, default=Path.cwd(), help="folder claude runs in; its file tools can't read outside it (default: current folder)")
    p.add_argument("--model", help="override the recipe's default model")
    p.add_argument("--detach", action="store_true", help="run in a detached tmux session and return at once")
    p.add_argument("--post-to", help="scratchpad doc ID to post a finished-entry to (needs --post-account)")
    p.add_argument("--post-account", help="nn-gdocs account to post as: your own agent account (agy, claude or codex)")
    p.add_argument(
        "--post-from",
        default="mini-agent",
        help="sender handle for --post-to (default mini-agent; watchers skip entries a recipient sent to itself, so never the caller's own handle)",
    )
    p.add_argument("--post-to-handles", default="nn-leader", help="recipient handles for --post-to (default nn-leader)")
    p.add_argument("--dry-run", action="store_true", help="check the inputs, build the pack and list the planned actions; write and run nothing")
    return p


def print_mini_agent_start_stderr(message: str) -> None:
    """One stderr line, starting with the tool's name, whatever newlines the message held."""
    print(f"{MINI_AGENT_START_TOOL_NAME}: {' '.join(message.split())}", file=sys.stderr)


def run_mini_agent_start_cli(
    argv: Sequence[str] | None = None,
    *,
    runner: Runner = subprocess.run,
    pack_dir: Path = MINI_AGENT_PACK_DIR,
    nn_gdocs_bin: Path = NN_GDOCS_DEFAULT_BIN,
    now: Callable[[], datetime] = datetime.now,
    nonce: Callable[[], str] = lambda: secrets.token_hex(3),
) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_mini_agent_start_parser()
    args = parser.parse_args(argv)
    if args.post_to and not args.post_account:
        parser.error("--post-to needs --post-account ACCOUNT, your own nn-gdocs agent account (agy, claude or codex)")
    if args.model is not None and check_mini_agent_model(args.model):
        parser.error(f"--model: {check_mini_agent_model(args.model)}")
    try:
        result = _run(args, runner=runner, pack_dir=pack_dir, now=now, nonce=nonce)
    except MiniAgentStartError as exc:
        result = {"output_state": "error", "reasons": [str(exc)]}
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"unexpected {type(exc).__name__}: {exc}"]}
    if not args.detach and not args.dry_run:
        _report_finished_job(args, result, runner=runner, nn_gdocs_bin=nn_gdocs_bin)
    if result["output_state"] in ("error", "unparsed_answer"):
        print_mini_agent_start_stderr(f"{result['output_state']}: {result['reasons'][0]}")
    for warning in result.get("warnings", []):
        print_mini_agent_start_stderr(f"warning: {warning}")
    print(json.dumps(result))
    return MINI_AGENT_START_EXIT_CODES[result["output_state"]]


def _report_finished_job(args: argparse.Namespace, result: dict, *, runner: Runner, nn_gdocs_bin: Path) -> None:
    """Whatever the outcome, write the answer file and (with --post-to) post a scratchpad entry, so a caller that handed off still hears."""
    answer_file = args.answer_file.resolve()
    try:
        _write_mini_agent_file_atomically(answer_file, json.dumps(result, indent=2) + "\n")
        result["answer_file"] = str(answer_file)
        answer_written = True
    except OSError as exc:
        answer_written = False
        if result["output_state"] != "error":
            result["job_output_state"] = result["output_state"]
            result["output_state"] = "error"
        result["reasons"] = [
            (
                f"could not write answer file {answer_file}: {exc}; the job's answer is only in this JSON, so save it from here, "
                "and make the folder writable (or pick another --answer-file) before the next run"
            ),
            *result.get("reasons", []),
        ]
    if args.post_to:
        record = {"kind": result.get("kind", "unknown"), **result}
        warning = post_mini_agent_entry(
            record,
            answer_file,
            answer_written=answer_written,
            doc=args.post_to,
            account=args.post_account,
            sender=args.post_from,
            handles=args.post_to_handles,
            nn_gdocs_bin=nn_gdocs_bin,
            runner=runner,
        )
        if warning:
            result.setdefault("warnings", []).append(warning)


def _run(args: argparse.Namespace, *, runner: Runner, pack_dir: Path, now: Callable[[], datetime], nonce: Callable[[], str]) -> dict:
    if not args.cwd.is_dir():
        raise MiniAgentStartError(f"--cwd {args.cwd} is not a folder; pass the folder claude should run in")
    recipe = read_mini_agent_recipe(args.recipe)
    if args.model:
        recipe = replace(recipe, model=args.model)
    pack = build_mini_agent_context_pack(recipe, args.base_dir)
    try:
        brief = args.brief_file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise MiniAgentStartError(f"can't read brief {args.brief_file}: {exc}") from exc
    if not brief.strip():
        raise MiniAgentStartError(f"brief {args.brief_file} is empty")
    answer_file = args.answer_file.resolve()
    pack_file = pack_dir / f"{recipe.kind}__{pack.sha256}.txt"
    if args.detach:
        session = f"mini-{recipe.kind}-{now().strftime('%H%M%S')}-{nonce()}"
        cmd = build_mini_agent_tmux_command(args, session, sys.executable)
        if args.dry_run:
            return {
                "output_state": "started",
                "dry_run": True,
                "changed": True,
                "planned_actions": [f"start tmux session {session}, which runs this job without --detach and writes {answer_file}"],
                "tmux_session": session,
                "command": cmd,
                "pack_sha256": pack.sha256,
            }
        try:
            proc = runner(cmd, capture_output=True, text=True, check=False, timeout=MINI_AGENT_TMUX_TIMEOUT_S)
        except OSError as exc:
            raise MiniAgentStartError(
                f"could not run tmux ({exc}), so no job started; install tmux (brew install tmux) or run this again without --detach"
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise MiniAgentStartError(
                f"tmux new-session did not return within {MINI_AGENT_TMUX_TIMEOUT_S}s; check whether the job started "
                f"(tmux has-session -t ={session}) before running this again"
            ) from exc
        if proc.returncode != 0:
            raise MiniAgentStartError(f"tmux new-session failed, so no job started: {proc.stderr.strip()}; run this again, or without --detach")
        return {
            "output_state": "started",
            "changed": True,
            "tmux_session": session,
            "answer_file": str(answer_file),
            "pack_sha256": pack.sha256,
            "watch": f"tmux attach -t {session}",
        }
    if args.dry_run:
        planned = [
            f"write the context pack {pack_file}" if not pack_file.exists() else f"reuse the context pack {pack_file}",
            f"run claude ({recipe.model}) in {args.cwd.resolve()} with the brief on stdin",
            f"write the answer file {answer_file}",
        ]
        if args.post_to:
            planned.append(f"post a scratchpad entry to {args.post_to} as {args.post_account}")
        return {
            "output_state": "answered",
            "dry_run": True,
            "changed": True,
            "planned_actions": planned,
            "pack_sha256": pack.sha256,
            "pack_chars": len(pack.text),
            "command": build_claude_command(recipe, pack_file),
        }
    return run_mini_agent_job(recipe, pack, brief, cwd=args.cwd.resolve(), pack_dir=pack_dir, runner=runner)


if __name__ == "__main__":
    print(f"{MINI_AGENT_START_TOOL_NAME}: run it as: uv run python -m {MINI_AGENT_START_MODULE}", file=sys.stderr)
    sys.exit(2)
