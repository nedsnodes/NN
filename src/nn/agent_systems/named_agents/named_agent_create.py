"""Create a named NN agent end to end, then start it.

Usage (from any folder):
    uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_create NAME GITHUB_ACCOUNT [--instructions-md FILE]

--instructions-md is needed only when the instructions doc doesn't exist yet.

Runs the steps of "How to Create a Named Agent" in NN Named Agent Lifecycle__hld,
skipping each one already done, so a run that stopped partway can simply be run
again:
  1. vets NAME: SYSTEM_manager, SYSTEM_expert or SYSTEM_tester, where SYSTEM is the name of the system's __AA page (tools_manager for tools__AA),
     optionally followed by _N, or an older AREA-leader, AREA-manager, AREA-expert or AREA-tester name,
     optionally followed by -N (NN Agents Roster); with --trial, any plain word containing
     "trial", for throwaway test agents;
  2. checks identities: the account's token signs in as GITHUB_ACCOUNT, and the
     Docs account can list the NN Drive folder (IDs from
     ~/.config/nn-agents/nn-agents.json);
  3. checks NAME has a row in NN Agents Roster (skipped with --trial). The Roster
     takes only Suggested Edits, so the tool never adds the row itself;
  4. adds the worktree ~/NN-worktrees/NAME on detached origin/main and runs uv sync;
  5. creates "NN NAME__handoff" (Status: parked, cursor at the newest
     scratchpad entry, so the new agent doesn't replay old history);
  6. creates "NN NAME__instructions" ("NN Test — NN NAME__instructions" with --trial) from FILE, with CHECKPOINT-DOC-ID and
     SCRATCHPAD-ID replaced by the real IDs;
  7. exports the instructions doc to ~/.config/nn-agents/NAME__instructions.md
     (accepted text only, never pending suggestions, with Google's Markdown
     backslash escapes such as \\~ and \\_ stripped), replacing the file atomically;
  8. runs named_agent_start NAME GITHUB_ACCOUNT (skipped with --no-start), which
     also sets the worktree's git author.
An existing doc with the same title is reused and never overwritten, so FILE
is only read when the instructions doc doesn't exist yet. To change an existing
agent's instructions, edit the Drive doc and run this again: step 7 refreshes
the export.

Output is one JSON object on stdout: output_state "created" (exit 0; every step
done or already done), "not_in_roster" (exit 1; nothing written) or "error"
(exit 2), with the steps done, skipped and planned, so a caller knows where a
failed run stopped. --dry-run reads everything and writes nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import NoReturn

from nn.agent_systems.named_agents.named_agent_park import (
    NAMED_AGENT_PARK_HELPER_SUFFIX,
    SCRATCHPAD_ENTRY_HEADER_PATTERN,
    NamedAgentParkError,
    NamedAgentParkPaths,
    absolute_path,
    read_named_agent_park_config,
    run_nn_gdocs_json,
    with_config,
)
from nn.agent_systems.named_agents.named_agent_scratchpad_entries import HANDOFF_DOC_TITLE_TEMPLATE, PREVIOUS_HANDOFF_DOC_TITLE_TEMPLATE
from nn.agent_systems.named_agents.named_agent_start import (
    NamedAgentAlreadyRunningError,
    NamedAgentStartError,
    check_named_agent_start_argument,
    start_named_agent,
)
from nn.agent_systems.named_agents.named_agent_worktree_git_author_write import (
    NamedAgentWorktreeGitAuthorError,
    fetch_github_account_id,
)

NAMED_AGENT_CREATE_TOOL_NAME = "named_agent_create"
NAMED_AGENT_CREATE_MODULE = "nn.agent_systems.named_agents.named_agent_create"
NAMED_AGENT_CREATE_COMMAND = f"uv run --project ~/NN python -m {NAMED_AGENT_CREATE_MODULE}"
NAMED_AGENT_CREATE_EXIT_CODES = {"created": 0, "not_in_roster": 1}
NAMED_AGENT_NAME_PATTERN = re.compile(
    r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*_(?:manager|expert|tester)(?:_\d+)?|[a-z][a-z0-9]*(?:-[a-z0-9]+)*-(?:leader|manager|expert|tester)(?:-\d+)?"
)
NAMED_AGENT_TRIAL_NAME_MARK = "trial"
NAMED_AGENTS_ROSTER_TITLE = "NN Agents Roster"
INSTRUCTIONS_DOC_TITLE_TEMPLATE = "NN {name}__instructions"
# Marks a trial's instructions doc as throwaway. The checkpoint doc keeps its plain title, which park and the resume daemon look up.
TRIAL_DOC_TITLE_PREFIX = "NN Test — "
INSTRUCTIONS_CHECKPOINT_DOC_ID_PLACEHOLDER = "CHECKPOINT-DOC-ID"
INSTRUCTIONS_SCRATCHPAD_ID_PLACEHOLDER = "SCRATCHPAD-ID"
GIT_COMMAND_TIMEOUT_S = 120
# Google's Markdown export escapes punctuation in prose (\~/, \_\_, \[); an agent may copy those literally from its instructions.
# Code spans and fenced blocks are left as they are: their backslashes are meant.
GOOGLE_MARKDOWN_ESCAPE_PATTERN = re.compile(r"\\([!-/:-@\[-`{-~])")
MARKDOWN_CODE_SPAN_PATTERN = re.compile(r"(`+)(?:(?!\1).)+?\1")
MARKDOWN_FENCE_PATTERN = re.compile(r"^\s*(```|~~~)")
UV_SYNC_TIMEOUT_S = 600
CHECKPOINT_DOC_MARKDOWN_TEMPLATE = """Parent: NN Agents Roster · Owner: {name} · Status: #placeholder · #edit (Drive only; never exported to Git) · #last-edit: {date}

Last updated: {timestamp} · Status: parked · Wake on: any scratchpad entry addressed to {name} · Last scratchpad entry handled: {cursor}

## 0. First Actions on Waking

Follow the Start-Up Steps in your instructions.

## 1. Work in Flight

None yet.
"""

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class NamedAgentCreatePaths(NamedAgentParkPaths):
    """named_agent_park's paths plus the main NN checkout the worktree is added from."""

    repo: Path = field(default_factory=lambda: Path.home() / "NN")


class NamedAgentCreateError(Exception):
    """An input or a called program was unusable, so creation stopped; the message says what to do."""


class NamedAgentNotInRosterError(Exception):
    """NAME has no row in NN Agents Roster, so nothing was created on purpose."""


@dataclass
class NamedAgentCreateProgress:
    """What the run did, skipped and (with dry_run) would do, kept up to date so a failure can report it."""

    done: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    planned: list[str] = field(default_factory=list)
    checkpoint_doc_id: str | None = None
    instructions_doc_id: str | None = None
    warnings: list[str] = field(default_factory=list)


def check_named_agent_name(name: str, *, trial: bool) -> None:
    check_named_agent_start_argument(name)
    if name.endswith(NAMED_AGENT_PARK_HELPER_SUFFIX):
        raise ValueError(f"{name!r} ends with {NAMED_AGENT_PARK_HELPER_SUFFIX!r}, which marks named_agent_park's helper sessions; choose another name.")
    if trial:
        if NAMED_AGENT_TRIAL_NAME_MARK not in name:
            raise ValueError(f"{name!r} is a trial agent, so its name must contain {NAMED_AGENT_TRIAL_NAME_MARK!r} (for example nn-create-trial).")
    elif not NAMED_AGENT_NAME_PATTERN.fullmatch(name):
        raise ValueError(
            f"{name!r} isn't a roster name: use SYSTEM_manager, SYSTEM_expert or SYSTEM_tester in lowercase, where SYSTEM is the name of the system's __AA page "
            "(tools_manager for tools__AA), optionally followed by _N (NN Agents Roster). For a throwaway test agent, pass --trial."
        )


def run_named_agent_create_command(command: list[str], run: Runner, *, cwd: Path | None = None, timeout: float = GIT_COMMAND_TIMEOUT_S) -> None:
    try:
        done = run(command, capture_output=True, text=True, cwd=cwd, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NamedAgentCreateError(f"{' '.join(command)} failed to run: {error}") from error
    if done.returncode != 0:
        raise NamedAgentCreateError(f"{' '.join(command)} exited {done.returncode}: {done.stderr.strip()[-300:]}")


def nn_gdocs(paths: NamedAgentCreatePaths, docs_account: str, arguments: list[str], run: Runner) -> dict:
    try:
        return run_nn_gdocs_json(paths, docs_account, arguments, run)
    except NamedAgentParkError as error:
        raise NamedAgentCreateError(str(error)) from error


def find_doc_id_by_title(files: list[dict], title: str, folder_id: str, *, previous_title: str | None = None) -> str | None:
    titles = [title] if previous_title is None else [title, previous_title]
    ids = [f["id"] for f in files if f.get("name") in titles]
    if len(ids) > 1:
        raise NamedAgentCreateError(
            f"found {len(ids)} docs titled {' or '.join(map(repr, titles))} in folder {folder_id}; expected at most one. "
            "Trash the extra one in Drive (keep the one other docs link to), then run this again."
        )
    return ids[0] if ids else None


def find_newest_scratchpad_header(text: str) -> str:
    headers = [match.group("header") for line in text.splitlines() if (match := SCRATCHPAD_ENTRY_HEADER_PATTERN.match(line.strip()))]
    if not headers:
        raise NamedAgentCreateError("the scratchpad has no dated entry header, so the new agent's cursor can't be set; check the scratchpad ID in the config")
    return headers[-1]


def roster_has_row(roster_text: str, name: str) -> bool:
    return any(re.match(rf"\|\s*{re.escape(name)}\s*\|", line.strip()) for line in roster_text.splitlines())


def strip_google_markdown_escapes(text: str) -> str:
    """Remove Google's punctuation escapes from prose, keeping code spans and fenced code blocks exactly as exported."""
    lines = []
    in_fence = False
    for line in text.splitlines(keepends=True):
        if MARKDOWN_FENCE_PATTERN.match(line):
            in_fence = not in_fence
        if in_fence or MARKDOWN_FENCE_PATTERN.match(line):
            lines.append(line)
            continue
        pieces, end = [], 0
        for span in MARKDOWN_CODE_SPAN_PATTERN.finditer(line):
            pieces += [GOOGLE_MARKDOWN_ESCAPE_PATTERN.sub(r"\1", line[end : span.start()]), span.group(0)]
            end = span.end()
        lines.append("".join([*pieces, GOOGLE_MARKDOWN_ESCAPE_PATTERN.sub(r"\1", line[end:])]))
    return "".join(lines)


def build_named_agent_checkpoint_doc_markdown(name: str, cursor: str, timestamp: str) -> str:
    return CHECKPOINT_DOC_MARKDOWN_TEMPLATE.format(name=name, date=timestamp[:10], timestamp=timestamp, cursor=cursor)


def create_doc_from_markdown(title: str, markdown: str, folder_id: str, paths: NamedAgentCreatePaths, docs_account: str, run: Runner) -> str:
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "doc.md"
        source.write_text(markdown, encoding="utf-8")
        created = nn_gdocs(paths, docs_account, ["create", "--title", title, "--folder", folder_id, "--from-md", str(source)], run)
    document_id = created.get("document_id")
    if not isinstance(document_id, str) or not document_id:
        raise NamedAgentCreateError(f"nn-gdocs create printed no document_id for {title!r}; check the folder for it before running this again")
    return document_id


def export_instructions(document_id: str, target: Path, paths: NamedAgentCreatePaths, docs_account: str, run: Runner) -> bool:
    """Export the instructions doc to target, replacing it atomically; return whether its content changed."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        exported = Path(folder) / target.name
        # The default export holds accepted text only; --drive-export would merge pending suggestions into the system prompt.
        nn_gdocs(paths, docs_account, ["export", document_id, "-o", str(exported)], run)
        content = strip_google_markdown_escapes(exported.read_text(encoding="utf-8"))
        if not content.strip():
            raise NamedAgentCreateError(f"the export of instructions doc {document_id} is empty; {target} was left as it was")
        if target.is_file() and target.read_text(encoding="utf-8") == content:
            return False
        exported.write_text(content, encoding="utf-8")
        os.replace(exported, target)
    return True


def create_named_agent(
    name: str,
    account: str,
    instructions_markdown: Callable[[], str | None],
    paths: NamedAgentCreatePaths,
    progress: NamedAgentCreateProgress,
    *,
    docs_account: str,
    trial: bool,
    instructions_given: bool = True,
    start: bool,
    dry_run: bool,
    run: Runner = subprocess.run,
    now: Callable[[], str] = lambda: datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z"),
) -> None:
    """Run every creation step not yet done, recording each in progress."""

    def step(label: str, needed: bool, action: Callable[[], None]) -> None:
        if not needed:
            progress.skipped.append(label)
        elif dry_run:
            progress.planned.append(label)
        else:
            action()
            progress.done.append(label)

    token_file = paths.github_token(account)
    if not token_file.is_file() or not token_file.read_text(encoding="utf-8").strip():
        raise NamedAgentCreateError(f"no token file {token_file}, or it is blank. Tokens are the user's to add; ask nn-leader.")
    try:
        fetch_github_account_id(account, token_file.read_text(encoding="utf-8").strip(), run, os.environ)
    except NamedAgentWorktreeGitAuthorError as error:
        raise NamedAgentCreateError(str(error)) from error
    try:
        config = read_named_agent_park_config(paths)
    except NamedAgentParkError as error:
        raise NamedAgentCreateError(str(error)) from error
    folder_id, scratchpad_id = config["folder_id"], config["scratchpad_id"]
    files = nn_gdocs(paths, docs_account, ["list-folder", folder_id], run).get("files", [])
    state_title = HANDOFF_DOC_TITLE_TEMPLATE.format(name=name)
    instructions_title = (TRIAL_DOC_TITLE_PREFIX if trial else "") + INSTRUCTIONS_DOC_TITLE_TEMPLATE.format(name=name)
    progress.checkpoint_doc_id = find_doc_id_by_title(files, state_title, folder_id, previous_title=PREVIOUS_HANDOFF_DOC_TITLE_TEMPLATE.format(name=name))
    progress.instructions_doc_id = find_doc_id_by_title(files, instructions_title, folder_id)
    markdown = None
    if progress.instructions_doc_id is None:  # read before any write, so a missing or bad file fails cleanly
        markdown = instructions_markdown()
        if markdown is None:
            raise NamedAgentCreateError(
                f"no doc titled {instructions_title!r} yet, so --instructions-md FILE is needed to create it: "
                "write the agent's instructions (at most a page) and run this again with it"
            )

    if not trial:
        roster_id = find_doc_id_by_title(files, NAMED_AGENTS_ROSTER_TITLE, folder_id)
        if roster_id is None:
            raise NamedAgentCreateError(f"no doc titled {NAMED_AGENTS_ROSTER_TITLE!r} in folder {folder_id}, so the roster row can't be checked")
        if not roster_has_row(nn_gdocs(paths, docs_account, ["read", roster_id], run).get("text", ""), name):
            raise NamedAgentNotInRosterError(
                f"{name} has no row in NN Agents Roster, so nothing was created. The Roster takes Suggested Edits: suggest the row "
                f"(| {name} | AREA OF RESPONSIBILITY |), get it accepted, then run this again."
            )

    worktree = paths.worktree(name)

    def add_worktree() -> None:
        run_named_agent_create_command(["git", "-C", str(paths.repo), "fetch", "origin"], run)
        run_named_agent_create_command(["git", "-C", str(paths.repo), "worktree", "add", "--detach", str(worktree), "origin/main"], run)

    step(f"add worktree {worktree} on origin/main", not worktree.exists(), add_worktree)
    step(
        f"uv sync in {worktree}",
        not (worktree / ".venv").is_dir(),
        lambda: run_named_agent_create_command(["uv", "sync"], run, cwd=worktree, timeout=UV_SYNC_TIMEOUT_S),
    )

    def create_checkpoint_doc() -> None:
        cursor = find_newest_scratchpad_header(nn_gdocs(paths, docs_account, ["read", scratchpad_id], run).get("text", ""))
        state_markdown = build_named_agent_checkpoint_doc_markdown(name, cursor, now())
        progress.checkpoint_doc_id = create_doc_from_markdown(state_title, state_markdown, folder_id, paths, docs_account, run)

    step(f"create {state_title!r} (Status: parked)", progress.checkpoint_doc_id is None, create_checkpoint_doc)

    def create_instructions_doc() -> None:
        filled = (
            (markdown or "")
            .replace(INSTRUCTIONS_CHECKPOINT_DOC_ID_PLACEHOLDER, progress.checkpoint_doc_id or "")
            .replace(INSTRUCTIONS_SCRATCHPAD_ID_PLACEHOLDER, scratchpad_id)
        )
        progress.instructions_doc_id = create_doc_from_markdown(instructions_title, filled, folder_id, paths, docs_account, run)

    if progress.instructions_doc_id is not None and instructions_given:
        progress.warnings.append(f"{instructions_title!r} already exists, so --instructions-md was not used; edit that doc to change the instructions")
    step(f"create {instructions_title!r} from --instructions-md", progress.instructions_doc_id is None, create_instructions_doc)

    target = paths.instructions(name)
    if dry_run:
        progress.planned.append(f"export the instructions doc to {target}")
    elif export_instructions(progress.instructions_doc_id or "", target, paths, docs_account, run):
        progress.done.append(f"export the instructions doc to {target}")
    else:
        progress.skipped.append(f"export the instructions doc to {target} (unchanged)")

    if not start:
        progress.skipped.append(f"start {name} (--no-start)")
        return
    if dry_run:
        progress.planned.append(f"start {name} with named_agent_start {name} {account}")
        return
    try:
        start_named_agent(name, account, paths, run=run)
    except NamedAgentAlreadyRunningError:
        progress.skipped.append(f"start {name} (its tmux session is already running)")
        return
    except NamedAgentStartError as error:
        raise NamedAgentCreateError(f"named_agent_start failed: {error}") from error
    progress.done.append(f"start {name}: tmux attach -t {name}, or open {name} in claude.ai Remote Control")


class NamedAgentCreateArgumentParser(argparse.ArgumentParser):
    """argparse, with its error line starting with the tool's name."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"{NAMED_AGENT_CREATE_TOOL_NAME}: error: {message}\n")


def build_named_agent_create_parser() -> argparse.ArgumentParser:
    parser = NamedAgentCreateArgumentParser(
        prog=NAMED_AGENT_CREATE_COMMAND,
        allow_abbrev=False,
        description=(
            "Exit 0 if the named agent exists and started (or would), 1 if NAME has no row in NN Agents Roster, "
            "2 if it could not finish. Creates a named NN agent end to end: worktree, checkpoint doc, instructions doc "
            "and export, then named_agent_start. Steps already done are skipped, so rerun it after a failure."
        ),
    )
    parser.add_argument("name", metavar="NAME", help="the agent's name, for example tools_manager")
    parser.add_argument("account", metavar="GITHUB_ACCOUNT", help="the agent's GitHub account, for example nn-claude")
    parser.add_argument(
        "--instructions-md",
        type=Path,
        help="Markdown for a new instructions doc (at most a page); CHECKPOINT-DOC-ID and SCRATCHPAD-ID are filled in. Not needed once the doc exists",
    )
    parser.add_argument(
        "--config",
        type=absolute_path,
        help="the Drive-ID config to read instead of ~/.config/nn-agents/nn-agents.json, e.g. a live test's nn-agents__test.json",
    )
    parser.add_argument("--docs-account", default="claude", help="the nn-gdocs account (the harness name; default claude)")
    parser.add_argument("--trial", action="store_true", help="a throwaway test agent: name must contain 'trial'; no roster check")
    parser.add_argument("--no-start", action="store_true", help="create everything but don't start the agent")
    parser.add_argument("--dry-run", action="store_true", help="read everything and report the steps; write nothing")
    return parser


def print_named_agent_create_output(output: dict, summary: str | None = None) -> int:
    if summary is not None:
        print(f"{NAMED_AGENT_CREATE_TOOL_NAME}: {' '.join(summary.split())}", file=sys.stderr)
    json.dump(output, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return NAMED_AGENT_CREATE_EXIT_CODES.get(output["output_state"], 2)


def main(arguments: Sequence[str], paths: NamedAgentCreatePaths | None = None, run: Runner = subprocess.run) -> int:
    paths = paths or NamedAgentCreatePaths()
    args = build_named_agent_create_parser().parse_args(arguments)
    paths = with_config(paths, args.config)
    progress = NamedAgentCreateProgress()

    def read_instructions_markdown() -> str | None:
        if args.instructions_md is None:
            return None
        try:
            text = args.instructions_md.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise NamedAgentCreateError(f"can't read --instructions-md {args.instructions_md}: {error}") from error
        if not text.strip():
            raise NamedAgentCreateError(f"--instructions-md {args.instructions_md} is blank")
        return text

    output: dict = {"output_state": "error", "name": args.name, "account": args.account, "dry_run": args.dry_run}

    def finish(state: str, reasons: list[str], summary: str | None = None) -> int:
        output.update(
            output_state=state,
            changed=bool(progress.done or progress.planned),
            done=progress.done,
            skipped=progress.skipped,
            planned=progress.planned,
            checkpoint_doc_id=progress.checkpoint_doc_id,
            instructions_doc_id=progress.instructions_doc_id,
            reasons=reasons,
            warnings=progress.warnings,
        )
        return print_named_agent_create_output(output, summary)

    try:
        try:
            check_named_agent_name(args.name, trial=args.trial)
            check_named_agent_start_argument(args.account)
        except ValueError as error:
            return finish("error", [str(error)], f"error: {error}")
        try:
            create_named_agent(
                args.name,
                args.account,
                read_instructions_markdown,
                paths,
                progress,
                docs_account=args.docs_account,
                trial=args.trial,
                instructions_given=args.instructions_md is not None,
                start=not args.no_start,
                dry_run=args.dry_run,
                run=run,
            )
        except NamedAgentNotInRosterError as error:
            return finish("not_in_roster", [str(error)], f"not_in_roster: {error}")
        except NamedAgentCreateError as error:
            reason = f"{error}. Done so far: {progress.done or 'nothing'}. Fix the cause and run the same command again; it skips what is done."
            return finish("error", [reason], f"error: {error}")
        return finish("created", [])
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        reason = (
            f"unexpected {type(error).__name__}: {error}. Done so far: {progress.done or 'nothing'}; "
            "run the same command again with --dry-run to see what is left."
        )
        return finish("error", [reason], f"error: {reason}")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
