"""The frame of an NN command: its usage errors, its JSON output, its failure line and its exit code.

Section 3 of tool_and_meta_tool_writing__AA has the rules. A command builds its parser with ToolArgumentParser and ends
with `return print_tool_output(...)`. Its catch of every Exception stays in the command, because only the command knows
which fields its error output needs, such as whether something was changed. A hook, or a program that must run without
the rest of NN, can't import this module.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping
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
