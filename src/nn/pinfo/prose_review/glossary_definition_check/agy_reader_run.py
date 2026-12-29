"""Run one reader on a Gemini model, in a headless agy. glossary_definition_check calls it; it is no command.

run_agy_reader takes what run_codex_reader takes, and returns a record with the same fields. The context pack becomes
agy's system prompt. The brief goes into a file in the reader's folder, because agy drops what is past about 191,000
bytes of one message. agy can read that folder, and can't write, run commands or use the internet. Its home folder is a
temporary one that holds only a copy of the sign-in and the agent file, so it finds no instructions, settings or MCP
servers there. A sign-in that agy refreshed is saved back. Start it in a folder outside every Git checkout, or it reads that checkout's AGENTS.md.
agy runs on a flat-rate plan, so cost_usd is what its tokens would cost at list prices.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_run_log__common import log_mini_agent_run
from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentContextPack, MiniAgentSetup, build_mini_agent_env, parse_mini_agent_answer
from nn.common.external_tool_wrapper__common import read_external_tool_output
from nn.design_to_main.code_review.pull_request_review.pull_request_review import (
    AGY_DENIED_TOOLS,
    AGY_SIGN_IN_FILES,
    AGY_SIGN_IN_FOLDER,
    run_reviewer,
    save_refreshed_codex_login,
)

AGY_MODEL_START = "gemini-"
AGENT_NAME = "nn-reader"
# Only this list takes away agy's web search: no permission rule does (agy 1.6.4). agy stops with an error if it doesn't know the agent.
_AGENT_FILE_START = f"---\nname: {AGENT_NAME}\ndescription: Reads one file and does what it says.\nmainAgent: true\nsubagent: false\ntools: [read_file]\n---\n"
# $ per 1M tokens: input, input from the cache, output with the thinking. The model names end in the effort.
_PRICES = {"gemini-4-neon": (3, 0.15, 15)}

ProcessRunner = Callable[[list[str], str, dict[str, str], Path, float], tuple[int | None, str, str]]


@dataclass(frozen=True)
class AgyUsage:
    input_tokens: int = 0  # without those from the cache
    cache_read_tokens: int = 0
    output_tokens: int = 0  # with the thinking


@dataclass(frozen=True)
class AgyOutput:
    """The fields that this module uses of the JSON object that agy -p --output-format json prints."""

    status: str = ""
    response: str = ""
    error: str = ""
    usage: AgyUsage | None = None
    denied_actions: tuple[object, ...] = ()


def build_agy_command(setup: MiniAgentSetup, brief_file: Path) -> list[str]:
    folder = brief_file.parent
    allowed = [f"read_file({folder})", f"list_dir({folder})", f"grep_search({folder})"]
    settings = {"permissions": {"allow": allowed, "deny": list(AGY_DENIED_TOOLS)}}
    command = ["agy", "-p", f"Read {brief_file} and follow it.", "--model", setup.model, "--sandbox", "--settings", json.dumps(settings)]
    # Without --no-server, agy can attach to a server that runs with the real home folder.
    return [*command, "--agent", AGENT_NAME, "--no-server", "--output-format", "json"]


def price_agy_usage(model: str, usage: AgyUsage | None) -> float | None:
    """The list price of a run's tokens; None if they or the model's prices are unknown."""
    prices = _PRICES.get(model.rpartition("-")[0])
    if usage is None or prices is None:
        return None
    price_input, price_cached, price_output = prices
    return round((usage.input_tokens * price_input + usage.cache_read_tokens * price_cached + usage.output_tokens * price_output) / 1e6, 6)


def count_agy_tokens(usage: AgyUsage | None) -> dict[str, int]:
    """The token counts under the names that run_mini_agent_job gives them; nothing if they are unknown."""
    if usage is None:
        return {}
    return {"input_tokens": usage.input_tokens, "cache_read_input_tokens": usage.cache_read_tokens, "output_tokens": usage.output_tokens}


def read_agy_output(stdout: str) -> AgyOutput:
    """What agy printed; an empty AgyOutput if that is no JSON object."""
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        data = None
    return read_external_tool_output(AgyOutput, data) if isinstance(data, dict) else AgyOutput()


def find_agy_error(output: AgyOutput, stderr: str) -> str:
    """Why agy gave no answer: its own error, else what it was refused, else the last line of stderr."""
    if not output.error and output.denied_actions:
        return f"it was refused {json.dumps(output.denied_actions)}"[:300]
    return (output.error or (stderr.strip().splitlines() or ["(no stderr)"])[-1])[:300]


def fill_agy_home(home: Path, system_prompt: str) -> dict[Path, bytes]:
    """Copy the sign-in into this home folder and write the agent file. Return the sign-in's files with what they hold; raise OSError if there are none."""
    sign_in = sorted((Path.home() / AGY_SIGN_IN_FOLDER).glob(AGY_SIGN_IN_FILES))
    if not sign_in:
        raise FileNotFoundError(f"no file {Path('~') / AGY_SIGN_IN_FOLDER / AGY_SIGN_IN_FILES}; the user signs in with: agy login")
    (home / AGY_SIGN_IN_FOLDER).mkdir(parents=True)
    copies = {file: Path(shutil.copy2(file, home / AGY_SIGN_IN_FOLDER)).read_bytes() for file in sign_in}
    agent_file = home / ".gemini" / "config" / "agents" / f"{AGENT_NAME}.md"
    agent_file.parent.mkdir(parents=True)
    agent_file.write_text(_AGENT_FILE_START + system_prompt, encoding="utf-8")
    return copies


@log_mini_agent_run
def run_agy_reader(
    setup: MiniAgentSetup,
    pack: MiniAgentContextPack,
    brief: str,
    *,
    cwd: Path,
    process_runner: ProcessRunner = run_reviewer,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """Run agy once on the pack and the brief; return the answer record (never raises for an agy failure)."""
    record: dict = {"kind": setup.kind, "model": setup.model, "pack_sha256": pack.sha256}
    started = clock()

    def fail(reason: str, **fields: object) -> dict:
        return {**record, "output_state": "error", "wall_s": round(clock() - started, 1), "reasons": [reason], **fields}

    brief_file = cwd / "brief.md"
    brief_file.write_text(brief, encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="nn_agy_reader_home_") as home:
        try:
            sign_in = fill_agy_home(Path(home), pack.text)
        except OSError as error:
            return fail(f"agy isn't signed in: {error}")
        env = {**build_mini_agent_env(dict(os.environ)), "HOME": home}
        try:
            code, stdout, stderr = process_runner(build_agy_command(setup, brief_file), "", env, cwd, setup.timeout_s)
        except OSError as error:
            return fail(f"could not start agy: {error}; check that agy is on PATH")
        finally:
            for file, before in sign_in.items():
                copy = Path(home) / AGY_SIGN_IN_FOLDER / file.name
                if copy.read_bytes() != before:  # one of the files is an empty marker, which can't be read as a sign-in
                    save_refreshed_codex_login(before, copy, file)
    output = read_agy_output(stdout)
    record |= {"cost_usd": price_agy_usage(setup.model, output.usage), **count_agy_tokens(output.usage)}
    if code is None:
        return fail(f"agy timed out after {setup.timeout_s}s")
    # agy can end with exit code 0 and status SUCCESS, but with an empty answer, when it is refused a tool.
    if code != 0 or output.status != "SUCCESS" or not output.response.strip():
        return fail(f"agy gave no answer (exit {code}, status {output.status or 'missing'}): {find_agy_error(output, stderr)}")
    record["wall_s"] = round(clock() - started, 1)
    answer = parse_mini_agent_answer(output.response)
    if answer is None:
        reasons = ["the answer is not a JSON object with a non-blank output_state"]
        return {**record, "output_state": "unparsed_answer", "result": output.response, "reasons": reasons}
    return {**record, "output_state": "answered", "answer": answer, "result": output.response}


if __name__ == "__main__":
    print(
        "agy_reader_run: a library module. Run this tool as: uv run --project ~/NN python -m nn.pinfo.prose_review.glossary_definition_check", file=sys.stderr
    )
    sys.exit(2)
