"""Fetch from a repo on GitHub, private ones too, into a clone that several programs share."""

from __future__ import annotations

import fcntl
import os
from collections.abc import Mapping, Sequence
from pathlib import Path

from nn.common.command_run__common import Runner, run_command

FETCH_TIMEOUT_S = 300
# The token reaches git through a credential helper that reads the environment, never an argument.
CREDENTIAL_HELPER = '!f() { echo username=x-access-token; echo "password=$GH_TOKEN"; }; f'


class GitFetchError(RuntimeError):
    """Git failed; the message holds its words."""


def fetch_with_token(runner: Runner, folder: Path, repo: str, refs: Sequence[str], environment: Mapping[str, str] | None = None) -> None:
    """Fetch refs from origin into the clone in folder. If folder is empty, make the clone first. The token is GH_TOKEN in environment
    (None: the caller's own). A run that shares the clone waits until this one has fetched."""

    options = {"env": dict(environment)} if environment else {}

    def git(*arguments: str) -> None:
        run_command(["git", "-C", str(folder), *arguments], runner, timeout=FETCH_TIMEOUT_S, error=GitFetchError, **options)

    # The lock is on the folder itself: a lock file in it would make an empty folder look like a clone.
    lock = os.open(folder, os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not any(folder.iterdir()):
            git("init", "--quiet")
            git("remote", "add", "origin", f"https://github.com/{repo}.git")
        git("-c", "credential.helper=", "-c", f"credential.helper={CREDENTIAL_HELPER}", "fetch", "--quiet", "origin", *refs)
    finally:
        os.close(lock)
