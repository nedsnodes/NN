"""Fetch from a repo on GitHub, private ones too, into a clone that several programs share."""

from __future__ import annotations

import fcntl
import os
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

FETCH_TIMEOUT_S = 300
# The token reaches git through a credential helper that reads the environment, never an argument.
CREDENTIAL_HELPER = '!f() { echo username=x-access-token; echo "password=$GH_TOKEN"; }; f'

Runner = Callable[..., subprocess.CompletedProcess]


class GitFetchError(RuntimeError):
    """Git failed; the message holds its words."""


def fetch_with_token(runner: Runner, folder: Path, repo: str, refs: Sequence[str], environment: Mapping[str, str] | None = None) -> None:
    """Fetch refs from origin into the clone in folder. If folder is empty, make the clone first. The token is GH_TOKEN in environment
    (None: the caller's own). A run that shares the clone waits until this one has fetched."""

    def git(*arguments: str) -> str:
        command = ["git", "-C", str(folder), *arguments]
        try:
            done = runner(command, capture_output=True, text=True, check=False, timeout=FETCH_TIMEOUT_S, env=dict(environment) if environment else None)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise GitFetchError(f"git {arguments[0]} in {folder} could not run: {error}") from error
        if done.returncode != 0:
            raise GitFetchError(f"git {arguments[0]} in {folder} exited {done.returncode}: {done.stderr.strip()[:300]}")
        return done.stdout.strip()

    lock = os.open(folder, os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not any(folder.iterdir()):
            git("init", "--quiet")
            git("remote", "add", "origin", f"https://github.com/{repo}.git")
        git("-c", "credential.helper=", "-c", f"credential.helper={CREDENTIAL_HELPER}", "fetch", "--quiet", "origin", *refs)
    finally:
        os.close(lock)
