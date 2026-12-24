"""Tests for fitting table columns to the fewest lines."""

import itertools
import random
import subprocess
import sys
from typing import Any

import pytest

from nn_gdocs.table_column_widths_fit import CellText, fit_column_widths, fit_column_widths_with_fewest_splits, measure_cell

ARIAL_11 = {"weightedFontFamily": {"fontFamily": "Arial"}, "fontSize": {"magnitude": 11, "unit": "PT"}}


def _cell(*paragraphs: str, style: dict[str, Any] | None = None, indent: float = 0.0) -> CellText:
    content = [
        {
            "paragraph": {
                "elements": [{"textRun": {"content": text + "\n", "textStyle": style or {}}}],
                "paragraphStyle": {"indentStart": {"magnitude": indent, "unit": "PT"}},
            }
        }
        for text in paragraphs
    ]
    return measure_cell({"content": content}, ARIAL_11)


def _rows(*rows: list[str]) -> list[list[CellText]]:
    return [[_cell(text) for text in row] for row in rows]


def _height(rows: list[list[CellText]], widths: tuple[float, ...] | list[float]) -> int:
    return sum(max(cell.count_lines(width - 2)[0] for cell, width in zip(row, widths, strict=True)) for row in rows)


def _fit(rows: list[list[CellText]], total: float = 700.0, min_col: float = 40.0) -> list[float]:
    return fit_column_widths(rows, len(rows[0]), max_total_pt=total, min_col_pt=min_col)


def test_measures_words_by_font_size_weight_and_family() -> None:
    # "aaaa" in Arial is 4 * 0.556 em, and the cell adds 5 PT of padding on each side.
    assert _cell("aaaa").widest_word_pt == pytest.approx(4 * 0.556 * 11 + 10)
    assert _cell("llll").widest_word_pt < _cell("mmmm").widest_word_pt
    assert _cell("llll", style={"bold": True}).widest_word_pt > _cell("llll").widest_word_pt
    assert _cell("llll", style={"weightedFontFamily": {"fontFamily": "Roboto Mono"}}).widest_word_pt == pytest.approx(4 * 0.6 * 11 + 10)
    assert _cell("aaaa", style={"fontSize": {"magnitude": 22}}).widest_word_pt == pytest.approx(4 * 0.556 * 22 + 10)
    assert _cell("éé").widest_word_pt == _cell("ee").widest_word_pt
    assert _cell("日本").widest_word_pt == pytest.approx(2 * 11 + 10)
    assert _cell("aaaa", indent=36).widest_word_pt == pytest.approx(4 * 0.556 * 11 + 10 + 36)


def test_counts_lines_and_split_words() -> None:
    a = 0.556 * 11
    assert _cell("").count_lines(100) == (1, 0)
    assert _cell("aaaa aaaa").count_lines(200) == (1, 0)
    assert _cell("aaaa aaaa").count_lines(10 + 5 * a) == (2, 0)
    # Docs breaks a line at a space, never after a hyphen.
    assert _cell("aaaa-aaaa").count_lines(10 + 5 * a) == (2, 1)
    assert _cell("aaaa_aaaa").widest_word_pt == pytest.approx(10 + 9 * a)
    assert _cell("aaaa", "aaaa").count_lines(200) == (2, 0)
    assert _cell("aaaa\vaaaa").count_lines(200) == (2, 0)
    assert _cell("a" * 10).count_lines(10 + 4.5 * a) == (3, 2)
    # A line holds whole letters: 5 + 5 + 1, though 11 letters are narrower than two lines of 5.9.
    assert _cell("a" * 11).count_lines(10 + 5.9 * a) == (3, 2)


def test_cell_padding_is_5_points_unless_set_and_0_when_the_api_omits_the_number() -> None:
    def padding(style: dict[str, Any]) -> float:
        return measure_cell({"content": [], "tableCellStyle": style}, ARIAL_11).padding_pt

    assert padding({}) == 10
    assert padding({"paddingLeft": {"unit": "PT"}, "paddingRight": {"magnitude": 7, "unit": "PT"}}) == 7


def test_a_word_may_cross_runs() -> None:
    runs = [{"textRun": {"content": "docs"}}, {"textRun": {"content": "_read x\n", "textStyle": {"bold": True}}}, {"inlineObjectElement": {}}]
    cell = measure_cell({"content": [{"paragraph": {"elements": runs}}, {"sectionBreak": {}}]}, ARIAL_11)
    assert cell.widest_word_pt == pytest.approx(_cell("docs").widest_word_pt + _cell("_read", style={"bold": True}).widest_word_pt - 10)


def test_a_small_table_stays_small_and_a_long_one_stops_at_the_maximum() -> None:
    small = _fit(_rows(["Key", "Value"], ["mode", "pageless"]))
    assert sum(small) < 130
    prose = "Several words of explanation that go on for a while and then a bit more. " * 4
    for total in (468.0, 700.0):
        widths = _fit(_rows(["Key", "Notes"], ["mode", prose]), total)
        assert sum(widths) <= total
        assert widths[1] > 0.6 * total


def test_no_word_is_split_while_the_words_fit_side_by_side() -> None:
    prose = "Several words of explanation that go on for a while. " * 6
    rows = _rows(["Name", "Where", "Notes"], ["information_architecture", "table_column_widths_fit", prose])
    widths = _fit(rows)
    for ci, width in enumerate(widths):
        assert width >= max(row[ci].widest_word_pt for row in rows)


def test_a_very_long_word_may_be_split_so_it_does_not_take_the_table() -> None:
    prose = "Several words of explanation that go on for a while. " * 12
    widths = _fit(_rows(["Path", "Notes"], ["/home/agent/" + "x" * 90, prose]))
    assert sum(widths) <= 700
    assert widths[1] > widths[0]


def test_one_long_name_stays_whole_beside_short_columns() -> None:
    rows = _rows(["h", "h", "h"], *[["a" * 20, "a" * 10, "a" * 10] for _ in range(19)], ["a" * 45, "a", "a"])
    widths = _fit(rows, 468.0)
    assert sum(widths) <= 468
    assert widths[0] >= rows[-1][0].widest_word_pt


def test_when_words_must_be_split_the_most_names_stay_whole() -> None:
    # The two name columns have a name in every row; Notes has one long name, which is the one to split.
    names = [["code_review_manager", "agent_task_researched", "short note"] for _ in range(8)]
    rows = _rows(["Owner", "State", "Notes"], *names, ["x", "x", "pull_request_mini_agent_review_rounds"])
    widths = _fit(rows, 330.0)
    assert sum(widths) <= 330
    split = [sum(row[ci].count_lines(widths[ci])[1] for row in rows) for ci in range(3)]
    assert split[:2] == [0, 0]
    assert split[2] > 0


def test_a_column_keeps_its_names_whole_when_that_takes_width_from_several_columns() -> None:
    rows = _rows(["h", "h", "h"], *[["x", "x", "a" * 39] for _ in range(10)], ["a" * 30, "a" * 30, "x"])
    widths = _fit(rows, 468.0)
    assert sum(widths) <= 468
    assert sum(cell.count_lines(width - 2)[1] for row in rows for cell, width in zip(row, widths, strict=True)) == 2
    assert _height(rows, widths) == 13


def _fit_wide(rows: list[list[CellText]]) -> list[float]:
    return fit_column_widths_with_fewest_splits(rows, len(rows[0]), max_total_pt=468, wide_max_total_pt=648, min_col_pt=40)


def _breaks(rows: list[list[CellText]], widths: list[float]) -> int:
    return sum(cell.count_lines(width - 2)[1] for row in rows for cell, width in zip(row, widths, strict=True))


def test_a_table_that_splits_no_word_never_passes_the_usual_maximum() -> None:
    rows = _rows(["Key", "Notes"], ["mode", "Several words of explanation that go on for a while. " * 20])
    assert _fit_wide(rows) == _fit(rows, 468.0)


def test_a_table_that_would_split_words_gets_only_the_width_that_keeps_them_whole() -> None:
    rows = _rows(["Name", "State", "Owner"], ["a" * 30, "b" * 30, "c" * 30])
    assert _breaks(rows, _fit(rows, 468.0)) > 0
    widths = _fit_wide(rows)
    assert _breaks(rows, widths) == 0
    assert 468 < sum(widths) < 620


def test_a_table_is_no_wider_than_the_narrowest_maximum_that_splits_fewest() -> None:
    rows = _rows(["Path", "Notes"], ["a" * 60, "word " * 99])
    widths, widest = _fit_wide(rows), _fit(rows, 648.0)
    assert _breaks(rows, _fit(rows, 468.0)) > _breaks(rows, widths) == _breaks(rows, widest)
    assert sum(widths) < sum(widest) - 100


def test_the_minimum_column_width_wins_over_the_maximum_total() -> None:
    assert _fit(_rows(["a"] * 10), 300.0) == [40.0] * 10


def test_jagged_and_empty_rows_are_fitted() -> None:
    rows = [[_cell("Item"), _cell("")], [_cell("Alpha")]]
    assert len(fit_column_widths(rows, 2, max_total_pt=700, min_col_pt=40)) == 2


@pytest.mark.parametrize("seed", range(12))
def test_matches_an_exhaustive_search(seed: int) -> None:
    rng = random.Random(seed)
    ncols = 2 + seed % 2
    rows = _rows(*[[" ".join("w" * rng.randint(1, 9) for _ in range(rng.choice([1, 3, 15, 40]))) for _ in range(ncols)] for _ in range(5)])
    floors = [max(row[ci].widest_word_pt for row in rows) + 2 for ci in range(ncols)]
    grid = range(40, 500, 10)
    best = min(
        _height(rows, (*widths, 500 - sum(widths)))
        for widths in itertools.product(grid, repeat=ncols - 1)
        if all(w >= floor for w, floor in zip((*widths, 500 - sum(widths)), floors, strict=True))
    )
    widths = _fit(rows, 500.0)
    assert sum(widths) <= 500
    assert _height(rows, widths) <= best


def test_running_the_module_directly_names_the_cli() -> None:
    result = subprocess.run([sys.executable, "-m", "nn_gdocs.table_column_widths_fit"], capture_output=True, text=True, check=False)
    assert result.returncode == 2
    assert "nn-gdocs format-tables" in result.stderr
