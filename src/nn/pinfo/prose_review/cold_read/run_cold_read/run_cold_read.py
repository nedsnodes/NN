"""Cold-read one doc with reader mini-agents and write their findings as a doc_change_list of comments.

Usage:
    uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read (--doc DOC | --file PATH) --doc_change_list_file OUT
        [--full | --reader sentence_restater | --reader defect_hunt | --reader writing_guide] [--title TITLE] [--zero_context]
        [--account claude] [--model MODEL] [--dry_run]

--doc reads a Google Doc through nn-gdocs (as --account) and reviews its visible text, as if every pending suggestion were
accepted: inline links keep only their text and heading marks are dropped, because the doc_change_list applier matches
anchors against visible text. --file reviews a local text file as it stands. Each --reader is one mini-agent cold read with
the cold-read setup (src/nn/pinfo/prose_review/cold_read/), run in parallel. Their findings become
{"op": "comment", "doc": DOC, "find": ANCHOR, "text": COMMENT} changes, the most harmful first, for nn-gdocs
doc_change_list_apply. Each reader says how much harm a finding does and gives its findings worst first; the list goes by
the harm, then by the place in the reader's own list. Findings whose spans overlap are merged into one comment, which
stands where its worst finding would, and findings whose anchor is missing
from the text, occurs more than once or touches a pending suggestion are listed under unplaced instead.

writing_guide checks a doc whose title ends in __SUBTYPE against the guide for that kind of doc, WRITING_GUIDES_DIR/
SUBTYPE_writing__runbook.md, and gets no context pack.

Without --reader, the tool makes a fast cold read: defect_hunt runs. With --full it makes a full one: defect_hunt runs
twice, the second time under the name defect_hunt_2, and sentence_restater once, so that models of two companies read the
doc. In both, writing_guide runs too if the doc has a guide and --zero_context isn't given. defect_hunt runs on a GPT
model through codex (cold_read_codex__mini_agent_setup.json, codex_reader_run.py), and sentence_restater and writing_guide on a Claude model (cold_read__mini_agent_setup.json). --model puts every reader on that model, so it can't go with --full.
A read takes about 5 minutes, and up to 12.

If defect_hunt fails in a fast read, for example because codex has no credits left, sentence_restater reads the doc in its
place, and stderr and the list warnings say so. No other read has a stand-in. If only one of the two defect_hunt runs of a
full read fails, the read still counts as full, and stderr and the list warnings name the run that failed. Any other
reader that fails makes the read an error.

A comment starts "Cold read: ", so that whoever sorts the findings doesn't see which reader gave one; the reports show it.
Only writing_guide's comments name their reader, because they are checked against the guide: "Cold read (writing_guide): ".
With --zero_context, the brackets hold "zero-context" too.

Every brief opens the document with its metadata (cold_read_about_document__prompt.md): its title, what the subtype
in the title means, its header line, and what each tag in that line means, both from NN_glossary. A file's title
is its name without .md, unless --title gives the real one, which an exported doc's file doesn't hold.

By default each reader gets NN_glossary and the glossary of the subsystem of the doc's owner, if it has one (glossaries_list.json).
A --file belongs to the owner in its header, or else to the named agent that runs the command. Both are read live from their Google Docs as --account when the run starts, as if every
pending suggestion there were accepted. If that read fails, the run uses the file in this checkout, and stderr and a list warnings say so (glossary_read__common.py).
--zero_context gives it no glossary: the reader sees only the doc's text and metadata, and gets its zero-context prompt, which says it
has no standing context (COLD_READ_ZERO_CONTEXT_READERS). Use it for docs that must work for an
agent with no other context, such as NN_glossary itself.

Each reader's whole report is also written next to the doc_change_list, as OUT-STEM__READER__report.md, after the doc's
text with the sentence ids the reader saw. Every finding is in the doc_change_list or under unplaced, so nobody needs to
open the report, with one exception: a finding whose problem is empty is dropped, and a warning says to look for it there.

Everything each reader was given (its context pack, then its brief) is written there too, as OUT-STEM__READER__brief.md.
A full cold read gives that one file to another company's model, so that every reader gets the same context.

For --doc, once every file is written, the tool saves a cold_read_snapshot if the read counts: every reader has
answered, or the read can do without the one that failed. A read by writing_guide alone saves none, because writing_guide
doesn't check whether the doc can be understood. The cold_read_snapshot is
COLD_READ_SNAPSHOTS_DIR/DOC-ID.json (the last read only): the text with every pending suggestion applied and the header
left out, as nn-gdocs check_cold_read --with_text gives it. check_cold_read later compares the doc with it to say
whether a new cold read is due. A doc it calls exempt gets no cold_read_snapshot. The cold_read_snapshot names the Claude session that ran
the tool, so that cold_read_linked_docs_hook knows whose fixes the read covers; that hook later replaces the text with
the doc's text after those fixes. It also holds the text of the doc's last full read, with that read's time, session and
fingerprint (FULL_READ_FIELDS): a fast read takes them over from the cold_read_snapshot that it replaces. Its field findings holds the
read's findings, so that the next read can mark those that it gives too with "(The last read reported this too.)": the owner
may have left such a problem as it is on purpose. Nothing is marked if nobody edited the doc between the two reads, because
their findings are triaged together; then the cold_read_snapshot keeps the findings of both. Only a machine that has
COLD_READ_SNAPSHOTS_DIR keeps cold_read_snapshots, so that no machine starts a partial set of its own; without the folder the tool
saves none.

On such a machine each report, of a --file too, is also saved in the log of all cold reads, the folder cold_read_reports
beside COLD_READ_SNAPSHOTS_DIR, as UTC-TIME__TITLE__READER.md. No later read replaces it. The reports hold the text of
docs that aren't public, so never put them in Git.

A read that saves a cold_read_snapshot, has a context pack and is run by a named agent in a Claude session also adds a line to the log of rounds,
COLD_READ_ROUNDS_LOG, which counts the agent's reads in a row of a doc that find problems (cold_read_rounds.py). In the third
one, next begins by naming the root-cause skill.

The doc_change_list is raw: triage it (the cold-read skill, step 2) before applying it. Stdout is one JSON object.
Exit 0 if the doc read clean (no findings), 1 if findings were written to the doc_change_list, 2 on any error,
including a reader that failed (a lost answer is never a clean read), apart from the two exceptions above.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    MINI_AGENT_PACK_DIR,
    NN_GDOCS_DEFAULT_BIN,
    MiniAgentContextPack,
    MiniAgentSetup,
    MiniAgentStartError,
    check_mini_agent_model,
    read_mini_agent_setup,
    run_mini_agent_job,
)
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.prose_review.cold_read.codex_reader_run import CODEX_MODEL_START, run_codex_reader
from nn.pinfo.prose_review.cold_read.run_cold_read.cold_read_rounds import COLD_READ_ROUNDS_LOG, ROOT_CAUSE_POINTER, add_cold_read_round
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import (
    REPEATED_MARK,
    WRITING_GUIDE_READER,
    ColdReadTarget,
    build_doc_change_list,
    note_repeated_findings,
)
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_header_find import LINK_TARGET, TAG, find_header
from nn.pinfo.prose_review.glossary_read__common import (
    GlossaryReadError,
    build_glossary_pack,
    choose_reader_glossary,
    find_text_owner,
    list_meanings,
    read_all_glossaries,
    warn_of_unknown_owner,
)
from nn.pinfo.prose_review.suggestions_accept__common import accept_suggestions, split_at_suggestions

RUN_COLD_READ_TOOL_NAME = "run_cold_read"
RUN_COLD_READ_EXIT_CODES = {"clean": 0, "findings_listed": 1, "error": 2}
REPO_ROOT = Path(__file__).resolve().parents[6]
COLD_READ_DIR = Path(__file__).resolve().parents[1]
COLD_READ_SETUP_FILE = COLD_READ_DIR / "cold_read__mini_agent_setup.json"
COLD_READ_CODEX_SETUP_FILE = COLD_READ_DIR / "cold_read_codex__mini_agent_setup.json"
COLD_READ_ANSWER_FORMAT_FILE = COLD_READ_DIR / "cold_read_answer_format__prompt.md"
COLD_READ_WRITING_GUIDE_FILE = COLD_READ_DIR / "cold_read_writing_guide__prompt.md"
FAST_READER = "defect_hunt"
FAST_READER_STAND_IN = "sentence_restater"
SECOND_FAST_READER = "defect_hunt_2"  # a second run of FAST_READER, with the same prompt, model and brief
FULL_READERS = (FAST_READER, SECOND_FAST_READER, "sentence_restater")  # models of two companies, as prose_review__AA asks
CODEX_READERS = frozenset({FAST_READER, SECOND_FAST_READER})
COLD_READ_READERS = {
    "sentence_restater": COLD_READ_DIR / "cold_read_sentence_restater__prompt.md",
    "defect_hunt": COLD_READ_DIR / "cold_read_defect_hunt__prompt.md",
    WRITING_GUIDE_READER: COLD_READ_WRITING_GUIDE_FILE,
}
# --zero_context readers: each reader's prompt rewritten to say it has no standing context. Each is its own master,
# so a change to a reader's prompt needs the same change to its zero-context prompt (prose_review_system_manager owns both).
COLD_READ_ZERO_CONTEXT_READERS = {
    "sentence_restater": COLD_READ_DIR / "cold_read_sentence_restater_zero_context__prompt.md",
    "defect_hunt": COLD_READ_DIR / "cold_read_defect_hunt_zero_context__prompt.md",
    WRITING_GUIDE_READER: COLD_READ_WRITING_GUIDE_FILE,  # it never has a context pack, so one prompt does for both
}
COLD_READ_ZERO_CONTEXT_READER_FILE = COLD_READ_DIR / "cold_read_zero_context_reader__prompt.md"
COLD_READ_ABOUT_DOCUMENT_FILE = COLD_READ_DIR / "cold_read_about_document__prompt.md"
COLD_READ_SNAPSHOTS_DIR = Path.home() / ".local" / "state" / "nn-agents" / "cold_reads"
WRITING_GUIDES_DIR = REPO_ROOT / "src/nn/pinfo/docs_system/docs"
COLD_READ_SENTENCE_ID_READERS = frozenset({"sentence_restater"})
# A closing quote or bracket after the mark may end only a part of the sentence, as in: ask "why?" until you know; run(now=...) starts it.
SENTENCE_END = re.compile(r"(?<!\s)(?<!\s\.\.)[.!?](?:(?<!\.\.\.)[\"'”’»)\]}]+\s+(?![a-z])|\s+)(?=\S)")
FENCED_BLOCK = r"^[ \t]*(?P<fence>`{3,}|~{3,})[^`\n]*\n(?:.*\n)*?[ \t]*(?P=fence)[`~]*[ \t]*$"
FENCED_BLOCK_OR_LINE = re.compile(rf"{FENCED_BLOCK}|^(?![ \t]*---[ \t]*$).*\S.*$", re.MULTILINE)
TABLE_ROW = re.compile(r"^[ \t]*\|.*\|[ \t]*$", re.MULTILINE)
# What stands before a period that ends no sentence: a list item's number (an exported doc has 1\. for it), or an abbreviation.
NO_SENTENCE_END = re.compile(r"(?:^\W*\d+(?:\.\d+)*\\?|(?<!\w)(?:e\.g|i\.e|etc|vs|cf))\Z", re.IGNORECASE)
INLINE_LINK = re.compile(r"\[([^\]\n]*)\]\((?:https?://|\.{1,2}/|mailto:)(?:[^()\s]|\([^()\s]*\))*\)")
HEADING_MARK = re.compile(r"^#{1,6} ", re.MULTILINE)
SUBTYPE = re.compile(r"__([A-Za-z][A-Za-z0-9_-]*)$")
LOG_TITLE_MAX_CHARS = 45  # keeps a log file's name under the 255 bytes a file system allows, in any script
# What a cold_read_snapshot says of the doc's last full read, which may be an earlier read than the one that left it.
FULL_READ_FIELDS = ("full_read_text", "full_read_at", "full_read_fingerprint", "full_read_session_id")

Runner = Callable[..., subprocess.CompletedProcess]
JobRunner = Callable[..., dict]


class RunColdReadError(ValueError):
    """An input (doc, file, reader, setup) is unusable; the message says which and what to do."""


@dataclass(frozen=True)
class ColdReadAbout:
    """What a reader is told about the target: its title, subtype, header line, and the glossary's meanings."""

    title: str
    subtype: str | None
    subtype_meaning: str | None
    header: str | None
    tag_meanings: dict[str, str | None]


def describe_cold_read_target(target: ColdReadTarget, meanings: dict[str, str]) -> ColdReadAbout:
    """The target's metadata, with each subtype and tag looked up in the glossary's meanings."""
    found = SUBTYPE.search(target.title)
    # Titles join a kind to a name with __, so try the last part only: cold_read_sentence_restater__prompt is a __prompt.
    subtype = "__" + found[1].rsplit("__", 1)[-1].replace("-", "_") if found else None
    header = find_header(
        visible_text_from_gdocs_read(target.text), None if target.before_rule is None else visible_text_from_gdocs_read(accept_suggestions(target.before_rule))
    )
    tags = list(dict.fromkeys(TAG.findall(LINK_TARGET.sub("]", header or ""))))
    return ColdReadAbout(
        title=target.title,
        subtype=subtype,
        subtype_meaning=meanings.get(subtype.lower()) if subtype else None,
        header=header,
        tag_meanings={f"#{tag}": meanings.get(f"#{tag.replace('-', '_').lower()}") for tag in tags},
    )


def build_about_document(about: ColdReadAbout) -> str:
    unknown = "the glossary doesn't define it"
    kind = f"{about.subtype}: {about.subtype_meaning or unknown}" if about.subtype else "its title names no subtype"
    tags = "\n".join(f"- {tag}: {meaning or unknown}" for tag, meaning in about.tag_meanings.items()) or "- it has no tags"
    return read_prompt_file(COLD_READ_ABOUT_DOCUMENT_FILE, title=about.title, kind=kind, header=about.header or "it has none", tags=tags)


def accepted_visible_text(text: str, suggestions: list[dict] | None) -> tuple[str, tuple[tuple[int, int], ...]]:
    """The visible text with every pending suggestion accepted, and where it is only suggested (ColdReadTarget.suggested).

    suggestions: the field of that name that nn-gdocs read gave, or None if it gave none.
    """
    shown, suggested = "", []
    text = TABLE_ROW.sub(lambda row: row[0].replace(r"\|", "|"), HEADING_MARK.sub("", text))  # read writes a cell's own | as \|
    for part in split_at_suggestions(text, None if suggestions is None else [suggestion["text"] for suggestion in suggestions]):
        start = len(shown)
        shown += INLINE_LINK.sub(r"\1", part.text)
        if part.is_suggested:
            suggested.append((start, len(shown)))
    return shown, tuple(suggested)


def visible_text_from_gdocs_read(text: str) -> str:
    """nn-gdocs read text with inline links reduced to their text and heading marks dropped (what the applier matches)."""
    return HEADING_MARK.sub("", INLINE_LINK.sub(r"\1", text))


def add_sentence_ids(text: str) -> str:
    """Prefix each sentence with [sN]: each non-blank line starts a sentence, and so does what follows a SENTENCE_END in it. A table row or a fenced code block is one sentence."""
    ids = itertools.count(1)

    def tag(match: re.Match) -> str:
        block, starts = match[0], [0]
        if not match["fence"] and not TABLE_ROW.fullmatch(block):
            starts += [end.end() for end in SENTENCE_END.finditer(block) if not (end[0][0] == "." and NO_SENTENCE_END.search(block[: end.start()]))]
        return "".join(f"[s{next(ids)}] {block[start:stop]}" for start, stop in itertools.pairwise([*starts, len(block)]))

    # nn-gdocs read gives a line break in a table cell as \x0b, which splitlines splits at too, so a row is kept whole.
    lines = [part for line in text.split("\n") for part in ([line] if TABLE_ROW.fullmatch(line) else line.splitlines() or [""])]
    return FENCED_BLOCK_OR_LINE.sub(tag, "\n".join(lines)) + "\n"


def read_reader_prompt(path: Path) -> str:
    """A prompt's text as it stands, with no fields to fill (the answer format holds braces)."""
    return path.read_text(encoding="utf-8").rstrip()


def build_cold_read_zero_context_pack() -> MiniAgentContextPack:
    text = read_prompt_file(COLD_READ_ZERO_CONTEXT_READER_FILE) + "\n"
    return MiniAgentContextPack(text=text, sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())


def find_writing_guide(about: ColdReadAbout) -> Path | None:
    """Where the writing guide for this kind of doc is, or would be; None if the title names no kind."""
    return WRITING_GUIDES_DIR / f"{about.subtype.removeprefix('__')}_writing__runbook.md" if about.subtype else None


def run_reader_job(setup: MiniAgentSetup, pack: MiniAgentContextPack, brief: str, *, cwd: Path, pack_dir: Path) -> dict:
    """Run one reader with the program of its model's company."""
    if setup.model.startswith(CODEX_MODEL_START):
        return run_codex_reader(setup, pack, brief, cwd=cwd)
    return run_mini_agent_job(setup, pack, brief, cwd=cwd, pack_dir=pack_dir)


def choose_readers(asked: Sequence[str] | None, about: ColdReadAbout, *, zero_context: bool, full: bool = False) -> list[str]:
    guide = find_writing_guide(about)
    has_guide = guide is not None and guide.is_file()
    if not asked:
        return [*(FULL_READERS if full else [FAST_READER]), *([WRITING_GUIDE_READER] if has_guide and not zero_context else [])]
    if WRITING_GUIDE_READER in asked and not has_guide:
        why = f"{guide} doesn't exist" if guide else f"the title {about.title!r} doesn't end in a subtype, such as __HLD, which says what kind of doc it is"
        raise RunColdReadError(
            f"the {WRITING_GUIDE_READER} reader has no writing guide for this doc: {why}. Run the tool again without --reader {WRITING_GUIDE_READER}."
        )
    return list(dict.fromkeys(asked))


def build_cold_read_brief(reader: str, target: ColdReadTarget, about: ColdReadAbout, *, zero_context: bool = False) -> str:
    if reader == SECOND_FAST_READER:
        reader = FAST_READER
    if reader == WRITING_GUIDE_READER:
        guide = find_writing_guide(about)
        prompt = f"{read_prompt_file(COLD_READ_WRITING_GUIDE_FILE).rstrip()}\n\n===== WRITING GUIDE: {guide.stem} =====\n{guide.read_text(encoding='utf-8').rstrip()}\n===== END WRITING GUIDE ====="
    else:
        prompt = read_reader_prompt((COLD_READ_ZERO_CONTEXT_READERS if zero_context else COLD_READ_READERS)[reader])
    shown = add_sentence_ids(target.text) if reader in COLD_READ_SENTENCE_ID_READERS else target.text
    answer_format = read_reader_prompt(COLD_READ_ANSWER_FORMAT_FILE)
    return f"{prompt}\n\n{build_about_document(about)}\n\n===== TARGET DOCUMENT: {target.title} =====\n{shown.rstrip()}\n===== END TARGET DOCUMENT =====\n\n{answer_format}\n"


def _run_nn_gdocs(command: list[str], needs: str, args: argparse.Namespace, *, runner: Runner, nn_gdocs_bin: Path) -> dict:
    """The JSON object an nn-gdocs command printed; an error naming the command if its `needs` field isn't text."""
    failure = ""
    try:
        data = run_nn_gdocs(command, account=args.account, nn_gdocs=nn_gdocs_bin, run=runner)
    except NnGdocsError as error:
        if error.exit_code is None:
            raise RunColdReadError(f"{error}; check {nn_gdocs_bin} and try once more") from error
        # check_cold_read exits 1 or 2 when a doc is due or has no cold_read_snapshot yet, so only the output tells whether it worked.
        data, failure = error.output or {}, str(error)
    if not isinstance(data.get(needs), str):
        cause = failure or f"nn-gdocs {' '.join(command)} gave no {needs}"
        raise RunColdReadError(f"{cause}; check the doc ID and that `nn-gdocs --account {args.account} auth status` is ok")
    return data


def read_cold_read_snapshot(args: argparse.Namespace, target: ColdReadTarget, *, runner: Runner, nn_gdocs_bin: Path) -> dict | None:
    """The cold_read_snapshot's fields about the doc, taken from the revision the readers get, or None if the doc is exempt."""
    read_at = datetime.now(UTC).isoformat(timespec="seconds")
    data = _run_nn_gdocs(["check_cold_read", target.doc_id or args.doc, "--with_text"], "output_state", args, runner=runner, nn_gdocs_bin=nn_gdocs_bin)
    if data["output_state"] == "exempt":
        return None
    if not all(isinstance(data.get(key), str) for key in ("doc_id", "text")):
        raise RunColdReadError(
            f"nn-gdocs check_cold_read {args.doc} --with_text gave no doc_id or text ({data['output_state']}: {'; '.join(data.get('reasons') or [])}); check that `nn-gdocs --account {args.account} auth status` is ok, then run the tool again once; if it fails the same way, report it to tools_manager"
        )
    # Someone may have edited the doc between the two calls: then the fingerprint isn't that of the text the readers get.
    fingerprint = data.get("fingerprint") if data.get("revision_id") == target.revision_id else None
    return {
        "doc_id": data["doc_id"],
        "title": target.title,
        "read_at": read_at,
        "revision_id": target.revision_id,
        "text": data["text"],
        "fingerprint": fingerprint,
    }


def find_last_full_read(cold_read_snapshot: dict) -> dict:
    """What a cold_read_snapshot says of the doc's last full read (FULL_READ_FIELDS), or {} if it doesn't know one."""
    return {name: cold_read_snapshot[name] for name in FULL_READ_FIELDS if name in cold_read_snapshot}


def build_full_read_fields(cold_read_snapshot: dict, session_id: str | None) -> dict:
    """FULL_READ_FIELDS for the full read by this session that left this cold_read_snapshot."""
    return dict(
        zip(FULL_READ_FIELDS, (cold_read_snapshot["text"], cold_read_snapshot["read_at"], cold_read_snapshot.get("fingerprint"), session_id), strict=True)
    )


def read_cold_read_target(args: argparse.Namespace, *, runner: Runner, nn_gdocs_bin: Path) -> ColdReadTarget:
    if args.file:
        text = args.file.read_text(encoding="utf-8")
        return ColdReadTarget(
            text=text, doc=None, title=args.title or args.file.name.removesuffix(".md"), revision_id=None, owner=find_text_owner(text, os.environ)
        )
    data = _run_nn_gdocs(["read", args.doc, "--link_addresses"], "text", args, runner=runner, nn_gdocs_bin=nn_gdocs_bin)
    text, suggested = accepted_visible_text(data["text"], data.get("suggestions"))
    return ColdReadTarget(
        text=text,
        doc=args.doc,
        title=str(data.get("title") or args.doc),
        revision_id=data.get("revision_id"),
        doc_id=data.get("document_id"),
        tab_id=data.get("tab_id"),
        before_rule=data.get("header_before_first_hr") or None,
        suggested=suggested,
        owner=str(data.get("owner") or "") or None,
        owner_problem=str(data.get("drive_values_error") or "") or None,
    )


def cold_read_report_file(doc_change_list_file: Path, reader: str) -> Path:
    """Where a reader's report goes: next to the doc_change_list, named after it."""
    resolved = doc_change_list_file.resolve()
    return resolved.with_name(f"{resolved.stem}__{reader}__report.md")


def cold_read_brief_file(doc_change_list_file: Path, reader: str) -> Path:
    """Where a reader's context pack and brief go: next to the doc_change_list, so another company's model can be given both."""
    resolved = doc_change_list_file.resolve()
    return resolved.with_name(f"{resolved.stem}__{reader}__brief.md")


def cold_read_log_file(cold_read_snapshots_dir: Path, read_at: datetime, title: str, reader: str) -> Path:
    """Where the log of all cold reads keeps a reader's report: a new file for each read, sorted by time."""
    name = re.sub(r"[^\w.-]+", "_", title)[:LOG_TITLE_MAX_CHARS]
    return cold_read_snapshots_dir.with_name("cold_read_reports") / f"{read_at:%Y-%m-%dT%H%M%S.%fZ}__{name}__{reader}.md"


def build_cold_read_report(reader: str, target: ColdReadTarget, reply: str) -> str:
    """The doc's text as the reader saw it (with sentence ids, for readers that get them), then the reader's whole reply."""
    shown = add_sentence_ids(target.text) if reader in COLD_READ_SENTENCE_ID_READERS else target.text
    return f"# Cold read ({reader}) of {target.title}\n\n## The doc as the reader saw it\n\n{shown.rstrip()}\n\n## The reader's report\n\n{reply.rstrip()}\n"


def usable_findings(answer: dict) -> list[dict] | None:
    """The answer's findings, or None unless they are a list of objects that each have a problem in words. build_doc_change_list deals with any anchor."""
    findings = answer.get("findings")
    if not isinstance(findings, list):
        return None
    return findings if all(isinstance(f, dict) and isinstance(f.get("problem"), str) and f["problem"].strip() for f in findings) else None


def kept_findings(answer: dict) -> list[dict] | None:
    """usable_findings after dropping each finding whose problem is a blank text, or None too if all are blank, because then the answer is lost."""
    findings = answer.get("findings")
    if not isinstance(findings, list):
        return None
    with_problem = [f for f in findings if not (isinstance(f, dict) and isinstance(f.get("problem"), str) and not f["problem"].strip())]
    return usable_findings({"findings": with_problem or findings})


def why_reader_failed(record: dict) -> tuple[str, str] | None:
    """The state and the reason of a reader that gave no usable findings, or None if it gave some or found nothing."""
    output_state = record.get("output_state")
    if output_state != "answered":
        return str(output_state), "; ".join(record.get("reasons") or []) or "it gave no answer"
    if kept_findings(record["answer"]) is None:
        return "unparsed_answer", "its answer has no list of findings that each have a problem"
    return None


def build_run_cold_read_parser() -> ToolArgumentParser:
    p = ToolArgumentParser(
        tool_name=RUN_COLD_READ_TOOL_NAME,
        prog="uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read",
        description=(
            "Cold-read one doc with reader mini-agents and write their findings as a doc_change_list of comments. "
            "Exit 0 if the doc read clean, 1 if findings were written to the doc_change_list, 2 on any error."
        ),
    )
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--doc", help="Google Doc ID or URL to cold-read (read through nn-gdocs as --account)")
    src.add_argument("--file", type=Path, help="local text or Markdown file to cold-read instead of a Google Doc")
    p.add_argument("--title", help="the doc's title, for a --file whose name isn't its title (default: the Google Doc's title, or the file name without .md)")
    p.add_argument("--doc_change_list_file", type=Path, required=True, help="where to write the doc_change_list (a JSON list)")
    which = p.add_mutually_exclusive_group()
    which.add_argument(
        "--full",
        action="store_true",
        help="make a full cold read: defect_hunt twice (the second run is called defect_hunt_2) and sentence_restater, on models of two companies, and writing_guide "
        "as without this option. If only one of the two defect_hunt runs fails, the read still counts as full",
    )
    which.add_argument(
        "--reader",
        action="append",
        choices=sorted(COLD_READ_READERS),
        help="reader prompt; repeat for several (default: defect_hunt, and writing_guide if the doc's kind has a writing guide and --zero_context isn't given)",
    )
    p.add_argument(
        "--zero_context",
        action="store_true",
        help="give readers only the doc's text and metadata, without NN_glossary (for foundational and newcomer docs)",
    )
    p.add_argument("--account", default="claude", help="your nn-gdocs agent account, which reads NN_glossary and --doc (default: claude)")
    p.add_argument("--model", help="run every reader on this model, instead of its own (not with --full)")
    p.add_argument("--dry_run", action="store_true", help="read the doc and build the briefs; run no reader and write nothing")
    return p


def _run(
    args: argparse.Namespace,
    *,
    runner: Runner,
    job_runner: JobRunner,
    nn_gdocs_bin: Path,
    home: Path,
    pack_dir: Path,
    cold_read_snapshots_dir: Path,
    rounds_log: Path,
    warnings: list[str],
) -> dict:
    glossaries = read_all_glossaries(RUN_COLD_READ_TOOL_NAME, account=args.account, nn_gdocs=nn_gdocs_bin, home=home, runner=runner, warnings=warnings)
    setup, codex_setup = read_mini_agent_setup(COLD_READ_SETUP_FILE), read_mini_agent_setup(COLD_READ_CODEX_SETUP_FILE)
    if args.model:
        setup = codex_setup = replace(codex_setup if args.model.startswith(CODEX_MODEL_START) else setup, model=args.model)
    no_context_pack = build_cold_read_zero_context_pack()
    target = read_cold_read_target(args, runner=runner, nn_gdocs_bin=nn_gdocs_bin)
    if target.owner_problem and not target.owner and len(glossaries) > 1 and not args.zero_context:
        warn_of_unknown_owner(RUN_COLD_READ_TOOL_NAME, target.owner_problem, warnings)
    glossary = choose_reader_glossary(glossaries, target.owner)
    pack = no_context_pack if args.zero_context else build_glossary_pack(setup, glossary)
    about = describe_cold_read_target(target, list_meanings(glossaries))
    readers = choose_readers(args.reader, about, zero_context=args.zero_context, full=args.full)
    has_stand_in = not (args.reader or args.full or args.model)
    may_run = [*readers, FAST_READER_STAND_IN] if has_stand_in else readers
    setups = {reader: codex_setup if reader in CODEX_READERS else setup for reader in may_run}
    packs = {reader: no_context_pack if reader == WRITING_GUIDE_READER else pack for reader in may_run}
    briefs = {reader: build_cold_read_brief(reader, target, about, zero_context=args.zero_context) for reader in may_run}
    base = {
        "doc": target.doc,
        "file": str(args.file) if args.file else None,
        "revision_id": target.revision_id,
        "title": about.title,
        "subtype": about.subtype,
        "header": about.header,
        "undefined": [t for t, m in {**({about.subtype: about.subtype_meaning} if about.subtype else {}), **about.tag_meanings}.items() if m is None],
        "full": args.full,
        "context": "zero" if args.zero_context else "minimal",
    }
    # writing_guide alone doesn't check whether the doc can be understood, so it doesn't count as a cold read.
    is_cold_read = readers != [WRITING_GUIDE_READER]
    keeps_snapshot = target.doc and cold_read_snapshots_dir.is_dir() and is_cold_read
    # Fetched before the readers run, so that the cold_read_snapshot holds the text they read, not the author's later fixes.
    cold_read_snapshot = (
        read_cold_read_snapshot(args, target, runner=runner, nn_gdocs_bin=nn_gdocs_bin) if keeps_snapshot or (args.full and target.doc) else None
    )
    cold_read_snapshot_file = cold_read_snapshots_dir / f"{cold_read_snapshot['doc_id']}.json" if keeps_snapshot and cold_read_snapshot else None
    agent, session_id = os.environ.get("NN_AGENT_NAME"), os.environ.get("CLAUDE_CODE_SESSION_ID")
    counts_rounds = cold_read_snapshot_file and not args.zero_context and agent and session_id
    if args.dry_run:
        planned = [f"run the {r} reader ({len(briefs[r])} characters of brief)" for r in readers]
        planned += [f"write the {r} reader's brief to {cold_read_brief_file(args.doc_change_list_file, r)}" for r in readers]
        planned += [f"write the {r} reader's report to {cold_read_report_file(args.doc_change_list_file, r)}" for r in readers]
        planned.append(f"write the doc_change_list to {args.doc_change_list_file}")
        if cold_read_snapshots_dir.is_dir():
            planned.append(f"save a copy of each report in {cold_read_snapshots_dir.with_name('cold_read_reports')}")
        if cold_read_snapshot_file:
            planned.append(f"save what was read to {cold_read_snapshot_file}")
        if counts_rounds:
            planned.append(f"add a line for this read to {rounds_log}")
        return {**base, "output_state": "clean", "dry_run": True, "changed": True, "planned_actions": planned, "pack_sha256": pack.sha256}

    def run_reader(reader: str) -> dict:
        with tempfile.TemporaryDirectory(prefix="nn_cold_read_") as empty:
            return job_runner(setups[reader], packs[reader], briefs[reader], cwd=Path(empty), pack_dir=pack_dir)

    with ThreadPoolExecutor(max_workers=len(readers)) as pool:
        records = dict(zip(readers, pool.map(run_reader, readers), strict=True))
    findings_by_reader, reader_rows, reasons = {}, [], []
    excused, excuse, excused_failure, dropped = None, "", "", []  # a reader that failed, but without which the read counts, and what the warnings say
    if has_stand_in and why_reader_failed(records[FAST_READER]):
        records[FAST_READER_STAND_IN] = run_reader(FAST_READER_STAND_IN)
        if why_reader_failed(records[FAST_READER_STAND_IN]) is None:
            excused, excuse = FAST_READER, f"{FAST_READER_STAND_IN} read the doc in its place, and finds fewer problems."
    if args.full:
        failed_runs = [reader for reader in (FAST_READER, SECOND_FAST_READER) if why_reader_failed(records[reader])]
        if len(failed_runs) == 1:
            excused, excuse = failed_runs[0], "The other one of the two defect_hunt runs answered."
    read_at = datetime.now(UTC)
    for reader, record in records.items():
        failure = why_reader_failed(record)
        output_state, why = failure or ("answered", "")
        findings = None if failure else kept_findings(record["answer"])
        row = {
            "reader": reader,
            "model": setups[reader].model,
            "output_state": output_state,
            "findings": None if findings is None else len(findings),
            "cost_usd": record.get("cost_usd"),
            "wall_s": record.get("wall_s"),
            "brief_file": str(cold_read_brief_file(args.doc_change_list_file, reader)),
        }
        write_file_atomically(cold_read_brief_file(args.doc_change_list_file, reader), f"{packs[reader].text.rstrip()}\n\n{briefs[reader]}", 0o600)
        reply, log_file = record.get("result"), cold_read_log_file(cold_read_snapshots_dir, read_at, target.title, reader)
        if isinstance(reply, str) and reply.strip():
            report_file, report = cold_read_report_file(args.doc_change_list_file, reader), build_cold_read_report(reader, target, reply)
            write_file_atomically(report_file, report, 0o600)
            if cold_read_snapshots_dir.is_dir():
                write_file_atomically(log_file, report, 0o600)
            row["report_file"] = str(report_file)
        reader_rows.append(row)
        if findings is None and reader == excused:
            excused_failure = f"the {reader} reader failed ({output_state}): {why.rstrip('.')}. {excuse}"
            continue
        if findings is None:
            reasons.append(
                f"the {reader} reader failed ({output_state}): {why}. Run the tool again once, with another --doc_change_list_file, "
                "because a run replaces the files of the last one; if it fails the same way, report it to prose_review_system_manager."
            )
        else:
            findings_by_reader[reader] = findings
            if blank := len(record["answer"]["findings"]) - len(findings):
                # A caller such as changed_docs_cold_read deletes the report with its temporary folder, but not the log.
                lasting_copy = f", or in its lasting copy, {log_file}" if log_file.exists() else ""
                dropped.append(
                    f"the {reader} reader gave {blank} of its {blank + len(findings)} findings with an empty problem, so they were dropped: "
                    f"look for them in its report, {cold_read_report_file(args.doc_change_list_file, reader)}{lasting_copy}."
                )
    # Read only now: another read of the doc may have ended while these readers ran.
    # writing_guide alone saves none, but its findings can be repeated too
    last_snapshot_file = cold_read_snapshot_file or cold_read_snapshots_dir / f"{target.doc_id}.json"
    last_snapshot = json.loads(last_snapshot_file.read_text(encoding="utf-8")) if target.doc and last_snapshot_file.is_file() else {}
    last_findings = last_snapshot.get("findings", [])
    # Since the last read. An account that may only comment on the doc gets no revision_id, so then nobody can tell.
    is_unedited = target.revision_id is not None and last_snapshot.get("revision_id") == target.revision_id
    findings_by_reader = {reader: note_repeated_findings(findings, [] if is_unedited else last_findings) for reader, findings in findings_by_reader.items()}
    changes, unplaced = build_doc_change_list(findings_by_reader, target, zero_context=args.zero_context)
    write_file_atomically(args.doc_change_list_file.resolve(), json.dumps(changes, indent=1, ensure_ascii=False) + "\n", 0o600)
    result = {
        **base,
        "readers": reader_rows,
        "changes": len(changes),
        "unplaced": unplaced,
        "doc_change_list_file": str(args.doc_change_list_file.resolve()),
    }
    output_state = "findings_listed" if changes or unplaced else "clean"
    names_root_cause = False
    if cold_read_snapshot_file and not reasons:  # a read whose findings are lost doesn't count as one
        new_findings = [{"anchor": f.get("anchor"), "problem": f["problem"]} for findings in findings_by_reader.values() for f in findings]
        saved = {
            **cold_read_snapshot,
            **(build_full_read_fields(cold_read_snapshot, session_id) if args.full else find_last_full_read(last_snapshot)),
            "session_id": session_id,
            "readers": list(findings_by_reader),
            "models": sorted({setups[reader].model for reader in findings_by_reader}),
            "context": base["context"],
            "findings": [*(last_findings if is_unedited else []), *new_findings],
        }
        write_file_atomically(cold_read_snapshot_file, json.dumps(saved, indent=1, ensure_ascii=False) + "\n", 0o600)
        result["cold_read_snapshot_file"] = str(cold_read_snapshot_file)
        if counts_rounds:
            try:
                names_root_cause = add_cold_read_round(
                    rounds_log,
                    agent=agent,
                    session_id=session_id,
                    doc_id=cold_read_snapshot["doc_id"],
                    tab_id=target.tab_id,
                    title=target.title,
                    revision_id=target.revision_id,
                    text=target.text.rstrip(),  # as the briefs show it. A suggested deletion of the last paragraph leaves a line break at the end
                    found_problems=output_state == "findings_listed",
                ).root_cause_named
            except OSError as error:
                warnings.append(
                    f"the log of rounds, {rounds_log}, couldn't be read or written: {error.strerror or error}. So this read isn't counted among your reads in a row of this doc. "
                    "The read itself counts, so don't run it again for this.\nTell prose_review_system_manager what failed, with SendMessage."
                )
    # Said only now, when nothing can fail any more: after an error, an agent that read this would skip a read that it needs.
    it_counts = "" if reasons else " The read counts, so don't run it again for this."
    if excused_failure:
        warnings.append(excused_failure + it_counts)
        print(f"{RUN_COLD_READ_TOOL_NAME}: {' '.join(warnings[-1].split())}", file=sys.stderr)
    warnings += [warning + it_counts for warning in dropped]
    if reasons:
        return {**result, "output_state": "error", "reasons": reasons}
    finish = "If the undefined list names a tag or a subtype, replace it with one that NN_glossary defines, or ask pinfo_manager to define it."
    if is_cold_read:
        kind = "full" if args.full else "fast"
        finish += f" When every read that step 1 of the cold-read skill asks for is done and its findings are settled, a {kind} read is finished."
        if args.full and target.doc:
            check = f"nn-gdocs --account {args.account} check_cold_read {target.doc_id or target.doc}"
            finish += (
                f" Then record it, if the doc has several tabs only once each tab that needs it has had a full read: nn-gdocs --account {args.account} "
                f"doc_full_review_record {target.doc_id or target.doc} --fingerprint FINGERPRINT. "
            )
            read_fingerprint = (cold_read_snapshot or {}).get("fingerprint")
            if read_fingerprint:
                finish += f"If the read led to no fix, FINGERPRINT is {read_fingerprint}, which stands for the text that the readers saw. After fixes, it is what {check} prints then."
            else:
                finish += f"FINGERPRINT is what {check} prints after your fixes."
    if output_state == "clean":
        return {**result, "output_state": output_state, "next": finish}
    if target.doc:
        apply = f"If any change is left, apply it with `nn-gdocs --account {args.account} doc_change_list_apply {target.doc} --changes {args.doc_change_list_file}`."
    else:
        apply = (
            f"Make the changes in {args.file} yourself, because the applier writes only to Google Docs. "
            "If the file is exported from a Google Doc, change that doc instead."
        )
    pointer = f"{ROOT_CAUSE_POINTER} " if names_root_cause else ""
    repeated = sum(f["repeated"] for findings in findings_by_reader.values() for f in findings)
    about_repeated = (
        f"Findings that end with{REPEATED_MARK}: {repeated}. If you know that the problem in one was left as it is on purpose, drop it without weighing it again. "
        if repeated
        else ""
    )
    result["next"] = (
        f"{pointer}First triage the doc_change_list and the unplaced findings, which both start with the most harmful, as step 2 of the cold-read skill says: drop only "
        f"those that it lets you drop, and turn clear fixes into replace changes. {about_repeated}{apply} {finish}"
    )
    return {**result, "output_state": output_state}


def run_cold_read_cli(
    argv: Sequence[str] | None = None,
    *,
    runner: Runner = subprocess.run,
    job_runner: JobRunner = run_reader_job,
    nn_gdocs_bin: Path = NN_GDOCS_DEFAULT_BIN,
    home: Path | None = None,
    pack_dir: Path = MINI_AGENT_PACK_DIR,
    cold_read_snapshots_dir: Path = COLD_READ_SNAPSHOTS_DIR,
    rounds_log: Path = COLD_READ_ROUNDS_LOG,
) -> int:
    parser = build_run_cold_read_parser()
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    if args.title and args.doc:
        parser.error("--title is for --file; a Google Doc's own title is used")
    if args.full and args.model is not None:
        parser.error("--full and --model can't go together, because a full read takes models of two companies. Use --reader to name the readers instead")
    if args.model is not None and check_mini_agent_model(args.model):
        parser.error(f"--model: {check_mini_agent_model(args.model)}")
    warnings: list[str] = []
    try:
        result = _run(
            args,
            runner=runner,
            job_runner=job_runner,
            nn_gdocs_bin=nn_gdocs_bin,
            home=home or Path.home(),
            pack_dir=pack_dir,
            cold_read_snapshots_dir=cold_read_snapshots_dir,
            rounds_log=rounds_log,
            warnings=warnings,
        )
    except (RunColdReadError, GlossaryReadError, MiniAgentStartError) as exc:
        result = {"output_state": "error", "reasons": [str(exc)]}
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"unexpected {type(exc).__name__}: {exc}"]}
    if warnings:
        result["warnings"] = warnings
    return print_tool_output(RUN_COLD_READ_TOOL_NAME, result, RUN_COLD_READ_EXIT_CODES)


if __name__ == "__main__":
    print("run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
