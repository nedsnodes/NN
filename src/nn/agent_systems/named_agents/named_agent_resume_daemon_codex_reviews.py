"""The resume daemon's codex harness: a scratchpad entry addressed to codex that names a PR runs codex's review of it.

codex has no session on ned-box to wake. With the config's top-level "codex_review": true, each new entry addressed
to codex queues a review of the PRs it names (at most CODEX_REVIEW_MAX_PRS_PER_ENTRY): "PR 151", "PR #151",
"nn-gdocs PR 12", "nedsnodes/NN#151" or a github.com/nedsnodes/NN/pull/151 link. The repository comes only from
CODEX_REVIEW_REPOS (nedsnodes/NN unless the entry says nn-gdocs). The daemon runs one review at a time through the
merge gate's launcher (sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate codex-review N --repo R), in a
background process it checks once a tick, so a review of a few minutes never holds up a wake.

Each outcome is posted to the entry's sender as CODEX_REVIEW_SENDER, which wakes a parked sender like any entry but
never queues a review. head_moved, error, a timeout or output that isn't the tool's JSON is retried, up to
CODEX_REVIEW_MAX_ATTEMPTS runs; then the sender and nn-leader are told. Every other answer is final. A rerun is safe:
pull_request_codex_review stops at a head nn-codex already reviewed. At most CODEX_REVIEW_MAX_PER_DAY reviews start in
24 hours; past that a request is dropped, and its sender and nn-leader are told.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import tempfile
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import IO, Any, Protocol

from nn.agent_systems.named_agents.named_agent_scratchpad_entries import NAMED_AGENT_RESUME_DAEMON_SENDER, ScratchpadEntry, split_scratchpad_entries

CODEX_REVIEW_RECIPIENT = "codex"
CODEX_REVIEW_SENDER = "codex-review"
CODEX_REVIEW_REPOS = {"nn": "nedsnodes/NN", "nn-gdocs": "nedsnodes/nn-gdocs"}
CODEX_REVIEW_MAX_PRS_PER_ENTRY = 3
CODEX_REVIEW_MAX_PER_DAY = 20
CODEX_REVIEW_MAX_ATTEMPTS = 3
CODEX_REVIEW_RETRY_S = 300.0
# Above the launcher's own 3600 s limit for codex-review (the tool gives codex 1800 s), so a slow review is never stopped
# and started twice: stopping it here leaves the tool running behind the launcher.
CODEX_REVIEW_TIMEOUT_S = 3900.0
CODEX_REVIEW_STOP_WAIT_S = 30.0
CODEX_REVIEW_MAX_RECIPIENTS_PER_POST = 3  # nn-gdocs entry-post refuses more without --all-must-act
CODEX_REVIEW_FINAL_STATES = frozenset({"approve", "request_changes", "already_reviewed", "not_open", "too_large"})
_ONE_DAY_S = 86400.0

# "nedsnodes/NN#151" or ".../nedsnodes/NN/pull/151" first, then "PR 151", "PR #151", "NN PR 151", "nn-gdocs PR 12".
_FULL_PR_PATTERN = re.compile(r"\bnedsnodes/(NN|nn-gdocs)(?:#|/pull/)(\d{1,6})\b", re.IGNORECASE)
_SHORT_PR_PATTERN = re.compile(r"(?:\b(NN|nn-gdocs)\s+)?\bPR\s*#?(\d{1,6})\b", re.IGNORECASE)


def build_codex_review_command(repo: str, number: int) -> list[str]:
    return ["sudo", "-n", "-u", "nn-merge-gate", "/usr/local/bin/nn-merge-gate", "codex-review", str(number), "--repo", repo]


@dataclass
class CodexReviewRequest:
    repo: str
    number: int
    requester: str
    header: str
    attempts: int = 0
    retry_at: float = 0.0
    also_notify: list[str] = field(default_factory=list)  # later senders who asked for the same PR


def load_codex_review_requests(raw: Any) -> list[CodexReviewRequest]:
    """The persisted queue, checked field by field; raises TypeError or ValueError on any other shape."""
    if not isinstance(raw, list):
        raise TypeError("codex_reviews must be a list")
    requests = []
    for item in raw:
        if not isinstance(item, dict) or set(item) != {"repo", "number", "requester", "header", "attempts", "retry_at", "also_notify"}:
            raise ValueError(f"codex_reviews item {item!r} has the wrong keys")
        ok = (
            item["repo"] in CODEX_REVIEW_REPOS.values()
            and all(isinstance(item[key], str) and item[key] for key in ("requester", "header"))
            and all(isinstance(item[key], int) and not isinstance(item[key], bool) for key in ("number", "attempts"))
            and item["number"] > 0
            and item["attempts"] >= 0
            and isinstance(item["also_notify"], list)
            and all(isinstance(name, str) and name for name in item["also_notify"])
            and isinstance(item["retry_at"], (int, float))
            and not isinstance(item["retry_at"], bool)
            and math.isfinite(item["retry_at"])
        )
        if not ok:
            raise ValueError(f"codex_reviews item {item!r} has a bad value")
        requests.append(CodexReviewRequest(**{**item, "retry_at": float(item["retry_at"]), "also_notify": list(item["also_notify"])}))
    return requests


def dump_codex_review_requests(requests: list[CodexReviewRequest]) -> list[dict[str, Any]]:
    return [asdict(request) for request in requests]


def find_codex_review_pull_requests(entry: ScratchpadEntry) -> list[tuple[str, int]]:
    """(repo, number) for each PR the entry names, in order, without repeats, at most CODEX_REVIEW_MAX_PRS_PER_ENTRY."""
    body = entry.text.replace(entry.header, " " * len(entry.header), 1)  # the header itself names no PR
    found = [(match.start(), CODEX_REVIEW_REPOS[match.group(1).lower()], int(match.group(2))) for match in _FULL_PR_PATTERN.finditer(body)]
    masked = _FULL_PR_PATTERN.sub(lambda match: " " * len(match.group(0)), body)  # so the short form can't count them again
    found += [(match.start(), CODEX_REVIEW_REPOS[(match.group(1) or "nn").lower()], int(match.group(2))) for match in _SHORT_PR_PATTERN.finditer(masked)]
    ordered: list[tuple[str, int]] = []
    for _, repo, number in sorted(found):
        if number > 0 and (repo, number) not in ordered:
            ordered.append((repo, number))
    return ordered[:CODEX_REVIEW_MAX_PRS_PER_ENTRY]


def find_fresh_scratchpad_entries(text: str, seen_header_counts: Counter[str]) -> list[ScratchpadEntry]:
    """The entries past seen_header_counts, counted the same way as the daemon counts headers."""
    running: Counter[str] = Counter()
    fresh = []
    for entry in split_scratchpad_entries(text):
        running[entry.header] += 1
        if running[entry.header] > seen_header_counts[entry.header]:
            fresh.append(entry)
    return fresh


class CodexReviewProcess(Protocol):
    def poll(self) -> int | None: ...
    def terminate(self) -> None: ...
    def kill(self) -> None: ...
    def wait(self, timeout: float | None = None) -> int: ...


# (command, stdout file, stderr file) -> a started process
CodexReviewSpawner = Callable[[list[str], IO[str], IO[str]], CodexReviewProcess]


def spawn_codex_review(command: list[str], stdout: IO[str], stderr: IO[str]) -> CodexReviewProcess:
    return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, text=True)


def stop_codex_review_process(process: CodexReviewProcess) -> None:
    """SIGTERM first, which sudo relays to the launcher it runs as nn-merge-gate (a SIGKILL would stop sudo alone);
    SIGKILL sudo if it hasn't exited after CODEX_REVIEW_STOP_WAIT_S. The review the launcher started may still finish
    and post. Never raises."""
    try:
        process.terminate()
        process.wait(timeout=CODEX_REVIEW_STOP_WAIT_S)
    except (OSError, subprocess.TimeoutExpired):
        try:
            process.kill()
            process.wait(timeout=5)  # reap it, so no zombie is left
        except (OSError, subprocess.TimeoutExpired):
            pass


@dataclass
class _RunningCodexReview:
    request: CodexReviewRequest
    process: CodexReviewProcess
    stdout: IO[str]
    stderr: IO[str]
    started_at: float


class CodexReviews:
    """The queue of codex reviews and the one review running. The daemon owns the persisted lists; this object
    changes them in place and calls save() whenever they change."""

    def __init__(
        self,
        *,
        queue: list[CodexReviewRequest],
        start_timestamps: list[float],
        post: Callable[[str, str], None],
        alert: Callable[[str, str], None],
        emit: Callable[[dict[str, Any]], None],
        save: Callable[[], None],
        dry_run: bool = False,
        spawn: CodexReviewSpawner = spawn_codex_review,
    ) -> None:
        self.queue = queue
        self.start_timestamps = start_timestamps
        self._post, self._alert, self._emit, self._save = post, alert, emit, save
        self._dry_run = dry_run
        self._spawn = spawn
        self._running: _RunningCodexReview | None = None
        self._cap_alerted = False

    def queue_from_entries(self, entries: list[ScratchpadEntry]) -> None:
        """Queue a review of each PR named by a new entry addressed to codex."""
        changed = False
        for entry in entries:
            sender = entry.sender.lower()
            if CODEX_REVIEW_RECIPIENT not in entry.recipients or sender in (CODEX_REVIEW_RECIPIENT, CODEX_REVIEW_SENDER, NAMED_AGENT_RESUME_DAEMON_SENDER):
                continue
            if sender.endswith("-park"):
                continue
            pull_requests = find_codex_review_pull_requests(entry)
            if not pull_requests:
                self._emit({"kind": "codex_review_skipped", "output_state": "ok", "trigger_header": entry.header, "reasons": ["the entry names no PR"]})
                continue
            for repo, number in pull_requests:
                queued = next((request for request in self.queue if (request.repo, request.number) == (repo, number)), None)
                if queued is not None:
                    if sender != queued.requester and sender not in queued.also_notify:
                        queued.also_notify.append(sender)
                        changed = True
                    continue
                self.queue.append(CodexReviewRequest(repo=repo, number=number, requester=sender, header=entry.header))
                changed = True
                self._emit(
                    {
                        "kind": "codex_review_queued",
                        "output_state": "ok",
                        "repo": repo,
                        "number": number,
                        "requester": sender,
                        "trigger_header": entry.header,
                        "dry_run": self._dry_run,
                        "planned_actions": [" ".join(build_codex_review_command(repo, number))] if self._dry_run else [],
                    }
                )
        if changed and not self._dry_run:
            self._save()

    def tick(self, now: float) -> None:
        """Finish the running review if it's done, then start the next one that's due."""
        if self._dry_run:
            return
        if self._running is not None and not self._finish_running(now):
            return
        due = next((request for request in self.queue if request.retry_at <= now), None)
        if due is None:
            return
        self.start_timestamps[:] = [ts for ts in self.start_timestamps if now - ts < _ONE_DAY_S]
        if len(self.start_timestamps) >= CODEX_REVIEW_MAX_PER_DAY:
            self.queue.remove(due)
            self._save()
            reason = f"the daemon has started {CODEX_REVIEW_MAX_PER_DAY} codex reviews in 24 hours, its cap, so it dropped this request"
            self._report(due, "dropped", reason)
            if not self._cap_alerted:
                self._cap_alerted = True
                self._alert(
                    "Resume daemon codex review cap",
                    f"{reason} ({due.repo} PR {due.number} for {due.requester}). Later requests are dropped too until the window clears.",
                )
            return
        self._cap_alerted = False
        stdout = tempfile.TemporaryFile("w+", encoding="utf-8")  # noqa: SIM115 - closed when the review ends or stops
        stderr = tempfile.TemporaryFile("w+", encoding="utf-8")  # noqa: SIM115 - closed when the review ends or stops
        command = build_codex_review_command(due.repo, due.number)
        due.attempts += 1
        self.start_timestamps.append(now)
        self._save()
        try:
            process = self._spawn(command, stdout, stderr)
        except OSError as exc:
            stdout.close()
            stderr.close()
            self._retry_or_give_up(due, now, f"couldn't start {' '.join(command)}: {exc}")
            return
        self._running = _RunningCodexReview(due, process, stdout, stderr, now)
        self._emit({"kind": "codex_review_started", "output_state": "ok", "repo": due.repo, "number": due.number, "attempt": due.attempts, "command": command})

    def _finish_running(self, now: float) -> bool:
        """Handle the running review if it ended or timed out; return whether none is running now."""
        running = self._running
        assert running is not None
        exit_code = running.process.poll()
        if exit_code is None and now - running.started_at < CODEX_REVIEW_TIMEOUT_S:
            return False
        self._running = None
        try:
            if exit_code is None:
                stop_codex_review_process(running.process)
                self._retry_or_give_up(running.request, now, f"the review ran past {CODEX_REVIEW_TIMEOUT_S:g}s and was stopped")
                return True
            running.stdout.seek(0)
            running.stderr.seek(0)
            output, errors = running.stdout.read(), running.stderr.read()
        finally:
            running.stdout.close()
            running.stderr.close()
        try:
            result = json.loads(output)
        except ValueError:
            result = None
        state = result.get("output_state") if isinstance(result, dict) else None
        if state not in CODEX_REVIEW_FINAL_STATES:
            reasons = result.get("reasons") if isinstance(result, dict) else None
            detail = " ".join(str(reason) for reason in reasons) if isinstance(reasons, list) and reasons else " ".join(errors.split())[-300:] or "no output"
            self._retry_or_give_up(running.request, now, f"codex-review exited {exit_code} with output_state {state or 'missing'}: {detail}")
            return True
        self.queue.remove(running.request)
        self._save()
        self._report(running.request, state, result)
        return True

    def _retry_or_give_up(self, request: CodexReviewRequest, now: float, reason: str) -> None:
        reason = " ".join(reason.split())
        if request.attempts < CODEX_REVIEW_MAX_ATTEMPTS:
            request.retry_at = now + CODEX_REVIEW_RETRY_S
            self._save()
            self._emit(
                {
                    "kind": "codex_review_retry",
                    "output_state": "error",
                    "repo": request.repo,
                    "number": request.number,
                    "attempt": request.attempts,
                    "reasons": [reason],
                }
            )
            return
        self.queue.remove(request)
        self._save()
        self._report(request, "failed", f"{reason} (gave up after {request.attempts} runs)")
        self._alert(
            f"Resume daemon codex review of {request.repo} PR {request.number} failed",
            f"{reason} (gave up after {request.attempts} runs; asked by {request.requester})",
        )

    def _report(self, request: CodexReviewRequest, state: str, result: dict[str, Any] | str) -> None:
        """Post the outcome to the request's sender."""
        if isinstance(result, dict):
            reasons = " ".join(" ".join(str(reason).split()) for reason in result.get("reasons") or [])
            url = result.get("review_url")
            detail = {
                "approve": f"codex APPROVED the head. {url}",
                "request_changes": f"codex didn't approve; its findings are a COMMENT review on the PR. {url}",
            }.get(state, reasons or state)
        else:  # failed or dropped: the daemon won't try again
            command = " ".join(build_codex_review_command(request.repo, request.number))
            detail = f"{result}. To get the review, fix that cause or tell nn-leader, then run: {command}"
        message = f"{request.repo} PR {request.number} (asked in {request.header}): {state}. {detail}"
        self._emit(
            {
                "kind": "codex_review_done",
                "output_state": "ok" if state in CODEX_REVIEW_FINAL_STATES else "error",
                "repo": request.repo,
                "number": request.number,
                "state": state,
            }
        )
        everyone = [request.requester, *request.also_notify]
        for start in range(0, len(everyone), CODEX_REVIEW_MAX_RECIPIENTS_PER_POST):
            recipients = ",".join(everyone[start : start + CODEX_REVIEW_MAX_RECIPIENTS_PER_POST])
            try:
                self._post(recipients, " ".join(message.split()))
            except Exception as exc:  # noqa: BLE001 - a failed report must not stop the daemon; nn-leader hears of it
                self._alert("Resume daemon couldn't post a codex review result", f"to {recipients}: {' '.join(str(exc).split())}; result was: {message}")

    def stop(self) -> None:
        """Stop the running review when the daemon exits; the request stays queued, so the next daemon reruns it."""
        if self._running is not None:
            stop_codex_review_process(self._running.process)
            self._running.stdout.close()
            self._running.stderr.close()
            self._running = None
