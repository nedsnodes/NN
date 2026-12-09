import pytest

from experiments.cold_read_prompt_ab.cold_read_ab_run import ColdReadAbError, add_sentence_ids, apply_seeds, job_order
from experiments.cold_read_prompt_ab.cold_read_ab_score import agreement, anchor_is_valid, pool_findings, score_run, summarize

TARGET = "Alpha beta gamma.\nDelta epsilon zeta. Eta theta.\n"


def test_anchor_valid_unique_exact():
    assert anchor_is_valid("beta gamma", TARGET)


def test_anchor_strips_sentence_ids_and_quotes():
    assert anchor_is_valid('"[s2] Delta epsilon"', TARGET)


def test_anchor_invalid_when_missing_repeated_or_not_text():
    assert not anchor_is_valid("omega", TARGET)
    assert not anchor_is_valid("a", "a a")
    assert not anchor_is_valid(None, TARGET)
    assert not anchor_is_valid("", TARGET)


def test_apply_seeds_refuses_missing_or_repeated_find():
    with pytest.raises(ColdReadAbError):
        apply_seeds("x y", [{"id": "S1", "find": "z", "replace": "w"}], "d")
    with pytest.raises(ColdReadAbError):
        apply_seeds("x x", [{"id": "S1", "find": "x", "replace": "w"}], "d")
    assert apply_seeds("x y", [{"id": "S1", "find": "y", "replace": "w"}], "d") == "x w"


def test_add_sentence_ids_numbers_lines_and_sentences():
    out = add_sentence_ids("A one. B two.\n\n---\nC three.")
    assert out == "[s1] A one. [s2] B two.\n\n---\n[s3] C three.\n"


def test_job_order_covers_every_job_once():
    jobs = job_order(["d1", "d2"], 3)
    assert len(jobs) == len(set(jobs)) == 18


def _runs():
    return [
        {"rep": 1, "doc": "d", "arm": "a", "findings": [{"anchor": "beta gamma", "problem": "p1"}, {"anchor": "nope", "problem": "p2"}]},
        {"rep": 1, "doc": "d", "arm": "b", "findings": [{"anchor": "Eta theta", "problem": "p3"}]},
        {"rep": 1, "doc": "d", "arm": "c", "findings": None},
    ]


def test_pool_is_deterministic_and_skips_failed_runs():
    a = pool_findings(_runs(), "d", 1)
    b = pool_findings(_runs(), "d", 1)
    assert [f["problem"] for f in a] == [f["problem"] for f in b]
    assert len(a) == 3 and {f["id"] for f in a} == {"F001", "F002", "F003"}


def test_score_run_counts_seed_hits_verdicts_and_unjudged():
    runs = _runs()
    pooled = pool_findings(runs, "d", 1)
    by_problem = {f["problem"]: f["id"] for f in pooled}
    seeds = {by_problem["p1"]: {"seed": "S1"}}
    value = {by_problem["p1"]: {"verdict": "wrong"}, by_problem["p2"]: {"verdict": "minor"}}
    row = score_run(runs[0], pooled, value, seeds, TARGET, 2)
    assert row["seed_recall"] == 0.5 and row["fix"] == 1 and row["minor"] == 1 and row["wrong"] == 0
    assert row["value_judged_seed_wrong"] == 1 and row["wrong_rate"] == 0.0 and row["anchor_valid_rate"] == 0.5
    row_b = score_run(runs[1], pooled, {}, {}, TARGET, 2)
    assert row_b["unjudged"] == 1 and row_b["wrong_rate"] is None


def test_agreement_counts_shared_findings_only():
    a = {"F1": {"verdict": "fix"}, "F2": {"verdict": "wrong"}, "F3": {"verdict": "minor"}}
    b = {"F1": {"verdict": "minor"}, "F2": {"verdict": "wrong"}}
    assert agreement(a, b) == {"findings": 2, "same_verdict": 0.5, "same_wrong_call": 1.0}
    assert agreement(a, {})["same_verdict"] is None


def test_summarize_reports_mean_and_range():
    rows = [
        {
            "arm": "a",
            "seed_recall": 0.5,
            "fix": 1,
            "minor": 0,
            "wrong": 0,
            "wrong_rate": 0.0,
            "anchor_valid_rate": 1.0,
            "cost_usd": 0.1,
            "wall_s": 10,
            "output_tokens": 5,
        },
        {
            "arm": "a",
            "seed_recall": 1.0,
            "fix": 3,
            "minor": 1,
            "wrong": 1,
            "wrong_rate": None,
            "anchor_valid_rate": 0.5,
            "cost_usd": 0.3,
            "wall_s": 20,
            "output_tokens": 7,
        },
    ]
    s = summarize(rows)["a"]
    assert s["seed_recall"] == {"mean": 0.75, "min": 0.5, "max": 1.0}
    assert s["wrong_rate"] == {"mean": 0.0, "min": 0.0, "max": 0.0}
