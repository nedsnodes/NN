"""The markers that end a posted review, and the two functions that read them."""

from __future__ import annotations

import re

import pytest

from nn.design_to_main.code_review.pull_request_mini_agent_review.pull_request_mini_agent_review import (
    build_description_line,
    parse_pull_request_mini_agent_review_marker,
)
from nn.design_to_main.code_review.pull_request_second_family_review__common import SecondFamilyReviewMarker, parse_second_family_review_marker

SHA = "0123456789abcdef0123456789abcdef01234567"
SECOND_FAMILY_TOOLS = ["pull_request_codex_review", "pull_request_agy_review"]


def read_marker(tool: str, body: str | None):
    """What the tool's parser reads, as (sha, base, verdict) or None."""
    if tool == "pull_request_mini_agent_review":
        return parse_pull_request_mini_agent_review_marker(body)
    marker = parse_second_family_review_marker(tool, body)
    return marker and (marker.head_sha, marker.base_ref, marker.verdict)


def marker_line(tool: str, sha: str = SHA, base: str = "main", verdict: str = "approve") -> str:
    model = "" if tool == "pull_request_mini_agent_review" else " model=some-model"
    return f"<!-- {tool} sha={sha} base={base} verdict={verdict}{model} -->"


@pytest.fixture(params=["pull_request_mini_agent_review", *SECOND_FAMILY_TOOLS])
def tool(request) -> str:
    return request.param


@pytest.mark.parametrize("verdict", ["approve", "request_changes"])
@pytest.mark.parametrize("base", ["main", "some_agent/a-task"])
def test_a_marker_on_the_last_line_is_read(tool, base, verdict):
    line = marker_line(tool, base=base, verdict=verdict)
    for body in (line, f"Text.\n\n{line}", f"Text.\n{line}\n", f"Text.\n{line}\n\n  \n"):
        assert read_marker(tool, body) == (SHA, base, verdict)


def test_the_last_of_two_markers_is_read(tool):
    first, last = marker_line(tool, verdict="approve"), marker_line(tool, verdict="request_changes")
    assert read_marker(tool, f"{first}\n{last}") == (SHA, "main", "request_changes")


@pytest.mark.parametrize("around", ["{}\nMore text.", "Text {}", "{} text", "> {}", "`{}`", "{}{}"])
def test_a_marker_that_is_not_the_whole_last_line_is_not_read(tool, around):
    line = marker_line(tool)
    assert read_marker(tool, around.format(line, line)) is None


@pytest.mark.parametrize("body", ["", None, "\n \n", "Text without a marker."])
def test_a_body_without_a_marker_gives_none(tool, body):
    assert read_marker(tool, body) is None


@pytest.mark.parametrize("bad", [{"sha": SHA[:39]}, {"sha": SHA + "0"}, {"sha": SHA.upper()}, {"sha": "g" * 40}, {"verdict": "maybe"}, {"verdict": ""}])
def test_a_marker_in_another_format_gives_none(tool, bad):
    assert read_marker(tool, marker_line(tool, **bad)) is None


def test_one_tools_marker_is_not_read_as_anothers(tool):
    for other in {"pull_request_mini_agent_review", *SECOND_FAMILY_TOOLS} - {tool}:
        assert read_marker(tool, marker_line(other)) is None


@pytest.mark.parametrize("second_family_tool", SECOND_FAMILY_TOOLS)
def test_a_second_family_marker_names_its_model_and_an_older_one_has_none(second_family_tool):
    line = marker_line(second_family_tool)
    assert parse_second_family_review_marker(second_family_tool, line) == SecondFamilyReviewMarker(SHA, "main", "approve", "some-model")
    older = line.replace(" model=some-model", "")
    assert parse_second_family_review_marker(second_family_tool, older) == SecondFamilyReviewMarker(SHA, "main", "approve", None)


def test_the_description_line_depends_only_on_the_words_of_the_description():
    line = build_description_line("Sets x to 1.\n\nThe end.")
    assert re.fullmatch(r"<!-- reviewed_description [0-9a-fA-F]{16} -->", line)
    assert build_description_line("  Sets x\r\nto 1. The   end.\n") == line != build_description_line("Sets x to 2.\n\nThe end.")
    assert build_description_line(None) == build_description_line("")
