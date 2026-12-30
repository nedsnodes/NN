"""Tests of section 19 of agent_systems__contract."""

import itertools
import json

import pytest

from nn.common.trial_share__common import find_trial_number, is_session_in_trial, read_trial_percentages

TRIAL = "short_park_text"
NUMBERS = {  # the session's number in TRIAL, worked out by hand from the contract: other programs compute the same
    "69ef3db5-fda6-5a05-ae2f-3416872850d9": 0,
    "f428abba-f3c6-50d1-ace0-b15fe2b42d8a": 24,
    "12cc27f2-c3d6-57cb-a1f4-3206d6b6870c": 25,
    "3c64bce0-4f00-54bc-a9fb-a2402a364b87": 99,
    "PR-é1": 46,
}
NUMBER_0, NUMBER_24, NUMBER_25, NUMBER_99, _ = NUMBERS


@pytest.fixture
def write_percentages(tmp_path):
    def write(percentages):
        path = tmp_path / ".config/nn-agents/nn-agents.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"agents": {}, "trial_percentages": percentages}), encoding="utf-8")
        return path

    return write


def test_a_session_is_in_a_trial_if_its_number_is_below_the_percentage_of_the_moment(tmp_path, monkeypatch, capsys, write_percentages):
    assert {session_id: find_trial_number(TRIAL, session_id) for session_id in NUMBERS} == NUMBERS
    assert [find_trial_number("other_trial", session_id) for session_id in list(NUMBERS)[:4]] == [64, 18, 84, 52]

    path = write_percentages({TRIAL: 25})
    assert [is_session_in_trial(TRIAL, session_id, path) for session_id in (NUMBER_24, NUMBER_25)] == [True, False]
    assert not is_session_in_trial("not_in_the_config", NUMBER_0, path)
    write_percentages({TRIAL: 50})
    assert is_session_in_trial(TRIAL, NUMBER_25, path)
    write_percentages({TRIAL: 0})
    assert not is_session_in_trial(TRIAL, NUMBER_0, path)
    write_percentages({TRIAL: 100})
    assert [is_session_in_trial(TRIAL, session_id, path) for session_id in (NUMBER_99, None, "")] == [True, False, False]
    monkeypatch.setenv("HOME", str(tmp_path))
    assert is_session_in_trial(TRIAL, NUMBER_99)
    assert capsys.readouterr() == ("", "")


def test_only_whole_percentages_from_0_to_100_count_and_each_other_one_is_named(tmp_path, write_percentages):
    good = {"at_none": 0, "at_a_quarter": 25, "at_all": 100}
    bad = {"with_true": True, "with_a_fraction": 25.0, "with_a_text": "25", "with_null": None, "with_a_negative": -1, "with_too_much": 101}
    path = write_percentages(good | bad)
    percentages, warnings = read_trial_percentages(path)
    assert percentages == good and len(warnings) == 6
    for trial, value in bad.items():
        assert any(trial in warning and json.dumps(value) in warning.replace(trial, "") for warning in warnings), (trial, warnings)
    number_0 = next(session_id for session_id in map(str, itertools.count()) if find_trial_number("with_true", session_id) == 0)
    assert not is_session_in_trial("with_true", number_0, path)

    write_percentages([TRIAL])
    unusable = [path.read_bytes(), b"not JSON", b"[]", b'{"trial_percentages": {"\xff": 25}}']
    for content in unusable:
        path.write_bytes(content)
        percentages, warnings = read_trial_percentages(path)
        assert (percentages, len(warnings)) == ({}, 1), content
    path.write_text("{}")
    assert [len(part) for part in read_trial_percentages(path)] == [0, 0]
    path.unlink()
    assert [len(part) for part in read_trial_percentages(path)] == [0, 0]
    path.mkdir()
    percentages, warnings = read_trial_percentages(path)
    assert (percentages, len(warnings)) == ({}, 1)
