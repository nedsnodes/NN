"""What a failed command of NN really prints, as a tool result holds it: made by the shared frame, not written by hand."""

import pytest

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output

TOOL = "transcript_search"
COMMAND = f"python -m nn.operations.maintenance.{TOOL}"


def _parser_output(capsys: pytest.CaptureFixture[str], argument: str) -> str:
    parser = ToolArgumentParser(tool_name=TOOL, prog=f"uv run --project ~/NN {COMMAND}", description="Searches the transcripts.")
    for option in ("--regex", "--kinds", "--agent", "--days", "--limit"):  # enough for a usage over several lines
        parser.add_argument(option)
    with pytest.raises(SystemExit):
        parser.parse_args([argument])
    printed = capsys.readouterr()
    return printed.err + printed.out


def usage_error(capsys: pytest.CaptureFixture[str]) -> str:
    return _parser_output(capsys, "--nope")


def help_text(capsys: pytest.CaptureFixture[str]) -> str:
    return _parser_output(capsys, "--help")


def runtime_error(capsys: pytest.CaptureFixture[str], reason: str = "NnGdocsError: the server answered 503") -> str:
    print_tool_output(TOOL, {"output_state": "error", "reasons": [reason]}, {"found": 0})
    printed = capsys.readouterr()
    return printed.err + printed.out


def results(capsys: pytest.CaptureFixture[str]) -> dict[str, tuple[str, bool]]:
    """Each result, and whether it holds a usage error."""
    usage, runtime, shown_help = usage_error(capsys), runtime_error(capsys), help_text(capsys)
    return {
        "usage error": (usage, True),
        "runtime error": (runtime, False),
        "help, then a runtime error": (shown_help + runtime, False),
        "runtime error, then a usage error": (runtime + usage, True),
    }


RESULTS = ("usage error", "runtime error", "help, then a runtime error", "runtime error, then a usage error")
