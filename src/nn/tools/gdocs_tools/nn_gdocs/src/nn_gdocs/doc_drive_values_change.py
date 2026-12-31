"""Set a doc's owner, its full review, the user's approval, or the agents that hear about the user's edits, in Drive's file properties.

Where the doc's header still has the old field (Owner, #last_full_review, #last_user_approval or Notified of user edits), it is changed too, so that
programs which read only the header stay right until all headers are shortened. A missing one is never added, and an agent to notify is added only in Drive.
The user sees an approval as #live or #aspirational in the header, so that tag is written before the approval in Drive. A write that is cut short is
finished by the same command again.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from nn_gdocs.build_insertion__common import build_insert_after_requests
from nn_gdocs.doc_and_folder_ids__common import doc_url, extract_doc_id
from nn_gdocs.doc_body_elements__common import TextRange, select_tab
from nn_gdocs.doc_drive_values import (
    FAST_REVIEW,
    FINGERPRINT_PATTERN,
    FULL_REVIEW,
    HEADER_TAG_RES,
    NOTIFIED_PREFIX,
    TIME_PATTERN,
    USER_APPROVAL,
    DatedValue,
    DriveValues,
    all_notified_agents,
    date_on_record,
    header_date,
    text_fingerprint,
)
from nn_gdocs.doc_header_edit import (
    OWNER_RE,
    HeaderEdit,
    HeaderEntryError,
    check_header_edits,
    doc_owner,
    first_tab_text,
    notified_agents,
    plan_header_value,
    plan_notified_removal,
    plan_status_tag,
)
from nn_gdocs.google_docs_client import GoogleDocsClient
from nn_gdocs.nn_agents_config import find_agent, is_same_agent
from nn_gdocs.nn_gdocs_errors import RevisionConflictError, WriteUnconfirmedError
from nn_gdocs.pages_with_file_as_home import page_list_warnings, why_text_stays

CHANGES_LOG = Path.home() / ".local" / "state" / "NN_logs" / "tools" / "gdocs_tools" / "doc_drive_values.jsonl"  # kept for good: Drive has no history
_TRIES = 3

FindHeaderEdits = Callable[[], list[HeaderEdit]]  # raises HeaderEntryError if the header can't be changed
# From a read of the doc and its values in Drive: the values as they should be, and what finds the edits of the header.
Plan = Callable[[dict[str, Any], DriveValues], tuple[DriveValues, FindHeaderEdits]]


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ")


def _checked_time(time: str) -> str:
    """The time as given, if it is a real one that isn't in the future."""
    if not re.fullmatch(TIME_PATTERN, time):
        raise ValueError(f"--time {time!r} isn't a UTC time such as 2026-12-24T15:36Z, or a day such as 2026-12-24")
    datetime.fromisoformat(time)
    if time > _now():
        raise ValueError(f"--time {time} is in the future; it must be in UTC")
    return time


def _later(old: DatedValue | None, new: DatedValue) -> DatedValue:
    """The later one. Of two with the same time, the new one, unless only the old one has a fingerprint."""
    is_old_kept = old and (old.time > new.time or (old.time == new.time and not new.fingerprint))
    return old if old and is_old_kept else new


def _plan_date(raw: dict[str, Any], name: str, time: str) -> list[HeaderEdit]:
    if header_date(raw, name) in (None, time):
        return []
    return [plan_header_value(raw, f"#last_{name.removeprefix('nn_').removeprefix('last_')}", HEADER_TAG_RES[name], time)]


def _unchanged(state: str, reason: str, found: dict[str, Any], values: DriveValues) -> dict[str, Any]:
    return {"output_state": state, "changed": False, **found, "header_changes": [], **values.as_JSON(), "reasons": [reason], "warnings": []}


def _after_conflict(command: str, new: DriveValues) -> str:
    """The reason when each try met a new version of the doc, and what to do next."""
    again = "Run the same command again"
    if command in ("doc_approval_record", "notified_agents_change"):  # the commands with --if_revision_id
        is_for_this_text = command == "doc_approval_record" and new.user_approval and new.user_approval.fingerprint
        only_if = ", but only if its text is still what the user approved" if is_for_this_text else ""
        again = f"Read the doc again. Then run the same command again with --if_revision_id and the revision_id of that read{only_if}"
    return f"the doc kept changing under the write, so nothing was written. {again}. If it fails the same way, someone may be editing the doc: try once more after some minutes."


def _how_to_finish(exc: RuntimeError, has_edits: bool, is_header_done: bool, approved_at: str | None, pinned_at: str | None) -> str:
    """The error for a write that failed: what is written, and how to finish.

    approved_at is the doc's version, if the command records an approval, and pinned_at if another command got --if_revision_id.
    """
    is_unclear = isinstance(exc, WriteUnconfirmedError)
    what = exc.what if isinstance(exc, WriteUnconfirmedError) else str(exc)
    again = "run the same command again once: it writes only what is still missing"
    if has_edits and not is_header_done:
        if not is_unclear:
            return f"Nothing was written: {what}"
        done = "The header may be changed, and Drive isn't"
        if approved_at:
            again = f"read the doc. If its text below the header is still what the user approved, {again}. Give it --if_revision_id with the revision_id of that read"
    else:
        done = f"{'The header is changed already. ' if is_header_done else ''}Drive {'may not have' if is_unclear else 'does not have'} the new value"
        if approved_at:
            again += f". Give it --if_revision_id {approved_at}, so that it covers no other text than now"
        elif is_header_done and pinned_at:
            again += f". Give it --if_revision_id {pinned_at}, the version after the change of the header"
    return f"{done}: {what}. To finish, {again}. If it fails the same way, tell tools_manager."


def build_header_requests(raw: dict[str, Any], edits: list[tuple[int, int, str]]) -> list[dict[str, Any]]:
    """The requests for these edits of the first tab. New text takes the font of the text that it replaces or stands behind."""
    tab = select_tab(raw)[1]
    requests: list[dict[str, Any]] = []
    for start, end, text in sorted(edits, reverse=True):  # the last first, so that each leaves the others' places as they are
        if text:  # ends_in_link: a link on the name in front doesn't spread to it
            place = TextRange(start_index=end, end_index=end, tab_id=tab, ends_in_link=True)
            requests += build_insert_after_requests(place, text, write_mode="EDIT")["requests"]
        if start < end:
            requests.append({"deleteContentRange": {"range": {"startIndex": start, "endIndex": end, **({"tabId": tab} if tab else {})}}})
    return requests


def _change(
    client: GoogleDocsClient,
    doc_id_or_url: str,
    plan: Plan,
    *,
    command: str,
    why: dict[str, str],
    if_revision_id: str | None = None,
    may_have_breaks: bool = False,
    dry_run: bool,
) -> dict[str, Any]:
    """Write what plan asks for, first in the header and then in Drive, and return the command's result."""
    doc_id = extract_doc_id(doc_id_or_url)
    for tries_left in reversed(range(1 if if_revision_id else _TRIES)):
        old = client.get_drive_values(doc_id)  # before the doc, so that an agent noted after the read of the doc isn't taken away
        raw = client.get_raw_doc(doc_id, include_comments=False)
        revision = raw.get("revisionId")

        found = {"dry_run": dry_run, "document_id": doc_id, "url": doc_url(doc_id), "revision_id": revision}
        if if_revision_id and revision != if_revision_id:
            return _unchanged("conflict", "the doc has changed since the read that --if_revision_id names", found, old)
        new, find_header_edits = plan(raw, old)
        header_is_left = why_text_stays(doc_id)
        warnings = page_list_warnings()
        try:
            edits = find_header_edits()
            check_header_edits(raw, edits, may_have_breaks=may_have_breaks)
        except HeaderEntryError as exc:
            if not header_is_left:
                return _unchanged("refused", str(exc), found, old)
            edits = []
            warnings.append(f"The header wasn't changed, and may differ from Drive now ({exc}): {header_is_left}")
        if header_is_left and edits:
            differs = "; ".join(f"{first_tab_text(raw, start, end)!r} would now be {text!r}" for start, end, text in edits)
            warnings.append(f"The header wasn't changed, and differs from Drive now ({differs}): {header_is_left}")
            edits = []
        before, after = old.as_properties(), new.as_properties()
        properties = {name: after.get(name) for name in before | after if after.get(name) != before.get(name)}
        header_changes = [{"old": first_tab_text(raw, start, end), "new": new_text} for start, end, new_text in edits]
        done = {
            "output_state": "ok",
            "changed": bool(edits or properties),
            **found,
            "header_changes": header_changes,
            **new.as_JSON(),
            "reasons": [],
            "warnings": warnings,
        }
        if dry_run or not done["changed"]:
            return done
        entry = {
            "command": command,
            "document_id": doc_id,
            "title": raw.get("title"),
            "old": old.as_JSON(),
            "new": new.as_JSON(),
            "header_changes": header_changes,
            **why,
        }
        is_header_done = False
        try:
            if edits:
                payload = {"requests": build_header_requests(raw, edits), "writeControl": {"writeMode": "EDIT", "requiredRevisionId": revision}}
                revision = client.batch_update(doc_id, payload).revision_id
                is_header_done = True
            if properties:
                client.set_drive_properties(doc_id, properties)
        except RevisionConflictError:
            if tries_left:
                continue
            return _unchanged("conflict", _after_conflict(command, new), {**found, "revision_id": None}, old)
        except RuntimeError as exc:
            is_unclear = isinstance(exc, WriteUnconfirmedError)
            _log({**entry, "outcome": "unconfirmed" if is_unclear else "failed"}, client.account)
            approved_at = revision if command == "doc_approval_record" else None
            raise RuntimeError(_how_to_finish(exc, bool(edits), is_header_done, approved_at, revision if if_revision_id else None)) from exc
        _log({**entry, "outcome": "done"}, client.account)
        return {**done, "revision_id": revision}
    raise AssertionError("the last try returns")


def _log(entry: dict[str, Any], account: str) -> None:
    """Add a line to the log. Its outcome says whether Drive has the new values: done, failed (it refused them) or unconfirmed (no clear answer)."""
    CHANGES_LOG.parent.mkdir(parents=True, exist_ok=True)
    who = {"time": datetime.now(UTC).isoformat(timespec="seconds"), "account": account, "agent": os.environ.get("NN_AGENT_NAME") or None}
    with CHANGES_LOG.open("a", encoding="utf-8") as log:
        log.write(json.dumps({**who, **entry}, ensure_ascii=False) + "\n")


def set_doc_owner(
    client: GoogleDocsClient, doc: str, *, owner: str = "", folder_owner: str = "", release: bool = False, dry_run: bool = False
) -> dict[str, Any]:
    """Set an owner on purpose, or the one that the doc's folder gives, which never replaces one set on purpose; release only ends "on purpose"."""
    agent = None if release else find_agent(owner or folder_owner)
    if not release and not agent:
        raise ValueError(f"{owner or folder_owner!r} isn't one of the agents in nn-agents.json, so it can't look after a doc")

    def plan(raw: dict[str, Any], old: DriveValues) -> tuple[DriveValues, FindHeaderEdits]:
        if release:
            return replace(old, owner_is_chosen=False), list
        if folder_owner and old.owner_is_chosen:
            return old, list
        in_header = doc_owner(raw)

        def find_header_edits() -> list[HeaderEdit]:
            return [plan_header_value(raw, "Owner", OWNER_RE, agent or "", first_name_only=True)] if in_header and in_header != agent else []

        return replace(old, owner=agent, owner_is_chosen=bool(owner)), find_header_edits

    return _change(client, doc, plan, command="doc_owner_set", why={}, dry_run=dry_run)


def record_full_review(client: GoogleDocsClient, doc: str, *, fingerprint: str | None, time: str | None = None, dry_run: bool = False) -> dict[str, Any]:
    """Record a full review of the text with this fingerprint, or only its time. A later review that is on record stays."""
    if fingerprint is not None and not re.fullmatch(FINGERPRINT_PATTERN, fingerprint):
        raise ValueError(f"--fingerprint {fingerprint!r} isn't one that check_cold_read gives")
    review = DatedValue(_checked_time(time) if time else _now(), fingerprint)

    def plan(raw: dict[str, Any], old: DriveValues) -> tuple[DriveValues, FindHeaderEdits]:
        kept = _later(date_on_record(raw, old.last_full_review, FULL_REVIEW), review)
        fast = _later(date_on_record(raw, None, FAST_REVIEW), kept)  # a full review includes a fast one
        return replace(old, last_full_review=kept), lambda: _plan_date(raw, FULL_REVIEW, kept.time) + _plan_date(raw, FAST_REVIEW, fast.time)

    return _change(client, doc, plan, command="doc_full_review_record", why={}, dry_run=dry_run)


def record_approval(
    client: GoogleDocsClient,
    doc: str,
    *,
    approved_by_user: str,
    said_in: str,
    tag: str | None,
    time: str | None = None,
    if_revision_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Record that the user approved the doc as it is now, or, with a time, that they approved it then; without a tag, take the approval away.

    approved_by_user and said_in, the user's words and where they stand, go to the log, so that citation_check can check them later.
    """
    if not approved_by_user.strip() or not said_in.strip():
        raise ValueError("--approved_by_user must quote the user's words, and --said_in must name the place where they stand; one of them is empty")
    given = _checked_time(time) if time else None

    def plan(raw: dict[str, Any], old: DriveValues) -> tuple[DriveValues, FindHeaderEdits]:
        if tag is None:
            return replace(old, user_approval=None), lambda: plan_status_tag(raw, tag) + _plan_date(raw, USER_APPROVAL, "pending")
        now = DatedValue(given) if given else DatedValue(_now(), text_fingerprint(raw, suggestions_accepted=False))
        kept = _later(date_on_record(raw, old.user_approval, USER_APPROVAL), now)

        def find_header_edits() -> list[HeaderEdit]:
            of_tag = [] if kept.time > now.time else plan_status_tag(raw, tag)  # the tag belongs to the later approval
            return of_tag + _plan_date(raw, USER_APPROVAL, kept.time)

        return replace(old, user_approval=kept), find_header_edits

    why = {"tag": tag or "", "approved_by_user": approved_by_user.strip(), "said_in": said_in.strip()}
    return _change(client, doc, plan, command="doc_approval_record", why=why, if_revision_id=if_revision_id, dry_run=dry_run)


def change_notified_agents(
    client: GoogleDocsClient,
    doc: str,
    *,
    add: str = "",
    remove: str = "",
    remove_all: bool = False,
    if_revision_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Add an agent to those that hear about the user's edits, or remove one or all. The doc's owner hears about them anyway, so it isn't added.

    With if_revision_id, it writes only if the doc hasn't changed since that read, and a removal is undone if the doc changes before it is done.
    notified_agents in the result is missing if the names aren't known.
    """
    agent = find_agent(add) if add else None
    if add and not agent:
        raise ValueError(f"{add!r} isn't one of the agents in nn-agents.json, so no message could reach it")
    names: list[str] | None = None
    times: dict[str, str] = {}
    staying: list[str] = []  # in the header of a doc whose header isn't changed

    def is_gone(name: str) -> bool:
        return remove_all or (bool(remove) and is_same_agent(name, remove))

    def plan(raw: dict[str, Any], old: DriveValues) -> tuple[DriveValues, FindHeaderEdits]:
        nonlocal names, times, staying
        names, times = all_notified_agents(raw, old), old.notified_agent_times
        staying = (notified_agents(raw) or []) if why_text_stays(str(raw.get("documentId"))) else []
        if agent:
            is_told = any(is_same_agent(agent, name) for name in [*names, old.owner or doc_owner(raw) or ""])
            return (old if is_told else replace(old, notified_agent_times={**old.notified_agent_times, agent: _now()})), list
        kept = {name: time for name, time in times.items() if not is_gone(name)}
        return replace(old, notified_agent_times=kept), lambda: plan_notified_removal(raw, remove=remove)

    done = _change(client, doc, plan, command="notified_agents_change", why={}, if_revision_id=if_revision_id, may_have_breaks=True, dry_run=dry_run)
    if names is None:
        return done
    if if_revision_id and not agent and done["changed"] and not dry_run:
        failure: Exception | None = None
        try:
            has_changed = client.get_raw_doc(done["document_id"], include_comments=False).get("revisionId") != done["revision_id"]
        except (RuntimeError, httpx.HTTPError) as exc:
            has_changed, failure = True, exc
        if has_changed:  # an agent that suggested something meanwhile may have relied on its name, which was there until now
            gone = {name: times.get(name) or _now() for name in names if is_gone(name) and (name in times or name not in staying)}
            entry = {"command": "notified_agents_change", "document_id": done["document_id"], "restored": gone}
            try:
                client.set_drive_properties(done["document_id"], {NOTIFIED_PREFIX + name: time for name, time in gone.items()})
            except RuntimeError as exc:
                _log({**entry, "outcome": "unconfirmed" if isinstance(exc, WriteUnconfirmedError) else "failed"}, client.account)
                raise RuntimeError(
                    f"Add these agents again, if they are missing, with nn-gdocs --account {client.account} notified_agents_change {done['document_id']} "
                    f"--add AGENT: {', '.join(gone)}. The doc may have changed during their removal, and they couldn't be put back ({exc})."
                ) from exc
            _log({**entry, "outcome": "done"}, client.account)
            if failure:
                why = f"{type(failure).__name__}: {' '.join(str(failure).split())}"
                raise RuntimeError(f"The names are in Drive again, because the doc couldn't be read after their removal ({why}). Try again later.") from failure
            restored = {"changed": bool(done["header_changes"]), "notified_agents": names, "notified_agent_times": {**times, **gone}, "revision_id": None}
            return {**done, **restored, "output_state": "conflict", "reasons": ["the doc changed during the removal, so the names are in Drive again"]}
    if done["output_state"] == "ok":
        names = [*(name for name in names if not is_gone(name) or name in staying), *([agent] if agent and done["changed"] else [])]
    return {**done, "notified_agents": names}


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
