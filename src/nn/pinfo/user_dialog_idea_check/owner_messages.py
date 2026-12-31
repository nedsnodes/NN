"""Decide who gets each report, and send each recipient those that are due in one message."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.named_agent_session_dialog import PACIFIC
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.nn_gdocs_run__common import Runner
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.page_owners__common import SIDES_STAY_APART, RecipientFinder, find_last_morning
from nn.pinfo.session_end_page_corrections.corrections__common import TEST_SYSTEMS_MANAGER, is_test_side
from nn.pinfo.session_end_page_corrections.daily import quote
from nn.pinfo.user_dialog_idea_check.dialog_ideas__common import TOOL_NAME, refuse_direct_run

MESSAGE_FILE = Path(__file__).with_name("user_dialog_idea_message__prompt.md")


def may_tell_of_tests(talking_agent: str, page: str) -> bool:
    """Whether what was found may hold what the code side must not see."""
    return is_test_side(talking_agent) or talking_agent == TEST_SYSTEMS_MANAGER or page.endswith("__test_plan")


def list_due_reports(lines: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """The reports that no message had yet: each contradiction, and each idea logged before the last 08:00."""
    told = {report_id for line in lines if line["kind"] == "message" for report_id in line["report_ids"]}
    last_time = find_last_morning(now)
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
        recipient = TEST_SYSTEMS_MANAGER if may_tell_of_tests(report["agent"], report["page"]) else recipients.find_owner(report["page"])
        if recipient:
            grouped.setdefault(recipient, []).append(report)
    return grouped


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
