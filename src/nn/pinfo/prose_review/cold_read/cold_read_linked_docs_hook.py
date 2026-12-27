"""Claude Code Stop hook: block a named agent's reply that asks the user to read a Google Doc due for a cold read.

Usage (from .claude/settings.json; stdin is the hook's JSON input):
    ~/NN/.venv/bin/python "$CLAUDE_PROJECT_DIR/src/nn/pinfo/prose_review/cold_read/cold_read_linked_docs_hook.py" 2>/dev/null || true

When an agent finishes a reply, it:
  1. does nothing unless this machine keeps cold-read snapshots (ned-box does, the Mac doesn't), the session's project
     folder is ~/NN-worktrees/NAME and NAME is a roster name (so mini-agents, forks and test folders stay silent);
  2. asks `nn-gdocs check_cold_read`, in parallel, about each doc that the reply links on a line that asks the user to read
     it (docs_linked_for_reading says how it tells), because agents link most docs for other reasons. The command compares
     the doc with the snapshot its last cold read left (run_cold_read saves it), and decides which docs
     are exempt;
  3. blocks the reply if any doc has no cold read on record, or changed too much since its last one. The reason tells the agent to
     cold-read the doc now, or to answer that it isn't ready, or that it is linked only for reference. It leaves out a
     __list, which agents link to point at an item, and a doc that already blocked this agent at the same revision.

A streamed reply has reached the user by then, so the block adds a corrected reply; it can't take back the link.

It blocks a reply once: while Claude Code is continuing because of a Stop hook (stop_hook_active), the next reply goes
through. After that, a doc blocks the same agent again only once it has a new revision.

blocks.jsonl, in the folder that holds errors.log, gets a line for each block (the agent, the docs, their states and revisions)
and one for how it ended: for each doc cold_read or not_read, and the start of the answer.
A block with no ending was interrupted.

One cold read covers the fixes made from it before the agent next stops. Each snapshot in
~/.local/state/nn-agents/cold_reads/ names the session that ran the read. At that session's first stop after the read,
the hook replaces the snapshot's text with the doc's text as it is then (if it can't be fetched, the text that was read
stays), and sets fixes_included. From then on
check_cold_read counts every change, whoever makes it. So fixes made after a stop can call for one more cold read, and a
read run outside a named agent's Claude session has no fixes included. That is on purpose: an extra read costs a few
cents, and a longer allowance would let an unread rewrite through as a fix.

It is stdlib only and runs by path, so each worktree's settings and code match. It fails open: any error, or a doc
nn-gdocs can't check, is logged in ~/.local/state/nn-agents/cold_read_linked_docs_hook/errors.log and the reply goes
through.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

# Same as named_agent_create.NAMED_AGENT_NAME_PATTERN (a test keeps them equal); copied so the hook imports nothing from nn.
NAMED_AGENT_NAME_PATTERN = re.compile(
    r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*_(?:manager|expert|tester|coder)(?:_\d+)?|[a-z][a-z0-9]*(?:-[a-z0-9]+)*-(?:leader|manager|expert|tester)(?:-\d+)?"
)
DOC_LINK = re.compile(r"docs\.google\.com/document/(?:u/\d+/)?d/([A-Za-z0-9_-]+)")
CHECK_TIMEOUT_S = 20  # the hook's timeout in settings.json must allow this once per new snapshot and once per 8 linked docs
MAX_PARALLEL_CHECKS = 8
READ_WORD = r"\b(?:ready(?: for \w+)? to read|(?:re)?ready?)\b(?!-)"  # not "read-only"
ASKS_TO_READ = re.compile(rf"(?<!cold[- ]){READ_WORD}|\bplease review\b", re.IGNORECASE)
# "no need to read it", "isn't ready to read". It ends at the first read word, "cold-read" included: "hasn't been cold-read, but is ready" asks.
SAYS_NOT_TO_READ = re.compile(rf"(?:n't|\b(?:not|no need|never))\b[^,.;:?!]{{0,40}}?{READ_WORD}", re.IGNORECASE)
LINK_TARGET = re.compile(r"https?://[^\s)>]+")
LIST_TITLE = re.compile(r"__list\s*$")
REASON_FILE = Path(__file__).with_name("cold_read_linked_docs_hook__prompt.md")

Runner = Callable[..., subprocess.CompletedProcess]


def log_problem(state_folder: Path, problem: str) -> None:
    state_folder.mkdir(parents=True, exist_ok=True)
    with (state_folder / "errors.log").open("a", encoding="utf-8") as log:
        log.write(f"{datetime.now().isoformat(timespec='seconds')} {problem}\n")


def log_block(state_folder: Path, entry: dict) -> None:
    state_folder.mkdir(parents=True, exist_ok=True)
    # Private (0600), because it quotes replies. json.dumps escapes every line break inside a reply.
    with open(state_folder / "blocks.jsonl", "a", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600)) as log:
        log.write(json.dumps({"at": utc_now(), **entry}) + "\n")


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")  # the form of a snapshot's read_at, so the two compare as text


def read_block_log(state_folder: Path) -> list[dict]:
    log_file = state_folder / "blocks.jsonl"
    return [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()] if log_file.exists() else []


def revisions_that_blocked(agent: str, state_folder: Path) -> set[tuple[str, str]]:
    """Each (doc ID, revision) that has already blocked this agent, in any session."""
    blocks = [entry for entry in read_block_log(state_folder) if entry["event"] == "block" and entry["agent"] == agent]
    return {(doc_id, revision) for entry in blocks for doc_id, revision in entry.get("revisions", {}).items() if revision}


def log_block_ending(hook_input: dict, agent: str, snapshots_folder: Path, state_folder: Path) -> None:
    """Log how this session's last block ended, if that isn't logged yet."""
    block = next((entry for entry in reversed(read_block_log(state_folder)) if entry["session_id"] == hook_input["session_id"]), None)
    if block is None or block["event"] != "block":
        return  # another Stop hook made Claude Code continue
    answer = hook_input.get("last_assistant_message") or ""

    def ending(doc_id: str) -> str:
        snapshot_file = snapshots_folder / f"{doc_id}.json"
        was_read = snapshot_file.exists() and json.loads(snapshot_file.read_text(encoding="utf-8"))["read_at"] >= block["at"]
        return "cold_read" if was_read else "not_read"

    docs = {doc_id: ending(doc_id) for doc_id in block["docs"]}
    log_block(state_folder, {"event": "ending", "session_id": hook_input["session_id"], "agent": agent, "docs": docs, "answer": answer[:500]})


def check_doc(doc_id: str, nn_gdocs_bin: Path, runner: Runner, options: tuple[str, ...] = ()) -> dict:
    """check_cold_read's result for one doc; output_state "error", with why, if it gave none."""
    try:
        proc = runner(
            [str(nn_gdocs_bin), "--account", "claude", "check_cold_read", doc_id, *options],
            capture_output=True,
            text=True,
            timeout=CHECK_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"output_state": "error", "reasons": [repr(error)]}
    try:
        result = json.loads(proc.stdout)
    except ValueError:
        result = None
    if isinstance(result, dict) and isinstance(result.get("output_state"), str):
        return result
    return {"output_state": "error", "reasons": [f"exit {proc.returncode}, no output_state; stdout: {proc.stdout[:200]!r}; stderr: {proc.stderr[-300:]!r}"]}


def include_fixes_in_snapshots(session_id: str, snapshots_folder: Path, check: Callable[..., dict]) -> None:
    """Move each snapshot of a read this session ran on to the doc's text after the session's fixes, once per read."""
    for snapshot_file in sorted(snapshots_folder.glob("*.json")):
        snapshot = json.loads(snapshot_file.read_text(encoding="utf-8"))
        if snapshot.get("session_id") != session_id or snapshot.get("fixes_included"):
            continue
        result = check(snapshot["doc_id"], ("--with_text",))
        # If the check failed (it is logged), the text that was read stands, so no later change is taken for a fix.
        text = result["text"] if result["output_state"] in ("current", "changed") else snapshot["text"]
        # A temporary file is private (0600), as the tool made the snapshot.
        with tempfile.NamedTemporaryFile("w", dir=snapshots_folder, prefix=f".{snapshot_file.name}.", delete=False, encoding="utf-8") as new_file:
            new_file.write(json.dumps({**snapshot, "text": text, "fixes_included": True}, indent=1, ensure_ascii=False) + "\n")
        os.replace(new_file.name, snapshot_file)


def docs_linked_for_reading(reply: str) -> list[str]:
    """The ID of each doc linked on a line that says read, reread, ready or "please review", other than in "cold read" or after a "not".

    A line that mentions a suggestion doesn't count: there the user is asked to accept or reject it, not to read the doc.
    """

    def asks_to_read(line: str) -> bool:
        words = SAYS_NOT_TO_READ.sub("", LINK_TARGET.sub("", line))
        return "suggestion" not in line.lower() and bool(ASKS_TO_READ.search(words))

    return list(dict.fromkeys(doc_id for line in reply.splitlines() if asks_to_read(line) for doc_id in DOC_LINK.findall(line)))


def describe_due_doc(doc_id: str, result: dict) -> str:
    since = "no cold read on record" if result["output_state"] == "never" else "more than 30 words changed since its last cold read"
    return f'"{result.get("title") or doc_id}" ({doc_id}: {since})'


def block_reason_or_none(
    hook_input: dict, project_dir: Path, worktrees_folder: Path, snapshots_folder: Path, state_folder: Path, nn_gdocs_bin: Path, runner: Runner
) -> str | None:
    """Why this reply must not end the turn yet, or None to let it through."""
    if project_dir.parent != worktrees_folder or not NAMED_AGENT_NAME_PATTERN.fullmatch(project_dir.name):
        return None

    def check(doc_id: str, options: tuple[str, ...] = ()) -> dict:
        result = check_doc(doc_id, nn_gdocs_bin, runner, options)
        if result["output_state"] in ("error", "unknown", "not_found"):
            why = "; ".join(result.get("reasons") or [])
            log_problem(state_folder, f"couldn't check {doc_id} ({project_dir.name}): {result['output_state']}: {why}")
        return result

    include_fixes_in_snapshots(hook_input["session_id"], snapshots_folder, check)
    if hook_input.get("stop_hook_active"):
        log_block_ending(hook_input, project_dir.name, snapshots_folder, state_folder)
        return None
    linked = docs_linked_for_reading(hook_input.get("last_assistant_message") or "")
    if not linked:
        return None
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL_CHECKS) as pool:
        checks = dict(zip(linked, pool.map(check, linked), strict=True))
    blocked_before = revisions_that_blocked(project_dir.name, state_folder)
    due = {
        doc_id: result
        for doc_id, result in checks.items()
        if result["output_state"] in ("never", "changed")
        and not LIST_TITLE.search(result.get("title") or "")
        and (doc_id, result.get("revision_id")) not in blocked_before
    }
    if not due:
        return None
    reason = REASON_FILE.read_text(encoding="utf-8").removesuffix("\n").format(docs=", ".join(describe_due_doc(*doc) for doc in due.items()))
    docs = {doc_id: result["output_state"] for doc_id, result in due.items()}
    revisions = {doc_id: result.get("revision_id") for doc_id, result in due.items()}
    log_block(state_folder, {"event": "block", "session_id": hook_input["session_id"], "agent": project_dir.name, "docs": docs, "revisions": revisions})
    return reason


def main(stdin=sys.stdin, stdout=sys.stdout, environ=os.environ, home: Path | None = None, runner: Runner = subprocess.run) -> int:
    home = home or Path.home()
    snapshots_folder = home / ".local" / "state" / "nn-agents" / "cold_reads"
    state_folder = snapshots_folder.with_name("cold_read_linked_docs_hook")
    nn_gdocs_bin = home / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"
    if not snapshots_folder.is_dir():
        return 0
    try:
        hook_input = json.load(stdin)
        project_dir = Path(environ.get("CLAUDE_PROJECT_DIR") or hook_input.get("cwd") or "")
        reason = block_reason_or_none(hook_input, project_dir, home / "NN-worktrees", snapshots_folder, state_folder, nn_gdocs_bin, runner)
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
