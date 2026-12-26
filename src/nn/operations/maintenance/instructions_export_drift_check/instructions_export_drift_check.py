"""Check that each named agent's exported instructions match its Google Doc, and flag duplicate titles in the NN folder.

Every "NAME__instructions" doc in the NN folder is exported to ~/.config/nn-agents/NAME__instructions.md on ned-box
(the agent's system prompt) and, for Mac agents, to the Mac's copy, which the Mac pushes to ned-box's
~/.local/state/nn-agents/mac-state/instructions/. For each doc this exports the accepted text (pending suggestions
left out), strips Google's Markdown escapes as named_agent_create does, and compares it with each local copy:

- content_drift: the copy's text differs from the doc's, so the agent runs on old instructions.
- escaped: the copy matches but still holds Google's escapes (\\~/, \\_\\_), which an agent may copy into commands.
- duplicate_title: two docs in the NN folder share a title, so a lookup by title picks one at random.
- duplicate_agent: two __instructions docs with different titles map to one agent (say "x__instructions" and
  "Old — x__instructions"), so neither is compared and --apply leaves that agent's copies alone.
- orphan_copy: a NAME__instructions.md copy (ned-box or Mac) with no NAME__instructions doc, so nobody can review it.
- worktree_behind_main: a ~/NN-worktrees/* worktree whose AGENTS.md, CLAUDE.md, GEMINI.md or skills are behind its repo's
  main, so the agent working there loads old rules (see worktree_instructions.py). Never rewritten here. A parked
  agent's worktree that named_agent_start will move to main is left out. A folder that
  isn't a git worktree is listed under "unchecked"; a git failure in a real worktree ends the run in error (exit 2),
  keeping every finding.

A title may carry a label before the agent's name: trial_, as in "trial_nn-lifecycle-trial__instructions", or one that
ends in " — ". The agent is the part after it. A title from before the renaming, with "NN " in front or a tool-level file's or skill's
old name, counts as its new title (current_title), and so does a link that still shows it. An __instructions doc with no copy on either machine, and no plain-text master entry,
is listed under "unmapped", so a doc nothing exports is seen rather than silently skipped.

The tool-level instruction files have masters too (NN Agent Instructions §5), each mapped to its copy in
MACHINE_FILE_COPIES: ned-box's ~/.claude/CLAUDE.md and ~/.codex/AGENTS.md, and the Mac's ~/.claude/CLAUDE.md, agy's GEMINI.md and codex's
AGENTS.md, whose copies the Mac pushes to mac-state/instructions/ under the names below. Such a copy holds only the
doc's body (below its first horizontal rule), and trailing spaces on a line don't count as drift. A mapped copy that
isn't there yet is listed under "unchecked", not as a finding.

It also runs plain_text_masters_export --check against ned-box's main checkout of NN (~/NN): each prompt, skill or tool-instructions file that differs from its plain-text master is a
plain_text_master_drift finding. --apply never rewrites
those, since they reach main only through a reviewed PR.

It also checks that agent_instructions__AA section 5 links every named agent's, tool-level and plain-text master, and
AGENTS.md's, by its current title, so the user can open each one from there:

- master_not_linked: the page has no link to the master, or the link still shows an old title. Never fixed here.

With --post-new (the daily timer) it posts each finding not seen in the last 7 days, and not fixed by --apply, to
maintenance_manager in a message, keeping keys in ~/.local/state/nn-agents/maintenance_manager/; a failed post
is retried by the next run.

With --apply it rewrites each drifted or escaped copy on the machine it runs on (atomically, keeping the old file as
.previous), never another machine's.

It runs on ned-box (found by hostname) or on the Mac (found by sys.platform darwin), and refuses any other host, whose
paths it doesn't know. On the Mac it runs only the copy comparison, against the Mac's own files: each agent's
~/.config/nn-agents/NAME__instructions.md, ~/.claude/CLAUDE.md (from the Mac master; the ned-box master maps to nothing
there), ~/.gemini/config/GEMINI.md and ~/.codex/AGENTS.md. It skips mac-state, orphans, unmapped docs, worktrees and
plain-text masters, which ned-box checks, and refuses --post-new: ned-box stays the one reporter, seeing the Mac's
copies through mac-state. A launchd job (nn-instructions-drift-check.plist) runs it daily with --apply before ned-box's
run, so ned-box reports a Mac copy only when that job didn't fix it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.named_agent_instructions_export import strip_google_markdown_escapes
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.operations.maintenance.instructions_export_drift_check.worktree_instructions import find_behind_worktrees
from nn.PIA.prose_info.plain_text_masters_export.plain_text_masters_export import (
    OLD_MASTER_TITLES,
    PLAIN_TEXT_MASTERS,
    MastersPaths,
    PlainTextMastersError,
    export_plain_text_masters,
)

_TOOL_NAME = "instructions_export_drift_check"
OLD_TITLE_PREFIX = "NN "
OLD_TRIAL_TITLE_PREFIX = "NN Test — "
TRIAL_TITLE_PREFIX = "trial_"
INSTRUCTIONS_TITLE_SUFFIX = "__instructions"
TITLE_LABEL_SEPARATOR = " — "
COPY_SUFFIX = "__instructions.md"
SENDER = "instructions-drift-check"
RECIPIENT = "maintenance_manager"
SEEN_KEEP = timedelta(days=7)  # a finding still open after this is posted again
NN_GDOCS_TIMEOUT_S = 120
MASTERS_PAGE_TITLE = "agent_instructions__AA"
MASTERS_SECTION_HEADING = "Every Instruction Has a Google Doc Master"  # the page's section that links every master
AGENTS_MD_TITLE = "AGENTS"  # AGENTS.md's master, which docs_export exports
MASTERS_SECTION_RE = re.compile(rf"^## [^\n]*{MASTERS_SECTION_HEADING}[ \t]*$(.*?)(?=^##? |\Z)", re.MULTILINE | re.DOTALL)
DOC_LINK_RE = re.compile(r"\[([^\[\]\n]+)\]\(https://docs\.google\.com/document/(?:u/\d+/)?d/([\w-]+)(?:[/?#][^\s()]*)?\)")

NED_BOX = "ned-box"
MAC = "mac"

# title -> (machine, path relative to home on ned-box) for each master that isn't a named agent's instructions
MACHINE_FILE_COPIES: dict[str, list[tuple[str, str]]] = {
    "ned_box_claude__instructions": [("ned-box", ".claude/CLAUDE.md")],
    "mac_claude__instructions": [("mac", ".local/state/nn-agents/mac-state/instructions/claude-CLAUDE.md")],
    "agy__instructions": [("mac", ".local/state/nn-agents/mac-state/instructions/gemini-GEMINI.md")],
    "codex__instructions": [
        ("mac", ".local/state/nn-agents/mac-state/instructions/codex-AGENTS.md"),
        ("ned-box", ".codex/AGENTS.md"),
    ],
}
# the same masters, mapped to the Mac's own files (relative to its home) when the check runs there
MAC_MACHINE_FILE_COPIES: dict[str, list[tuple[str, str]]] = {
    "ned_box_claude__instructions": [],  # never the Mac's ~/.claude/CLAUDE.md, which has its own master
    "mac_claude__instructions": [(MAC, ".claude/CLAUDE.md")],
    "agy__instructions": [(MAC, ".gemini/config/GEMINI.md")],
    "codex__instructions": [(MAC, ".codex/AGENTS.md")],
}
OLD_MACHINE_FILE_TITLES = {
    "ned_box_claude__instructions": "NN ned-box Claude CLAUDE.md__instructions",
    "mac_claude__instructions": "NN Mac Claude CLAUDE.md__instructions",
    "agy__instructions": "NN agy GEMINI.md__instructions",
    "codex__instructions": "NN Mac Codex AGENTS.md__instructions",
}
# old title -> new title, for each master whose new title isn't just the old one without "NN "
NEW_TITLES = {old: new for new, old in (OLD_MACHINE_FILE_TITLES | OLD_MASTER_TITLES).items()}
MAC_JOB_LOG = "~/.local/state/nn-agents/instructions-drift-check.log"  # nn-instructions-drift-check.plist writes it
MACHINE_FILE_COPIES_BY_MACHINE = {NED_BOX: MACHINE_FILE_COPIES, MAC: MAC_MACHINE_FILE_COPIES}

Runner = Callable[..., subprocess.CompletedProcess]
MastersCheck = Callable[[Path, MastersPaths, str, Runner], dict[str, Any]]


def check_plain_text_masters(repo_root: Path, paths: MastersPaths, docs_account: str, run: Runner) -> dict[str, Any]:
    return export_plain_text_masters(repo_root, paths, docs_account, run, check=True)


NED_BOX_HOSTNAME = "ned-box"


def find_local_machine(hostname: str, platform: str) -> str | None:
    """ned-box by hostname, the Mac by platform (its hostname holds a personal name, so it stays out of the repo), else None."""
    if hostname.split(".")[0].lower() == NED_BOX_HOSTNAME:
        return NED_BOX
    return MAC if platform == "darwin" else None


class DriftCheckError(RuntimeError):
    def __init__(self, message: str, fixed: list[str] | None = None) -> None:
        super().__init__(message)
        self.fixed = fixed or []  # copies --apply rewrote before the check stopped


@dataclass
class DriftPaths:
    home: Path = field(default_factory=Path.home)

    @property
    def config(self) -> Path:
        return self.home / ".config" / "nn-agents" / "nn-agents.json"

    @property
    def ned_box_folder(self) -> Path:
        """Each agent's exported NAME__instructions.md; the same path holds the Mac's own copies when run there."""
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
    def worktrees_folder(self) -> Path:
        return self.home / "NN-worktrees"

    @property
    def seen_file(self) -> Path:
        return self.home / ".local" / "state" / "nn-agents" / "maintenance_manager" / "instructions-drift-seen.json"


def agent_name_from_title(title: str) -> str:
    """The agent (or tool-level file or skill) that an __instructions doc is for."""
    name = current_title(title).removesuffix(INSTRUCTIONS_TITLE_SUFFIX).rsplit(TITLE_LABEL_SEPARATOR, 1)[-1]
    return name.removeprefix(OLD_TITLE_PREFIX).removeprefix(TRIAL_TITLE_PREFIX)


def current_title(title: str) -> str:
    """The new title of a doc that may still have its old one."""
    if title in NEW_TITLES:
        return NEW_TITLES[title]
    if title.startswith(OLD_TRIAL_TITLE_PREFIX):
        return TRIAL_TITLE_PREFIX + title.removeprefix(OLD_TRIAL_TITLE_PREFIX).removeprefix(OLD_TITLE_PREFIX)
    return title.removeprefix(OLD_TITLE_PREFIX)


def is_instructions_title(title: str) -> bool:
    return title.endswith(INSTRUCTIONS_TITLE_SUFFIX)


def is_labeled_title(title: str) -> bool:
    return TITLE_LABEL_SEPARATOR in title or title.startswith(TRIAL_TITLE_PREFIX)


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


def find_unlinked_masters(paths: DriftPaths, docs_account: str, files: list[dict[str, Any]], duplicated: set[str], run: Runner) -> list[dict[str, Any]]:
    """Each master that MASTERS_PAGE_TITLE's masters section doesn't link under its title, new or old.

    Skips a labeled trial agent's doc, which needs no link, and duplicated titles, whose stale doc is reported already."""
    page_ids = [file["id"] for file in files if file["name"] == MASTERS_PAGE_TITLE]
    if len(page_ids) != 1:
        raise DriftCheckError(f"the NN folder has {len(page_ids)} docs titled {MASTERS_PAGE_TITLE}, not 1")
    text = json.loads(run_nn_gdocs(paths, docs_account, ["read", page_ids[0], "--link_addresses"], run))["text"]
    section = MASTERS_SECTION_RE.search(text)
    if not section:
        raise DriftCheckError(f"it has no level-2 heading that ends in {MASTERS_SECTION_HEADING!r}; if it was renamed, update MASTERS_SECTION_HEADING")
    linked = {(current_title(title), doc_id) for title, doc_id in DOC_LINK_RE.findall(section[1])}
    return [
        {"kind": "master_not_linked", "title": file["name"], "doc_ids": [file["id"]]}
        for file in sorted(files, key=lambda f: f["name"])
        if (is_instructions_title(file["name"]) or file["name"] == AGENTS_MD_TITLE or current_title(file["name"]) in PLAIN_TEXT_MASTERS)
        and not is_labeled_title(file["name"])
        and file["name"] not in duplicated
        and (current_title(file["name"]), file["id"]) not in linked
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
    kind = "escaped" if strip_google_markdown_escapes(text) == expected else "content_drift"
    # doc_digest tells a new doc edit from the drift already reported, so --post-new posts it again
    return {"kind": kind, "agent": agent, "machine": machine, "file": str(copy), "doc_digest": hashlib.sha256(expected.encode()).hexdigest()[:12]}


def find_orphan_copies(paths: DriftPaths, agents: set[str]) -> list[dict[str, Any]]:
    """Exported NAME__instructions.md copies whose agent has no instructions doc."""
    found = []
    for machine, folder in (("ned-box", paths.ned_box_folder), ("mac", paths.mac_folder)):
        for copy in sorted(folder.glob(f"*{COPY_SUFFIX}")) if folder.is_dir() else []:
            agent = copy.name[: -len(COPY_SUFFIX)]
            if agent not in agents:
                found.append({"kind": "orphan_copy", "agent": agent, "machine": machine, "file": str(copy)})
    return found


def write_atomically_keeping_previous(path: Path, text: str) -> None:
    shutil.copy2(path, path.with_name(path.name + ".previous"))
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as tmp:
        tmp.write(text)
    os.chmod(tmp.name, path.stat().st_mode & 0o777)
    os.replace(tmp.name, path)


def check_instructions_export_drift(
    paths: DriftPaths,
    docs_account: str,
    run: Runner,
    apply: bool,
    masters_check: MastersCheck = check_plain_text_masters,
    now: datetime | None = None,
    machine: str = NED_BOX,
) -> dict[str, Any]:
    """The check's result on the local machine; any abort is a DriftCheckError carrying the copies --apply already rewrote."""
    fixed: list[str] = []
    try:
        return _check_instructions_export_drift(paths, docs_account, run, apply, masters_check, now, fixed, machine)
    except DriftCheckError as error:
        error.fixed = fixed
        raise
    except Exception as error:
        raise DriftCheckError(f"{type(error).__name__}: {error}", fixed) from error


def agent_copies(paths: DriftPaths, agent: str, machine: str) -> list[tuple[str, Path]]:
    """Where the local machine keeps (or, on ned-box, receives) copies of an agent's instructions, by machine label."""
    own = (machine, paths.ned_box_folder / f"{agent}{COPY_SUFFIX}")
    return [own, (MAC, paths.mac_folder / f"{agent}{COPY_SUFFIX}")] if machine == NED_BOX else [own]


def _check_instructions_export_drift(
    paths: DriftPaths, docs_account: str, run: Runner, apply: bool, masters_check: MastersCheck, now: datetime | None, fixed: list[str], machine: str
) -> dict[str, Any]:
    file_copies = MACHINE_FILE_COPIES_BY_MACHINE[machine]
    try:
        config = json.loads(paths.config.read_text(encoding="utf-8"))
        folder_id = config["folder_id"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise DriftCheckError(f"can't read folder_id from {paths.config}: {type(error).__name__}: {error}") from error
    files = json.loads(run_nn_gdocs(paths, docs_account, ["list-folder", folder_id], run))["files"]
    findings = find_duplicate_titles(files)
    duplicated_titles = {finding["title"] for finding in findings}
    duplicated = set(duplicated_titles)  # plus, below, the titles that map to one agent
    checked, unchecked, unmapped = [], [], []
    titles_by_agent: dict[str, set[str]] = {}
    for file in files:
        if is_instructions_title(file["name"]):
            titles_by_agent.setdefault(agent_name_from_title(file["name"]), set()).add(file["name"])
    agents = {agent for agent in titles_by_agent if agent + INSTRUCTIONS_TITLE_SUFFIX not in MACHINE_FILE_COPIES | PLAIN_TEXT_MASTERS}
    for agent, titles in sorted(titles_by_agent.items()):
        if len(titles) > 1:
            findings.append({"kind": "duplicate_agent", "agent": agent, "titles": sorted(titles)})
            duplicated |= titles
    for file in sorted(files, key=lambda f: f["name"]):
        if not is_instructions_title(file["name"]) or file["name"] in duplicated:
            continue
        title = current_title(file["name"])
        agent = agent_name_from_title(title)
        if title in file_copies:
            copies = [(label, paths.home / relative) for label, relative in file_copies[title]]
            unchecked.extend(str(copy) for _, copy in copies if not copy.exists())
        elif title in PLAIN_TEXT_MASTERS:
            copies = []  # plain_text_masters_export checks its file
        else:
            copies = agent_copies(paths, agent, machine)
        if not any(copy.exists() for _, copy in copies):
            if machine == NED_BOX and title not in MACHINE_FILE_COPIES | PLAIN_TEXT_MASTERS:
                unmapped.append(title)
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
        for label, copy in copies:
            finding = compare_copy(expected, copy, label, agent, loose=title in MACHINE_FILE_COPIES)
            if finding is None:
                continue
            findings.append(finding)
            if apply and label == machine:
                write_atomically_keeping_previous(copy, expected)
                fixed.append(str(copy))
    if machine == MAC:  # orphans, worktrees and plain-text masters are checked on ned-box
        return _result(findings, [], apply, fixed, checked, unchecked, unmapped, machine)
    findings.extend(find_orphan_copies(paths, agents))
    worktree_findings, worktrees_unchecked, worktree_errors = find_behind_worktrees(
        paths.worktrees_folder, run, now or datetime.now(UTC), config.get("agents", {})
    )
    findings.extend(worktree_findings)
    unchecked.extend(worktrees_unchecked)
    errors = [f"git failed in worktree {error}, so its instruction files went unchecked" for error in worktree_errors]
    try:
        findings.extend(find_unlinked_masters(paths, docs_account, files, duplicated_titles, run))
    except (DriftCheckError, ValueError, KeyError) as error:  # keep every finding above; the run still ends in error
        errors.append(f"the links in {MASTERS_PAGE_TITLE} went unchecked: {type(error).__name__}: {error}")
    root = paths.nn_main_checkout
    try:
        masters = masters_check(root, MastersPaths(home=paths.home), docs_account, run)
        digests = masters.get("master_digests", {})
        findings.extend(
            {"kind": "plain_text_master_drift", "machine": "ned-box", "file": str(root / relative), "doc_digest": digests.get(relative, "")}
            for relative in masters["files"]
        )
    except PlainTextMastersError as error:  # keep every finding above; the run still ends in error
        errors.append(f"plain_text_masters_export --check failed, so the plain-text master files went unchecked: {error}")
    return _result(findings, errors, apply, fixed, checked, unchecked, unmapped, machine)


def _result(
    findings: list[dict[str, Any]],
    errors: list[str],
    apply: bool,
    fixed: list[str],
    checked: list[str],
    unchecked: list[str],
    unmapped: list[str],
    machine: str,
) -> dict[str, Any]:
    reasons = [_finding_reason(finding, apply, machine) for finding in findings] + errors
    return {
        "output_state": "error" if errors else "drift" if findings else "clean",
        "dry_run": not apply,
        "changed": bool(fixed),
        "checked_agents": checked,
        "unchecked": unchecked,
        "unmapped": unmapped,
        "findings": findings,
        "fixed": fixed,
        "reasons": reasons,
    }


def _finding_reason(finding: dict[str, Any], apply: bool, local_machine: str = NED_BOX) -> str:
    if finding["kind"] == "plain_text_master_drift":
        return (
            f"{finding['file']} differs from its plain-text master. Compare the doc's last edit with the file's git log: if "
            f"the master is newer, run 'uv run --project ~/NN python -m nn.PIA.prose_info.plain_text_masters_export' from an NN worktree and open a PR; if "
            "the file is newer (a merged change that never reached the doc), copy the file's text into the master below its rule. "
            "--apply never touches it"
        )
    if finding["kind"] == "master_not_linked":
        return (
            f"{MASTERS_PAGE_TITLE} section 5 doesn't link {finding['title']!r} ({finding['doc_ids'][0]}) under that title; "
            "agent_instructions_manager: add the link, or correct its text if the doc was renamed"
        )
    if finding["kind"] == "worktree_behind_main":
        return (
            f"worktree {finding['file']} ({finding['branch']}) has {', '.join(finding['paths'])} behind origin/main, so the agent "
            f"there loads old rules; {finding['agent']}: merge origin/main into your branch (or, if detached, check out "
            "origin/main), then restart your session, which keeps the old text until then. Never rewritten here"
        )
    if finding["kind"] == "orphan_copy":
        where = "on ned-box" if finding["machine"] == "ned-box" else "pushed from the Mac"
        return (
            f"{finding['file']} ({where}) has no {finding['agent']}__instructions doc, so nobody can review it; give it a doc "
            "in the NN folder or delete the copy (on the Mac, nn-leader deletes ~/.config/nn-agents/ copies)"
        )
    if finding["kind"] == "duplicate_agent":
        return f"{' and '.join(repr(title) for title in finding['titles'])} both map to {finding['agent']}, so its copies were left alone; ask nn-leader to have the stale doc trashed or renamed"
    if finding["kind"] == "duplicate_title":
        return f"{len(finding['doc_ids'])} docs share the title {finding['title']!r} ({', '.join(finding['doc_ids'])}); look them up by ID, and ask nn-leader to have the stale one trashed"
    what = "differs from its Google Doc" if finding["kind"] == "content_drift" else "matches its Google Doc but still holds Google's Markdown escapes"
    title = f"{finding['agent']}{INSTRUCTIONS_TITLE_SUFFIX}"
    if finding["machine"] != local_machine and title in MACHINE_FILE_COPIES:
        return (
            f"Mac copy {finding['file']} of {title} {what}; the Mac's daily drift-check job (07:20) should have rewritten the "
            f"real file from the doc's body, so nn-leader checks {MAC_JOB_LOG} on the Mac for why it didn't, then re-exports "
            "the doc's body (below its first horizontal rule, escapes stripped) to the real file there"
        )
    if finding["machine"] != local_machine:
        return (
            f"Mac copy of {finding['agent']}'s instructions {what}; the Mac's daily drift-check job (07:20) should have rewritten "
            f"it, so nn-leader checks {MAC_JOB_LOG} on the Mac for why it didn't; then nn-leader re-exports it on the Mac with escapes stripped"
        )
    action = "rewritten from the doc (old copy kept as .previous)" if apply else "rerun with --apply to rewrite it from the doc"
    where = "ned-box" if local_machine == NED_BOX else "Mac"
    return f"{where} copy {finding['file']} {what}; {action}. A running session keeps its old instructions until restarted."


def finding_key(finding: dict[str, Any]) -> str:
    detail = finding.get("doc_digest") or finding.get("main_change") or ",".join(finding.get("paths") or finding.get("doc_ids") or finding.get("titles") or [])
    return "|".join((finding["kind"], finding.get("file") or finding.get("title") or finding.get("agent", ""), detail))


def read_seen(path: Path, now: datetime) -> dict[str, str]:
    """Posted finding keys and when each was posted, dropping those older than SEEN_KEEP."""
    if not path.exists():
        return {}
    try:
        seen = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise DriftCheckError(f"{path} is not valid JSON ({error}); delete it to start fresh (open findings are then posted once more)") from error
    if not isinstance(seen, dict):
        raise DriftCheckError(f"{path} is not a JSON object; delete it to start fresh (open findings are then posted once more)")
    return {key: when for key, when in seen.items() if now - datetime.fromisoformat(when) < SEEN_KEEP}


def post_new_findings(result: dict[str, Any], paths: DriftPaths, run: Runner, now: datetime) -> list[str]:
    """Post findings not seen within SEEN_KEEP (and not fixed by --apply), and the check's own errors, to
    maintenance_manager; return their keys."""
    seen = read_seen(paths.seen_file, now)
    findings = result["findings"]
    keyed = [(finding_key(finding), reason) for finding, reason in zip(findings, result["reasons"], strict=False) if finding.get("file") not in result["fixed"]]
    keyed += [(f"error|{reason}", f"Check error: {reason}") for reason in result["reasons"][len(findings) :]]
    new = [(key, reason) for key, reason in keyed if key not in seen]
    if new:
        lines = [f"New instructions drift ({len(new)}); route each to its owner:"] + [f"- {reason}" for _, reason in new]
        outcome = run_send_named_agent_message(SENDER, RECIPIENT, "\n".join(lines), run)
        if not outcome.reached:
            raise DriftCheckError(outcome.problem)
    seen.update({key: now.isoformat() for key, _ in new})
    paths.seen_file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=paths.seen_file.parent, delete=False, encoding="utf-8") as tmp:
        tmp.write(json.dumps(seen, indent=2))
    os.replace(tmp.name, paths.seen_file)
    return [key for key, _ in new]


def run_instructions_export_drift_check_cli(
    argv: list[str] | None = None,
    paths: DriftPaths | None = None,
    run: Runner = subprocess.run,
    hostname: Callable[[], str] = socket.gethostname,
    platform: Callable[[], str] = lambda: sys.platform,
    masters_check: MastersCheck = check_plain_text_masters,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    parser = argparse.ArgumentParser(
        prog="uv run python -m nn.operations.maintenance.instructions_export_drift_check",
        description=(
            "Compare each named agent's exported instructions, and the CLAUDE.md, GEMINI.md and codex AGENTS.md copies, with "
            "their Google Docs, and flag duplicate titles in the NN folder and masters that agent_instructions__AA doesn't link. On ned-box it checks ned-box's copies and the Mac's "
            "pushed ones; on the Mac, only the Mac's own copies. Exit 0 if there are no findings, 1 if there are any, 2 if it could not check."
        ),
        allow_abbrev=False,
    )
    parser.add_argument("--docs-account", default="claude", help="the Google Docs account that reads (default claude)")
    parser.add_argument("--apply", action="store_true", help="rewrite drifted or escaped copies on this machine from their docs (never another machine's)")
    parser.add_argument("--post-new", action="store_true", help="post findings not posted in the last 7 days to maintenance_manager (the daily timer)")
    args = parser.parse_args(argv)
    host = hostname().split(".")[0].lower()
    machine = find_local_machine(host, platform())
    reason = None
    if machine is None:
        reason = (
            f"this runs only on {NED_BOX_HOSTNAME} or the Mac, not {host!r}: it knows only their paths, so here it would "
            "check, and with --apply overwrite, the wrong files."
        )
    elif machine == MAC and args.post_new:
        reason = "--post-new runs only on ned-box, the one reporter (it sees the Mac's copies through mac-state); on the Mac use --apply alone."
    if reason:
        sys.stderr.write(f"{_TOOL_NAME}: {reason}\n")
        print(json.dumps({"output_state": "error", "reasons": [reason]}))
        return 2
    paths = paths or DriftPaths()
    try:
        started = now()
        result = check_instructions_export_drift(paths, args.docs_account, run, args.apply, masters_check, started, machine)
    except Exception as exc:  # noqa: BLE001 -- an aborted check is still posted under --post-new, so the timer is heard
        fixed = exc.fixed if isinstance(exc, DriftCheckError) else []  # check_instructions_export_drift raises only DriftCheckError
        result = {
            "output_state": "error",
            "dry_run": not args.apply,
            "changed": bool(fixed),
            "findings": [],
            "fixed": fixed,
            "reasons": [f"{type(exc).__name__}: {exc}"],
        }
    if args.post_new:
        result["dry_run"] = False
        try:
            result["posted"] = post_new_findings(result, paths, run, started)
            result["changed"] = result["changed"] or bool(result["posted"])
        except Exception as exc:  # noqa: BLE001 -- keep what the check did (fixed copies) in the output
            result["output_state"] = "error"
            result["reasons"].append(f"couldn't post new findings ({type(exc).__name__}: {exc}); the next run retries")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if result["output_state"] == "error":
        sys.stderr.write(f"{_TOOL_NAME}: {result['reasons'][-1]}\n")
        return 2
    return 1 if result["findings"] else 0


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.instructions_export_drift_check\n")
    sys.exit(2)
