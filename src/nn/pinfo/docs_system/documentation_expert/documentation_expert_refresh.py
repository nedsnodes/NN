"""Bring documentation-expert's warm session up to the newest pages in ~/NN-pages.

Usage (on ned-box, from any folder):
    uv run --project ~/NN python -m nn.pinfo.docs_system.documentation_expert.documentation_expert_refresh [--rebuild | --keep_warm]
        [--dry-run] [--model MODEL] [--home FOLDER]

documentation_expert_ask does the same refresh itself, before a question that needs it.

Steps (design: documentation_expert__HLD, section 6):
  1. takes the refresh lock, or stops with output_state "busy" if another refresh holds it;
  2. looks which of the expert's files changed in ~/NN-pages, a Git repository, since the commit that the expert has read;
  3. rebuilds from scratch when --rebuild is given, no warm session exists, the model or the expert's prompt, schema
     or reading list changed, Claude Code compacted the warm session (its context then holds only a summary of the corpus),
     the changes would take the warm context past DOCUMENTATION_EXPERT_REBUILD_CONTEXT_TOKENS, or the corpus changed
     after the provider's cache of the warm session expired (a diff then costs as much as a rebuild): it snapshots the
     corpus into FOLDER/corpus and starts a new warm session whose first turn is the whole corpus;
  4. otherwise, when the corpus changed, runs a diff refresh: forks the warm session with the changed passages,
     and the fork becomes the new warm session, unless Claude Code compacted the fork, which forces a rebuild;
  5. records the new warm session in FOLDER/state.json and deletes transcripts in the expert's project folder that
     are more than an hour old (finished asks' forks and replaced warm sessions).

With --keep_warm, which the timer uses, it doesn't refresh. If someone asked in the last two hours and the cache is about to expire, it sends
the warm session one short prompt, which renews the cache.

Output is one JSON object on stdout: output_state "refreshed" (exit 0), "current" (exit 0, nothing to refresh),
"busy" (exit 1, another run or an ask is refreshing) or "error" (exit 2).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from nn.agent_systems.agent_session_fork import AgentSessionForkError, fork_agent_session
from nn.agent_systems.named_agents.named_agent_context_handoff_hook import context_tokens_or_none
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.pinfo.docs_system.documentation_expert.documentation_expert_shared import (
    CACHE_LIFETIME_S,
    DOCUMENTATION_EXPERT_CONFIG,
    DOCUMENTATION_EXPERT_REBUILD_CONTEXT_TOKENS,
    DOCUMENTATION_EXPERT_REFRESH_COMMAND,
    EXPERT_ENVIRONMENT,
    DocumentationExpertError,
    DocumentationExpertPaths,
    Runner,
    SystemExpertConfig,
    build_claude_arguments,
    build_refresh_prompt,
    build_warm_prompt,
    estimate_corpus_tokens,
    find_latest_commit,
    fingerprint_expert,
    format_changed_file,
    has_compact_boundary,
    hold_refresh_lock,
    is_cache_warm,
    is_commit_in_history,
    list_changed_corpus_files,
    list_corpus_files,
    price_new_model_calls,
    read_file_at_commit,
    read_last_use,
    read_state,
    record_last_use,
    run_warm_session_build,
    write_state,
)

DOCUMENTATION_EXPERT_REFRESH_TOOL_NAME = "documentation_expert_refresh"
DOCUMENTATION_EXPERT_REFRESH_EXIT_CODES = {"refreshed": 0, "current": 0, "busy": 1}
DIFF_REFRESH_TIMEOUT_S = 600
OLD_TRANSCRIPT_AGE_S = 3600
KEEP_WARM_AFTER_ASK_S = 2 * 3600
# The timer runs every 10 minutes, so at least one of its runs falls between this age of the cache and CACHE_LIFETIME_S.
KEEP_WARM_CACHE_AGE_S = 40 * 60
KEEP_WARM_PROMPT = 'This is no question. Give the answer "ready", with kind "answered" and no citations.'


def choose_refresh_action(
    state: dict | None, fingerprint: str, rebuild: bool, has_commit: Callable[[str], bool], list_changes: Callable[[str], list[tuple[str, str]]]
) -> tuple[str, str]:
    """('rebuild' | 'diff' | 'current', why). has_commit: whether a commit is still in the history of ~/NN-pages; list_changes: the corpus files that changed since it."""
    if rebuild:
        return "rebuild", "--rebuild was given"
    if state is None:
        return "rebuild", "no warm session exists yet"
    if state["fingerprint"] != fingerprint:
        return "rebuild", "the model or the expert's prompt, schema or reading list changed since the warm session was built"
    if not has_commit(state["corpus_commit"]):
        return "rebuild", "the commit that the warm session has read is no longer in the history of ~/NN-pages"
    if not list_changes(state["corpus_commit"]):
        return "current", "the warm session already holds the newest pages"
    return "diff", f"the corpus changed since {state['corpus_commit'][:12]}"


@dataclass(frozen=True)
class DiffPlan:
    texts: dict[str, str]  # the new text of each changed file
    shown: dict[str, str]  # what the session is given of it
    deleted: list[str]
    rebuild_why: str | None


def has_compact_boundary_if_present(transcript: Path) -> bool:
    """A missing transcript is not compacted; the diff refresh reports it missing."""
    return transcript.is_file() and has_compact_boundary(transcript)


def replace_corpus_snapshot(paths: DocumentationExpertPaths, files: Mapping[str, str]) -> None:
    """Write files as the new corpus snapshot, swapping folders so an ask never sees half of one."""
    new = paths.home / "corpus.new"
    old = paths.home / "corpus.old"
    for folder in (new, old):
        shutil.rmtree(folder, ignore_errors=True)
    for path, text in files.items():
        (new / path).parent.mkdir(parents=True, exist_ok=True)
        (new / path).write_text(text, encoding="utf-8")
    if paths.corpus.exists():
        os.replace(paths.corpus, old)
    os.replace(new, paths.corpus)
    shutil.rmtree(old, ignore_errors=True)


def rebuild_expert(paths: DocumentationExpertPaths, config: SystemExpertConfig, model: str, target: str, run: Runner, environment: Mapping[str, str]) -> dict:
    files = {path: read_file_at_commit(paths, target, path, run) for path in list_corpus_files(paths, config, target, run)}
    result = run_warm_session_build(paths, config, model, build_warm_prompt(config, target, files), run, environment)
    replace_corpus_snapshot(paths, files)  # only after the build, so a failed build leaves the snapshot matching the old session
    transcript = paths.transcript(result["session_id"])
    return {
        "warm_session_id": result["session_id"],
        "corpus_commit": target,
        "model": model,
        "fingerprint": fingerprint_expert(config, model),
        "context_tokens": context_tokens_or_none(transcript),
        "corpus_files": len(files),
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "refreshed_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "cost_usd": price_new_model_calls(transcript, None),
        "compacted_at_build": transcript.is_file() and has_compact_boundary(transcript),
    }


def plan_diff_refresh(paths: DocumentationExpertPaths, config: SystemExpertConfig, state: dict, target: str, run: Runner, output: dict) -> DiffPlan:
    """The changed files, and why to rebuild instead (None when a diff fits under the rebuild line)."""
    changes = list_changed_corpus_files(paths, config, state["corpus_commit"], target, run)
    output["changed_files"] = [f"{status} {path}" for status, path in changes]
    deleted = [path for status, path in changes if status == "D"]
    texts = {path: read_file_at_commit(paths, target, path, run) for status, path in changes if status != "D"}
    before = {path: read_file_at_commit(paths, state["corpus_commit"], path, run) for status, path in changes if status == "M"}
    shown = {path: format_changed_file(path, before.get(path), text) for path, text in texts.items()}
    estimate = int(state.get("context_tokens") or 0) + estimate_corpus_tokens(shown)
    too_big = (
        f"the changes would take the warm context to about {estimate} tokens, past {DOCUMENTATION_EXPERT_REBUILD_CONTEXT_TOKENS}"
        if estimate > DOCUMENTATION_EXPERT_REBUILD_CONTEXT_TOKENS
        else None
    )
    return DiffPlan(texts=texts, shown=shown, deleted=deleted, rebuild_why=too_big)


def diff_refresh_expert(
    paths: DocumentationExpertPaths,
    config: SystemExpertConfig,
    state: dict,
    target: str,
    plan: DiffPlan,
    run: Runner,
    environment: Mapping[str, str],
    output: dict,
) -> dict | None:
    """The new state, or None when Claude Code compacted the fork and the expert must be rebuilt (output["why"] says so)."""
    source = paths.transcript(state["warm_session_id"])
    if not source.is_file():
        raise DocumentationExpertError(f"the warm session's transcript {source} is missing; rebuild with {DOCUMENTATION_EXPERT_REFRESH_COMMAND} --rebuild")
    fork_output: dict = {"warnings": [], "reasons": []}
    try:
        fork_state = fork_agent_session(
            source,
            build_refresh_prompt(target, plan.shown, plan.deleted),
            f"{config.name}-refresh",
            paths.fork_paths(),
            fork_output,
            claude_arguments=build_claude_arguments(config, state["model"]),
            cwd=paths.home,
            timeout=DIFF_REFRESH_TIMEOUT_S,
            run=run,
            environment=environment,
        )
    except AgentSessionForkError as error:
        fork_state, fork_output["reasons"] = "error", [str(error)]
    if fork_state != "forked" or not fork_output.get("structured_output"):
        reason = "; ".join(fork_output["reasons"]) or "the refresh turn returned no structured answer"
        raise DocumentationExpertError(
            f"the diff refresh failed ({reason}); run {DOCUMENTATION_EXPERT_REFRESH_COMMAND} again, or with --rebuild if it fails twice"
        )
    transcript = paths.transcript(fork_output["fork_session_id"])
    if transcript.is_file() and has_compact_boundary(transcript):  # checked before the snapshot and state change
        output["why"] = "Claude Code compacted the diff refresh's fork, so it holds only a summary of the corpus"
        return None
    snapshot = {path: (paths.corpus / path).read_text(encoding="utf-8") for path in _list_snapshot(paths)}
    for path in plan.deleted:
        snapshot.pop(path, None)
    snapshot.update(plan.texts)
    replace_corpus_snapshot(paths, snapshot)
    return {
        **state,
        "corpus_commit": target,
        "refreshed_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "warm_session_id": fork_output["fork_session_id"],
        "context_tokens": context_tokens_or_none(transcript) or state.get("context_tokens"),
        "corpus_files": len(snapshot),
        "cost_usd": price_new_model_calls(transcript, source),
    }


def _list_snapshot(paths: DocumentationExpertPaths) -> list[str]:
    return sorted(str(path.relative_to(paths.corpus)) for path in paths.corpus.rglob("*") if path.is_file()) if paths.corpus.is_dir() else []


def delete_old_transcripts(paths: DocumentationExpertPaths, keep_session_id: str, now: float) -> int:
    folder = paths.fork_paths().project_dir(paths.home)
    deleted = 0
    for transcript in folder.glob("*.jsonl") if folder.is_dir() else []:
        if transcript.stem != keep_session_id and now - transcript.stat().st_mtime > OLD_TRANSCRIPT_AGE_S:
            transcript.unlink(missing_ok=True)
            deleted += 1
    return deleted


def refresh_documentation_expert(
    paths: DocumentationExpertPaths,
    config: SystemExpertConfig,
    model: str,
    output: dict,
    *,
    rebuild: bool,
    dry_run: bool,
    run: Runner,
    environment: Mapping[str, str],
    clock: Callable[[], float],
    for_ask: bool = False,
) -> str:
    """Fill output and return its output_state; the caller holds the refresh lock.

    for_ask: a question comes next, so rebuild a current session too if its cache has expired. That costs what the question
    would otherwise pay, and the new session holds no old versions of docs.
    """
    target = find_latest_commit(paths, run)
    if not list_corpus_files(paths, config, target, run):  # as while pages_folder_update fills a new folder
        raise DocumentationExpertError(f"{paths.pages} holds no pages yet. Try again in 10 minutes; if it still holds none, tell docs_manager.")
    try:
        state = read_state(paths, config)
    except DocumentationExpertError:
        if not rebuild:
            raise
        state = None
    action, why = choose_refresh_action(
        state,
        fingerprint_expert(config, model),
        rebuild,
        lambda commit: is_commit_in_history(paths, commit, run),
        lambda commit: list_changed_corpus_files(paths, config, commit, target, run),
    )
    if action != "rebuild" and has_compact_boundary_if_present(paths.transcript(state["warm_session_id"])):
        if state.get("compacted_at_build") and action == "current":  # rebuilding the same corpus would compact again
            raise DocumentationExpertError(config.corpus_too_big)
        action, why = "rebuild", "Claude Code compacted the warm session, so it holds only a summary of the corpus"
    plan = plan_diff_refresh(paths, config, state, target, run, output) if action == "diff" else None
    if plan is not None and plan.rebuild_why:
        action, why = "rebuild", plan.rebuild_why
    if (action == "diff" or (action == "current" and for_ask)) and not is_cache_warm(paths, clock()):
        action, why = "rebuild", "the provider's cache of the warm session has expired, so any other call would cost as much as a rebuild"
    output.update(action=action, why=why, corpus_commit=state["corpus_commit"] if action == "current" else target, model=model)
    if action == "current":
        return "current"
    if dry_run:
        output["changed"] = True
        output["planned_actions"] = [f"{action} the warm session to {target[:12]} ({why})", f"write {paths.state_file}"]
        return "refreshed"
    started = clock()
    new_state = diff_refresh_expert(paths, config, state, target, plan, run, environment, output) if action == "diff" else None
    if new_state is None:
        output["action"] = "rebuild"
        new_state = rebuild_expert(paths, config, model, target, run, environment)
    write_state(paths, new_state)
    record_last_use(paths, cache_used_at=started)
    write_file_atomically(
        paths.home / "README.txt", f"{config.name}'s home. Do not edit; rebuild with {DOCUMENTATION_EXPERT_REFRESH_COMMAND} --rebuild.\n", 0o600
    )
    output.update(
        changed=True, warm_session_id=new_state["warm_session_id"], context_tokens=new_state.get("context_tokens"), cost_usd=new_state.get("cost_usd")
    )
    output["old_transcripts_deleted"] = delete_old_transcripts(paths, new_state["warm_session_id"], clock())
    if new_state.get("compacted_at_build"):
        raise DocumentationExpertError(config.corpus_too_big)
    if output["action"] == "rebuild" and int(new_state.get("context_tokens") or 0) > DOCUMENTATION_EXPERT_REBUILD_CONTEXT_TOKENS:
        output["warnings"].append(
            f"the whole corpus fills {new_state['context_tokens']} tokens, past the {DOCUMENTATION_EXPERT_REBUILD_CONTEXT_TOKENS}-token rebuild line, "
            "so every changed doc now forces a rebuild; tell docs_manager"
        )
    return "refreshed"


def keep_expert_warm(
    paths: DocumentationExpertPaths,
    config: SystemExpertConfig,
    output: dict,
    *,
    dry_run: bool,
    run: Runner,
    environment: Mapping[str, str],
    clock: Callable[[], float],
) -> str:
    """Renew the provider's cache if it is about to expire while the expert is in use; the caller holds the refresh lock."""
    if dry_run:
        output["planned_actions"] = []
    renew_expert_cache(paths, config, output, dry_run=dry_run, run=run, environment=environment, clock=clock)
    return "current"


def renew_expert_cache(
    paths: DocumentationExpertPaths,
    config: SystemExpertConfig,
    output: dict,
    *,
    dry_run: bool,
    run: Runner,
    environment: Mapping[str, str],
    clock: Callable[[], float],
) -> None:
    """Send the warm session one short prompt if its cache is about to expire and someone asked lately; output says what was done and why."""
    state = read_state(paths, config)
    last, started = read_last_use(paths), clock()
    has_right_build = state is not None and state["fingerprint"] == fingerprint_expert(config, state["model"])
    if not has_right_build or not is_commit_in_history(paths, state["corpus_commit"], run):
        why = "the next ask builds a new session anyway"
    elif started - last.asked_at > KEEP_WARM_AFTER_ASK_S:
        why = "nobody asked in the last two hours"
    elif not KEEP_WARM_CACHE_AGE_S <= started - last.cache_used_at < CACHE_LIFETIME_S:
        why = "the cache isn't about to expire, or has expired already"
    else:
        output.update(action="keep_warm", why="the cache was about to expire, and someone asked in the last two hours")
        if dry_run:
            output["changed"] = True
            output["planned_actions"].append("send the warm session one short prompt")
            return
        source = paths.transcript(state["warm_session_id"])
        if not source.is_file():
            raise DocumentationExpertError(f"the warm session's transcript {source} is missing; rebuild with {DOCUMENTATION_EXPERT_REFRESH_COMMAND} --rebuild")
        fork_output: dict = {"warnings": [], "reasons": []}
        try:
            fork_state = fork_agent_session(
                source,
                KEEP_WARM_PROMPT,
                f"{config.name}-keep-warm",
                paths.fork_paths(),
                fork_output,
                claude_arguments=build_claude_arguments(config, state["model"]),
                cwd=paths.home,
                timeout=DIFF_REFRESH_TIMEOUT_S,
                run=run,
                environment=environment,
            )
        except AgentSessionForkError as error:
            fork_state, fork_output["reasons"] = "error", [str(error)]
        transcript = paths.transcript(fork_output["fork_session_id"]) if fork_output.get("fork_session_id") else None
        if transcript is not None:
            output["cost_usd"] = price_new_model_calls(transcript, source)
            transcript.unlink(missing_ok=True)
        if fork_state != "forked":
            raise DocumentationExpertError(
                f"the call that keeps the cache warm failed ({'; '.join(fork_output['reasons'])}). Nothing to do: the next run tries again, and asks still work. "
                "If the cache expires first, the next ask rebuilds the expert, which takes longer and costs more."
            )
        output["changed"] = True
        record_last_use(paths, cache_used_at=started)
        return
    output.update(action="none", why=why)


def build_documentation_expert_refresh_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=DOCUMENTATION_EXPERT_REFRESH_TOOL_NAME,
        prog=DOCUMENTATION_EXPERT_REFRESH_COMMAND,
        description=(
            "Exit 0 if the expert now holds the newest pages in ~/NN-pages, 1 if another refresh is running, "
            "2 if it could not refresh. Rebuilds the warm session or feeds it the changed passages. "
            "With --keep_warm, exit 0 means only that the cache was renewed or needed no renewal, not that the corpus is the newest."
        ),
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--rebuild", action="store_true", help="build a fresh warm session from the whole corpus")
    mode.add_argument(
        "--keep_warm",
        action="store_true",
        help="only renew the provider's cache of the session if it is about to expire and someone asked in the last two hours",
    )
    parser.add_argument("--dry-run", action="store_true", help="report what would run; no model call, no writes")
    parser.add_argument(
        "--model",
        default=DOCUMENTATION_EXPERT_CONFIG.default_model,
        help=f"the expert's model (default {DOCUMENTATION_EXPERT_CONFIG.default_model}); a change forces a rebuild",
    )
    parser.add_argument(
        "--home",
        type=Path,
        help="the expert's home folder (default: its own, in ~/.local/state/nn-agents); another folder makes a separate expert, for tests",
    )
    return parser


def main(
    arguments: Sequence[str],
    paths: DocumentationExpertPaths | None = None,
    run: Runner = subprocess.run,
    environment: Mapping[str, str] = os.environ,
    clock: Callable[[], float] = time.time,
) -> int:
    args = build_documentation_expert_refresh_parser().parse_args(arguments)
    environment = {**environment, **EXPERT_ENVIRONMENT}
    config = DOCUMENTATION_EXPERT_CONFIG
    paths = paths or DocumentationExpertPaths(home=args.home or config.home)
    output: dict = {"output_state": "error", "dry_run": args.dry_run, "changed": False, "reasons": [], "warnings": []}
    try:
        with hold_refresh_lock(paths) as held:
            if not held:
                output["output_state"] = "busy"
                output["reasons"].append(
                    f"another run of this command, or a refresh by an ask, holds {paths.lock_file}. Run the command again in a minute if you still need it"
                )
                return print_tool_output(DOCUMENTATION_EXPERT_REFRESH_TOOL_NAME, output, DOCUMENTATION_EXPERT_REFRESH_EXIT_CODES)
            try:
                shared = {"dry_run": args.dry_run, "run": run, "environment": environment, "clock": clock}
                if args.keep_warm:
                    output["output_state"] = keep_expert_warm(paths, config, output, **shared)
                else:
                    output["output_state"] = refresh_documentation_expert(paths, config, args.model, output, rebuild=args.rebuild, **shared)
            except DocumentationExpertError as error:
                output["reasons"].append(str(error))
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        reason = f"unexpected {type(error).__name__}: {error}. Run {DOCUMENTATION_EXPERT_REFRESH_COMMAND} --rebuild once; if it fails the same way, tell docs_manager."
        output.update(output_state="error", reasons=[*output["reasons"], reason])
    return print_tool_output(DOCUMENTATION_EXPERT_REFRESH_TOOL_NAME, output, DOCUMENTATION_EXPERT_REFRESH_EXIT_CODES)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
