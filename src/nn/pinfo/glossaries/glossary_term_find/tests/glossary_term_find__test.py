"""Tests of glossary_term_find through its command, with a fake for nn-gdocs."""

import json
import subprocess

import pytest

from nn.pinfo.glossaries.glossary_term_find.glossary_term_find import main


def glossary(*rows):
    return "## Reviews\n| Term | Meaning |\n| --- | --- |\n" + "".join(f"| {names} | {meaning} |\n" for names, meaning in rows)


def write_glossaries(repo, texts):
    """Makes repo a repository whose list of glossaries has just these, and returns their files by name."""
    folder = repo / "src/nn/pinfo/glossaries"
    folder.mkdir(parents=True)
    files = {name: folder / f"{name}.md" for name in texts}
    for name, file in files.items():
        file.write_text(texts[name], encoding="utf-8")
    listed = [{"file": str(file.relative_to(repo)), "agent_name_starts": []} for file in files.values()]
    (folder / "glossaries_list.json").write_text(json.dumps({"glossaries": listed}), encoding="utf-8")
    return files


@pytest.fixture
def find(tmp_path, capsys, monkeypatch):
    """Looks terms up in a live glossary with these rows, the only one in the list."""
    monkeypatch.setenv("HOME", str(tmp_path / "elsewhere"))  # so that a mistake can't reach the real one
    repo = tmp_path / "repo"
    write_glossaries(repo, {"NN_glossary": glossary(("file_only", "From the file."))})

    def run(rows, *terms):
        def nn_gdocs(command, **_):
            return subprocess.CompletedProcess(command, 0, json.dumps({"text": glossary(*rows)}), "")

        code = main(list(terms), home=tmp_path, runner=nn_gdocs, repo=repo)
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


def test_a_term_without_an_entry_gets_the_terms_whose_meaning_has_all_its_words(find):
    rows = [
        ("gate, #door", "Where Cold air meets a WAVE."),
        ("lamp", "A wave that is cold."),
        ("only_one_word", "A cold day."),
        ("parts_of_words", "Scolded by microwaves."),
        ("other", "Something else."),
    ]
    _, result = find(rows, "cold wave", "Cold_Wave", "nowhere", "gate")
    two_words, other_spelling, nowhere, known = result["terms"]
    assert two_words["entries"] == [] and sorted(two_words["in_meanings"]) == ["gate", "lamp"]
    assert sorted(other_spelling["in_meanings"]) == ["gate", "lamp"]
    assert nowhere["in_meanings"] == []
    assert len(known["entries"]) == 1 and "in_meanings" not in known


def test_at_most_ten_terms_are_given_for_their_meaning(find):
    names = [f"gate_{letter}" for letter in "abcdefghijkl"]
    _, result = find([(name, "A cold place.") for name in names], "cold")
    in_meanings = result["terms"][0]["in_meanings"]
    assert len(set(in_meanings)) == len(in_meanings) == 10 and set(in_meanings) <= set(names)


@pytest.fixture
def find_in_two(tmp_path, capsys, monkeypatch):
    """Looks a term up in NN_glossary, which has wave, and sea_glossary, which has tide. Only the docs in live can be read live."""
    monkeypatch.setenv("HOME", str(tmp_path / "elsewhere"))
    repo, home = tmp_path / "repo", tmp_path / "home"
    files = write_glossaries(repo, {"NN_glossary": glossary(("wave", "Wave from the file.")), "sea_glossary": glossary(("tide", "Tide from the file."))})
    config = home / ".config/nn-agents/nn-agents.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"more_glossary_ids": ["sea_doc_id"]}), encoding="utf-8")

    def run(term, *, live, without_file=None):
        def nn_gdocs(command, **_):
            title = "sea_glossary" if "sea_doc_id" in command else "NN_glossary"
            if title not in live:
                return subprocess.CompletedProcess(command, 1, "", "not signed in")
            return subprocess.CompletedProcess(command, 0, json.dumps({"title": title, "text": live[title]}), "")

        if without_file:
            files[without_file].unlink()
        code = main([term], home=home, runner=nn_gdocs, repo=repo)
        return code, json.loads(capsys.readouterr().out)

    return run


@pytest.mark.parametrize(
    ("live", "meaning"),
    [
        pytest.param({}, "Tide from the file.", id="from its file"),
        pytest.param({"sea_glossary": glossary(("tide", "Tide from the doc."))}, "Tide from the doc.", id="live"),
    ],
)
def test_a_term_only_in_the_second_glossary_is_found_and_that_glossary_named(find_in_two, live, meaning):
    code, result = find_in_two("tide", live={"NN_glossary": glossary(("wave", "Wave from the doc."))} | live)
    assert code == 0
    assert result["terms"][0]["entries"] == [{"glossary": "sea_glossary", "names": ["tide"], "meaning": meaning}]


def test_a_term_in_two_glossaries_gets_both_entries_with_that_of_NN_glossary_first(find_in_two):
    live = {"NN_glossary": glossary(("wave", "Agents that start together.")), "sea_glossary": glossary(("wave", "Moving water."))}
    code, result = find_in_two("wave", live=live)
    assert code == 0
    assert result["terms"][0]["entries"] == [
        {"glossary": "NN_glossary", "names": ["wave"], "meaning": "Agents that start together."},
        {"glossary": "sea_glossary", "names": ["wave"], "meaning": "Moving water."},
    ]


@pytest.mark.parametrize(("unread", "term"), [("NN_glossary", "tide"), ("sea_glossary", "wave")])
def test_a_glossary_that_cannot_be_read_at_all_is_an_error_that_names_it(find_in_two, unread, term):
    code, result = find_in_two(term, live={}, without_file=unread)
    assert (code, result["output_state"]) == (2, "error")
    assert unread in " ".join(result["reasons"])
