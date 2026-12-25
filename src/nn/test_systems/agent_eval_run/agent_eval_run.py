"""Run a prompt's agent_evals: put each case to the prompt's real model several times and report how often it was right.

Usage, from the root of an NN worktree:
    uv run python -m nn.test_systems.agent_eval_run CASES_FILE [--case NAME]... [--runs N] [--max_usd USD] [--rule_out] [--dry-run]

It covers prompts that run as one mini-agent job without tools (mini_agent_start). CASES_FILE is NAME__agent_eval.json, beside the prompt:
    {"setup": "PATH__mini_agent_setup.json", "brief_files": ["PROMPT.md"],
     "cases": [{"name": "...", "brief": "..." or "brief_file": "PATH", "right_if": "a rule" or {"FIELD": VALUE},
                "file_edits": [{"file": "PATH", "text": "...", "replace_with": "..."}], "rule_out": {"file": "PATH", "text": "..."}}]}
brief_files, file_edits and rule_out are optional. Paths are relative to the current folder. test_systems__contract says what
each key and each result means. Stdout is one JSON object; every answer goes to ~/.local/state/nn-tests/agent_eval.jsonl.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    MiniAgentContextPack,
    MiniAgentSetup,
    MiniAgentStartError,
    build_mini_agent_context_pack,
    check_mini_agent_setup_file_path,
    read_mini_agent_setup,
    run_mini_agent_job,
)
from nn.operations.efficiency.daily_spend_cap.daily_spend_cap import reserve_daily_spend

AGENT_EVAL_TOOL_NAME = "agent_eval_run"
AGENT_EVAL_SUITE = "agent_eval"
AGENT_EVAL_PACKS = "agent_eval_packs"  # in the results folder: the system prompts that the models were given
AGENT_EVAL_EXIT_CODES = {"pass": 0, "planned": 0, "measured": 0, "fail": 1}
AGENT_EVAL_PASS_PERCENT = 80
AGENT_EVAL_DAILY_CAP_USD = Decimal(10)
AGENT_EVAL_PARALLEL = 5
AGENT_EVAL_UNKNOWN_COST_USD = 0.5  # counted for a call that ended without saying what it cost, such as a timeout
AGENT_EVAL_JUDGE = MiniAgentSetup(kind="agent-eval-judge", model="claude-sonnet-5-6", files=("agent_eval_run__judge__prompt.md",), tools=(), timeout_s=300)

Runner = Callable[..., subprocess.CompletedProcess]


class AgentEvalError(ValueError):
    """The cases file, or a file it names, can't be used; the message says which and why."""


@dataclass(frozen=True)
class AgentEvalPaths:
    results_folder: Path = field(default_factory=lambda: Path.home() / ".local" / "state" / "nn-tests")
    spend_folder: Path = field(default_factory=lambda: Path.home() / ".local" / "state" / "nn-agents" / "spend")


@dataclass(frozen=True)
class FileEdit:
    file: str
    text: str
    replace_with: str


@dataclass(frozen=True)
class AgentEvalCase:
    name: str
    brief: str
    right_if: str | dict
    file_edits: tuple[FileEdit, ...]
    rule_out: FileEdit | None


@dataclass(frozen=True)
class AgentEval:
    setup: MiniAgentSetup
    brief_files: tuple[str, ...]
    cases: tuple[AgentEvalCase, ...]


@dataclass(frozen=True)
class ReadyCase:
    """A case with its edits made: exactly what the model gets."""

    case: AgentEvalCase
    pack: MiniAgentContextPack
    brief: str


def _check_keys(value: object, where: str, required: set[str], optional: set[str]) -> dict:
    if not isinstance(value, dict):
        raise AgentEvalError(f"{where} must be a JSON object")
    missing, unknown = required - value.keys(), value.keys() - required - optional
    if missing or unknown:
        raise AgentEvalError(f"{where}: missing keys {sorted(missing)}, unknown keys {sorted(unknown)}")
    return value


def _check_text(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AgentEvalError(f"{where} must be a string that isn't blank")
    return value


def _check_path(value: object, where: str) -> str:
    path = _check_text(value, where)
    problem = check_mini_agent_setup_file_path(path)
    if problem:
        raise AgentEvalError(f"{where}: {path!r} must be a path inside the repo, relative to its root, with no '..'")
    return path


def _read_text(root: Path, name: str) -> str:
    try:
        return (root / name).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise AgentEvalError(f"can't read {name} in {root}: {error}; run the command from the root of the worktree") from error


def _parse_edit(value: object, where: str, *, rule_out: bool) -> FileEdit:
    data = _check_keys(value, where, {"file", "text"} if rule_out else {"file", "text", "replace_with"}, set())
    replace_with = "" if rule_out else data["replace_with"]
    if not isinstance(replace_with, str):
        raise AgentEvalError(f"{where}.replace_with must be a string")
    return FileEdit(_check_path(data["file"], f"{where}.file"), _check_text(data["text"], f"{where}.text"), replace_with)


def _parse_case(value: object, where: str, root: Path) -> AgentEvalCase:
    data = _check_keys(value, where, {"name", "right_if"}, {"brief", "brief_file", "file_edits", "rule_out"})
    name = _check_text(data["name"], f"{where}.name")
    where = f"case {name!r}"
    if ("brief" in data) == ("brief_file" in data):
        raise AgentEvalError(f"{where} must have either brief or brief_file, and not both")
    brief = data["brief"] if "brief" in data else _read_text(root, _check_path(data["brief_file"], f"{where}.brief_file"))
    right_if = data["right_if"]
    if not (isinstance(right_if, dict) and right_if):
        _check_text(right_if, f"{where}.right_if (a rule, or an object with at least one field)")
    edits = data.get("file_edits", [])
    if not isinstance(edits, list):
        raise AgentEvalError(f"{where}.file_edits must be a list")
    return AgentEvalCase(
        name=name,
        brief=_check_text(brief, f"{where}'s brief"),
        right_if=right_if,
        file_edits=tuple(_parse_edit(edit, f"{where}.file_edits[{number}]", rule_out=False) for number, edit in enumerate(edits)),
        rule_out=_parse_edit(data["rule_out"], f"{where}.rule_out", rule_out=True) if "rule_out" in data else None,
    )


def read_agent_eval(cases_file: Path, root: Path) -> AgentEval:
    try:
        value = json.loads(cases_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise AgentEvalError(f"can't read the cases file {cases_file}: {error}") from error
    data = _check_keys(value, str(cases_file), {"setup", "cases"}, {"brief_files"})
    try:
        setup = read_mini_agent_setup(root / _check_path(data["setup"], "setup"))
    except MiniAgentStartError as error:
        raise AgentEvalError(str(error)) from error
    if setup.tools:
        raise AgentEvalError(f"{data['setup']} gives the model tools {list(setup.tools)}, with which it could read the right answers in the cases file")
    brief_files = data.get("brief_files", [])
    if not isinstance(brief_files, list):
        raise AgentEvalError("brief_files must be a list")
    if not isinstance(data["cases"], list) or not data["cases"]:
        raise AgentEvalError("cases must be a list with at least one case")
    cases = tuple(_parse_case(case, f"cases[{number}]", root) for number, case in enumerate(data["cases"]))
    names = [case.name for case in cases]
    if len(set(names)) != len(names):
        raise AgentEvalError(f"each case needs a name of its own; repeated: {sorted({name for name in names if names.count(name) > 1})}")
    return AgentEval(setup, tuple(_check_path(name, "brief_files") for name in brief_files), cases)


def make_ready_case(evaluation: AgentEval, case: AgentEvalCase, root: Path, *, rule_out: bool) -> ReadyCase:
    """Make the case's edits on copies of the prompt's files, and build the pack and the brief from the copies. A rule_out is checked in every run."""
    edits = [*case.file_edits, *([case.rule_out] if case.rule_out else [])]
    texts = {name: _read_text(root, name) for name in (*evaluation.setup.files, *evaluation.brief_files)}
    for edit in edits:
        if edit.file not in texts:
            raise AgentEvalError(f"case {case.name!r} edits {edit.file}, which is neither in the setup's files nor in brief_files")
        count = texts[edit.file].count(edit.text)
        if count != 1:
            raise AgentEvalError(f"case {case.name!r}: this text must be in {edit.file} exactly once, but is there {count} times: {edit.text[:120]!r}")
        if rule_out or edit is not case.rule_out:
            texts[edit.file] = texts[edit.file].replace(edit.text, edit.replace_with)
    with tempfile.TemporaryDirectory(prefix="nn-agent-eval-") as folder:
        for name in evaluation.setup.files:
            copy = Path(folder) / name
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_text(texts[name], encoding="utf-8")
        try:
            pack = build_mini_agent_context_pack(evaluation.setup, Path(folder))
        except MiniAgentStartError as error:
            raise AgentEvalError(f"case {case.name!r}: {error}") from error
    return ReadyCase(case, pack, "\n\n".join([*(texts[name].rstrip() for name in evaluation.brief_files), case.brief]))


class Spending:
    """What the calls have cost, and whether another run fits under the cap, judging by the dearest run so far."""

    def __init__(self, max_usd: float) -> None:
        self.max_usd, self.spent, self.dearest, self.running = max_usd, 0.0, 0.0, 0
        self.changed = threading.Condition()

    def start(self) -> bool:
        """Wait for a free worker, and while the runs under way may still turn out cheap enough; False if another run doesn't fit."""
        with self.changed:
            while self.running >= AGENT_EVAL_PARALLEL or self.spent + (self.running + 1) * self.dearest > self.max_usd + 1e-9:  # 1e-9: float rounding
                if not self.running:
                    return False
                self.changed.wait()
            self.running += 1
            return True

    def finish(self, cost: float) -> None:
        with self.changed:
            self.running -= 1
            self.spent += cost
            self.dearest = max(self.dearest, cost)
            self.changed.notify_all()


def _cost(record: dict) -> float:
    cost = record.get("cost_usd")
    return float(cost) if isinstance(cost, int | float) else AGENT_EVAL_UNKNOWN_COST_USD


def _same_json(left: object, right: object) -> bool:
    """Compare as JSON text, because Python calls True and 1 equal."""
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def judge_answer(ready: ReadyCase, record: dict, call: Callable[[MiniAgentSetup, MiniAgentContextPack, str], dict]) -> tuple[str, str, float]:
    """Return right, wrong or no_verdict, the reason, and what judging cost."""
    if record["output_state"] == "error":
        return "no_verdict", "; ".join(record["reasons"]), 0.0
    if record["output_state"] != "answered":
        return "wrong", "the answer isn't a JSON object with output_state", 0.0
    right_if = ready.case.right_if
    if isinstance(right_if, dict):
        answer = record["answer"]
        different = [name for name, value in right_if.items() if name not in answer or not _same_json(answer[name], value)]
        return ("wrong", f"these fields differ from right_if: {different}", 0.0) if different else ("right", "every field in right_if matches", 0.0)
    judge_pack = build_mini_agent_context_pack(AGENT_EVAL_JUDGE, Path(__file__).parent)
    brief = f"===== RULE =====\n{right_if}\n\n===== BRIEF =====\n{ready.brief}\n\n===== ANSWER =====\n{record['result']}\n"
    judged = call(AGENT_EVAL_JUDGE, judge_pack, brief)
    verdict = judged.get("answer", {}).get("output_state")
    if verdict in ("right", "wrong"):
        return verdict, str(judged["answer"].get("reason", "")), _cost(judged)
    return "no_verdict", f"the judge gave no verdict: {judged.get('result') or judged.get('reasons')}", _cost(judged)


def case_outcome(right: int, wrong: int, runs: int) -> str:
    needed = math.ceil(runs * AGENT_EVAL_PASS_PERCENT / 100)
    return "pass" if right >= needed else "fail" if wrong > runs - needed else "no_answer"


def run_cases(evaluation: AgentEval, ready_cases: Sequence[ReadyCase], runs: int, max_usd: float, root: Path, pack_dir: Path, run: Runner) -> dict:
    spending = Spending(max_usd)

    def call(setup: MiniAgentSetup, pack: MiniAgentContextPack, brief: str) -> dict:
        return run_mini_agent_job(setup, pack, brief, cwd=root, pack_dir=pack_dir, runner=run)

    def one(ready: ReadyCase) -> dict:
        cost = 0.0
        try:
            record = call(evaluation.setup, ready.pack, ready.brief)
            cost = _cost(record)
            verdict, reason, judge_cost = judge_answer(ready, record, call)
            cost += judge_cost
        finally:
            spending.finish(cost)
        return {
            "case": ready.case.name,
            "verdict": verdict,
            "reason": reason,
            "cost_usd": round(cost, 4),
            "answer": record.get("result"),
            "pack_sha256": ready.pack.sha256,
            "brief_sha256": hashlib.sha256(ready.brief.encode()).hexdigest(),
        }

    jobs = [ready for _ in range(runs) for ready in ready_cases]
    # The first run goes alone: it shows what a run costs, and it puts the context pack in the provider's cache for the others.
    spending.start()
    done = [one(jobs[0])]
    with ThreadPoolExecutor(AGENT_EVAL_PARALLEL) as pool:
        # This thread admits the runs in order, so the ones that fit the cap are spread evenly over the cases.
        started = [(ready, pool.submit(one, ready) if spending.start() else None) for ready in jobs[1:]]
    not_started = {"verdict": "no_verdict", "reason": f"not started: it could pass the ${max_usd:g} cap", "cost_usd": 0.0}
    done += [future.result() if future else {"case": ready.case.name, **not_started} for ready, future in started]
    cases = {}
    for ready in ready_cases:
        mine = [result for result in done if result["case"] == ready.case.name]
        counts = {verdict: sum(result["verdict"] == verdict for result in mine) for verdict in ("right", "wrong", "no_verdict")}
        cases[ready.case.name] = {"outcome": case_outcome(counts["right"], counts["wrong"], runs), **counts}
    return {"cases": cases, "runs": done, "cost_usd": round(spending.spent, 4)}


class AgentEvalArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(2, f"{AGENT_EVAL_TOOL_NAME}: {message}\n")


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise ValueError
    return number


def _positive_usd(value: str) -> Decimal:
    try:
        amount = Decimal(value)
    except ArithmeticError as error:
        raise ValueError from error
    if not amount.is_finite() or amount <= 0:
        raise ValueError
    return amount


def build_agent_eval_run_parser() -> argparse.ArgumentParser:
    parser = AgentEvalArgumentParser(
        prog=f"uv run python -m nn.test_systems.{AGENT_EVAL_TOOL_NAME}",
        allow_abbrev=False,
        description=(
            f"Put each case to the prompt's real model several times. A case passes if at least {AGENT_EVAL_PASS_PERCENT}% of its runs are right. "
            "Exit 0 if every case passed (or, with --rule_out, if every run got a verdict), 1 if one failed, 2 if there is no verdict. "
            "This finds a broken prompt; it doesn't measure how good one is: a prompt that is right 70% of the time still passes about half the time."
        ),
    )
    parser.add_argument("cases_file", type=Path, metavar="CASES_FILE", help="NAME__agent_eval.json, beside the prompt")
    parser.add_argument("--case", action="append", metavar="NAME", help="run only this case; repeat for more (default: every case)")
    parser.add_argument("--runs", type=_positive_int, default=5, metavar="N", help="runs of each case (default: %(default)s)")
    parser.add_argument(
        "--max_usd",
        type=_positive_usd,
        default=Decimal(2),
        metavar="USD",
        help="start no run that could take this command past it, judging by the dearest run so far; the first run always starts (default: %(default)s)",
    )
    parser.add_argument(
        "--rule_out", action="store_true", help="run the cases that have a rule_out, with that text removed; report rates, pass or fail nothing"
    )
    parser.add_argument("--dry-run", action="store_true", help="check the cases and list what would run; call no model, write nothing")
    return parser


def _select_cases(evaluation: AgentEval, names: list[str] | None, *, rule_out: bool) -> list[AgentEvalCase]:
    unknown = set(names or ()) - {case.name for case in evaluation.cases}
    if unknown:
        raise AgentEvalError(f"no such case: {sorted(unknown)}; the file has {[case.name for case in evaluation.cases]}")
    chosen = [case for case in evaluation.cases if not names or case.name in names]
    if rule_out:
        without = [case.name for case in chosen if not case.rule_out]
        if names and without:
            raise AgentEvalError(f"--rule_out: these cases have no rule_out: {without}")
        chosen = [case for case in chosen if case.rule_out]
        if not chosen:
            raise AgentEvalError("--rule_out: no case in the file has a rule_out")
    return chosen


def _run(args: argparse.Namespace, output: dict, paths: AgentEvalPaths, root: Path, run: Runner, clock: Callable[[], float] | None) -> None:
    evaluation = read_agent_eval(args.cases_file, root)
    cases = _select_cases(evaluation, args.case, rule_out=args.rule_out)
    every_case = {case.name: make_ready_case(evaluation, case, root, rule_out=args.rule_out) for case in evaluation.cases}  # a wrong case stops any run
    ready = [every_case[case.name] for case in cases]
    results_file = paths.results_folder / f"{AGENT_EVAL_SUITE}.jsonl"
    output["model"] = evaluation.setup.model
    if args.dry_run:
        output["output_state"] = "planned"
        output["changed"] = True  # a real run would reserve money and record its result
        output["planned_actions"] = [f"run case {case.name!r} {args.runs} times on {evaluation.setup.model}" for case in cases]
        output["planned_actions"] += [
            f"judge up to {args.runs} answers of case {case.name!r} on {AGENT_EVAL_JUDGE.model}" for case in cases if isinstance(case.right_if, str)
        ]
        output["planned_actions"] += [f"keep the system prompts in {paths.results_folder / AGENT_EVAL_PACKS}"]
        output["planned_actions"] += [f"reserve ${args.max_usd} of the ${AGENT_EVAL_DAILY_CAP_USD} a day for all evals", f"append a line to {results_file}"]
        return
    reserved = reserve_daily_spend(AGENT_EVAL_TOOL_NAME, args.max_usd, AGENT_EVAL_DAILY_CAP_USD, ledger_dir=paths.spend_folder, now=clock() if clock else None)
    if reserved["output_state"] != "recorded":
        raise AgentEvalError(
            f"no model was called: with this command's ${args.max_usd}, evals would have reserved ${reserved['total_usd']} in 24 hours, "
            f"over their ${AGENT_EVAL_DAILY_CAP_USD} cap; give a lower --max_usd (at most ${AGENT_EVAL_DAILY_CAP_USD}), or, if it is already within that, run it tomorrow"
        )
    output["changed"] = True
    paths.results_folder.mkdir(parents=True, exist_ok=True)
    done = run_cases(evaluation, ready, args.runs, float(args.max_usd), root, paths.results_folder / AGENT_EVAL_PACKS, run)
    outcomes = {name: result["outcome"] for name, result in done["cases"].items()}
    if args.rule_out:
        for result in done["cases"].values():
            del result["outcome"]
        output["output_state"] = "no_answer" if any(result["no_verdict"] for result in done["cases"].values()) else "measured"
    else:
        output["output_state"] = next((state for state in ("fail", "no_answer") if state in outcomes.values()), "pass")
    output.update({"cases": done["cases"], "cost_usd": done["cost_usd"], "results_file": str(results_file)})
    output["reasons"] = [f"{result['case']}: {result['verdict']}: {result['reason']}" for result in done["runs"] if result["verdict"] != "right"]
    try:
        with results_file.open("a", encoding="utf-8") as results:
            results.write(json.dumps({**output, "runs": done["runs"]}, ensure_ascii=False) + "\n")
    except OSError as error:
        output["warnings"].append(f"couldn't record the result in {results_file}: {error}")


def main(
    arguments: Sequence[str],
    paths: AgentEvalPaths | None = None,
    root: Path | None = None,
    run: Runner = subprocess.run,
    clock: Callable[[], float] | None = None,
) -> int:
    args = build_agent_eval_run_parser().parse_args(arguments)
    output: dict = {
        "output_state": "error",
        "suite": AGENT_EVAL_SUITE,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "cases_file": str(args.cases_file),
        "rule_out": args.rule_out,
        "dry_run": args.dry_run,
        "changed": False,
        "reasons": [],
        "warnings": [],
    }
    try:
        _run(args, output, paths or AgentEvalPaths(), (root or Path.cwd()).resolve(), run, clock)
    except AgentEvalError as error:
        output.update({"output_state": "error", "reasons": [str(error)]})
    except Exception as error:  # noqa: BLE001 - the required top-level catch
        output.update({"output_state": "error", "reasons": [f"unexpected {type(error).__name__}: {error}"]})
    code = AGENT_EVAL_EXIT_CODES.get(output["output_state"], 2)
    if code:
        print(f"{AGENT_EVAL_TOOL_NAME}: {output['output_state']}: {' '.join('; '.join(output['reasons']).split())}", file=sys.stderr)
    print(json.dumps(output, indent=2, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.stderr.write(f"{AGENT_EVAL_TOOL_NAME}: run it as a package: uv run python -m nn.test_systems.{AGENT_EVAL_TOOL_NAME}\n")
    sys.exit(2)
