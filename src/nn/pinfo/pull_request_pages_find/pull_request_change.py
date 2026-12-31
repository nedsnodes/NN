"""What GitHub and Git know of a pull request: which there are, what each changes, and the code as it will be after the merge."""

from __future__ import annotations

import json
import re
import sys
import tarfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.common.command_run__common import Runner, run_command

REPO = "nedsnodes/NN"
LIST_FIELDS = "number,title,body,headRefName,headRefOid,isDraft,isCrossRepository,createdAt,mergedAt,mergeCommit"
LIMITS = {"open": 300, "merged": 100}  # more than ever are open, and more than are merged in an hour
REFS = "refs/nn_pull_request_pages"
LEFT_OUT = (
    ":(exclude,glob)**/tests/**",
    ":(exclude,glob)**/*__test.py",
    ":(exclude,glob)**/conftest.py",
    ":(exclude,glob)**/uv.lock",
    ":(exclude,glob)**/docs_export_manifest.json",
)
TIMEOUT_S = 120
REOPENED_BY = timedelta(hours=1)  # an author closes and reopens a pull request to start CI again
# git_and_github__contract, on task_to_pull_request open, defines the line.
PAGES_LINE = re.compile(r"^\s*(?:[-*]\s+|#+\s+)?(?:\*\*)?pages(?::\*\*|\*\*\s*:|:)(?P<rest>.*)$", re.IGNORECASE | re.MULTILINE)

IN_PARENTHESES = re.compile(r"\([^()]*\)")


class OutsideProgramError(RuntimeError):
    """gh or git failed."""


@dataclass(frozen=True)
class PullRequest:
    number: int
    title: str
    body: str
    branch: str
    head: str
    is_draft: bool
    merged_at: datetime | None
    merge_commit: str | None

    @property
    def named_pages(self) -> list[str]:
        """The titles in the Pages line of the description."""
        line = PAGES_LINE.search(self.body)
        rest = IN_PARENTHESES.sub("", line["rest"]).strip(" *") if line else ""
        if re.match(r"\W*none\b", rest, re.IGNORECASE):
            return []
        return [title for part in rest.split(",") if (title := part.strip(" []`*.").removesuffix(".md"))]


@dataclass(frozen=True)
class Change:
    commit: str  # the newest one of the pull request, or the merge commit
    tree: str  # the code after the merge
    diff: str
    has_code: bool


def _run_gh(run: Runner, *arguments: str) -> Any:
    command = ["gh", "pr", *arguments]
    return json.loads(run_command(command, run, timeout=TIMEOUT_S, error=OutsideProgramError).stdout)


def list_pull_requests(run: Runner, state: str) -> list[PullRequest]:
    entries = _run_gh(
        run, "list", "--repo", REPO, "--base", "main", "--state", state, "--search", "sort:updated-desc", "--limit", str(LIMITS[state]), "--json", LIST_FIELDS
    )
    return [
        PullRequest(
            number=entry["number"],
            title=entry["title"],
            body=entry["body"] or "",
            branch=entry["headRefName"],
            head=entry["headRefOid"],
            is_draft=entry["isDraft"],
            merged_at=_read_time(entry["mergedAt"]),
            merge_commit=(entry["mergeCommit"] or {}).get("oid"),
        )
        for entry in entries
        if not entry["isCrossRepository"]  # the repo is public: a stranger's text, from a fork, must not reach our agents
    ]


@dataclass(frozen=True)
class End:
    """How a pull request ended. One that was closed a moment ago can be opened again."""

    state: str  # merged or closed
    merged_at: str | None
    is_final: bool = True


def read_end(run: Runner, number: int, now: datetime) -> End | None:
    """None if the pull request is open."""
    answer = _run_gh(run, "view", str(number), "--repo", REPO, "--json", "state,mergedAt,closedAt")
    if answer["state"] == "OPEN":
        return None
    is_final = answer["state"] == "MERGED" or datetime.fromisoformat(answer["closedAt"]) + REOPENED_BY <= now.astimezone(UTC)
    return End(answer["state"].lower(), answer["mergedAt"], is_final)


def _read_time(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None


class Repository:
    """The checkout ~/NN. Only refs of this program's own are written there, and drop_refs deletes them."""

    def __init__(self, folder: Path, run: Runner) -> None:
        self._folder = folder
        self._run = run
        self._refs: list[str] = []

    def _git(self, *arguments: str) -> str:
        command = ["git", "-C", str(self._folder), *arguments]
        return run_command(command, self._run, timeout=TIMEOUT_S, error=OutsideProgramError, errors="replace").stdout

    def fetch(self, source: str, name: str) -> str:
        ref = f"{REFS}/{name}"
        self._refs.append(ref)
        # Nothing that other fetches in ~/NN use: neither origin's refs nor FETCH_HEAD, from which a git pull there merges.
        self._git("fetch", "--quiet", "--no-tags", "--refmap=", "--no-write-fetch-head", "--no-auto-maintenance", "origin", f"+{source}:{ref}")
        return ref

    def drop_refs(self) -> None:
        for ref in self._refs:
            self._git("update-ref", "-d", ref)
        self._refs.clear()

    def read_change(self, pull_request: PullRequest, main: str) -> Change | None:
        """None if the pull request has to wait: it conflicts with main, main has its change already, as when it was merged a moment ago,
        or it has got a new commit since it was listed, so that its description may be a new one too."""
        if pull_request.merge_commit:
            commit = tree = pull_request.merge_commit
            before = f"{commit}^"
        else:
            head = self.fetch(f"refs/pull/{pull_request.number}/head", str(pull_request.number))
            commit = self._git("rev-parse", head).strip()
            if commit != pull_request.head:
                return None
            before, tree = main, self._merge_on_trial(main, commit)
            if tree in (None, self._git("rev-parse", f"{main}^{{tree}}").strip()):
                return None
        paths = ["--", ".", *LEFT_OUT]
        files = self._git("diff", "--name-only", before, tree, *paths).splitlines()
        return Change(commit, tree, self._git("diff", before, tree, *paths), any(not file.endswith(".md") for file in files))

    def _merge_on_trial(self, main: str, commit: str) -> str | None:
        """The tree that the merge would give, or None with a conflict, for which git exits 1: so run_command doesn't fit here."""
        command = ["git", "-C", str(self._folder), "merge-tree", "--write-tree", main, commit]
        done = self._run(command, capture_output=True, text=True, errors="replace", timeout=TIMEOUT_S)
        if done.returncode not in (0, 1):
            raise OutsideProgramError(f"{' '.join(command)} exited {done.returncode}: {(done.stderr or '').strip()[-1000:]}")
        return done.stdout.strip() if done.returncode == 0 else None

    def write_code(self, tree: str, folder: Path) -> None:
        """Without tests."""
        archive = folder.with_suffix(".tar")
        self._git("archive", "--format=tar", f"--output={archive}", tree)
        with tarfile.open(archive) as files:
            files.extractall(folder, [file for file in files if _is_shown(Path(file.name))], filter="data")
        archive.unlink()


@contextmanager
def open_repository(folder: Path, run: Runner) -> Iterator[Repository]:
    repository = Repository(folder, run)
    try:
        yield repository
    finally:
        repository.drop_refs()


def _is_shown(path: Path) -> bool:
    return "tests" not in path.parts and path.name != "conftest.py" and not path.name.endswith("__test.py")


if __name__ == "__main__":
    sys.stderr.write("pull_request_change is not a command: run uv run --project ~/NN python -m nn.pinfo.pull_request_pages_find\n")
    sys.exit(2)
