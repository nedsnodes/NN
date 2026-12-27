"""See which Google Docs changed, and run NN's checks on them once they have been quiet for 2 minutes.

tools__contract, section 10, has the rules, and doc_change_watcher__HLD the reasons. One round asks Drive's change feed what
changed, notes the docs that are due, and, at most once a minute, runs the checks on the docs that are ready.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from nn.agent_systems.named_agents.named_agent_github_app import write_file_atomically

TOOL_NAME = "doc_change_watcher"
MESSAGES_RECIPIENT = "tools_manager"
HEADER_CHECK = "doc_header_sweep"
LINK_CHECK = "link_doc_names"
COMMENT_CHECK = "comment_thread_sweep"
QUIET_TIME = timedelta(minutes=2)
TIME_BETWEEN_RUNS = timedelta(minutes=1)
MAX_DOCS_PER_RUN = 20  # doc_header_sweep writes no more docs than this in one call
RETRY_AFTER = timedelta(minutes=10)
MAX_FAILURES = 3
UNREACHABLE_FOR = timedelta(hours=1)
TIME_BETWEEN_MESSAGES = timedelta(hours=24)
CHECK_TIMEOUT_S = 600.0
READ_TIMEOUT_S = 120.0
_GOOGLE_DOC_MIME_TYPE = "application/vnd.google-apps.document"
_TEST_DOC_PREFIXES = ("NN Test —", "trial_")


class WatcherStateError(Exception):
    """The state file can't be used, so the watcher must stop."""


class NoAnswerError(Exception):
    """nn-gdocs couldn't answer a question."""


class CommandResult(Protocol):
    returncode: int
    stdout: str
    stderr: str


class CommandRunner(Protocol):
    def __call__(self, command: list[str], *, timeout_s: float) -> CommandResult: ...


@dataclass
class DueDoc:
    modified_time: str
    failures: int = 0  # in a row
    not_before: str = ""  # after a failure: when to try again


@dataclass
class WatcherState:
    page_token: str = ""  # empty until the first answer from Google
    checked: dict[str, str] = field(default_factory=dict)  # by doc ID: the modified time that the last checks covered
    due: dict[str, DueDoc] = field(default_factory=dict)
    messaged: dict[str, str] = field(default_factory=dict)  # by kind of message: when it was last sent
    unreachable_since: str = ""


@dataclass
class CheckResult:
    check: str
    exit_code: int | None  # None if it was stopped at the time limit
    written: list[str] = field(default_factory=list)  # doc IDs
    told: list[str] = field(default_factory=list)  # the agents that got a message or, in a dry run, would get one
    failed: set[str] = field(default_factory=set)
    changed_meanwhile: set[str] = field(default_factory=set)
    reasons: list[str] = field(default_factory=list)


def load_watcher_state(path: Path) -> WatcherState:
    """An empty state if there is no file, which makes the watcher start from now."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        state = WatcherState(**{**saved, "due": {doc_id: DueDoc(**due) for doc_id, due in saved["due"].items()}})
        times = [*state.checked.values(), *state.messaged.values(), *(due.modified_time for due in state.due.values())]
        times += [time for time in (state.unreachable_since, *(due.not_before for due in state.due.values())) if time]
        if not isinstance(state.page_token, str) or any(parse_time(time).tzinfo is None for time in times):
            raise TypeError("a value in it has the wrong form")
    except FileNotFoundError:
        return WatcherState()
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise WatcherStateError(
            f"can't use the state file {path} ({type(error).__name__}: {error}). No check was run. tools_manager: repair the file, or delete it, and start "
            "the watcher again. Without the file it starts from now, and docs that changed before are checked only after their next edit."
        ) from error
    return state


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value)


def format_time(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _read_json(result: CommandResult) -> dict[str, Any]:
    """The command's JSON object; raises ValueError or TypeError if it printed something else."""
    output = json.loads(result.stdout)
    if not isinstance(output, dict):
        raise TypeError("its output isn't a JSON object")
    return output


class DocChangeWatcher:
    def __init__(
        self,
        nn_gdocs: list[str],
        account: str,
        state_path: Path,
        *,
        run_command: CommandRunner,
        now: Callable[[], datetime],
        send_message: Callable[[str, str], None],
        report: Callable[[dict[str, Any]], None],
        dry_run: bool = False,
    ) -> None:
        """In a dry run, the checks write nothing, the state isn't saved and no message is sent."""
        self._nn_gdocs = nn_gdocs  # the command with its account
        self._account = account
        self._state_path = state_path
        self._run_command = run_command
        self._now = now
        self._send_message = send_message
        self._report = report
        self._dry_run = dry_run
        self._state = load_watcher_state(state_path)
        self._saved_text = ""
        self._last_run: datetime | None = None

    def save(self) -> None:
        text = json.dumps(asdict(self._state), indent=1, ensure_ascii=False) + "\n"
        if self._dry_run or text == self._saved_text:
            return
        try:
            write_file_atomically(self._state_path, text, 0o600)
        except OSError as error:
            raise WatcherStateError(
                f"can't write the state file {self._state_path} ({type(error).__name__}: {error}). tools_manager: make it writable, and start the watcher again."
            ) from error
        self._saved_text = text

    def run_round(self) -> None:
        """Ask what changed, and run the checks if docs are ready."""
        try:
            self._note_changes()
        except NoAnswerError as error:
            if self._dry_run:  # there is no next round, so it can't tell what would be done
                raise
            self._note_unreachable(str(error))
        else:
            self._state.unreachable_since = ""
            self.save()
            docs = self._pick_ready_docs()
            if docs or self._dry_run:
                self._run_checks(docs)
        self.save()

    def _ask(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        command = [*self._nn_gdocs, *arguments]
        try:
            result = self._run_command(command, timeout_s=READ_TIMEOUT_S)
            output = _read_json(result)
        except (OSError, ValueError, TypeError, subprocess.TimeoutExpired) as error:
            raise NoAnswerError(f"nn-gdocs {arguments[0]}: {type(error).__name__}: {error}") from error
        if result.returncode not in (0, 1):
            raise NoAnswerError(f"nn-gdocs {arguments[0]}: {'; '.join(output.get('reasons') or ['no reason given'])}")
        return result.returncode, output

    def _note_changes(self) -> None:
        token = self._state.page_token
        exit_code, answer = self._ask("list-changes", *(["--since", token] if token else []))
        if exit_code != 0:
            raise NoAnswerError(f"nn-gdocs list-changes: {'; '.join(answer.get('reasons') or ['no reason given'])}")
        for change in answer["changes"]:
            doc_id = change["doc_id"]
            if change.get("removed") or change["trashed"] or change["title"].startswith(_TEST_DOC_PREFIXES):
                self._state.due.pop(doc_id, None)
            elif change["mime_type"] == _GOOGLE_DOC_MIME_TYPE:
                self._note_modified(doc_id, change["modified_time"])
        self._state.page_token = answer["next_token"]

    def _note_modified(self, doc_id: str, modified_time: str) -> None:
        """Make the doc due if this change is newer than what is known. Its count of failures then starts anew."""
        due = self._state.due.get(doc_id)
        known = due.modified_time if due else self._state.checked.get(doc_id)
        if known is None or parse_time(modified_time) > parse_time(known):
            self._state.due[doc_id] = DueDoc(modified_time)

    def _note_failure(self, doc_id: str) -> None:
        """Try the doc again later, or, after too many failures in a row, only when it changes again."""
        due = self._state.due[doc_id]
        if due.failures + 1 < MAX_FAILURES:
            self._state.due[doc_id] = DueDoc(due.modified_time, due.failures + 1, format_time(self._now() + RETRY_AFTER))
        else:
            self._note_done(doc_id)

    def _note_done(self, doc_id: str) -> None:
        self._state.checked[doc_id] = self._state.due.pop(doc_id).modified_time

    def _is_ready(self, due: DueDoc) -> bool:
        now = self._now()
        return now - parse_time(due.modified_time) >= QUIET_TIME and (not due.not_before or now >= parse_time(due.not_before))

    def _pick_ready_docs(self) -> list[str]:
        """The docs to check now, those that changed first before the others. Each one's time in the state is fresh from Google."""
        now = self._now()
        if self._last_run and now - self._last_run < TIME_BETWEEN_RUNS:
            return []
        docs: list[str] = []
        for doc_id, due in sorted(self._state.due.items(), key=lambda item: parse_time(item[1].modified_time)):
            if len(docs) == MAX_DOCS_PER_RUN:
                break
            if not self._is_ready(due):
                continue
            try:
                exit_code, probe = self._ask("probe-doc", doc_id)
            except NoAnswerError as error:  # it may be this doc alone, so the others go on
                print(f"{TOOL_NAME}: {doc_id}: {' '.join(str(error).split())}", file=sys.stderr, flush=True)
                self._note_failure(doc_id)
                continue
            if exit_code == 1:  # it is gone, or this account can't open it any more
                del self._state.due[doc_id]
                continue
            self._note_modified(doc_id, probe["modified_time"])
            if self._is_ready(self._state.due[doc_id]):
                docs.append(doc_id)
        return docs

    def _run_checks(self, docs: list[str]) -> None:
        self._last_run = self._now()
        header = self._check_headers(docs) if docs else CheckResult(HEADER_CHECK, 0)
        results = [header] if docs else []
        failed, changed_meanwhile = set(header.failed), set()
        for doc_id in docs:
            if doc_id not in failed:
                link = self._link_names(doc_id)
                failed |= link.failed
                changed_meanwhile |= link.changed_meanwhile
                results.append(link)
            if doc_id not in failed | changed_meanwhile:
                comments = self._check_comments(doc_id)
                failed |= comments.failed
                results.append(comments)
        for doc_id in docs:
            if doc_id in failed:
                self._note_failure(doc_id)
            elif doc_id not in changed_meanwhile:
                self._note_done(doc_id)
        self._report(
            {
                "at": format_time(self._now()),
                **({"output_state": "ok", "dry_run": True, "changed": any(r.written or r.told for r in results)} if self._dry_run else {}),
                "docs": docs,
                "results": [
                    {"check": r.check, "exit_code": r.exit_code, "written": r.written, "told": r.told, "failed": sorted(r.failed), "reasons": r.reasons}
                    for r in results
                ],
            }
        )

    def _check_headers(self, docs: list[str]) -> CheckResult:
        command = [sys.executable, "-m", "nn.pinfo.docs_system.doc_header_sweep", "--apply", "--field", "owner", "--field", "last_edit"]
        for doc_id in docs:
            command += ["--doc", doc_id]
        if self._dry_run:
            command.append("--dry_run")
        try:
            result = self._run_command(command, timeout_s=CHECK_TIMEOUT_S)
            output = _read_json(result)
            written = [row["doc_id"] for row in output.get("written", [])]
        except subprocess.TimeoutExpired:
            return CheckResult(HEADER_CHECK, None, failed=set(docs), reasons=[f"stopped after {CHECK_TIMEOUT_S:.0f} seconds"])
        except (OSError, ValueError, KeyError, TypeError) as error:
            return CheckResult(HEADER_CHECK, 2, failed=set(docs), reasons=[f"no usable output ({type(error).__name__}: {error})"])
        reasons = output.get("reasons") or []
        failed: set[str] = set()
        if result.returncode not in (0, 1):
            named = {doc_id for doc_id in docs if any(doc_id in reason for reason in reasons)}
            failed = named or set(docs)
        return CheckResult(HEADER_CHECK, result.returncode, written, failed=failed, reasons=reasons)

    def _link_names(self, doc_id: str) -> CheckResult:
        command = [*self._nn_gdocs, "link_doc_names", doc_id, "--unattended", *(["--dry-run"] if self._dry_run else [])]
        try:
            result = self._run_command(command, timeout_s=CHECK_TIMEOUT_S)
            output = _read_json(result)
        except subprocess.TimeoutExpired:
            return CheckResult(LINK_CHECK, None, failed={doc_id}, reasons=[f"stopped after {CHECK_TIMEOUT_S:.0f} seconds"])
        except (OSError, ValueError, TypeError) as error:
            return CheckResult(LINK_CHECK, 2, failed={doc_id}, reasons=[f"no usable output ({type(error).__name__}: {error})"])
        return CheckResult(
            LINK_CHECK,
            result.returncode,
            written=[doc_id] if output.get("changed") else [],
            failed=set() if result.returncode in (0, 1) else {doc_id},
            changed_meanwhile={doc_id} if output.get("output_state") == "conflict" else set(),
            reasons=output.get("reasons") or [],
        )

    def _check_comments(self, doc_id: str) -> CheckResult:
        """Close the finished threads, tell the doc's owner and the agents in its header entry what the user decided and wrote, and remove that entry
        when no agent waits any more. Without --apply, the check does none of it."""
        command = [sys.executable, "-m", "nn.pinfo.docs_system.comment_thread_sweep", *([] if self._dry_run else ["--apply"])]
        command += ["--tell_decisions", "--account", self._account, "--doc", doc_id]
        try:
            result = self._run_command(command, timeout_s=CHECK_TIMEOUT_S)
            output = _read_json(result)
            reasons = [*(output.get("reasons") or []), *(error["error"] for error in output.get("errors") or [])]
            told = [doc["to"] for doc in output.get("decisions_told") or []]
        except subprocess.TimeoutExpired:
            return CheckResult(COMMENT_CHECK, None, failed={doc_id}, reasons=[f"stopped after {CHECK_TIMEOUT_S:.0f} seconds"])
        except (OSError, ValueError, KeyError, TypeError) as error:
            return CheckResult(COMMENT_CHECK, 2, failed={doc_id}, reasons=[f"no usable output ({type(error).__name__}: {error})"])
        would_write = output.get("candidates" if self._dry_run else "closed") or output.get("entries_removed")
        failed = set() if result.returncode in (0, 1) else {doc_id}
        return CheckResult(COMMENT_CHECK, result.returncode, [doc_id] if would_write else [], told, failed, reasons=reasons)

    def _note_unreachable(self, why: str) -> None:
        now = self._now()
        print(f"{TOOL_NAME}: {' '.join(why.split())}", file=sys.stderr, flush=True)
        self._state.unreachable_since = self._state.unreachable_since or format_time(now)
        if now - parse_time(self._state.unreachable_since) >= UNREACHABLE_FOR:
            self._message(
                "unreachable",
                f"For the last hour or longer, since {self._state.unreachable_since}, it couldn't ask Google which docs changed. The last error: {why}. It goes on trying, "
                f"and then catches up on the changes since. Run nn-gdocs auth status on ned-box: if the claude account's sign-in has failed, renew it as its output says. If instead the error is HTTP 400 from drive.changes.list, Google no longer accepts the saved page token: stop nn-doc-change-watcher.service, delete {self._state_path} and start the service: it then starts from now, and docs that changed before are checked only after their next edit.",
            )

    def _message(self, kind: str, text: str) -> None:
        if self._dry_run:
            return
        now = self._now()
        last = self._state.messaged.get(kind)
        if last and now - parse_time(last) < TIME_BETWEEN_MESSAGES:
            return
        self._state.messaged[kind] = format_time(now)
        self.save()  # before the send, so that a crash can't make it send again and again
        try:
            self._send_message(MESSAGES_RECIPIENT, f"{TOOL_NAME}: {text}")
        except RuntimeError as error:
            print(f"{TOOL_NAME}: couldn't tell {MESSAGES_RECIPIENT}: {error}. The message was: {text}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run python -m nn.tools.gdocs_tools.doc_change_watcher\n")
    sys.exit(2)
