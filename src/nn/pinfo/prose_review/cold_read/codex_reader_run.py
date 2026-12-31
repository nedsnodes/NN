"""Run one reader on a GPT model, in a headless codex. run_cold_read and glossary_definition_check call it; it is no command.

run_codex_reader takes what run_mini_agent_job takes for a Claude model, and returns a record with the same fields. The
context pack and the brief go to codex as one message. codex gets no tools, no web search, no settings of the user and no
GitHub tokens, and starts in an empty folder. Its CODEX_HOME is a temporary folder that holds only a copy of the login,
because codex reads the AGENTS.md of its home whatever its options say. A login that codex refreshed is saved back. A reader that used a tool all the same has failed, because it may have read
more than the document. codex runs on a flat-rate plan, so cost_usd is what its tokens would cost at list prices.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_run_log__common import log_mini_agent_run
from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentContextPack, MiniAgentSetup, build_mini_agent_env, parse_mini_agent_answer
from nn.design_to_main.code_review.pull_request_review.pull_request_review import (
    find_codex_auth_file,
    parse_codex_usage,
    run_reviewer,
    save_refreshed_codex_login,
)

CODEX_MODEL_START = "gpt-"
_FAST_MODES_OFF = ("fast_mode", "ultrafast_mode")  # they would use up codex's weekly limit faster
_TOOLS_OFF = (
    "shell_tool",
    "apps",
    "plugins",
    "browser_use",
    "browser_use_external",
    "computer_use",
    "image_generation",
    "multi_agent",
    "view_image",
    "code_mode_host",
    "remote_plugin",
)
# OpenAI over plain HTTP. Over its default, a WebSocket, codex got no event before the whole answer was done (0.180.0), and it drops a connection
# that is silent for 300 seconds and starts the read over, so a read that takes longer never ended.
_OVER_HTTP = (
    "-c",
    'model_providers.openai_over_http={name="OpenAI",requires_openai_auth=true,supports_websockets=false}',
    "-c",
    'model_provider="openai_over_http"',
)
_ITEMS_WITHOUT_TOOLS = frozenset({"agent_message", "reasoning", "error"})
# $ per 1M tokens: input, input from the cache, input written to the cache, output.
_PRICES = {"gpt-6.2-sol": (2, 0.1, 2.5, 10), "gpt-6.3-astra": (8, 0.4, 10, 40)}

ProcessRunner = Callable[[list[str], str, dict[str, str], Path, float], tuple[int | None, str, str]]


def build_codex_command(setup: MiniAgentSetup, answer_file: Path) -> list[str]:
    command = ["codex", "exec", "--json", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--ignore-rules", "-s", "read-only"]
    command += ["-m", setup.model, "-c", 'web_search="disabled"', *_OVER_HTTP]
    for feature in (*_TOOLS_OFF, *_FAST_MODES_OFF):
        command += ["--disable", feature]
    if setup.effort:
        command += ["-c", f'model_reasoning_effort="{setup.effort}"']
    return [*command, "-o", str(answer_file), "-"]


def price_codex_usage(model: str, usage: dict[str, int] | None) -> float | None:
    """The list price of a run's tokens; None if they or the model's prices are unknown."""
    if usage is None or model not in _PRICES:
        return None
    price_input, price_cached, price_written, price_output = _PRICES[model]
    cached, written = usage.get("cached_input_tokens", 0), usage.get("cache_write_input_tokens", 0)  # both are counted in input_tokens too
    fresh = usage.get("input_tokens", 0) - cached - written
    return round((fresh * price_input + cached * price_cached + written * price_written + usage.get("output_tokens", 0) * price_output) / 1e6, 6)


def count_codex_tokens(usage: dict[str, int] | None) -> dict[str, int]:
    """The token counts under the names that run_mini_agent_job gives them; nothing if they are unknown."""
    if usage is None:
        return {}
    cached, written = usage.get("cached_input_tokens", 0), usage.get("cache_write_input_tokens", 0)
    return {
        "input_tokens": usage.get("input_tokens", 0) - cached - written,
        "cache_read_input_tokens": cached,
        "cache_creation_input_tokens": written,
        "output_tokens": usage.get("output_tokens", 0),
    }


def list_tools_used(stdout: str) -> list[str]:
    """The kinds of items in codex's output that aren't its answer, its reasoning or an error."""
    kinds = set()
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type") == "item.completed" and isinstance(event.get("item"), dict):
            kinds.add(str(event["item"].get("type")))
    return sorted(kinds - _ITEMS_WITHOUT_TOOLS)


def find_codex_error(stdout: str, stderr: str) -> str:
    """Why codex failed: the last error in its output, else the last line of stderr."""
    message = ""
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type") in ("error", "turn.failed"):
            error = event.get("error")
            message = str(error.get("message") if isinstance(error, dict) else event.get("message") or message)
    return (message or (stderr.strip().splitlines() or ["(no stderr)"])[-1])[:300]


@log_mini_agent_run("codex")
def run_codex_reader(
    setup: MiniAgentSetup,
    pack: MiniAgentContextPack,
    brief: str,
    *,
    cwd: Path,
    process_runner: ProcessRunner = run_reviewer,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """Run codex once on the pack and the brief; return the answer record (never raises for a codex failure)."""
    record: dict = {"kind": setup.kind, "model": setup.model, "pack_sha256": pack.sha256}
    started = clock()

    def fail(reason: str, **fields: object) -> dict:
        return {**record, "output_state": "error", "wall_s": round(clock() - started, 1), "reasons": [reason], **fields}

    with tempfile.TemporaryDirectory(prefix="nn_codex_reader_") as folder:
        answer_file, codex_home, auth_file = Path(folder) / "answer.txt", Path(folder) / "codex_home", find_codex_auth_file(dict(os.environ))
        try:
            codex_home.mkdir(mode=0o700)
            shutil.copy2(auth_file, codex_home / "auth.json")
            login = (codex_home / "auth.json").read_bytes()
        except OSError as error:
            return fail(f"codex isn't signed in: {error}")
        env = {**build_mini_agent_env(dict(os.environ)), "CODEX_HOME": str(codex_home)}
        try:
            code, stdout, stderr = process_runner(build_codex_command(setup, answer_file), f"{pack.text}\n\n{brief}", env, cwd, setup.timeout_s)
        except OSError as error:
            return fail(f"could not start codex: {error}; check that codex is on PATH")
        finally:
            save_refreshed_codex_login(login, codex_home / "auth.json", auth_file)
        reply = answer_file.read_text(encoding="utf-8") if answer_file.exists() else ""
    usage = parse_codex_usage(stdout)
    record |= {"cost_usd": price_codex_usage(setup.model, usage), **count_codex_tokens(usage)}
    if code is None:
        return fail(f"codex timed out after {setup.timeout_s}s")
    if code != 0 or not reply.strip():
        return fail(f"codex gave no answer (exit {code}): {find_codex_error(stdout, stderr)}")
    if tools := list_tools_used(stdout):
        return fail(f"codex used tools, which a cold reader must not: {', '.join(tools)}", result=reply)
    record["wall_s"] = round(clock() - started, 1)
    answer = parse_mini_agent_answer(reply)
    if answer is None:
        return {**record, "output_state": "unparsed_answer", "result": reply, "reasons": ["the answer is not a JSON object with a non-blank output_state"]}
    return {**record, "output_state": "answered", "answer": answer, "result": reply}


if __name__ == "__main__":
    print("codex_reader_run: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
