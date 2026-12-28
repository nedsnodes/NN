"""Ask documentation-expert one question about NN's docs, instead of searching the docs yourself.

Usage, on ned-box or the Mac (ask_docs.sh is the short command; it runs this module on ned-box):
    ask_docs "QUESTION"
        [--timeout SECONDS] [--no-refresh] [--no-pass-on] [--keep-transcript] [--home FOLDER]
    QUESTION '-' reads it from stdin. Ask one question per call.

The expert is a warm Claude session that has read AGENTS.md, README.md, the merge skill and every exported doc on origin/main. Each ask
runs in a discarded fork of it (design: NN Documentation Expert__hld). If the docs changed since the expert read them, or if the
provider's cache of the session has expired, the ask first refreshes the expert, which takes about 10 seconds. Asks that arrive
meanwhile wait for that refresh instead of each paying for the whole context. The tool checks every citation against the
expert's copy of the corpus.

A question the docs don't answer, or on which they conflict, is passed on to the expert's manager in the background, with
what the expert found. It answers a named agent by message and has the docs fixed, so the asker carries on meanwhile.
The manager's own questions aren't passed on.

Output is one JSON object on stdout, with answer, citations (each marked verified or not), corpus_commit, stale_files,
passed_on, cost_usd (the question alone), refresh_action, refresh_cost_usd and warnings. output_state is "answered" (exit 0), "not_in_docs" (exit 1: the docs don't say),
"docs_conflict" (exit 1: the docs disagree with themselves; recorded in the expert's home) or "error" (exit 2:
no answer; search the docs yourself and carry on).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

from nn.agent_systems.agent_session_fork import AgentSessionForkError, fork_agent_session
from nn.agent_systems.named_agents.named_agent_message_wake_hook import WakePaths, is_named_agent
from nn.agent_systems.named_agents.send_named_agent_message import build_send_named_agent_message_command
from nn.pinfo.docs_system.documentation_expert.documentation_expert_refresh import refresh_documentation_expert
from nn.pinfo.docs_system.documentation_expert.documentation_expert_shared import (
    DOCUMENTATION_EXPERT_ASK_COMMAND,
    DOCUMENTATION_EXPERT_CONFIG,
    DOCUMENTATION_EXPERT_DEFAULT_MODEL,
    DOCUMENTATION_EXPERT_REFRESH_COMMAND,
    EXPERT_ENVIRONMENT,
    DocumentationExpertError,
    DocumentationExpertPaths,
    Runner,
    SystemExpertConfig,
    append_json_line,
    build_claude_arguments,
    find_latest_corpus_commit,
    fingerprint_expert,
    has_compact_boundary,
    hold_refresh_lock,
    is_cache_warm,
    list_changed_corpus_files,
    price_new_model_calls,
    read_state,
    record_last_use,
    verify_citation,
)

DOCUMENTATION_EXPERT_ASK_TOOL_NAME = "documentation_expert_ask"
DOCUMENTATION_EXPERT_ASK_EXIT_CODES = {"answered": 0, "not_in_docs": 1, "docs_conflict": 1}
DEFAULT_ASK_TIMEOUT_S = 180
# A rebuild takes about 10 seconds. After this wait, an ask uses the session as it is.
REFRESH_WAIT_S = 60
OUTPUT_STATE_BY_KIND = {"answered": "answered", "not-in-docs": "not_in_docs", "docs-conflict": "docs_conflict"}

Spawner = Callable[[list[str], Path], None]


def spawn_detached(command: list[str], log: Path) -> None:
    """Start command in its own session with output to log, and return at once."""
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as sink:
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=sink, stderr=sink, start_new_session=True)


def check_answer_shape(answer: object) -> str | None:
    """Why the structured answer is unusable, or None. claude -p can exit 0 with a null structured_output."""
    if not isinstance(answer, dict):
        return "the fork returned no structured answer (the model never satisfied the schema)"
    if answer.get("kind") not in OUTPUT_STATE_BY_KIND:
        return f"the answer's kind {answer.get('kind')!r} is not one of {', '.join(OUTPUT_STATE_BY_KIND)}"
    if not isinstance(answer.get("answer"), str) or not answer["answer"].strip():
        return "the answer has no answer text"
    if not isinstance(answer.get("citations", []), list) or not all(isinstance(citation, dict) for citation in answer.get("citations", [])):
        return "the answer's citations are not a list of objects"
    return None


def record_conflict(paths: DocumentationExpertPaths, question: str, answer: dict, corpus_commit: str, now: str) -> bool:
    """Append a docs-conflict to conflicts.jsonl unless the same set of cited places is already there; True if added."""
    key = sorted(f"{citation.get('doc')}#{citation.get('section')}" for citation in answer.get("citations", []))
    if paths.conflicts_file.exists():
        for line in paths.conflicts_file.read_text(encoding="utf-8").splitlines():
            try:
                if json.loads(line).get("key") == key:
                    return False
            except json.JSONDecodeError:
                continue
    append_json_line(
        paths.conflicts_file,
        {
            "time": now,
            "key": key,
            "question": question,
            "conflict": answer.get("conflict", ""),
            "citations": answer.get("citations", []),
            "corpus_commit": corpus_commit,
        },
    )
    return True


def find_asker(environment: Mapping[str, str], run: Runner, agents_config: Path) -> str | None:
    """The named agent whose tmux session this ask runs in, or None, as for a mini-agent's or a person's."""
    pane = environment.get("TMUX_PANE")
    if not pane:
        return None
    try:
        done = run(["tmux", "display-message", "-p", "-t", pane, "#S"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    name = done.stdout.strip()
    return name if done.returncode == 0 and is_named_agent(name, agents_config) else None


def pass_on_question(paths: DocumentationExpertPaths, config: SystemExpertConfig, question: str, output: dict, asker: str | None, spawn: Spawner) -> str:
    """Send the expert's manager a question the docs don't settle; returns what to tell the asker."""
    manager = config.manager
    if asker == manager:
        return "Settle it and put the answer in the docs."
    found = f"{config.source} don't answer it" if output["output_state"] == "not_in_docs" else f"{config.source} conflict"
    places = "; ".join(f"{citation.get('doc')} ({citation.get('section')})" for citation in output["citations"]) or "none"
    reply = f"1. Send {asker} the answer with SendMessage." if asker else "1. Nobody waits for the answer: the asker isn't a named agent."
    text = f"""{config.name} couldn't settle this question: {found}. Please settle it.
Question{f" from {asker}" if asker else ""}: {question}
What the expert found: {output["answer"]}
{f"The conflict: {output['conflict']}" if output.get("conflict") else ""}
Places it cited: {places}
{reply}
2. Put the answer in the doc where it belongs, or ask that doc's owner to, so that the expert knows it after the next docs export.
If the question is where something belongs and you can't tell, ask pinfo_manager."""
    try:
        spawn([*build_send_named_agent_message_command(DOCUMENTATION_EXPERT_ASK_TOOL_NAME, manager), text], paths.pass_on_log)
    except (OSError, ValueError) as error:  # ValueError: a NUL character in the text; the expert's answer still stands
        return f"Couldn't pass it on to {manager} ({error}). If you still need the answer, message {manager}."
    output["passed_on"] = True
    if asker:
        return f"Passed on to {manager}, who will message you the answer; carry on meanwhile. If you hear nothing and still need it, message {manager}."
    return f"Passed on to {manager}, to be settled in the docs. You will get no message, so if you need the answer, find it in the code or message {manager}."


def is_session_usable(config: SystemExpertConfig, state: dict | None) -> bool:
    """Whether there is a warm session, built with the flags that a fork of it would use now."""
    return state is not None and state["fingerprint"] == fingerprint_expert(config, state["model"])


def can_answer(paths: DocumentationExpertPaths, config: SystemExpertConfig, state: dict | None) -> bool:
    """Whether an ask can use the session as it is: usable, and its transcript is there and holds the docs, not a summary."""
    if not is_session_usable(config, state) or state.get("compacted_at_build"):
        return False
    transcript = paths.transcript(state["warm_session_id"])
    return transcript.is_file() and not has_compact_boundary(transcript)


def needs_refresh(paths: DocumentationExpertPaths, config: SystemExpertConfig, state: dict, run: Runner, now: float) -> bool:
    transcript = paths.transcript(state["warm_session_id"])
    return (
        not is_cache_warm(paths, now)
        or state["corpus_commit"] != find_latest_corpus_commit(paths, config, run)
        or (transcript.is_file() and has_compact_boundary(transcript))
    )


def prepare_warm_session(
    paths: DocumentationExpertPaths,
    config: SystemExpertConfig,
    output: dict,
    *,
    refresh: bool,
    run: Runner,
    environment: Mapping[str, str],
    now: Callable[[], datetime],
) -> dict:
    """The warm session's state, after a refresh if it needs one. Without refresh, only a missing or unusable session is built."""

    def is_ready(state: dict | None) -> bool:
        return is_session_usable(config, state) and not (refresh and needs_refresh(paths, config, state, run, now().timestamp()))

    state = read_state(paths, config)
    if is_ready(state):
        return state
    with hold_refresh_lock(paths, REFRESH_WAIT_S) as held:
        state = read_state(paths, config)  # another ask may have refreshed it while this one waited
        if is_ready(state):
            return state
        if not held:
            if can_answer(paths, config, state):
                return state
            raise DocumentationExpertError(f"{config.name} is being rebuilt right now; ask again in a minute.")
        refresh_output: dict = {"warnings": [], "reasons": []}
        try:
            refresh_documentation_expert(
                paths,
                config,
                state["model"] if is_session_usable(config, state) else DOCUMENTATION_EXPERT_DEFAULT_MODEL,
                refresh_output,
                rebuild=False,
                fetch=True,
                dry_run=False,
                run=run,
                environment=environment,
                clock=lambda: now().timestamp(),
                for_ask=True,
            )
        except DocumentationExpertError as error:
            if not can_answer(paths, config, state):
                raise
            output["warnings"].append(f"the refresh before this ask failed, so the expert answers from what it read earlier: {error}")
            return state
        output["warnings"].extend(refresh_output["warnings"])
        output.update(refresh_action=refresh_output.get("action"), refresh_cost_usd=refresh_output.get("cost_usd"))
    new_state = read_state(paths, config)
    if new_state is None:
        raise DocumentationExpertError(f"the build wrote no {paths.state_file}; run {DOCUMENTATION_EXPERT_REFRESH_COMMAND} --rebuild and read its output")
    return new_state


def ask_documentation_expert(
    paths: DocumentationExpertPaths,
    config: SystemExpertConfig,
    question: str,
    output: dict,
    *,
    timeout: float,
    refresh: bool,
    keep_transcript: bool,
    run: Runner,
    environment: Mapping[str, str],
    spawn: Spawner,
    now: Callable[[], datetime],
    pass_on: bool,
    asker: str | None,
) -> str:
    state = prepare_warm_session(paths, config, output, refresh=refresh, run=run, environment=environment, now=now)
    if state.get("compacted_at_build"):
        raise DocumentationExpertError(config.corpus_too_big)
    source = paths.transcript(state["warm_session_id"])
    if source.is_file() and has_compact_boundary(source):
        raise DocumentationExpertError(
            f"Claude Code compacted the warm session, so it holds only a summary of {config.source}; run {DOCUMENTATION_EXPERT_REFRESH_COMMAND}."
        )
    if not source.is_file():
        raise DocumentationExpertError(
            f"the warm session's transcript {source} is missing; run {DOCUMENTATION_EXPERT_REFRESH_COMMAND} --rebuild, then ask again."
        )
    output.update(corpus_commit=state["corpus_commit"], model=state["model"], context_tokens=state.get("context_tokens"))
    fork_output: dict = {"warnings": [], "reasons": []}
    started = now().timestamp()
    try:
        fork_state = fork_agent_session(
            source,
            question,
            f"{config.name}-ask",
            paths.fork_paths(),
            fork_output,
            claude_arguments=build_claude_arguments(config, state["model"]),
            cwd=paths.home,
            timeout=timeout,
            run=run,
            environment=environment,
        )
    except AgentSessionForkError as error:  # a timeout, or claude missing; the next refresh deletes any transcript left behind
        raise DocumentationExpertError(f"the expert gave no answer within {timeout:g}s or could not start ({error}).") from error
    fork_transcript = paths.transcript(fork_output["fork_session_id"]) if fork_output.get("fork_session_id") else None
    output.update(fork_session_id=fork_output.get("fork_session_id"), duration_ms=fork_output.get("duration_ms"))
    fork_compacted = fork_transcript is not None and fork_transcript.is_file() and has_compact_boundary(fork_transcript)
    if fork_transcript is not None:
        output["cost_usd"] = price_new_model_calls(fork_transcript, source)
        if keep_transcript:
            output["fork_transcript"] = str(fork_transcript)
        else:
            fork_transcript.unlink(missing_ok=True)
    if fork_compacted:  # its answer came from a summary of the docs, not the docs
        raise DocumentationExpertError(f"Claude Code compacted this ask's fork, so its answer would come from a summary of {config.source}; tell docs_manager.")
    if fork_state != "forked":
        raise DocumentationExpertError(f"the expert's fork failed ({'; '.join(fork_output['reasons'])}).")
    record_last_use(paths, cache_used_at=started, asked_at=started)
    answer = fork_output.get("structured_output")
    problem = check_answer_shape(answer)
    if problem:
        raise DocumentationExpertError(f"{problem}. Ask again once, reworded as one plain question; if it fails again, tell docs_manager.")
    citations = []
    for citation in answer.get("citations", []):
        problems = verify_citation(citation, paths.corpus)
        citations.append({**citation, "verified": not problems})
        output["warnings"].extend(f"unverified citation: {problem}" for problem in problems)
    output.update(answer=answer["answer"], citations=citations)
    if answer.get("conflict"):
        output["conflict"] = answer["conflict"]
    output_state = output["output_state"] = OUTPUT_STATE_BY_KIND[answer["kind"]]
    if output_state == "docs_conflict":
        record_conflict(paths, question, answer, state["corpus_commit"], now().isoformat(timespec="seconds"))
        output["reasons"].append(
            f"{config.source} disagree with themselves. Follow the answer, which names the version it trusts, and say in your work that they conflict."
        )
    elif output_state == "not_in_docs":
        output["reasons"].append(f"{config.source} don't answer this.")
    if output_state != "answered" and pass_on:
        output["reasons"].append(pass_on_question(paths, config, question, output, asker, spawn))
    latest = find_latest_corpus_commit(paths, config, run)
    stale = [] if latest == state["corpus_commit"] else list_changed_corpus_files(paths, config, state["corpus_commit"], latest, run)
    output["stale_files"] = [path for _, path in stale]
    if stale:
        output["warnings"].append(
            f"the expert read {config.source} at {state['corpus_commit'][:12]}; {len(stale)} file(s) changed since. Check those files yourself if your answer depends on them."
        )
    return output_state


class DocumentationExpertAskArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"{DOCUMENTATION_EXPERT_ASK_TOOL_NAME}: error: {message}\n")


def build_documentation_expert_ask_parser() -> argparse.ArgumentParser:
    parser = DocumentationExpertAskArgumentParser(
        prog=DOCUMENTATION_EXPERT_ASK_COMMAND,
        allow_abbrev=False,
        description=(
            "Exit 0 if NN's docs answer the question, 1 if they don't or they contradict themselves, 2 if the expert could not answer. "
            "Asks one question of documentation-expert, which has read every NN doc on origin/main."
        ),
    )
    parser.add_argument("question", help="one question about NN's docs; '-' reads it from stdin")
    parser.add_argument("--timeout", type=float, default=DEFAULT_ASK_TIMEOUT_S, help=f"seconds before the ask is stopped (default {DEFAULT_ASK_TIMEOUT_S})")
    parser.add_argument("--no-refresh", action="store_true", help="ask the expert as it is, even if the docs changed since it read them")
    parser.add_argument("--no-pass-on", action="store_true", help="don't pass the question on when the docs don't settle it, as for a test question")
    parser.add_argument("--keep-transcript", action="store_true", help="keep the fork's transcript (it is deleted by default)")
    parser.add_argument("--home", type=Path, help="the expert's home folder (default: its own, in ~/.local/state/nn-agents)")
    return parser


def print_ask_output(output: dict, summary: str | None = None) -> int:
    if summary is not None:
        print(f"{DOCUMENTATION_EXPERT_ASK_TOOL_NAME}: {' '.join(summary.split())}", file=sys.stderr)
    json.dump(output, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return DOCUMENTATION_EXPERT_ASK_EXIT_CODES.get(output["output_state"], 2)


def main(
    arguments: Sequence[str],
    paths: DocumentationExpertPaths | None = None,
    run: Runner = subprocess.run,
    environment: Mapping[str, str] = os.environ,
    spawn: Spawner = spawn_detached,
    stdin: Callable[[], str] = sys.stdin.read,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    agents_config: Path | None = None,
) -> int:
    args = build_documentation_expert_ask_parser().parse_args(arguments)
    environment = {**environment, **EXPERT_ENVIRONMENT}
    config = DOCUMENTATION_EXPERT_CONFIG
    paths = paths or DocumentationExpertPaths(home=args.home or config.home)
    output: dict = {"output_state": "error", "passed_on": False, "refresh_action": None, "reasons": [], "warnings": []}
    started = time.monotonic()
    question, asker = "", None
    try:
        question = stdin() if args.question == "-" else args.question
        output["question"] = question
        asker = find_asker(environment, run, agents_config or WakePaths().config)
        if not question.strip():
            raise DocumentationExpertError(f"the question is blank; pass one question about {config.source}")
        output["output_state"] = ask_documentation_expert(
            paths,
            config,
            question,
            output,
            timeout=args.timeout,
            refresh=not args.no_refresh,
            keep_transcript=args.keep_transcript,
            run=run,
            environment=environment,
            spawn=spawn,
            now=now,
            pass_on=not args.no_pass_on,
            asker=asker,
        )
    except DocumentationExpertError as error:
        output["output_state"] = "error"
        output["reasons"].append(f"{str(error).rstrip('.')}. {config.search_yourself}" if question.strip() else str(error))
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output["output_state"] = "error"
        output["reasons"].append(f"unexpected {type(error).__name__}: {error}. {config.search_yourself} Tell docs_manager about this error.")
    _log_ask(paths, output, asker, now, time.monotonic() - started)
    return print_ask_output(output, f"error: {output['reasons'][-1]}" if output["output_state"] == "error" else None)


def _log_ask(paths: DocumentationExpertPaths, output: dict, asker: str | None, now: Callable[[], datetime], seconds: float) -> None:
    """One line per ask in asks.jsonl, for pricing, tuning and checking the answers; a failure to log never fails the ask."""
    try:
        append_json_line(
            paths.asks_log,
            {
                "time": now().isoformat(timespec="seconds"),
                "asker": asker,
                "question": output.get("question"),
                "answer": output.get("answer"),
                "output_state": output["output_state"],
                "passed_on": output["passed_on"],
                "cost_usd": output.get("cost_usd"),
                "refresh_action": output["refresh_action"],
                "refresh_cost_usd": output.get("refresh_cost_usd"),
                "seconds": round(seconds, 1),
                "corpus_commit": output.get("corpus_commit"),
                "context_tokens": output.get("context_tokens"),  # how full the expert was, to compare with any wrong answers
                "unverified_citations": sum(1 for citation in output.get("citations", []) if not citation.get("verified")),
            },
        )
    except OSError as error:
        output["warnings"].append(f"could not write {paths.asks_log}: {error}")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
