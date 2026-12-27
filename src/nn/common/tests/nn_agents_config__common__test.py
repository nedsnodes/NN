"""Tests of section 15 of agent_systems__contract."""

import json

import pytest

from nn.common.nn_agents_config__common import NnAgentsConfigError, find_branch_agent, nn_agents_config_path, read_nn_agents_config

AGENTS = {"trial": {"github_account": "nn-claude"}, "trial_coder": {"github_account": "nn-claude"}}


def test_the_config_is_in_the_given_home_or_in_the_users_own(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "own"))
    assert nn_agents_config_path(tmp_path / "given") == tmp_path / "given/.config/nn-agents/nn-agents.json"
    assert nn_agents_config_path() == tmp_path / "own/.config/nn-agents/nn-agents.json"


@pytest.mark.parametrize("config", [{"agents": AGENTS, "unknown": "é", "park_quiet_wait_s": "600"}, {}], ids=["with unusual keys", "empty"])
def test_an_object_comes_back_whole_and_no_key_is_checked(tmp_path, config):
    path = tmp_path / "nn-agents.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    assert read_nn_agents_config(path) == config


UNUSABLE = {"missing": None, "not UTF-8": b'{"a": "\xff"}', "empty": b"", "not JSON": b"{agents}", "a list": b"[]", "null": b"null"}


@pytest.fixture
def error_text(tmp_path):
    def read(content):
        path = tmp_path / "nn-agents.json"
        path.unlink(missing_ok=True)
        if content is not None:
            path.write_bytes(content)
        with pytest.raises(NnAgentsConfigError) as caught:
            read_nn_agents_config(path)
        assert str(path) in str(caught.value)
        return str(caught.value).replace(str(path), "").strip(" :.'\"")

    return read


@pytest.mark.parametrize("content", UNUSABLE.values(), ids=UNUSABLE)
def test_an_unusable_file_raises_an_error_that_names_the_file_and_the_cause(error_text, content):
    assert error_text(content)


def test_a_folder_in_place_of_the_file_raises_the_same_error(tmp_path):
    with pytest.raises(NnAgentsConfigError, match=str(tmp_path)) as caught:
        read_nn_agents_config(tmp_path)
    assert str(caught.value).replace(str(tmp_path), "").strip(" :.'\"")


def test_the_error_tells_a_missing_file_from_one_that_is_not_json_and_from_a_list(error_text):
    assert issubclass(NnAgentsConfigError, ValueError)
    assert len({error_text(UNUSABLE[cause]) for cause in ("missing", "not JSON", "a list")}) == 3


@pytest.mark.parametrize(
    ("branch", "agent"),
    [
        ("trial/fix", "trial"),
        ("trial_coder/fix", "trial_coder"),
        ("trial/fix/more", "trial"),
        ("main", None),
        ("trial", None),
        ("other/fix", None),
        ("fix/trial", None),
        ("/fix", None),
    ],
)
def test_a_branch_is_named_for_the_agent_before_its_first_slash(branch, agent):
    assert find_branch_agent(branch, AGENTS) == agent
