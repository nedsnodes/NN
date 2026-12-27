"""Tests for comment_thread_sweep_resolve: every refusal, and that only a ready thread is resolved."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar, Self

import pytest

from nn_gdocs import comment_thread_sweep_resolve as mod
from nn_gdocs.google_docs_client import WriteResult
from nn_gdocs.human_edits_watch import IgnoredAccounts

NOW = datetime.now(UTC)
AGENT, USER = {"displayName": "Agent Beta"}, {"displayName": "Human Reviewer"}


def _reply(post_id: str, author: dict[str, Any], content: str, hours_ago: float, **extra: Any) -> dict[str, Any]:
    return {"postId": post_id, "author": author, "content": content, "createTime": (NOW - timedelta(hours=hours_ago)).isoformat(), **extra}


def _raw(*replies: dict[str, Any], status: str = "OPEN") -> dict[str, Any]:
    return {"revisionId": "rev-1", "comments": [{"commentId": "c1", "status": status, "headPost": {"author": USER}, "replies": list(replies)}]}


READY = _reply("p1", AGENT, "Done: fixed.", 49)


@pytest.mark.parametrize(
    ("raw", "why"),
    [
        (_raw(READY), None),
        (_raw(_reply("p1", AGENT, "Suggested: suggest.a", 49)), None),
        ({"comments": []}, "isn't in the doc"),
        (_raw(READY, status="RESOLVED"), "isn't open"),
        (_raw(), "isn't the one the sweep judged"),
        (_raw(READY, _reply("p2", USER, "Not yet", 1)), "isn't the one the sweep judged"),
        (_raw(_reply("p2", USER, "Not yet", 1), READY), "isn't the one the sweep judged"),
        (_raw(_reply("p1", USER, "Done", 49)), "isn't by an agent"),
        (_raw(_reply("p1", {}, "Done", 49)), "isn't by an agent"),
        (_raw(_reply("p1", AGENT, "Question: which?", 49)), "doesn't start with Done"),
        (_raw(_reply("p1", AGENT, "Donequest", 49)), "doesn't start with Done"),
        (_raw(_reply("p1", AGENT, "Done", 47)), "less than 48 hours"),
        (_raw(_reply("p1", AGENT, "Done", 49, deleted=True)), "deleted"),
        (_raw(_reply("p1", AGENT, "Done", 49, commentAction="REOPEN")), "reopened"),
        (_raw({**READY, "createTime": "soon"}), "no readable time"),
        (_raw({**READY, "createTime": "2026-12-01T00:00:00"}), "no readable time"),
    ],
)
def test_only_a_ready_thread_may_be_resolved(raw: dict[str, Any], why: str | None) -> None:
    is_agent = IgnoredAccounts(display_names=frozenset({"agent beta"})).matches
    refusal = mod.sweep_resolve_refusal(raw, "c1", "p1", is_agent=is_agent, now=NOW)
    assert refusal is None if why is None else why in str(refusal)


class _Client:
    raw: ClassVar[dict[str, Any]] = {}
    writes: ClassVar[list[dict[str, Any]]] = []

    def __init__(self, account: str | None = None) -> None:
        assert account == "claude"

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        pass

    def get_raw_doc(self, _doc: str, *, include_comments: bool) -> dict[str, Any]:
        assert include_comments
        return self.raw

    def batch_update(self, doc: str, payload: dict[str, Any]) -> WriteResult:
        self.writes.append(payload)
        return WriteResult(document_id=doc, url="u", write_mode="COMMENT")


def test_command_resolves_refuses_and_reports_errors(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    argv = ["D", "--account", "claude", "--comment_id", "c1", "--last_reply_post_id", "p1", "--text"]
    audit = f"{mod.AUDIT_REPLY_PREFIX} (now)"
    monkeypatch.setattr(mod, "GoogleDocsClient", _Client)
    monkeypatch.setattr(mod, "agent_account_matcher", lambda: IgnoredAccounts(display_names=frozenset({"agent beta"})))
    monkeypatch.setattr(_Client, "writes", [])

    monkeypatch.setattr(_Client, "raw", _raw(READY))
    assert mod.run_comment_thread_sweep_resolve([*argv, audit]) == 0
    assert json.loads(capsys.readouterr().out)["output_state"] == "ok"
    (write,) = _Client.writes
    assert write["requests"] == [{"addCommentReply": {"post": {"content": audit, "commentAction": "RESOLVE"}, "commentId": "c1"}}]

    monkeypatch.setattr(_Client, "raw", _raw(status="RESOLVED"))
    assert mod.run_comment_thread_sweep_resolve([*argv, audit]) == 1
    refused = capsys.readouterr()
    assert json.loads(refused.out)["output_state"] == "refused" and refused.err.startswith("comment_thread_sweep_resolve: Refusing")

    with pytest.raises(SystemExit) as usage:
        mod.run_comment_thread_sweep_resolve([*argv, "Done"])
    assert usage.value.code == 2

    def fail() -> IgnoredAccounts:
        raise ValueError("bad config")

    monkeypatch.setattr(mod, "agent_account_matcher", fail)
    capsys.readouterr()
    assert mod.run_comment_thread_sweep_resolve([*argv, audit]) == 2
    failed = capsys.readouterr()
    assert json.loads(failed.out) == {"output_state": "error", "reasons": ["bad config"]} and failed.err == "comment_thread_sweep_resolve: bad config\n"
    assert len(_Client.writes) == 1
