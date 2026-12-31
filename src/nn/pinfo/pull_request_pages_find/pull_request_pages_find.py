"""Tell the author of each pull request with code which sentences on NN's pages it makes wrong, and later the pages' owners what is left.

pinfo__contract, section 4, has the promises, and pull_request_pages_find__HLD the reasons.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import defaultdict
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser, run_and_print_tool_output
from nn.common.file_lock__common import hold_lock
from nn.common.nn_agents_config__common import find_branch_agent
from nn.common.nn_gdocs_run__common import Runner
from nn.design_to_main.code_review.pull_request_mini_agent_review.pull_request_mini_agent_review import CLAUDE_USAGE_LIMIT_PATTERN
from nn.pinfo.page_owners__common import RecipientFinder, find_last_morning
from nn.pinfo.program_settings__common import ProgramSettings, read_program_settings
from nn.pinfo.pull_request_pages_find.find_messages import send_to_author, send_to_owner
from nn.pinfo.pull_request_pages_find.page_place import PagePlace, is_corrected
from nn.pinfo.pull_request_pages_find.pages_finder import FinderAnswer, ask_pages_finder
from nn.pinfo.pull_request_pages_find.pull_request_change import Change, End, PullRequest, Repository, list_pull_requests, open_repository, read_end
from nn.pinfo.session_end_page_corrections.corrections__common import LEADER, CorrectionsLog, Now, SettingsError, is_test_side
from nn.pinfo.session_end_page_corrections.propose import add_prices_of_day, count_price

TOOL_NAME = "pull_request_pages_find"
COMMAND = f"uv run --project ~/NN python -m nn.pinfo.{TOOL_NAME}"
SWITCH_KEY = "pull_request_pages_find_on"
MAX_USD_KEY = "pull_request_pages_find_max_usd_a_day"
PAGES_UPDATER_STATE = Path(".local/state/nn-agents/pages_folder_update/state.json")  # in the home folder, as is the next
LOG_FOLDER = Path(f".local/state/NN_logs/pinfo/{TOOL_NAME}")
EXIT_CODES = {"checked": 0, "nothing_to_check": 0, "switched_off": 0, "busy": 1}
SIDE_BY_SIDE = 6
AUTHOR_HAS = timedelta(hours=2)  # after the merge, before an owner is told
OWNER_HAS = timedelta(hours=72)

Find = tuple[dict[str, Any], dict[str, Any]]  # the line searched, and one of its finds


class FindsLog(CorrectionsLog):
    """Its lines are the program's memory."""

    def list_kind(self, kind: str) -> list[dict[str, Any]]:
        return [line for line in self.read() if line["kind"] == kind]

    def list_over(self) -> set[int]:
        """The pull requests whose search is over."""
        return {line["number"] for line in self.read() if line["kind"] in ("searched", "left_out") or line.get("skipped")}

    def list_priced(self) -> list[dict[str, Any]]:
        """The lines whose prices count. A search that broke off has only its line search_started, whose price isn't known."""
        lines, ended = [], set()
        for line in reversed(self.read()):
            if line["kind"] in ("searched", "search_failed"):
                ended.add(line["number"])
            elif line["kind"] == "search_started" and line["number"] in ended:
                ended.discard(line["number"])
                continue
            lines.append(line)
        return lines

    def list_open_finds(self) -> list[Find]:
        with_outcome = {line["find_id"] for line in self.list_kind("outcome")}
        return [(searched, find) for searched in self.list_kind("searched") for find in searched["finds"] if find["id"] not in with_outcome]

    def read_told(self, to: str) -> dict[str, datetime]:
        """When a message to the author or an owner told of a find, by its id."""
        return {find_id: datetime.fromisoformat(line["at"]) for line in self.list_kind("message") if line["to"] == to for find_id in line["find_ids"]}

    def read_ends(self) -> dict[int, End]:
        return {line["number"]: End(line["state"], line["merged_at"]) for line in self.list_kind("ended")}


@dataclass
class PagesFind:
    """One run. What it has done so far stands in its fields, so that a run that stops partway can still say it."""

    home: Path
    run: Runner
    settings: ProgramSettings
    log: FindsLog
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    searched: list[int] = field(default_factory=list)
    sent: list[str] = field(default_factory=list)
    cost_usd: float = 0.0
    changed: bool = False

    def __post_init__(self) -> None:
        self.pages = {file.stem: file.read_text(encoding="utf-8") for file in (self.home / "NN-pages").glob("*.md")}

        if not self.pages:  # as while the folder is being restored: every page would count as gone
            raise FileNotFoundError(f"there is no page in {self.home / 'NN-pages'}, so nothing was done")
        self.titles = read_page_titles(self.home)

    def go(self) -> None:
        if not self.log.list_kind("started"):
            self._add_line("started")
            return
        ends = self.read_ends(writes=True)
        for searched in self.list_untold_authors(ends):
            self._tell_author(searched)
        for find, outcome in self.list_outcomes(ends):
            self._add_line("outcome", number=find[0]["number"], find_id=find[1]["id"], outcome=outcome)
        self._tell_owners(self.list_due_for_owners(ends))
        if waiting := self.list_waiting():
            self._search(waiting)

    def plan(self) -> dict[str, Any]:
        """The output of a dry run."""
        to_search, to_send = [], []
        if self.log.list_kind("started"):
            to_search = [pull_request.number for pull_request in self.list_waiting() if not self._is_by_test_side(pull_request)]
            if self._has_reached_limit():
                to_search = []
            ends = self.read_ends(writes=False)
            finds = [(searched, find) for searched in self.list_untold_authors(ends) for find in searched["finds"]]
            with_outcome = {find[1]["id"] for find, _ in self.list_outcomes(ends)}
            finds += [find for find in self.list_due_for_owners(ends) if find[1]["id"] not in with_outcome]
            to_send = [{"number": searched["number"], "page": find["page"]} for searched, find in finds]
        changed = bool(to_search or to_send)
        state = "error" if self.reasons else "checked" if changed else "nothing_to_check"
        return {"output_state": state, "dry_run": True, "changed": changed, "to_search": to_search, "to_send": to_send, "reasons": self.reasons}

    # --- What became of earlier finds ---

    def read_ends(self, *, writes: bool) -> dict[int, End]:
        """How the pull requests with open finds ended. Those that are still open aren't in it."""
        ends = self.log.read_ends()
        for number in sorted({searched["number"] for searched, _ in self.log.list_open_finds()} - set(ends)):
            try:
                end = read_end(self.run, number, self.log.now())
            except Exception as error:  # noqa: BLE001 - the finds of this one wait, and the others go on
                self.reasons.append(f"how NN PR {number} ended couldn't be read: {error}")
                continue
            if end:
                ends[number] = end
                if writes and end.is_final:
                    self._add_line("ended", number=number, state=end.state, merged_at=end.merged_at)
        return ends

    def list_open_finds(self) -> Iterator[Find]:
        """Each with the title that its page has now."""
        for searched, find in self.log.list_open_finds():
            title = self.titles.get(find.get("doc_id"), find["page"])
            if find.get("doc_id") in self.titles and title not in self.pages:
                continue  # the page exists, but its file is just being written under another title: the next run sees it
            yield searched, find | {"page": title}

    def list_outcomes(self, ends: dict[int, End]) -> Iterator[tuple[Find, str]]:
        told = self.log.read_told("owner")
        for searched, find in self.list_open_finds():
            if not (end := ends.get(searched["number"])) or not end.is_final:
                continue
            place = PagePlace(find["place"], find["before"], find["after"], find["count"])
            if end.state == "closed":
                yield (searched, find), "closed"
            elif find["id"] not in told:
                if self._find_ready_time(searched, end) <= self.log.now() and is_corrected(self.pages.get(find["page"]), place):
                    yield (searched, find), "corrected_before_owner"
            elif is_corrected(self.pages.get(find["page"]), place):
                yield (searched, find), "corrected_after_owner"
            elif told[find["id"]] + OWNER_HAS <= self.log.now():
                yield (searched, find), "left"

    def list_due_for_owners(self, ends: dict[int, End]) -> list[Find]:
        """Those without an outcome in the log that no owner has been told of."""
        told = self.log.read_told("owner")
        due = []
        for searched, find in self.list_open_finds():
            end = ends.get(searched["number"])
            if find["id"] in told or not end or end.state == "closed":
                continue
            if self._find_ready_time(searched, end) <= (self.log.now() if find["misleads"] else find_last_morning(self.log.now())):
                due.append((searched, find))
        return due

    def _find_ready_time(self, searched: dict[str, Any], end: End) -> datetime:
        return max(datetime.fromisoformat(searched["at"]), datetime.fromisoformat(end.merged_at)) + AUTHOR_HAS

    # --- Messages ---

    def list_untold_authors(self, ends: dict[int, End]) -> list[dict[str, Any]]:
        told, closed = self.log.read_told("author"), {number for number, end in ends.items() if end.state == "closed"}
        return [
            searched
            for searched in self.log.list_kind("searched")
            if searched["finds"] and searched["author"] and searched["finds"][0]["id"] not in told and searched["number"] not in closed
        ]

    def _tell_author(self, searched: dict[str, Any]) -> None:
        self._log_message(searched["author"], "author", searched["finds"], send_to_author(searched, self.run))

    def _tell_owners(self, due: list[Find]) -> None:
        recipients = RecipientFinder(self.home, self.run, self.settings.agents, self.warnings)
        told = self.log.read_told("author")
        grouped: dict[str, list[Find]] = defaultdict(list)
        for searched, find in due:
            if recipient := recipients.find_owner(find["page"]):
                grouped[recipient].append((searched, find))
        for recipient, finds in grouped.items():
            problem = send_to_owner(recipient, [(searched, find, find["id"] in told) for searched, find in finds], self.run)
            self._log_message(recipient, "owner", [find for _, find in finds], problem)

    def _log_message(self, recipient: str, to: str, finds: list[dict[str, Any]], problem: str | None) -> None:
        if problem:
            self.reasons.append(f"the message to {recipient} failed, and the next run tries it again: {problem}")
            return
        self._add_line("message", recipient=recipient, to=to, find_ids=[find["id"] for find in finds])
        self.sent.append(recipient)

    # --- Searches ---

    def list_waiting(self) -> list[PullRequest]:
        """The pull requests whose search isn't over, oldest first."""
        started = datetime.fromisoformat(self.log.list_kind("started")[0]["at"])
        found: dict[int, PullRequest] = {}
        for state in ("open", "merged"):
            try:
                found |= {pull_request.number: pull_request for pull_request in list_pull_requests(self.run, state)}
            except Exception as error:  # noqa: BLE001 - the pull requests of the other list are still searched
                self.reasons.append(f"the {state} pull requests couldn't be listed: {error}")
        waiting = [
            pull_request for pull_request in found.values() if (pull_request.merged_at >= started if pull_request.merged_at else not pull_request.is_draft)
        ]
        over = self.log.list_over()
        return sorted((pull_request for pull_request in waiting if pull_request.number not in over), key=lambda pull_request: pull_request.number)

    def _search(self, waiting: list[PullRequest]) -> None:
        with open_repository(self.home / "NN", self.run) as repository:
            try:
                main = repository.fetch("refs/heads/main", "main")
            except Exception as error:  # noqa: BLE001 - it concerns every pull request, so none counts as failed
                self.reasons.append(f"main couldn't be fetched, so nothing was searched: {error}")
                return
            changes = self._list_changes(waiting, repository, main)
            while group := [change for _, change in zip(range(SIDE_BY_SIDE), changes, strict=False)]:
                if self._search_group(group, repository):
                    break

    def _list_changes(self, waiting: list[PullRequest], repository: Repository, main: str) -> Iterator[tuple[PullRequest, Change]]:
        """Those to search. The others get their line in the log here."""
        for pull_request in waiting:
            if self._is_by_test_side(pull_request):
                self._add_line("left_out", number=pull_request.number, reason="test_side")
                continue
            try:
                change = repository.read_change(pull_request, main)
            except Exception as error:  # noqa: BLE001 - the others go on
                self._log_failure(pull_request.number, FinderAnswer(0, None, problem=f"git failed: {error}"))
                continue
            if change is None:
                continue
            if not change.has_code:
                self._add_line("left_out", number=pull_request.number, reason="no_code")
            elif self._has_reached_limit():
                self._add_line("left_out", number=pull_request.number, reason="over_daily_limit")
            else:
                yield pull_request, change

    def _search_group(self, group: list[tuple[PullRequest, Change]], repository: Repository) -> bool:
        """Whether claude itself failed."""
        claude_failed = False
        with TemporaryDirectory(prefix=f"{TOOL_NAME}_") as parent, ThreadPoolExecutor(SIDE_BY_SIDE) as pool:
            folders = [Path(parent) / str(pull_request.number) for pull_request, _ in group]
            for folder, (_, change) in zip(folders, group, strict=True):  # all before the first search, whose answer a failure here would lose
                self._write_folder(folder, change, repository)
            for pull_request, _ in group:
                self._add_line("search_started", number=pull_request.number, cost_usd=None)
            searches = {
                pool.submit(ask_pages_finder, pull_request, change, folder, self.pages, self.home, self.run): (pull_request, change)
                for folder, (pull_request, change) in zip(folders, group, strict=True)
            }
            for search in as_completed(searches):
                pull_request, change = searches[search]
                answer = search.result()
                self.cost_usd += count_price(answer.cost_usd)
                claude_failed = claude_failed or answer.claude_failed
                if answer.problem:
                    self._log_failure(pull_request.number, answer)
                else:
                    self._log_search(pull_request, change, answer)
        return claude_failed

    def _write_folder(self, folder: Path, change: Change, repository: Repository) -> None:
        (folder / "repo").mkdir(parents=True)
        repository.write_code(change.tree, folder / "repo")
        (folder / "pages").mkdir()
        for title, text in self.pages.items():
            (folder / "pages" / f"{title}.md").write_text(text, encoding="utf-8")

    def _has_reached_limit(self) -> bool:
        return add_prices_of_day(self.log.list_priced(), self.log.now()) >= self.settings.max_usd_a_day

    def _is_by_test_side(self, pull_request: PullRequest) -> bool:
        author = self._find_author(pull_request)
        return author is not None and is_test_side(author)

    def _find_author(self, pull_request: PullRequest) -> str | None:
        return find_branch_agent(pull_request.branch, self.settings.agents | {LEADER})

    def _log_search(self, pull_request: PullRequest, change: Change, answer: FinderAnswer) -> None:
        doc_ids = {title: doc_id for doc_id, title in self.titles.items()}
        self._add_line(
            "searched",
            number=pull_request.number,
            title=pull_request.title,
            head=change.commit,
            author=self._find_author(pull_request),
            was_merged=pull_request.merged_at is not None,
            named_pages=pull_request.named_pages,
            dropped=answer.dropped,
            cost_usd=answer.cost_usd,
            seconds=answer.seconds,
            finds=[find | {"doc_id": doc_ids.get(find["page"])} for find in answer.finds],
        )
        self.searched.append(pull_request.number)
        for searched in self.list_untold_authors(self.log.read_ends()):
            if searched["number"] == pull_request.number:
                self._tell_author(searched)

    def _log_failure(self, number: int, answer: FinderAnswer) -> None:
        is_skipped = not is_usage_limit(answer.problem) and self._is_last_try(number, answer.claude_failed)
        self._add_line("search_failed", number=number, cost_usd=answer.cost_usd, claude_failed=answer.claude_failed, problem=answer.problem, skipped=is_skipped)
        what = f"the search for NN PR {number} failed"
        if is_skipped:
            self.reasons.append(f"{what} again, so it is skipped: {answer.problem}")
        elif answer.claude_failed:
            self.reasons.append(f"{what}, because claude did; the next run tries it again: {answer.problem}")
        else:
            self.warnings.append(f"{what}, and the next run tries it once more: {answer.problem}")

    def _is_last_try(self, number: int, claude_failed: bool) -> bool:
        """Whether the fault seems to lie in the pull request."""
        lines = self.log.read()
        failures = [
            place
            for place, line in enumerate(lines)
            if line["kind"] == "search_failed" and line["number"] == number and line["claude_failed"] == claude_failed and not is_usage_limit(line["problem"])
        ]
        if claude_failed:  # it can be claude's own trouble, unless another search has ended well meanwhile
            return bool(failures) and any(line["kind"] == "searched" for line in lines[failures[0] :])
        return bool(failures)

    def _add_line(self, kind: str, **fields: Any) -> None:
        self.log.add(kind, **fields)
        self.changed = True

    def build_output(self) -> dict[str, Any]:
        return {
            "output_state": "error" if self.reasons else "checked" if self.searched or self.sent else "nothing_to_check",
            "changed": self.changed,
            "searched": self.searched,
            "sent": self.sent,
            "cost_usd": round(self.cost_usd, 4),
            "warnings": self.warnings,
            "reasons": self.reasons,
        }


def is_usage_limit(problem: str | None) -> bool:
    return CLAUDE_USAGE_LIMIT_PATTERN.search(problem or "") is not None


def read_page_titles(home: Path) -> dict[str | None, str]:
    """The title of each page's file in ~/NN-pages, by the ID of its Google Doc, which stays when the page gets another title."""
    file = home / PAGES_UPDATER_STATE
    if not file.is_file():
        return {}
    pages = json.loads(file.read_text(encoding="utf-8"))["pages"]
    return {doc_id: page["written_title"] for doc_id, page in pages.items() if page["written_title"]}


def build_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=COMMAND,
        description="Exit 0 if what there was to do is done, if there was nothing, or if the program is switched off in nn-agents.json; "
        "1 if another run is at work; 2 on an error. "
        "Has an AI look at each pull request with code for sentences on NN's pages that it makes wrong. The author is told at once, "
        "and the pages' owners from two hours after the merge on, if the page hasn't been corrected. A timer starts it every 2 minutes.",
    )
    parser.add_argument(
        "--dry_run", action="store_true", help="list the pull requests to search and the finds to send now; start, send, fetch and write nothing"
    )
    return parser


def main(
    arguments: Sequence[str] | None = None,
    home: Path | None = None,
    run: Runner = subprocess.run,
    now: Now = lambda: datetime.now(UTC),
) -> int:
    args = build_parser().parse_args(arguments)
    return run_and_print_tool_output(TOOL_NAME, lambda: run_command(home or Path.home(), run, now, dry_run=args.dry_run), EXIT_CODES)


def run_command(home: Path, run: Runner, now: Now, *, dry_run: bool) -> dict[str, Any]:
    try:
        settings = read_program_settings(home, SWITCH_KEY, MAX_USD_KEY)
    except SettingsError as error:
        return {"output_state": "error", "reasons": [str(error)]}
    if settings is None:
        return {"output_state": "switched_off"}
    log = FindsLog(home / LOG_FOLDER / "finds.jsonl", now)
    if dry_run:
        return PagesFind(home, run, settings, log).plan()
    with hold_lock(home / LOG_FOLDER / "lock") as is_held:
        if not is_held:
            return {"output_state": "busy", "reasons": ["another run is at work, so this one did nothing"]}
        try:
            pages_find = PagesFind(home, run, settings, log)
        except FileNotFoundError as error:
            return {"output_state": "error", "reasons": [str(error)]}
        try:
            pages_find.go()
        except Exception as error:  # noqa: BLE001 - the output must still say what was done
            pages_find.reasons.append(f"the run stopped partway: {type(error).__name__}: {error}")
    return pages_find.build_output()


if __name__ == "__main__":
    print(f"{TOOL_NAME}: Run the package instead: {COMMAND}", file=sys.stderr)
    sys.exit(2)
