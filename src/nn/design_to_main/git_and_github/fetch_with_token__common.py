"""Fetch from a repo on GitHub, private ones too, into a clone that several programs share."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

from nn.common.command_run__common import Runner, run_command
from nn.common.file_lock__common import hold_lock

FETCH_TIMEOUT_S = 300
# The token reaches git through a credential helper that reads the environment, never an argument.
CREDENTIAL_HELPER = '!f() { echo username=x-access-token; echo "password=$GH_TOKEN"; }; f'


class GitFetchError(RuntimeError):
    """Git failed; the message holds its words."""


def fetch_with_token(runner: Runner, folder: Path, repo: str, refs: Sequence[str], environment: Mapping[str, str] | None = None) -> None:
    """Fetch refs from origin into the clone in folder. If folder is empty, make the clone first. The token is GH_TOKEN in environment
    (None: the caller's own). A run that shares the clone, also in another worktree of it, waits until this one has fetched."""

    options = {"env": dict(environment)} if environment else {}

    def git(*arguments: str) -> str:
        return run_command(["git", "-C", str(folder), *arguments], runner, timeout=FETCH_TIMEOUT_S, error=GitFetchError, **options).stdout.strip()

    @contextmanager
    def wait_for_lock(lock_file: Path) -> Iterator[None]:
        with hold_lock(lock_file, wait_s=FETCH_TIMEOUT_S) as is_held:
            if not is_held:
                raise GitFetchError(f"another run has been busy with the clone in {folder} for {FETCH_TIMEOUT_S} seconds; run this again")
            yield

    if all(entry.name == ".git" for entry in folder.iterdir()):
        with wait_for_lock(folder.with_name(f"{folder.name}.lock")):
            git("init", "--quiet")  # does no harm if another run has just done it
            if "origin" not in git("remote").split():
                git("remote", "add", "origin", f"https://github.com/{repo}.git")
    # Not a lock on folder itself: the merge gate's launcher holds that one while a review runs.
    with wait_for_lock(Path(git("rev-parse", "--path-format=absolute", "--git-common-dir")) / "nn_fetch.lock"):
        git("-c", "credential.helper=", "-c", f"credential.helper={CREDENTIAL_HELPER}", "fetch", "--quiet", "origin", *refs)
