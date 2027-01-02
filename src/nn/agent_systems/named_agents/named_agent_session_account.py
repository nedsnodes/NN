"""Whether a Claude Code session belongs to another Claude account than the one that this machine is signed in to.

Such a session stops at its next prompt with the question "This session belongs to another account", which only the user may answer. The rule is
in agent_systems__contract, section 2, "New session or resumed".

It is a helper of named_agent_start and named_agents_reconnect_and_continue, not a command.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from nn import log_unusual_event
from nn.common.json_file__common import read_JSON_file

OWNER_LINE_TYPE = "session-owner"


class NotSignedInError(ValueError):
    """~/.claude.json names no account, as between a sign-out and the next sign-in."""


def read_claude_json(claude_json: Path) -> dict[str, Any]:
    """Claude Code's settings and login. Raises OSError, ValueError or TypeError if they can't be read."""
    return read_JSON_file(claude_json, dict, "sign in to Claude Code again if it stays that way")


def find_signed_in_account(settings: dict[str, Any]) -> dict[str, Any]:
    """The account that this machine is signed in to, by its ~/.claude.json. Raises NotSignedInError if there is none."""
    account = settings.get("oauthAccount")
    if not isinstance(account, dict) or not account.get("accountUuid"):
        raise NotSignedInError("there is no accountUuid in oauthAccount")
    return account


def read_session_owner(transcript: Path) -> dict[str, Any] | None:
    """The last line of the transcript that says whose session it is, or None. Raises OSError if the file can't be read."""
    owner = None
    marker = OWNER_LINE_TYPE.encode()
    with transcript.open("rb") as lines:
        for line in lines:
            if marker not in line:
                continue
            try:
                record = json.loads(line)
            except ValueError:  # the line that is being written
                continue
            if isinstance(record, dict) and record.get("type") == OWNER_LINE_TYPE:
                owner = record
    return owner


def may_go_on_with_account(transcript: Path, claude_json: Path) -> bool | None:
    """Whether the session belongs to the account signed in now, or the user told Claude Code not to ask again for this change of account.

    None if an ID is missing, as when the transcript names no owner. Raises OSError, ValueError or TypeError if a file can't be read."""
    owner = read_session_owner(transcript)
    settings = read_claude_json(claude_json)
    account = find_signed_in_account(settings)
    if not owner:
        return None
    before, now = ((ids.get("accountUuid"), ids.get("organizationUuid")) for ids in (owner, account))
    if not all((*before, *now)):
        return None
    approved_moves = settings.get("approvedAccountMoves")
    move = f"login:{before[0]}:{before[1]}>login:{now[0]}:{now[1]}"
    return before == now or (isinstance(approved_moves, dict) and approved_moves.get(move) is True)


def belongs_to_another_account(transcript: Path, claude_json: Path) -> bool:
    """False also if the user told Claude Code not to ask again for this change of account, if this machine isn't signed in, or if either account can't be read."""
    try:
        return may_go_on_with_account(transcript, claude_json) is False
    except NotSignedInError:
        return False
    except (OSError, ValueError, TypeError) as error:
        log_unusual_event(
            "47706e75981772f51e55afb1c080ee0d",
            "file_unusable",
            "Whose Claude account a session belongs to can't be read",
            error,
            texts={"transcript": transcript.name},
        )
        return False


if __name__ == "__main__":
    sys.stderr.write(
        "named_agents_reconnect_and_continue: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agents_reconnect_and_continue\n"
    )
    sys.exit(2)
