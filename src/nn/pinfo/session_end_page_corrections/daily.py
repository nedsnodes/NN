"""The command daily: tell each owner what was changed on its pages and what waits for it, and look which changes still stand."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.nn_gdocs_run__common import NnGdocsError, Runner
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.session_end_page_corrections.corrections__common import DEFAULT_OWNER, CorrectionsLog, read_page, refuse_direct_run
from nn.pinfo.session_end_page_corrections.page_text__common import is_change_in_page

MESSAGE_FILE = Path(__file__).with_name("page_corrections_owner_message__prompt.md")
SENDER = "session_end_page_corrections"
TOLD_OUTCOMES = {
    "changed": "changed in the page",
    "suggested": "suggested in the page",
    "for_owner": "not made: you decide",
}
ANSWERS_OF_PINFO_MANAGER = "~/.local/state/nn-agents/pinfo_manager/found_facts_answers.md"
LOOKS_BACK = timedelta(days=7)


@dataclass(frozen=True)
class Telling:
    """One run of daily."""

    home: Path
    run: Runner
    log: CorrectionsLog
    dry_run: bool

    def go(self) -> dict[str, Any]:
        lines = self.log.read()
        told = {proposal_id for line in lines if line["kind"] == "message" for proposal_id in line["proposal_ids"]}
        by_owner: dict[str, list[dict[str, Any]]] = {}
        for line in lines:
            is_told_kind = line["kind"] == "fact" and line["outcome"] == "for_owner" or line["kind"] == "proposal" and line["outcome"] in TOLD_OUTCOMES
            if is_told_kind and line["id"] not in told:
                by_owner.setdefault(line["owner"], []).append(line)
        messages = {owner: build_owner_message(proposals) for owner, proposals in by_owner.items()}
        reasons: list[str] = []
        if self.dry_run:
            owners = list(messages)
        else:
            owners = [owner for owner, text in messages.items() if self._send(owner, text, by_owner[owner], reasons)]
            self._look_at_changes(lines, reasons)
        state = "error" if reasons else "sent" if owners else "nothing_to_send"
        return {
            "output_state": state,
            "changed": bool(owners),
            "owners": owners,
            **({"dry_run": True, "messages": messages} if self.dry_run else {}),
            "reasons": reasons,
        }

    def _send(self, owner: str, text: str, proposals: list[dict[str, Any]], reasons: list[str]) -> bool:
        outcome = run_send_named_agent_message(SENDER, owner, text, self.run, can_wait=True)
        if outcome.problem:
            reasons.append(f"the message to {owner} failed, and the next run tries it again: {outcome.problem}")
            return False
        self.log.add("message", owner=owner, proposal_ids=[proposal["id"] for proposal in proposals])
        return True

    def _look_at_changes(self, lines: list[dict[str, Any]], reasons: list[str]) -> None:
        since = self.log.now() - LOOKS_BACK
        for line in lines:
            if line["kind"] != "proposal" or line["outcome"] != "changed" or datetime.fromisoformat(line["at"]) < since:
                continue
            try:
                page = read_page(line["page"], self.home, self.run, needs_owner=False)
            except NnGdocsError as error:
                reasons.append(f"{line['page']} couldn't be read, so whether {line['id']} still stands isn't known: {error}")
                continue
            still_there = None if page is None else is_change_in_page(line["op"], line["sentence"], line["new_text"], page.text)
            self.log.add("still_there", proposal_id=line["id"], still_there=still_there)


def build_owner_message(proposals: list[dict[str, Any]]) -> str:
    waiting = sum(proposal["outcome"] == "for_owner" for proposal in proposals)
    return read_prompt_file(
        MESSAGE_FILE, done=len(proposals) - waiting, waiting=waiting, proposals="\n\n".join(describe_proposal(proposal) for proposal in proposals)
    )


def describe_proposal(proposal: dict[str, Any]) -> str:
    if proposal["kind"] == "fact":
        return describe_fact(proposal)
    old = "Goes after this sentence" if proposal["op"] == "add" else "Old sentence"
    parts = [
        f"## {proposal['page']}: {proposal['op']}, {TOLD_OUTCOMES[proposal['outcome']]}",
        f"Proposed by: {proposal['agent']}",
        f"{old}:\n{quote(proposal['sentence'])}",
    ]
    if proposal["new_text"]:
        parts.append(f"New text:\n{quote(proposal['new_text'])}")
    if proposal["outcome"] == "for_owner":
        parts.append(f"Problem:\n{quote(proposal['problem'])}")
    if proposal["crosses_sides"] or proposal["outcome"] == "for_owner":
        parts.append(describe_evidence(proposal))
    if proposal.get("write_problem"):
        parts.append(proposal["write_problem"])
    return "\n".join(parts)


def describe_fact(fact: dict[str, Any]) -> str:
    return "\n".join(
        [
            f"## {fact['page']}: a fact that no page seems to have, {TOLD_OUTCOMES['for_owner']}",
            f"Found out by: {fact['agent']}",
            f"Fact:\n{quote(fact['fact'])}",
            describe_evidence(fact),
            describe_answer_wanted(fact),
        ]
    )


def describe_answer_wanted(fact: dict[str, Any]) -> str:
    teller = f"note in {ANSWERS_OF_PINFO_MANAGER}" if fact["owner"] == DEFAULT_OWNER else "tell pinfo_manager in one line, which can wait"
    return f"If it is true and worth a place, put it there, short. Either way, {teller}: fact {fact['id']} taken, or not taken and why."


def describe_evidence(line: dict[str, Any]) -> str:
    return f"The evidence is left out; ask {line['agent']}" if line["crosses_sides"] else f"Evidence:\n{quote(line['evidence'])}"


def quote(text: str) -> str:
    """Each line with a mark, because a sentence of a page is often an instruction, which the owner must not take for one of the message."""
    return "\n".join(f"> {line}" for line in text.splitlines())


if __name__ == "__main__":
    refuse_direct_run()
