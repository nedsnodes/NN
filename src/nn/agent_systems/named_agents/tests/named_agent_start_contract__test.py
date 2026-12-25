"""Tests of the promises in section 2 of agent_systems__contract, through the functions that it names."""

import json

import pytest

from nn.agent_systems.named_agents.named_agent_start import main

NAME, ACCOUNT = "trial", "test-account"
OLD_ID = "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8"


@pytest.mark.parametrize("options", [[], ["--dry-run"]], ids=["real", "dry-run"])
@pytest.mark.parametrize(("transcript", "resumed"), [("", False), ("{}\n", True)], ids=["empty", "not empty"])
def test_a_crashed_session_is_resumed_only_if_its_transcript_is_not_empty(box, capsys, options, transcript, resumed):
    box.record.write_text(json.dumps({"session_id": OLD_ID, "resumed_at": None}))
    box.write_transcript(OLD_ID, text=transcript)
    assert main([NAME, ACCOUNT, *options], box.start_paths, run=box.run) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["resumed"] is resumed and (output["session_id"] == OLD_ID) is resumed


def test_a_new_session_after_an_empty_transcript_starts_on_the_newest_main(box, capsys):
    box.record.write_text(json.dumps({"session_id": OLD_ID, "resumed_at": None}))
    box.write_transcript(OLD_ID, text="")
    newest = box.move_main()
    assert main([NAME, ACCOUNT], box.start_paths, run=box.run) == 0
    assert box.git("rev-parse", "HEAD") == newest
    assert json.loads(box.record.read_text())["session_id"] == json.loads(capsys.readouterr().out)["session_id"]
