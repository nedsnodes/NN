"""Export the plain-text masters of NN's mini-agent prompts, skills and tool instructions from Google Docs into a repo.

Each file in plain_text_masters_export_manifest.json has a Google Doc master in the NN folder (agent_instructions__AA, section 5). Below the
doc's header line and horizontal rule, the doc holds the file's exact source as plain paragraphs, not formatted
text: Markdown import and export would turn a skill's YAML front matter into a heading and collapse code fences.
So the file is the doc's text below the rule plus a final newline, byte for byte.

A master is exported as if its pending suggestions were accepted, because agents follow them (docs_system__AA, section 4).
But someone outside NN could have made the suggestions of a master that anyone with its link can open, so such a master is
refused while it has any. So is a master with a Docs hyperlink in its body: a read renders it as [text](url), which isn't in the source.

A file whose master still has the text of an earlier version of the file in Git was changed only in Git. It isn't rewritten, because that
would undo the change: the caller puts the file's text into the master instead. The other files are still written. A master can also be
back at an earlier text because the user rejected a suggestion that was exported before. Then the caller passes --master_is_right FILE.

A file whose master has text that no cold read has covered isn't rewritten either, because agents act on these texts at once
(master_cold_read_check.py). Its reason gives the command for the read.

Run it as uv run --project ~/NN python -m nn.pinfo.docs_system.plain_text_masters_export from the root of an NN worktree (or pass
--repo-root). Modes:
  - default: rewrite each file that differs from its master (atomically, keeping its mode); review and merge the
    change as a normal PR. --dry-run reports the same without writing.
  - --check: write nothing; exit 1 if any file differs (the drift gate).
"""

from __future__ import annotations

import hashlib
import json
import shlex
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.nn_agents_config__common import NnAgentsConfigError, nn_agents_config_path, read_nn_agents_config
from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.pinfo.docs_system.plain_text_masters_export.master_cold_read_check import ColdReadUnknownError, find_needed_cold_read

_TOOL_NAME = "plain_text_masters_export"
_COMMAND = "uv run --project ~/NN python -m nn.pinfo.docs_system.plain_text_masters_export"
_EXIT_CODES = {"exported": 0, "clean": 0, "differs": 1, "partly_exported": 1}

# Master title -> file path relative to the repo root. The paths stand in JSON, because affected_tests_run follows the file names in Python code:
# here, a change to one prompt would run the tests of every module that imports this one.
PLAIN_TEXT_MASTERS: dict[str, str] = json.loads(Path(__file__).with_name("plain_text_masters_export_manifest.json").read_text(encoding="utf-8"))

Runner = Callable[..., subprocess.CompletedProcess]


class PlainTextMastersError(RuntimeError):
    pass


@dataclass
class MastersPaths:
    home: Path = field(default_factory=Path.home)

    @property
    def config(self) -> Path:
        return nn_agents_config_path(self.home)

    @property
    def nn_gdocs(self) -> Path:
        return self.home / ".local/share/nn-gdocs-venv/bin/nn-gdocs"

    @property
    def cold_read_snapshots(self) -> Path:
        return self.home / ".local/state/nn-agents/cold_reads"


def run_masters_nn_gdocs(paths: MastersPaths, docs_account: str, arguments: list[str], run: Runner) -> dict[str, Any]:
    try:
        return run_nn_gdocs(arguments, account=docs_account, nn_gdocs=paths.nn_gdocs, run=run)
    except NnGdocsError as error:
        raise PlainTextMastersError(str(error)) from error


def master_file_text(title: str, doc: dict[str, Any]) -> str:
    """The file's text from a master's read: its text below the header rule, plus a final newline."""
    if doc.get("suggestions"):  # a read with the suggestions applied lists none
        raise PlainTextMastersError(
            f"{title} has pending suggestions, and anyone with its link may be able to open it, so someone outside NN could have made them. "
            "Only the user may accept them or stop sharing the doc by link; an agent can reject its own. Then export again"
        )
    header = doc.get("header_before_first_hr")
    text = doc.get("text") or ""
    if not header or not text.startswith(header):
        raise PlainTextMastersError(f"{title} has no horizontal rule under its header line, so its body can't be found; add the rule")
    body = text[len(header) :]
    for link in doc.get("links") or []:
        if f"[{link.get('text')}]({link.get('url')})" in body:
            raise PlainTextMastersError(f"{title} has a hyperlink in its body ({link.get('text')!r}); remove it, since the file is plain text")
    if not body.strip():
        raise PlainTextMastersError(f"{title} has an empty body, so its file was left as it was")
    return body.removesuffix("\n") + "\n"


def find_master_ids(files: list[dict[str, Any]], masters: dict[str, str] = PLAIN_TEXT_MASTERS) -> dict[str, str]:
    ids: dict[str, list[str]] = {}
    for file in files:
        if file.get("name") in masters:
            ids.setdefault(file["name"], []).append(file["id"])
    problems = [f"no doc titled {title!r}" for title in sorted(masters.keys() - ids)]
    problems += [f"{len(found)} docs titled {title!r}" for title, found in sorted(ids.items()) if len(found) > 1]
    if problems:
        raise PlainTextMastersError(f"in the NN folder: {'; '.join(problems)}")
    return {title: found[0] for title, found in ids.items()}


def is_earlier_version(repo_root: Path, relative: str, text: str) -> bool:
    """Whether a commit in the history of the file, also from before a rename, has exactly this text."""
    git = ["git", "-C", str(repo_root)]
    blob = subprocess.run([*git, "hash-object", "--stdin"], input=text.encode(), capture_output=True, check=True).stdout.decode().strip()
    history = subprocess.run([*git, "log", "--follow", "--raw", "--no-abbrev", "--format=", "--", relative], capture_output=True, check=False)
    return blob in history.stdout.decode().split()  # a folder that isn't in Git has no history, so nothing is found


def export_plain_text_masters(
    repo_root: Path, paths: MastersPaths, docs_account: str, run: Runner, check: bool, dry_run: bool = False, master_is_right: list[str] | None = None
) -> dict[str, Any]:
    try:
        folder_id = read_nn_agents_config(paths.config)["folder_id"]
    except (NnAgentsConfigError, KeyError) as error:
        raise PlainTextMastersError(f"can't read folder_id from {paths.config}: {type(error).__name__}: {error}") from error
    files = run_masters_nn_gdocs(paths, docs_account, ["list-folder", folder_id, "--open_to_anyone"], run)["files"]
    ids = find_master_ids(files)
    closed_ids = {file["id"] for file in files if file.get("open_to_anyone") is False}  # null: Drive doesn't say
    staged: dict[str, str] = {}  # the master's text for each file that differs, in the order of the paths
    fully_read: set[str] = set()  # the files whose master's present text has a full read on record in Drive
    for title, relative in sorted(PLAIN_TEXT_MASTERS.items(), key=lambda item: item[1]):
        target = repo_root / relative
        if not target.is_file():
            raise PlainTextMastersError(f"{relative} isn't in {repo_root}; run this from the repo root of an NN checkout, or pass --repo-root")
        suggestions = "apply" if ids[title] in closed_ids else "mark"
        try:
            read = run_masters_nn_gdocs(paths, docs_account, ["read", ids[title], "--link_addresses", "--pending_suggestions", suggestions], run)
        except PlainTextMastersError as error:
            raise PlainTextMastersError(f"reading the master {title} ({ids[title]}) for {relative}: {error}") from error
        expected = master_file_text(title, read)
        if target.read_text(encoding="utf-8") != expected:
            staged[relative] = expected
        if (read.get("last_full_review") or {}).get("text_changed") is False:  # null: not known
            fully_read.add(relative)
    exported_before = [relative for relative, text in staged.items() if is_earlier_version(repo_root, relative, text)]
    changed_only_in_git = [relative for relative in exported_before if relative not in (master_is_right or [])]
    titles = {relative: title for title, relative in PLAIN_TEXT_MASTERS.items()}
    needed_cold_reads: dict[str, str] = {}  # the command for the read, for each file that is held back
    warnings: list[str] = []
    for relative in [] if check else [relative for relative in staged if relative not in exported_before and relative not in fully_read]:
        try:
            command = find_needed_cold_read(
                ids[titles[relative]],
                account=docs_account,
                nn_gdocs=paths.nn_gdocs,
                cold_read_snapshots_folder=paths.cold_read_snapshots,
                run=run,
            )
        except ColdReadUnknownError as error:
            warnings.append(
                f"{relative} isn't held back, although check_cold_read couldn't tell whether its master {titles[relative]} needs a cold read: {error}"
            )
            continue
        if command:
            needed_cold_reads[relative] = command
    to_write = [relative for relative in staged if relative not in changed_only_in_git and relative not in needed_cold_reads]
    if not (check or dry_run):  # every master was read and checked before any file is written
        for index, relative in enumerate(to_write):
            try:
                target = repo_root / relative
                write_file_atomically(target, staged[relative], target.stat().st_mode & 0o777)
            except OSError as error:
                raise PlainTextMastersError(
                    f"writing {relative} failed ({type(error).__name__}: {error}); already rewritten: {to_write[:index] or 'none'}; "
                    f"not rewritten: {to_write[index:]}. Rerun once fixed; rewriting is safe to repeat."
                ) from error
    verb = "differs from" if check else "would be rewritten from" if dry_run else "was rewritten from"
    reported = list(staged) if check else to_write
    this_command = f"{_COMMAND} --repo-root {shlex.quote(str(repo_root.resolve()))}"
    left = "a real run would leave the file as it is" if dry_run else "the file was left as it is"
    reasons = [f"{relative} {verb} its master" for relative in reported]
    reasons += [
        f"{relative} seems to have been changed only in Git: its master {titles[relative]} has the text of an earlier version. "
        + ("" if check else f"So {left}. ")
        + "Look at the file's last change in Git. If the file is right, put its text into the master, below the horizontal line. If the master is right, "
        f"for example because the user rejected a suggestion in it, write it from there: {this_command} --master_is_right {relative}"
        for relative in changed_only_in_git
    ]
    reasons += [
        f"{relative}: no cold read has covered all the text of its master {titles[relative]}, and agents would act on it at once, so {left}. "
        "If you neither own the master nor changed it, do nothing: the one who changed it has it read and exports it. "
        f"Otherwise run {command}, and deal with the findings as the cold-read skill says. Then export again: {this_command}"
        + (f" --master_is_right {relative}" if relative in (master_is_right or []) else "")
        for relative, command in needed_cold_reads.items()
    ]
    return {
        "output_state": ("differs" if staged else "clean") if check else "partly_exported" if changed_only_in_git or needed_cold_reads else "exported",
        "dry_run": check or dry_run,
        "changed": bool(to_write) and not check,
        "files": reported,
        "changed_only_in_git": changed_only_in_git,
        "needs_cold_read": list(needed_cold_reads),
        # A digest of each differing file's master text, so a caller can tell a new master edit from drift it already reported.
        "master_digests": {relative: hashlib.sha256(text.encode()).hexdigest()[:12] for relative, text in staged.items()},
        "warnings": warnings,
        "reasons": reasons,
    }


def run_plain_text_masters_export_cli(argv: list[str] | None = None, paths: MastersPaths | None = None, run: Runner = subprocess.run) -> int:
    parser = ToolArgumentParser(
        tool_name=_TOOL_NAME,
        prog="uv run python -m nn.pinfo.docs_system.plain_text_masters_export",
        description=(
            "Write each mini-agent prompt, skill and tool-instructions file from its plain-text Google Doc master, as if the master's pending suggestions were accepted. "
            "Exit 0 if every file matches or was rewritten (or would be, with --dry-run), 1 with --check if any differs, "
            "or without it if a file was left as it is because it was changed only in Git (changed_only_in_git) "
            "or its master has text that no cold read has covered (needs_cold_read), 2 if it could not run."
        ),
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="write nothing; exit 1 if any file differs from its master")
    modes.add_argument("--dry-run", action="store_true", help="report what a real run would rewrite, without writing")
    parser.add_argument("--repo-root", type=Path, default=Path.cwd(), help="the NN checkout to write into (default: the current folder)")
    parser.add_argument(
        "--master_is_right",
        action="append",
        choices=sorted(PLAIN_TEXT_MASTERS.values()),
        metavar="FILE",
        help="rewrite this file from its master, even if it was changed only in Git (its path from the repo root, as in changed_only_in_git; repeatable)",
    )
    parser.add_argument("--docs-account", default="claude", help="the Google Docs account that reads (default claude)")
    args = parser.parse_args(argv)
    try:
        result = export_plain_text_masters(args.repo_root, paths or MastersPaths(), args.docs_account, run, args.check, args.dry_run, args.master_is_right)
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}
    return print_tool_output(_TOOL_NAME, result, _EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.pinfo.docs_system.plain_text_masters_export\n")
    sys.exit(2)
