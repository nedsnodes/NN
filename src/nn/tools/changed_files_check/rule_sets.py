"""The rule sets of changed_files_check, and how to run one so that it can't stop the others.

To add a rule set, follow section 7 of changed_files_check__HLD and add its entry to RULE_SETS.
"""

from __future__ import annotations

import signal
import sys
from collections.abc import Collection
from contextlib import redirect_stdout
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from types import FrameType
from typing import Literal, NoReturn

from nn.tools.changed_files_check.rule_set_types import Change, FileLookup, Finding

Caller = Literal["hook", "commit", "merge", "check_path"]


@dataclass(frozen=True)
class RuleSet:
    name: str
    module: str
    owner: str
    callers: frozenset[Caller]
    judges_changed_files: bool = False  # the hook gives it the files that the branch changes too, at each call until it finds something


RULE_SETS = (  # they run in this order
    RuleSet(
        "path_rules",
        "nn.pinfo.directory_structure.path_rules.path_rules",
        "directory_structure_manager",
        frozenset({"hook", "commit", "merge", "check_path"}),
    ),
    RuleSet("program_file_length", "nn.tools.program_file_length.program_file_length", "tools_manager", frozenset({"hook"}), judges_changed_files=True),
)


class RuleSetError(Exception):
    """The rule set failed or was stopped; the message says how."""


class _OutOfTime(BaseException):
    """Not an Exception, so that a rule's own "except Exception" can't catch it."""


def _raise_out_of_time(signal_number: int, frame: FrameType | None) -> NoReturn:
    raise _OutOfTime


def run_rule_set(rule_set: RuleSet, changes: Collection[Change], file_lookup: FileLookup, time_limit_s: float) -> list[tuple[Finding, str]]:
    """The findings, each with its message. Raises RuleSetError, whatever the rule set does."""
    old_handler = signal.signal(signal.SIGALRM, _raise_out_of_time)
    try:
        try:
            signal.setitimer(signal.ITIMER_REAL, time_limit_s)
            with redirect_stdout(sys.stderr):  # stdout is for the caller's one JSON object
                module = import_module(rule_set.module)
                findings = list(module.judge(changes, file_lookup))
            messages = read_messages(Path(module.__file__)) if findings else {}
            return [(finding, messages[finding.rule].format_map(finding.values)) for finding in findings]
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
    except _OutOfTime:
        raise RuleSetError(f"stopped after {time_limit_s:.1f} s") from None
    except (Exception, SystemExit) as error:
        raise RuleSetError(" ".join(f"{type(error).__name__}: {error}".split())[:300]) from error
    finally:
        signal.signal(signal.SIGALRM, old_handler)


def read_messages(module_file: Path) -> dict[str, str]:
    """The sections of the rule set's message file, by rule."""
    text = module_file.with_name(f"{module_file.stem}__messages.md").read_text(encoding="utf-8")
    sections = (section.partition("\n") for section in f"\n{text}".split("\n## ")[1:])
    return {rule.strip(): " ".join(message.split()) for rule, _, message in sections}


if __name__ == "__main__":
    sys.stderr.write("changed_files_check: run the package instead: uv run python -m nn.tools.changed_files_check --help\n")
    sys.exit(2)
