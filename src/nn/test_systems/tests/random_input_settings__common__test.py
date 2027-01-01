"""The settings of tests with random input: the last paragraph of section 5 of test_systems__contract."""

import time

import pytest
from hypothesis import given
from hypothesis import strategies as st

from nn.test_systems.random_input_settings__common import random_input_settings


def _inputs_tried(**examples: int) -> list[str]:
    """The inputs that one run of a passing test tries."""
    tried = []

    @random_input_settings(**examples)
    @given(st.text())
    def zoo(text):
        tried.append(text)

    zoo()
    return tried


def test_an_ordinary_run_tries_the_same_inputs_each_time_and_a_long_one_new_ones(monkeypatch):
    monkeypatch.delenv("PYTEST_RANDOM_INPUT", raising=False)
    first = _inputs_tried()
    assert len(first) == 50
    assert _inputs_tried() == first
    assert len(_inputs_tried(short_examples=7)) == 7
    monkeypatch.setenv("PYTEST_RANDOM_INPUT", "long")
    long = _inputs_tried()
    assert len(long) == 500
    assert _inputs_tried() != long
    assert len(_inputs_tried(long_examples=70)) == 70


def test_a_failure_changes_nothing_for_the_next_ordinary_run(monkeypatch):
    monkeypatch.delenv("PYTEST_RANDOM_INPUT", raising=False)
    runs = []
    for _ in range(2):
        tried = []

        @random_input_settings()
        @given(st.integers())
        def zoo(number, tried=tried):
            tried.append(number)
            assert number < 100

        with pytest.raises(AssertionError):
            zoo()
        runs.append(tried)
    assert runs[0] == runs[1]


@pytest.mark.parametrize("length", ["", "long"])
def test_a_slow_input_alone_fails_no_test(monkeypatch, length):
    monkeypatch.setenv("PYTEST_RANDOM_INPUT", length)

    @random_input_settings(short_examples=2, long_examples=2)
    @given(st.booleans())
    def zoo(flag):
        time.sleep(0.3)  # Hypothesis by itself allows 0.2 seconds.

    zoo()
