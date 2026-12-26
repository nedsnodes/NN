"""Create a named NN agent end to end, then start it.

Usage (from any folder):
    uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_create NAME GITHUB_ACCOUNT [--instructions-md FILE]

--instructions-md is needed only when the instructions doc doesn't exist yet.

Runs the steps of "How to Create a Named Agent" in NN Named Agent Lifecycle__hld,
skipping each one already done, so a run that stopped partway can simply be run
again:
  1. vets NAME: SYSTEM_manager, SYSTEM_expert, SYSTEM_tester, SYSTEM_coder or SYSTEM_test_coder, where SYSTEM is the name of the system's __AA page (tools_manager for tools__AA),
     optionally followed by _N, or an older AREA-leader, AREA-manager, AREA-expert or AREA-tester name,
     optionally followed by -N (agents_roster); with --trial, any plain word containing
     "trial", for throwaway test agents;
  2. checks identities: the account's token signs in as GITHUB_ACCOUNT, and the
     Docs account can list the NN Drive folder (IDs from
     ~/.config/nn-agents/nn-agents.json);
  3. checks NAME has a row in agents_roster (doc ID from the same file; skipped with --trial). The Roster
     takes only Suggested Edits, so the tool never adds the row itself;
  4. adds the worktree ~/NN-worktrees/NAME on detached origin/main and runs uv sync;
  5. creates "NAME__handoff" in the Drive folder handoffs_folder_id (Status: parked, cursor at the newest
     scratchpad entry, so the new agent doesn't replay old history); skipped for an agent with session notes, such as a coder;
  6. creates "NAME__instructions" ("trial_NAME__instructions" with --trial) in the Drive folder
     instructions_folder_id from FILE, with HANDOFF-DOC-ID and SCRATCHPAD-ID replaced by the real IDs
     (leave HANDOFF-DOC-ID out for an agent with session notes, which has no handoff doc);
  7. exports the instructions doc to ~/.config/nn-agents/NAME__instructions.md
     (accepted text only, never pending suggestions, with Google's Markdown
     backslash escapes such as \\~ and \\_ stripped), replacing the file atomically;
  8. runs named_agent_start NAME GITHUB_ACCOUNT (skipped with --no-start), which
     also sets the worktree's git author.
Both folder IDs come from nn-agents.json. If the one for a doc that must be
created is missing, the run stops before it creates anything.
An existing doc with the same title, in any folder below the NN folder, is reused and never overwritten, so FILE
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
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

from nn.agent_systems.named_agents.named_agent_instructions_export import (
    INSTRUCTIONS_DOC_TITLE_TEMPLATE,
    TRIAL_DOC_TITLE_PREFIX,
    InstructionsExportError,
    export_instructions,
    find_instructions_doc_ids,
)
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
from nn.agent_systems.named_agents.named_agent_scratchpad_entries import HANDOFF_DOC_TITLE_TEMPLATE, find_handoff_doc_ids
from nn.agent_systems.named_agents.named_agent_session_note import does_agent_use_session_notes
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
    r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*_(?:manager|expert|tester|coder)(?:_\d+)?|[a-z][a-z0-9]*(?:-[a-z0-9]+)*-(?:leader|manager|expert|tester)(?:-\d+)?"
)
NAMED_AGENT_TRIAL_NAME_MARK = "trial"
AGENTS_ROSTER_CONFIG_KEY = "agents_roster_id"
HANDOFFS_FOLDER_CONFIG_KEY = "handoffs_folder_id"
INSTRUCTIONS_FOLDER_CONFIG_KEY = "instructions_folder_id"
INSTRUCTIONS_HANDOFF_DOC_ID_PLACEHOLDER = "HANDOFF-DOC-ID"
INSTRUCTIONS_SCRATCHPAD_ID_PLACEHOLDER = "SCRATCHPAD-ID"
GIT_COMMAND_TIMEOUT_S = 120
UV_SYNC_TIMEOUT_S = 600
HANDOFF_DOC_MARKDOWN_TEMPLATE = """Parent: agents_roster · Owner: {name} · Status: #placeholder · #edit (Drive only; never exported to Git) · #last_edit: {last_edit}

Last updated: {timestamp} · Status: parked · Wake on: any scratchpad entry addressed to {name} · Last scratchpad entry handled: {cursor}

## 0. First Actions on Waking

Do any start-up steps that your instructions give, then the work in section 1.

## 1. Work in Flight

None yet.
"""

Runner = Callable[..., subprocess.CompletedProcess]


def local_now() -> datetime:
    return datetime.now().astimezone()


@dataclass(frozen=True)
class NamedAgentCreatePaths(NamedAgentParkPaths):
    """named_agent_park's paths plus the main NN checkout the worktree is added from."""

    repo: Path = field(default_factory=lambda: Path.home() / "NN")


class NamedAgentCreateError(Exception):
    """An input or a called program was unusable, so creation stopped; the message says what to do."""


class NamedAgentNotInRosterError(Exception):
    """NAME has no row in agents_roster, so nothing was created on purpose."""


@dataclass
class NamedAgentCreateProgress:
    """What the run did, skipped and (with dry_run) would do, kept up to date so a failure can report it."""

    done: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    planned: list[str] = field(default_factory=list)
    handoff_doc_id: str | None = None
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
            f"{name!r} isn't a roster name: use SYSTEM_manager, SYSTEM_expert, SYSTEM_tester, SYSTEM_coder or SYSTEM_test_coder in lowercase, where SYSTEM is the name of the system's __AA page "
            "(tools_manager for tools__AA), optionally followed by _N (agents_roster). For a throwaway test agent, pass --trial."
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


def check_at_most_one_doc(ids: list[str], title: str, folder_id: str) -> str | None:
    if len(ids) > 1:
        raise NamedAgentCreateError(
            f"found {len(ids)} docs titled {title!r} in folder {folder_id}; expected at most one. "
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


def build_named_agent_handoff_doc_markdown(name: str, cursor: str, created_at: datetime) -> str:
    return HANDOFF_DOC_MARKDOWN_TEMPLATE.format(
        name=name,
        last_edit=created_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%MZ"),
        timestamp=created_at.strftime("%Y-%m-%d %H:%M %Z"),
        cursor=cursor,
    )


def read_new_doc_folder_id(config: dict, key: str, title: str, paths: NamedAgentCreatePaths) -> str:
    folder_id = config.get(key)
    if not isinstance(folder_id, str) or not folder_id.strip():
        raise NamedAgentCreateError(f"{paths.config} lacks {key!r}, the ID of the Drive folder for {title!r}; add it, then run this again")
    return folder_id.strip()


def create_doc_from_markdown(title: str, markdown: str, folder_id: str, paths: NamedAgentCreatePaths, docs_account: str, run: Runner) -> str:
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "doc.md"
        source.write_text(markdown, encoding="utf-8")
        created = nn_gdocs(paths, docs_account, ["create", "--title", title, "--folder", folder_id, "--from-md", str(source)], run)
    document_id = created.get("document_id")
    if not isinstance(document_id, str) or not document_id:
        raise NamedAgentCreateError(f"nn-gdocs create printed no document_id for {title!r}; check the folder for it before running this again")
    return document_id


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
    now: Callable[[], datetime] = local_now,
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
    handoff_doc_title = HANDOFF_DOC_TITLE_TEMPLATE.format(name=name)
    instructions_title = (TRIAL_DOC_TITLE_PREFIX if trial else "") + INSTRUCTIONS_DOC_TITLE_TEMPLATE.format(name=name)
    progress.handoff_doc_id = check_at_most_one_doc(find_handoff_doc_ids(files, name), handoff_doc_title, folder_id)
    progress.instructions_doc_id = check_at_most_one_doc(find_instructions_doc_ids(files, name, trial=trial), instructions_title, folder_id)
    # Read what the new docs need before any write, so a missing folder ID or a bad file fails cleanly.
    handoffs_folder_id = instructions_folder_id = ""
    needs_handoff_doc = progress.handoff_doc_id is None and not does_agent_use_session_notes(name, paths.config)
    if needs_handoff_doc:
        handoffs_folder_id = read_new_doc_folder_id(config, HANDOFFS_FOLDER_CONFIG_KEY, handoff_doc_title, paths)
    markdown = None
    if progress.instructions_doc_id is None:
        instructions_folder_id = read_new_doc_folder_id(config, INSTRUCTIONS_FOLDER_CONFIG_KEY, instructions_title, paths)
        markdown = instructions_markdown()
        if markdown is None:
            raise NamedAgentCreateError(
                f"no doc titled {instructions_title!r} yet, so --instructions-md FILE is needed to create it: "
                "write the agent's instructions (at most a page) and run this again with it"
            )

    if not trial:
        roster_id = config.get(AGENTS_ROSTER_CONFIG_KEY)
        if not isinstance(roster_id, str) or not roster_id.strip():
            raise NamedAgentCreateError(f"{paths.config} lacks {AGENTS_ROSTER_CONFIG_KEY!r}, the doc ID of agents_roster, so the roster row can't be checked")
        if not roster_has_row(nn_gdocs(paths, docs_account, ["read", roster_id.strip()], run).get("text", ""), name):
            raise NamedAgentNotInRosterError(
                f"{name} has no row in agents_roster, so nothing was created. The Roster takes Suggested Edits: suggest the row "
                f"(| {name} | AREA OF RESPONSIBILITY |), get it accepted, then run this again."
            )

    worktree = paths.worktree(name)

    def add_worktree() -> None:
        run_named_agent_create_command(["git", "-C", str(paths.repo), "fetch", "origin"], run)
        # A new agent never resumes an earlier one of the same name, nor gets its session note.
        paths.session_record(name).unlink(missing_ok=True)
        paths.session_list(name).unlink(missing_ok=True)
        run_named_agent_create_command(["git", "-C", str(paths.repo), "worktree", "add", "--detach", str(worktree), "origin/main"], run)

    step(f"add worktree {worktree} on origin/main", not worktree.exists(), add_worktree)
    step(
        f"uv sync in {worktree}",
        not (worktree / ".venv").is_dir(),
        lambda: run_named_agent_create_command(["uv", "sync"], run, cwd=worktree, timeout=UV_SYNC_TIMEOUT_S),
    )

    def create_handoff_doc() -> None:
        cursor = find_newest_scratchpad_header(nn_gdocs(paths, docs_account, ["read", scratchpad_id], run).get("text", ""))
        handoff_doc_markdown = build_named_agent_handoff_doc_markdown(name, cursor, now())
        progress.handoff_doc_id = create_doc_from_markdown(handoff_doc_title, handoff_doc_markdown, handoffs_folder_id, paths, docs_account, run)

    step(f"create {handoff_doc_title!r} (Status: parked)", needs_handoff_doc, create_handoff_doc)

    def create_instructions_doc() -> None:
        filled = (
            (markdown or "")
            .replace(INSTRUCTIONS_HANDOFF_DOC_ID_PLACEHOLDER, progress.handoff_doc_id or "")
            .replace(INSTRUCTIONS_SCRATCHPAD_ID_PLACEHOLDER, scratchpad_id)
        )
        progress.instructions_doc_id = create_doc_from_markdown(instructions_title, filled, instructions_folder_id, paths, docs_account, run)

    if progress.instructions_doc_id is not None and instructions_given:
        progress.warnings.append(f"{instructions_title!r} already exists, so --instructions-md was not used; edit that doc to change the instructions")
    step(f"create {instructions_title!r} from --instructions-md", progress.instructions_doc_id is None, create_instructions_doc)

    target = paths.instructions(name)
    if dry_run:
        progress.planned.append(f"export the instructions doc to {target}")
    else:
        try:
            changed = export_instructions(progress.instructions_doc_id or "", target, lambda arguments: nn_gdocs(paths, docs_account, arguments, run))
        except InstructionsExportError as error:
            raise NamedAgentCreateError(str(error)) from error
        if changed:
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
        started = start_named_agent(name, account, paths, run=run)
    except NamedAgentAlreadyRunningError:
        progress.skipped.append(f"start {name} (its tmux session is already running)")
        return
    except NamedAgentStartError as error:
        raise NamedAgentCreateError(f"named_agent_start failed: {error}") from error
    progress.warnings += started.warnings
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
            "Exit 0 if the named agent exists and started (or would), 1 if NAME has no row in agents_roster, "
            "2 if it could not finish. Creates a named NN agent end to end: worktree, handoff doc, instructions doc "
            "and export, then named_agent_start. Steps already done are skipped, so rerun it after a failure."
        ),
    )
    parser.add_argument("name", metavar="NAME", help="the agent's name, for example tools_manager")
    parser.add_argument("account", metavar="GITHUB_ACCOUNT", help="the agent's GitHub account, for example nn-claude")
    parser.add_argument(
        "--instructions-md",
        type=Path,
        help="Markdown for a new instructions doc (at most a page); HANDOFF-DOC-ID (not for an agent with session notes, such as a coder, which has no handoff doc) and SCRATCHPAD-ID are filled in. Not needed once the doc exists",
    )
    parser.add_argument(
        "--config",
        type=absolute_path,
        help="the Drive-ID config to read instead of ~/.config/nn-agents/nn-agents.json, e.g. an end_to_end_test's nn-agents__test.json",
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


def main(
    arguments: Sequence[str],
    paths: NamedAgentCreatePaths | None = None,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = local_now,
) -> int:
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
            handoff_doc_id=progress.handoff_doc_id,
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
                now=now,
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
