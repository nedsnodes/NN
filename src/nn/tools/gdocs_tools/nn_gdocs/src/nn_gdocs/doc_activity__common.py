"""Find when a doc last changed, and when a person last changed it or wrote a comment, from its history and its threads."""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:
    from nn_gdocs.google_docs_client import GoogleDocsClient
    from nn_gdocs.ignored_accounts__common import IgnoredAccounts


def list_thread_posts(
    client: GoogleDocsClient, doc_id: str, suggestion_threads: list[dict[str, Any]], *, only_written: bool = False
) -> list[tuple[dict[str, Any] | None, str]]:
    """The author and the time of every comment, reply and suggestion of a doc, in settled threads too. An edited one is there twice.

    Google also lists a resolve, a reopen, an accept or a reject as a reply. ``only_written`` leaves out those that came without words.
    """
    threads = [(comment, comment, "createdTime", "modifiedTime") for comment in client.list_comments_since(doc_id)]
    threads += [(thread, thread["headPost"], "createTime", "updateTime") for thread in suggestion_threads]  # Drive's comments leave these out
    posts: list[tuple[dict[str, Any] | None, str]] = []
    for thread, first, created, edited in threads:
        replies = [(reply, time) for reply in thread.get("replies") or [] for time in (reply[created], reply.get(edited)) if time]
        posts.append((first.get("author"), first[created]))
        # Each reply also moves the first post's time to its own, so only a later time is an edit of the first post.
        if (time := first.get(edited)) and all(datetime.fromisoformat(time) > datetime.fromisoformat(other) for _, other in replies):
            posts.append((first.get("author"), time))
        posts += [(reply.get("author"), time) for reply, time in replies if not only_written or str(reply.get("content") or "").strip()]
    return posts


def _last_time(times: list[str]) -> str | None:
    return max(map(datetime.fromisoformat, times)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if times else None


def read_doc_activity(
    client: GoogleDocsClient, doc_id: str, suggestion_threads: list[dict[str, Any]], find_agents: Callable[[], IgnoredAccounts]
) -> tuple[dict[str, str | None], list[str]]:
    """When the doc's text last changed, when a person last changed it, and when a person last wrote in a thread; and why a time isn't known.

    A time is None if there is none or Google doesn't say. Drive can put a person's edit and an agent's into one version and name only the agent.
    """
    reasons: list[str] = []

    def ask(question: Callable[[], Any], what: str) -> Any:
        try:
            return question()
        except (RuntimeError, ValueError, OSError, httpx.HTTPError) as exc:
            reasons.append(f"{what} couldn't be read ({type(exc).__name__}: {' '.join(str(exc).split())})")
            return None

    versions = ask(lambda: client.list_revisions(doc_id), "the doc's history") or []
    posts = ask(lambda: list_thread_posts(client, doc_id, suggestion_threads, only_written=True), "the doc's comments") or []
    changes = [(version.get("lastModifyingUser"), version["modifiedTime"]) for version in versions]
    agents = ask(find_agents, "the list of our agent accounts") if changes or posts else None

    def last_of_people(done: list[tuple[dict[str, Any] | None, str]]) -> str | None:
        return _last_time([time for author, time in done if author and not agents.matches(author)]) if agents else None

    activity = {
        "text_changed_at": _last_time([time for _, time in changes]),
        "user_changed_at": last_of_people(changes),
        "user_commented_at": last_of_people(posts),
    }
    return activity, reasons


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs check_cold_read --help\n")
    sys.exit(2)
