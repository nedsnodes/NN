"""Have documentation-expert look for problems in changed docs, and post them as comments on the Google Docs.

Usage (on ned-box):
    uv run --project ~/NN python -m nn.PIA.prose_info.documentation_expert.documentation_expert_check [--dry-run | --apply]
        [--since COMMIT] [--home FOLDER] [--config FILE] [--account NAME] [--nn-gdocs-bin PROGRAM]

A discarded fork of the expert's warm session compares what changed since the last check with everything else it has read.
The model only finds problems. Code drops a finding whose quotes aren't in the files the expert read, that was reported
before, or whose quotes have changed in the live Google Docs, and posts the rest. Without --apply it asks the expert too,
but posts, sends and records nothing.

The promises are in prose_info__contract, section 11. Output is one JSON object on stdout: output_state "checked" or
"current" (exit 0), "busy" (exit 1) or "error" (exit 2).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NoReturn

from nn.agent_systems.agent_session_fork import AgentSessionForkError, fork_agent_session
from nn.agent_systems.named_agents.named_agent_message_wake_hook import WakePaths, is_named_agent
from nn.agent_systems.named_agents.send_named_agent_message import TOOL_NAME as SEND_TOOL_NAME
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.PIA.prose_info.doc_header_sweep.doc_header_sweep import OWNER_RE, normalize_agent_name
from nn.PIA.prose_info.docs_export.docs_export import DEFAULT_CONFIG_PATH, DRIVE_ONLY_SUFFIX, DocsExportError, load_export_config, resolve_nn_gdocs_bin
from nn.PIA.prose_info.documentation_expert.documentation_expert_shared import (
    DOCUMENTATION_EXPERT_CHECK_PROMPT_FILE,
    DOCUMENTATION_EXPERT_CONFIG,
    EXPERT_ENVIRONMENT,
    DocumentationExpertError,
    DocumentationExpertPaths,
    Runner,
    build_claude_arguments,
    fingerprint_expert,
    has_compact_boundary,
    hold_lock,
    list_changed_corpus_files,
    list_corpus_files,
    normalize_for_match,
    price_new_model_calls,
    read_documentation_expert_prompt,
    read_file_at_commit,
    read_state,
    run_git,
    write_file_atomically,
)

DOCUMENTATION_EXPERT_CHECK_TOOL_NAME = "documentation_expert_check"
DOCUMENTATION_EXPERT_CHECK_COMMAND = f"uv run --project ~/NN python -m nn.PIA.prose_info.documentation_expert.{DOCUMENTATION_EXPERT_CHECK_TOOL_NAME}"
DOCUMENTATION_EXPERT_CHECK_EXIT_CODES = {"checked": 0, "current": 0, "busy": 1}
CHECK_TIMEOUT_S = 600
NN_GDOCS_TIMEOUT_S = 120
MAX_FINDINGS = 5
MAX_DIFF_BYTES = 300_000
MAX_TRIES = 3
REPEAT_AFTER = timedelta(days=60)
FINDING_TEXTS = ("doc", "quote", "other_doc", "other_quote", "problem", "fix")
STATUSES = ("waiting", "posted", "messaged", "dropped", "failed")
_LINK_RE = re.compile(r"\[([^\[\]]*)\]\([^()\s]*\)")
_CELL_BORDER_RE = re.compile(r"(?<!\\)\|")
_LINE_MARK_RE = re.compile(r"^(?:(?:#+|[-*]|\d+\.)\s+)+")
_SUGGESTION_RE = re.compile(r"\[[+-]SUGGESTED_(INS|DEL):(.*?)\]", re.DOTALL)
_EMPHASIS_RE = re.compile(r"(?<!\\)(?:\*+|`)|</?(?:strong|em)>")
_CONFIG = DOCUMENTATION_EXPERT_CONFIG

Finding = dict[str, Any]


class _FailedCheckError(DocumentationExpertError):
    """The expert was asked and gave no usable list of findings."""


# --- Finding a quote in a live Google Doc ---


def show_links_as_text(text: str) -> str:
    return _LINK_RE.sub(r"\1", text)


def split_quote(quote: str) -> list[list[tuple[str, bool]]]:
    """The quote's lines as a reader of the Google Doc sees them, without what the export to Markdown added.

    A line is a list of table cells, each with whether it is a whole cell: one that the quote starts or ends with may be cut off.
    """
    lines = []
    for line in show_links_as_text(_EMPHASIS_RE.sub("", quote)).replace(DRIVE_ONLY_SUFFIX, "").splitlines():
        cells = [cell.replace("\\", "").strip() for cell in _CELL_BORDER_RE.split(line)]
        if len(cells) == 1:  # nn-gdocs shows a list item without its number, but a table cell may start with one of its own
            cells = [_LINE_MARK_RE.sub("", cells[0]).strip()]
        with_words = [(cell, 0 < index < len(cells) - 1) for index, cell in enumerate(cells) if re.search(r"\w", cell)]
        if with_words:
            lines.append(with_words)
    return lines


def find_in_live_text(piece: str, live_text: str, *, whole_cell: bool = False) -> str | None:
    """The live text's own spelling of piece, or None. A 5 isn't found in 15, or, as a whole cell, in "5 or 10"."""

    def pattern(word: str) -> str:
        # split_quote took every * out, and some of them, as in ~/NN-worktrees/*, are the doc's own.
        return r"\**".join("['‘’]" if c in "'‘’" else '["“”]' if c in '"“”' else re.escape(c) for c in word)

    words = r"\**\s[\s*]*".join(pattern(word) for word in piece.split())
    start = r"\|[\s*]*" if whole_cell else r"(?<!\w)" if re.match(r"\w", piece) else ""
    end = r"[\s*]*\|" if whole_cell else r"(?!\w)" if re.search(r"\w$", piece) else ""
    match = re.search(f"{start}({words}){end}", live_text, re.IGNORECASE)
    return match.group(1) if match else None


def find_longest_match(quote: str, text: str) -> str | None:
    """The quote's longest line or cell as text spells it; None if any part of the quote isn't there."""
    lines = text.replace("\\|", "|").split("\n")
    found: list[str] = []
    for cells in split_quote(quote):
        # All cells must be in one line: a value that was corrected in this row may still stand in another.
        places = ([find_in_live_text(cell, line, whole_cell=whole) for cell, whole in cells] for line in lines)
        place = next((words for words in places if all(words)), None)
        if place is None:
            return None
        found.extend(place)
    return max(found, key=len, default=None)


def find_anchor(quote: str, live_text: str) -> str | None:
    """The words to attach a comment to; None if the quote isn't in the doc, neither without its pending suggestions nor with them applied."""
    plain = show_links_as_text(live_text)
    match = find_longest_match(quote, _SUGGESTION_RE.sub("\0", plain))
    if match:
        return match
    # The export to Git holds the pending suggestions as if they were accepted.
    broken = _SUGGESTION_RE.sub(lambda m: m[2] if m[1] == "INS" else "\0", plain)
    match = find_longest_match(quote, broken.replace("\0", ""))
    if match is None:
        return None
    # nn-gdocs can't attach a comment across a pending deletion, so take the longest part without one.
    words = match.split()
    parts = (" ".join(words[start : start + size]) for size in range(len(words), 0, -1) for start in range(len(words) - size + 1))
    return next((found for part in parts if (found := find_in_live_text(part, broken))), None)


# --- The run ---


@dataclass
class _Check:
    """One run: what it works with, and the findings so far."""

    paths: DocumentationExpertPaths
    run: Runner
    environment: Mapping[str, str]
    now: datetime
    apply: bool
    agents_config: Path
    gdocs_command: list[str]
    doc_ids: dict[str, str]  # by path in the repo
    output: dict[str, Any]
    findings: list[Finding] = field(default_factory=list)  # every finding ever, as in findings.json
    handled: list[Finding] = field(default_factory=list)  # those of this run
    live_docs: dict[str, dict[str, Any]] = field(default_factory=dict)

    def save(self) -> None:
        if self.apply:
            write_file_atomically(self.paths.findings_file, json.dumps(self.findings, indent=1, ensure_ascii=False) + "\n")
            self.output["changed"] = True

    def call_gdocs(self, arguments: list[str]) -> subprocess.CompletedProcess:
        return self.run([*self.gdocs_command, *arguments], capture_output=True, text=True, timeout=NN_GDOCS_TIMEOUT_S)

    def read_live_doc(self, path: str, *, again: bool = False) -> dict[str, Any]:
        """nn-gdocs read of the Google Doc of path, once a run unless again."""
        doc_id = self.doc_ids[path]
        if again or doc_id not in self.live_docs:
            self.live_docs.pop(doc_id, None)
            try:
                done = self.call_gdocs(["read", doc_id, "--include-closed"])
                doc = json.loads(done.stdout) if done.returncode == 0 else None
            except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as error:
                raise DocumentationExpertError(f"nn-gdocs couldn't read {path}: {type(error).__name__}: {error}") from error
            if not isinstance(doc, dict) or not isinstance(doc.get("text"), str):
                raise DocumentationExpertError(f"nn-gdocs couldn't read {path} (exit {done.returncode}): {(done.stderr or done.stdout).strip()[:400]}")
            self.live_docs[doc_id] = doc
        return self.live_docs[doc_id]

    def find_owner(self, path: str) -> str:
        if path in self.doc_ids:
            doc = self.read_live_doc(path)
            match = OWNER_RE.search(show_links_as_text(doc.get("header_before_first_hr") or doc["text"][:2000]))
            if match and is_named_agent(owner := normalize_agent_name(match.group(1)), self.agents_config):
                return owner
        return _CONFIG.manager


def read_json_file(path: Path, kind: type) -> Any:
    """The file's content, or an empty one if there is no file."""
    if not path.exists():
        return kind()
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise DocumentationExpertError(f"{path} can't be read ({error}). Tell prose_info_manager, who restores it; nothing was posted") from error
    if not isinstance(content, kind) or (
        kind is list and not all(isinstance(item, dict) and {"id", "doc", "quote", "status"} <= item.keys() for item in content)
    ):
        raise DocumentationExpertError(f"{path} doesn't hold what this tool wrote. Tell prose_info_manager, who restores it; nothing was posted")
    return content


def parse_findings(answer: object) -> list[Finding]:
    """The expert's list of findings, checked; raises _FailedCheckError if it isn't one."""
    raw = answer.get("answer") if isinstance(answer, dict) else None
    if not isinstance(raw, str):
        raise _FailedCheckError("the expert gave no structured answer")
    try:
        found = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip()))
    except json.JSONDecodeError as error:
        raise _FailedCheckError(f"the expert's answer isn't a JSON list of findings ({error}): {raw[:200]!r}") from error
    if not isinstance(found, list):
        raise _FailedCheckError(f"the expert's answer isn't a list of findings: {raw[:200]!r}")
    for item in found:
        texts_missing = not isinstance(item, dict) or any(not isinstance(item.get(key), str) or not item[key].strip() for key in FINDING_TEXTS)
        if texts_missing or not isinstance(item.get("broken_now"), bool):
            raise _FailedCheckError(f"a finding of the expert lacks a field: {json.dumps(item, ensure_ascii=False)[:300]}")
    return [{key: item[key] for key in (*FINDING_TEXTS, "broken_now")} for item in found[:MAX_FINDINGS]]


def build_check_prompt(check: _Check, old: str, new: str, changed: list[tuple[str, str]]) -> str:
    files = [path for _, path in changed]
    changes = run_git(check.paths, ["diff", "--no-renames", "-U1", old, new, "--", *files], check.run)
    if len(changes.encode()) > MAX_DIFF_BYTES:
        changes = "The diff is too long to show. You hold the new text of each changed file (A added, M changed, D deleted):\n"
        changes += "\n".join(f"{status} {path}" for status, path in changed)
    recent = [f for f in check.findings if f["status"] != "dropped" and datetime.fromisoformat(f["found_at"]) > check.now - REPEAT_AFTER]
    earlier = "\n".join(json.dumps({key: f[key] for key in ("doc", "quote", "problem")}, ensure_ascii=False) for f in recent)
    return read_documentation_expert_prompt(DOCUMENTATION_EXPERT_CHECK_PROMPT_FILE, earlier=earlier or "(none)", changes=changes)


def ask_for_findings(check: _Check, state: dict, prompt: str) -> list[Finding]:
    """Ask a fork of the warm session, and delete its transcript."""
    source = check.paths.transcript(state["warm_session_id"])
    if not source.is_file():
        raise DocumentationExpertError(f"the warm session's transcript {source} is missing; run {_CONFIG.refresh_command} --rebuild")
    if has_compact_boundary(source):
        raise DocumentationExpertError(f"Claude Code compacted the warm session; run {_CONFIG.refresh_command}")
    check.output["asked"] = True
    fork: dict[str, Any] = {"warnings": [], "reasons": []}
    try:
        fork_state = fork_agent_session(
            source,
            prompt,
            f"{_CONFIG.name}-check",
            check.paths.fork_paths(),
            fork,
            claude_arguments=build_claude_arguments(_CONFIG, state["model"]),
            cwd=check.paths.home,
            timeout=CHECK_TIMEOUT_S,
            run=check.run,
            environment=check.environment,
        )
    except AgentSessionForkError as error:
        raise _FailedCheckError(f"the expert gave no answer ({error})") from error
    transcript = check.paths.transcript(fork["fork_session_id"]) if fork.get("fork_session_id") else None
    if transcript is not None and transcript.is_file():
        check.output["cost_usd"] = price_new_model_calls(transcript, source)
        compacted = has_compact_boundary(transcript)
        transcript.unlink()
        if compacted:
            raise _FailedCheckError("Claude Code compacted the expert's copy, so it judged from a summary of the docs")
    if fork_state != "forked":
        raise _FailedCheckError(f"the expert's copy failed ({'; '.join(fork['reasons'])})")
    return parse_findings(fork.get("structured_output"))


def why_dropped(check: _Check, finding: Finding, commit: str, corpus_files: set[str], earlier: list[Finding]) -> str | None:
    """not_in_files or repeat, which need no Google Doc; or None."""
    for doc_key, quote_key in (("doc", "quote"), ("other_doc", "other_quote")):
        quote = normalize_for_match(finding[quote_key])
        if (
            finding[doc_key] not in corpus_files
            or not quote
            or quote not in normalize_for_match(read_file_at_commit(check.paths, commit, finding[doc_key], check.run))
        ):
            return "not_in_files"
    quote = normalize_for_match(finding["quote"])
    for other in earlier:
        if other["status"] == "dropped":  # nobody was told, so it must not hide a later finding
            continue
        other_quote = normalize_for_match(other["quote"])
        if other["doc"] == finding["doc"] and other_quote and (quote in other_quote or other_quote in quote):
            return "repeat"
    return None


def find_new_findings(check: _Check, state: dict, old: str, new: str, changed: list[tuple[str, str]]) -> None:
    """Ask the expert about the changes, and record its findings, before anything is posted."""
    corpus_files = set(list_corpus_files(check.paths, _CONFIG, new, check.run))
    for finding in ask_for_findings(check, state, build_check_prompt(check, old, new, changed)):
        finding["doc"], finding["other_doc"] = (finding[key].strip().removeprefix("./") for key in ("doc", "other_doc"))
        why = why_dropped(check, finding, new, corpus_files, check.findings)
        key = f"{finding['doc']}\n{normalize_for_match(finding['quote'])}\n{check.now.isoformat()}"
        finding.update(
            id=hashlib.sha256(key.encode()).hexdigest()[:10],
            found_at=check.now.isoformat(timespec="seconds"),
            corpus_commit=new,
            status="dropped" if why else "waiting",
            tries=0,
        )
        if why:
            finding["why"] = why
        check.findings.append(finding)
        check.handled.append(finding)


# --- Posting ---


def name_finding(finding: Finding) -> str:
    """What a comment says about where it comes from, and what find_posted_comment looks for."""
    return f"Found by documentation-expert, finding {finding['id']}"


def build_comment(finding: Finding) -> str:
    other = "This doc also says" if finding["other_doc"] == finding["doc"] else f"{Path(finding['other_doc']).stem} says"
    return (
        f"{finding['owner']}: {' '.join(finding['problem'].split())}\n{other}: “{' '.join(show_links_as_text(finding['other_quote'].replace(chr(92), '')).split())}”\n"
        f"Suggested fix: {' '.join(finding['fix'].split())}\n"
        f"({name_finding(finding)}. Please fix it and reply Done, or reply Declined with the reason, and resolve this thread.)"
    )


def build_message(owner: str, findings: list[Finding]) -> str:
    listed = "\n".join(
        f"{number}. {f['doc']}: “{f['quote']}”\n   Problem: {f['problem']}\n   It conflicts with {f['other_doc']}: “{f['other_quote']}”\n   Suggested fix: {f['fix']}"
        for number, f in enumerate(findings, 1)
    )
    return (
        f"documentation-expert found {len(findings)} problem(s) for {owner} in the docs. Please check each and fix it, or have its owner do so, today if you can.\n"
        f"{listed}\nIf a finding is wrong, tell prose_info_manager why. Otherwise no reply is needed."
    )


def note_failure(check: _Check, finding: Finding, reason: str, *, final: bool = False) -> None:
    finding["tries"] += 1
    if final or finding["tries"] >= MAX_TRIES:
        finding.update(status="failed", why=reason)
    todo = "It won't be tried again; tell prose_info_manager" if finding["status"] == "failed" else "The next run with --apply tries it again"
    check.output["reasons"].append(f"finding {finding['id']} on {finding['doc']} wasn't delivered: {reason}. {todo}.")


def check_live_docs(check: _Check, finding: Finding) -> str | None:
    """Drop the finding if a quote has changed in its Google Doc. Sets its owner, and returns the words to attach a comment to."""
    anchor = None
    for doc_key, quote_key in (("doc", "quote"), ("other_doc", "other_quote")):
        if finding[doc_key] not in check.doc_ids:
            continue
        found = find_anchor(finding[quote_key], check.read_live_doc(finding[doc_key])["text"])
        if found is None:
            finding.update(status="dropped", why="changed_in_live_doc")
            return None
        anchor = found if doc_key == "doc" else anchor
    finding["owner"] = check.find_owner(finding["doc"])
    return anchor


def find_posted_comment(doc: dict[str, Any], finding: Finding) -> str | None:
    """The ID of this account's comment about this finding."""
    for comment in doc.get("comments") or []:
        post = comment.get("headPost") or {}
        if (post.get("author") or {}).get("me") is True and name_finding(finding) in str(post.get("content") or ""):
            return comment.get("commentId")
    return None


def post_comment(check: _Check, finding: Finding, anchor: str) -> None:
    """Post the finding, and believe only a new read of the doc, so that a run cut short or an unclear result never leads to a second comment."""
    doc_id, text = check.doc_ids[finding["doc"]], build_comment(finding)
    comment_id = find_posted_comment(check.read_live_doc(finding["doc"]), finding)
    if comment_id is None:
        try:
            # The quote may occur more than once; the first place is good enough for a comment.
            done = check.call_gdocs(["comment", doc_id, "--quote", anchor, "--occurrence", "1", "--text", text])
            said = f"nn-gdocs comment exit {done.returncode}: {(done.stderr or done.stdout).strip()[:400]}"
        except (OSError, subprocess.TimeoutExpired) as error:
            said = f"nn-gdocs comment: {type(error).__name__}: {error}"
        try:
            comment_id = find_posted_comment(check.read_live_doc(finding["doc"], again=True), finding)
        except DocumentationExpertError as error:
            note_failure(check, finding, f"{said}; and then {error}, so it may be there")
            return
        if comment_id is None:
            note_failure(check, finding, f"the comment isn't in the doc ({said})")
            return
    finding.update(status="posted", comment_id=comment_id, url=f"https://docs.google.com/document/d/{doc_id}/edit")


def deliver(check: _Check, waiting: list[Finding]) -> None:
    """Check the findings against the live docs, and with --apply post or send them; each result is recorded at once."""
    to_message: dict[str, list[Finding]] = {}
    for finding in waiting:
        try:
            anchor = check_live_docs(check, finding)
        except DocumentationExpertError as error:
            note_failure(check, finding, str(error))
            check.save()
            continue
        if finding["status"] == "waiting" and (finding["broken_now"] or anchor is None):
            to_message.setdefault(finding["owner"], []).append(finding)
        elif finding["status"] == "waiting" and check.apply:
            post_comment(check, finding, anchor)
        check.save()
    for owner, findings in to_message.items() if check.apply else ():
        outcome = run_send_named_agent_message(DOCUMENTATION_EXPERT_CHECK_TOOL_NAME, owner, build_message(owner, findings), check.run)
        for finding in findings:
            if outcome.reached:
                finding["status"] = "messaged"
            else:  # exit 1 means that it was surely not sent
                note_failure(check, finding, outcome.problem or "", final=not (outcome.problem or "").startswith(f"{SEND_TOOL_NAME} exit 1:"))
        check.save()


def check_documentation(check: _Check, since: str | None) -> str:
    """Fill output and return its output_state; the caller holds the check lock."""
    output, paths = check.output, check.paths
    check.findings = read_json_file(paths.findings_file, list)
    record = read_json_file(paths.checks_file, dict)
    state = read_state(paths, _CONFIG)
    if state is None:
        raise DocumentationExpertError(f"documentation-expert has no session yet; run {_CONFIG.refresh_command}")
    if state.get("compacted_at_build"):
        raise DocumentationExpertError(_CONFIG.corpus_too_big)
    if state["fingerprint"] != fingerprint_expert(_CONFIG, state["model"]):
        raise DocumentationExpertError(
            f"documentation-expert's session was built with other instructions or another reading list; run {_CONFIG.refresh_command}"
        )

    old = run_git(paths, ["rev-parse", "--verify", f"{since}^{{commit}}"], check.run).strip() if since is not None else record.get("checked_commit")

    def save_record(**fields: object) -> None:
        if since is not None:  # an ordinary run still checks everything after its own last commit, so that no change is skipped
            return
        output["changed"] = True
        if check.apply:
            write_file_atomically(paths.checks_file, json.dumps({**record, **fields}, indent=1) + "\n")

    waiting = [finding for finding in check.findings if finding["status"] == "waiting"]
    check.handled.extend(waiting)
    deliver(check, waiting)

    new = state["corpus_commit"]
    output.update(from_commit=old, to_commit=new)
    if not old or old == new:
        if not old:
            save_record(checked_commit=new, failed_tries=0)
        return "checked" if waiting else "current"
    changed = list_changed_corpus_files(paths, _CONFIG, old, new, check.run)
    if not changed:
        save_record(checked_commit=new, failed_tries=0)
        return "checked" if waiting else "current"
    try:
        find_new_findings(check, state, old, new, changed)
    except _FailedCheckError as error:
        if since is not None:  # the record may already be past these changes, so an ordinary run wouldn't try them again
            raise DocumentationExpertError(f"{error}. To try these changes again, run the same command with --since {old}") from error
        if not check.apply:
            raise
        tries = int(record.get("failed_tries") or 0) + 1
        if tries < MAX_TRIES:
            save_record(failed_tries=tries)
            raise DocumentationExpertError(f"{error}. The next run with --apply tries these changes again") from error
        save_record(checked_commit=new, failed_tries=0)
        raise DocumentationExpertError(
            f"{error}. This was failure {tries} in a row, so these changes were given up. Tell prose_info_manager; "
            f"to check them after all, run {DOCUMENTATION_EXPERT_CHECK_COMMAND} --apply --since {old}"
        ) from error
    # The findings come first: if the run dies here, the next one asks again and drops the repeats.
    if len(check.handled) > len(waiting):
        check.save()
    save_record(checked_commit=new, failed_tries=0)
    check.live_docs.clear()  # the expert took minutes, and a doc may have changed meanwhile
    deliver(check, [finding for finding in check.handled if finding["status"] == "waiting" and finding not in waiting])
    return "checked"


# --- The command ---


class DocumentationExpertCheckArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"{DOCUMENTATION_EXPERT_CHECK_TOOL_NAME}: error: {message}\n")


def build_documentation_expert_check_parser() -> argparse.ArgumentParser:
    parser = DocumentationExpertCheckArgumentParser(
        prog=DOCUMENTATION_EXPERT_CHECK_COMMAND,
        allow_abbrev=False,
        description=(
            "Exit 0 if the changes to the docs were checked, 1 if another check is running, 2 if it could not finish. "
            "Asks documentation-expert, for about $0.40, what in the changed docs would mislead an agent, and with --apply posts it as comments."
        ),
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="ask the expert, but post, send and record nothing (default)")
    mode.add_argument("--apply", action="store_true", help="post the findings as comments, or send them, and record them")
    parser.add_argument("--since", metavar="COMMIT", help="check the changes after this commit (default: after the last check)")
    parser.add_argument("--home", type=Path, help="the expert's home folder (default: its own, in ~/.local/state/nn-agents)")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help=f"docs_export's config (default: {DEFAULT_CONFIG_PATH})")
    parser.add_argument("--account", "-a", help="nn-gdocs account (default: the config's)")
    parser.add_argument("--nn-gdocs-bin", help="path of nn-gdocs")
    return parser


def print_check_output(output: dict) -> int:
    for reason in output["reasons"]:
        print(f"{DOCUMENTATION_EXPERT_CHECK_TOOL_NAME}: {' '.join(reason.split())}", file=sys.stderr)
    json.dump(output, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return DOCUMENTATION_EXPERT_CHECK_EXIT_CODES.get(output["output_state"], 2)


def main(
    arguments: Sequence[str],
    paths: DocumentationExpertPaths | None = None,
    run: Runner = subprocess.run,
    environment: Mapping[str, str] = os.environ,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    agents_config: Path | None = None,
) -> int:
    args = build_documentation_expert_check_parser().parse_args(arguments)
    paths = paths or DocumentationExpertPaths(home=args.home or _CONFIG.home)
    output: dict[str, Any] = {"output_state": "error", "dry_run": not args.apply, "changed": False, "from_commit": None, "to_commit": None}
    output.update(asked=False, cost_usd=None, findings=[], counts=dict.fromkeys(STATUSES, 0), warnings=[], reasons=[])
    check: _Check | None = None
    try:
        config = load_export_config(args.config)
        check = _Check(
            paths=paths,
            run=run,
            environment={**environment, **EXPERT_ENVIRONMENT},
            now=now(),
            apply=args.apply,
            agents_config=agents_config or WakePaths().config,
            gdocs_command=[resolve_nn_gdocs_bin(args.nn_gdocs_bin), "--account", args.account or config.account],
            doc_ids={path: doc_id for doc_id, path in config.doc_export_map.items()},
            output=output,
        )
        with hold_lock(paths.check_lock_file) as held:
            if not held:
                output["output_state"] = "busy"
                output["reasons"].append(f"another check holds {paths.check_lock_file}; run this again when it has finished, in a few minutes")
                return print_check_output(output)
            state = check_documentation(check, args.since)
        output["output_state"] = "error" if output["reasons"] else state
    except (DocumentationExpertError, DocsExportError) as error:
        output["reasons"].append(f"{str(error).rstrip('.')}.")
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output["reasons"].append(f"unexpected {type(error).__name__}: {error}. Run it again once; if it fails the same way, tell prose_info_manager.")
    if check is not None:
        output["findings"] = check.handled
        output["counts"] = {status: sum(finding["status"] == status for finding in check.handled) for status in STATUSES}
        if not args.apply and check.handled:
            output["changed"] = True
    return print_check_output(output)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
