import json
import subprocess
from datetime import datetime

import pytest

from nn.agent_systems.named_agents.named_agent_start_context import (
    build_named_agent_start_context,
    describe_named_agent_start_identities,
)

FOLDER = "folder-1"

SCRATCHPAD_ID = "scratchpad-1"

HANDOFF_DOC_ID = "state-1"

CURSOR = "[2026-12-09 09:00 PST — nn-leader → trial]"

HANDOFF_DOC = f"""Index: NN Working Docs · Owner: trial · Status: #placeholder · #edit

Last updated: 2026-12-09 09:01 PST · Status: parked · Last scratchpad entry handled: {CURSOR}
## 0. First Actions on Waking
1. Do the thing.
"""

SCRATCHPAD = f"""Intro text.
[2026-12-09 08:00 PST — agy → trial] Old entry, before the cursor.
{CURSOR} The cursor entry.
[2026-12-09 09:05 PST — agy → nn-leader, trial] Please review PR 71.
Second line of that entry.

[2026-12-09 09:06 PST — trial → nn-leader] My own entry.
[2026-12-09 09:07 PST — trial-park → nn-leader, trial] A park alert.
[2026-12-09 09:08 PST — named-agent-resume-daemon → trial] A daemon alert.
[2026-12-09 09:09 PST — tools_manager → nn-leader] Not for trial.
[2026-12-09 09:10 PST — nn-leader → Trial] Second entry for trial.
"""

OPENING = "Start up as trial."

PROVENANCE = "The text above this line came from named_agent_start's launch command; the user did not type it."


class FakeRun:
    """Stands in for subprocess.run: answers gh and nn-gdocs from set values; None as a value means exit 1."""

    def __init__(self, *, login="mac-claude", auth="ok", listing=None, handoff_doc=HANDOFF_DOC, scratchpad=SCRATCHPAD, error=None):
        self.login, self.auth, self.handoff_doc, self.scratchpad, self.error = login, auth, handoff_doc, scratchpad, error
        self.listing = listing if listing is not None else [{"id": HANDOFF_DOC_ID, "name": "NN trial__handoff"}, {"id": "x", "name": "Other"}]
        self.commands = []

    def __call__(self, command, **options):
        self.commands.append(command)
        assert options["timeout"] <= 30 and options["env"]["GH_TOKEN"] == "tok"
        if self.error:
            raise self.error
        if command[0] == "gh":
            return self.answer(command, None if self.login is None else {"login": self.login})
        arguments = command[3:]
        if arguments[:2] == ["auth", "status"]:
            return self.answer(command, None if self.auth is None else {"accounts": [{"account": "claude", "status": self.auth}]})
        if arguments[0] == "list-folder":
            return self.answer(command, {"files": self.listing})
        if arguments == ["read", HANDOFF_DOC_ID]:
            return self.answer(command, None if self.handoff_doc is None else {"text": self.handoff_doc})
        if arguments == ["read", SCRATCHPAD_ID]:
            return self.answer(command, None if self.scratchpad is None else {"text": self.scratchpad})
        raise AssertionError(command)

    @staticmethod
    def answer(command, output):
        if output is None:
            return subprocess.CompletedProcess(command, 1, "", "Drive said no")
        return subprocess.CompletedProcess(command, 0, json.dumps(output), "")


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "nn-agents.json").write_text(json.dumps({"folder_id": FOLDER, "scratchpad_id": SCRATCHPAD_ID}))
    return tmp_path


def build(folder, run, **options):
    return build_named_agent_start_context(
        "trial",
        "mac-claude",
        instructions_folder=folder,
        nn_gdocs=folder / "bin" / "nn-gdocs",
        environment={"GH_TOKEN": "tok"},
        opening=OPENING,
        provenance=PROVENANCE,
        run=run,
        **{"now": lambda: datetime.fromisoformat("2026-12-09T17:30:00+00:00"), **options},
    )


@pytest.mark.parametrize("is_resume", [False, True])
@pytest.mark.parametrize(
    ("utc", "pacific"),
    [
        ("2026-07-09T17:30:00", "2026-07-09 10:30 PDT"),
        ("2026-12-09T17:30:00", "2026-12-09 09:30 PST"),
        ("2026-03-08T09:59:00", "2026-03-08 01:59 PST"),  # the last minute before the clocks change
        ("2026-03-08T10:00:00", "2026-03-08 03:00 PDT"),
        ("2026-11-01T08:59:00", "2026-11-01 01:59 PDT"),
        ("2026-11-01T09:00:00", "2026-11-01 01:00 PST"),
    ],
)
def test_the_prompts_time_is_pacific_time_with_the_zone_that_applies(folder, is_resume, utc, pacific):
    prompt = build(folder, FakeRun(), is_resume=is_resume, now=lambda: datetime.fromisoformat(f"{utc}+00:00"))
    assert pacific in prompt


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [
        (
            json.dumps({"repositories": [{"full_name": "nedsnodes/NN"}, {"full_name": "nedsnodes/nn-gdocs"}]}),
            "- gh api installation/repositories: ok, as the GitHub App nn-x[bot], reaching nedsnodes/NN, nedsnodes/nn-gdocs",
        ),
        (json.dumps({"repositories": []}), "reaching no repositories: stop and tell nn-leader"),
        ("{}", "- gh api installation/repositories: not checked ('repositories'); run it yourself, and tell nn-leader if gh can't act as nn-x"),
    ],
)
def test_an_app_session_checks_what_its_token_reaches_not_gh_api_user(tmp_path, stdout, expected):
    commands = []

    def run(command, **options):
        commands.append(command)
        return subprocess.CompletedProcess(command, 0 if command[0] == "gh" else 1, stdout, "offline")

    lines = describe_named_agent_start_identities("nn-claude", tmp_path / "nn-gdocs", run, {"NN_GITHUB_APP": "nn-x"})
    assert expected in lines[0] and commands[0] == ["gh", "api", "installation/repositories"]
