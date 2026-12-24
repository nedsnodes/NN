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
through. If a cold read of a blocked doc was recorded after the block, the doc has passed, so fixing that read's
findings doesn't call for another read; it is due again after more than WORDS_CHANGED_LIMIT further changed words.
If no read was recorded, the agent said the doc isn't ready, and the next reply that links it is checked again.

State is under ~/.local/state/nn-agents/cold-read-linked-docs-hook/: blocked/SESSION.json (the docs last blocked in a
session, and when), passed/DOC.json, and errors.log. It is stdlib only and runs by path, so each worktree's settings
and code match. It fails open: any error, or a doc nn-gdocs can't check, is logged and the reply goes through.
"""

import json
import os
import re
import subprocess
import sys
import traceback
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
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
    """cold-read-check's result for one doc; state "error", with why, if it gave none."""
    try:
        proc = runner(
            [str(nn_gdocs_bin), "--account", "claude", "cold-read-check", doc_id], capture_output=True, text=True, timeout=CHECK_TIMEOUT_S, check=False
        )
        result = json.loads(proc.stdout)
        if isinstance(result, dict) and isinstance(result.get("state"), str):
            return result
        why = f"no state in its output: {proc.stdout[:300]}"
    except (OSError, subprocess.TimeoutExpired, ValueError) as error:
        why = repr(error)
    return {"state": "error", "why": why}


def read_at_or_none(result: dict) -> datetime | None:
    return datetime.fromisoformat(result["read_at"]) if result.get("read_at") else None


def record_passed_docs(blocked_file: Path, checks: dict[str, dict], passed_folder: Path) -> None:
    """Mark each doc blocked earlier in this session as passed if it has been cold-read since the block."""
    for doc_id, blocked_at in json.loads(blocked_file.read_text(encoding="utf-8")).items():
        result = checks[doc_id]
        read_at = read_at_or_none(result)
        if read_at and read_at > datetime.fromisoformat(blocked_at):
            passed_folder.mkdir(parents=True, exist_ok=True)
            passed = {"read_at": result["read_at"], "words_changed": result.get("words_changed") or 0}
            (passed_folder / f"{doc_id}.json").write_text(json.dumps(passed), encoding="utf-8")


def is_due(doc_id: str, result: dict, passed_folder: Path) -> bool:
    if result["state"] == "never":
        return True
    if result["state"] != "changed":
        return False
    passed_file = passed_folder / f"{doc_id}.json"
    if not passed_file.exists():
        return True
    passed = json.loads(passed_file.read_text(encoding="utf-8"))
    return passed["read_at"] != result["read_at"] or result["words_changed"] > passed["words_changed"] + WORDS_CHANGED_LIMIT


def describe_due_doc(doc_id: str, result: dict) -> str:
    since = "never cold-read" if result["state"] == "never" else f"{result['words_changed']} words changed since its last cold read"
    return f'"{result.get("title") or doc_id}" ({doc_id}: {since})'


def block_reason_or_none(hook_input: dict, project_dir: Path, worktrees_folder: Path, state_folder: Path, nn_gdocs_bin: Path, runner: Runner) -> str | None:
    """Why this reply must not end the turn yet, or None to let it through."""
    if project_dir.parent != worktrees_folder or not NAMED_AGENT_NAME_PATTERN.fullmatch(project_dir.name):
        return None
    blocked_file = state_folder / "blocked" / f"{hook_input['session_id']}.json"
    passed_folder = state_folder / "passed"
    earlier = list(json.loads(blocked_file.read_text(encoding="utf-8"))) if blocked_file.exists() else []
    continuing = bool(hook_input.get("stop_hook_active"))
    linked = [] if continuing else list(dict.fromkeys(DOC_LINK.findall(hook_input.get("last_assistant_message") or "")))
    doc_ids = list(dict.fromkeys([*earlier, *linked]))
    if not doc_ids:
        return None
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL_CHECKS) as pool:
        checks = dict(zip(doc_ids, pool.map(lambda doc_id: check_doc(doc_id, nn_gdocs_bin, runner), doc_ids), strict=True))
    for doc_id, result in checks.items():
        if result["state"] in ("error", "unknown"):
            log_problem(state_folder, f"let {doc_id} through unchecked ({project_dir.name}): {result.get('why') or result['state']}")
    if earlier:
        record_passed_docs(blocked_file, checks, passed_folder)
        blocked_file.unlink()
    due = [doc_id for doc_id in linked if is_due(doc_id, checks[doc_id], passed_folder)]
    if not due:
        return None
    # Built before the block is saved, so a broken prompt file leaves no block behind.
    reason = REASON_FILE.read_text(encoding="utf-8").removesuffix("\n").format(docs=", ".join(describe_due_doc(d, checks[d]) for d in due))
    blocked_file.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC).isoformat()
    blocked_file.write_text(json.dumps(dict.fromkeys(due, now)), encoding="utf-8")
    return reason


def main(stdin=sys.stdin, stdout=sys.stdout, environ=os.environ, home: Path | None = None, runner: Runner = subprocess.run) -> int:
    home = home or Path.home()
    state_folder = home / ".local" / "state" / "nn-agents" / "cold-read-linked-docs-hook"
    nn_gdocs_bin = home / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"
    try:
        hook_input = json.load(stdin)
        project_dir = Path(environ.get("CLAUDE_PROJECT_DIR") or hook_input.get("cwd") or "")
        reason = block_reason_or_none(hook_input, project_dir, home / "NN-worktrees", state_folder, nn_gdocs_bin, runner)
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
