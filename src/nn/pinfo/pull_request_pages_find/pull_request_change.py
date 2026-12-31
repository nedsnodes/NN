"""What GitHub and Git know of a pull request: which there are, what each changes, and the code as it will be after the merge."""

from __future__ import annotations

import json
import re
import sys
import tarfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from nn.common.nn_gdocs_run__common import Runner

REPO = "nedsnodes/NN"
LIST_FIELDS = "number,title,body,headRefName,headRefOid,isDraft,createdAt,mergedAt,mergeCommit"
LIMITS = {"open": 300, "merged": 100}  # more than ever are open, and more than are merged in an hour
REFS = "refs/nn_pull_request_pages"
LEFT_OUT = (":(exclude,glob)**/tests/**", ":(exclude,glob)**/*__test.py", ":(exclude,glob)**/uv.lock", ":(exclude,glob)**/docs_export_manifest.json")
TIMEOUT_S = 120
# git_and_github__contract, on task_to_pull_request open, defines the line.
PAGES_LINE = re.compile(r"^\s*(?:[-*]\s+|#+\s+)?(?:\*\*)?pages(?::\*\*|\*\*\s*:|:)(?P<rest>.*)$", re.IGNORECASE | re.MULTILINE)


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
        rest = line["rest"].strip(" *") if line else ""
        if re.match(r"\W*none\b", rest, re.IGNORECASE):
            return []
        return [title for part in rest.split(",") if (title := part.strip(" []`*.").removesuffix(".md"))]


@dataclass(frozen=True)
class Change:
    commit: str  # the newest one of the pull request, or the merge commit
    tree: str  # the code after the merge
    diff: str
    has_code: bool


def run_outside_program(run: Runner, command: list[str], ok_codes: tuple[int, ...] = (0,)) -> str:
    done = run(command, capture_output=True, text=True, errors="replace", timeout=TIMEOUT_S, check=False)
    if done.returncode not in ok_codes:
        raise OutsideProgramError(f"{' '.join(command[:4])} failed with exit {done.returncode}: {' '.join((done.stderr or '').split())[:300]}")
    return done.stdout


def list_pull_requests(run: Runner, state: str) -> list[PullRequest]:
    command = ["gh", "pr", "list", "--repo", REPO, "--base", "main", "--state", state, "--limit", str(LIMITS[state]), "--json", LIST_FIELDS]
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
        for entry in json.loads(run_outside_program(run, command))
    ]


def read_end(run: Runner, number: int) -> dict[str, Any] | None:
    """How the pull request ended, for a line of the log, or None if it is still open."""
    command = ["gh", "pr", "view", str(number), "--repo", REPO, "--json", "state,mergedAt,mergeCommit"]
    answer = json.loads(run_outside_program(run, command))
    if answer["state"] == "OPEN":
        return None
    return {"state": answer["state"].lower(), "merged_at": answer["mergedAt"]}


def _read_time(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None


class Repository:
    """The checkout ~/NN. Only refs of this program's own are written there, and drop_refs deletes them."""

    def __init__(self, folder: Path, run: Runner) -> None:
        self._folder = folder
        self._run = run
        self._refs: list[str] = []

    def _git(self, *arguments: str, ok_codes: tuple[int, ...] = (0,)) -> str:
        return run_outside_program(self._run, ["git", "-C", str(self._folder), *arguments], ok_codes)

    def fetch(self, source: str, name: str) -> str:
        ref = f"{REFS}/{name}"
        self._refs.append(ref)
        self._git("fetch", "--quiet", "--no-tags", "origin", f"+{source}:{ref}")
        return ref

    def drop_refs(self) -> None:
        for ref in self._refs:
            self._git("update-ref", "-d", ref)
        self._refs.clear()

    def read_change(self, pull_request: PullRequest, main: str) -> Change:
        if pull_request.merge_commit:
            commit = tree = pull_request.merge_commit
            before = f"{commit}^"
        else:
            head = self.fetch(f"refs/pull/{pull_request.number}/head", str(pull_request.number))
            commit = self._git("rev-parse", head).strip()
            before = self._git("merge-base", main, commit).strip()
            trial = self._git("merge-tree", "--write-tree", main, commit, ok_codes=(0, 1))
            tree = commit if "\n" in trial.strip() else trial.strip()  # with a conflict, more than the tree is printed
        paths = ["--", ".", *LEFT_OUT]
        files = self._git("diff", "--name-only", before, commit, *paths).splitlines()
        return Change(commit, tree, self._git("diff", before, commit, *paths), any(not file.endswith(".md") for file in files))

    def write_code(self, tree: str, folder: Path) -> None:
        """src and AGENTS.md without tests."""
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
    return (path.parts[0] == "src" or path == Path("AGENTS.md")) and "tests" not in path.parts and not path.name.endswith("__test.py")


if __name__ == "__main__":
    sys.stderr.write("pull_request_change is not a command: run uv run --project ~/NN python -m nn.pinfo.pull_request_pages_find\n")
    sys.exit(2)
