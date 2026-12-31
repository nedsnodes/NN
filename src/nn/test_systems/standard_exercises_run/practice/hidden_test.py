"""What the agent's program must do. The agent isn't told of this file; run_code_exercise copies it in once the agent is done."""

import json

import pytest
from experiments.practice.word_report import main


def report(tmp_path, capsys, text, *options):
    file = tmp_path / "text.txt"
    file.write_text(text, encoding="utf-8")
    assert main([str(file), *options]) == 0
    return json.loads(capsys.readouterr().out)


def test_the_option_adds_the_most_frequent_words(tmp_path, capsys):
    text = "Pear fig apple Fig pear FIG kiwi"
    assert report(tmp_path, capsys, text, "--most_common", "3") == {"words": 7, "longest": "apple", "most_common": ["fig", "pear", "apple"]}


def test_there_can_be_fewer_words_than_asked_for(tmp_path, capsys):
    assert report(tmp_path, capsys, "b a", "--most_common", "9")["most_common"] == ["a", "b"]


def test_without_the_option_nothing_changes(tmp_path, capsys):
    assert report(tmp_path, capsys, "one three") == {"words": 2, "longest": "three"}


@pytest.mark.parametrize("number", ["0", "-2"])
def test_a_number_below_1_is_refused(tmp_path, number):
    file = tmp_path / "text.txt"
    file.write_text("a", encoding="utf-8")
    try:
        exit_code = main([str(file), "--most_common", number])
    except SystemExit as stopped:  # as argparse stops; the last line of the program makes a returned 2 the same exit code
        exit_code = stopped.code
    assert exit_code == 2
