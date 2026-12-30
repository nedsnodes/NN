"""Copy the Mac's NN session records, logs and instruction files to ned-box, and keep the Mac's ~/NN and its copy of NN's pages up to date.

launchd runs it on the Mac every minute with --apply --quiet (nn-mac-files-push.plist). The Mac starts
every connection, so ned-box needs no access to it. The three jobs are separate: if one fails, the others are still done.
What may be copied to ned-box is limited, because the Mac also holds sign-in files and the user's own chats:

- Every folder and log is named here. Nothing copies a whole ~/.codex, ~/.gemini or ~/.claude.
- A codex session is copied only if its own record says that it worked in ~/NN or ~/NN-worktrees, and nowhere else. One
  with no folder, or with one that can't be read, stays on the Mac, and so do the old ones that codex has compressed.
  agy's sessions aren't copied, because nearly all of them record a folder outside NN.
- Of the log of program runs, only the fields in PROGRAM_RUN_FIELDS are copied, because the programs' arguments can hold
  private text.
- Links are never followed or copied, except for the three instruction files in PROGRAM_INSTRUCTIONS.
- The output counts what stays on the Mac, but never names it: the output is a log that is itself copied.

The files are first staged as hard links in ~/.local/state/nn-agents/mac-files-push-outbox, laid out as on ned-box. A
codex session is copied while it runs, so if it later works outside NN, its earlier copy on ned-box is deleted.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.command_run__common import Runner, run_command
from nn.common.program_run_log__common import FOLDER as PROGRAM_RUNS
from nn.operations.maintenance.mac_files_push.pages_fetch import PAGES_FOLDERS, fetch_pages, list_last_fetches

_TOOL_NAME = "mac_files_push"
NED_BOX = "ned-box"
NED_BOX_STATE = ".local/state/nn-agents"
TRANSCRIPTS = "mac-transcripts"
STATE = "mac-state"
CODEX_SESSIONS = "mac-codex-sessions"
LOGS = {  # from the home folder, with the name of the copy
    ".claude/mac-window-opened-for-ned-box.log": "mac-window-opened-for-ned-box.log",
    ".local/state/nn-agents/instructions-drift-check.log": "instructions-drift-check.log",
    ".local/state/nn-agents/mac-transcripts-push.log": "mac-transcripts-push.log",
    ".local/state/nn-agents/ned-box-records-fetch.log": "ned-box-records-fetch.log",
    ".local/state/nn-agents/nn-follow-agent-tabs.log": "nn-follow-agent-tabs.log",
    ".local/state/nn-agents/nn-leader/park.log": "nn-leader-park.log",
    ".local/state/nn-agents/records-cloud-copy.log": "records-cloud-copy.log",
}
TOOL_CALL_LOG = ".local/state/nn-agents/agent_tool_call_check.jsonl"  # only its lines about NN folders are copied
PROGRAM_RUN_FILE = re.compile(r"\d{4}-\d{2}-\d{2}\.jsonl")
PROGRAM_RUN_FILES_COPIED = 7
# identity_and_security_manager must approve each new field.
PROGRAM_RUN_FIELDS = (
    "at",
    "run",
    "program",
    "started_by",
    "session",
    "started_by_run",
    "checkout",
    "seconds",
    "cpu_seconds",
    "cpu_seconds_of_children",
    "exit_code",
)
PROGRAM_INSTRUCTIONS = {
    ".claude/CLAUDE.md": "claude-CLAUDE.md",
    ".gemini/config/GEMINI.md": "gemini-GEMINI.md",
    ".codex/AGENTS.md": "codex-AGENTS.md",
}
CODEX_FOLDER_KEYS = ("cwd", "workdir", "workingdirectory", "runtimeworkspaceroots")  # as simplify_name gives them
PARK = "nn.agent_systems.named_agents.named_agent_park"
URI_START = re.compile(r"[a-z][a-z0-9+.-]*:", re.IGNORECASE)  # also a Windows drive
SSH = "ssh -o BatchMode=yes -o ConnectTimeout=10"
COMMAND_TIMEOUT_S = 60
RSYNC_TIMEOUT_S = 1800


class FolderUnreadable(ValueError):
    """A record names a folder in a form that can't be compared with NN's folders."""


@dataclass
class MacFilesPushPaths:
    home: Path = field(default_factory=Path.home)

    @property
    def state(self) -> Path:
        return self.home / ".local" / "state" / "nn-agents"

    @property
    def outbox(self) -> Path:
        return self.state / "mac-files-push-outbox"


@dataclass
class Source:
    """One kind of file: what to copy, as path on ned-box to the Mac's file or to new content, and what stays."""

    name: str
    files: dict[str, Path | bytes] = field(default_factory=dict)
    refused: list[str] = field(default_factory=list)  # paths on ned-box whose earlier copies must go
    folders: Counter = field(default_factory=Counter)
    kept_on_mac: Counter = field(default_factory=Counter)


def list_files(root: Path, suffix: str) -> Iterator[Path]:
    """The regular files under root with this suffix, never through a link."""
    for folder, subfolders, names in os.walk(root):
        subfolders.sort()
        for name in sorted(names):
            path = Path(folder, name)
            if name.endswith(suffix) and path.is_file() and not path.is_symlink():
                yield path


def read_folder(value: Any, base: Path | None = None) -> Path:
    """The folder that a path or a file:// URI names, with its links resolved. A relative path starts from base."""
    if not isinstance(value, str) or value.startswith(("~", "$")) or value != value.strip():
        raise FolderUnreadable
    if URI_START.match(value):
        uri = urlsplit(value)
        if uri.scheme != "file" or not uri.path.startswith("/") or uri.netloc not in ("", "localhost") or uri.query or uri.fragment:
            raise FolderUnreadable
        value = unquote(uri.path)
    path = Path(value)
    if not path.is_absolute():
        if base is None or ".." in path.parts:  # it may start from another folder than base
            raise FolderUnreadable
        path = base / path
    try:
        return path.resolve()
    except (OSError, ValueError, RuntimeError) as error:
        raise FolderUnreadable from error


def is_nn_folder(folder: Path, home: Path) -> bool:
    return any(folder.is_relative_to((home / name).resolve()) for name in ("NN", "NN-worktrees"))


class JsonObject(tuple):
    """A JSON object as its (key, value) pairs, because a dict drops all but the last value of a repeated key."""


def parse_json(text: str) -> Any:
    return json.loads(text, object_pairs_hook=JsonObject)


def simplify_name(text: str) -> str:
    """One spelling for working_directory, workingDirectory and the like."""
    return text.replace("_", "").lower()


def find_codex_folder_values(value: Any, in_tool_call: bool = False) -> Iterator[Any]:
    """Every working folder a codex record names. A tool call's text is searched too: it is JSON, or often code."""
    if isinstance(value, JsonObject):
        for key, item in value:
            if simplify_name(key) in CODEX_FOLDER_KEYS:
                yield from (found for found in (item if isinstance(item, list) else [item]) if found is not None)
            else:
                yield from find_codex_folder_values(item, in_tool_call or key in ("arguments", "input"))
    elif isinstance(value, list):
        for item in value:
            yield from find_codex_folder_values(item, in_tool_call)
    elif isinstance(value, dict):
        raise TypeError("the record must come from parse_json, or a repeated key is lost")
    elif isinstance(value, str) and in_tool_call:
        try:
            text = parse_json(value)
        except ValueError:  # code or plain text, which can't be read for a folder but may name one
            if any(key in simplify_name(value) for key in CODEX_FOLDER_KEYS):
                raise FolderUnreadable from None
        else:
            yield from find_codex_folder_values(text, in_tool_call)


def drop_unfinished_line(content: bytes) -> bytes:
    """The session without its last line, if codex is still writing it."""
    start = content.rfind(b"\n") + 1
    try:
        parse_json(content[start:].decode("utf-8", errors="replace"))
    except ValueError:
        return content[:start]
    except RecursionError:  # the line is whole, and read_codex_session_folder refuses it
        pass
    return content


def read_codex_start_folder(line: str) -> str | None:
    try:
        first = dict(parse_json(line))
        return dict(first["payload"]).get("cwd") if first.get("type") == "session_meta" else None
    except (ValueError, KeyError, TypeError, RecursionError):
        return None


def read_codex_session_folder(content: bytes, home: Path) -> tuple[Path | None, str | None]:
    """The folder the session started in, or why it stays on the Mac."""
    lines = content.decode("utf-8", errors="replace").split("\n")
    start_value = read_codex_start_folder(lines[0])
    if not start_value:
        return None, "no_folder_recorded"
    try:
        start = read_folder(start_value)
        for line in filter(None, lines):
            record = parse_json(line)
            if not isinstance(record, JsonObject):
                raise FolderUnreadable
            for value in find_codex_folder_values(record):
                if not is_nn_folder(read_folder(value, start), home):
                    return None, "outside_nn"
    except (ValueError, RecursionError):
        return None, "folder_unreadable"
    return start, None


def select_codex_sessions(home: Path) -> Source:
    root = home / ".codex" / "sessions"
    source = Source("codex")
    for path in list_files(root, ".jsonl"):
        copy = f"{CODEX_SESSIONS}/{path.relative_to(root)}"
        try:
            content = drop_unfinished_line(path.read_bytes())
        except OSError:  # counted, because the error would name the session
            source.kept_on_mac["file_unreadable"] += 1
            continue
        folder, reason = read_codex_session_folder(content, home)
        if folder is None:
            source.kept_on_mac[reason] += 1
            source.refused.append(copy)
        else:
            source.files[copy] = content  # not the path: codex may add a folder outside NN before the file is sent
            source.folders[show_folder(folder, home)] += 1
    compressed = sum(1 for _ in list_files(root, ".jsonl.zst"))
    if compressed:
        source.kept_on_mac["compressed"] = compressed
    return source


def select_claude_transcripts(home: Path) -> Source:
    root = home / ".claude" / "projects"
    source = Source("claude")
    nn = f"{str(home).replace('/', '-')}-NN"
    for project in sorted(root.glob(f"{nn}*")):
        if project.is_symlink():
            continue
        if project.name != nn and not f"{project.name}-".startswith(f"{nn}-worktrees-"):  # ~/NN/src and ~/NN-src have the same name here
            source.kept_on_mac["folder_not_surely_nn"] += 1
            continue
        for path in list_files(project, ".jsonl"):
            source.files[f"{TRANSCRIPTS}/{path.relative_to(root)}"] = path
            source.folders[project.name] += 1
    return source


def select_nn_tool_calls(log: Path, home: Path) -> tuple[bytes, int]:
    """The log's lines whose recorded folder is NN's, and how many others there are."""
    kept: list[str] = []
    left = 0
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            in_nn = is_nn_folder(read_folder(json.loads(line)["cwd"]), home)
        except (ValueError, KeyError, TypeError):
            in_nn = False
        if in_nn:
            kept.append(line + "\n")
        else:
            left += 1
    return "".join(kept).encode(), left


def select_logs(home: Path, warnings: list[str]) -> Source:
    source = Source("logs")
    for name, copy in LOGS.items():
        path = home / name
        if path.is_file() and not path.is_symlink():
            source.files[f"{STATE}/logs/{copy}"] = path
        else:
            warnings.append(f"the log ~/{name} is missing or is a link, so it wasn't copied")
    tool_calls = home / TOOL_CALL_LOG
    if tool_calls.is_file() and not tool_calls.is_symlink():
        content, left = select_nn_tool_calls(tool_calls, home)
        source.files[f"{STATE}/logs/{tool_calls.name}"] = content
        if left:
            source.kept_on_mac["tool_call_lines_not_in_nn"] = left
    else:
        warnings.append(f"the log ~/{TOOL_CALL_LOG} is missing or is a link, so it wasn't copied")
    return source


def select_program_run_fields(log: Path) -> tuple[bytes, int]:
    """The log's lines with only the fields that may be copied, and how many lines had none."""
    kept: list[str] = []
    left = 0
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            record = None
        fields = {name: record[name] for name in PROGRAM_RUN_FIELDS if name in record} if isinstance(record, dict) else {}
        if fields:
            kept.append(json.dumps(fields) + "\n")
        else:
            left += 1
    return "".join(kept).encode(), left


def select_program_runs(home: Path, warnings: list[str]) -> Source:
    source = Source("program_runs")
    folder = home / PROGRAM_RUNS
    if not folder.is_dir() or folder.is_symlink():
        warnings.append(f"the folder ~/{PROGRAM_RUNS} is missing or is a link, so it wasn't copied")
        return source
    logs = sorted(path for path in folder.iterdir() if PROGRAM_RUN_FILE.fullmatch(path.name) and path.is_file() and not path.is_symlink())
    for path in logs[-PROGRAM_RUN_FILES_COPIED:]:
        content, left = select_program_run_fields(path)
        source.files[f"{STATE}/program_runs/{path.name}"] = content
        if left:
            source.kept_on_mac["lines_unreadable"] += left
    return source


def build_status(home: Path, run: Runner, now: datetime) -> bytes:
    """What ned-box can't see otherwise. Only the digest of settings.json is given, since the file may hold a secret."""

    def read(command: list[str]) -> str:
        try:
            done = run(command, capture_output=True, text=True, timeout=COMMAND_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired) as error:
            return f"unknown ({type(error).__name__})"
        return done.stdout.strip() if done.returncode == 0 else f"unknown (exit {done.returncode})"

    jobs = read(["launchctl", "list"])
    settings = home / ".claude" / "settings.json"
    lines = [
        f"time: {now:%F %T %Z}",
        f"nn_head: {read(['git', '-C', str(home / 'NN'), 'rev-parse', 'HEAD'])}",
        *list_last_fetches(home),
        "launchd:",
        *(line for line in jobs.splitlines() if "com.nedsnodes" in line or line.startswith("unknown")),
        f"settings_sha256: {hashlib.sha256(settings.read_bytes()).hexdigest() if settings.is_file() else 'missing'}",
    ]
    return ("\n".join(lines) + "\n").encode()


def select_instructions_and_status(home: Path, run: Runner, now: datetime, warnings: list[str]) -> Source:
    source = Source("instructions_and_status")
    for path in sorted((home / ".config" / "nn-agents").glob("*__instructions.md")):
        if path.is_file() and not path.is_symlink():
            source.files[f"{STATE}/instructions/{path.name}"] = path
    for name, copy_name in PROGRAM_INSTRUCTIONS.items():
        if (home / name).is_file():
            source.files[f"{STATE}/instructions/{copy_name}"] = (home / name).read_bytes()
        else:
            warnings.append(f"~/{name} is missing, so it wasn't copied")
    source.files[f"{STATE}/mac-status.txt"] = build_status(home, run, now)
    return source


def show_folder(folder: Path, home: Path) -> str:
    real_home = home.resolve()
    return f"~/{folder.relative_to(real_home)}" if folder.is_relative_to(real_home) else str(folder)


def stage_files(sources: list[Source], outbox: Path) -> None:
    """Rebuild the outbox. Its hard links share the Mac's files, so nothing may write to or chmod a staged file."""
    if outbox.exists():
        shutil.rmtree(outbox)
    outbox.mkdir(parents=True, mode=0o700)
    for folder in (TRANSCRIPTS, STATE, CODEX_SESSIONS):
        (outbox / folder).mkdir(mode=0o700)  # some rsyncs give the copy this mode
    for source in sources:
        for name, content in source.files.items():
            target = outbox / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                target.write_bytes(content)
            else:
                try:
                    os.link(content, target, follow_symlinks=False)
                except FileNotFoundError:  # deleted since it was chosen
                    continue


def build_push_steps(sources: list[Source], outbox: Path) -> list[tuple[str, list[str], str | None]]:
    """What each step does, its command and its stdin."""
    # ned-box sets the modes itself, because rsync programs differ in the modes they give new files. The first step closes
    # the top folders, so a new copy is never open to others, even before the last step. The umask gives new copies the
    # right modes at once with most rsyncs, in case the connection is lost before that step.
    copies = f"{TRANSCRIPTS} {STATE} {CODEX_SESSIONS}"
    make_private = f"chmod -R u=rwX,go= {copies}"
    prepare = f"umask 077 && mkdir -p {NED_BOX_STATE} && cd {NED_BOX_STATE} && mkdir -p {copies} && {make_private}"
    folders = [str(outbox / folder) for folder in copies.split()]
    steps = [
        ("make the folders private", [*SSH.split(), NED_BOX, prepare], None),
        ("copy the files", ["rsync", "-rt", "--rsync-path", "umask 077 && rsync", "-e", SSH, *folders, f"{NED_BOX}:{NED_BOX_STATE}/"], None),
        ("make the new copies private", [*SSH.split(), NED_BOX, f"cd {NED_BOX_STATE} && {make_private}"], None),
    ]
    refused = [name for source in sources for name in source.refused]
    if refused:
        delete = f"cd {NED_BOX_STATE} && xargs -0 rm -f --"
        steps.append(("delete the copies of sessions that don't qualify", [*SSH.split(), NED_BOX, delete], "\0".join(refused)))
    return steps


def push_files(steps: list[tuple[str, list[str], str | None]], run: Runner) -> list[str]:
    """Run the steps, and return what failed. If the folders can't be made private, nothing is copied."""
    reasons: list[str] = []
    for number, (what, command, stdin) in enumerate(steps):
        try:
            done = run(command, input=stdin, capture_output=True, text=True, errors="replace", timeout=RSYNC_TIMEOUT_S)
            detail = "its error output may name sessions, so it isn't shown" if stdin else done.stderr.strip()[-500:]
            problem = f"exit {done.returncode}: {detail}" if done.returncode else None
        except (OSError, subprocess.TimeoutExpired) as error:
            problem = f"{type(error).__name__}: {error}"
        if problem:
            reasons.append(f"couldn't {what} on {NED_BOX} ({problem}); the next run tries again")
            if number == 0:
                break
    return reasons


def is_module_running(module: str, commands: str) -> bool:
    """Whether python runs it. An agent's command line may name the module too, in its prompt."""
    return re.search(rf"^\S*python\S*( -\S+)* -m {re.escape(module)}( |$)", commands, re.IGNORECASE | re.MULTILINE) is not None


def update_nn_checkout(home: Path, run: Runner) -> tuple[str, str | None]:
    """Fast-forward ~/NN to origin/main, unless named_agent_park runs: it starts more of ~/NN's code later.
    Returns updated, up_to_date, waiting or failed, and why it failed."""

    def read(command: list[str]) -> str:
        return run_command(command, run, timeout=COMMAND_TIMEOUT_S, error=OSError, errors="replace").stdout

    git = ["git", "-C", str(home / "NN")]
    try:
        read([*git, "fetch", "--quiet", "origin", "main"])
        if not read([*git, "rev-list", "HEAD..origin/main"]):
            return "up_to_date", None
        if is_module_running(PARK, read(["ps", "-axww", "-o", "command="])):
            return "waiting", None
        read([*git, "merge", "--quiet", "--ff-only", "origin/main"])
    except OSError as error:
        return "failed", f"couldn't update ~/NN ({type(error).__name__}: {error}); the next run tries again"
    return "updated", None


def run_mac_files_push(paths: MacFilesPushPaths, run: Runner, now: datetime, dry_run: bool) -> dict[str, Any]:
    home = paths.home
    warnings = [] if dry_run else fetch_pages(home, f"{NED_BOX}:", SSH, run, now)  # first, so that the copied status file has its time
    sources = [
        select_claude_transcripts(home),
        select_codex_sessions(home),
        select_instructions_and_status(home, run, now, warnings),
        select_logs(home, warnings),
        select_program_runs(home, warnings),
    ]
    steps = build_push_steps(sources, paths.outbox)
    reasons: list[str] = []
    if not dry_run:
        stage_files(sources, paths.outbox)
        reasons = push_files(steps, run)
    result: dict[str, Any] = {"output_state": "error" if reasons else "pushed", "dry_run": dry_run, "changed": True, "time": now.isoformat(timespec="seconds")}
    result["sources"] = {source.name: {"files": len(source.files), "kept_on_mac": dict(source.kept_on_mac)} for source in sources}
    if dry_run:
        for source in sources:
            listed = {"folders": dict(source.folders)} if source.folders else {"copies": sorted(source.files)}
            result["sources"][source.name] |= listed
        result["planned_actions"] = [
            f"fast-forward {home / 'NN'} to origin/main",
            f"fetch {' and '.join(PAGES_FOLDERS)} from {NED_BOX}",
            f"rebuild {paths.outbox}",
            *(what for what, _, _ in steps),
        ]
    result["warnings"] = warnings
    if reasons:
        result["reasons"] = reasons
    return result


def run_mac_files_push_cli(
    argv: list[str] | None = None,
    paths: MacFilesPushPaths | None = None,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    platform: Callable[[], str] = lambda: sys.platform,
) -> int:
    parser = ToolArgumentParser(
        tool_name=_TOOL_NAME,
        prog="uv run python -m nn.operations.maintenance.mac_files_push",
        description=(
            f"Copy the Mac's NN session records, logs and instruction files to {NED_BOX}, fetch NN's pages from there, and fast-forward the Mac's ~/NN to origin/main. "
            "Without --apply, only list what would be copied: counts and folders, no contents. Exit 0 if the copies and ~/NN are up to date, 2 if not. Pages that couldn't be fetched are only a warning."
        ),
    )
    parser.add_argument(
        "--apply", action="store_true", help=f"copy the files, delete codex sessions on {NED_BOX} that no longer qualify, fetch the pages, and update ~/NN"
    )
    parser.add_argument(
        "--quiet", action="store_true", help="print only output_state, time and nn_update if ~/NN didn't change and there is no error or warning"
    )
    args = parser.parse_args(argv)
    paths = paths or MacFilesPushPaths()
    nn_update, problem = None, None
    try:
        if platform() != "darwin":
            raise RuntimeError("this runs only on the Mac: anywhere else it would copy that machine's own files as the Mac's. Nothing was done")
        if args.apply:  # first, so that the copied status file has the new commit
            nn_update, problem = update_nn_checkout(paths.home, run)
        result = run_mac_files_push(paths, run, now(), dry_run=not args.apply)
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}
    if nn_update:
        result["nn_update"] = nn_update
    if problem:
        result["output_state"] = "error"
        result.setdefault("reasons", []).append(problem)
    if args.quiet and result["output_state"] != "error" and not result["warnings"] and nn_update != "updated":
        result = {name: result[name] for name in ("output_state", "time", "nn_update") if name in result}
    return print_tool_output(_TOOL_NAME, result, {"pushed": 0}, one_line=args.apply)


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.mac_files_push\n")
    sys.exit(2)
