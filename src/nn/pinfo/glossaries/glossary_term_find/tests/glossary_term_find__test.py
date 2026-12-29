"""Tests of glossary_term_find through its command, with a fake for nn-gdocs."""

import json
import subprocess

import pytest

from nn.pinfo.glossaries.glossary_term_find.glossary_term_find import main


def glossary(*rows):
    return "## Reviews\n| Term | Meaning |\n| --- | --- |\n" + "".join(f"| {names} | {meaning} |\n" for names, meaning in rows)


@pytest.fixture
def find(tmp_path, capsys, monkeypatch):
    """Looks terms up in a live glossary with these rows."""
    monkeypatch.setenv("HOME", str(tmp_path / "elsewhere"))  # so that a mistake can't reach the real one

    def run(rows, *terms):
        def nn_gdocs(command, **_):
            return subprocess.CompletedProcess(command, 0, json.dumps({"text": glossary(*rows)}), "")

        code = main(list(terms), home=tmp_path, runner=nn_gdocs)
        return code, json.loads(capsys.readouterr().out)

    return run


def test_each_term_gets_all_its_entries_with_suggestions_accepted(find):
    rows = [
        ("cold_read, #cold", "A review by [-SUGGESTED_DEL:an old][+SUGGESTED_INS:a new] reader."),
        ("wave", "Agents that start together."),
        ("cold_read", "A look into the fridge."),
    ]
    code, result = find(rows, "cold_read", "wave")
    assert code == 0
    assert [(one["term"], one["entries"]) for one in result["terms"]] == [
        (
            "cold_read",
            [
                {"glossary": "NN_glossary", "names": ["cold_read", "#cold"], "meaning": "A review by a new reader."},
                {"glossary": "NN_glossary", "names": ["cold_read"], "meaning": "A look into the fridge."},
            ],
        ),
        ("wave", [{"glossary": "NN_glossary", "names": ["wave"], "meaning": "Agents that start together."}]),
    ]


@pytest.mark.parametrize(
    ("name", "term"),
    [
        ("cold_read", "Cold Read"),
        ("cold_read", "#cold-read"),
        ("cold_read", "$cold_read"),
        ("cold_read", "__cold_read"),
        ("cold_read", "NN_cold_read"),
        ("#Cold-Read", "cold_read"),
        ("$cold read", "cold_read"),
        ("__cold_read", "cold_read"),
        ("NN_cold_read", "cold_read"),
        ("chill, #cold_read", "cold read"),
    ],
)
def test_the_spelling_of_the_term_or_of_the_entry_makes_no_difference(find, name, term):
    code, result = find([("wave", "Another."), (name, "The one.")], term)
    assert code == 0
    assert [entry["meaning"] for entry in result["terms"][0]["entries"]] == ["The one."]


@pytest.mark.parametrize(
    ("names", "term", "similar"),
    [
        pytest.param(["cold_read", "wave", "#cold_big_wave", "gate"], "Wave cold", {"#cold_big_wave"}, id="names with all words"),
        pytest.param(["cold_read", "wave", "gate"], "cold wave", {"cold_read", "wave"}, id="names with one word"),
        pytest.param(["gate"], "cold wave", set(), id="none"),
    ],
)
def test_a_term_without_an_entry_gets_similar_names(find, names, term, similar):
    code, result = find([(name, "Something.") for name in names], names[-1], term)
    known, unknown = result["terms"]
    assert code == 1 and len(known["entries"]) == 1 and unknown["entries"] == []
    assert set(unknown["similar"]) == similar


def test_at_most_ten_similar_names_are_given(find):
    names = [f"cold_{letter}" for letter in "abcdefghijkl"]
    code, result = find([(name, "Something.") for name in names], "cold")
    similar = result["terms"][0]["similar"]
    assert code == 1 and len(set(similar)) == len(similar) == 10 and set(similar) <= set(names)
