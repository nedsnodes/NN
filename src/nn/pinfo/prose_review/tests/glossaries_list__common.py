"""The list of NN's glossaries that a test uses instead of the real one: only NN_glossary, or three glossaries with a fake of nn-gdocs for the other two.

The conftest.py of each tests/ folder whose programs read glossaries imports the fixtures.
"""

import json
from pathlib import Path

import pytest

REPO = next(parent for parent in Path(__file__).resolve().parents if (parent / "pyproject.toml").exists())
LIST_FILE = "src/nn/pinfo/glossaries/glossaries_list.json"
NN_GLOSSARY_FILE = "src/nn/pinfo/glossaries/docs/NN_glossary.md"
MORE_FILES = {"walrus__glossary": "src/nn/walrus/walrus__glossary.md", "heron__glossary": "src/nn/heron/heron__glossary.md"}
MORE_IDS = {"walrus__glossary": "1Walrus", "heron__glossary": "1Heron"}
# The terms of each glossary's two tables. None stands in another glossary.
TERMS = {
    "NN_glossary": (["otter_den"], ["otter_tail"]),
    "walrus__glossary": (["walrus_whisker"], ["walrus_pool"]),
    "heron__glossary": (["heron_leg", "#heron_tag", "__heron_song"], ["heron_nest"]),
}


def meaning(term, source="Live"):
    """What a glossary says of its term: another text in the live doc than in the file."""
    return f"{source}: the meaning of {term}."


def tables(name, source="Live"):
    return [{term: meaning(term, source) for term in terms} for terms in TERMS[name]]


def small_glossary(first, second):
    """The text of a glossary, from the meanings by names of its two tables. The second one's head is bold. A third table holds no terms, as its head says."""
    first, second = ("".join(f"| {names} | {text} |\n" for names, text in table.items()) for table in (first, second))
    line = "| --- | --- |\n"
    return (
        f"Owner: someone\n\nThis page is for everyone who writes here.\n\n## Common\n| Term | Meaning |\n{line}{first}"
        f"\nThis line stands between two tables.\n\n## More\n| **Term** | **Meaning** |\n{line}{second}"
        f"\n## Files\n| File | What it holds |\n{line}| walrus_tusk | All that we know of tusks. |\n\nThe end.\n"
    )


def write_file(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_glossaries_list(root, agent_name_starts):
    """agent_name_starts has, by the file of each glossary, how the names of its subsystem's agents begin."""
    glossaries = [{"file": file, "agent_name_starts": starts} for file, starts in agent_name_starts.items()]
    write_file(root / LIST_FILE, json.dumps({"glossaries": glossaries}))


@pytest.fixture(scope="session")
def root_with_one_glossary(tmp_path_factory):
    root = tmp_path_factory.mktemp("one_glossary")
    write_glossaries_list(root, {NN_GLOSSARY_FILE: []})
    write_file(root / NN_GLOSSARY_FILE, (REPO / NN_GLOSSARY_FILE).read_text(encoding="utf-8"))
    return root


@pytest.fixture(autouse=True)
def one_glossary(monkeypatch, root_with_one_glossary):
    """So no test changes its result on the day that the real list gets a second glossary."""
    monkeypatch.setattr("nn.pinfo.prose_review.glossary_read__common.REPO_ROOT", root_with_one_glossary)


class ThreeGlossaries:
    """answers has what the fake nn-gdocs gives for each ID of walrus__glossary and heron__glossary."""

    def __init__(self, root: Path, home: Path):
        self.home = home
        self.answers: dict[str, object] = {
            MORE_IDS[name]: {"output_state": "ok", "document_id": MORE_IDS[name], "title": name, "text": small_glossary(*tables(name))} for name in MORE_IDS
        }
        write_glossaries_list(root, {NN_GLOSSARY_FILE: [], MORE_FILES["walrus__glossary"]: ["walrus"], MORE_FILES["heron__glossary"]: ["heron"]})
        for name, file in {"NN_glossary": NN_GLOSSARY_FILE, **MORE_FILES}.items():
            write_file(root / file, small_glossary(*tables(name, "File")))
        self.write_ids("heron__glossary", "walrus__glossary")

    def write_ids(self, *names):
        write_file(self.home / ".config/nn-agents/nn-agents.json", json.dumps({"agents": {}, "more_glossary_ids": [MORE_IDS[name] for name in names]}))

    def fail(self, name, failure):
        """failure is what the read of this glossary raises or gives, or None if more_glossary_ids doesn't have its ID."""
        if failure is None:
            self.write_ids(*(other for other in MORE_IDS if other != name))
        else:
            self.answers[MORE_IDS[name]] = failure


@pytest.fixture
def three_glossaries(tool, tmp_path, monkeypatch):
    """tool is the fixture of the folder's own conftest.py or test file. Its home is tmp_path / "home", and its fake nn-gdocs looks in more_glossaries."""
    three = ThreeGlossaries(tmp_path / "three_glossaries", tmp_path / "home")
    monkeypatch.setattr("nn.pinfo.prose_review.glossary_read__common.REPO_ROOT", tmp_path / "three_glossaries")
    tool.more_glossaries = three.answers
    return three
