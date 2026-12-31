"""Decide who gets each report, and send each recipient those that are due in one message."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.named_agent_session_dialog import PACIFIC
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.nn_gdocs_run__common import NnGdocsError, Runner
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.session_end_page_corrections.corrections__common import DEFAULT_OWNER, TEST_SYSTEMS_MANAGER, find_owner, is_test_side, read_page
from nn.pinfo.session_end_page_corrections.daily import quote
from nn.pinfo.user_dialog_idea_check.dialog_ideas__common import TOOL_NAME, refuse_direct_run

MESSAGE_FILE = Path(__file__).with_name("user_dialog_idea_message__prompt.md")
IDEAS_GO_OUT_AT_HOUR = 8  # Pacific time
SIDES_STAY_APART = (
    "Before you pass this on, take out what tells the code side about tests, or the test side about the code: you get it because it may hold such things."
)


@dataclass
class RecipientFinder:
    """Who gets what is for a page, with None if its owner can't be read now. It asks for each page's owner once in a run."""

    home: Path
    run: Runner
    agents: frozenset[str]
    warnings: list[str]
    _owners: dict[str, str | None] = field(default_factory=dict)

    def find(self, talking_agent: str, page: str) -> str | None:
        if may_tell_of_tests(talking_agent, page):
            return TEST_SYSTEMS_MANAGER
        if page not in self._owners:
            self._owners[page] = self._find_owner(page)
        return self._owners[page]

    def _find_owner(self, title: str) -> str | None:
        try:
            page = read_page(title, self.home, self.run)
        except NnGdocsError as error:
            self.warnings.append(f"the owner of {title} couldn't be read, so what is for it waits for the next run: {error}")
            return None
        if page is None or page.title != title:
            return DEFAULT_OWNER
        return TEST_SYSTEMS_MANAGER if is_test_side(page.owner) else find_owner(page, self.agents)


def may_tell_of_tests(talking_agent: str, page: str) -> bool:
    """Whether what was found may hold what the code side must not see."""
    return is_test_side(talking_agent) or talking_agent == TEST_SYSTEMS_MANAGER or page.endswith("__test_plan")


def list_due_reports(lines: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """The reports that no message had yet: each contradiction, and each idea logged before the last 08:00."""
    told = {report_id for line in lines if line["kind"] == "message" for report_id in line["report_ids"]}
    last_time = _find_last_idea_time(now)
    return [
        {**report, "agent": line["agent"], "from": line["from"]}
        for line in lines
        if line["kind"] == "stretch"
        for report in line["reports"]
        if report["id"] not in told and (report["kind"] == "contradiction" or datetime.fromisoformat(line["at"]) < last_time)
    ]


def group_by_recipient(reports: list[dict[str, Any]], recipients: RecipientFinder) -> dict[str, list[dict[str, Any]]]:
    """Without those whose page's owner can't be read now."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for report in reports:
        if recipient := recipients.find(report["agent"], report["page"]):
            grouped.setdefault(recipient, []).append(report)
    return grouped


def _find_last_idea_time(now: datetime) -> datetime:
    local = now.astimezone(PACIFIC)
    today = local.replace(hour=IDEAS_GO_OUT_AT_HOUR, minute=0, second=0, microsecond=0)
    return today if today <= local else today - timedelta(days=1)


def send_reports(recipient: str, reports: list[dict[str, Any]], run: Runner) -> str | None:
    """Why it failed, or None if the message is on its way."""
    described = [describe_report(report) + (f"\n{SIDES_STAY_APART}" if recipient == TEST_SYSTEMS_MANAGER else "") for report in reports]
    text = read_prompt_file(MESSAGE_FILE, count=len(reports), reports="\n\n".join(described))
    return run_send_named_agent_message(TOOL_NAME, recipient, text, run, can_wait=True).problem


def describe_report(report: dict[str, Any]) -> str:
    is_idea = report["kind"] == "idea"
    time = datetime.fromisoformat(report["from"]).astimezone(PACIFIC)
    speaker = "The user" if report["quote_speaker"] == "user" else f"{report['agent']}, not the user,"
    old = report["delete_or_change"] if is_idea else report["page_quote"]
    parts = [
        f"## {report['page']}: {'an idea that no page held' if is_idea else 'the page says otherwise'}",
        f"{'Idea' if is_idea else 'What was settled'}:\n{quote(report['idea' if is_idea else 'talk'])}",
        f"{speaker} said, in the talk of the user with {report['agent']} that began {time:%Y-%m-%d %H:%M %Z}:\n{quote(report['user_quote'])}",
        f"Sentence for the page:\n{quote(report['sentence'])}",
    ]
    if old:
        parts.append(f"{'It replaces' if is_idea else 'The page says'}:\n{quote(old)}")
    if report["private"]:
        parts.append("Private: it must stay out of the public repo, so put it only on a page that no export takes to Git.")
    return "\n".join(parts)


if __name__ == "__main__":
    refuse_direct_run()
