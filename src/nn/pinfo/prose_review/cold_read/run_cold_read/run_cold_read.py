"""Cold-read one doc with reader mini-agents and write their findings as a doc_change_list of comments.

Usage:
    uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read (--doc DOC | --file PATH) --doc_change_list_file OUT
        [--full | --reader sentence_restater | --reader defect_hunt | --reader writing_guide_checker] [--title TITLE] [--zero_context]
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

writing_guide_checker checks a doc whose title ends in __SUBTYPE against the guide for that kind of doc, WRITING_GUIDES_DIR/
SUBTYPE_writing__runbook.md, and gets no context pack.

Without --reader, the tool makes a fast cold read: defect_hunt runs. With --full it makes a full one: defect_hunt runs
twice, the second time under the name defect_hunt_2, and sentence_restater once, so that models of two companies read the
doc. In both, writing_guide_checker runs too if the doc has a guide and --zero_context isn't given. defect_hunt runs on a GPT
model through codex (cold_read_codex__mini_agent_setup.json, codex_reader_run.py), and sentence_restater and writing_guide_checker on a Claude model (cold_read__mini_agent_setup.json). --model puts every reader on that model, so it can't go with --full.
A read takes about 5 minutes, and up to 20 for a very long page.

If defect_hunt fails in a fast read, for example because codex has no credits left, sentence_restater reads the doc in its
place, and stderr and the list warnings say so. No other read has a stand-in. If only one of the two defect_hunt runs of a
full read fails, the read still counts as full, and stderr and the list warnings name the run that failed. Any other
reader that fails makes the read an error.

A doc or file whose title ends in __messages holds messages of which an agent gets only one at a time, one in each "## " section. There, each
section goes to readers of its own, who see only that section, and a reader that fails is started once more. With --doc, a section that the last
read has already seen word for word is left out, unless --reader or --zero_context is given. sections_read says how many were read, and the names of the files beside OUT hold
section_N. A full read of 40 messages takes about ten minutes and costs about $6.

A comment starts "Cold read: ", so that whoever sorts the findings doesn't see which reader gave one; the reports show it.
Only writing_guide_checker's comments name their reader, because they are checked against the guide: "Cold read (writing_guide_checker): ".
With --zero_context, the brackets hold "zero-context" too.

Every brief opens the document with its metadata (cold_read_about_document__prompt.md): its title, what the subtype
in the title means, its header line, and what each tag in that line means, both from NN_glossary. A file's title
is its name without .md, unless --title gives the real one, which an exported doc's file doesn't hold.

For a doc whose title is SUBSYSTEM__test_plan, each defect_hunt also gets the Google Doc SUBSYSTEM__contract, after the doc's text, except with
--zero_context: without it, most findings ask for what the contract says. If it can't be read, stderr and the list warnings say so, and the read
goes on without it.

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
answered, or the read can do without the one that failed. A read by writing_guide_checker alone saves none, because writing_guide_checker
doesn't check whether the doc can be understood. The cold_read_snapshot is
COLD_READ_SNAPSHOTS_DIR/DOC-ID.json (the last read only): the text with every pending suggestion applied and the header
left out, as nn-gdocs check_cold_read --with_text gives it. check_cold_read later compares the doc with it to say
whether a new cold read is due. A doc it calls exempt gets no cold_read_snapshot. The cold_read_snapshot names the Claude session that ran
the tool, so that cold_read_linked_docs_hook knows whose fixes the read covers; that hook later replaces the text with
the doc's text after those fixes. It also holds the text of the doc's last full read, with that read's time, session,
fingerprint and FULL_READ_CHECK_VERSION (FULL_READ_FIELDS): a fast read takes them over from the cold_read_snapshot that it replaces. Its field findings holds the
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
one, steps_after_the_read begins by naming the root-cause skill.

The doc_change_list is raw: triage it (the cold-read skill, step 2) before applying it. Stdout is one JSON object.
Exit 0 if the doc read clean (no findings), 1 if findings were written to the doc_change_list, 2 on any error,
including a reader that failed (a lost answer is never a clean read), apart from the two exceptions above.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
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
from nn.pinfo.prose_review.cold_read.run_cold_read.contract_of_test_plan import is_test_plan, read_contract_of_test_plan
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import (
    REPEATED_MARK,
    WRITING_GUIDE_READER,
    ColdReadTarget,
    ReaderFindings,
    build_doc_change_list,
    note_repeated_findings,
)
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_header_find import LINK_TARGET, TAG, find_header
from nn.pinfo.prose_review.cold_read.run_cold_read.message_sections__common import (
    NO_MESSAGES,
    ONE_MESSAGE_FILE,
    MessageSection,
    find_held_sections,
    find_message_headings,
    is_file_of_messages,
    split_google_doc,
    split_into_sections,
)
from nn.pinfo.prose_review.cold_read.run_cold_read.visible_text__common import accepted_visible_text, add_sentence_ids, visible_text_from_gdocs_read
from nn.pinfo.prose_review.glossary_read__common import (
    GlossaryReadError,
    build_glossary_pack,
    choose_reader_glossary,
    find_text_owner,
    list_meanings,
    read_all_glossaries,
    warn_of_unknown_owner,
)
from nn.pinfo.prose_review.suggestions_accept__common import accept_suggestions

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
SUBTYPE = re.compile(r"__([A-Za-z][A-Za-z0-9_-]*)$")
READERS_AT_ONCE = 10  # only a file of messages has so many
TRIES_PER_MESSAGE_READER = 2  # its read has many readers, and one that fails would spoil it all
LOG_TITLE_MAX_CHARS = 45  # keeps a log file's name under the 255 bytes a file system allows, in any script
# What a cold_read_snapshot says of the doc's last full read, which may be an earlier read than the one that left it.
FULL_READ_FIELDS = ("full_read_text", "full_read_at", "full_read_fingerprint", "full_read_session_id", "full_read_check_version")
FULL_READ_CHECK_VERSION = 1  # raise it when a full read's readers or prompts change so that they could find more: then changed_docs_cold_read makes all again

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


@dataclass(frozen=True, eq=False)
class ReaderJob:
    """One reader, with what it is given."""

    reader: str
    setup: MiniAgentSetup
    pack: MiniAgentContextPack
    target: ColdReadTarget  # its text is what this reader sees: the whole doc, or one section
    brief: str
    section: MessageSection | None  # in a file of messages

    @property
    def file_label(self) -> str:
        return f"section_{self.section.number}__{self.reader}" if self.section else self.reader

    @property
    def description(self) -> str:
        return f"the {self.reader} reader" + (f" of the section {self.section.name}" if self.section else "")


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


def build_cold_read_brief(
    reader: str, target: ColdReadTarget, about: ColdReadAbout, *, zero_context: bool = False, is_one_message: bool = False, contract: str | None = None
) -> str:
    """contract: what read_contract_of_test_plan gave, for a reader that gets it."""
    if reader == SECOND_FAST_READER:
        reader = FAST_READER
    if reader == WRITING_GUIDE_READER:
        guide = find_writing_guide(about)
        prompt = f"{read_prompt_file(COLD_READ_WRITING_GUIDE_FILE).rstrip()}\n\n===== WRITING GUIDE: {guide.stem} =====\n{guide.read_text(encoding='utf-8').rstrip()}\n===== END WRITING GUIDE ====="
    else:
        prompt = read_reader_prompt((COLD_READ_ZERO_CONTEXT_READERS if zero_context else COLD_READ_READERS)[reader])
    shown = add_sentence_ids(target.text) if reader in COLD_READ_SENTENCE_ID_READERS else target.text
    answer_format = read_reader_prompt(COLD_READ_ANSWER_FORMAT_FILE)
    facts = build_about_document(about) + (f"\n\n{read_prompt_file(ONE_MESSAGE_FILE)}" if is_one_message else "")
    document = f"===== TARGET DOCUMENT: {target.title} =====\n{shown.rstrip()}\n===== END TARGET DOCUMENT ====="
    return "\n\n".join(part for part in (prompt, facts, document, contract, answer_format) if part) + "\n"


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
    values = (cold_read_snapshot["text"], cold_read_snapshot["read_at"], cold_read_snapshot.get("fingerprint"), session_id, FULL_READ_CHECK_VERSION)
    return dict(zip(FULL_READ_FIELDS, values, strict=True))


def read_cold_read_target(args: argparse.Namespace, *, runner: Runner, nn_gdocs_bin: Path) -> ColdReadTarget:
    if args.file:
        text, title = args.file.read_text(encoding="utf-8"), args.title or args.file.name.removesuffix(".md")
        sections = split_into_sections(text, find_message_headings(text)) if is_file_of_messages(title) else ()
        return ColdReadTarget(text=text, doc=None, title=title, revision_id=None, owner=find_text_owner(text, os.environ), sections=sections)
    data = _run_nn_gdocs(["read", args.doc, "--link_addresses"], "text", args, runner=runner, nn_gdocs_bin=nn_gdocs_bin)
    title = str(data.get("title") or args.doc)
    if is_file_of_messages(title):
        text, suggested, sections = split_google_doc(data["text"], data.get("suggestions"), data.get("code_blocks") or [])
    else:
        (text, suggested), sections = accepted_visible_text(data["text"], data.get("suggestions")), ()
    return ColdReadTarget(
        text=text,
        doc=args.doc,
        title=title,
        revision_id=data.get("revision_id"),
        doc_id=data.get("document_id"),
        tab_id=data.get("tab_id"),
        before_rule=data.get("header_before_first_hr") or None,
        suggested=suggested,
        owner=str(data.get("owner") or "") or None,
        owner_problem=str(data.get("drive_values_error") or "") or None,
        sections=sections,
    )


def cold_read_report_file(doc_change_list_file: Path, job: ReaderJob) -> Path:
    """Where a reader's report goes: next to the doc_change_list, named after it."""
    resolved = doc_change_list_file.resolve()
    return resolved.with_name(f"{resolved.stem}__{job.file_label}__report.md")


def cold_read_brief_file(doc_change_list_file: Path, job: ReaderJob) -> Path:
    """Where a reader's context pack and brief go: next to the doc_change_list, so another company's model can be given both."""
    resolved = doc_change_list_file.resolve()
    return resolved.with_name(f"{resolved.stem}__{job.file_label}__brief.md")


def cold_read_log_file(cold_read_snapshots_dir: Path, read_at: datetime, job: ReaderJob) -> Path:
    """Where the log of all cold reads keeps a reader's report: a new file for each read, sorted by time."""
    name = re.sub(r"[^\w.-]+", "_", job.target.title)[:LOG_TITLE_MAX_CHARS]
    return cold_read_snapshots_dir.with_name("cold_read_reports") / f"{read_at:%Y-%m-%dT%H%M%S.%fZ}__{name}__{job.file_label}.md"


def build_cold_read_report(job: ReaderJob, reply: str) -> str:
    """The doc's text as the reader saw it (with sentence ids, for readers that get them), then the reader's whole reply."""
    shown = add_sentence_ids(job.target.text) if job.reader in COLD_READ_SENTENCE_ID_READERS else job.target.text
    title = f"{job.target.title}, section {job.section.name}" if job.section else job.target.title
    return f"# Cold read ({job.reader}) of {title}\n\n## The doc as the reader saw it\n\n{shown.rstrip()}\n\n## The reader's report\n\n{reply.rstrip()}\n"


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


def describe_failures(jobs: Sequence[ReaderJob], records: dict[ReaderJob, dict]) -> list[str]:
    """Each reader that failed, and why. A reader that failed for the same reason in several sections is named once, with these sections."""
    sections: dict[tuple[str, tuple[str, str]], list[str]] = {}
    for job in jobs:
        if failure := why_reader_failed(records[job]):
            sections.setdefault((job.reader, failure), []).extend([job.section.name] if job.section else [])
    return [
        f"the {reader} reader failed ({output_state}){f' in the sections {", ".join(names)}' if len(names) > 1 else f' in the section {names[0]}' if names else ''}: {why.rstrip('.')}."
        for (reader, (output_state, why)), names in sections.items()
    ]


def add_up(values: Sequence[float | None]) -> float | None:
    """The sum of those that are known, or None if none is."""
    known = [value for value in values if value is not None]
    return sum(known) if known else None


def read_last_cold_read_snapshot(file: Path) -> dict:
    return json.loads(file.read_text(encoding="utf-8")) if file.is_file() else {}


def find_due_sections(target: ColdReadTarget, text: str | None, old_text: str | None) -> list[MessageSection]:
    """The sections that no reader has seen as they are now. text and old_text: the whole doc as it is now and as last read, or None if that isn't known or doesn't matter."""
    held = find_held_sections(target.sections, text, old_text) if text and old_text else set()
    return [section for section in target.sections if section not in held]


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
        help="make a full cold read: defect_hunt twice (the second run is called defect_hunt_2) and sentence_restater, on models of two companies, and writing_guide_checker "
        "as without this option. If only one of the two defect_hunt runs fails, the read still counts as full",
    )
    which.add_argument(
        "--reader",
        action="append",
        choices=sorted(COLD_READ_READERS),
        help="reader prompt; repeat for several (default: defect_hunt, and writing_guide_checker if the doc's kind has a writing guide and --zero_context isn't given)",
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
    has_messages = is_file_of_messages(target.title)
    if has_messages and not target.sections:
        raise RunColdReadError(f"{target.title} {NO_MESSAGES}")
    if target.owner_problem and not target.owner and len(glossaries) > 1 and not args.zero_context:
        warn_of_unknown_owner(RUN_COLD_READ_TOOL_NAME, target.owner_problem, warnings)
    glossary = choose_reader_glossary(glossaries, target.owner)
    pack = no_context_pack if args.zero_context else build_glossary_pack(setup, glossary)
    about = describe_cold_read_target(target, list_meanings(glossaries))
    readers = choose_readers(args.reader, about, zero_context=args.zero_context, full=args.full)
    has_stand_in = not (args.reader or args.full or args.model)
    contract = None
    if is_test_plan(target.title) and not args.zero_context and CODEX_READERS.intersection(readers):
        contract = read_contract_of_test_plan(RUN_COLD_READ_TOOL_NAME, target.title, args.account, runner=runner, nn_gdocs_bin=nn_gdocs_bin, warnings=warnings)
    base = {
        "doc": target.doc,
        "file": str(args.file) if args.file else None,
        "revision_id": target.revision_id,
        "title": about.title,
        "subtype": about.subtype,
        "header": about.header,
        "undefined_header_terms": [
            t for t, m in {**({about.subtype: about.subtype_meaning} if about.subtype else {}), **about.tag_meanings}.items() if m is None
        ],
        "full": args.full,
        "context": "zero" if args.zero_context else "minimal",
    }
    # writing_guide_checker alone doesn't check whether the doc can be understood, so it doesn't count as a cold read.
    is_cold_read = readers != [WRITING_GUIDE_READER]
    keeps_snapshot = target.doc and cold_read_snapshots_dir.is_dir() and is_cold_read
    # Fetched before the readers run, so that the cold_read_snapshot holds the text they read, not the author's later fixes.
    cold_read_snapshot = (
        read_cold_read_snapshot(args, target, runner=runner, nn_gdocs_bin=nn_gdocs_bin) if keeps_snapshot or (args.full and target.doc) else None
    )
    cold_read_snapshot_file = cold_read_snapshots_dir / f"{cold_read_snapshot['doc_id']}.json" if keeps_snapshot and cold_read_snapshot else None
    due: list[MessageSection | None] = [None]  # what each set of readers gets: one section, or the whole doc
    if has_messages:
        compares = cold_read_snapshot_file and not args.reader and not args.zero_context
        old_text = read_last_cold_read_snapshot(cold_read_snapshot_file).get("full_read_text" if args.full else "text") if compares else None
        due = [*find_due_sections(target, cold_read_snapshot["text"] if compares else None, old_text)]
        base["sections_read"] = len(due)

    def build_job(reader: str, section: MessageSection | None) -> ReaderJob:
        shown = replace(target, text=target.text[section.start : section.end]) if section else target
        shown_about = replace(about, header=None, tag_meanings={}) if section else about  # an agent that gets a message never sees the file's header
        return ReaderJob(
            reader=reader,
            setup=codex_setup if reader in CODEX_READERS else setup,
            pack=no_context_pack if reader == WRITING_GUIDE_READER else pack,
            target=shown,
            brief=build_cold_read_brief(
                reader,
                shown,
                shown_about,
                zero_context=args.zero_context,
                is_one_message=section is not None,
                contract=contract if reader in CODEX_READERS else None,
            ),
            section=section,
        )

    jobs = [build_job(reader, section) for section in due for reader in readers]
    stand_ins = {section: build_job(FAST_READER_STAND_IN, section) for section in due} if has_stand_in else {}
    agent, session_id = os.environ.get("NN_AGENT_NAME"), os.environ.get("CLAUDE_CODE_SESSION_ID")
    counts_rounds = cold_read_snapshot_file and not args.zero_context and agent and session_id and jobs
    if args.dry_run:
        planned = [f"run {job.description} ({len(job.brief)} characters of brief)" for job in jobs]
        planned += [f"write the brief of {job.description} to {cold_read_brief_file(args.doc_change_list_file, job)}" for job in jobs]
        planned += [f"write the report of {job.description} to {cold_read_report_file(args.doc_change_list_file, job)}" for job in jobs]
        planned.append(f"write the doc_change_list to {args.doc_change_list_file}")
        if cold_read_snapshots_dir.is_dir():
            planned.append(f"save a copy of each report in {cold_read_snapshots_dir.with_name('cold_read_reports')}")
        if cold_read_snapshot_file:
            planned.append(f"save what was read to {cold_read_snapshot_file}")
        if counts_rounds:
            planned.append(f"add a line for this read to {rounds_log}")
        return {**base, "output_state": "clean", "dry_run": True, "changed": True, "planned_actions": planned, "pack_sha256": pack.sha256}

    def run_reader(job: ReaderJob) -> dict:
        tries: list[dict] = []
        while not tries or (why_reader_failed(tries[-1]) and job.section and len(tries) < TRIES_PER_MESSAGE_READER):
            with tempfile.TemporaryDirectory(prefix="nn_cold_read_") as empty:
                tries.append(job_runner(job.setup, job.pack, job.brief, cwd=Path(empty), pack_dir=pack_dir))
        return {**tries[-1], "cost_usd": add_up([record.get("cost_usd") for record in tries]), "wall_s": add_up([record.get("wall_s") for record in tries])}

    # The readers that failed, but without which the read counts, by why it does.
    excused: dict[str, list[ReaderJob]] = {}
    with ThreadPoolExecutor(max_workers=READERS_AT_ONCE) as pool:
        records = dict(zip(jobs, pool.map(run_reader, jobs), strict=True))
        if has_stand_in:
            replaced = [job for job in jobs if job.reader == FAST_READER and why_reader_failed(records[job])]
            started = [stand_ins[job.section] for job in replaced]
            records |= zip(started, pool.map(run_reader, started), strict=True)
            why_it_counts = f"{FAST_READER_STAND_IN} read {'the messages there' if has_messages else 'the doc'} in its place, and finds fewer problems."
            excused[why_it_counts] = [job for job, stand_in in zip(replaced, started, strict=True) if why_reader_failed(records[stand_in]) is None]
    if args.full:
        failed_runs = [job for job in jobs if job.reader in (FAST_READER, SECOND_FAST_READER) and why_reader_failed(records[job])]
        failed_in = [job.section for job in failed_runs]
        excused["The other one of the two defect_hunt runs answered."] = [job for job in failed_runs if failed_in.count(job.section) == 1]
    excused_jobs = {job for failed in excused.values() for job in failed}
    excused_failures = [f"{failure} {why_it_counts}" for why_it_counts, failed in excused.items() for failure in describe_failures(failed, records)]
    reasons = [
        f"{failure} Run the tool again once, with another --doc_change_list_file, because a run replaces the files of the last one; "
        "if it fails the same way, report it to prose_review_system_manager."
        for failure in describe_failures([job for job in records if job not in excused_jobs], records)
    ]
    answers: list[ReaderFindings] = []
    reader_rows, dropped = [], []
    read_at = datetime.now(UTC)
    for job, record in sorted(records.items(), key=lambda item: item[0].section.number if item[0].section else 0):
        failure = why_reader_failed(record)
        findings = None if failure else kept_findings(record["answer"])
        brief_file, report_file = cold_read_brief_file(args.doc_change_list_file, job), cold_read_report_file(args.doc_change_list_file, job)
        row = {
            "reader": job.reader,
            **({"section": job.section.name} if job.section else {}),
            "model": job.setup.model,
            "output_state": failure[0] if failure else "answered",
            "findings": None if findings is None else len(findings),
            "cost_usd": record["cost_usd"],
            "wall_s": record["wall_s"],
            "brief_file": str(brief_file),
        }
        write_file_atomically(brief_file, f"{job.pack.text.rstrip()}\n\n{job.brief}", 0o600)
        reply, log_file = record.get("result"), cold_read_log_file(cold_read_snapshots_dir, read_at, job)
        if isinstance(reply, str) and reply.strip():
            report = build_cold_read_report(job, reply)
            write_file_atomically(report_file, report, 0o600)
            if cold_read_snapshots_dir.is_dir():
                write_file_atomically(log_file, report, 0o600)
            row["report_file"] = str(report_file)
        reader_rows.append(row)
        if findings is None:
            continue
        answers.append(ReaderFindings(job.reader, job.section, findings))
        if blank := len(record["answer"]["findings"]) - len(findings):
            # A caller such as changed_docs_cold_read deletes the report with its temporary folder, but not the log.
            lasting_copy = f", or in its lasting copy, {log_file}" if log_file.exists() else ""
            dropped.append(
                f"{job.description} gave {blank} of its {blank + len(findings)} findings with an empty problem, so they were dropped: "
                f"look for them in its report, {report_file}{lasting_copy}."
            )
    # Read only now: another read of the doc may have ended while these readers ran.
    # writing_guide_checker alone saves none, but its findings can be repeated too
    last_snapshot_file = cold_read_snapshot_file or cold_read_snapshots_dir / f"{target.doc_id}.json"
    last_snapshot = read_last_cold_read_snapshot(last_snapshot_file) if target.doc else {}
    last_findings = last_snapshot.get("findings", [])
    # Since the last read. An account that may only comment on the doc gets no revision_id, so then nobody can tell.
    is_unedited = target.revision_id is not None and last_snapshot.get("revision_id") == target.revision_id
    answers = [replace(answer, findings=note_repeated_findings(answer.findings, [] if is_unedited else last_findings)) for answer in answers]
    changes, unplaced = build_doc_change_list(answers, target, zero_context=args.zero_context)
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
        new_findings = [{"anchor": f.get("anchor"), "problem": f["problem"]} for answer in answers for f in answer.findings]
        saved = {
            **cold_read_snapshot,
            **(build_full_read_fields(cold_read_snapshot, session_id) if args.full else find_last_full_read(last_snapshot)),
            "session_id": session_id,
            "readers": list(dict.fromkeys(answer.reader for answer in answers)),
            "models": sorted({job.setup.model for job, record in records.items() if why_reader_failed(record) is None}),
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
                    text="".join(
                        target.text[section.start : section.end] if section else target.text for section in due
                    ).rstrip(),  # as the briefs show it. A suggested deletion of the last paragraph leaves a line break at the end
                    found_problems=output_state == "findings_listed",
                ).root_cause_named
            except OSError as error:
                warnings.append(
                    f"the log of rounds, {rounds_log}, couldn't be read or written: {error.strerror or error}. So this read isn't counted among your reads in a row of this doc. "
                    "The read itself counts, so don't run it again for this.\nTell prose_review_system_manager what failed, with SendMessage."
                )
    # Said only now, when nothing can fail any more: after an error, an agent that read this would skip a read that it needs.
    it_counts = "" if reasons else " The read counts, so don't run it again for this."
    if excused_failures:
        warnings += [failure + it_counts for failure in excused_failures]
        print(f"{RUN_COLD_READ_TOOL_NAME}: {' '.join(f'{" ".join(excused_failures)}{it_counts}'.split())}", file=sys.stderr)
    warnings += [warning + it_counts for warning in dropped]
    if reasons:
        return {**result, "output_state": "error", "reasons": reasons}
    finish = "" if due else "A reader has already seen every message as it is now, so no reader ran. "
    finish += "If the undefined_header_terms list names a tag or a subtype, replace it with one that NN_glossary defines, or ask pinfo_manager to define it."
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
        return {**result, "output_state": output_state, "steps_after_the_read": finish}
    sources = "Each statement that a fix adds needs a source: code, a doc or a message, or yourself, if it is an instruction that is yours to give. "
    if target.doc:
        changes_file = shlex.quote(str(args.doc_change_list_file))
        apply = (
            f"{sources}If any change is left, first count the words that the fixes add, with `uv run python -m nn.pinfo.prose_review.page_growth_check {changes_file} --doc {shlex.quote(target.doc)} --account {args.account}`. "
            "If it says over_limit, shorten the fixes once, without losing a condition or a limit. "
            "Then check every replacement against the text that it replaces, as the end of step 2 of the skill says. Then apply them, even if they are still over the limit, with "
            f"`nn-gdocs --account {args.account} doc_change_list_apply {shlex.quote(target.doc)} --changes {changes_file}`."
        )
    else:
        apply = (
            f"{sources}Check every replacement against the text that it replaces, as the end of step 2 of the skill says. Then make the changes in {args.file} yourself, because the applier writes only to Google Docs. "
            "If the file is exported from a Google Doc, change that doc instead."
        )
    pointer = f"{ROOT_CAUSE_POINTER} " if names_root_cause else ""
    repeated = sum(f["repeated"] for answer in answers for f in answer.findings)
    about_repeated = (
        f"Findings that end with{REPEATED_MARK}: {repeated}. If you know that the problem in one was left as it is on purpose, drop it without weighing it again. "
        if repeated
        else ""
    )
    result["steps_after_the_read"] = (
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
