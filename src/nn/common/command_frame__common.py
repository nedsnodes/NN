"""The frame of an NN command: its usage errors, its JSON output, its failure line and its exit code.

Section 3 of tool_and_meta_tool_writing__AA has the rules. A command builds its parser with ToolArgumentParser and ends
with `return run_and_print_tool_output(...)`, which catches every Exception. A command whose error output depends on how
far it got, or that does more after an error, such as writing a log line or sending a message, catches every Exception
itself and ends with `return print_tool_output(...)`. A hook, or a program that must run without the rest of NN, can't
import this module.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Mapping
from functools import partial
from typing import Any, NoReturn

from nn import log_output_state

COULD_NOT_ANSWER_EXIT_CODE = 2


class ToolArgumentParser(argparse.ArgumentParser):
    """argparse, with its error line starting with the tool's name and no shortened options."""

    def __init__(self, *args: Any, tool_name: str, allow_abbrev: bool = False, **kwargs: Any) -> None:
        super().__init__(*args, allow_abbrev=allow_abbrev, **kwargs)
        self.tool_name = tool_name

    def add_subparsers(self, **kwargs: Any) -> Any:
        kwargs.setdefault("parser_class", partial(type(self), tool_name=self.tool_name))
        return super().add_subparsers(**kwargs)

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(COULD_NOT_ANSWER_EXIT_CODE, f"{self.tool_name}: error: {message}\n")


def print_tool_output(
    tool_name: str, output: Mapping[str, Any], exit_codes: Mapping[str, int], *, state_field: str = "output_state", one_line: bool = False
) -> int:
    """Print output as JSON on stdout and, unless its state's exit code is 0, that state and the reasons as one line on stderr; return the exit code.

    exit_codes: the exit code of each state; a state that isn't in it, such as "error", gives 2.
    state_field: the field that decides the exit code. A wrapper of an outside program passes "state".
    one_line: print the JSON on one line, for a log that gets one line for each run.
    """
    state = output[state_field]
    exit_code = exit_codes.get(state, COULD_NOT_ANSWER_EXIT_CODE)
    if exit_code != 0:
        summary = ": ".join(part for part in (state, "; ".join(output.get("reasons") or [])) if part)
        print(f"{tool_name}: {' '.join(summary.split())}", file=sys.stderr)
    # A lone surrogate, as in a file name that isn't UTF-8, can't be printed; backslashreplace makes it a JSON escape.
    print(json.dumps(output, indent=None if one_line else 2, ensure_ascii=False).encode("utf-8", "backslashreplace").decode("utf-8"))
    log_output_state(state)
    return exit_code


def run_and_print_tool_output(
    tool_name: str, work: Callable[[], Mapping[str, Any]], exit_codes: Mapping[str, int], *, error_fields: Mapping[str, Any] | None = None, **print_options: Any
) -> int:
    """Do the command's work, which returns its output, and print that as print_tool_output does; return the exit code.

    Any Exception gives an output with the state "error", the Exception as its reason, and error_fields, such as {"changed": False}.
    print_options: state_field and one_line of print_tool_output.
    """
    try:
        output = work()
    except Exception as error:  # noqa: BLE001 - whatever goes wrong, the caller gets JSON and exit code 2
        output = {print_options.get("state_field", "output_state"): "error", **(error_fields or {}), "reasons": [f"{type(error).__name__}: {error}"]}
    return print_tool_output(tool_name, output, exit_codes, **print_options)
