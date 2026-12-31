"""The practice program's test before the exercise. run_code_exercise copies it as word_report__test.py."""

from experiments.practice.word_report import build_report


def test_counts_words_and_finds_the_longest():
    assert build_report("a tall tree and a wall") == {"words": 6, "longest": "tall"}
