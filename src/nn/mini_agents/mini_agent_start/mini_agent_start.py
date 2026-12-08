"""Run one mini-agent job: a context pack built from a recipe, plus a task brief, in a headless claude.

Usage:
    uv run python -m nn.mini_agents.mini_agent_start RECIPE --brief-file BRIEF --answer-file ANSWER
        [--base-dir DIR] [--cwd DIR] [--detach] [--post-to DOC --post-from SENDER --post-to-handles HANDLES] [--dry-run]

A recipe (NODE__mini_agent_recipe.json) is a JSON object:
    {"kind": "code-review", "model": "claude-sonnet-5-5", "files": ["AGENTS.md", "docs/naming-rules.md"],
     "tools": ["Read", "Grep", "Glob"], "timeout_s": 900}
Its files are read relative to --base-dir (default: the current folder), in the listed order, and joined into
the context pack, whose sha256 names it. Byte-identical packs let the provider's cache serve the pack cheaply on
every start after the first (NN Mini-Agent__hld).

The pack becomes claude's system prompt (--system-prompt-file) and the brief goes on stdin. Only the recipe's
tools are available, all pre-approved, so the mini-agent never waits on a permission prompt; MCP servers and
session files are off. The brief should ask for a JSON object with an output_state field as the answer.

The answer file holds one JSON object: output_state "answered" (the mini-agent's answer parsed as JSON with an
output_state), "unparsed_answer" (it finished, but its answer isn't such an object; the raw text is kept) or
"error" (claude failed, timed out, or an input was unusable), plus the pack's sha256, the model, cost, tokens
and time. --post-to also posts a one-line scratchpad entry naming the answer file, so a caller that handed off
in the meantime still hears about it.

--detach runs the same job in its own detached tmux session (mini-KIND-TIME) and returns at once, so the job
survives the caller's session ending. --dry-run builds the pack and prints the claude command, and writes nothing.

Stdout is one JSON object. Exit 0 if answered (or, with --detach, started), 1 if the answer was unparsed, 2 on
any error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

MINI_AGENT_START_TOOL_NAME = "mini_agent_start"
MINI_AGENT_START_MODULE = "nn.mini_agents.mini_agent_start"
MINI_AGENT_START_EXIT_CODES = {"answered": 0, "started": 0, "unparsed_answer": 1, "error": 2}
MINI_AGENT_PACK_DIR = Path.home() / ".local" / "state" / "nn-agents" / "mini-agent-packs"
MINI_AGENT_DEFAULT_TIMEOUT_S = 900
MINI_AGENT_KIND_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]*")
NN_GDOCS_DEFAULT_BIN = Path.home() / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"
MINI_AGENT_SCRUBBED_ENV_NAMES = frozenset({"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"})
CLAUDE_BUILTIN_TOOL_NAMES = frozenset({"Read", "Grep", "Glob", "Bash", "Edit", "Write", "WebFetch", "WebSearch", "NotebookEdit"})

Runner = Callable[..., subprocess.CompletedProcess]


class MiniAgentRecipeError(ValueError):
    """The recipe or one of its files can't be used."""


@dataclass(frozen=True)
class MiniAgentRecipe:
    kind: str
    model: str
    files: tuple[str, ...]
    tools: tuple[str, ...]
    timeout_s: int


@dataclass(frozen=True)
class MiniAgentContextPack:
    text: str
    sha256: str


def read_mini_agent_recipe(path: Path) -> MiniAgentRecipe:
    """Read and validate a NODE__mini_agent_recipe.json recipe."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise MiniAgentRecipeError(f"can't read recipe {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise MiniAgentRecipeError(f"recipe {path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise MiniAgentRecipeError(f"recipe {path} must be a JSON object")
    kind, model = data.get("kind"), data.get("model")
    if not isinstance(kind, str) or not MINI_AGENT_KIND_PATTERN.fullmatch(kind):
        raise MiniAgentRecipeError(f"recipe {path}: kind must be lowercase letters, digits and hyphens, got {kind!r}")
    if not isinstance(model, str) or not model:
        raise MiniAgentRecipeError(f"recipe {path}: model must be a non-empty string")
    files, tools = data.get("files"), data.get("tools", [])
    if not isinstance(files, list) or not files or not all(isinstance(f, str) and f for f in files):
        raise MiniAgentRecipeError(f"recipe {path}: files must be a non-empty list of paths")
    if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
        raise MiniAgentRecipeError(f"recipe {path}: tools must be a list of claude tool names")
    unknown = sorted(set(tools) - CLAUDE_BUILTIN_TOOL_NAMES)
    if unknown:
        raise MiniAgentRecipeError(f"recipe {path}: unknown tools {unknown}; use claude's built-in names {sorted(CLAUDE_BUILTIN_TOOL_NAMES)}")
    timeout_s = data.get("timeout_s", MINI_AGENT_DEFAULT_TIMEOUT_S)
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, int) or timeout_s <= 0:
        raise MiniAgentRecipeError(f"recipe {path}: timeout_s must be a positive integer")
    return MiniAgentRecipe(kind=kind, model=model, files=tuple(files), tools=tuple(tools), timeout_s=timeout_s)


def build_mini_agent_context_pack(recipe: MiniAgentRecipe, base_dir: Path) -> MiniAgentContextPack:
    """Join the recipe's files, in order, into a byte-stable pack named by its sha256."""
    parts = []
    for name in recipe.files:
        path = base_dir / name
        try:
            content = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise MiniAgentRecipeError(f"can't read context-pack file {path}: {exc}; check --base-dir (now {base_dir})") from exc
        parts.append(f"===== FILE: {name} =====\n{content.rstrip()}\n")
    body = "\n".join(parts)
    header = f"You are a mini-agent of kind {recipe.kind}. The files below are your standing context; your task brief follows as the user message.\n\n"
    text = header + body
    return MiniAgentContextPack(text=text, sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())


def build_mini_agent_env(environ: dict[str, str]) -> dict[str, str]:
    """The caller's environment minus GitHub tokens: a mini-agent reads; it never acts on GitHub as its caller."""
    return {k: v for k, v in environ.items() if k not in MINI_AGENT_SCRUBBED_ENV_NAMES}


def build_claude_command(recipe: MiniAgentRecipe, pack_file: Path) -> list[str]:
    tools = ",".join(recipe.tools)
    cmd = ["claude", "-p", "--output-format", "json", "--model", recipe.model, "--system-prompt-file", str(pack_file)]
    cmd += ["--tools", tools, "--strict-mcp-config", "--exclude-dynamic-system-prompt-sections", "--no-session-persistence"]
    if recipe.tools:
        cmd += ["--allowedTools", *recipe.tools, "--permission-mode", "dontAsk"]
    return cmd


def write_file_atomically(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=f".{path.name}.", delete=False, encoding="utf-8") as tf:
        tf.write(text)
    os.replace(tf.name, path)


def parse_mini_agent_answer(result_text: str) -> dict | None:
    """Return the answer's JSON object with an output_state, from the whole text or its last fenced json block."""
    candidates = [result_text.strip()]
    fenced = re.findall(r"```(?:json)?\s*\n(.*?)\n```", result_text, flags=re.DOTALL)
    if fenced:
        candidates.append(fenced[-1].strip())
    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and isinstance(value.get("output_state"), str):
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
        write_file_atomically(pack_file, pack.text)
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
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError:
        stderr_tail = proc.stderr.strip().splitlines()[-1:] or ["(no stderr)"]
        return {**record, "output_state": "error", "reasons": [f"claude exited {proc.returncode} without JSON output: {stderr_tail[0]}"]}
    usage = out.get("usage") or {}
    record.update(
        {
            "session_id": out.get("session_id"),
            "cost_usd": out.get("total_cost_usd"),
            "num_turns": out.get("num_turns"),
            "input_tokens": usage.get("input_tokens"),
            "cache_read_input_tokens": usage.get("cache_read_input_tokens"),
            "cache_creation_input_tokens": usage.get("cache_creation_input_tokens"),
            "output_tokens": usage.get("output_tokens"),
        }
    )
    result_text = out.get("result") or ""
    if proc.returncode != 0 or out.get("is_error"):
        return {
            **record,
            "output_state": "error",
            "reasons": [f"claude reported an error (exit {proc.returncode}, subtype {out.get('subtype')!r}): {result_text[:300]}"],
        }
    answer = parse_mini_agent_answer(result_text)
    if answer is None:
        return {
            **record,
            "output_state": "unparsed_answer",
            "result": result_text,
            "reasons": ["the mini-agent's answer is not a JSON object with an output_state; read result, and tighten the brief's answer format"],
        }
    return {**record, "output_state": "answered", "answer": answer}


def post_mini_agent_entry(record: dict, answer_file: Path, *, doc: str, sender: str, handles: str, nn_gdocs_bin: Path, runner: Runner) -> str | None:
    """Post a one-line scratchpad entry about the finished job; return a warning on failure."""
    text = f"mini-agent {record['kind']} finished: {record['output_state']}. Answer file: {answer_file}"
    cmd = [str(nn_gdocs_bin), "--account", "claude", "entry-post", doc, "--from", sender, "--to", handles, text]
    try:
        proc = runner(cmd, capture_output=True, text=True, check=False, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"scratchpad post failed ({exc}); the answer file is still written"
    if proc.returncode != 0:
        return f"scratchpad post exited {proc.returncode}: {proc.stderr.strip()[:200]}; the answer file is still written"
    return None


def build_detached_command(argv: Sequence[str], session: str, python: str) -> list[str]:
    inner = [python, "-m", MINI_AGENT_START_MODULE, *[a for a in argv if a != "--detach"]]
    return ["tmux", "new-session", "-d", "-s", session, "-c", os.getcwd(), shlex.join(inner)]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=MINI_AGENT_START_TOOL_NAME,
        description="Run one mini-agent job (context pack + task brief) in headless claude. Exit 0 if answered or started, 1 if the answer was unparsed, 2 on error.",
    )
    p.add_argument("recipe", type=Path, help="NODE__mini_agent_recipe.json recipe")
    p.add_argument("--brief-file", type=Path, required=True, help="the task brief (stdin for claude)")
    p.add_argument("--answer-file", type=Path, required=True, help="where to write the answer record (JSON)")
    p.add_argument("--base-dir", type=Path, default=Path.cwd(), help="folder the recipe's files are relative to (default: current folder)")
    p.add_argument("--cwd", type=Path, default=Path.cwd(), help="folder claude runs in (default: current folder)")
    p.add_argument("--model", help="override the recipe's default model")
    p.add_argument("--detach", action="store_true", help="run in a detached tmux session and return at once")
    p.add_argument("--post-to", help="scratchpad doc ID to post a finished-entry to")
    p.add_argument(
        "--post-from",
        default="mini-agent",
        help="sender handle for --post-to (default mini-agent; watchers skip entries a recipient sent to itself, so never the caller's own handle)",
    )
    p.add_argument("--post-to-handles", default="nn-leader", help="recipient handles for --post-to (default nn-leader)")
    p.add_argument("--dry-run", action="store_true", help="build the pack and print the command; write and run nothing")
    return p


def run_mini_agent_start_cli(
    argv: Sequence[str] | None = None,
    *,
    runner: Runner = subprocess.run,
    pack_dir: Path = MINI_AGENT_PACK_DIR,
    nn_gdocs_bin: Path = NN_GDOCS_DEFAULT_BIN,
    now: Callable[[], datetime] = datetime.now,
) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(argv)
    try:
        result = _run(args, argv, runner=runner, pack_dir=pack_dir, nn_gdocs_bin=nn_gdocs_bin, now=now)
    except MiniAgentRecipeError as exc:
        result = {"output_state": "error", "reasons": [str(exc)]}
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"unexpected {type(exc).__name__}: {exc}"]}
    if not args.detach and not args.dry_run:
        _report_finished_job(args, result, runner=runner, nn_gdocs_bin=nn_gdocs_bin)
    if result["output_state"] == "error":
        print(f"{MINI_AGENT_START_TOOL_NAME}: {result['reasons'][0]}", file=sys.stderr)
    print(json.dumps(result))
    return MINI_AGENT_START_EXIT_CODES[result["output_state"]]


def _report_finished_job(args: argparse.Namespace, result: dict, *, runner: Runner, nn_gdocs_bin: Path) -> None:
    """Whatever the outcome, leave an answer file and (with --post-to) a scratchpad entry, so a caller that handed off still hears."""
    answer_file = args.answer_file.resolve()
    if "answer_file" not in result:
        try:
            write_file_atomically(answer_file, json.dumps(result, indent=2) + "\n")
            result["answer_file"] = str(answer_file)
        except OSError as exc:
            result.setdefault("warnings", []).append(f"could not write answer file {answer_file}: {exc}")
    if args.post_to:
        record = {"kind": result.get("kind", "unknown"), **result}
        warning = post_mini_agent_entry(
            record, answer_file, doc=args.post_to, sender=args.post_from, handles=args.post_to_handles, nn_gdocs_bin=nn_gdocs_bin, runner=runner
        )
        if warning:
            result.setdefault("warnings", []).append(warning)


def _run(args: argparse.Namespace, argv: list[str], *, runner: Runner, pack_dir: Path, nn_gdocs_bin: Path, now: Callable[[], datetime]) -> dict:
    recipe = read_mini_agent_recipe(args.recipe)
    if args.model:
        recipe = replace(recipe, model=args.model)
    pack = build_mini_agent_context_pack(recipe, args.base_dir.resolve())
    try:
        brief = args.brief_file.read_text(encoding="utf-8")
    except OSError as exc:
        raise MiniAgentRecipeError(f"can't read brief {args.brief_file}: {exc}") from exc
    if not brief.strip():
        raise MiniAgentRecipeError(f"brief {args.brief_file} is empty")
    answer_file = args.answer_file.resolve()
    if args.detach:
        session = f"mini-{recipe.kind}-{now().strftime('%H%M%S')}"
        abs_argv = _absolutize_paths(argv, args)
        cmd = build_detached_command(abs_argv, session, sys.executable)
        if args.dry_run:
            return {"output_state": "started", "dry_run": True, "changed": True, "tmux_session": session, "command": cmd, "pack_sha256": pack.sha256}
        proc = runner(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise MiniAgentRecipeError(f"tmux new-session failed: {proc.stderr.strip()}")
        return {
            "output_state": "started",
            "tmux_session": session,
            "answer_file": str(answer_file),
            "pack_sha256": pack.sha256,
            "watch": f"tmux attach -t {session}",
        }
    if args.dry_run:
        cmd = build_claude_command(recipe, pack_dir / f"{recipe.kind}__{pack.sha256}.txt")
        return {"output_state": "answered", "dry_run": True, "changed": True, "pack_sha256": pack.sha256, "pack_chars": len(pack.text), "command": cmd}
    record = run_mini_agent_job(recipe, pack, brief, cwd=args.cwd.resolve(), pack_dir=pack_dir, runner=runner)
    write_file_atomically(answer_file, json.dumps(record, indent=2) + "\n")
    record["answer_file"] = str(answer_file)
    return record


def _absolutize_paths(argv: list[str], args: argparse.Namespace) -> list[str]:
    """Pin relative paths and the folders, so the tmux run sees the same files."""
    out = [a for a in argv if a not in {str(args.recipe)}]
    for flag in ("--brief-file", "--answer-file", "--base-dir", "--cwd"):
        out = _drop_option(out, flag)
    return [
        str(args.recipe.resolve()),
        *out,
        "--brief-file",
        str(args.brief_file.resolve()),
        "--answer-file",
        str(args.answer_file.resolve()),
        "--base-dir",
        str(args.base_dir.resolve()),
        "--cwd",
        str(args.cwd.resolve()),
    ]


def _drop_option(argv: list[str], flag: str) -> list[str]:
    out, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a == flag:
            skip = True
            continue
        if a.startswith(flag + "="):
            continue
        out.append(a)
    return out


if __name__ == "__main__":
    print(f"{MINI_AGENT_START_TOOL_NAME}: run it as: uv run python -m {MINI_AGENT_START_MODULE}", file=sys.stderr)
    sys.exit(2)
