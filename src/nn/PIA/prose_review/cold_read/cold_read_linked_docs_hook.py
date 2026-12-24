"""Claude Code Stop hook: block a named agent's reply that links to a Google Doc due for a cold read.

Usage (from .claude/settings.json; stdin is the hook's JSON input):
    ~/NN/.venv/bin/python "$CLAUDE_PROJECT_DIR/src/nn/PIA/prose_review/cold_read/cold_read_linked_docs_hook.py" 2>/dev/null || true

When an agent finishes a reply, it:
  1. does nothing unless the session's project folder is ~/NN-worktrees/NAME and NAME is a roster name (so
     mini-agents, forks and test folders stay silent);
  2. asks `nn-gdocs cold-read-check` about each doc the reply links to, in parallel. That command compares the doc
     with the record its last cold read left (cold_read_change_list_write saves it), and decides which docs are exempt;
  3. blocks the reply if any doc was never cold-read, or changed too much since. The reason tells the agent to
     cold-read the doc now, or to answer that it isn't ready.

It blocks a reply once: while Claude Code is continuing because of a Stop hook (stop_hook_active), the next reply goes
through. If the agent said the doc isn't ready, the next reply that links it is checked again.

One cold read covers the fixes made from it. Each record names the session that ran the read, so at that session's
next stop the hook saves how many words its fixes changed. For every agent, the doc is then due only after more than
WORDS_CHANGED_LIMIT further changed words.

It reads the records in ~/.local/state/nn-agents/cold_reads/. Its own state is under
~/.local/state/nn-agents/cold-read-linked-docs-hook/: fixes/DOC.json (the words a read's fixes changed) and errors.log.
It is stdlib only and runs by path, so each worktree's settings and code match. It fails open: any error, or a doc
nn-gdocs can't check, is logged and the reply goes through.
"""

import json
import os
import re
import subprocess
import sys
import traceback
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

# Same as named_agent_create.NAMED_AGENT_NAME_PATTERN (a test keeps them equal); copied so the hook imports nothing from nn.
NAMED_AGENT_NAME_PATTERN = re.compile(
    r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*_(?:manager|expert|tester)(?:_\d+)?|[a-z][a-z0-9]*(?:-[a-z0-9]+)*-(?:leader|manager|expert|tester)(?:-\d+)?"
)
DOC_LINK = re.compile(r"docs\.google\.com/document/(?:u/\d+/)?d/([A-Za-z0-9_-]+)")
WORDS_CHANGED_LIMIT = 30  # the same limit cold-read-check uses for "changed"
CHECK_TIMEOUT_S = 20  # less than the hook's own timeout in settings.json, so a slow Drive is logged
MAX_PARALLEL_CHECKS = 8
REASON_FILE = Path(__file__).with_name("cold_read_linked_docs_hook__prompt.md")

Runner = Callable[..., subprocess.CompletedProcess]


def log_problem(state_folder: Path, problem: str) -> None:
    state_folder.mkdir(parents=True, exist_ok=True)
    with (state_folder / "errors.log").open("a", encoding="utf-8") as log:
        log.write(f"{datetime.now().isoformat(timespec='seconds')} {problem}\n")


def check_doc(doc_id: str, nn_gdocs_bin: Path, runner: Runner) -> dict:
    """cold-read-check's result for one doc; output_state "error", with why, if it gave none."""
    try:
        proc = runner(
            [str(nn_gdocs_bin), "--account", "claude", "cold-read-check", doc_id], capture_output=True, text=True, timeout=CHECK_TIMEOUT_S, check=False
        )
        result = json.loads(proc.stdout)
        if isinstance(result, dict) and isinstance(result.get("output_state"), str):
            return result
        why = f"no output_state in its output: {proc.stdout[:300]}"
    except (OSError, subprocess.TimeoutExpired, ValueError) as error:
        why = repr(error)
    return {"output_state": "error", "reasons": [why]}


def read_json_or_none(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def reads_with_unsaved_fixes(session_id: str, records_folder: Path, fixes_folder: Path) -> list[str]:
    """The docs whose last cold read this session ran, and whose fixes haven't been counted yet."""
    records = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(records_folder.glob("*.json"))]
    mine = [record for record in records if record.get("session_id") == session_id]
    return [r["doc_id"] for r in mine if (read_json_or_none(fixes_folder / f"{r['doc_id']}.json") or {}).get("read_at") != r["read_at"]]


def is_due(doc_id: str, result: dict, fixes_folder: Path) -> bool:
    if result["output_state"] != "changed":
        return result["output_state"] == "never"
    fixes = read_json_or_none(fixes_folder / f"{doc_id}.json")
    covered = fixes["words_changed"] if fixes and fixes["read_at"] == result["read_at"] else 0
    return result["words_changed"] > covered + WORDS_CHANGED_LIMIT


def describe_due_doc(doc_id: str, result: dict) -> str:
    since = "never cold-read" if result["output_state"] == "never" else f"{result['words_changed']} words changed since its last cold read"
    return f'"{result.get("title") or doc_id}" ({doc_id}: {since})'


def block_reason_or_none(
    hook_input: dict, project_dir: Path, worktrees_folder: Path, records_folder: Path, state_folder: Path, nn_gdocs_bin: Path, runner: Runner
) -> str | None:
    """Why this reply must not end the turn yet, or None to let it through."""
    if project_dir.parent != worktrees_folder or not NAMED_AGENT_NAME_PATTERN.fullmatch(project_dir.name):
        return None
    fixes_folder = state_folder / "fixes"
    just_read = reads_with_unsaved_fixes(hook_input["session_id"], records_folder, fixes_folder)
    linked = [] if hook_input.get("stop_hook_active") else DOC_LINK.findall(hook_input.get("last_assistant_message") or "")
    doc_ids = list(dict.fromkeys([*just_read, *linked]))
    if not doc_ids:
        return None
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL_CHECKS) as pool:
        checks = dict(zip(doc_ids, pool.map(lambda doc_id: check_doc(doc_id, nn_gdocs_bin, runner), doc_ids), strict=True))
    for doc_id, result in checks.items():
        if result["output_state"] in ("error", "unknown", "not_found"):
            log_problem(
                state_folder, f"let {doc_id} through unchecked ({project_dir.name}): {result['output_state']}: {'; '.join(result.get('reasons') or [])}"
            )
    for doc_id in just_read:
        if checks[doc_id]["output_state"] in ("current", "changed"):  # otherwise it is counted at the next stop
            fixes_folder.mkdir(parents=True, exist_ok=True)
            fixes = {"read_at": checks[doc_id]["read_at"], "words_changed": checks[doc_id]["words_changed"]}
            (fixes_folder / f"{doc_id}.json").write_text(json.dumps(fixes), encoding="utf-8")
    due = [doc_id for doc_id in dict.fromkeys(linked) if is_due(doc_id, checks[doc_id], fixes_folder)]
    if not due:
        return None
    return REASON_FILE.read_text(encoding="utf-8").removesuffix("\n").format(docs=", ".join(describe_due_doc(d, checks[d]) for d in due))


def main(stdin=sys.stdin, stdout=sys.stdout, environ=os.environ, home: Path | None = None, runner: Runner = subprocess.run) -> int:
    home = home or Path.home()
    records_folder = home / ".local" / "state" / "nn-agents" / "cold_reads"
    state_folder = records_folder.with_name("cold-read-linked-docs-hook")
    nn_gdocs_bin = home / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"
    try:
        hook_input = json.load(stdin)
        project_dir = Path(environ.get("CLAUDE_PROJECT_DIR") or hook_input.get("cwd") or "")
        reason = block_reason_or_none(hook_input, project_dir, home / "NN-worktrees", records_folder, state_folder, nn_gdocs_bin, runner)
        if reason:
            stdout.write(json.dumps({"decision": "block", "reason": reason}))
    except Exception:  # noqa: BLE001 - fail open: a broken hook must never hold back a reply
        try:
            log_problem(state_folder, traceback.format_exc())
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
