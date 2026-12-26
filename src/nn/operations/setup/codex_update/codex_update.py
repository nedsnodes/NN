"""Keep a machine's codex at the newest stable version, without disturbing the codex runs in progress.

Each version is installed with npm in its own folder, VERSIONS/VERSION, and LINK points at the one in use. A new version
is installed beside the old one and must start before LINK is switched to it, so a run that has begun keeps its version.
The version before stays installed, so that --version can switch back to it. An older one is deleted once no process uses
it. Every switch adds a line to the log: the time and the old and new version.

ned-box runs it daily (nn-codex-update.timer), and so does the Mac, as a step of mac_programs_update.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_TOOL_NAME = "codex_update"
_COMMAND = "uv run python -m nn.operations.setup.codex_update"
PACKAGE = "@openai/codex"
STABLE_VERSION = re.compile(r"\d+\.\d+\.\d+")
INSTALL_TIMEOUT_S = 600
COMMAND_TIMEOUT_S = 60

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass
class CodexUpdatePaths:
    link: Path = Path("/usr/local/bin/codex")
    # Outside /home and /tmp, which the review jail hides from codex (build_reviewer_jail in pull_request_review).
    versions: Path = Path("/usr/local/lib/codex-versions")
    log: Path = field(default_factory=lambda: Path.home() / ".local/state/codex_update/codex-updates.jsonl")
    as_owner: tuple[str, ...] = ("sudo", "-n")  # what runs a command as the owner of link and versions

    def program(self, version: str) -> Path:
        return self.versions / version / "node_modules" / ".bin" / "codex"


def run_checked(run: Runner, command: list[str], timeout: int = COMMAND_TIMEOUT_S) -> str:
    done = run(command, capture_output=True, text=True, timeout=timeout)
    if done.returncode != 0:
        raise OSError(f"{' '.join(command)} exited {done.returncode}: {(done.stderr or done.stdout).strip()[-300:]}")
    return done.stdout.strip()


def find_codex_update_paths(platform: str) -> CodexUpdatePaths:
    if platform == "darwin":  # Homebrew's folder belongs to the user
        return CodexUpdatePaths(link=Path("/opt/homebrew/bin/codex"), versions=Path("/opt/homebrew/lib/codex-versions"), as_owner=())
    return CodexUpdatePaths()


def read_version(run: Runner, program: Path) -> str:
    return run_checked(run, [str(program), "--version"]).removeprefix("codex-cli ")


def read_switches(log: Path) -> list[dict[str, str]]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def install_version(paths: CodexUpdatePaths, run: Runner, version: str) -> None:
    folder = paths.versions / version
    run_checked(run, [*paths.as_owner, "mkdir", "-p", str(folder)])
    run_checked(run, [*paths.as_owner, "npm", "install", "--prefix", str(folder), "--no-audit", "--no-fund", f"{PACKAGE}@{version}"], INSTALL_TIMEOUT_S)
    read_version(run, paths.program(version))  # fails if it doesn't start


def switch_link(paths: CodexUpdatePaths, run: Runner, version: str) -> None:
    new_link = paths.link.with_name(f"{paths.link.name}.new")
    run_checked(run, [*paths.as_owner, "ln", "-sfn", str(paths.program(version)), str(new_link)])
    run_checked(run, [*paths.as_owner, "mv", "-f", str(new_link), str(paths.link)])  # a rename, so the link is never missing


def list_unused_versions(paths: CodexUpdatePaths, run: Runner, keep: set[str]) -> list[str]:
    """The installed versions, without those in keep, whose folder no process was started from."""
    installed = {folder.name for folder in paths.versions.iterdir()} if paths.versions.exists() else set()
    old = sorted(installed - keep)
    if not old:
        return []
    processes = run_checked(run, ["ps", "-eww", "-o", "args="])
    return [version for version in old if f"{paths.versions / version}/" not in processes]


def run_codex_update(paths: CodexUpdatePaths, run: Runner, now: Callable[[], datetime], version: str | None, dry_run: bool) -> dict[str, Any]:
    old_version = read_version(run, paths.link)
    switches = read_switches(paths.log)
    target = version or run_checked(run, ["npm", "view", PACKAGE, "version"])
    result: dict[str, Any] = {"output_state": "up_to_date", "changed": False, "dry_run": dry_run, "old_version": old_version, "new_version": target}
    in_use = paths.link.resolve().is_relative_to(paths.versions.resolve() / target)
    if not in_use and version is None and any(target in (switch["old_version"], switch["new_version"]) for switch in switches):
        reason = f"codex was switched from {target}, the newest version, back to {old_version}, so {old_version} stays until a newer one is out."
        return result | {"output_state": "held", "reasons": [f"{reason} To use {target} again: {_COMMAND} --version {target}"]}
    previous = old_version
    if in_use:
        previous = switches[-1]["old_version"] if switches else target
    else:
        if not dry_run:
            install_version(paths, run, target)
            switch_link(paths, run, target)
            paths.log.parent.mkdir(parents=True, exist_ok=True)
            with paths.log.open("a", encoding="utf-8") as log:
                log.write(json.dumps({"time": now().isoformat(timespec="seconds"), "old_version": old_version, "new_version": target}) + "\n")
        result |= {"output_state": "updated", "changed": True}
    deleted = list_unused_versions(paths, run, {target, previous})
    if deleted and not dry_run:
        run_checked(run, [*paths.as_owner, "rm", "-rf", *(str(paths.versions / name) for name in deleted)], INSTALL_TIMEOUT_S)
    return result | {"changed": result["changed"] or bool(deleted), "deleted_versions": deleted}


def run_codex_update_cli(
    argv: list[str] | None = None,
    paths: CodexUpdatePaths | None = None,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    parser = argparse.ArgumentParser(
        prog=_COMMAND,
        description=(
            "Switch this machine's codex to the newest stable version, and delete versions older than the one before it that no process uses. "
            "Runs in progress keep their version. Exit 0 if codex is at the version it should be, 2 if that couldn't be done."
        ),
        allow_abbrev=False,
    )
    parser.add_argument(
        "--version", help="switch to this version instead, such as 1.2.3; after a switch back, the newest version is left out until a newer one is out"
    )
    parser.add_argument("--dry-run", action="store_true", help="say what would change, but change nothing")
    args = parser.parse_args(argv)
    if args.version is not None and not STABLE_VERSION.fullmatch(args.version):
        parser.error(f"--version must be three numbers, such as 1.2.3, not {args.version!r}")
    try:
        result = run_codex_update(paths or find_codex_update_paths(sys.platform), run, now, args.version, args.dry_run)
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}
        sys.stderr.write(f"{_TOOL_NAME}: {' '.join(result['reasons'][0].split())}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 2 if result["output_state"] == "error" else 0


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: {_COMMAND}\n")
    sys.exit(2)
