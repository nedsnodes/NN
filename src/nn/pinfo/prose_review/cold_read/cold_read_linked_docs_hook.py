"""Claude Code Stop hook: block a named agent's reply that asks the user to read a Google Doc due for a cold read, or to open
one of our docs without linking it.

Usage (from .claude/settings.json; stdin is the hook's JSON input):
    ~/NN/.venv/bin/python "$CLAUDE_PROJECT_DIR/src/nn/pinfo/prose_review/cold_read/cold_read_linked_docs_hook.py" 2>/dev/null || true

When an agent finishes a reply, it:
  1. does nothing unless the session's project folder is ~/NN-worktrees/NAME and NAME is a roster name (so mini-agents, forks
     and test folders stay silent);
  2. looks for our docs that the reply asks the user to open without linking them (find_docs_without_link), and blocks the reply
     with the finished links. Their addresses come from nn-gdocs' kept list of titles (read_doc_ids);
  3. only if this machine keeps cold_read_snapshots (ned-box does, the Mac doesn't), asks `nn-gdocs check_cold_read`, in
     parallel, about each doc that a line of the reply asks the user to read, with a link (docs_linked_for_reading says how it
     tells) or as one of step 2's docs. Agents link most docs for other reasons. The command compares
     the doc with the cold_read_snapshot its last cold read left (run_cold_read saves it), and decides which docs
     are exempt;
  4. blocks the reply if any doc has no cold read on record, or changed too much since its last one. The reason tells the agent to
     cold-read the doc now, or to answer that it isn't ready, or that it is linked only for reference. For a doc that changed only
     a little, it gives the command for a read of the changed paragraphs instead. It leaves out a
     __list, which agents link to point at an item, and a doc that already blocked this agent at the same revision.

A streamed reply has reached the user by then, so the block adds a corrected reply; it can't take back the link.

It blocks a reply once: while Claude Code is continuing because of a Stop hook (stop_hook_active), the next reply goes
through. After that, a doc due for a cold read blocks the same agent again only once it has a new revision.

blocks.jsonl, in the folder that holds errors.log, gets a line for each block (the agent, the docs, their states and revisions)
and one for how it ended: for each doc cold_read or not_read, and the start of the answer.
A block with no ending was interrupted. link_reminders.jsonl, beside it, gets a line for each reply that was given a missing link.

One cold read covers the fixes made from it before the agent next stops. Each cold_read_snapshot in
~/.local/state/nn-agents/cold_reads/ names the session that ran the read. At that session's first stop after the read,
the hook replaces the cold_read_snapshot's text with the doc's text as it is then (if it can't be fetched, the text that was read
stays), and sets fixes_included. A read of the changed paragraphs, which changed_paragraphs_cold_read --doc notes in the same cold_read_snapshot, has fields of its
own for this: text_at_changed_paragraphs_cold_read, changed_paragraphs_cold_read_session_id and changed_paragraphs_cold_read_fixes_included. If the doc's last full read was that session's too, its text, full_read_text, moves on
with it, once: the hook then removes full_read_session_id. From then on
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
from collections import Counter
from collections.abc import Callable, Collection
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

# Same as named_agent_create.NAMED_AGENT_NAME_PATTERN (a test keeps them equal); copied so the hook imports nothing from nn.
NAMED_AGENT_NAME_PATTERN = re.compile(
    r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*_(?:manager|expert|coder)(?:_\d+)?|[a-z][a-z0-9]*(?:-[a-z0-9]+)*-(?:leader|manager|expert)(?:-\d+)?"
)
DOC_LINK = re.compile(r"docs\.google\.com/document/(?:u/\d+/)?d/([A-Za-z0-9_-]+)")
CHECK_TIMEOUT_S = 20  # the hook's timeout in settings.json must allow this once per new cold_read_snapshot and once per 8 linked docs
MAX_PARALLEL_CHECKS = 8
BLOCKS_LOG, LINK_REMINDERS_LOG = "blocks.jsonl", "link_reminders.jsonl"
READ_WORD = r"\b(?:ready(?: for \w+)? to read|(?:re)?ready?)\b(?!-)"  # not "read-only"
ASKS_TO_READ = re.compile(rf"(?<!cold[- ]){READ_WORD}|\bplease review\b", re.IGNORECASE)
# "no need to read it", "isn't ready to read". It ends at the first read word, "cold-read" included: "hasn't been cold-read, but is ready" asks.
SAYS_NOT_TO_READ = re.compile(rf"(?:n't|\b(?:not|no need|never))\b[^,.;:?!]{{0,40}}?{READ_WORD}", re.IGNORECASE)
LINK_TARGET = re.compile(r"https?://[^\s)>]+")
CHANGED_PARAGRAPHS_COMMAND = "uv run --project ~/NN python -m nn.pinfo.prose_review.changed_paragraphs_cold_read --doc"
LIST_TITLE = re.compile(r"__list\s*$")
REASON_FILE = Path(__file__).with_name("cold_read_linked_docs_hook__prompt.md")
MISSING_LINK_REASON_FILE = Path(__file__).with_name("cold_read_linked_docs_hook_missing_link__prompt.md")

# How a sentence asks the user to open a doc. These patterns were tuned on real replies (cold_read__HLD, cold_read_linked_docs_hook), so test a change on such replies too.
NEVER_LINKED = {"agent_tasks__list", "user_tasks__list"}
VERB = r"(?:read|re-?read|open|review|approve|accept|reject|look at|go through)"
VERBS = rf"{VERB}(?: or {VERB})?"
GAP = r"(?:[^.?!;:\n]{0,90}?)"
WAITS = r"wait(?:s|ing)? for you"
DOC = r"(?<![\w/`.\-\[])[`*\"]*(?P<doc>(?-i:NAMES))[`*\"]*(?![\w/(\-]|\.\w|\])"  # NAMES: the docs' names. Not in a path, file name or longer word
ASKS_TO_OPEN = (
    rf"(?:^|[.!?:;,]\s+|\bplease |\band |\bthen |\bnext, |[-*] |\d\. |\*\*)(?:please |then |next, )?{VERBS}\b(?! (?:it|by)\b){GAP}{DOC}",
    rf"\b(?:do you|will you|would you|can you|could you) (?:still |now |also )?{VERBS}\b{GAP}{DOC}",
    rf"{DOC}{GAP}\b(?:is|are) (?:still |now |also )*(?:your next (?:page|doc)|next\b|waiting for you|ready for (?:you|your)|ready to read|on your list|yours to)",
    rf"\byour next (?:page|doc)\b{GAP}(?:is|:) {GAP}{DOC}",
    rf"\b(?:suggestions?|questions?|comments?)\b{GAP}\b(?:on|in) {GAP}{DOC}{GAP}\b(?:{WAITS}|for you to|(?:is|are) (?:still )?(?:open|yours))",
    rf"{DOC}{GAP}\b(?:suggestions?|questions?)\b{GAP}\b(?:{WAITS}|for you to {VERB})",
    rf"\byour list\b[^:.]{{0,40}}: (?:[^.]{{0,160}}, (?:then )?)?{DOC}",
    rf"\b(?:waiting for you|still open for you|for you to {VERB})\b{GAP}{DOC}",
)
DOESNT_ASK_TO_OPEN = re.compile(
    r"\b(no need to|don't need to|needn't|nothing for you|(?:not|isn't|aren't) (?:yet |still )?ready"
    rf"|(?:don't|do not) (?:yet )?{VERB}"
    r"|I(?:'ve| have|'ll| will| asked| read| opened|'m)|you(?:'ve| have) (?:already |just )?(?:read|accepted|approved|reviewed)"
    r"|once you|after you|when you(?:'ve| have)?|if you (?:want|like)|agents?|before you)\b",
    re.IGNORECASE,
)
REST = "no need to read the rest"  # said beside a request, so it doesn't take the request back
FENCED_OR_QUOTED = re.compile(r"```[\s\S]*?```|^>.*$", re.MULTILINE)
MARKDOWN_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
SENTENCE_END = re.compile(r"(?<=[.?!])\**\s+|\n")

Runner = Callable[..., subprocess.CompletedProcess]


def log_problem(state_folder: Path, problem: str) -> None:
    state_folder.mkdir(parents=True, exist_ok=True)
    with (state_folder / "errors.log").open("a", encoding="utf-8") as log:
        log.write(f"{datetime.now().isoformat(timespec='seconds')} {problem}\n")


def append_log_line(log_file: Path, entry: dict) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    # Private (0600), because it quotes replies. json.dumps escapes every line break inside a reply.
    with open(log_file, "a", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600)) as log:
        log.write(json.dumps(entry) + "\n")


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def read_log(log_file: Path) -> list[dict]:
    return [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()] if log_file.exists() else []


def replace_private_file(file: Path, text: str) -> None:
    """Write the file in one step, so that nobody reads half of it."""
    file.parent.mkdir(parents=True, exist_ok=True)
    # A temporary file is private (0600).
    with tempfile.NamedTemporaryFile("w", dir=file.parent, prefix=f".{file.name}.", delete=False, encoding="utf-8") as new_file:
        new_file.write(text)
    os.replace(new_file.name, file)


def revisions_that_blocked(agent: str, state_folder: Path) -> set[tuple[str, str]]:
    """Each (doc ID, revision) that has already blocked this agent, in any session."""
    blocks = [entry for entry in read_log(state_folder / BLOCKS_LOG) if entry["event"] == "block" and entry["agent"] == agent]
    return {(doc_id, revision) for entry in blocks for doc_id, revision in entry.get("revisions", {}).items() if revision}


def log_block_ending(hook_input: dict, agent: str, cold_read_snapshots_folder: Path, state_folder: Path) -> None:
    """Log how this session's last block for a cold read ended, if that isn't logged yet."""

    def last_entry(log_name: str) -> dict | None:
        return next((entry for entry in reversed(read_log(state_folder / log_name)) if entry["session_id"] == hook_input["session_id"]), None)

    block, reminder = last_entry(BLOCKS_LOG), last_entry(LINK_REMINDERS_LOG)
    if block is None or block["event"] != "block":
        return  # another Stop hook made Claude Code continue, or this one did only for a missing link
    blocked_at = datetime.fromisoformat(block["at"])
    if reminder and datetime.fromisoformat(reminder["at"]) > blocked_at:
        return  # this answers a later stop, only for a missing link. A stop for both has the same time in both logs
    answer = hook_input.get("last_assistant_message") or ""

    def ending(doc_id: str) -> str:
        cold_read_snapshot_file = cold_read_snapshots_folder / f"{doc_id}.json"
        if not cold_read_snapshot_file.exists():
            return "not_read"
        snapshot = json.loads(cold_read_snapshot_file.read_text(encoding="utf-8"))
        read_at = max(datetime.fromisoformat(snapshot[name]) for name in ("read_at", "changed_paragraphs_cold_read_at") if name in snapshot)
        return "cold_read" if read_at >= blocked_at.replace(microsecond=0) else "not_read"  # both have whole seconds

    docs = {doc_id: ending(doc_id) for doc_id in block["docs"]}
    ending_entry = {"at": utc_now(), "event": "ending", "session_id": hook_input["session_id"], "agent": agent, "docs": docs, "answer": answer[:500]}
    append_log_line(state_folder / BLOCKS_LOG, ending_entry)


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


def reads_without_their_fixes(snapshot: dict, session_id: str) -> tuple[bool, bool]:
    """Whether this session made the cold_read_snapshot's last read of the whole doc, and whether its last read of the changed paragraphs,
    in each case only if the fixes made from that read aren't included yet. plain_text_masters_export goes by this too.
    """
    read_whole = snapshot.get("session_id") == session_id and not snapshot.get("fixes_included")
    read_changed_paragraphs = snapshot.get("changed_paragraphs_cold_read_session_id") == session_id and not snapshot.get(
        "changed_paragraphs_cold_read_fixes_included"
    )
    return read_whole, read_changed_paragraphs


def include_fixes_in_cold_read_snapshots(session_id: str, cold_read_snapshots_folder: Path, check: Callable[..., dict]) -> None:
    """Move each cold_read_snapshot of a read this session ran on to the doc's text after the session's fixes, once per read."""
    for cold_read_snapshot_file in sorted(cold_read_snapshots_folder.glob("*.json")):
        snapshot = json.loads(cold_read_snapshot_file.read_text(encoding="utf-8"))
        read_whole, read_changed_paragraphs = reads_without_their_fixes(snapshot, session_id)
        if not (read_whole or read_changed_paragraphs):
            continue
        result = check(snapshot["doc_id"], ("--with_text",))
        # If the check failed (it is logged), the text that was read stands, so no later change is taken for a fix.
        has_text = result["output_state"] in ("current", "changed_a_little", "changed")
        if has_text and "text_at_changed_paragraphs_cold_read" in snapshot:  # after a read of the whole doc too: what counts as read there counts as read here
            snapshot["text_at_changed_paragraphs_cold_read"] = result["text"]
        if read_changed_paragraphs:
            snapshot["changed_paragraphs_cold_read_fixes_included"] = True
        if read_whole:
            snapshot["fixes_included"] = True
            if has_text:
                snapshot["text"] = result["text"]
            if snapshot.get("full_read_session_id") == session_id:
                del snapshot["full_read_session_id"]
                if has_text:
                    snapshot |= {"full_read_text": result["text"], "full_read_fingerprint": result.get("fingerprint")}
        replace_private_file(cold_read_snapshot_file, json.dumps(snapshot, indent=1, ensure_ascii=False) + "\n")


def asks_to_read(line: str) -> bool:
    """Whether a line says read, reread, ready or "please review", other than in "cold read" or after a "not".

    A line that mentions a suggestion doesn't count: there the user is asked to accept or reject it, not to read the doc.
    """
    words = SAYS_NOT_TO_READ.sub("", LINK_TARGET.sub("", line))
    return "suggestion" not in line.lower() and bool(ASKS_TO_READ.search(words))


def docs_linked_for_reading(reply: str) -> list[str]:
    """The ID of each doc linked on a line that asks the user to read it."""
    return list(dict.fromkeys(doc_id for line in reply.splitlines() if asks_to_read(line) for doc_id in DOC_LINK.findall(line)))


def read_titles_list(file: Path) -> tuple[str, dict[str, str]] | None:
    """When a list of titles was saved, and the ID of each of our docs in it by the doc's name, or None if the file is missing.

    A name that several docs share is left out, because nobody can tell which of them a reply means.
    """
    try:
        kept = json.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:  # nn-gdocs can delete it at any time
        return None
    uses = Counter(kept["docs"].values())
    names = {title for title in uses if uses[title] == 1 and (("_" in title and " " not in title) or title == "AGENTS")}
    return kept["saved_at"], {title: doc_id for doc_id, title in kept["docs"].items() if title in names}


def read_doc_ids(titles_folder: Path, copy: Path) -> dict[str, str]:
    """The ID of each of our docs by its name, from the newest list of titles that nn-gdocs keeps, however old it is, or else from our copy of the last one.

    nn-gdocs deletes its list whenever a doc is created, renamed or trashed, so each list that is found replaces the copy.
    """
    kept = [(titles[0], file) for file in titles_folder.glob("*.json") if (titles := read_titles_list(file))]
    if kept:
        text = max(kept)[1].read_text(encoding="utf-8")
        if not (copy.exists() and copy.read_text(encoding="utf-8") == text):
            replace_private_file(copy, text)
    titles = read_titles_list(copy)
    return titles[1] if titles else {}


def without_links(text: str) -> str:
    return MARKDOWN_LINK.sub("LINKED", text)


def straighten(reply: str) -> str:
    return reply.replace("\\_", "_").replace("\u2019", "'")


def find_docs_without_link(reply: str, names: Collection[str]) -> dict[str, list[str]]:
    """The docs of these names that the reply asks the user to open and links nowhere, each with the sentences that ask for it."""
    text = straighten(reply)
    present = sorted((name for name in names if name in text), key=len, reverse=True)  # the longest first, because one name can hold another
    body = FENCED_OR_QUOTED.sub("", text)
    if not present or re.search(r"https?://docs\.google", MARKDOWN_LINK.sub("", body)):
        return {}  # nobody can tell which doc a bare address is
    linked_words = " ".join(re.findall(r"\[([^\]]+)\]\(", body))
    any_name = "|".join(map(re.escape, present))
    patterns = [re.compile(pattern.replace("NAMES", any_name), re.IGNORECASE) for pattern in ASKS_TO_OPEN]
    found: dict[str, list[str]] = {}
    for sentence in SENTENCE_END.split(without_links(body)):
        tested = re.sub(rf"^.*?(?={REST})", "", sentence) if "linked only so that you can" in sentence else sentence
        if DOESNT_ASK_TO_OPEN.search(re.sub(any_name, "DOC", tested).replace(REST, "")):  # a name can hold a word such as agents
            continue
        for name in dict.fromkeys(match["doc"] for pattern in patterns for match in pattern.finditer(sentence)):
            if name not in linked_words and name not in NEVER_LINKED:
                found.setdefault(name, []).append(sentence.strip())
    return found


def is_asked_to_read(reply: str, sentences: list[str]) -> bool:
    """Whether a line of the reply that has one of these sentences asks the user to read, as docs_linked_for_reading tells it of a linked doc."""
    return any(asks_to_read(line) and any(sentence in without_links(straighten(line)) for sentence in sentences) for line in reply.splitlines())


def describe_due_doc(doc_id: str, result: dict) -> str:
    """One line of the list in the message: the doc, why it is due, and the read that it needs."""
    whole_read = "It needs a cold read of the whole doc: run the /cold-read skill on it"
    needs = {
        "never": f"no cold read on record. {whole_read}",
        "changed": f"more than 100 words changed since its last cold read. {whole_read}",
        "changed_a_little": f"more than 10 words changed that no reader has seen. It needs only a read of the changed paragraphs: run {CHANGED_PARAGRAPHS_COMMAND} {doc_id}",
    }
    return f'- "{result.get("title") or doc_id}" ({doc_id}): {needs[result["output_state"]]}'


def block_reason_or_none(
    hook_input: dict,
    project_dir: Path,
    worktrees_folder: Path,
    cold_read_snapshots_folder: Path,
    state_folder: Path,
    titles_folder: Path,
    nn_gdocs_bin: Path,
    runner: Runner,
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

    keeps_snapshots = cold_read_snapshots_folder.is_dir()
    if keeps_snapshots:
        include_fixes_in_cold_read_snapshots(hook_input["session_id"], cold_read_snapshots_folder, check)
    if hook_input.get("stop_hook_active"):
        if keeps_snapshots:
            log_block_ending(hook_input, project_dir.name, cold_read_snapshots_folder, state_folder)
        return None
    reply = hook_input.get("last_assistant_message") or ""
    doc_ids = read_doc_ids(titles_folder, state_folder / "doc_titles.json")
    unlinked = find_docs_without_link(reply, doc_ids)
    due = {}
    if keeps_snapshots:
        to_read = [*docs_linked_for_reading(reply), *(doc_ids[name] for name, sentences in unlinked.items() if is_asked_to_read(reply, sentences))]
        due = find_due_docs(list(dict.fromkeys(to_read)), project_dir.name, state_folder, check)
    logged = {"at": utc_now(), "session_id": hook_input["session_id"], "agent": project_dir.name}
    reasons = []
    if due:
        reasons.append(read_reason(REASON_FILE).format(docs="\n".join(describe_due_doc(*doc) for doc in due.items())))
        docs = {doc_id: result["output_state"] for doc_id, result in due.items()}
        revisions = {doc_id: result.get("revision_id") for doc_id, result in due.items()}
        append_log_line(state_folder / BLOCKS_LOG, {**logged, "event": "block", "docs": docs, "revisions": revisions})
    if unlinked:
        links = "\n".join(f"[{name}](https://docs.google.com/document/d/{doc_ids[name]}/edit)" for name in unlinked)
        reasons.append(read_reason(MISSING_LINK_REASON_FILE).format(links=links))
        sentences = list(dict.fromkeys(sentence for asking in unlinked.values() for sentence in asking))
        append_log_line(state_folder / LINK_REMINDERS_LOG, {**logged, "docs": {doc_ids[name]: name for name in unlinked}, "sentences": sentences})
    return "\n\n".join(reasons) or None


def read_reason(file: Path) -> str:
    return file.read_text(encoding="utf-8").removesuffix("\n")


def find_due_docs(doc_ids: list[str], agent: str, state_folder: Path, check: Callable[..., dict]) -> dict[str, dict]:
    """check_cold_read's result for each of the docs that is due for a cold read and hasn't stopped this agent at the same revision."""
    if not doc_ids:
        return {}
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL_CHECKS) as pool:
        checks = dict(zip(doc_ids, pool.map(check, doc_ids), strict=True))
    blocked_before = revisions_that_blocked(agent, state_folder)
    return {
        doc_id: result
        for doc_id, result in checks.items()
        if result["output_state"] in ("never", "changed", "changed_a_little")
        and not LIST_TITLE.search(result.get("title") or "")
        and (doc_id, result.get("revision_id")) not in blocked_before
    }


def main(stdin=sys.stdin, stdout=sys.stdout, environ=os.environ, home: Path | None = None, runner: Runner = subprocess.run) -> int:
    home = home or Path.home()
    cold_read_snapshots_folder = home / ".local" / "state" / "nn-agents" / "cold_reads"
    state_folder = cold_read_snapshots_folder.with_name("cold_read_linked_docs_hook")
    titles_folder = home / ".local" / "state" / "nn-gdocs" / "doc-titles"
    nn_gdocs_bin = home / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"
    try:
        hook_input = json.load(stdin)
        project_dir = Path(environ.get("CLAUDE_PROJECT_DIR") or hook_input.get("cwd") or "")
        reason = block_reason_or_none(
            hook_input, project_dir, home / "NN-worktrees", cold_read_snapshots_folder, state_folder, titles_folder, nn_gdocs_bin, runner
        )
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
