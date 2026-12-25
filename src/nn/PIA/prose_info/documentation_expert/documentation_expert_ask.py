"""Ask documentation-expert one question about NN's docs, instead of searching the docs yourself.

Usage (on ned-box; from the Mac, through ssh ned-box):
    uv run --project ~/NN python -m nn.PIA.prose_info.documentation_expert.documentation_expert_ask "QUESTION"
        [--timeout SECONDS] [--no-refresh] [--no-pass-on] [--keep-transcript] [--home FOLDER]
    QUESTION '-' reads it from stdin. Ask one question per call.

The expert is a warm Claude session that has read AGENTS.md, README.md and every exported doc on origin/main. Each ask
runs in a discarded fork of it (design: NN Documentation Expert__hld), so asks never wait for each other. The tool
checks every citation against the expert's copy of the corpus, notes the docs changed since that copy, and starts a
refresh in the background when there are any.

A question the docs don't answer, or on which they conflict, is passed on to prose_info_manager in the background, with
what the expert found. It answers a named agent by message and has the docs fixed, so the asker carries on meanwhile. A
question already passed on in the last week isn't passed on again, nor is prose_info_manager's own.

Output is one JSON object on stdout, with answer, citations (each marked verified or not), corpus_commit, stale_files,
passed_on, cost_usd and warnings. output_state is "answered" (exit 0), "not_in_docs" (exit 1: the docs don't say),
"docs_conflict" (exit 1: the docs disagree with themselves; recorded for prose_info_manager) or "error" (exit 2:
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
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NoReturn

from nn.agent_systems.agent_session_fork import AgentSessionForkError, fork_agent_session
from nn.agent_systems.named_agents.named_agent_message_wake_hook import WakePaths, is_named_agent
from nn.agent_systems.named_agents.send_named_agent_message import build_send_named_agent_message_command
from nn.PIA.prose_info.documentation_expert.documentation_expert_refresh import refresh_documentation_expert
from nn.PIA.prose_info.documentation_expert.documentation_expert_shared import (
    CORPUS_TOO_BIG,
    DOCUMENTATION_EXPERT_ASK_COMMAND,
    DOCUMENTATION_EXPERT_CONFIG,
    DOCUMENTATION_EXPERT_DEFAULT_MODEL,
    DOCUMENTATION_EXPERT_REFRESH_COMMAND,
    EXPERT_ENVIRONMENT,
    DocumentationExpertError,
    DocumentationExpertPaths,
    Runner,
    append_json_line,
    build_claude_arguments,
    find_latest_corpus_commit,
    fingerprint_expert,
    has_compact_boundary,
    hold_refresh_lock,
    list_changed_corpus_files,
    price_new_model_calls,
    read_state,
    verify_citation,
)

DOCUMENTATION_EXPERT_ASK_TOOL_NAME = "documentation_expert_ask"
DOCUMENTATION_EXPERT_ASK_EXIT_CODES = {"answered": 0, "not_in_docs": 1, "docs_conflict": 1}
DEFAULT_ASK_TIMEOUT_S = 180
OUTPUT_STATE_BY_KIND = {"answered": "answered", "not-in-docs": "not_in_docs", "docs-conflict": "docs_conflict"}
SEARCH_YOURSELF = (
    "Search the docs yourself instead (grep -ril --include='*.md' WORD ~/NN/*.md ~/NN/docs ~/NN/src/nn) and carry on; a failed ask never blocks your work."
)

PASS_ON_AGAIN_AFTER = timedelta(days=7)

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


def find_earlier_pass_on(paths: DocumentationExpertPaths, question: str, now: datetime) -> str | None:
    """When this same question was last passed on, if that was less than a week ago."""
    if not paths.asks_log.exists():
        return None
    for line in reversed(paths.asks_log.read_text(encoding="utf-8").splitlines()):
        try:
            ask = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ask.get("passed_on") and " ".join(ask["question"].split()) == " ".join(question.split()):
            return ask["time"] if now - datetime.fromisoformat(ask["time"]) < PASS_ON_AGAIN_AFTER else None
    return None


def pass_on_question(paths: DocumentationExpertPaths, question: str, output: dict, asker: str | None, spawn: Spawner, now: datetime) -> str:
    """Send the expert's manager a question the docs don't settle; returns what to tell the asker."""
    manager = DOCUMENTATION_EXPERT_CONFIG.manager
    if asker == manager:
        return "Settle it and put the answer in the docs."
    earlier = find_earlier_pass_on(paths, question, now)
    if earlier:
        return f"This question was already passed on to {manager} at {earlier}. If you still need the answer, message {manager}."
    found = "the docs don't answer it" if output["output_state"] == "not_in_docs" else "the docs conflict"
    places = "; ".join(f"{citation.get('doc')} ({citation.get('section')})" for citation in output["citations"]) or "none"
    reply = f"1. Send {asker} the answer with SendMessage." if asker else "1. Nobody waits for the answer: the asker isn't a named agent."
    text = f"""{DOCUMENTATION_EXPERT_CONFIG.name} couldn't settle this question: {found}. Please settle it.
Question{f" from {asker}" if asker else ""}: {question}
What the expert found: {output["answer"]}
{f"The conflict: {output['conflict']}" if output.get("conflict") else ""}
Places it cited: {places}
{reply}
2. Put the answer in the doc where it belongs, or ask that doc's owner to, so that the expert knows it after the next docs export.
If the question is where something belongs and you can't tell, ask pia_manager."""
    try:
        spawn([*build_send_named_agent_message_command(DOCUMENTATION_EXPERT_ASK_TOOL_NAME, manager), text], paths.pass_on_log)
    except OSError as error:  # the expert's answer still stands
        return f"Couldn't pass it on to {manager} ({error}). If you still need the answer, message {manager}."
    output["passed_on"] = True
    if asker:
        return f"Passed on to {manager}, who will message you the answer; carry on meanwhile. If you hear nothing and still need it, message {manager}."
    return f"Passed on to {manager}, to be settled in the docs. You will get no message, so if you need the answer now, find it in the code."


def ensure_warm_session(paths: DocumentationExpertPaths, state: dict | None, run: Runner, environment: Mapping[str, str], output: dict) -> dict:
    """The warm session's state, building it first when there is none or it was built with other flags."""
    if state is not None and state["fingerprint"] == fingerprint_expert(DOCUMENTATION_EXPERT_CONFIG, state["model"]):
        return state
    model = state["model"] if state else None
    with hold_refresh_lock(paths) as held:
        if not held:
            raise DocumentationExpertError("documentation-expert is being rebuilt right now; ask again in a minute. " + SEARCH_YOURSELF)
        refresh_output: dict = {"warnings": [], "reasons": []}
        refresh_documentation_expert(
            paths,
            DOCUMENTATION_EXPERT_CONFIG,
            model or DOCUMENTATION_EXPERT_DEFAULT_MODEL,
            refresh_output,
            rebuild=False,
            fetch=True,
            dry_run=False,
            run=run,
            environment=environment,
            clock=time.time,
        )
    output["warnings"].append(f"built a new warm session first ({refresh_output.get('why')})")
    new_state = read_state(paths)
    if new_state is None:
        raise DocumentationExpertError(f"the build wrote no {paths.state_file}; run {DOCUMENTATION_EXPERT_REFRESH_COMMAND} --rebuild and read its output")
    return new_state


def ask_documentation_expert(
    paths: DocumentationExpertPaths,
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
    agents_config: Path,
) -> str:
    state = ensure_warm_session(paths, read_state(paths), run, environment, output)
    if state.get("compacted_at_build"):
        raise DocumentationExpertError(f"{CORPUS_TOO_BIG} {SEARCH_YOURSELF}")
    source = paths.transcript(state["warm_session_id"])
    if source.is_file() and has_compact_boundary(source):
        raise DocumentationExpertError(
            f"Claude Code compacted the warm session, so it holds only a summary of the docs; run {DOCUMENTATION_EXPERT_REFRESH_COMMAND}. {SEARCH_YOURSELF}"
        )
    if not source.is_file():
        raise DocumentationExpertError(
            f"the warm session's transcript {source} is missing; run {DOCUMENTATION_EXPERT_REFRESH_COMMAND} --rebuild, then ask again. " + SEARCH_YOURSELF
        )
    output.update(corpus_commit=state["corpus_commit"], model=state["model"])
    fork_output: dict = {"warnings": [], "reasons": []}
    try:
        fork_state = fork_agent_session(
            source,
            question,
            "documentation-expert-ask",
            paths.fork_paths(),
            fork_output,
            claude_arguments=build_claude_arguments(DOCUMENTATION_EXPERT_CONFIG, state["model"]),
            cwd=paths.home,
            timeout=timeout,
            run=run,
            environment=environment,
        )
    except AgentSessionForkError as error:  # a timeout, or claude missing; the next refresh deletes any transcript left behind
        raise DocumentationExpertError(f"the expert gave no answer within {timeout:g}s or could not start ({error}). " + SEARCH_YOURSELF) from error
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
        raise DocumentationExpertError(
            "Claude Code compacted this ask's fork, so its answer would come from a summary of the docs; tell prose_info_manager. " + SEARCH_YOURSELF
        )
    if fork_state != "forked":
        raise DocumentationExpertError(f"the expert's fork failed ({'; '.join(fork_output['reasons'])}). " + SEARCH_YOURSELF)
    answer = fork_output.get("structured_output")
    problem = check_answer_shape(answer)
    if problem:
        raise DocumentationExpertError(
            f"{problem}. Ask again once, reworded as one plain question; if it fails again, tell prose_info_manager. " + SEARCH_YOURSELF
        )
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
            "the docs disagree with themselves. Follow the answer, which names the version it trusts, and say in your work that the docs conflict."
        )
    elif output_state == "not_in_docs":
        output["reasons"].append("the docs don't answer this.")
    if output_state != "answered" and pass_on:
        output["reasons"].append(pass_on_question(paths, question, output, find_asker(environment, run, agents_config), spawn, now()))
    latest = find_latest_corpus_commit(paths, DOCUMENTATION_EXPERT_CONFIG, run)
    stale = [] if latest == state["corpus_commit"] else list_changed_corpus_files(paths, DOCUMENTATION_EXPERT_CONFIG, state["corpus_commit"], latest, run)
    output["stale_files"] = [path for _, path in stale]
    if stale:
        output["warnings"].append(
            f"the expert read the docs at {state['corpus_commit'][:12]}; {len(stale)} file(s) changed since. Check those files yourself if your answer depends on them."
        )
        if refresh:
            spawn(
                [
                    "uv",
                    "run",
                    "--project",
                    str(paths.repo),
                    "python",
                    "-m",
                    "nn.PIA.prose_info.documentation_expert.documentation_expert_refresh",
                    *(["--home", str(paths.home)] if paths.home != DocumentationExpertPaths().home else []),
                ],
                paths.refresh_log,
            )
            output["refresh_started"] = True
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
            "Asks documentation-expert, which has read every NN doc on origin/main, one question."
        ),
    )
    parser.add_argument("question", help="one question about NN's docs; '-' reads it from stdin")
    parser.add_argument("--timeout", type=float, default=DEFAULT_ASK_TIMEOUT_S, help=f"seconds before the ask is stopped (default {DEFAULT_ASK_TIMEOUT_S})")
    parser.add_argument("--no-refresh", action="store_true", help="don't start a background refresh when the docs changed since the expert read them")
    parser.add_argument("--no-pass-on", action="store_true", help="don't pass the question on when the docs don't settle it, as for a test question")
    parser.add_argument("--keep-transcript", action="store_true", help="keep the fork's transcript (it is deleted by default)")
    parser.add_argument("--home", type=Path, help="the expert's home folder (default ~/.local/state/nn-agents/documentation-expert)")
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
    paths = paths or (DocumentationExpertPaths(home=args.home) if args.home else DocumentationExpertPaths())
    output: dict = {"output_state": "error", "passed_on": False, "reasons": [], "warnings": []}
    started = time.monotonic()
    try:
        question = stdin() if args.question == "-" else args.question
        output["question"] = question
        try:
            if not question.strip():
                raise DocumentationExpertError("the question is blank; pass one question about NN's docs")
            output["output_state"] = ask_documentation_expert(
                paths,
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
                agents_config=agents_config or WakePaths().config,
            )
        except DocumentationExpertError as error:
            output["output_state"] = "error"
            output["reasons"].append(str(error))
        _log_ask(paths, output, now, time.monotonic() - started)
        return print_ask_output(output, f"error: {output['reasons'][-1]}" if output["output_state"] == "error" else None)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        reason = f"unexpected {type(error).__name__}: {error}. {SEARCH_YOURSELF} Tell prose_info_manager about this error."
        output.update(output_state="error", reasons=[*output["reasons"], reason])
        return print_ask_output(output, f"error: {reason}")


def _log_ask(paths: DocumentationExpertPaths, output: dict, now: Callable[[], datetime], seconds: float) -> None:
    """One line per ask in asks.jsonl, for pricing and tuning; a failure to log never fails the ask."""
    try:
        append_json_line(
            paths.asks_log,
            {
                "time": now().isoformat(timespec="seconds"),
                "question": output.get("question"),
                "output_state": output["output_state"],
                "passed_on": output["passed_on"],
                "cost_usd": output.get("cost_usd"),
                "seconds": round(seconds, 1),
                "corpus_commit": output.get("corpus_commit"),
                "unverified_citations": sum(1 for citation in output.get("citations", []) if not citation.get("verified")),
            },
        )
    except OSError as error:
        output["warnings"].append(f"could not write {paths.asks_log}: {error}")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
