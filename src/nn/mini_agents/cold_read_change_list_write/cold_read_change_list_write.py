"""Cold-read one doc with reader mini-agents and write their findings as a change list of comments.

Usage:
    uv run python -m nn.mini_agents.cold_read_change_list_write (--doc DOC | --file PATH) --change-list-file OUT
        [--reader fast-clarify] [--reader defect-hunt] [--zero-context] [--account claude] [--model MODEL] [--dry-run]

--doc reads a Google Doc through nn-gdocs (as --account) and reviews its visible text: inline links keep only their
text and heading marks are dropped, because the change-list applier matches anchors against visible text. --file
reviews a local text file as it stands. Each --reader (default: fast-clarify) is one mini-agent cold read with the
cold-read recipe (src/nn/mini_agents/cold_read/), run in parallel. Their findings become
{"op": "comment", "doc": DOC, "find": ANCHOR, "text": COMMENT} changes, in document order, for nn-gdocs
change-list-apply; findings whose spans overlap are merged into one comment, and findings whose anchor is missing
from the text or occurs more than once are listed under unplaced instead.

By default each reader gets the Minimal-Context pack (the recipe's files: AGENTS.md, NN Glossary, NN Naming Rules).
--zero-context gives it no pack: the reader sees only the doc's text, and its prompt has the sentences about standing
context swapped for ones that say it has none (COLD_READ_ZERO_CONTEXT_SWAPS). Use it for docs that must work for an
agent with no other context, such as the pack's own docs.

Each reader's whole report is also written next to the change list, as OUT-STEM__READER__report.md, after the doc's
text with the sentence ids the reader saw. fast-clarify's report opens with its restatement of the doc, sentence by
sentence, so the author can check what the reader understood, even when the doc read clean.

The change list is raw: triage it (NN Prose Review__runbook) before applying it. Stdout is one JSON object.
Exit 0 if the doc read clean (no findings), 1 if findings were written to the change list, 2 on any error,
including a reader that failed or gave no findings list (a lost answer is never a clean read).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path

from nn.mini_agents.mini_agent_start.mini_agent_start import (
    MINI_AGENT_PACK_DIR,
    NN_GDOCS_DEFAULT_BIN,
    MiniAgentContextPack,
    MiniAgentStartError,
    _write_mini_agent_file_atomically,
    build_mini_agent_context_pack,
    check_mini_agent_model,
    read_mini_agent_recipe,
    run_mini_agent_job,
)

COLD_READ_CHANGE_LIST_WRITE_TOOL_NAME = "cold_read_change_list_write"
COLD_READ_CHANGE_LIST_WRITE_EXIT_CODES = {"clean": 0, "findings_listed": 1, "error": 2}
REPO_ROOT = Path(__file__).resolve().parents[4]
COLD_READ_DIR = REPO_ROOT / "src" / "nn" / "mini_agents" / "cold_read"
COLD_READ_RECIPE_FILE = COLD_READ_DIR / "cold_read__mini_agent_recipe.json"
COLD_READ_ANSWER_FORMAT_FILE = COLD_READ_DIR / "cold_read__answer_format__prompt.md"
COLD_READ_READERS = {
    "fast-clarify": COLD_READ_DIR / "cold_read__fast_clarify__prompt.md",
    "defect-hunt": COLD_READ_DIR / "cold_read__defect_hunt__prompt.md",
}
COLD_READ_ZERO_CONTEXT_SWAPS = {
    "fast-clarify": (
        (
            (
                "Before the document, read your standing context (AGENTS.md, the NN Glossary and NN Naming Rules): everyone who acts on the "
                "document has read them. Your context is deliberately minimal — that standing context and the document under review. Nothing "
                "else. Report findings only about the document under review, not about your standing context."
            ),
            (
                "You have no standing context: no repo, no glossary and no other docs. Your context is deliberately minimal — the document "
                "under review. Nothing else."
            ),
        ),
        ("that neither the NN Glossary nor plain English gives them", "that plain English does not give them"),
    ),
    "defect-hunt": (
        (
            (
                "your standing context (AGENTS.md, the NN Glossary and NN Naming Rules), which you read before the document, and the document "
                "under review. Nothing else. Report findings only about the document under review, not about your standing context."
            ),
            "the document under review, with no repo, no glossary and no other docs. Nothing else.",
        ),
        ("neither the target document nor your standing context provide", "the target document does not provide"),
        (
            "duplicates or conflicts with a definition in AGENTS.md or the NN Glossary — quote both definitions",
            "it also defines elsewhere with a different meaning — quote both definitions",
        ),
    ),
}
COLD_READ_ZERO_CONTEXT_PACK_TEXT = (
    "You are a mini-agent of kind cold-read. You have no standing context: no repo, no glossary and no other docs. "
    "Your task brief follows as the user message.\n"
)
COLD_READ_SENTENCE_ID_READERS = frozenset({"fast-clarify"})
SENTENCE_ID = re.compile(r"\[s\d+\]\s?")
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z`*\[(\"])")
INLINE_LINK = re.compile(r"\[([^\]\n]*)\]\((?:https?://|\./|mailto:)[^)\s]*\)")
HEADING_MARK = re.compile(r"^#{1,6} ", re.MULTILINE)
ANCHOR_TRIM = "\"'“”‘’`…. \n\t"

Runner = Callable[..., subprocess.CompletedProcess]
JobRunner = Callable[..., dict]


class ColdReadChangeListWriteError(ValueError):
    """An input (doc, file, reader, recipe) is unusable; the message says which and what to do."""


@dataclass(frozen=True)
class ColdReadTarget:
    text: str
    doc: str | None
    title: str
    revision_id: str | None


def visible_text_from_gdocs_read(text: str) -> str:
    """nn-gdocs read text with inline links reduced to their text and heading marks dropped (what the applier matches)."""
    return HEADING_MARK.sub("", INLINE_LINK.sub(r"\1", text))


def add_sentence_ids(text: str) -> str:
    """Prefix each sentence with [sN]: each non-blank line starts a sentence, and so does each split inside a line."""
    n, out = 0, []
    for line in text.splitlines():
        if not line.strip() or line.strip() == "---":
            out.append(line)
            continue
        tagged = []
        for piece in SENTENCE_SPLIT.split(line):
            n += 1
            tagged.append(f"[s{n}] {piece}")
        out.append(" ".join(tagged))
    return "\n".join(out) + "\n"


def clean_anchor(anchor: object) -> str:
    """The anchor without [sN] ids or surrounding quotes, ellipses and spaces; "" if it is not text."""
    return SENTENCE_ID.sub("", anchor).strip(ANCHOR_TRIM) if isinstance(anchor, str) else ""


def locate_anchor(anchor: str, text: str) -> tuple[int, int] | str:
    """The anchor's (start, end) in text when it occurs exactly once; otherwise why it can't be placed."""
    if not anchor:
        return "the anchor is empty"
    count = text.count(anchor)
    if count == 1:
        start = text.index(anchor)
        return start, start + len(anchor)
    if count == 0:
        return "the anchor is not in the text"
    return f"the anchor occurs {count} times"


def zero_context_prompt(reader: str, prompt: str) -> str:
    """The reader's prompt with each standing-context sentence swapped; a swap that no longer matches is an error, never skipped."""
    for old, new in COLD_READ_ZERO_CONTEXT_SWAPS[reader]:
        if prompt.count(old) != 1:
            raise ColdReadChangeListWriteError(
                f"--zero-context: the {reader} prompt no longer holds this text exactly once: {old[:60]!r}...; "
                "update COLD_READ_ZERO_CONTEXT_SWAPS to match the prompt (prose-review-manager owns both)"
            )
        prompt = prompt.replace(old, new)
    return prompt


def build_cold_read_zero_context_pack() -> MiniAgentContextPack:
    text = COLD_READ_ZERO_CONTEXT_PACK_TEXT
    return MiniAgentContextPack(text=text, sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())


def build_cold_read_brief(reader: str, target: ColdReadTarget, *, zero_context: bool = False) -> str:
    prompt = COLD_READ_READERS[reader].read_text(encoding="utf-8").rstrip()
    if zero_context:
        prompt = zero_context_prompt(reader, prompt)
    shown = add_sentence_ids(target.text) if reader in COLD_READ_SENTENCE_ID_READERS else target.text
    answer_format = COLD_READ_ANSWER_FORMAT_FILE.read_text(encoding="utf-8").rstrip()
    return f"{prompt}\n\n===== TARGET DOCUMENT: {target.title} =====\n{shown.rstrip()}\n===== END TARGET DOCUMENT =====\n\n{answer_format}\n"


def read_cold_read_target(args: argparse.Namespace, *, runner: Runner, nn_gdocs_bin: Path) -> ColdReadTarget:
    if args.file:
        try:
            text = args.file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise ColdReadChangeListWriteError(f"can't read --file {args.file}: {exc}") from exc
        if not text.strip():
            raise ColdReadChangeListWriteError(f"--file {args.file} is empty; there is nothing to cold-read")
        return ColdReadTarget(text=text, doc=None, title=args.file.name, revision_id=None)
    cmd = [str(nn_gdocs_bin), "--account", args.account, "read", args.doc]
    try:
        proc = runner(cmd, capture_output=True, text=True, timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ColdReadChangeListWriteError(f"nn-gdocs read {args.doc} failed to run: {exc}; check {nn_gdocs_bin} and try once more") from exc
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        data = None
    if proc.returncode != 0 or not isinstance(data, dict) or not isinstance(data.get("text"), str):
        tail = (proc.stderr.strip().splitlines() or ["(no stderr)"])[-1]
        raise ColdReadChangeListWriteError(
            f"nn-gdocs --account {args.account} read {args.doc} exited {proc.returncode}: {tail}; check the doc ID and that "
            f"`nn-gdocs --account {args.account} auth status` is ok"
        )
    return ColdReadTarget(
        text=visible_text_from_gdocs_read(data["text"]),
        doc=args.doc,
        title=str(data.get("title") or args.doc),
        revision_id=data.get("revision_id"),
    )


def cold_read_report_file(change_list_file: Path, reader: str) -> Path:
    """Where a reader's report goes: next to the change list, named after it."""
    resolved = change_list_file.resolve()
    return resolved.with_name(f"{resolved.stem}__{reader}__report.md")


def build_cold_read_report(reader: str, target: ColdReadTarget, reply: str) -> str:
    """The doc's text as the reader saw it (with sentence ids, for readers that get them), then the reader's whole reply."""
    shown = add_sentence_ids(target.text) if reader in COLD_READ_SENTENCE_ID_READERS else target.text
    return f"# Cold read ({reader}) of {target.title}\n\n## The doc as the reader saw it\n\n{shown.rstrip()}\n\n## The reader's report\n\n{reply.rstrip()}\n"


def build_change_list(findings_by_reader: dict[str, list[dict]], target: ColdReadTarget, *, label_suffix: str = "") -> tuple[list[dict], list[dict]]:
    """Comment changes in document order (overlapping spans merged) and the findings that could not be placed."""
    placed, unplaced = [], []
    for reader, findings in findings_by_reader.items():
        for f in findings:
            anchor = clean_anchor(f.get("anchor"))
            problem = str(f.get("problem") or "").strip()
            where = locate_anchor(anchor, target.text)
            if isinstance(where, str):
                unplaced.append({"reader": reader, "anchor": f.get("anchor"), "problem": problem, "reason": where})
                continue
            unsure = " (the reader was unsure)" if f.get("confidence") == "unsure" else ""
            placed.append((where[0], where[1], f"Cold read ({reader}{label_suffix}): {problem}{unsure}"))
    placed.sort()
    merged: list[list] = []
    for start, end, comment in placed:
        if merged and start < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
            merged[-1][2].append(comment)
        else:
            merged.append([start, end, [comment]])
    changes = []
    for start, end, comments in merged:
        change = {"op": "comment", "find": target.text[start:end], "text": "\n\n".join(comments)}
        if target.doc:
            change = {"op": "comment", "doc": target.doc, "find": change["find"], "text": change["text"]}
        changes.append(change)
    return changes, unplaced


def findings_from_record(record: dict) -> list[dict] | None:
    answer = record.get("answer") if record.get("output_state") == "answered" else None
    findings = answer.get("findings") if isinstance(answer, dict) else None
    if not isinstance(findings, list):
        return None
    return [f for f in findings if isinstance(f, dict)]


def build_cold_read_change_list_write_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="uv run python -m nn.mini_agents.cold_read_change_list_write",
        description=(
            "Cold-read one doc with reader mini-agents and write their findings as a change list of comments. "
            "Exit 0 if the doc read clean, 1 if findings were written to the change list, 2 on any error."
        ),
    )
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--doc", help="Google Doc ID or URL to cold-read (read through nn-gdocs as --account)")
    src.add_argument("--file", type=Path, help="local text or Markdown file to cold-read instead of a Google Doc")
    p.add_argument("--change-list-file", type=Path, required=True, help="where to write the change list (a JSON list)")
    p.add_argument("--reader", action="append", choices=sorted(COLD_READ_READERS), help="reader prompt; repeat for several (default: fast-clarify)")
    p.add_argument(
        "--zero-context",
        action="store_true",
        help="give readers only the doc's text, with no AGENTS.md, glossary or naming rules (for foundational and newcomer docs)",
    )
    p.add_argument("--account", default="claude", help="your nn-gdocs agent account, for --doc (default: claude)")
    p.add_argument("--model", help="override the recipe's model")
    p.add_argument("--dry-run", action="store_true", help="read the doc and build the briefs; run no reader and write nothing")
    return p


def _run(args: argparse.Namespace, *, runner: Runner, job_runner: JobRunner, nn_gdocs_bin: Path, pack_dir: Path) -> dict:
    readers = list(dict.fromkeys(args.reader or ["fast-clarify"]))
    recipe = read_mini_agent_recipe(COLD_READ_RECIPE_FILE)
    if args.model:
        recipe = replace(recipe, model=args.model)
    pack = build_cold_read_zero_context_pack() if args.zero_context else build_mini_agent_context_pack(recipe, REPO_ROOT)
    target = read_cold_read_target(args, runner=runner, nn_gdocs_bin=nn_gdocs_bin)
    briefs = {reader: build_cold_read_brief(reader, target, zero_context=args.zero_context) for reader in readers}
    base = {
        "doc": target.doc,
        "file": str(args.file) if args.file else None,
        "revision_id": target.revision_id,
        "model": recipe.model,
        "context": "zero" if args.zero_context else "minimal",
    }
    if args.dry_run:
        planned = [f"run the {r} reader ({len(briefs[r])} characters of brief)" for r in readers]
        planned += [f"write the {r} reader's report to {cold_read_report_file(args.change_list_file, r)}" for r in readers]
        planned.append(f"write the change list to {args.change_list_file}")
        return {**base, "output_state": "clean", "dry_run": True, "changed": False, "planned_actions": planned, "pack_sha256": pack.sha256}

    def run_reader(reader: str) -> dict:
        with tempfile.TemporaryDirectory(prefix="nn_cold_read_") as empty:
            return job_runner(recipe, pack, briefs[reader], cwd=Path(empty), pack_dir=pack_dir)

    with ThreadPoolExecutor(max_workers=len(readers)) as pool:
        records = dict(zip(readers, pool.map(run_reader, readers), strict=True))
    findings_by_reader, reader_rows, reasons = {}, [], []
    for reader, record in records.items():
        findings = findings_from_record(record)
        row = {
            "reader": reader,
            "output_state": record.get("output_state"),
            "findings": None if findings is None else len(findings),
            "cost_usd": record.get("cost_usd"),
            "wall_s": record.get("wall_s"),
        }
        reply = record.get("result")
        if isinstance(reply, str) and reply.strip():
            report_file = cold_read_report_file(args.change_list_file, reader)
            try:
                _write_mini_agent_file_atomically(report_file, build_cold_read_report(reader, target, reply))
            except OSError as exc:
                reasons.append(f"could not write the {reader} reader's report to {report_file}: {exc}; pick a writable --change-list-file and run again")
            else:
                row["report_file"] = str(report_file)
        reader_rows.append(row)
        if findings is None:
            why = "; ".join(record.get("reasons") or []) or "its answer has no findings list"
            reasons.append(
                f"the {reader} reader failed ({record.get('output_state')}): {why}. Run the tool again once; if it fails the same way, report it to prose-review-manager."
            )
        else:
            findings_by_reader[reader] = findings
    changes, unplaced = build_change_list(findings_by_reader, target, label_suffix=", zero-context" if args.zero_context else "")
    result = {**base, "readers": reader_rows, "changes": len(changes), "unplaced": unplaced}
    try:
        _write_mini_agent_file_atomically(args.change_list_file.resolve(), json.dumps(changes, indent=1, ensure_ascii=False) + "\n")
    except OSError as exc:
        reasons.append(f"could not write the change list to {args.change_list_file}: {exc}; pick a writable --change-list-file and run again")
    else:
        result["change_list_file"] = str(args.change_list_file.resolve())
    if reasons:
        return {**result, "output_state": "error", "reasons": reasons}
    check = (
        "First read each reader's report_file: fast-clarify's restates the doc sentence by sentence, so check that it understood "
        "what the doc means to say, and fix the doc where it did not."
    )
    if not changes and not unplaced:
        return {**result, "output_state": "clean", "next": check}
    doc_arg = target.doc or "DOC-ID"
    result["next"] = (
        f"{check} Then triage the change list (NN Prose Review__runbook): drop wrong, minor and duplicate comments, and turn clear fixes on #edit docs "
        f"into replace changes. Then check it with `nn-gdocs --account {args.account} change-list-apply {doc_arg} "
        f"--changes {args.change_list_file} --dry-run`, and apply it without --dry-run."
    )
    return {**result, "output_state": "findings_listed"}


def run_cold_read_change_list_write_cli(
    argv: Sequence[str] | None = None,
    *,
    runner: Runner = subprocess.run,
    job_runner: JobRunner = run_mini_agent_job,
    nn_gdocs_bin: Path = NN_GDOCS_DEFAULT_BIN,
    pack_dir: Path = MINI_AGENT_PACK_DIR,
) -> int:
    parser = build_cold_read_change_list_write_parser()
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    if args.model is not None and check_mini_agent_model(args.model):
        parser.error(f"--model: {check_mini_agent_model(args.model)}")
    try:
        result = _run(args, runner=runner, job_runner=job_runner, nn_gdocs_bin=nn_gdocs_bin, pack_dir=pack_dir)
    except (ColdReadChangeListWriteError, MiniAgentStartError) as exc:
        result = {"output_state": "error", "reasons": [str(exc)]}
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"unexpected {type(exc).__name__}: {exc}"]}
    if result["output_state"] == "error":
        print(f"{COLD_READ_CHANGE_LIST_WRITE_TOOL_NAME}: error: {result['reasons'][0]}", file=sys.stderr)
    print(json.dumps(result, ensure_ascii=False))
    return COLD_READ_CHANGE_LIST_WRITE_EXIT_CODES[result["output_state"]]


if __name__ == "__main__":
    print("run this tool as: uv run python -m nn.mini_agents.cold_read_change_list_write", file=sys.stderr)
    sys.exit(2)
