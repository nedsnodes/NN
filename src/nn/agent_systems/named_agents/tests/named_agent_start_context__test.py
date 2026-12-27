import json
import subprocess

import pytest

from nn.agent_systems.named_agents.named_agent_start_context import describe_named_agent_start_identities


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
