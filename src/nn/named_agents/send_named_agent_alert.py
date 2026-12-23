"""Send an alert from plain code on ned-box (the resume daemon, the park helper) to whoever can act on it.

It tries the managers in NAMED_AGENT_ALERT_RECIPIENTS in turn with send_named_agent_message and stops at the first
whose session has the message. It skips a manager the alert is about, and one the caller's config doesn't list, so a
test config's alerts never reach a real manager. When none has it, it posts the alert on the config's scratchpad to nn-leader.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable, Collection
from datetime import datetime
from pathlib import Path

from nn.named_agents.send_named_agent_message import DEFAULT_MESSAGES_FOLDER, send_named_agent_message
from nn.prompt_file__shared import PromptFileError

# agent_systems_manager owns these tools; coordination_manager is for when that one is stopped or is the agent in trouble.
NAMED_AGENT_ALERT_RECIPIENTS = ("agent_systems_manager", "coordination_manager")
NAMED_AGENT_ALERT_FALLBACK_RECIPIENT = "nn-leader"
SCRATCHPAD_POST_TIMEOUT_S = 120


def send_named_agent_alert(
    sender: str,
    text: str,
    *,
    about: Collection[str],
    configured_agents: Collection[str],
    nn_gdocs: str,
    docs_account: str,
    scratchpad_id: str,
    log: Callable[[str], None],
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    messages_folder: Path = DEFAULT_MESSAGES_FOLDER,
) -> bool:
    """Whether the alert was delivered. Never raises for a failed delivery: each one is logged."""
    for recipient in NAMED_AGENT_ALERT_RECIPIENTS:
        if recipient in about or recipient not in configured_agents:
            continue
        try:
            output = send_named_agent_message(sender, [recipient], text, messages_folder, run, datetime.now())
        except (OSError, PromptFileError) as error:
            log(f"could not message {recipient}: {type(error).__name__}: {error}")
            continue
        if output["output_state"] == "sent":
            return True
        log(" ".join(" ".join(output["reasons"]).split()))
    post = [nn_gdocs, "--account", docs_account, "entry-post", scratchpad_id, "--from", sender, "--to", NAMED_AGENT_ALERT_FALLBACK_RECIPIENT, text]
    try:
        done = run(post, capture_output=True, text=True, timeout=SCRATCHPAD_POST_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        log(f"could not post the alert on the scratchpad: {type(error).__name__}: {error}")
        return False
    if done.returncode != 0:
        log(f"could not post the alert on the scratchpad: exit {done.returncode}: {(done.stderr or done.stdout or '').strip()[-200:]}")
        return False
    return True


if __name__ == "__main__":
    sys.stderr.write(
        "send_named_agent_alert: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.named_agents.send_named_agent_message --from SENDER --to AGENT TEXT\n"
    )
    sys.exit(2)
