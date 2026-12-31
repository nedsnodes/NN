"""Tests of blind_compare, which has judges of three companies compare two versions of a text (prose_review__contract, section 12)."""

import json
import re
import threading
from collections import Counter
from datetime import UTC, datetime

import pytest

from nn.pinfo.prose_review.blind_compare.blind_compare import main

NOW = datetime(2026, 12, 30, 20, tzinfo=UTC)
LINE = "The start page of the sea guide; keepers read it to learn when to feed a walrus."
JUDGES = {"blind-compare-claude": "claude", "blind-compare-codex": "codex|gpt", "blind-compare-agy": "agy|gemini"}  # by kind: what a warning may call it
CLAUDE, CODEX, AGY = JUDGES
# Each text begins with a word that stands in no other one. Neither the texts nor LINE hold a file's name.
TEXTS = {
    "walrus_old": "Feeding.\n\nThe walrus eats at noon.\n\n\n- Bring  fish.\n",
    "walrus_new": "Meals.\n\nGive the walrus fish at noon.\n\n    one bucket\n",
    "tusk_new": "Teeth.\n\nCount them first.\n",
}
NUMBERS = {"walrus_old": 40, "walrus_new": 70, "tusk_new": 25}
COSTS = {"walrus_new": 0.1, "tusk_new": 0.3}
FAILED = {"output_state": "error", "reasons": ["it broke"], "cost_usd": 0}


def answered(answer, cost=0.1):
    return {"output_state": "answered", "answer": answer, "result": json.dumps(answer), "cost_usd": cost, "wall_s": 1}


class Tool:
    """A judge gives each version its number in NUMBERS, and 10 more to the one that stands as A.

    bonus has what a judge adds to the new version. failures has, by judge and new version, what its calls with the old version as A give: a record, or a
    change of the usual answer, for each start in turn. After the last one, it answers as usual."""

    def __init__(self, folder, capsys):
        self.folder, self.capsys, self.home = folder, capsys, folder / "home"
        self.log = self.home / ".local/state/NN_logs/pinfo/prose_review/blind_compare"
        self.bonus, self.failures, self.models = {}, {}, {}
        self.calls = []  # the judge, the file that stands as A, the one that stands as B, and the brief
        self.lock = threading.Lock()
        for name, text in TEXTS.items():
            self.file(name).write_text(text, encoding="utf-8")

    def file(self, name):
        return self.folder / f"{name}.md"

    def job_runner(self, setup, pack, brief, **_):
        shown = [re.search(rf"^=== {mark} ===\n(.*?)\n=== END OF {mark} ===$", brief, re.DOTALL | re.MULTILINE)[1] for mark in "AB"]
        as_a, as_b = (next(name for name, text in TEXTS.items() if text.strip("\n") == one.strip("\n")) for one in shown)
        with self.lock:
            self.calls.append((setup.kind, as_a, as_b, brief))
            self.models[setup.kind] = setup.model
            start = sum(call[:3] == (setup.kind, as_a, as_b) for call in self.calls)
        bonus = self.bonus.get(setup.kind, 0)
        a, b = (NUMBERS[name] + (0 if name == "walrus_old" else bonus) for name in (as_a, as_b))
        answer = {"output_state": "compared", "A": a + 10, "B": b, "better": "[A] is shorter than [B].", "worst_in_both": "[B] has no end."}
        new = as_b if as_a == "walrus_old" else as_a
        failures = self.failures.get((setup.kind, new), []) if as_a == "walrus_old" else []
        failure = failures[start - 1] if start <= len(failures) else {}
        if failure is FAILED:
            return FAILED
        changed = {field: value for field, value in (answer | failure).items() if value is not None}
        return answered(changed, COSTS[new])

    def start(self, *argv):
        return main([str(word) for word in argv], home=self.home, now=lambda: NOW, job_runner=self.job_runner)

    def run(self, *new, options=()):
        self.calls = []
        code = self.start("--old", self.file("walrus_old"), *(word for name in new for word in ("--new", self.file(name))), "--readers", LINE, *options)
        shown = self.capsys.readouterr()
        assert "Traceback" not in shown.err
        result = json.loads(shown.out)
        assert result["output_state"] == ("error" if code == 2 else "planned" if "--dry_run" in options else "compared") and bool(result.get("reasons")) == (
            code == 2
        )
        return code, result

    def log_lines(self):
        file = self.log / "runs.jsonl"
        return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()] if file.exists() else []

    def judges_named(self, warnings):
        said = " ".join(warnings)
        return {kind for kind, names in JUDGES.items() if self.models.get(kind, kind) in said or re.search(names, said, re.IGNORECASE)}


@pytest.fixture
def tool(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "elsewhere"))  # so that a mistake can't reach the real one
    return Tool(tmp_path, capsys)


def swap_texts(brief, one, other):
    one, other = (TEXTS[name].strip("\n") for name in (one, other))
    assert brief.count(one) == brief.count(other) == 1
    return brief.replace(one, "\0").replace(other, one).replace("\0", other)


def summary(comparison):
    return tuple(comparison[field] for field in ("mean_difference", "lowest_difference", "highest_difference"))


def test_two_new_versions_are_each_compared_with_the_old_one_in_both_orders(tool):
    code, planned = tool.run("walrus_new", "tusk_new", options=["--dry_run"])
    assert (code, planned["calls"], tool.calls, tool.log.exists()) == (0, 12, [], False)

    code, result = tool.run("walrus_new", "tusk_new")
    pairs = [("walrus_old", "walrus_new"), ("walrus_new", "walrus_old"), ("walrus_old", "tusk_new"), ("tusk_new", "walrus_old")]
    assert code == 0 and Counter(call[:3] for call in tool.calls) == Counter((kind, *pair) for kind in JUDGES for pair in pairs)
    for _, as_a, as_b, brief in tool.calls:
        assert LINE in brief and {name for name, text in TEXTS.items() if text.strip("\n") in brief} == {as_a, as_b}
        assert not [name for name in (*TEXTS, str(tool.folder)) if name in brief]
    briefs = {call[:3]: call[3] for call in tool.calls}
    for (kind, as_a, as_b), brief in briefs.items():  # so nothing in it says which version is new
        assert briefs[kind, as_b, as_a] == swap_texts(brief, as_a, as_b)

    walrus, tusk = result["comparisons"]
    assert [one["new"] for one in (walrus, tusk)] == [str(tool.file("walrus_new")), str(tool.file("tusk_new"))]
    assert (summary(walrus), summary(tusk)) == ((30.0, 20, 40), (-15.0, -25, -5))
    said = {
        "old_first": {"better": "[old] is shorter than [new].", "worst_in_both": "[new] has no end."},
        "new_first": {"better": "[new] is shorter than [old].", "worst_in_both": "[old] has no end."},
    }
    for comparison, differences in ((walrus, {"old_first": 20, "new_first": 40}), (tusk, {"old_first": -25, "new_first": -5})):
        answers = {(answer["model"], answer["order"]): answer for answer in comparison["answers"]}
        assert len(comparison["answers"]) == 6 and answers == {
            (model, order): {"model": model, "order": order, "difference": difference, **said[order]}
            for model in tool.models.values()
            for order, difference in differences.items()
        }
    assert "not how well agents work with it" in result["note"] and result["warnings"] == []

    assert [path.stat().st_mode & 0o077 for path in (tool.log, tool.log / "runs.jsonl")] == [0, 0], "another account has a right to it"
    lines = tool.log_lines()
    assert [(line["old_path"], line["new_path"], line["readers"]) for line in lines] == [
        (str(tool.file("walrus_old")), str(tool.file(name)), LINE) for name in ("walrus_new", "tusk_new")
    ]
    assert [summary(line) for line in lines] == [summary(walrus), summary(tusk)]
    assert [line["cost_usd"] for line in lines] == [pytest.approx(0.6), pytest.approx(1.8)]
    for line, (old_first, new_first) in zip(lines, (({40 + 10, 70}, {70 + 10, 40}), ({40 + 10, 25}, {25 + 10, 40})), strict=True):
        numbers = {"old_first": old_first, "new_first": new_first}
        assert len(line["answers"]) == 6 and all(numbers[answer["order"]] <= {*answer.values()} for answer in line["answers"])


TWICE = [FAILED] * 2
USUAL, WITHOUT_CLAUDE, TOO_FEW = (33.3, 20, 50), (30.0, 20, 40), (None, None, None)


@pytest.mark.parametrize(
    ("failures", "expected", "without"),
    [
        pytest.param({CLAUDE: [FAILED]}, USUAL, set(), id="once, with an error"),
        pytest.param({CLAUDE: [{"B": None}]}, USUAL, set(), id="once, and a number is missing"),
        pytest.param({CLAUDE: TWICE}, WITHOUT_CLAUDE, {CLAUDE}, id="twice, with an error"),
        pytest.param({CLAUDE: [{"B": 101}] * 2}, WITHOUT_CLAUDE, {CLAUDE}, id="a number is 101"),
        pytest.param({CLAUDE: [{"B": None}] * 2}, WITHOUT_CLAUDE, {CLAUDE}, id="a number is missing"),
        pytest.param({CLAUDE: [{"output_state": "error"}] * 2}, WITHOUT_CLAUDE, {CLAUDE}, id="another output_state"),
        pytest.param({CLAUDE: TWICE, CODEX: TWICE}, TOO_FEW, {CLAUDE, CODEX}, id="two judges"),
        pytest.param("the log", USUAL, set(), id="the log can't be written"),
    ],
)
def test_a_judge_counts_only_with_both_answers_and_a_comparison_only_with_two_judges(tool, failures, expected, without):
    """claude gives the new version 10 more than the others do, so a mean that wrongly includes it or leaves it out shows. It fails in one order only."""
    tool.bonus = {CLAUDE: 10}
    log_fails = failures == "the log"
    if log_fails:
        tool.log.parent.mkdir(parents=True)
        tool.log.write_text("in the way", encoding="utf-8")
    else:
        tool.failures = {(kind, "walrus_new"): records for kind, records in failures.items()}
    code, result = tool.run("walrus_new", *(["tusk_new"] if expected == TOO_FEW else []))
    comparison, *others = result["comparisons"]
    assert code == (2 if expected == TOO_FEW else 0) and summary(comparison) == expected
    assert Counter(answer["model"] for answer in comparison["answers"]) == {tool.models[kind]: 2 for kind in JUDGES if kind not in without}
    assert tool.judges_named(result["warnings"]) == without and bool(result["warnings"]) == bool(without or log_fails)
    assert [(len(other["answers"]), summary(other)) for other in others] == [(6, (-11.7, -25, 5))] * (expected == TOO_FEW)
    assert [summary(line) for line in tool.log_lines()] == ([] if log_fails else [summary(one) for one in result["comparisons"]])


@pytest.mark.parametrize(
    ("failures", "code", "expected", "answers"),
    [pytest.param([], 0, (30.0, 20, 40), 4, id="both others count"), pytest.param(TWICE, 2, TOO_FEW, 2, id="one of them fails twice")],
)
def test_without_codex_both_other_judges_must_count(tool, failures, code, expected, answers):
    assert tool.run("walrus_new", options=["--without_codex", "--dry_run"])[1]["calls"] == 4
    tool.failures = {(AGY, "walrus_new"): failures}
    got, result = tool.run("walrus_new", options=["--without_codex"])
    [comparison] = result["comparisons"]
    assert (got, summary(comparison), len(comparison["answers"])) == (code, expected, answers)
    assert len({call[:3] for call in tool.calls}) == 4 and set(tool.models) == {CLAUDE, AGY}
    assert not [model for model in tool.models.values() if model.startswith("gpt-")] and CODEX in tool.judges_named(result["warnings"])


@pytest.mark.parametrize(
    ("name", "content"),
    [("tusk_new", None), ("tusk_new", b""), ("tusk_new", b"\xff\xfe\x00"), ("tusk_new", TEXTS["walrus_old"].encode()), ("walrus_old", None)],
    ids=["missing", "empty", "not UTF-8", "the text of OLD", "OLD is missing"],
)
def test_a_file_that_can_not_be_compared_stops_the_run_before_any_call(tool, name, content):
    if content is None:
        tool.file(name).unlink()
    else:
        tool.file(name).write_bytes(content)
    code, result = tool.run("walrus_new", "tusk_new")
    assert (code, result["comparisons"], tool.calls, tool.log.exists()) == (2, [], [], False)


def test_more_than_four_new_versions_are_a_bad_argument(tool):
    with pytest.raises(SystemExit) as stopped:
        tool.run(*["walrus_new"] * 5)
    assert stopped.value.code == 2 and tool.capsys.readouterr().out == "" and tool.calls == []
