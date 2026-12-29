"""What every external_tool_wrapper shares: typed input, typed output and the standard states.

An external_tool_wrapper is a tool that runs an outside program with NN's own settings and checks. It declares the
fields of its JSON input, and those it uses of the program's JSON output, as two frozen dataclasses. A field is a str,
int, float, bool, Literal, tuple[X, ...], X | None, object (any value) or, in an output, another such dataclass.
Its JSON result holds one of the standard states in the field state, beside its own word in output_state, and its exit
code is EXTERNAL_TOOL_EXIT_CODES[state].
"""

from __future__ import annotations

from dataclasses import MISSING, fields, is_dataclass
from types import NoneType
from typing import Any, Literal, get_args, get_origin, get_type_hints

# The standard states of NN_state in NN_glossary, without the $.
EXTERNAL_TOOL_EXIT_CODES = {"pass": 0, "fail": 1, "blocked": 1, "needs_human": 1, "step_malfunctioned": 2, "timed_out": 2}
EXTERNAL_TOOL_TYPE_NAMES = {str: "a text", int: "a whole number", float: "a number", bool: "true or false"}


class ExternalToolTypeError(ValueError):
    """The JSON doesn't fit the dataclass; the message names the field and what it must be."""


def read_external_tool_input[T](input_type: type[T], data: object) -> T:
    """Build input_type from a wrapper's JSON input; raise ExternalToolTypeError for an unknown, missing or wrongly typed field."""
    if not isinstance(data, dict):
        raise ExternalToolTypeError(f"must be a JSON object, not {type(data).__name__}")
    hints = get_type_hints(input_type)
    unknown = sorted(set(data) - set(hints))
    if unknown:
        raise ExternalToolTypeError(f"unknown keys {unknown}; the keys are {sorted(hints)}")
    missing = [f.name for f in fields(input_type) if f.default is MISSING and f.name not in data]
    if missing:
        raise ExternalToolTypeError(f"missing keys {missing}")
    return input_type(**{name: _read_value(hints[name], value, name) for name, value in data.items()})


def read_external_tool_output[T](output_type: type[T], data: dict) -> T:
    """Build output_type from the program's JSON output. Every field needs a default, which stands for a missing or
    wrongly typed value, so that a new version of the program that changes one field doesn't cost the whole answer."""
    values = {}
    for name, hint in get_type_hints(output_type).items():
        try:
            values[name] = _read_value(hint, data[name], name)
        except (KeyError, ExternalToolTypeError):
            continue
    return output_type(**values)


def _read_value(hint: Any, value: object, name: str) -> Any:
    if hint is object:
        return value
    if is_dataclass(hint) and isinstance(value, dict):
        return read_external_tool_output(hint, value)
    options = get_args(hint)
    if get_origin(hint) is Literal:
        if value in options:
            return value
        raise ExternalToolTypeError(f"{name} must be one of {list(options)}, got {value!r}")
    if NoneType in options:
        return None if value is None else _read_value(options[0], value, name)
    if get_origin(hint) is tuple:
        if isinstance(value, list):
            return tuple(_read_value(options[0], item, f"each item of {name}") for item in value)
        raise ExternalToolTypeError(f"{name} must be a list, got {value!r}")
    if type(value) is hint or (hint is float and type(value) is int):
        return value
    raise ExternalToolTypeError(f"{name} must be {EXTERNAL_TOOL_TYPE_NAMES.get(hint, 'a JSON object')}, got {value!r}")
