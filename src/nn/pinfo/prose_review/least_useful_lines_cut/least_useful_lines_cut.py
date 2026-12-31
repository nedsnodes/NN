"""Cut the least useful lines of NN's long pages, in their Google Docs, and tell the pages' owners.

Agents add to pages and hardly ever delete. So once a page is long and has much that is new, a fresh AI reader names its least useful units, which are
sentences. Code refuses each cut that would lose an exact fact, or whose quote stands nowhere else on the page, and a second reader has to prove each
of the others (page_cuts.py). Then agents try the shorter page, and a cut that they miss isn't made (needed_cuts_find.py). An owner puts a line back by writing it into the page again, and then it is never cut again. FOLDER holds
passes.jsonl, with a line for each finished look at a page, cut_lines.jsonl, with a line for each cut, notices_to_send.json, with what the owners
haven't been told yet, failed_pages.json, with when a page last failed, and user_edited_docs.json, with which pages the user has edited by hand: there
the cuts are only suggestions. prose_review__contract, section 9, says the rest.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    JobRunner,
    build_mini_agent_context_pack,
    read_mini_agent_setup,
    run_job_in_empty_folder,
)
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, run_and_print_tool_output
from nn.common.command_run__common import run_command
from nn.common.file_lock__common import hold_lock
from nn.common.json_file__common import append_json_line, read_JSON_file, read_JSON_lines
from nn.common.nn_agents_config__common import nn_agents_config_path, read_nn_agents_config
from nn.common.nn_gdocs_run__common import NN_GDOCS_TIMEOUT_S, NnGdocsError, run_nn_gdocs
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.docs_system.comment_thread_sweep.unanswered_comments import find_recipient
from nn.pinfo.prose_review.changed_docs_cold_read.changed_docs__common import find_doc_owner
from nn.pinfo.prose_review.changed_paragraphs_cold_read.doc_changed_paragraphs import NN_GDOCS
from nn.pinfo.prose_review.cold_read.any_reader_run import run_any_reader
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_header_find import TAG, find_header
from nn.pinfo.prose_review.cold_read.run_cold_read.kept_cases_reminder_build import find_kept_cases_file
from nn.pinfo.prose_review.doc_use_counts__common import DocUseCountsError, read_doc_use_counts
from nn.pinfo.prose_review.least_useful_lines_cut.needed_cuts_find import find_needed_cuts
from nn.pinfo.prose_review.least_useful_lines_cut.open_threads import (
    find_comments,
    find_suggestions,
    has_unplaced_thread,
    list_suggestion_ids,
    move_code_blocks,
    move_spans,
    widen_to_neighbors,
)
from nn.pinfo.prose_review.least_useful_lines_cut.page_cuts import (
    Cut,
    PageFailedError,
    build_changes,
    cut_text,
    find_places,
    keep_harmless,
    keep_proven,
    read_cuts,
    show_with_cuts,
)
from nn.pinfo.prose_review.least_useful_lines_cut.page_units import Page, compare_form, split_into_units
from nn.pinfo.prose_review.suggestions_accept__common import accept_suggestions

TOOL_NAME = "least_useful_lines_cut"
COMMAND = f"uv run --project ~/NN python -m nn.pinfo.prose_review.{TOOL_NAME}"
ACCOUNT = "claude"
REPO_ROOT = Path(__file__).resolve().parents[5]
HERE = Path(__file__).parent
LEFT_OUT_FILE = f"src/nn/pinfo/prose_review/{TOOL_NAME}/{TOOL_NAME}_left_out.json"  # in the checkout
FOLDER = Path(".local/state/nn-agents/prose_review_system_manager/least_useful_lines_cut")  # in the home folder, like the next one
PACK_FOLDER = Path(".local/state/nn-agents/mini-agent-packs")
MIN_PAGE_WORDS = 1000
MIN_NEW_SHARE = 0.1  # of the page's words
MAX_PASSES = 10  # in A_DAY
MAX_SUGGESTIONS = 10  # in one pass over a page of the user, so that the user can look through them
A_DAY = timedelta(hours=20)  # under 24 hours, because a run can start a little earlier than the one before
QUIET_TIME = timedelta(hours=1)
PAGES_AT_ONCE = 2
EXIT_CODES = {"cut": 0, "nothing_cut": 0, "planned": 0, "reported": 0, "refused": 1}
_LEFT_OUT_TITLE = re.compile(
    r"trial_.*|.*__(?:contract|test_plan|list|glossary|messages|prompt|instructions|skills|path_scoped_rules|candidate|cold_read)|NN_glossary|NN__AA|agents_roster"
)
_EDITOR_UNKNOWN = ("the doc's history couldn't be read", "the list of our agent accounts couldn't be read")  # how check_cold_read begins such a reason
_LEFT_OUT_FOLDER = re.compile(r"(?:temp|archived)(?:/|$)")

Json = dict[str, Any]


class PageLeftOutError(Exception):
    """This job never cuts the page; the message says why."""


class PageChangedError(Exception):
    """Somebody is changing the page, so it isn't cut this time."""


@dataclass(frozen=True)
class Outside:
    """What the command works with outside itself, so that tests can replace it."""

    home: Path
    repo: Path
    now: Callable[[], datetime]
    runner: Callable[..., subprocess.CompletedProcess]
    job_runner: JobRunner
    send: Callable[[str, str], str | None]

    def nn_gdocs(self, *arguments: str) -> Json:
        return run_nn_gdocs(arguments, account=ACCOUNT, nn_gdocs=self.home / NN_GDOCS, run=self.runner)

    def read_text(self, doc_id: str) -> str:
        """The page's text, as if every pending suggestion were accepted."""
        # Not with run_nn_gdocs, because this prints the text itself and no JSON.
        command = [str(self.home / NN_GDOCS), "--account", ACCOUNT, "read", doc_id, "--format", "text", "--pending_suggestions", "apply"]
        return run_command(command, self.runner, timeout=NN_GDOCS_TIMEOUT_S, error=NnGdocsError).stdout

    @property
    def passes_file(self) -> Path:
        return self.home / FOLDER / "passes.jsonl"

    @property
    def cut_lines_file(self) -> Path:
        return self.home / FOLDER / "cut_lines.jsonl"

    @property
    def notices_file(self) -> Path:
        return self.home / FOLDER / "notices_to_send.json"

    @property
    def failed_pages_file(self) -> Path:
        return self.home / FOLDER / "failed_pages.json"

    @property
    def user_edited_docs_file(self) -> Path:
        return self.home / FOLDER / "user_edited_docs.json"

    def read_user_edits(self) -> dict[str, Json]:
        """What check_cold_read said of who changed each doc, by the doc's ID: modified_time, the doc's own when the job last asked, and user_changed_at."""
        file = self.user_edited_docs_file
        what_to_do = "mend it by hand, because Drive may no longer show the user's edits that it names. Until then nothing is cut."
        return read_JSON_file(file, dict, what_to_do) if file.exists() else {}

    def read_failed_pages(self) -> dict[str, str]:
        """When each page failed that failed in the last 20 hours, by the doc's ID."""
        file = self.failed_pages_file
        failed = json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}
        return {doc_id: at for doc_id, at in failed.items() if self.now() - datetime.fromisoformat(at) < A_DAY}


@dataclass
class Run:
    """What one run knows and collects."""

    outside: Outside
    dry_run: bool
    passes: list[Json]
    cut_lines: list[Json]
    user_edits: dict[str, Json]  # as Outside.read_user_edits gives them
    warnings: list[str] = field(default_factory=list)
    costs: list[float] = field(default_factory=list)
    notices: list[Json] = field(default_factory=list)
    sorter_failed: dict[str, bool] = field(default_factory=dict)  # by the ID of each doc for which the sorter was asked: whether one of its calls failed twice
    sorter_answered: bool = False  # whether any of its calls gave a usable answer
    lock: threading.Lock = field(default_factory=threading.Lock)  # for user_edits, because two pages have their pass at once

    def find_user_edit(self, doc: Json) -> str | None:
        """When the user edited the doc by hand, as this job first saw it."""
        return self.user_edits.get(doc["id"], {}).get("user_changed_at")

    def keep_user_edit(self, doc: Json, user_changed_at: str | None) -> None:
        with self.lock:
            self.user_edits[doc["id"]] = {"modified_time": doc.get("modifiedTime"), "user_changed_at": self.find_user_edit(doc) or user_changed_at}
            if not self.dry_run:
                write_file_atomically(self.outside.user_edited_docs_file, json.dumps(self.user_edits, indent=1) + "\n", 0o600)


def is_about(line: Json, doc: Json) -> bool:
    """Whether a line of a log is about this doc. A line of the first pass can lack doc_id."""
    return line["doc_id"] == doc["id"] if line.get("doc_id") else line["page"] == doc["name"]


def count_words(text: str) -> int:
    return len(text.split())


# --- Which pages ---


def find_why_left_out(outside: Outside, doc: Json) -> str | None:
    title = doc["name"]
    if _LEFT_OUT_TITLE.fullmatch(title):
        return "this job never cuts a page with such a title"
    if _LEFT_OUT_FOLDER.match(doc.get("folder") or ""):
        return "it is in the folder temp or archived"
    if title in json.loads((outside.repo / LEFT_OUT_FILE).read_text(encoding="utf-8")):
        return f"{LEFT_OUT_FILE} names it"
    if find_kept_cases_file(title, outside.home):
        return "cases are kept for it, because it once misled an agent, and a cut could bring the mistake back"
    return None


def read_about(outside: Outside, doc: Json) -> Json:
    """What nn-gdocs read says of the doc, with its text in which the pending suggestions are marked."""
    return outside.nn_gdocs("read", doc["id"], "--pending_suggestions", "mark")


def find_page_header(about: Json, text: str) -> str:
    """The page's header. PageLeftOutError if the header, or the lack of one, or an open comment or suggestion says that this job doesn't cut the page."""
    before_rule = about.get("header_before_first_hr")
    header = find_header(text, None if before_rule is None else accept_suggestions(before_rule))
    if header is None:
        raise PageLeftOutError("it has no NN header")
    if "archived" in TAG.findall(header):
        raise PageLeftOutError("its header has the tag #archived")
    if has_unplaced_thread(text, about):
        raise PageLeftOutError("it has an open comment or suggestion, and nn-gdocs doesn't say which of its words that is about")
    return header


def is_page_of_user(run: Run, doc: Json, header: str) -> bool:
    """Whether the user has edited the page by hand. Only the user sets the tag #suggest."""
    return run.find_user_edit(doc) is not None or "suggest" in TAG.findall(header)


def check_suggestions_settled(run: Run, doc: Json, about: Json) -> None:
    """PageLeftOutError while the user has an earlier suggestion of this job still to decide on."""
    still_open = list_suggestion_ids(about)
    if any(still_open.intersection(line.get("suggestion_ids") or []) for line in run.cut_lines if is_about(line, doc)):
        raise PageLeftOutError("suggestions of this job are still open there")


def read_page(run: Run, doc: Json, *, by_hand: bool) -> tuple[Page, Json, bool]:
    """The page in units, what nn-gdocs read says of the doc, and whether it is a page of the user."""
    # The revision first: if the doc changes between the two reads, nn-gdocs then refuses the changes, which were made for a newer text.
    about = read_about(run.outside, doc)
    text = run.outside.read_text(doc["id"])
    header = find_page_header(about, text)
    check_suggestions_settled(run, doc, about)
    # It can have waited long for its turn. Asked after the reads: a change before them shows up here, and one after them makes nn-gdocs refuse the cuts.
    if not is_quiet(run.outside, read_activity(run, doc)) and not by_hand:
        raise PageChangedError("somebody changed it in the last hour")
    of_user = is_page_of_user(run, doc, header)
    marked_text, suggested_texts = about.get("text") or "", [suggestion["text"] for suggestion in about.get("suggestions") or []]
    code_blocks = about.get("code_blocks") or []
    accepted_text, suggested = find_suggestions(marked_text, suggested_texts)
    code_spans = move_spans(move_code_blocks(code_blocks, marked_text, suggested_texts), accepted_text, text) if code_blocks else []
    suggested_spans = move_spans(suggested, accepted_text, text) if suggested else []
    if code_spans is None or suggested_spans is None:
        raise PageFailedError(
            "where its suggestions or code blocks stand isn't clear, because two reads gave different lines: somebody may have changed it between them"
        )
    if of_user:  # Google can join a suggested cut with somebody else's suggestion right beside it
        suggested_spans = widen_to_neighbors(suggested_spans, text)
    last_pass = find_last_pass(run, doc)
    page = split_into_units(
        doc["name"],
        text,
        header=header,
        code_blocks=code_spans,
        open_threads=[*suggested_spans, *find_comments(text, about.get("comments") or [])],
        put_back=[line["cut"] for line in run.cut_lines if is_about(line, doc)],
        known=list_known_units(last_pass, [*list_left_over(last_pass), *list_undecided(last_pass)]),
        repeated_may_be_cut=not suggested,
    )
    return page, about, of_user


def find_last_pass(run: Run, doc: Json) -> Json | None:
    return next((line for line in reversed(run.passes) if is_about(line, doc)), None)


def list_left_over(last_pass: Json | None) -> list[str]:
    return (last_pass or {}).get("left_over") or []


def list_undecided(last_pass: Json | None) -> list[str]:
    """The cuts that the test kept out only because the job writer left them out, or because the sorter, who isn't asked about a design, gave no verdict."""
    needed = (last_pass or {}).get("needed") or []
    return [cut["cut"] for cut in needed if cut["job"] is None or (cut["harm"] is None and not last_pass["page"].endswith("__HLD"))]


def list_known_units(last_pass: Json | None, offered_again: Sequence[str]) -> set[str]:
    """The units that the last pass has seen, in the form in which they are compared, without those of these old words."""
    if last_pass is None:
        return set()
    page = split_into_units(last_pass["page"], last_pass["text_after"])
    again = [compare_form(words) for words in offered_again]
    forms = {compare_form(page.words_of(unit)) for unit in page.units}
    return {form for form in forms if not any(form in words for words in again)}


def has_more_to_suggest(run: Run, doc: Json, last_pass: Json) -> bool:
    """Whether the last pass left cuts over and suggested some. If the test kept out all that it chose, the next one would mostly choose the same again."""
    return bool(list_left_over(last_pass)) and any(line["at"] == last_pass["at"] and is_about(line, doc) for line in run.cut_lines)


def count_new_words(run: Run, doc: Json, text: str) -> int:
    """How many of the page's words stand in units that are new since the last pass. Words that were cut before, and put back, aren't new."""
    last_pass = find_last_pass(run, doc)
    if last_pass is None:
        return count_words(text)
    again = list_left_over(last_pass) if has_more_to_suggest(run, doc, last_pass) else []
    known, page = list_known_units(last_pass, again), split_into_units(doc["name"], text)
    put_back = [compare_form(line["cut"]) for line in run.cut_lines if is_about(line, doc)]
    units = [page.words_of(unit) for unit in page.units]
    return sum(count_words(words) for words in units if (form := compare_form(words)) not in known and not any(form in old for old in put_back))


def has_enough_to_read(run: Run, doc: Json, text: str) -> bool:
    """Whether the page is long, and has had no pass, or the last one has more to suggest, or much of it is new since then."""
    if count_words(text) <= MIN_PAGE_WORDS:
        return False
    last_pass = find_last_pass(run, doc)
    return (last_pass is not None and has_more_to_suggest(run, doc, last_pass)) or count_new_words(run, doc, text) >= MIN_NEW_SHARE * count_words(text)


def is_due(run: Run, doc: Json) -> bool:
    """Whether the page has enough to read, may be cut now, and has been quiet for an hour."""
    outside = run.outside
    text = outside.read_text(doc["id"])
    if not has_enough_to_read(run, doc, text):
        return False
    try:
        about = read_about(outside, doc)
        find_page_header(about, text)
        check_suggestions_settled(run, doc, about)
        return is_quiet(outside, read_activity(run, doc))
    except PageLeftOutError:
        return False


def read_activity(run: Run, doc: Json) -> Json:
    """When the doc was last changed. Keeps whether the user has edited it by hand. PageFailedError if Google doesn't say who changed it."""
    try:
        check = run.outside.nn_gdocs("check_cold_read", doc["id"], "--with_activity")
    except NnGdocsError as error:
        if not (error.exit_code == 1 and error.output and "activity" in error.output):  # exit 1 only says that a cold read is due
            raise
        check = error.output
    user_changed_at = check["activity"].get("user_changed_at")
    why_unknown = [reason for reason in check.get("reasons") or [] if reason.startswith(_EDITOR_UNKNOWN)]
    if not user_changed_at and why_unknown:
        raise PageFailedError(f"whether the user has edited it by hand isn't known: {'; '.join(why_unknown)}")
    run.keep_user_edit(doc, user_changed_at)
    return check["activity"]


def find_user_edits(run: Run, docs: Sequence[Json]) -> dict[str, str]:
    """Ask who changed each doc that has changed since the job last asked. Return why it isn't known, by the doc's ID. PageFailedError if it is known for none.

    Short pages count too: by the time that one is long, Drive may have dropped the version that shows the user's edit.
    """

    def ask(doc: Json) -> str | None:
        try:
            read_activity(run, doc)
        except Exception as error:  # noqa: BLE001 - one page that can't be read doesn't stop the others
            return f"{doc['name']} waits, and the next run asks again: {type(error).__name__}: {error}"
        return None

    new = [doc for doc in docs if doc["id"] not in run.user_edits or run.user_edits[doc["id"]]["modified_time"] != doc.get("modifiedTime")]
    with ThreadPoolExecutor(PAGES_AT_ONCE) as pool:
        unknown = {doc["id"]: problem for doc, problem in zip(new, pool.map(ask, new), strict=True) if problem}
    if unknown and len(unknown) == len(new):
        raise PageFailedError(f"who changed the pages couldn't be found out for any of the {len(new)} asked about. {next(iter(unknown.values()))}")
    return unknown


def is_quiet(outside: Outside, activity: Json) -> bool:
    """Whether nobody has changed the doc for an hour. If Google doesn't say when it last changed, it counts as just changed."""
    changed_at = activity.get("text_changed_at")
    return changed_at is not None and outside.now() - datetime.fromisoformat(changed_at) >= QUIET_TIME


def find_due_docs(run: Run, docs: Sequence[Json]) -> list[Json]:
    """The pages whose turn it is, those that agents open most first."""
    unknown = find_user_edits(run, [doc for doc in docs if not find_why_left_out(run.outside, doc)])
    run.warnings += unknown.values()
    now = run.outside.now()
    places = MAX_PASSES - sum(now - datetime.fromisoformat(line["at"]) < A_DAY for line in run.passes)
    if places <= 0:
        return []
    uses: dict[str, int] = {}
    try:
        uses = read_doc_use_counts(run.outside.home)
    except DocUseCountsError as error:
        run.warnings.append(f"how often agents open each page isn't known: {error}. So the pages come in the order of their titles.")
    due: list[Json] = []
    failed_before = run.outside.read_failed_pages()
    failures: list[str] = []
    checked = 0
    for doc in sorted(docs, key=lambda doc: (-uses.get(doc["name"], 0), doc["name"])):
        if len(due) == places:
            break
        if doc["id"] in failed_before or find_why_left_out(run.outside, doc):
            continue
        checked += 1
        if doc["id"] in unknown:
            failures.append(unknown[doc["id"]])
            continue
        try:
            if is_due(run, doc):
                due.append(doc)
        except Exception as error:  # noqa: BLE001 - one page that can't be read doesn't stop the others
            failures.append(f"whether {doc['name']} is due couldn't be found out: {type(error).__name__}: {error}. The next run tries it again.")
            run.warnings.append(failures[-1])
    if failures and len(failures) == checked:
        raise PageFailedError(f"no page could be read. The first one: {failures[0]}")
    return due


# --- One page ---


def ask_reader(run: Run, kind: str, page: Page, **fields: str) -> Json:
    """The answer of a fresh reader. kind: cut, check, jobs, worker, judge or sort, which names its setup and its prompt."""
    setup = read_mini_agent_setup(HERE / f"least_useful_lines_{kind}__mini_agent_setup.json")
    about_design = f"\n{read_prompt_file(HERE / 'least_useful_lines_design__prompt.md')}\n" if page.title.endswith("__HLD") else ""
    brief = read_prompt_file(HERE / f"least_useful_lines_{kind}__prompt.md", title=page.title, about_design=about_design, **fields) + "\n"
    home = run.outside.home
    pack = build_mini_agent_context_pack(setup, REPO_ROOT)
    record = run_job_in_empty_folder(run.outside.job_runner, setup, pack, brief, pack_dir=home / PACK_FOLDER, folder_prefix=f"nn_{TOOL_NAME}_")
    run.costs.append(record.get("cost_usd") or 0.0)
    if record.get("output_state") != "answered":
        raise PageFailedError(f"the reader {setup.kind} failed: {'; '.join(record.get('reasons') or []) or record.get('output_state')}")
    return record["answer"]


def choose_cuts(run: Run, page: Page, *, of_user: bool) -> tuple[list[Cut], int]:
    """The cuts that code and both readers agree on, and how many were refused."""
    may_be_cut = [unit.id for unit in page.units if unit.may_be_cut]
    if not may_be_cut:
        return [], 0
    which = "You may cut only these units, because an earlier reader has looked at the others, or they have to stay: " + ", ".join(may_be_cut) + "."
    proposed, refused = read_cuts(ask_reader(run, "cut", page, shown_page=page.show_with_ids(), which_units=which), page)
    harmless = keep_harmless(page, proposed, of_user=of_user)
    proven = keep_proven(ask_reader(run, "check", page, shown_page=show_with_cuts(page, harmless)), page, harmless, of_user=of_user) if harmless else []
    return proven, refused + len(proposed) - len(proven)


def keep_tested(run: Run, doc: Json, page: Page, cuts: Sequence[Cut], *, of_user: bool) -> tuple[list[Cut], list[Cut], list[Json]]:
    """Test the cuts. Return those to make, those to leave over, and those that the test keeps out, as passes.jsonl has them."""
    if not cuts:
        return [], [], []
    test = find_needed_cuts(lambda kind, **fields: ask_reader(run, kind, page, **fields), page, cuts)
    if test.sorter_calls:
        run.sorter_failed[doc["id"]] = bool(test.sorter_problems)
        run.sorter_answered = run.sorter_answered or len(test.sorter_problems) < test.sorter_calls
    if test.unsorted:
        why = "; ".join(dict.fromkeys(test.sorter_problems)) or "its answer left them out"
        run.warnings.append(f"{page.title}: {test.unsorted} cuts weren't made, because the sorter of the test gave no verdict on them: {why}.")
    needed = {item.cut for item in test.needed}
    # On a page of the user, neighboring cuts are one suggestion: it is made whole or not at all.
    groups = [place.cuts for place in find_places(page, cuts)] if of_user else [(cut,) for cut in cuts]
    made = [cut for group in groups if not needed.intersection(group) for cut in group]
    left_over = [cut for group in groups if needed.intersection(group) for cut in group if cut not in needed]
    return made, left_over, [item.as_json(page) for item in test.needed]


def apply_cuts(run: Run, doc: Json, page: Page, cuts: Sequence[Cut], about: Json, *, suggest: bool) -> tuple[list[tuple[Cut, list[str]]], str]:
    """Make the cuts in the doc, or suggest them. Return those that are made, each with the IDs of its suggestions, and the page's text after them."""
    outside = run.outside
    places = find_places(page, cuts)
    problem = ""
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", prefix=f"nn_{TOOL_NAME}_") as file:
        json.dump(build_changes(page, places), file, ensure_ascii=False)
        file.flush()
        try:
            options = ["--changes", file.name, "--expected-revision-id", about["revision_id"], *(["--mode", "suggest"] if suggest else [])]
            result = outside.nn_gdocs("doc_change_list_apply", doc["id"], *options)
        except NnGdocsError as error:  # exit 1 with an answer: it refused some changes, or all
            result, problem = (error.output or {}) if error.exit_code == 1 else {}, str(error)
    if result.get("output_state") == "conflict":
        raise PageChangedError("it changed while the readers read it")
    changes = result.get("changes") or []
    if len(changes) != len(places):  # no clear answer: the doc itself has to show what was made
        changes = [{"status": "unverified"}] * len(places)
    text_now = None
    try:
        text_now = outside.read_text(doc["id"])
    except NnGdocsError as error:
        problem = f"{problem} {error}".strip()

    def is_gone(cut: Cut) -> bool:
        words = cut.old_words(page)
        return text_now is not None and count_times(words, text_now) < count_times(words, page.text)

    made = [
        (cut, change.get("suggestion_ids") or [])
        for place, change in zip(places, changes, strict=True)
        for cut in place.cuts
        if change["status"] == "applied" or (change["status"] == "unverified" and is_gone(cut))
    ]
    is_unclear = any(change["status"] == "unverified" for change in changes)
    if text_now is None and is_unclear:
        raise PageFailedError(f"nn-gdocs may have made cuts that are in no log, because the doc couldn't be read after the write: {problem}")
    if not made and is_unclear:
        problem = problem or "; ".join([*(result.get("reasons") or []), *(result.get("warnings") or [])]) or result.get("output_state")
        raise PageFailedError(f"nn-gdocs made no cut, as far as the doc shows: {problem}")
    if suggest and made and is_unclear:
        new_ids = sorted(list_suggestion_ids(read_about(outside, doc)) - list_suggestion_ids(about))
        made = [(cut, ids or new_ids) for cut, ids in made]
    text_after = cut_text(page, [cut for cut, _ in made])
    # What somebody else wrote meanwhile isn't in it, so that the next pass takes that for new.
    return made, text_now if text_now is not None and compare_form(text_now) == compare_form(text_after) else text_after


def cut_page(run: Run, doc: Json, *, by_hand: bool) -> Json:
    """One pass over a page. Return the page's part of the output."""
    outside = run.outside
    page, about, of_user = read_page(run, doc, by_hand=by_hand)
    owner = find_doc_owner(about)
    cuts, refused = choose_cuts(run, page, of_user=of_user)
    left_over: list[Cut] = []
    if of_user:
        places = sorted(find_places(page, cuts), key=lambda place: (-sum(cut.count_words(page) for cut in place.cuts), place.start))
        cuts, left_over = ([cut for place in part for cut in place.cuts] for part in (places[:MAX_SUGGESTIONS], places[MAX_SUGGESTIONS:]))
    cuts, kept_with_needed, needed = keep_tested(run, doc, page, cuts, of_user=of_user)
    left_over += kept_with_needed
    text_after = cut_text(page, cuts)
    if not run.dry_run:
        made, text_after = apply_cuts(run, doc, page, cuts, about, suggest=of_user) if cuts else ([], page.text)
        refused += len(cuts) - len(made)
        cuts = [cut for cut, _ in made]
        at = outside.now().isoformat()
        for cut, suggestion_ids in made:
            start = cut.units[0].start
            line = {
                "at": at,
                "page": page.title,
                "doc_id": doc["id"],
                "cut": cut.old_words(page),
                "now": cut.now,
                "stood_after": page.text[max(0, start - 90) : start].strip(),
                "words": cut.count_words(page),
                "status": "suggested" if of_user else "applied",
                "reason": cut.reason,
                **({"suggestion_ids": suggestion_ids} if of_user else {}),
            }
            append_json_line(outside.cut_lines_file, line)
        if cuts:
            run.notices.append(
                {"page": page.title, "owner": owner, "words": sum(cut.count_words(page) for cut in cuts), "cuts": len(cuts), "suggested": of_user}
            )
        line = {"at": at, "page": page.title, "doc_id": doc["id"], "words_before": count_words(page.text), "words_after": count_words(text_after)}
        line |= {"words_new": count_new_words(run, doc, page.text), "needed": needed}
        line |= {"left_over": [cut.old_words(page) for cut in left_over]} if of_user else {}
        append_json_line(outside.passes_file, {**line, "text_after": text_after})
    return {
        "page": page.title,
        "words_before": count_words(page.text),
        "words_after": count_words(text_after),
        "cuts": [{"cut": cut.old_words(page), "now": cut.now} for cut in cuts],
        "refused": refused,
        "needed": needed,
    }


# --- Telling the owners ---


def send_notices(outside: Outside, new: Sequence[Json]) -> list[str]:
    """Send each owner one message about the new cuts and those that an earlier run couldn't tell them. Return what went wrong."""
    file = outside.notices_file
    waiting = [*(json.loads(file.read_text(encoding="utf-8")) if file.exists() else []), *new]
    if not waiting:
        return []

    def save() -> None:
        write_file_atomically(file, json.dumps(waiting, indent=1, ensure_ascii=False) + "\n", 0o600)

    save()
    agents = read_nn_agents_config(nn_agents_config_path(outside.home))["agents"]
    by_recipient: dict[str, list[Json]] = {}
    for notice in waiting:
        by_recipient.setdefault(find_recipient(notice["owner"], agents), []).append(notice)
    problems = []
    for recipient, notices in by_recipient.items():
        pages = "\n".join(
            f"- {notice['page']} (owner: {notice['owner'] or 'none'}): {notice['words']} words in {notice['cuts']} cuts"
            + (", only suggested" if notice.get("suggested") else "")
            for notice in notices
        )
        if problem := outside.send(
            recipient, read_prompt_file(HERE / "least_useful_lines_notice__prompt.md", pages=pages, cut_lines_file=outside.cut_lines_file)
        ):
            problems.append(f"the notice to {recipient} may not have arrived: {problem}. The next run sends it again, which can repeat it.")
            continue
        waiting = [notice for notice in waiting if notice not in notices]
        save()
    return problems


# --- The commands ---


def list_docs(outside: Outside) -> list[Json]:
    return [file for file in outside.nn_gdocs("list-folder")["files"] if file["mimeType"] == "application/vnd.google-apps.document"]


def run_cuts(outside: Outside, title: str | None, dry_run: bool) -> Json:
    run = Run(outside, dry_run, read_JSON_lines(outside.passes_file), read_JSON_lines(outside.cut_lines_file), outside.read_user_edits())
    dry_run_mark = {"dry_run": True} if dry_run else {}
    docs = list_docs(outside)
    if title is None:
        chosen = find_due_docs(run, docs)
    else:
        chosen = [doc for doc in docs if doc["name"] == title]
        why = "the NN folder has no Google Doc with this title" if not chosen else find_why_left_out(outside, chosen[0])
        if len(chosen) > 1:
            why = f"the NN folder has {len(chosen)} Google Docs with this title"
        if why:
            return {"output_state": "refused", "changed": False, **dry_run_mark, "reasons": [f"{title} isn't cut: {why}."]}
    pages: list[Json] = []
    changed, failures = [], []
    failed_pages = outside.read_failed_pages()
    with ThreadPoolExecutor(PAGES_AT_ONCE) as pool:
        for doc, future in [(doc, pool.submit(cut_page, run, doc, by_hand=title is not None)) for doc in chosen]:
            try:
                pages.append(future.result())
                failed_pages.pop(doc["id"], None)
                if run.sorter_failed.get(doc["id"]):  # it had its pass, but the cuts without a verdict wait like a failed page
                    failed_pages[doc["id"]] = outside.now().isoformat()
            except PageLeftOutError as error:
                if title is not None:
                    return {"output_state": "refused", "changed": False, **dry_run_mark, "reasons": [f"{title} isn't cut: {error}."]}
                changed.append(f"{doc['name']} had no pass: {error}.")  # it was due when the run began
            except PageChangedError as error:
                changed.append(f"{doc['name']} had no pass, and stays due: {error}.")
            except Exception as error:  # noqa: BLE001 - one page that fails doesn't stop the others
                failures.append(f"{doc['name']} had no pass: {type(error).__name__}: {error}. The timer tries it again in 20 hours.")
                failed_pages[doc["id"]] = outside.now().isoformat()
    reasons = failures if failures and not pages and not changed else []
    run.warnings += changed + (failures if not reasons else [])
    if len(run.sorter_failed) > 1 and not run.sorter_answered:
        reasons = [
            *reasons,
            f"the sorter of the test, a codex model, failed on all {len(run.sorter_failed)} pages for which it was asked. Only the cuts that needed its verdict weren't made.",
        ]
    if not dry_run:
        try:
            if failed_pages != outside.read_failed_pages():
                write_file_atomically(outside.failed_pages_file, json.dumps(failed_pages, indent=1) + "\n", 0o600)
            reasons = reasons + send_notices(outside, run.notices)
        except Exception as error:  # noqa: BLE001 - so that the output still tells what was cut
            reasons = [*reasons, f"the owners couldn't be told of the cuts: {type(error).__name__}: {error}. The next run tries it again."]
    has_cut = any(page["cuts"] for page in pages)
    return {
        "output_state": "error" if reasons else "planned" if dry_run else "cut" if has_cut else "nothing_cut",
        "changed": has_cut,
        **dry_run_mark,
        "reasons": reasons,
        "warnings": run.warnings,
        "pages": pages,
        "cost_usd": round(sum(run.costs), 4),
    }


def count_times(words: str, text: str) -> int:
    return compare_form(text).count(compare_form(words))


def report(outside: Outside, days: int) -> Json:
    """The words of each page before its first pass in these days and now, and the lines that were put back."""
    since = outside.now() - timedelta(days=days)
    passes = [line for line in read_JSON_lines(outside.passes_file) if datetime.fromisoformat(line["at"]) >= since]
    cut_lines = [line for line in read_JSON_lines(outside.cut_lines_file) if datetime.fromisoformat(line["at"]) >= since]
    pages, warnings = [], []
    for doc_id, first in {line["doc_id"]: line for line in reversed(passes)}.items():
        doc = {"id": doc_id, "name": first["page"]}
        try:
            text = outside.read_text(doc_id)
        except NnGdocsError as error:
            warnings.append(f"{first['page']} couldn't be read, so it isn't in pages: {error}")
            continue
        put_back = []
        for line in cut_lines:
            if is_about(line, doc):
                # A unit can stand on the page twice, and only one of them was cut.
                after = next((pass_["text_after"] for pass_ in passes if is_about(pass_, doc) and pass_["at"] >= line["at"]), "")
                old = split_into_units(first["page"], line["cut"])
                if any(count_times(old.words_of(unit), text) > count_times(old.words_of(unit), after) for unit in old.units):
                    put_back.append(line["cut"])
        pages.append({"page": first["page"], "words_before": first["words_before"], "words_now": count_words(text), "put_back": put_back})
    if warnings and not pages:
        return {"output_state": "error", "reasons": warnings}
    return {"output_state": "reported", "pages": sorted(pages, key=lambda page: page["page"]), "warnings": warnings}


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=COMMAND,
        description="Cut the least useful lines of long NN pages in their Google Docs. Fresh AI readers name them, and code and a second reader check each cut. "
        "Exit 0 if the command did its work, 1 if --page names a page that is never cut, isn't there or still has open suggestions of this job, 2 if something failed.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser(
        "run",
        help="cut the pages that are due, and tell their owners",
        description=f"Exit 0 if it ran, whether or not there was something to cut, 1 if --page names a page that is never cut, isn't there or still has open suggestions of this job, 2 if something failed. "
        f"A page is due if it has more than {MIN_PAGE_WORDS} words, has had no pass or at least {MIN_NEW_SHARE:.0%} of its words are new since its last one (none need be new if the last one made suggestions and left cuts over), and has been quiet for an hour. "
        f"At most {MAX_PASSES} pages in 20 hours, those that agents open most first.",
    )
    run.add_argument("--page", metavar="TITLE", help="cut only the page with this title, whether or not it is due, and also if today's limit is used up")
    run.add_argument(
        "--dry_run",
        action="store_true",
        help="ask the readers and show the cuts; change no doc, save nothing and send nothing. The readers cost as much as in a real run",
    )
    report_parser = commands.add_parser(
        "report", help="for each page, its words before and now, and the lines put back", description="Exit 0 with the report, or 2 if it couldn't be made."
    )
    report_parser.add_argument("--days", type=int, default=14, metavar="N", help="look at the passes and cuts of the last N days (default 14)")
    return parser


def send_notice(owner: str, text: str) -> str | None:
    return run_send_named_agent_message(TOOL_NAME, owner, text, subprocess.run).problem


def main(
    argv: Sequence[str] | None = None,
    *,
    home: Path | None = None,
    repo: Path = REPO_ROOT,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    job_runner: JobRunner = run_any_reader,
    send: Callable[[str, str], str | None] = send_notice,
) -> int:
    args = build_parser().parse_args(argv)
    outside = Outside(home or Path.home(), repo, now, runner, job_runner, send)

    def work() -> Json:
        if args.command == "report":
            return report(outside, args.days)
        if args.dry_run:
            return run_cuts(outside, args.page, dry_run=True)
        with hold_lock(outside.home / FOLDER / "lock") as is_only_run:
            if not is_only_run:
                raise PageFailedError("another run is still going. This one did nothing. Run it again when that one has ended.")
            return run_cuts(outside, args.page, dry_run=False)

    return run_and_print_tool_output(TOOL_NAME, work, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: Run the package instead: {COMMAND}", file=sys.stderr)
    sys.exit(2)
