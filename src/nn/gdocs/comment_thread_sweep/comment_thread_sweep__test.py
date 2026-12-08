from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from nn.gdocs.comment_thread_sweep import comment_thread_sweep as mod
from nn.gdocs.comment_thread_sweep.comment_thread_sweep import (
    SweepConfig,
    SweepError,
    evaluate_thread,
    format_wall_timestamp,
    load_sweep_config,
    sweep_comment_threads,
)

HUMAN_ID = "users/100000000000000000001"
CLAUDE_ID = "users/200000000000000000002"
AGY_ID = "users/300000000000000000003"
UNKNOWN_ID = "users/999999999999999999999"

PST_NOW = datetime(2026, 12, 8, 12, 0, tzinfo=ZoneInfo("America/Los_Angeles"))
PDT_NOW = datetime(2026, 7, 8, 12, 0, tzinfo=ZoneInfo("America/Los_Angeles"))


def make_config(folder_id: str = "FOLDER_NN") -> SweepConfig:
    return SweepConfig(
        folder_id=folder_id,
        human_user_ids=frozenset({HUMAN_ID}),
        agent_user_handles={CLAUDE_ID: "claude", AGY_ID: "agy"},
        skip_doc_ids=frozenset(),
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
    post_id: str = "doco.reply1",
    action: str = "NO_COMMENT_ACTION_CHANGE",
) -> dict[str, Any]:
    return {
        "postId": post_id,
        "content": content,
        "author": {"user": author_id, "displayName": "Someone"},
        "createTime": create_time,
        "updateTime": create_time,
        "commentAction": action,
    }


def make_comment(
    *,
    comment_id: str = "doco.c1",
    head_author: str = HUMAN_ID,
    head_content: str = "Please fix this wording.",
    head_time: str = "2026-12-01T10:00:00Z",
    status: str = "OPEN",
    quote: str = "quoted span",
    replies: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "commentId": comment_id,
        "status": status,
        "plainTextQuote": quote,
        "headPost": {
            "postId": comment_id,
            "content": head_content,
            "author": {"user": head_author, "displayName": "Author"},
            "createTime": head_time,
            "updateTime": head_time,
            "commentAction": "NO_COMMENT_ACTION_CHANGE",
        },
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


def test_happy_path_pst_and_pdt_audit_reply_and_named_accepted_suggestion() -> None:
    cfg = make_config()
    # 1. PST run, no suggestions named, 50h old -> eligible.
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

    # 2. PDT run with accepted suggest.abc123 (reply 72h ago, accepted 49h ago -> age 49h, real PDT TZ).
    c_sugg = make_comment(
        comment_id="doco.sugg",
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
        (make_comment(replies=[]), {}, set(), "no_replies"),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Done.", create_time="not-a-date")]),
            {},
            set(),
            "unparseable_reply_timestamp",
        ),
        (
            make_comment(
                replies=[
                    make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 72.0), post_id="p1"),
                    make_reply(
                        author_id=HUMAN_ID,
                        content="",
                        create_time=iso_hours_ago(PST_NOW, 60.0),
                        post_id="p2",
                        action="REOPEN",
                    ),
                ]
            ),
            {},
            set(),
            "last_reply_is_reopen",
        ),
        (
            make_comment(
                replies=[
                    make_reply(
                        author_id=CLAUDE_ID,
                        content="Done.",
                        create_time=iso_hours_ago(PST_NOW, 72.0),
                        action="RESOLVE",
                    )
                ]
            ),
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
        # "Suggested" stays out of scope even after 72h and even if suggestions were accepted.
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Suggested. Reorganized section.", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {},
            set(),
            "last_reply_not_done",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Question: keep or cut?", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {},
            set(),
            "last_reply_not_done",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Deferred: waiting on PR.", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {},
            set(),
            "last_reply_not_done",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="done. lowercase should fail closed", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {},
            set(),
            "last_reply_not_done",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Not done yet.", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {},
            set(),
            "last_reply_not_done",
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
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Done. #paranoia is a suggested row in NN Tags.", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {},
            set(),
            "unverifiable_suggestion_mention",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Done via suggest.notime.", create_time=iso_hours_ago(PST_NOW, 72.0))]),
            {"suggest.notime": make_suggestion_thread("suggest.notime", status="ACCEPTED", accept_time=None, head_update_time="")},
            set(),
            "unparseable_suggestion_accept_time:suggest.notime",
        ),
        (
            make_comment(replies=[make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 47.9))]),
            {},
            set(),
            "too_recent:47.9h<48h",
        ),
        # Done reply is 72h old, but named suggestion was only accepted 10h ago -> anchor_time is 10h ago -> too_recent!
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


def test_sweep_skips_manifesto_sorts_deterministically_caps_blast_radius_and_dry_run_makes_no_writes() -> None:
    folder_files = [
        {"id": "DOC_B", "name": "NN Zebra", "mimeType": "application/vnd.google-apps.document"},
        {"id": "DOC_MANIFESTO", "name": "What is NedsNodes (NN)", "mimeType": "application/vnd.google-apps.document"},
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
            assert args[1] != "DOC_MANIFESTO", "Must never read manifesto"
            return docs[args[1]]
        raise AssertionError(f"Unexpected write in dry-run: {args}")

    res = sweep_comment_threads(
        config=make_config(),
        run_gdocs=fake_runner,
        dry_run=True,
        max_close=2,
        now=PST_NOW,
    )
    assert res["output_state"] == "dry_run"
    assert res["counts"]["docs_scanned"] == 2
    assert res["counts"]["docs_skipped"] == 1
    assert res["counts"]["eligible_to_close"] == 3
    assert res["counts"]["capped"] == 1
    assert res["counts"]["closed"] == 0
    # Deterministic order: NN Alpha (a1 then a2), then NN Zebra (b1 deferred by cap=2).
    assert [c["comment_id"] for c in res["candidates"]] == ["doco.a1", "doco.a2"]
    assert [c["comment_id"] for c in res["capped_candidates"]] == ["doco.b1"]
    assert all(c[0] != "reply" for c in calls)


def test_apply_mode_rechecks_and_aborts_if_reply_lands_before_resolve() -> None:
    folder_files = [{"id": "DOC_A", "name": "NN Alpha", "mimeType": "application/vnd.google-apps.document"}]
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
        ],
        "suggestions": [],
        "suggestion_threads": [],
    }
    # On the re-check read for doco.raced, Ned just posted a new reply!
    raced_doc = {
        "title": "NN Alpha",
        "comments": [
            initial_doc["comments"][0],
            make_comment(
                comment_id="doco.raced",
                head_time="2026-12-02T00:00:00Z",
                replies=[
                    make_reply(author_id=CLAUDE_ID, content="Done.", create_time=iso_hours_ago(PST_NOW, 60.0), post_id="p_raced"),
                    make_reply(author_id=HUMAN_ID, content="Wait, keep this open!", create_time=iso_hours_ago(PST_NOW, 0.01), post_id="p_ned_new"),
                ],
            ),
        ],
        "suggestions": [],
        "suggestion_threads": [],
    }

    read_count = {"n": 0}
    reply_calls: list[list[str]] = []

    def fake_runner(args: list[str]) -> Any:
        if args[0] == "list-folder":
            return folder_files
        if args[0] == "read":
            read_count["n"] += 1
            # Read 1: initial scan; Read 2: re-check doco.safe; Read 3: re-check doco.raced (human replied!)
            return initial_doc if read_count["n"] <= 2 else raced_doc
        if args[0] == "reply":
            reply_calls.append(args)
            return {"status": "ok"}
        raise AssertionError(f"Unexpected call: {args}")

    res = sweep_comment_threads(
        config=make_config(),
        run_gdocs=fake_runner,
        dry_run=False,
        now=PST_NOW,
    )
    assert res["output_state"] == "applied"
    assert res["counts"]["closed"] == 1
    assert res["counts"]["aborted"] == 1
    assert [c["comment_id"] for c in res["closed"]] == ["doco.safe"]
    assert [a["comment_id"] for a in res["aborted"]] == ["doco.raced"]
    assert "changed_before_resolve" in res["aborted"][0]["skip_reasons"]
    assert "last_reply_is_human" in res["aborted"][0]["skip_reasons"]
    assert len(reply_calls) == 1
    assert reply_calls[0][:5] == ["reply", "DOC_A", "--comment-id", "doco.safe", "--resolve"]


def test_doc_outside_folder_and_bad_floor_or_cap_are_refused() -> None:
    def fake_runner(args: list[str]) -> Any:
        assert args[0] == "list-folder"
        return [{"id": "DOC_IN", "name": "Inside", "mimeType": "application/vnd.google-apps.document"}]

    with pytest.raises(SweepError, match="not Google Docs in folder"):
        sweep_comment_threads(config=make_config(), run_gdocs=fake_runner, doc_ids=["DOC_OUTSIDE"])
    with pytest.raises(SweepError, match="--min-age-hours"):
        sweep_comment_threads(config=make_config(), run_gdocs=fake_runner, min_age_hours=24.0)
    with pytest.raises(SweepError, match="--max-close"):
        sweep_comment_threads(config=make_config(), run_gdocs=fake_runner, max_close=0)


def test_load_sweep_config_validation_and_wall_timestamp_utc_fallback(tmp_path: Path) -> None:
    with pytest.raises(SweepError, match="Cannot read config"):
        load_sweep_config(tmp_path / "missing.json")

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{nope", encoding="utf-8")
    with pytest.raises(SweepError, match="not valid JSON"):
        load_sweep_config(bad_json)

    overlap = tmp_path / "overlap.json"
    overlap.write_text(
        json.dumps({"folder_id": "F", "human_user_ids": [HUMAN_ID], "agent_user_ids": {HUMAN_ID: "oops"}}),
        encoding="utf-8",
    )
    with pytest.raises(SweepError, match="both human_user_ids and agent_user_ids"):
        load_sweep_config(overlap)

    valid = tmp_path / "valid.json"
    valid.write_text(
        json.dumps({"folder_id": "F1", "human_user_ids": [HUMAN_ID], "agent_user_ids": {CLAUDE_ID: "claude"}}),
        encoding="utf-8",
    )
    loaded = load_sweep_config(valid)
    assert loaded.folder_id == "F1"
    assert "what is nedsnodes (nn)" in loaded.skip_doc_titles

    # Offset-only TZ falls back to UTC.
    offset_dt = datetime(2026, 12, 8, 12, 0, tzinfo=timezone(timedelta(hours=-8)))
    assert format_wall_timestamp(offset_dt) == "2026-12-08 20:00 UTC"


def test_cli_direct_inner_module_refuses_and_package_help_works(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    direct = subprocess.run(
        [sys.executable, "-m", "nn.gdocs.comment_thread_sweep.comment_thread_sweep"],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert direct.returncode == 2
    assert direct.stdout == ""
    assert direct.stderr == "Run the package instead: uv run python -m nn.gdocs.comment_thread_sweep\n"

    pkg = subprocess.run(
        [sys.executable, "-m", "nn.gdocs.comment_thread_sweep", "--help"],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert pkg.returncode == 0
    assert "uv run python -m nn.gdocs.comment_thread_sweep" in pkg.stdout

    # CLI returns exit 2 + JSON error on missing config.
    code = mod.run_comment_thread_sweep_cli(["--config", str(tmp_path / "none.json"), "--dry-run"])
    assert code == 2
    out = capsys.readouterr().out
    assert json.loads(out)["output_state"] == "error"
