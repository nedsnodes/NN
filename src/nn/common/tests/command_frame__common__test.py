"""The frame of a command: its usage errors, its JSON on stdout, its summary line on stderr and its exit code."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output, run_and_print_tool_output

EXIT_CODES = {"ok": 0, "refused": 1, "error": 2}


def _parser(**options) -> ToolArgumentParser:
    """A tool with an option of its own and a subcommand that has one too."""
    parser = ToolArgumentParser(tool_name="page_sort", **options)
    parser.add_argument("--dry-run", action="store_true")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("sort", **options).add_argument("--folder")
    return parser


def _exit(parser: ToolArgumentParser, arguments: list[str], capsys) -> tuple[int | str | None, str, str]:
    with pytest.raises(SystemExit) as stopped:
        parser.parse_args(arguments)
    printed = capsys.readouterr()
    return stopped.value.code, printed.out, printed.err


@pytest.mark.parametrize(
    ("arguments", "named"),
    [
        (["--colour"], "--colour"),
        (["paint"], "paint"),
        (["sort", "--folder"], "--folder"),
        (["--dry"], "--dry"),
        (["sort", "--fold", "A"], "--fold"),
    ],
    ids=["unknown_option", "unknown_command", "subcommand_option_without_value", "shortened_option", "shortened_option_of_a_subcommand"],
)
def test_a_usage_error_prints_the_usage_and_one_line_and_exits_2(arguments, named, capsys) -> None:
    code, out, err = _exit(_parser(), arguments, capsys)
    assert (code, out) == (2, "") and err.startswith("usage: ")
    last_line = err.splitlines()[-1]
    assert last_line.startswith("page_sort: error: ") and named in last_line, err


@pytest.mark.parametrize("arguments", [["--help"], ["sort", "--help"]])
def test_help_goes_to_stdout_and_exits_0(arguments, capsys) -> None:
    code, out, err = _exit(_parser(), arguments, capsys)
    assert (code, err) == (0, "") and out.startswith("usage: ")


def test_right_arguments_are_parsed_and_options_can_be_shortened_only_if_allowed(capsys) -> None:
    parsed = _parser().parse_args(["--dry-run", "sort", "--folder", "A"])
    assert (parsed.dry_run, parsed.command, parsed.folder) == (True, "sort", "A")
    parsed = _parser(allow_abbrev=True).parse_args(["--dry", "sort", "--fold", "A"])
    assert (parsed.dry_run, parsed.folder) == (True, "A")
    assert capsys.readouterr() == ("", "")


def test_the_other_arguments_of_argparse_work(capsys) -> None:
    parser = ToolArgumentParser(tool_name="page_sort", prog="python -m nn.page_sort", description="Sorts pages.")
    out = _exit(parser, ["--help"], capsys)[1]
    assert "usage: python -m nn.page_sort" in out and "Sorts pages." in out
    err = _exit(parser, ["extra"], capsys)[2]
    assert "usage: python -m nn.page_sort" in err and err.splitlines()[-1].startswith("page_sort: error: ")


@pytest.mark.parametrize(
    ("output", "code", "summary"),
    [
        ({"output_state": "ok", "pages": [1, None]}, 0, ""),
        ({"output_state": "ok", "reasons": ["A remark."]}, 0, ""),
        ({"output_state": "refused", "reasons": ["No."]}, 1, "page_sort: refused: No.\n"),
        ({"output_state": "error", "reasons": ["Two\nlines.", "More."]}, 2, "page_sort: error: Two lines.; More.\n"),
        ({"output_state": "refused", "reasons": []}, 1, "page_sort: refused\n"),
        ({"output_state": "refused"}, 1, "page_sort: refused\n"),
        ({"output_state": "surprise", "reasons": ["New."]}, 2, "page_sort: surprise: New.\n"),
    ],
    ids=["ok", "ok_with_reasons", "one_reason", "two_reasons_and_a_line_break", "empty_reasons", "no_reasons", "unknown_state"],
)
def test_the_output_is_json_and_the_state_gives_the_code_and_the_summary(output, code, summary, capsys) -> None:
    assert print_tool_output("page_sort", output, EXIT_CODES) == code
    printed = capsys.readouterr()
    assert json.loads(printed.out) == output and printed.err == summary


@pytest.mark.parametrize("other_fields", [{}, {"output_state": "ok"}], ids=["state_alone", "beside_an_output_state"])
def test_a_wrapper_can_name_another_field_for_the_state(other_fields, capsys) -> None:
    output = {"state": "failed", "reasons": ["No answer."], **other_fields}
    assert print_tool_output("ask_model", output, {"done": 0, "failed": 3, "ok": 0}, state_field="state") == 3
    printed = capsys.readouterr()
    assert json.loads(printed.out) == output and printed.err == "ask_model: failed: No answer.\n"


def test_text_that_is_not_utf_8_does_not_make_the_output_fail() -> None:
    """In a program of its own, because pytest's stdout isn't a real one."""
    program = (
        "import sys; from nn.common.command_frame__common import print_tool_output; "
        "text = 'Gr\\u00fc\\u00dfe \\ud83d'; "
        "sys.exit(print_tool_output('page_sort', {'output_state': 'refused', 'text': text, 'reasons': [text]}, {'refused': 1}))"
    )
    done = subprocess.run([sys.executable, "-c", program], check=False, capture_output=True, timeout=60)
    assert done.returncode == 1, done.stderr
    answer = json.loads(done.stdout)
    assert answer["text"] == "Grüße \ud83d" and answer["reasons"] == ["Grüße \ud83d"]
    assert done.stderr.startswith(b"page_sort: refused: Gr") and len(done.stderr.splitlines()) == 1


@pytest.mark.parametrize("options", [{}, {"state_field": "state"}, {"one_line": True}], ids=["plain", "state_field", "one_line"])
def test_what_the_work_returns_is_printed_as_print_tool_output_does(options, capsys) -> None:
    output = {"output_state": "refused", "state": "ok", "reasons": ["No."]}
    code = print_tool_output("page_sort", output, EXIT_CODES, **options)
    printed = capsys.readouterr()
    assert run_and_print_tool_output("page_sort", lambda: output, EXIT_CODES, error_fields={"changed": False}, **options) == code
    assert capsys.readouterr() == printed


@pytest.mark.parametrize(
    ("exit_codes", "error_fields", "state_field", "code"),
    [({"ok": 0}, None, "output_state", 2), ({"ok": 0, "error": 3}, {"changed": False, "pages": []}, "state", 3)],
    ids=["defaults", "own_code_fields_and_state_field"],
)
def test_work_that_raises_gives_an_error_output(exit_codes, error_fields, state_field, code, capsys) -> None:
    def work() -> dict[str, object]:
        raise KeyError("page")

    assert run_and_print_tool_output("page_sort", work, exit_codes, error_fields=error_fields, state_field=state_field) == code
    printed = capsys.readouterr()
    assert json.loads(printed.out) == {state_field: "error", "reasons": ["KeyError: 'page'"], **(error_fields or {})}
    assert printed.err == "page_sort: error: KeyError: 'page'\n"
