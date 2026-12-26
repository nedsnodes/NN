"""The start-up context named_agent_start puts into a named agent's first prompt.

Without it, every start spends its first turns on the same reads: the identity checks, a folder listing to find
the handoff doc, the handoff doc itself and the scratchpad tail. Inside the tmux session, just before it becomes claude,
named_agent_start runs those reads once and puts what they found into the first prompt:

  - the GitHub identity (gh api user, or for an agent acting as its GitHub App, gh api installation/repositories) and the Google Docs account status (nn-gdocs auth status);
  - the handoff doc, "NAME__handoff", found in the NN folder named in ~/.config/nn-agents/nn-agents.json;
  - the full text of each scratchpad entry addressed to NAME after the handoff doc's
    "Last scratchpad entry handled: [HEADER]", with the same skips as named_agent_park.

Each part that can't be read becomes one line in the prompt saying what to read by hand, and any other failure
falls back to the prompt that tells the agent to do these reads itself, so a preload never stops an agent from starting. The prompt is
kept under NAMED_AGENT_START_CONTEXT_MAX_BYTES of UTF-8, well inside Linux's 128 KiB limit on one argument and the
Mac's limit on all arguments plus the environment. Entries that don't fit are named by header for the agent to read.
The launcher only reads: the agent still sets Status: active itself.

After a hand-off the prompt also tells the agent to read its previous session's dialog
(named_agent_session_dialog.py).

A resumed session (named_agent_session_record.py) already has its identities and handoff doc in its conversation, so its
prompt holds only what happened and the scratchpad entries.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from nn.agent_systems.named_agents.named_agent_github_app import NAMED_AGENT_GITHUB_APP_VARIABLE
from nn.agent_systems.named_agents.named_agent_scratchpad_entries import (
    HANDOFF_DOC_CURSOR_PATTERN,
    HANDOFF_DOC_TITLE_TEMPLATE,
    NAMED_AGENT_NEVER_PARKS,
    ScratchpadEntry,
    find_handoff_doc_ids,
    find_scratchpad_entries_addressed_to,
    handoff_doc_first_body_line,
    is_scratchpad_cursor_usable,
)
from nn.common.prompt_file__common import PromptFileError, read_prompt_file

NAMED_AGENT_START_CONTEXT_MAX_BYTES = 48_000
NAMED_AGENT_START_CONTEXT_HANDOFF_DOC_MAX_BYTES = 24_000
# The line that names the entries that didn't fit.
NAMED_AGENT_START_CONTEXT_OVERFLOW_LINE_MAX_BYTES = 400
NAMED_AGENT_START_CONTEXT_COMMAND_TIMEOUT_S = 20
# Agents started by named_agent_start run in Claude Code, whose Google Docs account is claude.
NAMED_AGENT_START_CONTEXT_DOCS_ACCOUNT = "claude"
NN_AGENTS_CONFIG_FILE_NAME = "nn-agents.json"
PACIFIC = ZoneInfo("America/Los_Angeles")
# The first prompt's instruction text; masters in NN Agent Instructions. A broken file falls back to the prompt without preloaded reads.
NAMED_AGENT_START_CONTEXT_PRELOADED_FILE = Path(__file__).with_name("named_agent_start_context__preloaded__prompt.md")
NAMED_AGENT_START_CONTEXT_SKIP_HELLO_FILE = Path(__file__).with_name("named_agent_start_context__skip_hello__prompt.md")
NAMED_AGENT_START_CONTEXT_ENTRIES_FILE = Path(__file__).with_name("named_agent_start_context__entries__prompt.md")
NAMED_AGENT_START_CONTEXT_RESUMED_FILE = Path(__file__).with_name("named_agent_start_context__resumed__prompt.md")
NAMED_AGENT_START_CONTEXT_CRASHED_AGAIN_FILE = Path(__file__).with_name("named_agent_start_context__crashed_again__prompt.md")

Runner = Callable[..., subprocess.CompletedProcess]


class NamedAgentStartContextError(Exception):
    """One preload read failed; the message says which, and the prompt tells the agent to do that read itself."""


def run_named_agent_start_context_command(
    command: list[str], run: Runner, environment: Mapping[str, str], timeout: float = NAMED_AGENT_START_CONTEXT_COMMAND_TIMEOUT_S
) -> str:
    arguments = command[3:] if command[1:2] == ["--account"] else command[1:]
    label = " ".join([Path(command[0]).name, *arguments[:2]])
    try:
        completed = run(command, capture_output=True, text=True, timeout=timeout, env=dict(environment))
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NamedAgentStartContextError(f"{label} failed to run: {error}") from error
    if completed.returncode != 0:
        raise NamedAgentStartContextError(f"{label} exited {completed.returncode}: {completed.stderr.strip()[-200:]}")
    return completed.stdout


def run_named_agent_start_context_nn_gdocs(
    nn_gdocs: Path, arguments: list[str], run: Runner, environment: Mapping[str, str], timeout: float = NAMED_AGENT_START_CONTEXT_COMMAND_TIMEOUT_S
) -> dict:
    stdout = run_named_agent_start_context_command([str(nn_gdocs), "--account", NAMED_AGENT_START_CONTEXT_DOCS_ACCOUNT, *arguments], run, environment, timeout)
    try:
        output = json.loads(stdout)
    except json.JSONDecodeError as error:
        raise NamedAgentStartContextError(f"nn-gdocs {arguments[0]} printed no JSON") from error
    if not isinstance(output, dict):
        raise NamedAgentStartContextError(f"nn-gdocs {arguments[0]} printed a JSON {type(output).__name__}, not an object")
    return output


def read_named_agent_start_context_config(instructions_folder: Path) -> dict[str, str]:
    config_path = instructions_folder / NN_AGENTS_CONFIG_FILE_NAME
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise NamedAgentStartContextError(f"can't read {config_path} ({error})") from error
    if not isinstance(config, dict):
        raise NamedAgentStartContextError(f"{config_path} isn't a JSON object")
    missing = [key for key in ("folder_id", "scratchpad_id") if not isinstance(config.get(key), str) or not config[key]]
    if missing:
        raise NamedAgentStartContextError(f"{config_path} lacks {missing}")
    return config


def describe_named_agent_start_identities(account: str, nn_gdocs: Path, run: Runner, environment: Mapping[str, str]) -> list[str]:
    """One line per identity check, each saying whether it matched."""
    lines = []
    role = environment.get(NAMED_AGENT_GITHUB_APP_VARIABLE)
    if role:  # an App token can't read GET /user (403), so check that gh mints one and what it reaches
        check = "gh api installation/repositories"
        try:
            found = json.loads(run_named_agent_start_context_command(["gh", "api", "installation/repositories"], run, environment))
            repositories = ", ".join(repository["full_name"] for repository in found["repositories"])
            lines.append(f"- {check}: ok, as the GitHub App {role}[bot], reaching {repositories or 'no repositories: stop and tell nn-leader'}")
        except (NamedAgentStartContextError, json.JSONDecodeError, KeyError, TypeError) as error:
            lines.append(f"- {check}: not checked ({error}); run it yourself, and tell nn-leader if gh can't act as {role}")
    else:
        try:
            login = json.loads(run_named_agent_start_context_command(["gh", "api", "user"], run, environment)).get("login")
            mark = "matches" if login == account else f"DOES NOT match the expected {account}: stop and tell nn-leader"
            lines.append(f"- gh api user --jq .login: {login} ({mark})")
        except (NamedAgentStartContextError, json.JSONDecodeError, AttributeError) as error:
            lines.append(f"- gh api user --jq .login: not checked ({error}); run it yourself")
    try:
        status = run_named_agent_start_context_nn_gdocs(nn_gdocs, ["auth", "status"], run, environment)
        accounts = {a.get("account"): a for a in status.get("accounts", []) if isinstance(a, dict)}
        account_status = accounts.get(NAMED_AGENT_START_CONTEXT_DOCS_ACCOUNT, {}).get("status", "missing")
        mark = "ok" if account_status == "ok" else f"{account_status}: stop and tell nn-leader"
        lines.append(f"- nn-gdocs --account {NAMED_AGENT_START_CONTEXT_DOCS_ACCOUNT} auth status: {mark}")
    except NamedAgentStartContextError as error:
        lines.append(f"- nn-gdocs --account {NAMED_AGENT_START_CONTEXT_DOCS_ACCOUNT} auth status: not checked ({error}); run it yourself")
    return lines


def read_named_agent_start_handoff_doc(name: str, config: dict[str, str], nn_gdocs: Path, run: Runner, environment: Mapping[str, str]) -> tuple[str, str]:
    """(doc ID, text) of NAME__handoff."""
    listing = run_named_agent_start_context_nn_gdocs(nn_gdocs, ["list-folder", config["folder_id"]], run, environment)
    ids = find_handoff_doc_ids([f for f in listing.get("files", []) if isinstance(f, dict)], name)
    if len(ids) != 1:
        raise NamedAgentStartContextError(
            f"found {len(ids)} docs titled {HANDOFF_DOC_TITLE_TEMPLATE.format(name=name)!r} in the NN folder; expected exactly one"
        )
    text = run_named_agent_start_context_nn_gdocs(nn_gdocs, ["read", ids[0]], run, environment).get("text")
    if not isinstance(text, str) or not text.strip():
        raise NamedAgentStartContextError(f"nn-gdocs read {ids[0]} returned no text")
    return ids[0], text


def find_named_agent_handoff_doc_cursor(handoff_doc_text: str) -> str | None:
    """The [HEADER] in the handoff doc's first body line ("Last scratchpad entry handled: [HEADER]"), if any."""
    match = HANDOFF_DOC_CURSOR_PATTERN.search(handoff_doc_first_body_line(handoff_doc_text))
    return match.group(1) if match else None


def cut_to_utf8_bytes(text: str, limit: int) -> tuple[str, bool]:
    """text cut to at most limit UTF-8 bytes without splitting a character, and whether it was cut."""
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text, False
    return encoded[:limit].decode("utf-8", errors="ignore"), True


def utf8_size(text: str) -> int:
    return len(text.encode("utf-8"))


def build_named_agent_start_context_prompt(
    name: str,
    *,
    snapshot: str,
    identity_lines: list[str],
    handoff_doc: tuple[str, str] | None,
    handoff_doc_error: str | None,
    entries: list[ScratchpadEntry] | None,
    entries_note: str | None,
    opening: str,
    provenance: str,
    crashed_transcript: Path | None = None,
    previous_dialog_prompt: str | None = None,
) -> str:
    """The first prompt: the opening line, the preloaded reads, then the provenance line last."""
    head = [
        opening,
        "",
        *([read_prompt_file(NAMED_AGENT_START_CONTEXT_CRASHED_AGAIN_FILE, transcript=crashed_transcript), ""] if crashed_transcript else []),
        read_prompt_file(NAMED_AGENT_START_CONTEXT_PRELOADED_FILE, name=name, snapshot=snapshot),
        *(["", previous_dialog_prompt] if previous_dialog_prompt else []),
        *(["", read_prompt_file(NAMED_AGENT_START_CONTEXT_SKIP_HELLO_FILE)] if entries and name not in NAMED_AGENT_NEVER_PARKS else []),
        "",
        "## Identities",
        *identity_lines,
        "",
    ]
    if handoff_doc is not None:
        doc_id, text = handoff_doc
        text, was_cut = cut_to_utf8_bytes(text, NAMED_AGENT_START_CONTEXT_HANDOFF_DOC_MAX_BYTES)
        head += [f"## Your handoff doc ({doc_id})", "<<<HANDOFF DOC", text, "HANDOFF DOC>>>"]
        if was_cut:
            head.append(f"(Cut at {NAMED_AGENT_START_CONTEXT_HANDOFF_DOC_MAX_BYTES} bytes: read the rest of {doc_id} yourself.)")
    else:
        head += ["## Your handoff doc", f"Not preloaded ({handoff_doc_error}). Read it yourself."]
    return add_scratchpad_entries(head, entries, entries_note, provenance)


def add_scratchpad_entries(head: list[str], entries: list[ScratchpadEntry] | None, entries_note: str | None, provenance: str) -> str:
    """The finished prompt: head, the entries that fit, then the provenance line."""
    head = [*head, "", "## Scratchpad entries addressed to you after your cursor"]
    if entries_note:
        head.append(entries_note)
    tail = ["", provenance]
    # 3: the line breaks before the entries and before the overflow line, and one byte to stay under the maximum.
    budget = NAMED_AGENT_START_CONTEXT_MAX_BYTES - utf8_size("\n".join(head + tail)) - NAMED_AGENT_START_CONTEXT_OVERFLOW_LINE_MAX_BYTES - 3
    body: list[str] = []
    if entries:
        body.append(read_prompt_file(NAMED_AGENT_START_CONTEXT_ENTRIES_FILE))
        for index, entry in enumerate(entries):
            block = f"<<<ENTRY\n{entry.text}\nENTRY>>>"
            if utf8_size("\n".join([*body, block])) > budget:
                rest = [e.header for e in entries[index:]]
                overflow_line = f"Not preloaded, for lack of room: {len(rest)} more entries; read them yourself: {', '.join(rest)}"
                body.append(cut_to_utf8_bytes(overflow_line, NAMED_AGENT_START_CONTEXT_OVERFLOW_LINE_MAX_BYTES)[0])
                break
            body.append(block)
    elif entries is not None and not entries_note:
        body.append("None.")
    return "\n".join(head + body + tail)


def build_named_agent_start_context(
    name: str,
    account: str,
    *,
    instructions_folder: Path,
    nn_gdocs: Path,
    environment: Mapping[str, str],
    opening: str,
    provenance: str,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now(PACIFIC),
    is_resume: bool = False,
    crashed_transcript: Path | None = None,
    previous_dialog_prompt: str | None = None,
) -> str:
    """The first prompt with the start-up reads preloaded; each failed read is noted in the prompt instead."""
    snapshot = now().astimezone(PACIFIC).strftime("%Y-%m-%d %H:%M %Z")
    handoff_doc = handoff_doc_error = entries = entries_note = None
    try:
        config = read_named_agent_start_context_config(instructions_folder)
    except NamedAgentStartContextError as error:
        handoff_doc_error = str(error)
        entries_note = f"Not preloaded ({error}). Read the scratchpad from your cursor yourself."
    else:
        try:
            handoff_doc = read_named_agent_start_handoff_doc(name, config, nn_gdocs, run, environment)
        except NamedAgentStartContextError as error:
            handoff_doc_error = str(error)
        cursor = find_named_agent_handoff_doc_cursor(handoff_doc[1]) if handoff_doc else None
        if cursor is None:
            entries_note = "Not preloaded: no 'Last scratchpad entry handled: [HEADER]' cursor was read from your handoff doc. Read the scratchpad yourself."
        else:
            try:
                text = run_named_agent_start_context_nn_gdocs(nn_gdocs, ["read", config["scratchpad_id"]], run, environment).get("text")
                if not isinstance(text, str):
                    raise NamedAgentStartContextError(f"nn-gdocs read {config['scratchpad_id']} returned no text")
                if not is_scratchpad_cursor_usable(text, cursor):
                    entries_note = f"Not preloaded: your cursor {cursor} isn't on the scratchpad. Find your place yourself."
                else:
                    entries = find_scratchpad_entries_addressed_to(text, name, cursor)
            except NamedAgentStartContextError as error:
                entries_note = f"Not preloaded ({error}). Read the scratchpad from {cursor} yourself."
    if is_resume:
        return add_scratchpad_entries(
            [read_prompt_file(NAMED_AGENT_START_CONTEXT_RESUMED_FILE, name=name, snapshot=snapshot)], entries, entries_note, provenance
        )
    return build_named_agent_start_context_prompt(
        name,
        snapshot=snapshot,
        identity_lines=describe_named_agent_start_identities(account, nn_gdocs, run, environment),
        handoff_doc=handoff_doc,
        handoff_doc_error=handoff_doc_error,
        entries=entries,
        entries_note=entries_note,
        opening=opening,
        provenance=provenance,
        crashed_transcript=crashed_transcript,
        previous_dialog_prompt=previous_dialog_prompt,
    )


def build_named_agent_resumed_prompt_or_none(name: str, provenance: str) -> str | None:
    try:
        resumed = read_prompt_file(NAMED_AGENT_START_CONTEXT_RESUMED_FILE, name=name, snapshot=datetime.now(PACIFIC).strftime("%Y-%m-%d %H:%M %Z"))
    except PromptFileError:
        return None
    return add_scratchpad_entries([resumed], None, "Not preloaded. Read the scratchpad from your handoff doc's cursor yourself.", provenance)


def build_named_agent_start_context_or_none(name: str, account: str, **options) -> str | None:
    """build_named_agent_start_context, or None after any unexpected failure, so the caller falls back to the prompt that tells the agent to do these reads itself.

    A resumed session falls back to the resume prompt with no entries, so it still learns that it crashed.
    """
    try:
        return build_named_agent_start_context(name, account, **options)
    except Exception as error:  # noqa: BLE001 - a preload must never stop an agent from starting
        print(f"named_agent_start: start-up context not preloaded: {type(error).__name__}: {error}", file=sys.stderr)
        return build_named_agent_resumed_prompt_or_none(name, options["provenance"]) if options.get("is_resume") else None
