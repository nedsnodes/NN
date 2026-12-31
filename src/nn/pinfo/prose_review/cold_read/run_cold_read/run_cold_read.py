"""Cold-read one doc with reader mini-agents and write their findings as a doc_change_list of comments.

Usage:
    uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read (--doc DOC | --file PATH) --doc_change_list_file OUT
        [--full | --reader sentence_restater | --reader defect_hunt | --reader general_prompt_reader | --reader writing_guide_checker] [--with_reader NAME] [--title TITLE] [--zero_context]
        [--without_codex] [--account claude] [--model MODEL] [--dry_run]

--doc reads a Google Doc through nn-gdocs (as --account) and reviews its visible text, as if every pending suggestion were
accepted: inline links keep only their text and heading marks are dropped, because the doc_change_list applier matches
anchors against visible text. --file reviews a local text file as it stands. Each --reader is one mini-agent cold read with
the cold-read setup (src/nn/pinfo/prose_review/cold_read/), run in parallel. Their findings become
{"op": "comment", "doc": DOC, "find": ANCHOR, "text": COMMENT} changes, the most harmful first, for nn-gdocs
doc_change_list_apply. Each reader says how much harm a finding does and gives its findings worst first; the list goes by
the harm, then by the place in the reader's own list. Findings of several readers that are the same problem are joined into one first, by an AI judge
(finding_joining.py). Findings whose spans overlap are merged into one comment, which
stands where its worst finding would, and findings whose anchor is missing
from the text, occurs more than once or touches a pending suggestion are listed under unplaced instead.

writing_guide_checker checks a doc whose title ends in __SUBTYPE against the guide for that kind of doc, WRITING_GUIDES_DIR/
SUBTYPE_writing__runbook.md, and gets no context pack.

Without --reader, the tool makes a fast cold read: defect_hunt runs. With --full it makes a full one: defect_hunt runs
twice, the second time under the name defect_hunt_2, and sentence_restater once, so that models of two companies read the
doc. In both, general_prompt_reader runs too: an Opus model with the simplest prompt and none of our rules
(general_prompt_reader__mini_agent_setup.json). So does writing_guide_checker if the doc has a guide and --zero_context isn't given. With
--with_reader, one or two more run beside them, each with one question about the terms of the glossaries: misused_terms_checker looks for terms
used against their definitions, and paraphrased_terms_checker for words in place of which a term would say more. defect_hunt runs on a GPT
model through codex (cold_read_codex__mini_agent_setup.json, codex_reader_run.py), and sentence_restater and writing_guide_checker on a Claude model (cold_read__mini_agent_setup.json). --model puts every reader on that model, so it can't go with --full.
A read takes about 5 minutes, and up to 20 for a very long page.

If defect_hunt fails in a fast read, for example because codex has no credits left, sentence_restater reads the doc in its
place, and stderr and the list warnings say so. With --without_codex, it does so from the start, and nothing that needs codex runs. No other read has a stand-in. If general_prompt_reader or one of the two for
terms fails, the read counts without it, and only the list warnings say so, unless --reader asked for nobody else. If only one of the two defect_hunt runs of a
full read fails, the read still counts as full, and stderr and the list warnings name the run that failed. Any other
reader that fails makes the read an error.

A doc or file whose title ends in __messages holds messages of which an agent gets only one at a time, one in each "## " section. There, each
section goes to readers of its own, who see only that section, and a reader that fails is started once more. With --doc, a section that the last
read has already seen word for word is left out, unless --reader or --zero_context is given. sections_read says how many were read, and the names of the files beside OUT hold
section_N. A full read of 40 messages takes about ten minutes and costs about $6.

A comment starts "Cold read: ", so that whoever sorts the findings doesn't see which reader gave one. OUT-STEM__found_by.json and the reports show it.
Only writing_guide_checker's comments name their reader, because they are checked against the guide: "Cold read (writing_guide_checker): ".
With --zero_context, the brackets hold "zero-context" too.

Every brief opens the document with its metadata (cold_read_about_document__prompt.md): its title, what the subtype
in the title means, its header line, and what each tag in that line means, both from NN_glossary. A file's title
is its name without .md, unless --title gives the real one, which an exported doc's file doesn't hold.

For a doc whose title is SUBSYSTEM__test_plan, each defect_hunt also gets the Google Doc SUBSYSTEM__contract, after the doc's text, except with
--zero_context: without it, most findings ask for what the contract says. For a design, SUBSYSTEM__HLD, it gets the first contract that the
design's header links to, if there is one. If the contract can't be read, stderr and the list warnings say so, and the read goes on without it.

By default each reader gets NN_glossary and the glossary of the subsystem of the doc's owner, if it has one (glossaries_list.json).
A --file belongs to the owner in its header, or else to the named agent that runs the command. Both are read live from their Google Docs as --account when the run starts, as if every
pending suggestion there were accepted. If that read fails, the run uses the file in this checkout, and stderr and a list warnings say so (glossary_read__common.py).
--zero_context gives it no glossary: the reader sees only the doc's text and metadata, and gets its zero-context prompt, which says it
has no standing context (COLD_READ_ZERO_CONTEXT_READERS). Use it for docs that must work for an
agent with no other context, such as NN_glossary itself.

Each reader's whole report is also written next to the doc_change_list, as OUT-STEM__READER__report.md, after the doc's
text with the sentence ids the reader saw. Every finding is in the doc_change_list, under unplaced, or, if it was joined into
another, under joined in OUT-STEM__found_by.json, so nobody needs to open the report, with one exception: a finding whose problem is empty is dropped, and a warning says to look for it there.

Everything each reader was given (its context pack, then its brief) is written there too, as OUT-STEM__READER__brief.md.
A full cold read gives that one file to another company's model, so that every reader gets the same context.

For --doc, once every file is written, the tool saves a cold_read_snapshot if the read counts: every reader has
answered, or the read can do without the one that failed. A read by writing_guide_checker or general_prompt_reader alone, or by these two,
saves none, because they don't check as the others do whether the doc can be understood. The cold_read_snapshot is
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

If cases are kept for the text because it once misled an agent, steps_after_the_read ends with the commands that try the new text on them
(kept_cases_reminder_build.py). They are found by the text's whole title.

Once its readers have ended, the read adds a line to the log of review results (review_results_log__common.py): what each reader found, and what it cost.

The doc_change_list is raw: triage it (the cold-read skill, step 2) before applying it. Stdout is one JSON object.
Exit 0 if the doc read clean (no findings), 1 if findings were written to the doc_change_list, 2 on any error,
including a reader that failed (a lost answer is never a clean read), apart from the three exceptions above.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    MINI_AGENT_PACK_DIR,
    NN_GDOCS_DEFAULT_BIN,
    JobRunner,
    MiniAgentStartError,
    check_mini_agent_model,
    read_mini_agent_setup,
    run_job_in_empty_folder,
)
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.review_results_log__common import ReviewTarget
from nn.pinfo.prose_review.cold_read.any_reader_run import run_any_reader
from nn.pinfo.prose_review.cold_read.codex_reader_run import CODEX_MODEL_START
from nn.pinfo.prose_review.cold_read.run_cold_read.cold_read_rounds import COLD_READ_ROUNDS_LOG, ROOT_CAUSE_POINTER, add_cold_read_round
from nn.pinfo.prose_review.cold_read.run_cold_read.cold_read_run_log import log_cold_read
from nn.pinfo.prose_review.cold_read.run_cold_read.cold_read_target_read import (
    RunColdReadError,
    Runner,
    read_cold_read_snapshot,
    read_cold_read_target,
)
from nn.pinfo.prose_review.cold_read.run_cold_read.cold_readers import (
    CODEX_READERS,
    COLD_READ_DIR,
    COLD_READ_READERS,
    FAST_READER,
    FAST_READER_STAND_IN,
    READERS_WITH_ONLY_THEIR_PROMPT,
    SECOND_FAST_READER,
    build_cold_read_brief,
    build_cold_read_zero_context_pack,
    choose_readers,
    describe_cold_read_target,
    list_prompt_files,
)
from nn.pinfo.prose_review.cold_read.run_cold_read.contract_of_doc import find_own_contract, read_own_contract
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import (
    GENERAL_READER,
    REPEATED_MARK,
    TERM_READERS,
    WRITING_GUIDE_READER,
    ColdReadTarget,
    ReaderFindings,
    build_doc_change_list,
    build_found_by,
    note_repeated,
    place_findings,
)
from nn.pinfo.prose_review.cold_read.run_cold_read.finding_joining import join_repeats
from nn.pinfo.prose_review.cold_read.run_cold_read.finding_repeats__common import read_judge_prompt
from nn.pinfo.prose_review.cold_read.run_cold_read.kept_cases_reminder_build import build_kept_cases_reminder
from nn.pinfo.prose_review.cold_read.run_cold_read.message_sections__common import (
    NO_MESSAGES,
    MessageSection,
    find_held_sections,
    is_file_of_messages,
)
from nn.pinfo.prose_review.cold_read.run_cold_read.reader_jobs import (
    ReaderJob,
    add_up,
    build_cold_read_report,
    cold_read_brief_file,
    cold_read_log_file,
    cold_read_report_file,
    describe_failures,
    found_by_file,
    kept_findings,
    why_reader_failed,
)
from nn.pinfo.prose_review.glossary_read__common import (
    GlossaryReadError,
    build_glossary_pack,
    choose_reader_glossary,
    list_meanings,
    read_all_glossaries,
    warn_of_unknown_owner,
)
from nn.pinfo.prose_review.review_results.cold_read_run_line__common import log_without_fail

RUN_COLD_READ_TOOL_NAME = "run_cold_read"
PROMISES_UNCHECKED = "changed_promises_unchecked"
RUN_COLD_READ_EXIT_CODES = {"clean": 0, "findings_listed": 1, PROMISES_UNCHECKED: 1, "error": 2}
COLD_READ_SETUP_FILE = COLD_READ_DIR / "cold_read__mini_agent_setup.json"
COLD_READ_CODEX_SETUP_FILE = COLD_READ_DIR / "cold_read_codex__mini_agent_setup.json"
COLD_READ_SNAPSHOTS_DIR = Path.home() / ".local" / "state" / "nn-agents" / "cold_reads"
READERS_AT_ONCE = 10  # only a file of messages has so many
TRIES_PER_MESSAGE_READER = 2  # its read has many readers, and one that fails would spoil it all
# What a cold_read_snapshot says of the doc's last full read, which may be an earlier read than the one that left it.
FULL_READ_FIELDS = ("full_read_text", "full_read_at", "full_read_fingerprint", "full_read_session_id", "full_read_check_version")
# Raise it when a full read's readers or prompts change so that they could find more, unless only in one kind of doc, such as in a design that is read with its
# contract: then changed_docs_cold_read makes all again. general_prompt_reader is no reason to: each doc gets it at its next read anyway.
FULL_READ_CHECK_VERSION = 1


def find_last_full_read(cold_read_snapshot: dict) -> dict:
    """What a cold_read_snapshot says of the doc's last full read (FULL_READ_FIELDS), or {} if it doesn't know one."""
    return {name: cold_read_snapshot[name] for name in FULL_READ_FIELDS if name in cold_read_snapshot}


def build_full_read_fields(cold_read_snapshot: dict, session_id: str | None) -> dict:
    """FULL_READ_FIELDS for the full read by this session that left this cold_read_snapshot."""
    values = (cold_read_snapshot["text"], cold_read_snapshot["read_at"], cold_read_snapshot.get("fingerprint"), session_id, FULL_READ_CHECK_VERSION)
    return dict(zip(FULL_READ_FIELDS, values, strict=True))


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
            "Exit 0 if the doc read clean, 1 if findings were written to the doc_change_list, or if the doc is a contract whose changed promises must be "
            "checked first (changed_promises_unchecked), 2 on any error."
        ),
    )
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--doc", help="Google Doc ID or URL to cold-read (read through nn-gdocs as --account)")
    src.add_argument("--file", type=Path, help="local text or Markdown file to cold-read instead of a Google Doc")
    p.add_argument(
        "--title",
        help="the doc's title, for a --file whose name isn't its title (default: the file name without .md). For a draft of a Google Doc, or its export under "
        "another name, such as SKILL.md, give the doc's whole title: the cases kept for a text that once misled an agent are found only by it",
    )
    p.add_argument("--doc_change_list_file", type=Path, required=True, help="where to write the doc_change_list (a JSON list)")
    which = p.add_mutually_exclusive_group()
    which.add_argument(
        "--full",
        action="store_true",
        help="make a full cold read: defect_hunt twice (the second run is called defect_hunt_2) and sentence_restater, on models of two companies, and general_prompt_reader "
        "and writing_guide_checker as without this option. If only one of the two defect_hunt runs fails, the read still counts as full",
    )
    which.add_argument(
        "--reader",
        action="append",
        choices=sorted(COLD_READ_READERS),
        help="reader prompt; repeat for several (default: defect_hunt and general_prompt_reader, and writing_guide_checker if the doc's kind has a writing guide and --zero_context isn't given)",
    )
    p.add_argument(
        "--with_reader",
        action="append",
        choices=TERM_READERS,
        help="one more reader beside those of a fast or full read; repeat for both. misused_terms_checker looks for terms of the glossaries that the doc uses against "
        "their definitions, paraphrased_terms_checker for words of the doc in place of which a term would say more. Not with --reader or --zero_context",
    )
    p.add_argument(
        "--zero_context",
        action="store_true",
        help="give readers only the doc's text and metadata, without NN_glossary (for foundational and newcomer docs)",
    )
    p.add_argument(
        "--without_codex",
        action="store_true",
        help="make a fast cold read with sentence_restater in place of defect_hunt, for a time in which codex is to be spared. Not with --full, --reader or --model",
    )
    p.add_argument(
        "--allow_unchecked_promises",
        action="store_true",
        help="read a contract also if its changed promises haven't been checked. Only for a time in which contract_promise_checker is down: afterwards they count as read",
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
    logged: dict[str, str | None],
) -> dict:
    """logged: gets review_run_id once a reader was started, for the output, also if the read fails after that."""
    glossaries = read_all_glossaries(RUN_COLD_READ_TOOL_NAME, account=args.account, nn_gdocs=nn_gdocs_bin, home=home, runner=runner, warnings=warnings)
    added = args.with_reader or []
    own_setup_files = {reader: COLD_READ_DIR / f"{reader}__mini_agent_setup.json" for reader in (GENERAL_READER, *added)}
    setup, codex_setup = map(read_mini_agent_setup, (COLD_READ_SETUP_FILE, COLD_READ_CODEX_SETUP_FILE))
    own_setups = {reader: read_mini_agent_setup(file) for reader, file in own_setup_files.items()}
    setup_files = {setup.kind: COLD_READ_SETUP_FILE, codex_setup.kind: COLD_READ_CODEX_SETUP_FILE}
    setup_files |= {own_setups[reader].kind: file for reader, file in own_setup_files.items()}
    if args.model:
        setup = codex_setup = replace(codex_setup if args.model.startswith(CODEX_MODEL_START) else setup, model=args.model)
        own_setups = {reader: replace(own, model=args.model) for reader, own in own_setups.items()}
    no_context_pack = build_cold_read_zero_context_pack()
    target = read_cold_read_target(args, runner=runner, nn_gdocs_bin=nn_gdocs_bin)
    has_messages = is_file_of_messages(target.title)
    if has_messages and not target.sections:
        raise RunColdReadError(f"{target.title} {NO_MESSAGES}")
    if target.owner_problem and not target.owner and len(glossaries) > 1 and not args.zero_context:
        warn_of_unknown_owner(RUN_COLD_READ_TOOL_NAME, target.owner_problem, warnings)
    glossary = choose_reader_glossary(glossaries, target.owner)
    pack = no_context_pack if args.zero_context else build_glossary_pack(setup, glossary)
    own_packs = {reader: no_context_pack if args.zero_context else build_glossary_pack(own, glossary) for reader, own in own_setups.items()}
    about = describe_cold_read_target(target, list_meanings(glossaries))
    readers = choose_readers(args.reader, about, zero_context=args.zero_context, full=args.full, without_codex=args.without_codex, added=added)
    if args.without_codex:
        warnings.append(f"codex was left out, as --without_codex asked, so {FAST_READER_STAND_IN} reads in place of {FAST_READER}, and finds fewer problems.")
    has_stand_in = not (args.reader or args.full or args.model or args.without_codex)
    contract, contract_file = None, None
    if not args.zero_context and CODEX_READERS.intersection(readers) and (own := find_own_contract(target)):
        contract = read_own_contract(RUN_COLD_READ_TOOL_NAME, own, args.account, runner=runner, nn_gdocs_bin=nn_gdocs_bin, warnings=warnings)
        contract_file = own.prompt_file if contract else None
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
    # These two alone don't check as the others do whether the doc can be understood, so theirs doesn't count as a cold read.
    is_cold_read = not {WRITING_GUIDE_READER, GENERAL_READER}.issuperset(readers)
    keeps_snapshot = target.doc and cold_read_snapshots_dir.is_dir() and is_cold_read
    # Fetched before the readers run, so that the cold_read_snapshot holds the text they read, not the author's later fixes.
    cold_read_snapshot, are_promises_unchecked = (
        read_cold_read_snapshot(args, target, runner=runner, nn_gdocs_bin=nn_gdocs_bin) if keeps_snapshot or (args.full and target.doc) else (None, False)
    )
    if keeps_snapshot and are_promises_unchecked and not args.allow_unchecked_promises:
        reason = (
            f"no reader was started, because {about.title} is a contract with changed promises that contract_promise_checker hasn't seen, and after a read of "
            "the whole page they would count as read. First run this, and change nothing in the doc yet, because your fixes would count as unchecked too: "
            f"uv run --project ~/NN python -m nn.pinfo.prose_review.changed_paragraphs_cold_read --doc {target.doc_id or target.doc} --account {args.account}\n"
            "Then run this command again at once, and settle the findings of both reads together. Only if prose_review__AA, step 2, says that the checker is down, add --allow_unchecked_promises instead."
        )
        return {"output_state": PROMISES_UNCHECKED, "reasons": [reason]}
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
        own_setup = codex_setup if reader in CODEX_READERS else own_setups.get(reader, setup)
        own_contract, own_contract_file = (contract, contract_file) if reader in CODEX_READERS else (None, None)
        prompt_files = list_prompt_files(reader, zero_context=args.zero_context, is_one_message=section is not None, contract_file=own_contract_file)
        return ReaderJob(
            reader=reader,
            setup=own_setup,
            pack=no_context_pack if reader == WRITING_GUIDE_READER else own_packs.get(reader, pack),
            target=shown,
            brief=build_cold_read_brief(reader, shown, shown_about, zero_context=args.zero_context, is_one_message=section is not None, contract=own_contract),
            section=section,
            prompt_files=(*prompt_files, setup_files[own_setup.kind]),
        )

    jobs = [build_job(reader, section) for section in due for reader in readers]
    stand_ins = {section: build_job(FAST_READER_STAND_IN, section) for section in due} if has_stand_in else {}
    agent, session_id = os.environ.get("NN_AGENT_NAME"), os.environ.get("CLAUDE_CODE_SESSION_ID")
    counts_rounds = cold_read_snapshot_file and not args.zero_context and agent and session_id and jobs
    if len(readers) > 1:
        read_judge_prompt()  # so that a missing file stops the read before a reader costs anything
    if args.dry_run:
        pack_sha256 = (own_packs[GENERAL_READER] if readers == [GENERAL_READER] else pack).sha256
        planned = [f"run {job.description} ({len(job.brief)} characters of brief)" for job in jobs]
        planned += [f"write the brief of {job.description} to {cold_read_brief_file(args.doc_change_list_file, job)}" for job in jobs]
        planned += [f"write the report of {job.description} to {cold_read_report_file(args.doc_change_list_file, job)}" for job in jobs]
        planned.append(f"write the doc_change_list to {args.doc_change_list_file}")
        planned.append(f"write which readers named each finding to {found_by_file(args.doc_change_list_file)}")
        if cold_read_snapshots_dir.is_dir():
            planned.append(f"save a copy of each report, and of which readers named each finding, in {cold_read_snapshots_dir.with_name('cold_read_reports')}")
        if cold_read_snapshot_file:
            planned.append(f"save what was read to {cold_read_snapshot_file}")
        if counts_rounds:
            planned.append(f"add a line for this read to {rounds_log}")
        return {**base, "output_state": "clean", "dry_run": True, "changed": True, "planned_actions": planned, "pack_sha256": pack_sha256}

    def run_reader(job: ReaderJob) -> dict:
        tries: list[dict] = []
        while not tries or (why_reader_failed(tries[-1]) and job.section and len(tries) < TRIES_PER_MESSAGE_READER):
            tries.append(run_job_in_empty_folder(job_runner, job.setup, job.pack, job.brief, pack_dir=pack_dir, folder_prefix="nn_cold_read_"))
        return {
            **tries[-1],
            "cost_usd": add_up([record.get("cost_usd") for record in tries]),
            "wall_s": add_up([record.get("wall_s") for record in tries]),
            "calls": tries,
        }

    # The readers that failed, but without which the read counts, by why it does.
    excused: dict[str, list[ReaderJob]] = {}
    if jobs:
        logged["review_run_id"] = None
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
    # The findings of these are an extra, unless nobody else was asked. Only the warnings name them.
    failed_extras = [job for job in jobs if job.reader in READERS_WITH_ONLY_THEIR_PROMPT and len(readers) > 1 and why_reader_failed(records[job])]
    excused_jobs = {job for failed in [*excused.values(), failed_extras] for job in failed}
    excused_failures = [f"{failure} {why_it_counts}" for why_it_counts, failed in excused.items() for failure in describe_failures(failed, records)]
    reasons = [
        f"{failure} Run the tool again once, with another --doc_change_list_file, because a run replaces the files of the last one; "
        "if it fails the same way, report it to prose_review_system_manager."
        for failure in describe_failures([job for job in records if job not in excused_jobs], records)
    ]
    read_at = datetime.now(UTC)
    in_order = sorted(records, key=lambda job: job.section.number if job.section else 0)
    given = {job: None if why_reader_failed(records[job]) else kept_findings(records[job]["answer"]) for job in in_order}
    answers = [ReaderFindings(job.reader, job.section, findings) for job, findings in given.items() if findings is not None]
    joined = join_repeats(place_findings(answers, target), job_runner=job_runner, pack_dir=pack_dir)
    # Read only now: another read of the doc may have ended while these readers ran.
    # A read that saves none can repeat findings too.
    last_snapshot_file = cold_read_snapshot_file or cold_read_snapshots_dir / f"{target.doc_id}.json"
    last_snapshot = read_last_cold_read_snapshot(last_snapshot_file) if target.doc else {}
    last_findings = last_snapshot.get("findings", [])
    # Since the last read. An account that may only comment on the doc gets no revision_id, so then nobody can tell.
    is_unedited = target.revision_id is not None and last_snapshot.get("revision_id") == target.revision_id
    listed = [note_repeated(finding, [] if is_unedited else last_findings) for finding in joined.findings]
    changes, unplaced, listed = build_doc_change_list(listed, target, zero_context=args.zero_context)
    if jobs:
        kind = "reader_choice" if args.reader or args.model or args.zero_context else "full" if args.full else "fast"
        read = ReviewTarget(
            type="google_doc" if target.doc else "file",
            id=target.doc_id or target.doc or str(args.file.resolve()),
            title=target.title,
            tab_id=target.tab_id,
            version=target.revision_id,
            words=sum({job.section: len(job.target.text.split()) for job in jobs}.values()),
        )
        # Without a fingerprint or a revision_id, the cold_read_snapshot can be of a later revision than the one that the readers got.
        has_same_text = cold_read_snapshot and cold_read_snapshot["fingerprint"] and target.revision_id
        text, header = (cold_read_snapshot["text"], None) if has_same_text else (target.text, about.header)
        logged["review_run_id"] = log_without_fail(
            lambda: log_cold_read(records, given, listed, joined.cost_usd, kind, read, text=text, header=header, home=home)
        )
    reader_rows, dropped = [], []
    for job, findings in given.items():
        record, failure = records[job], why_reader_failed(records[job])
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
        reply, log_file = record.get("result"), cold_read_log_file(cold_read_snapshots_dir, read_at, job.target.title, f"{job.file_label}.md")
        if isinstance(reply, str) and reply.strip():
            report = build_cold_read_report(job, reply)
            write_file_atomically(report_file, report, 0o600)
            if cold_read_snapshots_dir.is_dir():
                write_file_atomically(log_file, report, 0o600)
            row["report_file"] = str(report_file)
        reader_rows.append(row)
        if findings is not None and (blank := len(record["answer"]["findings"]) - len(findings)):
            # A caller such as changed_docs_cold_read deletes the report with its temporary folder, but not the log.
            lasting_copy = f", or in its lasting copy, {log_file}" if log_file.exists() else ""
            dropped.append(
                f"{job.description} gave {blank} of its {blank + len(findings)} findings with an empty problem, so they were dropped: "
                f"look for them in its report, {report_file}{lasting_copy}."
            )
    write_file_atomically(args.doc_change_list_file.resolve(), json.dumps(changes, indent=1, ensure_ascii=False) + "\n", 0o600)
    found_by = json.dumps(build_found_by(listed), indent=1, ensure_ascii=False) + "\n"
    write_file_atomically(found_by_file(args.doc_change_list_file), found_by, 0o600)
    if cold_read_snapshots_dir.is_dir():
        write_file_atomically(cold_read_log_file(cold_read_snapshots_dir, read_at, target.title, "found_by.json"), found_by, 0o600)
    result = {
        **base,
        "readers": reader_rows,
        "changes": len(changes),
        "unplaced": unplaced,
        "doc_change_list_file": str(args.doc_change_list_file.resolve()),
        "found_by_file": str(found_by_file(args.doc_change_list_file)),
        "repeats_judge_cost_usd": joined.cost_usd,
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
    warnings += [f"{failure} The read needs only the other readers.{it_counts}" for failure in describe_failures(failed_extras, records)]
    warnings += [warning + it_counts for warning in [*joined.warnings, *dropped]]
    if reasons:
        return {**result, "output_state": "error", "reasons": reasons}
    finish = "" if due else "A reader has already seen every message as it is now, so no reader ran. "
    finish += "If the undefined_header_terms list names a tag or a subtype, replace it with one that NN_glossary defines, or ask pinfo_manager to define it."
    if set(readers) != {WRITING_GUIDE_READER}:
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
    if jobs and (reminder := build_kept_cases_reminder(target.title, home=home, account=args.account, doc=args.doc, file=args.file)):
        finish += f"\n{reminder}"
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
    repeated = sum(finding.is_repeated for finding in listed)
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
    job_runner: JobRunner = run_any_reader,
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
    if args.without_codex and (args.full or args.reader or args.model is not None):
        parser.error("--without_codex goes only with a plain fast read, not with --full, --reader or --model")
    if args.with_reader and (args.reader or args.zero_context):
        parser.error("--with_reader goes only with a fast or full read with the glossaries, not with --reader or --zero_context")
    if args.with_reader and len(set(args.with_reader)) < len(args.with_reader):
        parser.error("--with_reader names a reader twice")
    if args.model is not None and check_mini_agent_model(args.model):
        parser.error(f"--model: {check_mini_agent_model(args.model)}")
    warnings: list[str] = []
    logged: dict[str, str | None] = {}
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
            logged=logged,
        )
    except (RunColdReadError, GlossaryReadError, MiniAgentStartError) as exc:
        result = {"output_state": "error", "reasons": [str(exc)]}
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"unexpected {type(exc).__name__}: {exc}"]}
    result |= logged
    if warnings:
        result["warnings"] = warnings
    return print_tool_output(RUN_COLD_READ_TOOL_NAME, result, RUN_COLD_READ_EXIT_CODES)


if __name__ == "__main__":
    print("run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
