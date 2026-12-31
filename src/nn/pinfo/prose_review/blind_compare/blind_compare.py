"""Ask judges of three companies which of two versions of a text they prefer, without telling them which one is new.

Usage:
    uv run --project ~/NN python -m nn.pinfo.prose_review.blind_compare --old OLD --new NEW [--new NEW ...] --readers LINE [--without_codex] [--dry_run]

To compare a file with its version on main:
    git show origin/main:PATH | uv run --project ~/NN python -m nn.pinfo.prose_review.blind_compare --old - --new PATH --readers LINE

For an A/B test of two versions of a page, a prompt or a piece of code. LINE says in one or two sentences who goes by the text and what for, such as
"The start page of the documentation system; AI agents who work in the project read it to learn where a rule belongs." The judges get it as it is, so it
mustn't hint which version is which. Each judge (Claude Opus, GPT Sol, Gemini Neon) compares each NEW with OLD twice, once with either of them first, and gives both
a number from 0 to 100. Only the difference counts: above 0 means that the judges prefer the new version. Nobody knows yet how large it must be to mean something,
and it says nothing about whether code is correct, so tests, and jobs done with each version, go before it.
Compare finished versions: the judges also mark down a placeholder or a broken sentence.

A run takes about a minute. Each comparison is logged with the judges' numbers in ~/.local/state/NN_logs/pinfo/prose_review/blind_compare/runs.jsonl, so that it can be
compared later with what came of the version. A text of an outside project may go to it only if external_projects__AA lets the models of all
the companies read it whose judges run; --without_codex leaves out OpenAI's. prose_review__contract, section 12, says the rest.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    JobRunner,
    MiniAgentSetup,
    build_mini_agent_context_pack,
    read_mini_agent_setup,
    run_job_in_empty_folder,
)
from nn.common.command_frame__common import ToolArgumentParser, run_and_print_tool_output
from nn.common.json_file__common import append_json_line
from nn.common.prompt_file__common import read_prompt_file
from nn.common.review_results_log__common import hash_prompt_files
from nn.pinfo.prose_review.cold_read.any_reader_run import run_any_reader

TOOL_NAME = "blind_compare"
COMMAND = f"uv run --project ~/NN python -m nn.pinfo.prose_review.{TOOL_NAME}"
FOLDER = Path(__file__).parent
REPO_ROOT = Path(__file__).resolve().parents[5]
PROMPT_FILE = FOLDER / "blind_compare__prompt.md"
CODEX = "codex"
SETUP_FILES = {
    "claude": FOLDER / "blind_compare_claude__mini_agent_setup.json",
    CODEX: FOLDER / "blind_compare_codex__mini_agent_setup.json",
    "agy": FOLDER / "blind_compare_agy__mini_agent_setup.json",
}
PACK_FOLDER = Path(".local/state/nn-agents/mini-agent-packs")  # in the home folder, like the next one
LOG_FILE = Path(".local/state/NN_logs/pinfo/prose_review/blind_compare/runs.jsonl")
MAX_NEW = 4
TRIES = 2
JUDGES_NEEDED = 2
ORDERS = ("old_first", "new_first")  # a judge can favor whichever text comes first
NOTE = "This is what AI readers prefer, not how well agents work with it."
EXIT_CODES = {"compared": 0, "planned": 0}


def name_input(path: str) -> str:
    """How a message calls it."""
    return "stdin" if path == "-" else path


@dataclass(frozen=True)
class Version:
    path: str
    text: str
    sha256: str

    @property
    def name(self) -> str:
        return name_input(self.path)


@dataclass(frozen=True)
class Answer:
    """A judge's answer to one brief. usable is None if no try gave one."""

    model: str
    order: str
    usable: dict[str, Any] | None
    why_failed: str
    costs: list[float | None]  # of each try

    def describe(self) -> dict[str, Any]:
        """As the log has it: both numbers, and [old] and [new] in place of the letters."""
        old, new = ("A", "B") if self.order == "old_first" else ("B", "A")

        def name_versions(text: str) -> str:
            return text.replace(f"[{old}]", "[old]").replace(f"[{new}]", "[new]")

        answer = self.usable or {}
        better, worst = name_versions(answer["better"]), name_versions(answer["worst_in_both"])
        return {"model": self.model, "order": self.order, "old": answer[old], "new": answer[new], "better": better, "worst_in_both": worst}


def read_versions(paths: Sequence[str], stdin: TextIO) -> tuple[list[Version], list[str]]:
    """The versions that can be read, the old one first, and what is wrong with the others."""
    versions, reasons = [], []
    for path in paths:
        try:
            content = stdin.read().encode("utf-8") if path == "-" else Path(path).read_bytes()
            text = content.decode("utf-8")
        except (OSError, UnicodeDecodeError) as error:
            reasons.append(f"can't read {name_input(path)}: {error}. Give a text file in UTF-8.")
            continue
        if not text.strip():
            reasons.append(f"{name_input(path)} is empty.")
        versions.append(Version(path, text, hashlib.sha256(content).hexdigest()))
    if not reasons:
        reasons = [
            f"{new.name} holds the same text as {versions[0].name}, so there is nothing to compare." for new in versions[1:] if new.text == versions[0].text
        ]
    return versions, reasons


def read_usable(record: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """The judge's answer, or why it can't be used."""
    if record.get("output_state") != "answered":
        return None, "; ".join(record.get("reasons") or []) or f"it ended as {record.get('output_state')}"
    answer = record["answer"]

    def is_rating(value: object) -> bool:
        return isinstance(value, int | float) and not isinstance(value, bool) and 0 <= value <= 100

    def is_text(value: object) -> bool:
        return isinstance(value, str) and bool(value.strip())

    if answer.get("output_state") != "compared":
        return None, f"its answer has output_state {answer.get('output_state')}, not compared"
    if not (is_rating(answer.get("A")) and is_rating(answer.get("B")) and is_text(answer.get("better")) and is_text(answer.get("worst_in_both"))):
        return None, "its answer doesn't have two numbers from 0 to 100 and the two texts"
    return answer, ""


def ask_judge(setup: MiniAgentSetup, order: str, brief: str, *, home: Path, job_runner: JobRunner) -> Answer:
    pack = build_mini_agent_context_pack(setup, REPO_ROOT)
    usable, why, costs = None, "", []
    while usable is None and len(costs) < TRIES:
        record = run_job_in_empty_folder(job_runner, setup, pack, brief, pack_dir=home / PACK_FOLDER, folder_prefix="nn_blind_compare_")
        costs.append(record.get("cost_usd"))
        usable, why = read_usable(record)
    return Answer(setup.model, order, usable, why, costs)


def add_up(answers: Sequence[Answer]) -> float | None:
    """The cost of these answers, or None if that of any call isn't known."""
    costs = [cost for answer in answers for cost in answer.costs]
    return None if None in costs else round(sum(cost for cost in costs if cost is not None), 4)


def compare_answers(answers: Sequence[Answer]) -> tuple[list[dict[str, Any]], dict[str, float | None], list[str]]:
    """The answers of the judges that count, the three differences, and why the other judges don't count."""
    failed = {answer.model: answer.why_failed for answer in answers if answer.usable is None}
    counted = [answer.describe() for answer in answers if answer.model not in failed]
    differences = [round(answer["new"] - answer["old"], 1) for answer in counted]
    has_enough = len({answer["model"] for answer in counted}) >= JUDGES_NEEDED
    numbers = {
        "mean_difference": round(sum(differences) / len(differences), 1) if has_enough else None,
        "lowest_difference": min(differences) if has_enough else None,
        "highest_difference": max(differences) if has_enough else None,
    }
    return counted, numbers, [f"{model} doesn't count, because it gave no usable answer {TRIES} times: {why.rstrip('.')}" for model, why in failed.items()]


def log_comparisons(lines: Sequence[Mapping[str, Any]], home: Path) -> str | None:
    """Add the lines to the log, which only the user's own account can read, because the texts can be private. Return a warning if that fails."""
    file = home / LOG_FILE
    try:
        file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        file.touch(mode=0o600)
        for line in lines:
            append_json_line(file, line)
    except OSError as error:
        return f"this run couldn't be written to {file}: {error}. The result is complete, so there is nothing to do."
    return None


def find_full_path(path: str) -> str:
    return path if path == "-" else os.path.abspath(path)


def compare(args: argparse.Namespace, *, stdin: TextIO, home: Path, now: Callable[[], datetime], job_runner: JobRunner) -> dict[str, Any]:
    versions, reasons = read_versions([args.old, *args.new], stdin)
    if reasons:
        return {"output_state": "error", "reasons": reasons, "comparisons": []}
    old, *new_versions = versions
    setups = [read_mini_agent_setup(file) for company, file in SETUP_FILES.items() if company != CODEX or not args.without_codex]

    def build_brief(new: Version, order: str) -> str:
        first, second = (old, new) if order == "old_first" else (new, old)
        return read_prompt_file(PROMPT_FILE, readers=args.readers, a=first.text, b=second.text) + "\n"

    calls = [(new, setup, order, build_brief(new, order)) for new in new_versions for setup in setups for order in ORDERS]
    warnings = ["GPT Sol was left out, as --without_codex asked, so both other judges must count."] if args.without_codex else []
    if args.dry_run:
        return {"output_state": "planned", "calls": len(calls), "warnings": warnings}
    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        answers = list(pool.map(lambda call: ask_judge(*call[1:], home=home, job_runner=job_runner), calls))
    at, version = now().isoformat(timespec="seconds"), hash_prompt_files([PROMPT_FILE, *SETUP_FILES.values()])
    comparisons, lines = [], []
    for new in new_versions:
        own_answers = [answer for call, answer in zip(calls, answers, strict=True) if call[0] is new]
        counted, numbers, problems = compare_answers(own_answers)
        warnings += [f"In the comparison with {new.name}, {problem}." for problem in problems]
        if numbers["mean_difference"] is None:
            reasons.append(f"the comparison with {new.name} has fewer than {JUDGES_NEEDED} judges that count, so it says nothing. Run the command again once.")
        shown = [
            {**{field: answer[field] for field in ("model", "order")}, "difference": round(answer["new"] - answer["old"], 1)}
            | {field: answer[field] for field in ("better", "worst_in_both")}
            for answer in counted
        ]
        comparisons.append({"new": new.path, **numbers, "answers": shown})
        lines.append(
            {
                "at": at,
                "started_by": os.environ.get("NN_AGENT_NAME") or None,
                "readers": args.readers,
                "old_path": find_full_path(old.path),
                "new_path": find_full_path(new.path),
                "old_sha256": old.sha256,
                "new_sha256": new.sha256,
                "old_words": len(old.text.split()),
                "new_words": len(new.text.split()),
                "prompt_version": version,
                **numbers,
                "answers": counted,
                "cost_usd": add_up(own_answers),
            }
        )
    if warning := log_comparisons(lines, home):
        warnings.append(warning)
    return {
        "output_state": "error" if reasons else "compared",
        **({"reasons": reasons} if reasons else {}),
        "comparisons": comparisons,
        "note": NOTE,
        "cost_usd": add_up(answers),
        "warnings": warnings,
    }


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=COMMAND,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Exit 0 if every comparison has two judges that count, or with --dry_run, 2 if one has fewer, a file can't be read or two hold the same text.\n\n"
        + (__doc__ or ""),
    )
    parser.add_argument("--old", required=True, metavar="OLD", help="the old version, a file in UTF-8, or - for stdin")
    parser.add_argument(
        "--new",
        required=True,
        action="append",
        metavar="NEW",
        help=f"a new version, a file in UTF-8, or - for stdin. Repeat it for up to {MAX_NEW}; each is compared with OLD alone",
    )
    parser.add_argument(
        "--readers", required=True, metavar="LINE", help="who goes by the text and what for, in one or two sentences, without a hint which version is which"
    )
    parser.add_argument("--without_codex", action="store_true", help="leave GPT Sol out, for a time in which codex is to be spared")
    parser.add_argument("--dry_run", action="store_true", help="say how many calls it would make; start and log nothing")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    stdin: TextIO | None = None,
    home: Path | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    job_runner: JobRunner = run_any_reader,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if len(args.new) > MAX_NEW:
        parser.error(f"give at most {MAX_NEW} times --new")
    if [args.old, *args.new].count("-") > 1:
        parser.error("only one of --old and --new can be -, because there is only one stdin")
    if not args.readers.strip():
        parser.error("--readers is blank: say who goes by the text and what for")
    return run_and_print_tool_output(
        TOOL_NAME,
        lambda: compare(args, stdin=stdin or sys.stdin, home=home or Path.home(), now=now, job_runner=job_runner),
        EXIT_CODES,
        error_fields={"comparisons": []},
    )


if __name__ == "__main__":
    print(f"{TOOL_NAME}: Run the package instead: {COMMAND}", file=sys.stderr)
    sys.exit(2)
