from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from nn.PIA.prose_info.comment_thread_sweep import comment_thread_sweep as mod
from nn.PIA.prose_info.comment_thread_sweep.comment_thread_sweep import (
    SweepConfig,
    SweepError,
    SweepNotFoundError,
    evaluate_thread,
    format_wall_timestamp,
    load_sweep_config,
    make_gdocs_runner,
    resolve_nn_gdocs_bin,
    resolve_now,
    sweep_comment_threads,
)

HUMAN_ID = "users/100000000000000000001"
CLAUDE_ID = "users/200000000000000000002"
AGY_ID = "users/300000000000000000003"
UNKNOWN_ID = "users/999999999999999999999"
MANIFESTO_ID = "DOC_MANIFESTO_ID"

PST_NOW = datetime(2026, 12, 8, 12, 0, tzinfo=ZoneInfo("America/Los_Angeles"))
PDT_NOW = datetime(2026, 7, 8, 12, 0, tzinfo=ZoneInfo("America/Los_Angeles"))

# Sanitized fixture matching the exact Google Docs API v1 / Drive payload returned by `nn-gdocs read`
# (real field names verified against live `nn-gdocs read`: commentId, anchorId, headPost.author.user,
# headPost.createTime/updateTime, commentAction, suggestionId, suggestionAction, status, plainTextQuote).
REAL_READ_FIXTURE: dict[str, Any] = {
    "document_id": "DOC_FIXTURE_1",
    "title": "Sample Doc",
    "comments": [
        {
            "commentId": "doco.fixture_eligible",
            "anchorId": "kix.abc123",
            "headPost": {
                "postId": "doco.fixture_eligible",
                "content": "Rename Purpose to Summary.",
                "contentHtml": "Rename Purpose to Summary.",
                "author": {"displayName": "Human Reviewer", "user": HUMAN_ID},
                "createTime": "2026-12-05T18:00:00.000Z",
                # Google Docs updates headPost.updateTime to match the latest reply's createTime!
                "updateTime": "2026-12-05T19:00:00.000Z",
                "commentAction": "NO_COMMENT_ACTION_CHANGE",
            },
            "replies": [
                {
                    "postId": "doco.fixture_reply_1",
                    "content": "Done: accepted suggest.r68ob6ioj93d.",
                    "contentHtml": "Done: accepted suggest.r68ob6ioj93d.",
                    "author": {"displayName": "Agent One", "user": CLAUDE_ID},
                    "createTime": "2026-12-05T19:00:00.000Z",
                    "updateTime": "2026-12-05T19:00:00.000Z",
                    "commentAction": "NO_COMMENT_ACTION_CHANGE",
                }
            ],
            "status": "OPEN",
            "plainTextQuote": "Purpose",
        }
    ],
    "suggestions": [],
    "suggestion_threads": [
        {
            "suggestionId": "suggest.r68ob6ioj93d",
            "headPost": {
                "postId": "doco.shead1",
                "author": {"displayName": "Agent One", "user": CLAUDE_ID},
                "createTime": "2026-12-05T18:30:00.000Z",
                "updateTime": "2026-12-06T00:00:00.000Z",
                "suggestionAction": "NO_SUGGESTION_ACTION_CHANGE",
            },
            "replies": [
                {
                    "postId": "doco.sacc1",
                    "author": {"displayName": "Human Reviewer", "user": HUMAN_ID},
                    "createTime": "2026-12-06T00:00:00.000Z",
                    "updateTime": "2026-12-06T00:00:00.000Z",
                    "suggestionAction": "ACCEPT",
                }
            ],
            "status": "ACCEPTED",
            "summaryText": 'Replace: "Purpose" with "Summary"',
        }
    ],
}


def make_config(folder_id: str = "FOLDER_NN") -> SweepConfig:
    return SweepConfig(
        folder_id=folder_id,
        manifesto_doc_id=MANIFESTO_ID,
        human_user_ids=frozenset({HUMAN_ID}),
        agent_user_handles={CLAUDE_ID: "claude", AGY_ID: "agy"},
        skip_doc_ids=frozenset({MANIFESTO_ID}),
        skip_doc_titles=frozenset({"what is nedsnodes (nn)"}),
    )


def iso_hours_ago(now: datetime, hours: float) -> str:
    dt = (now - timedelta(hours=hours)).astimezone(UTC)
    return dt.isoformat().replace("+00:00", "Z")


def make_reply(
    *,
    author_id: str,
    content: str = "",
    create_time: str,
    update_time: str | None = None,
    post_id: str = "doco.reply1",
    action: str = "NO_COMMENT_ACTION_CHANGE",
    deleted: bool = False,
) -> dict[str, Any]:
    reply: dict[str, Any] = {
        "postId": post_id,
        "content": content,
        "author": {"user": author_id, "displayName": "Someone"},
        "createTime": create_time,
        "updateTime": update_time or create_time,
        "commentAction": action,
    }
    if deleted:
        reply["deleted"] = True
    return reply


def make_comment(
    *,
    comment_id: str = "doco.c1",
    head_author: str = HUMAN_ID,
    head_content: str = "Please fix this wording.",
    head_time: str = "2026-12-01T10:00:00Z",
    head_update_time: str | None = None,
    head_deleted: bool = False,
    status: str = "OPEN",
    quote: str = "quoted span",
    replies: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    head_post: dict[str, Any] = {
        "postId": comment_id,
        "content": head_content,
        "author": {"user": head_author, "displayName": "Author"},
        "createTime": head_time,
        "updateTime": head_update_time or head_time,
        "commentAction": "NO_COMMENT_ACTION_CHANGE",
    }
    if head_deleted:
        head_post["deleted"] = True
    return {
        "commentId": comment_id,
        "status": status,
        "plainTextQuote": quote,
        "headPost": head_post,
        "replies": [] if replies is None else replies,
    }


def make_suggestion_thread(
    sid: str,
    *,
    status: str = "ACCEPTED",
    accept_time: str | None = None,
    head_update_time: str | None = None,
) -> dict[str, Any]:
    replies = []
    if accept_time is not None:
        replies.append(
            {
                "postId": f"doco.acc.{sid}",
                "author": {"user": HUMAN_ID},
                "createTime": accept_time,
                "suggestionAction": "ACCEPT",
            }
        )
    return {
        "suggestionId": sid,
        "status": status,
        "headPost": {
            "postId": f"doco.head.{sid}",
            "author": {"user": CLAUDE_ID},
            "createTime": "2026-12-01T10:00:00Z",
            "updateTime": head_update_time or accept_time or "",
        },
        "replies": replies,
    }


def test_real_read_fixture_evaluates_eligible_with_google_docs_schema() -> None:
    def fake_runner(args: list[str]) -> Any:
        if args[0] == "list-folder":
            return {
                "output_state": "ok",
                "folder_id": "FOLDER_NN",
                "files": [{"id": "DOC_FIXTURE_1", "name": "Sample Doc", "mimeType": "application/vnd.google-apps.document"}],
            }
        if args[0] == "read":
            return REAL_READ_FIXTURE
        raise AssertionError(f"Unexpected call: {args}")

    res = sweep_comment_threads(config=make_config(), run_gdocs=fake_runner, dry_run=True, now=PST_NOW)
    assert res["output_state"] == "swept"
    assert res["dry_run"] is True
    assert res["changed"] is False
    assert res["counts"]["eligible_to_close"] == 1
    cand = res["candidates"][0]
    assert cand["comment_id"] == "doco.fixture_eligible"
    assert cand["named_suggestions"] == ["suggest.r68ob6ioj93d"]
    assert cand["age_hours"] == 68.0
    assert "all named suggestions accepted (suggest.r68ob6ioj93d)" in cand["audit_reply"]


def test_happy_path_pst_and_pdt_audit_reply_and_named_accepted_suggestion() -> None:
    cfg = make_config()
    c_plain = make_comment(
        comment_id="doco.plain",
        replies=[make_reply(author_id=CLAUDE_ID, content="Done. Fixed directly.", create_time=iso_hours_ago(PST_NOW, 50.0))],
    )
    kind, rec = evaluate_thread(
        doc_id="DOC_1",
        doc_title="NN Glossary",
        comment=c_plain,
        suggestion_threads_by_id={},
        pending_inline_suggestion_ids=set(),
        config=cfg,
        now=PST_NOW,
    )
    assert kind == "eligible"
    assert rec["last_agent_author"] == "claude"
    assert rec["named_suggestions"] == []
    assert rec["age_hours"] == 50.0
    assert "Auto-resolved by comment-thread-sweep (2026-12-08 12:00 PST):" in rec["audit_reply"]
    assert "last agent reply (claude, 2026-12-06 10:00 PST) starts with Done, no suggestions named" in rec["audit_reply"]
    assert "50.0h elapsed (>= 48h)." in rec["audit_reply"]

    # PDT run with accepted suggest.abc123 (reply 72h ago, accepted 49h ago -> age 49h, real PDT TZ).
    c_sugg = make_comment(
        comment_id="doco.sugg",
        head_time="2026-07-01T10:00:00Z",
        replies=[
            make_reply(
                author_id=AGY_ID,
                content="Done: accepted suggest.abc123 covers this.",
                create_time=iso_hours_ago(PDT_NOW, 72.0),
            )
        ],
    )
    sthread = make_suggestion_thread("suggest.abc123", status="ACCEPTED", accept_time=iso_hours_ago(PDT_NOW, 49.0))
    kind2, rec2 = evaluate_thread(
        doc_id="DOC_1",
        doc_title="NN Glossary",
        comment=c_sugg,
        suggestion_threads_by_id={"suggest.abc123": sthread},
        pending_inline_suggestion_ids=set(),
        config=cfg,
        now=PDT_NOW,
    )
    assert kind2 == "eligible"
    assert rec2["named_suggestions"] == ["suggest.abc123"]
    assert rec2["age_hours"] == 49.0
    assert "2026-07-08 12:00 PDT" in rec2["audit_reply"]
    assert "all named suggestions accepted (suggest.abc123)" in rec2["audit_reply"]


def test_suggested_reply_naming_an_accepted_suggestion_is_eligible() -> None:
    comment = make_comment(
        comment_id="doco.suggested",
        replies=[
            make_reply(
                author_id=CLAUDE_ID,
                content="Suggested: suggest.acc2 rewrites this paragraph.",
                create_time=iso_hours_ago(PST_NOW, 72.0),
            )
        ],
    )
    sthread = make_suggestion_thread("suggest.acc2", status="ACCEPTED", accept_time=iso_hours_ago(PST_NOW, 50.0))
    kind, rec = evaluate_thread(
        doc_id="DOC_1",
        doc_title="NN Glossary",
        comment=comment,
        suggestion_threads_by_id={"suggest.acc2": sthread},
        pending_inline_suggestion_ids=set(),
        config=make_config(),
        now=PST_NOW,
    )
    assert kind == "eligible", rec
    assert rec["named_suggestions"] == ["suggest.acc2"]
    assert rec["age_hours"] == 50.0
    assert "starts with Suggested, all named suggestions accepted (suggest.acc2)" in rec["audit_reply"]


def test_resolved_and_agent_authored_threads_are_ignored() -> None:
    cfg = make_config()
    resolved = make_comment(status="RESOLVED")
    agent_started = make_comment(
        head_author=AGY_ID,
        replies=[make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 60.0))],
    )
    for c in (resolved, agent_started):
        kind, _ = evaluate_thread(
            doc_id="DOC_1",
            doc_title="NN Glossary",
            comment=c,
            suggestion_threads_by_id={},
            pending_inline_suggestion_ids=set(),
            config=cfg,
            now=PST_NOW,
        )
        assert kind == "ignore"


@pytest.mark.parametrize(
    ("comment", "sthreads", "pending_inline", "expected_reason"),
    [
        (make_comment(head_author=UNKNOWN_ID), {}, set(), "unknown_head_author"),
        (make_comment(comment_id=""), {}, set(), "missing_comment_id"),
        (make_comment(head_deleted=True), {}, set(), "head_post_deleted"),
        (make_comment(replies=[]), {}, set(), "no_replies"),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Done.", create_time="not-a-date")]),
            {},
            set(),
            "unparseable_reply_timestamp",
        ),
        # Finding 4: unknown or empty author on an EARLIER reply fails closed even when last reply is valid Done!
        (
            make_comment(
                replies=[
                    make_reply(author_id=UNKNOWN_ID, content="Mystery comment", create_time=iso_hours_ago(PST_NOW, 72.0), post_id="p1"),
                    make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 60.0), post_id="p2"),
                ]
            ),
            {},
            set(),
            "reply_unknown_author",
        ),
        (
            make_comment(
                replies=[
                    make_reply(author_id="", content="Empty author", create_time=iso_hours_ago(PST_NOW, 72.0), post_id="p1"),
                    make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 60.0), post_id="p2"),
                ]
            ),
            {},
            set(),
            "reply_unknown_author",
        ),
        # Finding 5: deleted Done reply, head edited after Done, or human reply edited after Done.
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 72.0), deleted=True)]),
            {},
            set(),
            "last_reply_deleted",
        ),
        (
            make_comment(
                head_update_time=iso_hours_ago(PST_NOW, 50.0),
                replies=[make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 60.0))],
            ),
            {},
            set(),
            "head_edited_after_done",
        ),
        (
            make_comment(
                replies=[
                    make_reply(
                        author_id=HUMAN_ID,
                        content="Clarified requirement.",
                        create_time=iso_hours_ago(PST_NOW, 70.0),
                        update_time=iso_hours_ago(PST_NOW, 50.0),
                        post_id="p1",
                    ),
                    make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 60.0), post_id="p2"),
                ]
            ),
            {},
            set(),
            "human_reply_edited_after_done",
        ),
        (
            make_comment(
                replies=[
                    make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 72.0), post_id="p1"),
                    make_reply(author_id=HUMAN_ID, content="", create_time=iso_hours_ago(PST_NOW, 60.0), post_id="p2", action="REOPEN"),
                ]
            ),
            {},
            set(),
            "last_reply_is_reopen",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 72.0), action="RESOLVE")]),
            {},
            set(),
            "last_reply_action:RESOLVE",
        ),
        (
            make_comment(
                replies=[
                    make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 72.0), post_id="p1"),
                    make_reply(author_id=HUMAN_ID, content="Actually one more tweak.", create_time=iso_hours_ago(PST_NOW, 60.0), post_id="p2"),
                ]
            ),
            {},
            set(),
            "last_reply_is_human",
        ),
        (
            make_comment(replies=[make_reply(author_id=UNKNOWN_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {},
            set(),
            "last_reply_unknown_author",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Suggested. Reorganized section.", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {},
            set(),
            "suggested_reply_names_no_suggestion",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Suggested: suggest.open1.", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {"suggest.open1": make_suggestion_thread("suggest.open1", status="OPEN", accept_time=None)},
            set(),
            "named_suggestion_not_accepted:suggest.open1:OPEN",
        ),
        (
            make_comment(
                replies=[
                    make_reply(author_id=CLAUDE_ID, content="Suggested: suggest.acc1, plus another suggestion below.", create_time=iso_hours_ago(PST_NOW, 72.0))
                ]
            ),
            {"suggest.acc1": make_suggestion_thread("suggest.acc1", status="ACCEPTED", accept_time=iso_hours_ago(PST_NOW, 60.0))},
            set(),
            "unverifiable_suggestion_mention",
        ),
        (
            make_comment(
                replies=[
                    make_reply(author_id=CLAUDE_ID, content="Suggested. Left an edit on para 2.", create_time=iso_hours_ago(PST_NOW, 80.0)),
                    make_reply(author_id=CLAUDE_ID, content="Done. Fixed typo.", create_time=iso_hours_ago(PST_NOW, 72.0)),
                ]
            ),
            {},
            set(),
            "unverifiable_suggestion_mention",
        ),
        (
            make_comment(
                replies=[make_reply(author_id=CLAUDE_ID, content="suggested: suggest.acc1. lowercase fails closed", create_time=iso_hours_ago(PST_NOW, 72.0))]
            ),
            {"suggest.acc1": make_suggestion_thread("suggest.acc1", status="ACCEPTED", accept_time=iso_hours_ago(PST_NOW, 60.0))},
            set(),
            "last_reply_not_done_or_suggested",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Question: keep or cut?", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {},
            set(),
            "last_reply_not_done_or_suggested",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Deferred: waiting on PR.", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {},
            set(),
            "last_reply_not_done_or_suggested",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="done. lowercase fails closed", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {},
            set(),
            "last_reply_not_done_or_suggested",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Not done yet.", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {},
            set(),
            "last_reply_not_done_or_suggested",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Done via suggest.inline1.", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {"suggest.inline1": make_suggestion_thread("suggest.inline1", status="ACCEPTED", accept_time=iso_hours_ago(PST_NOW, 60.0))},
            {"suggest.inline1"},
            "named_suggestion_still_pending_inline:suggest.inline1",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Done via suggest.missing1.", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {},
            set(),
            "named_suggestion_not_found:suggest.missing1",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Done via suggest.open1.", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {"suggest.open1": make_suggestion_thread("suggest.open1", status="OPEN")},
            set(),
            "named_suggestion_not_accepted:suggest.open1:OPEN",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Done via suggest.rej1.", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {"suggest.rej1": make_suggestion_thread("suggest.rej1", status="REJECTED")},
            set(),
            "named_suggestion_not_accepted:suggest.rej1:REJECTED",
        ),
        # Finding 1 (blocking): prose suggestion mention AFTER removing named suggest.x MUST still fail closed!
        (
            make_comment(
                replies=[
                    make_reply(
                        author_id=CLAUDE_ID,
                        content="Done: suggest.x accepted; I also left a suggestion on para 3.",
                        create_time=iso_hours_ago(PST_NOW, 72.0),
                    )
                ]
            ),
            {"suggest.x": make_suggestion_thread("suggest.x", status="ACCEPTED", accept_time=iso_hours_ago(PST_NOW, 60.0))},
            set(),
            "unverifiable_suggestion_mention",
        ),
        (
            make_comment(
                replies=[make_reply(author_id=CLAUDE_ID, content="Done. #paranoia is a suggested row in NN Tags.", create_time=iso_hours_ago(PST_NOW, 72.0))]
            ),
            {},
            set(),
            "unverifiable_suggestion_mention",
        ),
        # Finding 2 (blocking): ACCEPTED suggestion with no ACCEPT reply MUST fail closed with unknown_accept_time (never fall back to headPost.updateTime!).
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Done via suggest.noacc.", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {
                "suggest.noacc": make_suggestion_thread(
                    "suggest.noacc",
                    status="ACCEPTED",
                    accept_time=None,
                    head_update_time=iso_hours_ago(PST_NOW, 70.0),
                )
            },
            set(),
            "unknown_accept_time:suggest.noacc",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 47.9))]),
            {},
            set(),
            "too_recent:47.9h<48h",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Done via suggest.recentacc.", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {"suggest.recentacc": make_suggestion_thread("suggest.recentacc", status="ACCEPTED", accept_time=iso_hours_ago(PST_NOW, 10.0))},
            set(),
            "too_recent:10.0h<48h",
        ),
    ],
)
def test_every_skip_reason_fails_closed(
    comment: dict[str, Any],
    sthreads: dict[str, dict[str, Any]],
    pending_inline: set[str],
    expected_reason: str,
) -> None:
    kind, rec = evaluate_thread(
        doc_id="DOC_1",
        doc_title="NN Glossary",
        comment=comment,
        suggestion_threads_by_id=sthreads,
        pending_inline_suggestion_ids=pending_inline,
        config=make_config(),
        now=PST_NOW,
    )
    assert kind == "skipped"
    assert expected_reason in rec["skip_reasons"], rec["skip_reasons"]


def test_sweep_skips_manifesto_by_id_even_if_renamed_and_caps_deterministically() -> None:
    folder_files = [
        {"id": "DOC_B", "name": "NN Zebra", "mimeType": "application/vnd.google-apps.document"},
        {"id": MANIFESTO_ID, "name": "Renamed Manifesto", "mimeType": "application/vnd.google-apps.document"},
        {"id": "DOC_SHEET", "name": "Budget", "mimeType": "application/vnd.google-apps.spreadsheet"},
        {"id": "DOC_A", "name": "NN Alpha", "mimeType": "application/vnd.google-apps.document"},
    ]
    docs = {
        "DOC_A": {
            "title": "NN Alpha",
            "comments": [
                make_comment(
                    comment_id="doco.a2",
                    head_time="2026-12-02T00:00:00Z",
                    replies=[make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 55.0))],
                ),
                make_comment(
                    comment_id="doco.a1",
                    head_time="2026-12-01T00:00:00Z",
                    replies=[make_reply(author_id=AGY_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 60.0))],
                ),
            ],
            "suggestions": [],
            "suggestion_threads": [],
        },
        "DOC_B": {
            "title": "NN Zebra",
            "comments": [
                make_comment(
                    comment_id="doco.b1",
                    head_time="2026-12-01T00:00:00Z",
                    replies=[make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 50.0))],
                )
            ],
            "suggestions": [],
            "suggestion_threads": [],
        },
    }
    calls: list[list[str]] = []

    def fake_runner(args: list[str]) -> Any:
        calls.append(args)
        if args[0] == "list-folder":
            return folder_files
        if args[0] == "read":
            assert args[1] != MANIFESTO_ID, "Must never read manifesto by ID"
            return docs[args[1]]
        raise AssertionError(f"Unexpected write in dry-run: {args}")

    res = sweep_comment_threads(config=make_config(), run_gdocs=fake_runner, dry_run=True, max_close=2, now=PST_NOW)
    assert res["output_state"] == "swept"
    assert res["dry_run"] is True
    assert res["changed"] is False
    assert res["counts"]["docs_scanned"] == 2
    assert res["counts"]["docs_skipped"] == 1
    assert res["counts"]["eligible_to_close"] == 3
    assert res["counts"]["capped"] == 1
    assert [c["comment_id"] for c in res["candidates"]] == ["doco.a1", "doco.a2"]
    assert [c["comment_id"] for c in res["capped_candidates"]] == ["doco.b1"]
    assert all(c[0] not in ("reply", mod._RESOLVE_COMMAND) for c in calls)

    # --doc filter inside folder scans only the requested doc.
    filtered = sweep_comment_threads(config=make_config(), run_gdocs=fake_runner, dry_run=True, doc_ids=["DOC_B"], now=PST_NOW)
    assert filtered["counts"]["docs_scanned"] == 1
    assert [c["comment_id"] for c in filtered["candidates"]] == ["doco.b1"]


def test_apply_mode_rechecks_aborts_on_race_missing_resolved_and_records_errors() -> None:
    folder_files = [
        {"id": "DOC_A", "name": "NN Alpha", "mimeType": "application/vnd.google-apps.document"},
        {"id": "DOC_BAD_READ", "name": "NN Broken", "mimeType": "application/vnd.google-apps.document"},
    ]
    initial_doc = {
        "title": "NN Alpha",
        "comments": [
            make_comment(
                comment_id="doco.safe",
                head_time="2026-12-01T00:00:00Z",
                replies=[make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 60.0), post_id="p_safe")],
            ),
            make_comment(
                comment_id="doco.raced",
                head_time="2026-12-02T00:00:00Z",
                replies=[make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 60.0), post_id="p_raced")],
            ),
            make_comment(
                comment_id="doco.vanished",
                head_time="2026-12-03T00:00:00Z",
                replies=[make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 60.0), post_id="p_van")],
            ),
            make_comment(
                comment_id="doco.reply_fail",
                head_time="2026-12-04T00:00:00Z",
                replies=[make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 60.0), post_id="p_fail")],
            ),
            make_comment(
                comment_id="doco.recheck_err",
                head_time="2026-12-05T00:00:00Z",
                replies=[make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 60.0), post_id="p_rerr")],
            ),
        ],
        "suggestions": [],
        "suggestion_threads": [],
    }
    raced_doc = {
        "title": "NN Alpha",
        "comments": [
            initial_doc["comments"][0],
            make_comment(
                comment_id="doco.raced",
                head_time="2026-12-02T00:00:00Z",
                replies=[
                    make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 60.0), post_id="p_raced"),
                    make_reply(author_id=HUMAN_ID, content="Wait!", create_time=iso_hours_ago(PST_NOW, 0.01), post_id="p_user"),
                ],
            ),
            # doco.vanished is missing here!
            initial_doc["comments"][3],
            initial_doc["comments"][4],
        ],
        "suggestions": [],
        "suggestion_threads": [],
    }

    doc_a_reads = {"n": 0}
    reply_calls: list[list[str]] = []

    def fake_runner(args: list[str]) -> Any:
        if args[0] == "list-folder":
            return folder_files
        if args[0] == "read":
            if args[1] == "DOC_BAD_READ":
                raise SweepError("scan read 503")
            doc_a_reads["n"] += 1
            if doc_a_reads["n"] in (1, 2, 5):  # initial scan, doco.safe recheck, doco.reply_fail recheck
                return initial_doc
            if doc_a_reads["n"] in (3, 4):  # doco.raced & doco.vanished rechecks
                return raced_doc
            raise SweepError("recheck read 503")
        if args[0] == mod._RESOLVE_COMMAND:
            assert args[4] == "--last_reply_post_id" and args[5]
            reply_calls.append(args)
            if "doco.reply_fail" in args:
                raise SweepError("reply API 500")
            return {"status": "ok"}
        raise AssertionError(f"Unexpected call: {args}")

    res = sweep_comment_threads(config=make_config(), run_gdocs=fake_runner, dry_run=False, now=PST_NOW)
    assert res["output_state"] == "error"
    assert res["dry_run"] is False
    assert res["changed"] is True
    assert res["counts"]["closed"] == 1
    assert res["counts"]["aborted"] == 2
    assert res["counts"]["errors"] == 3  # scan read, reply fail, recheck read
    assert [c["comment_id"] for c in res["closed"]] == ["doco.safe"]
    aborted_by_id = {a["comment_id"]: a["skip_reasons"] for a in res["aborted"]}
    assert "changed_before_resolve" in aborted_by_id["doco.raced"]
    assert "last_reply_is_human" in aborted_by_id["doco.raced"]
    assert aborted_by_id["doco.vanished"] == ["changed_before_resolve:comment_missing"]
    assert len(reply_calls) == 2


def test_doc_outside_folder_and_bad_floor_or_cap_are_refused() -> None:
    def fake_runner(args: list[str]) -> Any:
        assert args[0] == "list-folder"
        return [{"id": "DOC_IN", "name": "Inside", "mimeType": "application/vnd.google-apps.document"}]

    with pytest.raises(SweepNotFoundError, match="not found as Google Docs in folder"):
        sweep_comment_threads(config=make_config(), run_gdocs=fake_runner, doc_ids=["DOC_OUTSIDE"])
    with pytest.raises(SweepError, match="--min-age-hours"):
        sweep_comment_threads(config=make_config(), run_gdocs=fake_runner, min_age_hours=24.0)
    with pytest.raises(SweepError, match="--max-close"):
        sweep_comment_threads(config=make_config(), run_gdocs=fake_runner, max_close=0)


def test_load_sweep_config_validation_strict_manifesto_and_dict_agents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER", raising=False)
    with pytest.raises(SweepError, match="Cannot read config"):
        load_sweep_config(tmp_path / "missing.json")

    non_utf8 = tmp_path / "non_utf8.json"
    non_utf8.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(SweepError, match="Cannot read config"):
        load_sweep_config(non_utf8)

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{nope", encoding="utf-8")
    with pytest.raises(SweepError, match="not valid JSON"):
        load_sweep_config(bad_json)

    not_obj = tmp_path / "arr.json"
    not_obj.write_text("[]", encoding="utf-8")
    with pytest.raises(SweepError, match="must contain a JSON object"):
        load_sweep_config(not_obj)

    no_folder = tmp_path / "no_folder.json"
    no_folder.write_text(
        json.dumps({"manifesto_doc_id": MANIFESTO_ID, "human_user_ids": [HUMAN_ID], "agent_user_ids": {CLAUDE_ID: "claude"}}), encoding="utf-8"
    )
    with pytest.raises(SweepError, match="No Drive folder_id"):
        load_sweep_config(no_folder)

    # Finding 8: missing manifesto_doc_id fails closed!
    no_manifesto = tmp_path / "no_manifesto.json"
    no_manifesto.write_text(json.dumps({"folder_id": "F1", "human_user_ids": [HUMAN_ID], "agent_user_ids": {CLAUDE_ID: "claude"}}), encoding="utf-8")
    with pytest.raises(SweepError, match="manifesto_doc_id"):
        load_sweep_config(no_manifesto)

    # Finding 9: list form of agent_user_ids is refused; dict mapping user ID -> handle is required!
    list_agents = tmp_path / "list_agents.json"
    list_agents.write_text(
        json.dumps({"folder_id": "F1", "manifesto_doc_id": MANIFESTO_ID, "human_user_ids": [HUMAN_ID], "agent_user_ids": [CLAUDE_ID]}), encoding="utf-8"
    )
    with pytest.raises(SweepError, match="must be a non-empty object"):
        load_sweep_config(list_agents)

    overlap = tmp_path / "overlap.json"
    overlap.write_text(
        json.dumps({"folder_id": "F", "manifesto_doc_id": MANIFESTO_ID, "human_user_ids": [HUMAN_ID], "agent_user_ids": {HUMAN_ID: "oops"}}),
        encoding="utf-8",
    )
    with pytest.raises(SweepError, match="both human_user_ids and agent_user_ids"):
        load_sweep_config(overlap)

    valid = tmp_path / "valid.json"
    valid.write_text(
        json.dumps({"folder_id": "F1", "manifesto_doc_id": MANIFESTO_ID, "human_user_ids": [HUMAN_ID], "agent_user_ids": {CLAUDE_ID: "claude"}}),
        encoding="utf-8",
    )
    loaded = load_sweep_config(valid)
    assert loaded.folder_id == "F1"
    assert MANIFESTO_ID in loaded.skip_doc_ids
    assert "what is nedsnodes (nn)" in loaded.skip_doc_titles

    offset_dt = datetime(2026, 12, 8, 12, 0, tzinfo=timezone(timedelta(hours=-8)))
    assert format_wall_timestamp(offset_dt) == "2026-12-08 20:00 UTC"

    # TZ resolution honors explicit --tz and TZ env.
    la_dt = resolve_now(now=datetime(2026, 12, 8, 20, 0, tzinfo=UTC), tz_name="America/Los_Angeles")
    assert format_wall_timestamp(la_dt) == "2026-12-08 12:00 PST"
    with pytest.raises(SweepError, match="Invalid timezone"):
        resolve_now(tz_name="Not/A_Real_Zone")


def test_resolve_nn_gdocs_bin_and_make_gdocs_runner_error_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert resolve_nn_gdocs_bin("/custom/nn-gdocs") == "/custom/nn-gdocs"
    monkeypatch.setenv("NN_GDOCS_BIN", "/env/nn-gdocs")
    assert resolve_nn_gdocs_bin() == "/env/nn-gdocs"
    monkeypatch.delenv("NN_GDOCS_BIN", raising=False)
    monkeypatch.setattr(mod.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(mod.shutil, "which", lambda _name: None)
    with pytest.raises(SweepError, match="Could not find nn-gdocs"):
        resolve_nn_gdocs_bin()

    # Subprocess runner: success, OSError (non-executable/missing), timeout (reply vs read), non-zero exit, bad JSON.
    def fake_run_ok(cmd: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
        assert cmd == ["/bin/nn-gdocs", "--account", "agy", "list-folder", "F1"]
        return subprocess.CompletedProcess(cmd, 0, stdout='[{"id": "D1"}]', stderr="")

    monkeypatch.setattr(mod.subprocess, "run", fake_run_ok)
    assert make_gdocs_runner("/bin/nn-gdocs", account="agy")(["list-folder", "F1"]) == [{"id": "D1"}]

    def fake_run_resolve(cmd: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
        assert cmd == ["/venv/bin/python", "-m", "nn_gdocs.comment_thread_sweep_resolve", "D1", "--comment_id", "c1", "--account", "claude"]
        return subprocess.CompletedProcess(cmd, 0, stdout="{}", stderr="")

    monkeypatch.setattr(mod.subprocess, "run", fake_run_resolve)
    assert make_gdocs_runner("/venv/bin/nn-gdocs", account="claude")([mod._RESOLVE_COMMAND, "D1", "--comment_id", "c1"]) == {}
    with monkeypatch.context() as on_path:  # a bare name is looked up on PATH
        on_path.setattr(mod.shutil, "which", lambda _name: "/venv/bin/nn-gdocs")
        assert make_gdocs_runner("nn-gdocs", account="claude")([mod._RESOLVE_COMMAND, "D1", "--comment_id", "c1"]) == {}

    def fake_run_oserr(_cmd: list[str], **_kw: Any) -> Any:
        raise PermissionError("not executable")

    monkeypatch.setattr(mod.subprocess, "run", fake_run_oserr)
    with pytest.raises(SweepError, match="Failed to run nn-gdocs"):
        make_gdocs_runner("/bin/nn-gdocs")(["list-folder", "F1"])

    def fake_run_timeout(_cmd: list[str], **_kw: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd=["nn-gdocs"], timeout=60.0)

    monkeypatch.setattr(mod.subprocess, "run", fake_run_timeout)
    with pytest.raises(SweepError, match="may have already applied"):
        make_gdocs_runner("/bin/nn-gdocs")([mod._RESOLVE_COMMAND, "DOC_1", "--comment_id", "c1", "--last_reply_post_id", "p1", "--text", "ok"])
    with pytest.raises(SweepError, match="timed out"):
        make_gdocs_runner("/bin/nn-gdocs")(["read", "DOC_1"])

    monkeypatch.setattr(
        mod.subprocess,
        "run",
        lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="Error: boom\n"),
    )
    with pytest.raises(SweepError, match="boom"):
        make_gdocs_runner("/bin/nn-gdocs")(["read", "DOC_1"])

    monkeypatch.setattr(
        mod.subprocess,
        "run",
        lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, stdout="not-json", stderr=""),
    )
    with pytest.raises(SweepError, match="invalid JSON"):
        make_gdocs_runner("/bin/nn-gdocs")(["read", "DOC_1"])


def test_cli_dry_run_default_exit_codes_and_top_level_catch_preserves_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg_path = tmp_path / "sweep.json"
    cfg_path.write_text(
        json.dumps(
            {
                "folder_id": "F1",
                "manifesto_doc_id": MANIFESTO_ID,
                "human_user_ids": [HUMAN_ID],
                "agent_user_ids": {CLAUDE_ID: "claude"},
            }
        ),
        encoding="utf-8",
    )

    # 1. Default mode (no --apply) is dry-run -> exit 0, dry_run=true, changed=false.
    monkeypatch.setattr(mod, "resolve_nn_gdocs_bin", lambda _b=None: "/fake/nn-gdocs")
    monkeypatch.setattr(
        mod,
        "make_gdocs_runner",
        lambda _b, account=None: lambda args: [] if args[0] == "list-folder" else {},
    )
    code_default = mod.run_comment_thread_sweep_cli(["--config", str(cfg_path)])
    assert code_default == 0
    out_default = json.loads(capsys.readouterr().out)
    assert out_default["output_state"] == "swept"
    assert out_default["dry_run"] is True
    assert out_default["changed"] is False

    # 2. --doc not found in folder -> exit 1, output_state="not_found".
    code_nf = mod.run_comment_thread_sweep_cli(["--config", str(cfg_path), "--doc", "MISSING_DOC"])
    assert code_nf == 1
    captured_nf = capsys.readouterr()
    assert json.loads(captured_nf.out)["output_state"] == "not_found"
    assert captured_nf.err.startswith("comment_thread_sweep: ")

    # 3. Top-level catch on unexpected mid-run crash preserves already-closed threads, prints error JSON, exits 2!
    def crashing_sweep(**kwargs: Any) -> dict[str, Any]:
        kwargs["closed_out"].append({"doc_id": "DOC_1", "comment_id": "doco.already_closed"})
        raise RuntimeError("unexpected boom mid-run")

    monkeypatch.setattr(mod, "sweep_comment_threads", crashing_sweep)
    code_crash = mod.run_comment_thread_sweep_cli(["--config", str(cfg_path), "--apply"])
    assert code_crash == 2
    captured_crash = capsys.readouterr()
    crash_json = json.loads(captured_crash.out)
    assert crash_json["output_state"] == "error"
    assert crash_json["changed"] is True
    assert crash_json["closed"] == [{"doc_id": "DOC_1", "comment_id": "doco.already_closed"}]
    assert "unexpected boom mid-run" in crash_json["reasons"][0]
    assert captured_crash.err.startswith("comment_thread_sweep: unexpected boom mid-run")

    # 4. Usage error (--dry-run + --apply) exits 2 with empty stdout.
    with pytest.raises(SystemExit) as exc_info:
        mod.run_comment_thread_sweep_cli(["--dry-run", "--apply"])
    assert exc_info.value.code == 2
    assert capsys.readouterr().out == ""


def test_cli_direct_inner_module_refuses_and_package_help_works(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    direct = subprocess.run(
        [sys.executable, "-m", "nn.PIA.prose_info.comment_thread_sweep.comment_thread_sweep"],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert direct.returncode == 2
    assert direct.stdout == ""
    assert direct.stderr == "comment_thread_sweep: Run the package instead: uv run python -m nn.PIA.prose_info.comment_thread_sweep\n"

    pkg = subprocess.run(
        [sys.executable, "-m", "nn.PIA.prose_info.comment_thread_sweep", "--help"],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert pkg.returncode == 0
    assert "uv run python -m nn.PIA.prose_info.comment_thread_sweep" in pkg.stdout

    # Missing config -> exit 2 + JSON error + prefixed stderr.
    code = mod.run_comment_thread_sweep_cli(["--config", str(tmp_path / "none.json")])
    assert code == 2
    captured = capsys.readouterr()
    assert json.loads(captured.out)["output_state"] == "error"
    assert captured.err.startswith("comment_thread_sweep: ")
