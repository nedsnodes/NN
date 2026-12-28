"""The chime that the Mac plays just before nn-leader's old chat closes, so that the user stops writing in it.

The user keeps the Mac nearly silent, so the volume is raised for the chime, but only on the Mac's own speakers, never in headphones,
and a muted Mac stays silent. Nothing here can stop a hand-off: what fails is only logged. See agent_systems__contract, section 3.

It is a helper of named_agent_park, not a command.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable

from nn.agent_systems.named_agents.named_agent_park_helper_start import NAMED_AGENT_PARK_MODULE, NamedAgentParkError, Runner, run_named_agent_park_command

CHIME_FILE = "/System/Library/Sounds/Glass.aiff"
CHIME_MIN_VOLUME = 30
CHIME_COMMAND_TIMEOUT_S = 20


def play_hand_off_chime(run: Runner, log: Callable[[str], None]) -> None:
    settings = run_sound_command(["osascript", "-e", "get volume settings"], run, log) or ""
    muted = re.search(r"output muted:(true|false)", settings)
    volume = re.search(r"output volume:(\d+)", settings)  # some outputs, such as a monitor, have "missing value" here
    if muted and muted[1] == "true":
        log("the Mac is muted, so it plays no chime")
        return
    raised = False
    if muted and volume:
        devices = run_sound_command(["system_profiler", "SPAudioDataType", "-json"], run, log)
        if devices is not None and int(volume[1]) < CHIME_MIN_VOLUME and is_output_on_built_in_speakers(devices, log):
            raised = set_volume(CHIME_MIN_VOLUME, run, log)
    if run_sound_command(["afplay", CHIME_FILE], run, log) is not None:
        log("played the chime")
    if raised and volume:
        set_volume(int(volume[1]), run, log)


def set_volume(volume: int, run: Runner, log: Callable[[str], None]) -> bool:
    return run_sound_command(["osascript", "-e", f"set volume output volume {volume}"], run, log) is not None


def is_output_on_built_in_speakers(devices: str, log: Callable[[str], None]) -> bool:
    """devices is what system_profiler SPAudioDataType -json prints. Headphones in the Mac's own socket can be built in too, so the name counts as well."""
    try:
        output = next(
            item for item in json.loads(devices)["SPAudioDataType"][0]["_items"] if item.get("coreaudio_default_audio_output_device") == "spaudio_yes"
        )
        return output["coreaudio_device_transport"] == "coreaudio_device_type_builtin" and output["_name"].endswith("Speakers")
    except (ValueError, LookupError, TypeError, AttributeError, StopIteration) as error:
        log(f"can't tell where the Mac's sound goes, so the volume stays as it is: {type(error).__name__}: {error}")
        return False


def run_sound_command(command: list[str], run: Runner, log: Callable[[str], None]) -> str | None:
    """What the command prints, or None, with a log line, if it failed."""
    try:
        done = run_named_agent_park_command(command, run, timeout=CHIME_COMMAND_TIMEOUT_S)
    except NamedAgentParkError as error:
        log(f"warning: {error}")
        return None
    if done.returncode != 0:
        log(f"warning: {' '.join(command)} exited {done.returncode}: {(done.stderr or '').strip()}")
        return None
    return done.stdout or ""


if __name__ == "__main__":
    print(
        f"named_agent_park: this module is a helper; run the tool instead: uv run --project ~/NN python -m {NAMED_AGENT_PARK_MODULE} NAME GITHUB_ACCOUNT",
        file=sys.stderr,
    )
    sys.exit(2)
