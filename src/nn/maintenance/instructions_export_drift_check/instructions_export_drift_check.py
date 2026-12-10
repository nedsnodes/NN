"""Check that each named agent's exported instructions match its Google Doc, and flag duplicate titles in the NN folder.

Every "NN NAME__instructions" doc in the NN folder is exported to ~/.config/nn-agents/NAME__instructions.md on ned-box
(the agent's system prompt) and, for Mac agents, to the Mac's copy, which the Mac pushes to ned-box's
~/.local/state/nn-agents/mac-state/instructions/. For each doc this exports the accepted text (pending suggestions
left out), strips Google's Markdown escapes as named_agent_create does, and compares it with each local copy:

- content_drift: the copy's text differs from the doc's, so the agent runs on old instructions.
- escaped: the copy matches but still holds Google's escapes (\\~/, \\_\\_), which an agent may copy into commands.
- duplicate_title: two docs in the NN folder share a title, so a lookup by title picks one at random.

The tool-level instruction files have masters too (NN Agent Instructions §5), each mapped to its copy in
MACHINE_FILE_COPIES: ned-box's ~/.claude/CLAUDE.md, and the Mac's ~/.claude/CLAUDE.md, agy's GEMINI.md and codex's
AGENTS.md, whose copies the Mac pushes to mac-state/instructions/ under the names below. Such a copy holds only the
doc's body (below its first horizontal rule), and trailing spaces on a line don't count as drift. A mapped copy that
isn't there yet is listed under "unchecked", not as a finding.

It also runs plain_text_masters_export --check against ned-box's main checkouts of NN (~/NN) and nn-gdocs
(~/Projects/nn-gdocs): each prompt, skill or tool-instructions file that differs from its plain-text master is a
plain_text_master_drift finding. --apply never rewrites
those, since they reach main only through a reviewed PR.

With --apply it rewrites each drifted or escaped ned-box copy (atomically, keeping the old file as .previous).
Mac copies are only reported: the Mac exports its own. It runs only on ned-box: its paths are ned-box's (the Mac's
copies arrive through mac-state), so on another host it would compare, and with --apply overwrite, the wrong files.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nn.gdocs.plain_text_masters_export.plain_text_masters_export import MastersPaths, PlainTextMastersError, export_plain_text_masters
from nn.named_agents.named_agent_create import strip_google_markdown_escapes

_TOOL_NAME = "instructions_export_drift_check"
INSTRUCTIONS_TITLE_PREFIX = "NN "
INSTRUCTIONS_TITLE_SUFFIX = "__instructions"
NN_GDOCS_TIMEOUT_S = 120

# title -> (machine, path relative to home on ned-box) for each master that isn't a named agent's instructions
MACHINE_FILE_COPIES: dict[str, list[tuple[str, str]]] = {
    "NN ned-box Claude CLAUDE.md__instructions": [("ned-box", ".claude/CLAUDE.md")],
    "NN Mac Claude CLAUDE.md__instructions": [("mac", ".local/state/nn-agents/mac-state/instructions/claude-CLAUDE.md")],
    "NN agy GEMINI.md__instructions": [("mac", ".local/state/nn-agents/mac-state/instructions/gemini-GEMINI.md")],
    "NN Mac Codex AGENTS.md__instructions": [("mac", ".local/state/nn-agents/mac-state/instructions/codex-AGENTS.md")],
}

Runner = Callable[..., subprocess.CompletedProcess]
MastersCheck = Callable[[str, Path, MastersPaths, str, Runner], dict[str, Any]]


def check_plain_text_masters(repo: str, repo_root: Path, paths: MastersPaths, docs_account: str, run: Runner) -> dict[str, Any]:
    return export_plain_text_masters(repo_root, paths, docs_account, run, check=True, repo=repo)


NED_BOX_HOSTNAME = "ned-box"


class DriftCheckError(RuntimeError):
    pass


@dataclass
class DriftPaths:
    home: Path = field(default_factory=Path.home)

    @property
    def config(self) -> Path:
        return self.home / ".config" / "nn-agents" / "nn-agents.json"

    @property
    def ned_box_folder(self) -> Path:
        return self.home / ".config" / "nn-agents"

    @property
    def mac_folder(self) -> Path:
        return self.home / ".local" / "state" / "nn-agents" / "mac-state" / "instructions"

    @property
    def nn_gdocs(self) -> Path:
        return self.home / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"

    @property
    def nn_main_checkout(self) -> Path:
        return self.home / "NN"

    @property
    def nn_gdocs_main_checkout(self) -> Path:
        return self.home / "Projects" / "nn-gdocs"

    @property
    def main_checkouts(self) -> dict[str, Path]:
        """Repo name (as plain_text_masters_export's --repo names it) -> ned-box's main checkout of it."""
        return {"NN": self.nn_main_checkout, "nn-gdocs": self.nn_gdocs_main_checkout}


def run_nn_gdocs(paths: DriftPaths, docs_account: str, arguments: list[str], run: Runner) -> str:
    command = [str(paths.nn_gdocs), "--account", docs_account, *arguments]
    try:
        done = run(command, capture_output=True, text=True, timeout=NN_GDOCS_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise DriftCheckError(f"nn-gdocs {arguments[0]} failed: {type(error).__name__}: {error}") from error
    if done.returncode != 0:
        raise DriftCheckError(f"nn-gdocs {arguments[0]} exited {done.returncode}: {done.stderr.strip()[-300:]}")
    return done.stdout


def find_duplicate_titles(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts = Counter(file["name"] for file in files)
    return [
        {"kind": "duplicate_title", "title": title, "doc_ids": sorted(file["id"] for file in files if file["name"] == title)}
        for title, count in sorted(counts.items())
        if count > 1
    ]


def body_below_first_rule(text: str) -> str:
    """The doc text below its header's horizontal rule (the part a tool-level file like CLAUDE.md holds)."""
    lines = text.split("\n")
    if "---" not in lines:
        raise DriftCheckError("it has no horizontal rule under its header, so its body can't be told from the header; add the rule to the doc")
    return "\n".join(lines[lines.index("---") + 1 :]).lstrip("\n")


def same_ignoring_trailing_spaces(a: str, b: str) -> bool:
    return [line.rstrip() for line in a.rstrip().split("\n")] == [line.rstrip() for line in b.rstrip().split("\n")]


def compare_copy(expected: str, copy: Path, machine: str, agent: str, loose: bool = False) -> dict[str, Any] | None:
    """A finding for one local copy, or None when it matches the doc (exactly, or with loose up to trailing spaces)."""
    if not copy.exists():
        return None  # an agent that doesn't run on this machine has no copy here
    text = copy.read_text(encoding="utf-8")
    if text == expected or (loose and same_ignoring_trailing_spaces(text, expected)):
        return None
    if strip_google_markdown_escapes(text) == expected:
        return {"kind": "escaped", "agent": agent, "machine": machine, "file": str(copy)}
    return {"kind": "content_drift", "agent": agent, "machine": machine, "file": str(copy)}


def write_atomically_keeping_previous(path: Path, text: str) -> None:
    shutil.copy2(path, path.with_name(path.name + ".previous"))
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as tmp:
        tmp.write(text)
    os.chmod(tmp.name, path.stat().st_mode & 0o777)
    os.replace(tmp.name, path)


def check_instructions_export_drift(
    paths: DriftPaths, docs_account: str, run: Runner, apply: bool, masters_check: MastersCheck = check_plain_text_masters
) -> dict[str, Any]:
    try:
        folder_id = json.loads(paths.config.read_text(encoding="utf-8"))["folder_id"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise DriftCheckError(f"can't read folder_id from {paths.config}: {type(error).__name__}: {error}") from error
    files = json.loads(run_nn_gdocs(paths, docs_account, ["list-folder", folder_id], run))["files"]
    findings = find_duplicate_titles(files)
    duplicated = {finding["title"] for finding in findings}
    checked, fixed, unchecked = [], [], []
    for file in sorted(files, key=lambda f: f["name"]):
        title = file["name"]
        if not (title.startswith(INSTRUCTIONS_TITLE_PREFIX) and title.endswith(INSTRUCTIONS_TITLE_SUFFIX)) or title in duplicated:
            continue
        agent = title[len(INSTRUCTIONS_TITLE_PREFIX) : -len(INSTRUCTIONS_TITLE_SUFFIX)]
        if title in MACHINE_FILE_COPIES:
            copies = [(machine, paths.home / relative) for machine, relative in MACHINE_FILE_COPIES[title]]
            unchecked.extend(str(copy) for _, copy in copies if not copy.exists())
        else:
            copies = [("ned-box", paths.ned_box_folder / f"{agent}__instructions.md"), ("mac", paths.mac_folder / f"{agent}__instructions.md")]
        if not any(copy.exists() for _, copy in copies):
            continue
        try:
            with tempfile.TemporaryDirectory() as folder:
                exported = Path(folder) / "export.md"
                run_nn_gdocs(paths, docs_account, ["export", file["id"], "-o", str(exported)], run)
                expected = strip_google_markdown_escapes(exported.read_text(encoding="utf-8"))
                if title in MACHINE_FILE_COPIES:
                    try:
                        expected = body_below_first_rule(expected)
                    except DriftCheckError as error:
                        raise DriftCheckError(f"{title} ({file['id']}): {error}; its copies were left as they were") from error
            if not expected.strip():
                raise DriftCheckError(f"the export of {title} ({file['id']}) is empty, so its copies were left as they were")
        except DriftCheckError as error:
            done = f"; already rewritten: {', '.join(fixed)}" if fixed else ""
            raise DriftCheckError(f"{error}{done}. Rerun once nn-gdocs works; rewriting is safe to repeat.") from error
        checked.append(agent)
        for machine, copy in copies:
            finding = compare_copy(expected, copy, machine, agent, loose=title in MACHINE_FILE_COPIES)
            if finding is None:
                continue
            findings.append(finding)
            if apply and machine == "ned-box":
                write_atomically_keeping_previous(copy, expected)
                fixed.append(str(copy))
    masters_errors = []
    for repo, root in paths.main_checkouts.items():
        try:
            masters = masters_check(repo, root, MastersPaths(home=paths.home), docs_account, run)
            findings.extend(
                {"kind": "plain_text_master_drift", "machine": "ned-box", "repo": repo, "file": str(root / relative)} for relative in masters["files"]
            )
        except PlainTextMastersError as error:  # keep every finding above; the run still ends in error
            masters_errors.append(f"plain_text_masters_export --check --repo {repo} failed, so {repo}'s plain-text master files went unchecked: {error}")
    reasons = [_finding_reason(finding, apply) for finding in findings] + masters_errors
    return {
        "output_state": "error" if masters_errors else "drift" if findings else "clean",
        "dry_run": not apply,
        "changed": bool(fixed),
        "checked_agents": checked,
        "unchecked": unchecked,
        "findings": findings,
        "fixed": fixed,
        "reasons": reasons,
    }


def _finding_reason(finding: dict[str, Any], apply: bool) -> str:
    if finding["kind"] == "plain_text_master_drift":
        return (
            f"{finding['file']} differs from its plain-text master. Compare the doc's last edit with the file's git log: if "
            f"the master is newer, run 'uv run --project ~/NN python -m nn.gdocs.plain_text_masters_export --repo {finding['repo']}' from a worktree of {finding['repo']} and open a PR; if "
            "the file is newer (a merged change that never reached the doc), copy the file's text into the master below its rule. "
            "--apply never touches it"
        )
    if finding["kind"] == "duplicate_title":
        return f"{len(finding['doc_ids'])} docs share the title {finding['title']!r} ({', '.join(finding['doc_ids'])}); look them up by ID, and ask nn-leader to have the stale one trashed"
    what = "differs from its Google Doc" if finding["kind"] == "content_drift" else "matches its Google Doc but still holds Google's Markdown escapes"
    title = f"{INSTRUCTIONS_TITLE_PREFIX}{finding['agent']}{INSTRUCTIONS_TITLE_SUFFIX}"
    if finding["machine"] == "mac" and title in MACHINE_FILE_COPIES:
        return (
            f"Mac copy {finding['file']} of {title} {what}; nn-leader re-exports the doc's body (below its first horizontal "
            "rule, escapes stripped) to the real file on the Mac, which the Mac then pushes here"
        )
    if finding["machine"] == "mac":
        return f"Mac copy of {finding['agent']}'s instructions {what}; nn-leader re-exports it on the Mac with escapes stripped"
    action = "rewritten from the doc (old copy kept as .previous)" if apply else "rerun with --apply to rewrite it from the doc"
    return f"ned-box copy {finding['file']} {what}; {action}. A running session keeps its old instructions until restarted."


def run_instructions_export_drift_check_cli(
    argv: list[str] | None = None,
    paths: DriftPaths | None = None,
    run: Runner = subprocess.run,
    hostname: Callable[[], str] = socket.gethostname,
    masters_check: MastersCheck = check_plain_text_masters,
) -> int:
    parser = argparse.ArgumentParser(
        prog="uv run python -m nn.maintenance.instructions_export_drift_check",
        description=(
            "Compare each named agent's exported instructions (ned-box and Mac copies), and the CLAUDE.md, GEMINI.md and "
            "codex AGENTS.md copies, with their Google Docs, and flag duplicate titles in the NN folder. Exit 0 if every copy matches, 1 if anything drifted, 2 if it could not check."
        ),
        allow_abbrev=False,
    )
    parser.add_argument("--docs-account", default="claude", help="the Google Docs account that reads (default claude)")
    parser.add_argument("--apply", action="store_true", help="rewrite drifted or escaped ned-box copies from their docs")
    args = parser.parse_args(argv)
    host = hostname().split(".")[0].lower()
    if host != NED_BOX_HOSTNAME:
        reason = (
            f"this runs only on {NED_BOX_HOSTNAME}, not {host!r}: its paths are ned-box's (the Mac's copies arrive through "
            "mac-state), so here it would check, and with --apply overwrite, the wrong files. Run it on ned-box."
        )
        sys.stderr.write(f"{_TOOL_NAME}: {reason}\n")
        print(json.dumps({"output_state": "error", "reasons": [reason]}))
        return 2
    try:
        result = check_instructions_export_drift(paths or DriftPaths(), args.docs_account, run, args.apply, masters_check)
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"{_TOOL_NAME}: {exc}\n")
        print(json.dumps({"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}))
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if result["output_state"] == "error":
        sys.stderr.write(f"{_TOOL_NAME}: {result['reasons'][-1]}\n")
        return 2
    return 1 if result["findings"] else 0


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.maintenance.instructions_export_drift_check\n")
    sys.exit(2)
