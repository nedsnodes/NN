"""The command propose: ask two copies of an ended session, check what they propose, and change the pages, suggest it, or keep it for the owner.

It also checks what the session found out that no page says, and keeps that for the owner.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import cached_property
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import build_mini_agent_context_pack, read_mini_agent_setup, run_mini_agent_job
from nn.common.nn_gdocs_run__common import NnGdocsError, Runner, run_nn_gdocs
from nn.common.prompt_file__common import read_prompt_file
from nn.common.transcript_read__common import hide_secrets
from nn.pinfo.session_end_page_corrections.corrections__common import (
    NN_GDOCS,
    UNKNOWN_PRICE_COUNTS_AS_USD,
    CorrectionsLog,
    Page,
    Settings,
    crosses_sides,
    find_owner,
    has_known_owner,
    list_pages,
    may_read_test_plans,
    read_page,
    refuse_direct_run,
)
from nn.pinfo.session_end_page_corrections.found_facts import MAX_FACTS, build_fact_id, find_excerpts, is_usable_fact, list_page_lines
from nn.pinfo.session_end_page_corrections.page_text__common import find_sentence, is_change_in_page, plan_plain_change
from nn.pinfo.session_end_page_corrections.session_copy import CopyAnswer, ask_session_copy

READER_SETUP_FILE = Path(__file__).with_name("page_corrections_second_reader__mini_agent_setup.json")
READER_PROMPT_FILE = Path(__file__).with_name("page_corrections_second_reader__prompt.md")
FACT_READER_PROMPT_FILE = Path(__file__).with_name("page_facts_second_reader__prompt.md")
OTHER_SIDE_PROMPT_FILE = Path(__file__).with_name("page_corrections_other_side__prompt.md")
PACIFIC_TIME = ZoneInfo("America/Los_Angeles")
COPIES = (1, 2)
OPS = ("change", "delete", "add")
FIELDS = ("op", "page", "sentence", "new_text", "problem", "evidence")
REACHED_THE_PAGE = ("changed", "suggested", "for_owner")
TURNED_DOWN = ("needless", "wrong")
FACT_TURNED_DOWN = ("known", *TURNED_DOWN)
TELLS_OTHER_SIDE = "tells_other_side"
# A wrong change in one of these changes at once what agents or tests do, and many lists hold live entries of others.
ONLY_FOR_OWNER_ENDINGS = ("__prompt", "__instructions", "__contract", "__test_plan", "__list")


@dataclass(frozen=True)
class Verdict:
    word: str
    why: str | None = None
    cost_usd: float | None = 0.0  # None if it isn't known
    failure: str | None = None


@dataclass(frozen=True)
class Outcome:
    word: str
    page: Page | None = None
    verdict: Verdict = field(default_factory=lambda: Verdict(""))
    write_problem: str | None = None  # what the owner must know about a write that may have landed
    failure: str | None = None  # why a read, the second reader or a write failed


@dataclass(frozen=True)
class Proposing:
    """One run of propose."""

    agent: str
    transcript: Path
    home: Path
    run: Runner
    settings: Settings
    log: CorrectionsLog

    @cached_property
    def pages(self) -> dict[str, bool]:
        return list_pages(self.home, self.run)

    @property
    def session_id(self) -> str:
        return self.transcript.stem

    def go(self) -> dict[str, Any]:
        lines = self.log.read()
        if any(line["kind"] == "session_done" and line["session_id"] == self.session_id for line in lines):
            return {"output_state": "already_handled"}
        if not is_drawn(self.session_id, self.settings.share or 0):
            if not any(line["kind"] == "session_not_drawn" and line["session_id"] == self.session_id for line in lines):
                self.log.add("session_not_drawn", agent=self.agent, session_id=self.session_id)
            return {"output_state": "not_drawn"}
        if add_prices_of_day(lines, self.log.now()) >= (self.settings.max_usd_a_day or 0):
            return {
                "output_state": "over_daily_limit",
                "reasons": [f"the prices of today have reached {self.settings.max_usd_a_day} dollars, so no copy was made"],
            }
        # Both copies before any second reader, because the session's prompt cache soon gets cold.
        answers = [self._ask_copy(number) for number in COPIES]
        problems = [f"copy {number}: {answer.problem}" for number, answer in zip(COPIES, answers, strict=True) if answer.problem]
        if len(problems) == len(COPIES):
            return {"output_state": "error", "reasons": problems}
        failed_copies = len(problems)
        outcomes: Counter[str] = Counter()
        spent = sum(count_price(answer.cost_usd) for answer in answers)
        for number, answer in zip(COPIES, answers, strict=True):
            for position, answered in enumerate(answer.proposals, start=1):
                proposal = self._name_skill_page(answered)
                outcome = self._handle(proposal)
                self._log_proposal(number, proposal, outcome)
                outcomes[outcome.word] += 1
                spent += count_price(outcome.verdict.cost_usd)
                if outcome.failure:
                    problems.append(f"proposal {number}/{position}: {outcome.failure}")
        fact_outcomes: Counter[str] = Counter()
        found_out = next(answer.found_out for answer in answers if not answer.problem)
        for position, answered in enumerate(found_out[:MAX_FACTS], start=1):
            fact = {**answered, "page": self._find_skill_page(answered["page"])} if is_usable_fact(answered) else answered
            outcome = self._handle_fact(fact)
            self._log_fact(fact, outcome)
            fact_outcomes[outcome.word] += 1
            spent += count_price(outcome.verdict.cost_usd)
            if outcome.failure:
                problems.append(f"fact {position}: {outcome.failure}")
        self.log.add("session_done", agent=self.agent, session_id=self.session_id, outcomes=dict(outcomes), fact_outcomes=dict(fact_outcomes))
        return {
            "output_state": "done",
            "outcomes": dict(outcomes),
            "fact_outcomes": dict(fact_outcomes),
            "failed_copies": failed_copies,
            "cost_usd": round(spent, 4),
            "warnings": problems,
        }

    def _ask_copy(self, number: int) -> CopyAnswer:
        answer = ask_session_copy(self.transcript, self.home, self.run)
        self.log.add(
            "copy",
            agent=self.agent,
            session_id=self.session_id,
            number=number,
            cost_usd=answer.cost_usd,
            cache_was_warm=answer.cache_was_warm,
            not_followed=answer.not_followed,
            **({"problem": answer.problem} if answer.problem else {}),
        )
        return answer

    def _log_proposal(self, number: int, proposal: Any, outcome: Outcome) -> None:
        fields = proposal if isinstance(proposal, dict) else {}
        owner = find_owner(outcome.page, self.settings.agents) if outcome.page else None
        self.log.add(
            "proposal",
            agent=self.agent,
            session_id=self.session_id,
            id=build_proposal_id(fields),
            copy=number,
            **{name: fields.get(name) for name in FIELDS},
            owner=owner,
            crosses_sides=crosses_sides(self.agent, owner) if owner else None,
            outcome=outcome.word,
            verdict_reason=outcome.verdict.why,
            cost_usd=outcome.verdict.cost_usd,
            **({"write_problem": outcome.write_problem} if outcome.write_problem else {}),
            **({"failure": outcome.failure} if outcome.failure else {}),
        )

    def _name_skill_page(self, proposal: Any) -> Any:
        return {**proposal, "page": self._find_skill_page(proposal["page"])} if is_usable(proposal) else proposal

    def _find_skill_page(self, title: str) -> str:
        """The page of the skill if title is a skill's name as agents see it, such as merge or call-agent, and else title."""
        skill_page = f"{title.replace('-', '_')}_skill__instructions"
        try:
            return skill_page if title not in self.pages and skill_page in self.pages else title
        except NnGdocsError:  # _open_page meets it too, and it is logged
            return title

    def _handle(self, proposal: Any) -> Outcome:
        if not is_usable(proposal):
            return Outcome("unusable")
        if any(hide_secrets(proposal[name]) != proposal[name] for name in ("sentence", "new_text", "problem")):
            return Outcome("secret")
        if is_test_plan(proposal["page"]) and not may_read_test_plans(self.agent):
            return Outcome("not_for_this_agent")
        if self._is_repeated(proposal):
            return Outcome("repeated")
        page = self._open_page(proposal["page"])
        if isinstance(page, Outcome):
            return page
        places = find_sentence(proposal["sentence"], page.text)
        if len(places) != 1 or "\n" in places[0]:  # over the end of a paragraph, the change would join the two
            return Outcome("sentence_not_found", page)
        verdict = self._judge(proposal, page)
        if verdict.word != "right":
            return Outcome(verdict.word, page, verdict, failure=verdict.failure)
        word, write_problem, failure = self._apply(proposal, page)
        return Outcome(word, page, verdict, write_problem, failure)

    def _open_page(self, title: str) -> Page | Outcome:
        """The page as it is now, or why its owner can't be told of anything on it."""
        try:
            is_closed = self.pages.get(title)
            if is_closed is False:  # its pending suggestions can be anybody's
                return Outcome("open_to_anyone")
            page = read_page(title, self.home, self.run) if is_closed else None
        except NnGdocsError as error:
            return Outcome("read_failed", failure=str(error))
        if page is None or page.title != title:
            return Outcome("page_not_found")
        if is_test_plan(title) and not may_read_test_plans(find_owner(page, self.settings.agents)):  # as when a subsystem has no test_manager yet
            return Outcome("not_for_owner", page)
        return page

    def _handle_fact(self, fact: Any) -> Outcome:
        if not is_usable_fact(fact):
            return Outcome("unusable")
        if hide_secrets(fact["fact"]) != fact["fact"]:
            return Outcome("secret")
        if is_test_plan(fact["page"]) and not may_read_test_plans(self.agent):
            return Outcome("not_for_this_agent")
        earlier = [line for line in self.log.read() if line["kind"] == "fact"]
        handled = ("for_owner", *FACT_TURNED_DOWN)
        if any((line["page"], line["fact"]) == (fact["page"], fact["fact"]) and line["outcome"] in handled for line in earlier):
            return Outcome("repeated")
        page = self._open_page(fact["page"])
        if isinstance(page, Outcome):
            return page
        owner = find_owner(page, self.settings.agents)
        sent = [line["fact"] for line in earlier if line["outcome"] == "for_owner" and line["owner"] == owner]
        verdict = self._judge_fact(fact, page, sent)
        return Outcome("for_owner" if verdict.word == "right" else verdict.word, page, verdict, failure=verdict.failure)

    def _log_fact(self, fact: Any, outcome: Outcome) -> None:
        fields = fact if isinstance(fact, dict) else {}
        owner = find_owner(outcome.page, self.settings.agents) if outcome.page else None
        self.log.add(
            "fact",
            agent=self.agent,
            session_id=self.session_id,
            id=build_fact_id(fields),
            **{name: fields.get(name) for name in ("page", "fact", "evidence", "search_words")},
            owner=owner,
            crosses_sides=crosses_sides(self.agent, owner) if owner else None,
            outcome=outcome.word,
            verdict_reason=outcome.verdict.why,
            cost_usd=outcome.verdict.cost_usd,
            **({"failure": outcome.failure} if outcome.failure else {}),
        )

    def _is_repeated(self, proposal: dict[str, str]) -> bool:
        is_add = proposal["op"] == "add"
        for line in self.log.read():
            if line["kind"] != "proposal" or (line["page"], line["sentence"]) != (proposal["page"], proposal["sentence"]) or (line["op"] == "add") != is_add:
                continue
            is_same_text = line["new_text"] == proposal["new_text"]
            if (line["outcome"] in REACHED_THE_PAGE and (is_same_text or not is_add)) or (line["outcome"] in TURNED_DOWN and is_same_text):
                return True
        return False

    def _judge(self, proposal: dict[str, str], page: Page) -> Verdict:
        crosses = crosses_sides(self.agent, find_owner(page, self.settings.agents))
        brief = read_prompt_file(
            READER_PROMPT_FILE,
            **{**proposal, "new_text": proposal["new_text"] or "(delete the old sentence)"},
            after=", after which the new text goes" if proposal["op"] == "add" else "",
            agent=self.agent,
            page_text=page.text,
            **describe_other_side(crosses),
        )
        return self._ask_reader(brief, TURNED_DOWN, crosses)

    def _judge_fact(self, fact: dict[str, Any], page: Page, sent: list[str]) -> Verdict:
        crosses = crosses_sides(self.agent, find_owner(page, self.settings.agents))
        words = fact["search_words"]
        brief = read_prompt_file(
            FACT_READER_PROMPT_FILE,
            page=fact["page"],
            fact=fact["fact"],
            evidence=fact["evidence"],
            agent=self.agent,
            page_text=page.text,
            other_pages=find_excerpts(list_page_lines(self.home, fact["page"]), words, 40),
            sent_before=find_excerpts([("", text) for text in sent], words, 20),
            **describe_other_side(crosses),
        )
        return self._ask_reader(brief, FACT_TURNED_DOWN, crosses)

    def _ask_reader(self, brief: str, turned_down: tuple[str, ...], crosses: bool) -> Verdict:
        """The second reader's verdict. It is asked once more if its first answer isn't usable."""
        first = self._ask_reader_once(brief, turned_down, crosses)
        if not first.failure:
            return first
        second = self._ask_reader_once(brief, turned_down, crosses)
        cost = None if first.cost_usd is None or second.cost_usd is None else first.cost_usd + second.cost_usd
        return replace(second, cost_usd=cost)

    def _ask_reader_once(self, brief: str, turned_down: tuple[str, ...], crosses: bool) -> Verdict:
        setup = read_mini_agent_setup(READER_SETUP_FILE)
        checkout = self.home / "NN"
        record = run_mini_agent_job(
            setup,
            build_mini_agent_context_pack(setup, checkout),
            brief,
            cwd=checkout,
            pack_dir=self.home / ".local/state/nn-agents/mini-agent-packs",
            runner=self.run,
        )
        answer = record.get("answer") or {}
        word = answer.get("verdict")
        why = answer.get("why")
        has_why = isinstance(why, str) and bool(why.strip())
        is_known = answer.get("output_state") == "judged" and has_why and word in ("right", *turned_down, "unknown", *([TELLS_OTHER_SIDE] if crosses else []))
        if is_known:
            return Verdict(word, why, record.get("cost_usd"))
        failure = "; ".join(record.get("reasons") or ["the second reader's answer has no verdict with a reason"])
        return Verdict("unknown", None, record.get("cost_usd"), failure)

    def _apply(self, proposal: dict[str, str], page: Page) -> tuple[str, str | None, str | None]:
        """(the outcome, what the owner must know about a write that may have landed, why the write failed)."""
        title, op = proposal["page"], proposal["op"]
        is_owners = title in self.settings.held_pages or op == "add" or title == "AGENTS" or title.endswith(ONLY_FOR_OWNER_ENDINGS)
        if is_owners or not has_known_owner(page, self.settings.agents) or crosses_sides(self.agent, find_owner(page, self.settings.agents)):
            return "for_owner", None, None
        done = "suggested" if page.is_suggest else "changed"
        change = plan_plain_change(proposal["sentence"], proposal["new_text"], page.text)
        if change is None or not page.revision_id:
            return "for_owner", None, None
        changes = json.dumps([{"op": "replace", "find": change.old_text, "text": change.new_text}])
        # The version that the second reader saw: an edit since then can have changed what the sentence means there.
        try:
            written = run_nn_gdocs(
                ["doc_change_list_apply", title, "--changes", "-", "--expected-revision-id", page.revision_id],
                account="claude",
                nn_gdocs=self.home / NN_GDOCS,
                run=lambda command, **options: self.run(command, input=changes, **options),
            )
        except NnGdocsError as write_error:
            if (write_error.output or {}).get("changed") is False:  # nothing was written, even if someone else has made the same change
                return "for_owner", None, str(write_error)
            try:
                now = read_page(title, self.home, self.run, needs_owner=False)
            except NnGdocsError as read_error:
                return (
                    "for_owner",
                    f"The change may be in the page already: writing it failed ({write_error}), and so did reading the page again ({read_error}).",
                    str(write_error),
                )
            is_done = now is not None and is_change_in_page(op, proposal["sentence"], proposal["new_text"], now.text)
            return done if is_done else "for_owner", None, None if is_done else str(write_error)
        if written.get("changed") is False:
            return "for_owner", None, "nn-gdocs found nothing to change"
        # In a #suggest page, nn-gdocs changes a line of the header directly.
        return {"EDIT": "changed", "SUGGEST": "suggested"}.get(written.get("write_mode"), done), None, None


def is_drawn(session_id: str, share: float) -> bool:
    """By lot and not first come, first served: else the daily limit would leave out every evening. Falls the same way each time."""
    digits = hashlib.sha256(f"session_end_page_corrections:{session_id}".encode()).hexdigest()[:8]
    return int(digits, 16) / 2**32 < share


def build_proposal_id(proposal: dict[str, Any]) -> str:
    """The same for the same correction, also from another session."""
    parts = [proposal.get(name) for name in ("op", "page", "sentence", "new_text")]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:16]


def is_test_plan(title: str) -> bool:
    return title.endswith("__test_plan")


def describe_other_side(crosses: bool) -> dict[str, str]:
    """What the second reader's prompt says of the two sides of testing: nothing, unless the proposal or fact crosses sides."""
    if not crosses:
        return {"other_side": "", "other_side_word": ""}
    return {"other_side": read_prompt_file(OTHER_SIDE_PROMPT_FILE), "other_side_word": f' or "{TELLS_OTHER_SIDE}"'}


def is_usable(proposal: Any) -> bool:
    if not isinstance(proposal, dict) or not all(isinstance(proposal.get(name), str) for name in FIELDS):
        return False
    has_new_text = bool(proposal["new_text"].strip())
    return (
        proposal["op"] in OPS
        and all(proposal[name].strip() for name in ("page", "sentence", "problem"))
        and (not proposal["new_text"] if proposal["op"] == "delete" else has_new_text)
        and proposal["new_text"] != proposal["sentence"]
    )


def count_price(cost_usd: float | None) -> float:
    return UNKNOWN_PRICE_COUNTS_AS_USD if cost_usd is None else cost_usd


def add_prices_of_day(lines: list[dict[str, Any]], now: datetime) -> float:
    today = now.astimezone(PACIFIC_TIME).date()
    return sum(
        count_price(line["cost_usd"]) for line in lines if "cost_usd" in line and datetime.fromisoformat(line["at"]).astimezone(PACIFIC_TIME).date() == today
    )


if __name__ == "__main__":
    refuse_direct_run()
