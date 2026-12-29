"""Read whether ned-box's system updates still run, and since when a restart has been pending."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

LIVEPATCH = "/snap/bin/canonical-livepatch"
LIVEPATCH_ANSWERS = {0: True, 1: False, 2: False}  # its --help; 3 means that it couldn't find out


@dataclass(frozen=True)
class PendingRestart:
    since: datetime
    packages: list[str]


def read_pending_restart(mark: Path, run: Callable[..., subprocess.CompletedProcess]) -> PendingRestart | None:
    """Ubuntu makes this file when a package needs a restart. Each later package writes it again, so only the time of its birth says since when."""
    if not mark.exists():
        return None
    since = datetime.fromtimestamp(int(run("stat", "--format=%W", str(mark)).stdout), UTC)
    names = mark.with_name(f"{mark.name}.pkgs")
    return PendingRestart(since, sorted(set(names.read_text(encoding="utf-8").split())) if names.is_file() else [])


def read_kernel_needs_restart(run: Callable[..., subprocess.CompletedProcess]) -> bool:
    """While Livepatch is on, Ubuntu's file says nothing about kernels, so only Livepatch knows when its patches no longer do."""
    done = run([LIVEPATCH, "kernel-upgrade-required"], capture_output=True, text=True, timeout=60, check=False)
    if done.returncode not in LIVEPATCH_ANSWERS:
        raise RuntimeError(f"{LIVEPATCH} kernel-upgrade-required failed (exit {done.returncode}): {(done.stderr or '').strip()[-300:]}")
    return LIVEPATCH_ANSWERS[done.returncode]


if __name__ == "__main__":
    print("maintenance_jobs_check: Run the package instead: uv run python -m nn.operations.maintenance.maintenance_jobs_check", file=sys.stderr)
    sys.exit(2)
