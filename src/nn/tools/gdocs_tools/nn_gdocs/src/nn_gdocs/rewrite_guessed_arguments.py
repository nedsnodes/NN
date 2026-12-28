"""Rewrite the arguments that agents guess for a command of nn-gdocs into those that its parser takes.

The forms are in tools__contract, section 1, "Guessed arguments". Whatever else is wrong with a command line is left for argparse to refuse.
"""

from __future__ import annotations

import argparse
import sys

_SUGGESTION_COMMANDS = ("accept-suggestion", "reject-suggestion", "delete-suggestion")
_OTHER_NAMES = {
    "doc_change_list_apply": {"--file": "--changes", "--changes_file": "--changes", "--changes-file": "--changes"},
    "doc_draft_save": {"-o": "--file", "--output": "--file"},
    **{command: {"--id": "--suggestion-id"} for command in _SUGGESTION_COMMANDS},
}
_OPTION_OF_WHAT_FOLLOWS_DOC = {"doc_draft_save": "--file", **dict.fromkeys(_SUGGESTION_COMMANDS, "--suggestion-id")}
_LINES_WITH = "--lines_with"


def rewrite_guessed_arguments(command: str, arguments: list[str], parser: argparse.ArgumentParser) -> list[str]:
    """The arguments of a command, whose parser is given, with each guessed form as the option that it stands for."""
    other_names = _OTHER_NAMES.get(command, {})
    rest = list(arguments)
    found: list[str] = []
    plain: list[int] = []  # where in found the arguments stand that belong to no option; the first is DOC
    options = set()
    while rest:
        argument = rest.pop(0)
        if argument == "--":
            return [*found, argument, *rest]
        typed, equals, value = argument.partition("=")
        if typed not in other_names and parser._parse_optional(argument) is None:
            plain.append(len(found))
            option = _OPTION_OF_WHAT_FOLLOWS_DOC.get(command) if len(plain) > 1 else None
            found.append(f"{option}={argument}" if option else argument)
            continue
        name = _full_name(other_names.get(typed, typed), parser)
        options.add(name)
        if name == _LINES_WITH and (equals or rest):
            words = [value if equals else _pop_words(rest)]
            while plain and rest and not rest[0].startswith("-"):
                words.append(rest.pop(0))
            found += [f"{_LINES_WITH}={one}" for one in words]
            continue
        found.append(name + equals + value)
        action = parser._option_string_actions.get(name)
        if action and action.nargs is None and not equals and rest and parser._parse_optional(rest[0]) is None:
            found.append(rest.pop(0))
    if command == "doc_change_list_apply" and len(plain) == 1 and "--changes" not in options:
        found[plain[0]] = f"--changes={found[plain[0]]}"
    return found


def _full_name(option: str, parser: argparse.ArgumentParser) -> str:
    """The option that argparse takes a shortened name for."""
    names = [option] if option in parser._option_string_actions else [name for name in parser._option_string_actions if name.startswith(option)]
    return names[0] if len(names) == 1 and option.startswith("--") else option


def _pop_words(rest: list[str]) -> str:
    """Take WORDS, whatever they look like. A -i in front of them, as grep has it, is no word: any case is found anyway."""
    if rest[0] == "-i" and len(rest) > 1 and not rest[1].startswith("-"):
        rest.pop(0)
    return rest.pop(0)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
