"""Tests of the command review_results (prose_review__contract, section 11): what settle writes on each finding, and each number of report.

The run lines that the cold reads write are tested beside the other tests of those programs."""

import json
import re
import subprocess
from datetime import UTC, datetime, timedelta

import pytest

from nn.pinfo.prose_review.review_results.review_results import main

NOW = datetime(2026, 12, 30, 20, tzinfo=UTC)
STATES = {0: ["settled", "reported"], 2: ["error"]}
# As check_cold_read gives it: a link is only its words, and a list item has no number
TEXT = "The seal sleeps, on the ROCK.\nIt eats\nfresh fish. See the pool rules first.\nOpen the gate.\nCount the crabs.\n"
STANDS, GONE = "It eats fresh fish", "The otter sings at noon"


def finding(number, quote=STANDS, *found_by, severity="stuck", quote_found=True, judged=True):
    found = {"id": f"f{number}", "severity": severity, "found_by": list(found_by or ["defect_hunt"]), "quote": quote}
    return found | {"quote_found": quote_found, "repeats_judged": judged}


def reader(name, *, state="answered", cost=0.1, prompt="p1"):
    made = {"reader": name, "model": "some-model", "effort": "high", "prompt_version": prompt, "output_state": state, "cost_usd": cost, "seconds": 9}
    return made | {"passes": None}


def run_line(run_id, *findings, at=NOW - timedelta(hours=5), kind="fast", target="google_doc", words=1000, settled_by="text", readers=None):
    of = {"type": target, "id": f"DOC-{run_id}", "tab_id": "t.0", "title": f"page_{run_id}", "version": "REV", "words": words}
    line = {"run_id": run_id, "at": at.isoformat(), "kind": kind, "started_by": None, "target": of, "settled_by": settled_by}
    return line | {"readers": readers or [reader("defect_hunt")], "findings": list(findings), "other_cost_usd": 0, "backfilled": False}


def outcome_line(run_id, source, *words, at=NOW - timedelta(hours=1)):
    """The words are the results of f1, f2 and so on."""
    line = {"run_id": run_id, "at": at.isoformat(), "source": source, "results": {f"f{number}": word for number, word in enumerate(words, 1)}}
    return line | ({} if source == "text" else {"real_faults": None})


def queue_line(length, *, days_ago):
    line = {"at": (NOW - timedelta(days=days_ago)).isoformat(), "queue_length": length, "docs_held_back_by_owner_limit": 3, "reads_per_run": 2}
    line |= {"owners_with_two_unrecorded_docs": ["some_manager"], "longest_waiting_doc": f"page_of_{length}__notes"}
    return line | {"longest_waiting_since": "2026-12-26T00:00:00+00:00"}


class Tool:
    """texts has what check_cold_read gives for a doc, by the doc's ID: its text, None for an answer without one, or an exception."""

    def __init__(self, folder, capsys):
        self.capsys, self.home, self.gate_folder, self.now = capsys, folder / "home", folder / "gate", NOW
        self.folder = self.home / ".local/state/NN_logs/pinfo/prose_review/review_results"
        self.texts = {}

    def write(self, *lines, folder=None):
        """Adds the lines, outcome lines to outcomes.jsonl and the others to runs.jsonl."""
        folder = folder or self.folder
        folder.mkdir(parents=True, exist_ok=True)
        for line in lines:
            with (folder / ("outcomes.jsonl" if "results" in line else "runs.jsonl")).open("a", encoding="utf-8") as file:
                file.write(f"{json.dumps(line)}\n")

    def write_queue(self, *lines):
        """The lines of changed_docs_cold_read on its queue."""
        file = self.home / ".local/state/NN_logs/pinfo/prose_review/changed_docs_cold_read/queue.jsonl"
        file.parent.mkdir(parents=True)
        file.write_text("".join(f"{json.dumps(line)}\n" for line in lines), encoding="utf-8")

    def outcomes(self):
        """The results of each run that has an outcome line, by its run_id. A run has at most one in these tests."""
        file = self.folder / "outcomes.jsonl"
        lines = [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()] if file.exists() else []
        assert len({line["run_id"] for line in lines}) == len(lines) and {line["source"] for line in lines} <= {"text"}
        return {line["run_id"]: line["results"] for line in lines}

    def runner(self, cmd, **_):
        assert [str(word) for word in cmd[1:]] == ["--account", "claude", "check_cold_read", cmd[4], "--with_text"], cmd
        text = self.texts[cmd[4]]
        if isinstance(text, Exception):
            raise text
        answer = {"output_state": "changed", "doc_id": cmd[4], "reasons": []} | ({} if text is None else {"text": text})
        return subprocess.CompletedProcess(cmd, 1, json.dumps(answer), "")

    def run(self, *argv):
        code = main(list(argv), home=self.home, gate_folder=self.gate_folder, now=lambda: self.now, runner=self.runner)
        shown = self.capsys.readouterr()
        assert "Traceback" not in shown.err
        result = json.loads(shown.out)
        assert result["output_state"] in STATES[code], result
        return code, result

    def rows(self, *argv):
        """The rows of the table, by group, kind and reader, and the whole result."""
        code, result = self.run("report", "--format", "json", *argv)
        assert (code, result["output_state"]) == (0, "reported")
        rows = {(row["group"], row["kind"], row["reader"]): row for row in result["rows"]}
        assert len(rows) == len(result["rows"])
        return rows, result


@pytest.fixture
def tool(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "elsewhere"))  # so that a mistake can't reach the real one
    return Tool(tmp_path, capsys)


# settle


def test_settle_says_which_quotes_are_gone_and_leaves_the_other_runs_alone(tool):
    settled = {
        "gone": ([finding(1, GONE)], ["quote_gone"]),
        "other_letters": ([finding(1, "the SEAL sleeps on\nthe rock")], ["quote_stands"]),
        "link": ([finding(1, "See [the pool rules](https://example.com/pool) first")], ["quote_stands"]),
        "list_numbers": ([finding(1, "1. Open the gate.\n2. Count the crabs")], ["quote_stands"]),
        "not_found": ([finding(1, GONE, quote_found=False)], ["unknown"]),
        "no_quote": ([finding(1, None)], ["unknown"]),
        "three": ([finding(1, GONE), finding(2), finding(3, None)], ["quote_gone", "quote_stands", "unknown"]),
    }
    tool.write(*(run_line(name, *findings) for name, (findings, _) in settled.items()))
    tool.write(
        run_line("young", finding(1), at=NOW - timedelta(hours=2)),
        run_line("old", finding(1), at=NOW - timedelta(hours=49)),
        run_line("by_owner", finding(1), settled_by="owner"),
        run_line("never", finding(1), settled_by=None),
        run_line("no_findings"),
        run_line("done", finding(1, GONE)),
    )
    tool.write(outcome_line("done", "text", "quote_stands"))
    tool.write(run_line("pull", finding(1), kind="code_review", target="pull_request"), folder=tool.gate_folder)
    tool.texts = dict.fromkeys([f"DOC-{name}" for name in (*settled, "young", "old", "by_owner", "never", "no_findings", "done", "pull")], TEXT)
    expected = {name: {f"f{number}": word for number, word in enumerate(words, 1)} for name, (_, words) in settled.items()}
    before = tool.outcomes()

    code, planned = tool.run("settle", "--dry_run")
    assert (code, planned["output_state"], planned["runs_settled"]) == (0, "settled", len(settled)) and tool.outcomes() == before
    code, result = tool.run("settle")
    assert (code, result["output_state"], result["runs_settled"], result["runs_left"], result["warnings"]) == (0, "settled", len(settled), 1, [])
    assert tool.outcomes() == before | expected


@pytest.mark.parametrize("failure", [subprocess.TimeoutExpired("nn-gdocs", 60), None], ids=["the call takes too long", "an answer without a text"])
def test_settle_tries_a_doc_that_can_not_be_read_again_at_the_next_start(tool, failure):
    tool.write(run_line("bad", finding(1, GONE)), run_line("good", finding(1, GONE)))
    tool.texts = {"DOC-bad": failure, "DOC-good": TEXT}
    code, result = tool.run("settle")
    assert (code, result["output_state"], result["runs_settled"], result["runs_left"]) == (0, "settled", 1, 1)
    assert tool.outcomes() == {"good": {"f1": "quote_gone"}}
    [warning] = result["warnings"]
    assert "DOC-bad" in warning or "page_bad" in warning
    tool.now, tool.texts["DOC-bad"] = NOW + timedelta(hours=4), TEXT
    code, result = tool.run("settle")
    assert (code, result["runs_settled"], result["runs_left"]) == (0, 1, 0) and set(tool.outcomes()) == {"good", "bad"}


def test_settle_fails_only_if_several_docs_were_due_and_none_could_be_read(tool):
    tool.write(run_line("slow", finding(1, GONE)), run_line("no_text", finding(1)))
    tool.texts = {"DOC-slow": subprocess.TimeoutExpired("nn-gdocs", 60), "DOC-no_text": None}
    code, result = tool.run("settle")
    assert (code, result["output_state"]) == (2, "error") and tool.outcomes() == {}
    tool.now, tool.texts = NOW + timedelta(hours=4), {"DOC-slow": TEXT, "DOC-no_text": TEXT}
    code, result = tool.run("settle")
    assert (code, result["output_state"], result["runs_settled"], result["runs_left"]) == (0, "settled", 2, 0)
    settled = {"slow": {"f1": "quote_gone"}, "no_text": {"f1": "quote_stands"}}
    assert tool.outcomes() == settled

    # Only one doc is due, with two runs: it may be in the trash
    second = run_line("trashed_2", finding(1))
    second["target"]["id"] = "DOC-trashed"
    tool.write(run_line("trashed", finding(1)), second, run_line("young", finding(1), at=tool.now - timedelta(hours=2)))
    tool.texts = {"DOC-trashed": None, "DOC-young": TEXT}
    code, result = tool.run("settle")
    assert (code, result["output_state"], result["runs_settled"], result["runs_left"]) == (0, "settled", 0, 3)
    assert any("DOC-trashed" in warning or "page_trashed" in warning for warning in result["warnings"]) and tool.outcomes() == settled


# report

NUMBERS = {"runs", "findings_per_run", "findings_per_1000_words", "by_severity", "alone_share", "taken_share", "mistaken_share", "quote_gone_share"}
NUMBERS |= {"settled_findings", "compared_findings", "cost_per_run", "cost_per_taken"}
NOTHING_KNOWN = dict.fromkeys(["alone_share", "taken_share", "mistaken_share", "quote_gone_share", "cost_per_run", "cost_per_taken"])


def check_row(row, **expected):
    assert set(row) >= NUMBERS | {"first_day"}
    for name, value in expected.items():
        assert row[name] == (pytest.approx(value, abs=0.001) if isinstance(value, float) else value), (name, row)


def test_each_number_of_the_table(tool):
    """The runs A to F of the plan. dh is defect_hunt and gpr general_prompt_reader. Two weeks have rows: that of 2026-12-28 and that of 2026-12-21."""
    dh, gpr, guide, late = "defect_hunt", "general_prompt_reader", "writing_guide_checker", datetime(2026, 12, 29, 12, tzinfo=UTC)
    place, source = "place_reader", "source_checker"  # nobody else looks for what the source_checker does, so neither is counted as alone
    by_both = [finding(1, STANDS, dh, severity="wrong_action"), finding(2, STANDS, gpr), finding(3, STANDS, dh, gpr, severity="wrong_action")]
    by_both += [finding(4, STANDS, dh, severity="lost_time"), finding(5, STANDS, guide)]  # nobody joins the last one with another
    failed = [reader(gpr, state="error", cost=1.5), reader("sentence_restater", state="error", cost=None)]
    three = [finding(number, STANDS, "code_reader", severity="minor") for number in (1, 2, 3)]
    code_review = {"at": late, "kind": "code_review", "target": "pull_request", "readers": [reader("code_reader")]}
    tool.write(
        run_line("A", *by_both, at=late, settled_by="owner", readers=[reader(dh, cost=1.0), reader(gpr, cost=0.5), reader(guide)]),
        outcome_line("A", "owner", "taken", "taken", "taken", "taken", at=NOW - timedelta(hours=9)),
        outcome_line("A", "owner", "taken", "taken", "declined", "not_sent", at=NOW - timedelta(hours=8)),
        run_line("B", finding(1, judged=False), finding(2, judged=False), at=late, words=3000, readers=[reader(dh, cost=2.0), *failed]),
        outcome_line("B", "text", "quote_gone", "quote_stands"),
        run_line("C", at=datetime(2026, 12, 22, 12, tzinfo=UTC), readers=[reader(dh, cost=None, prompt="p0")]),
        run_line("F", finding(1), at=late, kind="reader_choice"),
        run_line("H", finding(1, STANDS, place), finding(2, STANDS, source), at=late, kind="changed_paragraphs", readers=[reader(place), reader(source)]),
        run_line("G", finding(1), at=NOW - timedelta(days=57)),
    )
    tool.write(
        run_line("D", *three, words=2000, **code_review),
        outcome_line("D", "model", "taken", "mistaken", "declined"),
        outcome_line("D", "text", "quote_gone", "quote_gone", "quote_stands"),
        run_line("E", *three, words=None, **code_review),
        outcome_line("E", "model", "taken", "mistaken", "declined"),
        outcome_line("E", "owner", "taken", "taken", "taken"),
        folder=tool.gate_folder,
    )
    queue = [queue_line(length, days_ago=days) for length, days in ((811, 57), (822, 2), (833, 1))]
    tool.write_queue(*queue)
    with (tool.folder / "runs.jsonl").open("a", encoding="utf-8") as file:
        file.write('{"run_id": "cut_off", "at": "2026-12-2')

    rows, result = tool.rows()
    new, old = "2026-12-28", "2026-12-21"
    fast = {(new, "fast", name) for name in (dh, gpr, guide, "sentence_restater")}
    paragraphs = [(new, "changed_paragraphs", name) for name in (place, source)]
    assert set(rows) == fast | {(new, "code_review", "code_reader"), (old, "fast", dh), *paragraphs}
    assert [rows[row]["alone_share"] for row in paragraphs] == [None, None]
    assert [rows[row]["findings_per_1000_words"] for row in paragraphs] == [1, None]  # the source_checker reads more than the words of the run
    assert [row["group"] for row in result["rows"]] == [new] * 7 + [old] and len(result["warnings"]) == 1
    assert result["queue"] == queue[1:]
    row = rows[new, "fast", dh]
    check_row(row, runs=2, findings_per_run=2.5, findings_per_1000_words=1.25, by_severity={"wrong_action": 2, "stuck": 2, "lost_time": 1}, alone_share=2 / 3)
    check_row(row, taken_share=0.5, settled_findings=2, mistaken_share=None, quote_gone_share=0.5, compared_findings=2, cost_per_run=1.5, cost_per_taken=1.0)
    row = rows[new, "fast", gpr]
    check_row(row, runs=1, findings_per_run=2.0, findings_per_1000_words=2.0, by_severity={"stuck": 1, "wrong_action": 1}, alone_share=0.5, taken_share=0.5)
    check_row(row, settled_findings=2, quote_gone_share=None, compared_findings=0, cost_per_run=1.0, cost_per_taken=0.5)
    check_row(rows[new, "fast", "sentence_restater"], runs=0)
    check_row(rows[new, "fast", guide], runs=1, findings_per_run=1.0, alone_share=None)
    row = rows[new, "code_review", "code_reader"]
    check_row(row, runs=2, taken_share=4 / 6, mistaken_share=1 / 6, quote_gone_share=2 / 3, findings_per_1000_words=1.5, alone_share=None)
    check_row(rows[old, "fast", dh], runs=1, findings_per_run=0.0, findings_per_1000_words=0.0, **NOTHING_KNOWN)

    rows, _ = tool.rows("--by", "prompt_version")
    assert rows["p0", "fast", dh]["first_day"] == "2026-12-22" and rows["p1", "fast", dh]["runs"] == 2 and rows["p0", "fast", dh]["runs"] == 1
    rows, _ = tool.rows("--kind", "reader_choice")
    assert set(rows) == {(new, "reader_choice", dh)}

    # In its usual form it prints the same numbers as a text table
    code = main(["report"], home=tool.home, gate_folder=tool.gate_folder, now=lambda: tool.now, runner=tool.runner)
    text = tool.capsys.readouterr().out
    assert "833" in text and "page_of_833__notes" in text and "page_of_822__notes" not in text
    lines = [re.split(r" {2,}", line.strip()) for line in text.splitlines()]
    [names] = [cells for cells in lines if "runs" in cells]
    [row] = [dict(zip(names, cells, strict=True)) for cells in lines if {new, gpr} <= set(cells)]
    assert (code, row["kind"], row["quote_gone_share"]) == (0, "fast", "-")
    assert [float(row[name]) for name in ("runs", "findings_per_run", "alone_share", "taken_share", "cost_per_run")] == [1, 2, 0.5, 0.5, 1]


def test_without_a_log_the_table_is_empty(tool):
    rows, result = tool.rows()
    assert rows == {} and result["queue"] == []
