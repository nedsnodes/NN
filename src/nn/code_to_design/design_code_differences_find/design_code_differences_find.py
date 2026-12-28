"""Ask a model where a program's code and its contract disagree, and write down what the program's manager decides on each finding.

Usage, from the top of the worktree that has the code:
    uv run python -m nn.code_to_design.design_code_differences_find compare PROGRAM [--contract TITLE] [--sections N ...] [--files FILE ...] [--dry-run]
    uv run python -m nn.code_to_design.design_code_differences_find record_answer ID ANSWER --case_happened HAPPENED --reason TEXT

compare never says which side is right: the program's manager decides that. It is run once for a new program or a large new section of a contract,
when the code is complete and pushed and before the reviews (design_to_main__AA). code_to_design__contract lists all that it promises.

~/.local/state/design_code_differences_find/findings.jsonl holds every finding. Contracts stand only in Drive, so nothing from there may go into the repo.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MINI_AGENT_START_MODULE, read_mini_agent_setup
from nn.agent_systems.named_agents.named_agent_session_dialog import replace_private_file
from nn.code_to_design.design_code_differences_find.texts_to_compare import (
    CODE_FOLDER,
    CompareInputError,
    build_code_text,
    build_design_text,
    count_words,
    find_code_files,
    find_contract_title,
    find_program_files,
    find_quote_place,
    format_part,
    is_test,
    pick_sections,
    split_contract,
)
from nn.common.command_frame__common import COULD_NOT_ANSWER_EXIT_CODE, ToolArgumentParser, print_tool_output
from nn.common.nn_agents_config__common import nn_agents_config_path, read_nn_agents_config
from nn.common.nn_gdocs_run__common import run_nn_gdocs
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.docs_system.documentation_expert.documentation_expert_shared import hold_lock

TOOL_NAME = "design_code_differences_find"
MODULE = "nn.code_to_design.design_code_differences_find"
EXIT_CODES = {"found": 0, "none_found": 0, "would_compare": 0, "recorded": 0, "refused": 1}
REPO_OF_THIS_CODE = Path(__file__).resolve().parents[4]
SETUP_FILE = Path(__file__).with_name("design_code_differences_find__mini_agent_setup.json")
PROMPT_FILE = Path(__file__).with_name("design_code_differences_find__prompt.md")
ANSWERS = ("code", "design", "declined")
CASE_HAPPENED = ("yes", "no", "not_checked")
UNUSED_FOR = timedelta(days=14)
TEST_CHECKOUT = "NN-test"  # program_run_log__common: runs there aren't real use
GIT_TIMEOUT_S = 60
LOCK_WAIT_S = 30
WHAT_TO_DO = (
    "The program's manager decides each finding: change the code, or change the contract, or decline. Change a sentence of the contract only if it is wrong about "
    "what the program should do, never just because the code does something else. Don't show the findings to a test_manager or test_coder, and don't put them "
    "into a pull request: they quote the code, and the contract, which isn't public. If the contract changes, tell the test_manager which sentences. "
    f"Then record each decision: uv run python -m {MODULE} record_answer ID {{{','.join(ANSWERS)}}} --case_happened {{{','.join(CASE_HAPPENED)}}} --reason TEXT"
)

Runner = Callable[..., subprocess.CompletedProcess]
Finding = dict[str, Any]


class CompareError(RuntimeError):
    """The comparison can't be made, or gave no usable answer; the message says why. cost_usd: what the model's run cost all the same."""

    def __init__(self, message: str, cost_usd: float = 0.0) -> None:
        super().__init__(message)
        self.cost_usd = cost_usd


@dataclass(frozen=True)
class DesignCodeDifferencesPaths:
    repo: Path = field(default_factory=Path.cwd)
    config: Path = field(default_factory=nn_agents_config_path)
    state_folder: Path = Path.home() / ".local" / "state" / TOOL_NAME
    run_log_folder: Path = Path.home() / ".local" / "state" / "NN_logs" / "tools" / "program_runs"

    @property
    def findings_file(self) -> Path:
        return self.state_folder / "findings.jsonl"


@dataclass(frozen=True)
class TextsToCompare:
    program: str
    contract: str
    sections: list[str]
    files: list[Path]
    hld: str | None
    brief: str
    code: dict[str, str]  # the whole text of each code file that the model sees something of
    design: dict[str, str]  # the whole text of the contract and the HLD


def run_git(repo: Path, arguments: Sequence[str], run: Runner, ok_exit_codes: tuple[int, ...] = (0,)) -> str:
    done = run(["git", "-C", str(repo), *arguments], capture_output=True, text=True, timeout=GIT_TIMEOUT_S, check=False)
    if done.returncode not in ok_exit_codes:
        raise CompareError(f"git {arguments[0]} exited {done.returncode}: {(done.stderr or '').strip()[-300:]}")
    return done.stdout


def read_findings(paths: DesignCodeDifferencesPaths) -> list[Finding]:
    if not paths.findings_file.exists():
        return []
    return [json.loads(line) for line in paths.findings_file.read_text(encoding="utf-8").splitlines() if line.strip()]


@contextmanager
def change_findings(paths: DesignCodeDifferencesPaths) -> Iterator[list[Finding]]:
    """Yield all findings to change in place, and save them, while no other run changes them."""
    paths.state_folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    give_up_at = time.monotonic() + LOCK_WAIT_S
    while True:
        with hold_lock(paths.state_folder / "lock") as is_held:
            if is_held:
                findings = read_findings(paths)
                yield findings
                replace_private_file(paths.findings_file, "".join(json.dumps(finding, ensure_ascii=False) + "\n" for finding in findings))
                return
        if time.monotonic() > give_up_at:
            raise CompareError(f"another run has held {paths.state_folder / 'lock'} for {LOCK_WAIT_S} seconds, so nothing was saved; run the command again")
        time.sleep(0.2)


def is_run_in_log(paths: DesignCodeDifferencesPaths, module: str) -> bool:
    for log in sorted(paths.run_log_folder.glob("*.jsonl")):
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            if module not in line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            program = entry.get("program") or ""
            if (program == module or program.startswith(f"{module}.")) and Path(entry.get("checkout") or "").name != TEST_CHECKOUT:
                return True
    return False


def find_why_unused(paths: DesignCodeDifferencesPaths, program: str, files: list[Path], now: datetime, run: Runner) -> str | None:
    """Why nobody seems to run the program, or None if somebody does or it can't be told."""
    main_file = next((path for path in files if path.name == "__main__.py" and path.parent.name == program), None)
    logged_days = sorted(log.stem for log in paths.run_log_folder.glob("*.jsonl"))
    if not main_file or not logged_days or datetime.fromisoformat(logged_days[0]).replace(tzinfo=UTC) > now - UNUSED_FOR:
        return None
    try:
        added = run_git(paths.repo, ["log", "origin/main", "--format=%ct", "--", str(main_file)], run).split()
    except CompareError:  # no origin/main here
        return None
    if not added or datetime.fromtimestamp(int(added[-1]), UTC) > now - UNUSED_FOR:
        return None
    naming = run_git(paths.repo, ["grep", "-l", "-w", program], run, ok_exit_codes=(0, 1)).splitlines()
    if any(main_file.parent not in Path(name).parents and not is_test(Path(name)) and "tests" not in Path(name).parts for name in naming):
        return None
    if is_run_in_log(paths, ".".join(main_file.parent.relative_to("src").parts)):
        return None
    return (
        f"nobody seems to run {program}: no other file in the repo names it, and the run log has no run of it since {logged_days[0]}. "
        "The log doesn't have the merge gate's runs or the Mac's. To compare it all the same, add --even_if_never_run"
    )


def gather_texts(paths: DesignCodeDifferencesPaths, options: argparse.Namespace, run: Runner, declined: list[Finding], files: list[Path]) -> TextsToCompare:
    """Read the code from the worktree and the contract from Google Docs, and build the model's brief."""

    def nn_gdocs(*arguments: str) -> dict[str, Any]:
        return run_nn_gdocs(arguments, account="claude", run=run)

    folder_id = read_nn_agents_config(paths.config).get("folder_id")
    if not folder_id:
        raise CompareError(f"{paths.config} has no folder_id, the ID of the NN folder in Drive")
    files_in_drive = nn_gdocs("list-folder", folder_id)["files"]
    doc_ids = {file["name"]: file["id"] for file in files_in_drive}
    contract = options.contract or find_contract_title(files, doc_ids)
    if contract not in doc_ids:
        raise CompareInputError(f"the NN folder has no doc titled {contract}")
    if sum(file["name"] == contract for file in files_in_drive) > 1:
        raise CompareInputError(f"the NN folder has several docs titled {contract}, so it isn't clear which one counts")
    hld = f"{options.program}__HLD" if f"{options.program}__HLD" in doc_ids else None
    design = {title: nn_gdocs("read", doc_ids[title], "--pending_suggestions", "apply")["text"] for title in filter(None, (contract, hld))}
    opening, sections = split_contract(design[contract])
    own = pick_sections(options.program, sections, options.sections)
    code_text, code = build_code_text(paths.repo, files, find_code_files(paths.repo))
    parts = [code_text, format_part(f"DESIGN: from {contract}", build_design_text(opening, sections, own))]
    if hld:
        parts.append(format_part(f"DESIGN: {hld}", design[hld]))
    if declined:
        quotes = "\n\n".join(f"- {finding['title']}\n  design: {finding['design']}\n  code: {finding['code']}" for finding in declined)
        parts.append(format_part("DIFFERENCES THAT THE OWNER KNOWS AND DECLINED: leave these out", quotes))
    brief = "".join(parts) + read_prompt_file(PROMPT_FILE)
    return TextsToCompare(options.program, contract, [section.number or section.heading for section in own], files, hld, brief, code, design)


def ask_model(paths: DesignCodeDifferencesPaths, brief: str, run: Runner) -> tuple[list[Finding], float]:
    """The model's differences, as it gave them, and what they cost."""
    timeout_s = read_mini_agent_setup(SETUP_FILE).timeout_s + 60  # mini_agent_start stops claude itself, and then says so
    paths.state_folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=paths.state_folder, prefix="compare_") as folder:
        brief_file, answer_file = Path(folder) / "brief.md", Path(folder) / "answer.json"
        brief_file.write_text(brief, encoding="utf-8")
        options = [f"--brief-file={brief_file}", f"--answer-file={answer_file}", f"--cwd={folder}", f"--base-dir={REPO_OF_THIS_CODE}"]
        try:
            run([sys.executable, "-m", MINI_AGENT_START_MODULE, str(SETUP_FILE), *options], capture_output=True, text=True, timeout=timeout_s, check=False)
            record = json.loads(answer_file.read_text(encoding="utf-8"))
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            raise CompareError(f"the model gave no answer: {type(error).__name__}: {error}") from error
    cost_usd = record.get("cost_usd") or 0.0
    if record.get("output_state") != "answered":
        raise CompareError(f"the model failed ({record.get('output_state')}): {'; '.join(record.get('reasons') or []) or 'no reason given'}", cost_usd)
    differences = (record.get("answer") or {}).get("differences")
    if not isinstance(differences, list) or not all(map(is_difference, differences)):
        raise CompareError("the model's answer has the wrong form: it isn't a list of differences with title, design, code, difference and case", cost_usd)
    return differences, cost_usd


def is_difference(item: object) -> bool:
    if not isinstance(item, dict) or not all(isinstance(item.get(key), str) for key in ("title", "difference", "case")):
        return False
    return all(item.get(key) is None or isinstance(item[key], str) for key in ("design", "code"))


def find_last_change(repo: Path, file: str, first: int, last: int, run: Runner) -> str | None:
    """The date and title of the last commit that changed these lines, or None if they aren't committed."""
    done = run(
        ["git", "-C", str(repo), "blame", "--line-porcelain", f"-L{first},{last}", "--", file],
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT_S,
        check=False,
    )
    if done.returncode != 0:
        return None
    commits = re.findall(r"^([0-9a-f]{40}) .*?^committer-time (\d+)$.*?^summary (.*?)$", done.stdout, re.MULTILINE | re.DOTALL)
    if not commits or any(set(commit) == {"0"} for commit, _, _ in commits):
        return None
    _, changed_at, title = max(commits, key=lambda commit: int(commit[1]))
    return f"{datetime.fromtimestamp(int(changed_at), UTC):%Y-%m-%d} {title}"


def as_words(quote: str | None) -> str:
    return " ".join((quote or "").split())


def place_findings(paths: DesignCodeDifferencesPaths, texts: TextsToCompare, differences: list[Finding], declined: list[Finding], run: Runner) -> list[Finding]:
    """The differences whose quotes stand in the texts and that weren't declined before, with their places."""
    known = {(as_words(finding["design"]), as_words(finding["code"])) for finding in declined}
    findings = []
    for difference in differences:
        design, code = as_words(difference.get("design")), as_words(difference.get("code"))
        design_at, code_at = find_quote_place(design, texts.design), find_quote_place(code, texts.code)
        if not (design or code) or (design and not design_at) or (code and not code_at) or (design, code) in known:
            continue
        findings.append(
            {
                **{key: difference[key] for key in ("title", "difference", "case")},
                "design": difference["design"] if design else None,
                "design_at": f"{design_at[0]}, line {design_at[1]}" if design_at else None,
                "code": difference["code"] if code else None,
                "code_at": f"{code_at[0]}:{code_at[1]}" if code_at else None,
                "code_changed": find_last_change(paths.repo, *code_at, run) if code_at else None,
            }
        )
    return findings


def save_findings(paths: DesignCodeDifferencesPaths, texts: TextsToCompare, findings: list[Finding], commit: str, now: datetime) -> list[Finding]:
    """Give each finding its id and save them. The id's number goes on from the highest so far."""
    if not findings:
        return []
    with change_findings(paths) as saved:
        highest = max((int(finding["id"][1:]) for finding in saved), default=0)
        numbered = [{"id": f"F{highest + place}", **finding} for place, finding in enumerate(findings, 1)]
        about = {"program": texts.program, "contract": texts.contract, "commit": commit, "found_at": now.isoformat(timespec="seconds")}
        saved += [finding | about | {"answer": None, "case_happened": None, "reason": None} for finding in numbered]
    return numbered


def compare(paths: DesignCodeDifferencesPaths, options: argparse.Namespace, now: datetime, run: Runner, output: dict[str, Any]) -> None:
    """Make the comparison, or plan it, and fill in output."""
    if options.files:
        files = [Path(name) for name in options.files]
        if missing := [str(path) for path in files if path.is_absolute() or ".." in path.parts or not (paths.repo / path).is_file()]:
            raise CompareInputError(f"not a file in {paths.repo}: {', '.join(missing)}; give each path from the worktree's top")
    else:
        files = find_program_files(options.program, find_code_files(paths.repo))
    why_unused = None if options.even_if_never_run else find_why_unused(paths, options.program, files, now, run)
    if why_unused:
        output |= {"output_state": "refused", "reasons": [why_unused]}
        return
    declined = [finding for finding in read_findings(paths) if finding["program"] == options.program and finding["answer"] == "declined"]
    texts = gather_texts(paths, options, run, declined, files)
    output["compared"] = {"files": list(map(str, files)), "contract": texts.contract, "sections": texts.sections, "hld": texts.hld}
    if options.dry_run:
        output |= {"output_state": "would_compare", "words": count_words(texts.brief)}
        return
    commit = run_git(paths.repo, ["rev-parse", "HEAD"], run).strip()
    differences, output["cost_usd"] = ask_model(paths, texts.brief, run)
    found = place_findings(paths, texts, differences, declined, run)
    output["findings"] = save_findings(paths, texts, found, commit, now)
    output["dropped"] = len(differences) - len(found)
    output["changed"] = bool(found)
    output["output_state"] = "found" if found else "none_found"
    if found:
        output["what_to_do"] = WHAT_TO_DO


def run_compare(paths: DesignCodeDifferencesPaths, options: argparse.Namespace, run: Runner) -> dict[str, Any]:
    output: dict[str, Any] = {"output_state": "error", "findings": [], "dropped": 0, "compared": None, "what_to_do": None, "cost_usd": 0.0}
    output |= {"reasons": [], "changed": False} | ({"dry_run": True} if options.dry_run else {})
    try:
        compare(paths, options, datetime.now(UTC), run, output)
    except Exception as error:  # noqa: BLE001
        output |= {
            "output_state": "error",
            "reasons": [str(error) if isinstance(error, CompareError | CompareInputError) else f"{type(error).__name__}: {error}"],
        }
        if isinstance(error, CompareError) and error.cost_usd:
            output["cost_usd"] = error.cost_usd
    return output


def record_answer(paths: DesignCodeDifferencesPaths, options: argparse.Namespace) -> dict[str, Any]:
    answer = {"answer": options.answer, "case_happened": options.case_happened, "reason": options.reason}
    output: dict[str, Any] = {
        "output_state": "error",
        "id": options.id,
        "answer": options.answer,
        "case_happened": options.case_happened,
        "changed": False,
        "reasons": [],
    }
    try:
        if not any(finding["id"] == options.id for finding in read_findings(paths)):
            raise CompareInputError(f"no finding has the id {options.id}")
        with change_findings(paths) as findings:
            next(finding for finding in findings if finding["id"] == options.id).update(answer)
        output |= {"output_state": "recorded", "changed": True}
    except Exception as error:  # noqa: BLE001
        output["reasons"] = [str(error) if isinstance(error, CompareError | CompareInputError) else f"{type(error).__name__}: {error}"]
    return output


def program_name(value: str) -> str:
    if not re.fullmatch(r"[a-z0-9_]+", value):
        raise argparse.ArgumentTypeError("a program's name has only lowercase letters, digits and _")
    return value


def non_empty(value: str) -> str:
    if not value.strip():
        raise argparse.ArgumentTypeError("it can't be empty")
    return value


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME, prog=TOOL_NAME, description="Find where a program's code and its contract disagree, without saying which is right."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    comparing = commands.add_parser(
        "compare",
        help="compare a program's code with its contract, by one run of a model",
        description="Run it from the top of the worktree that has the code. One JSON object on stdout. "
        "Exit 0 if the comparison was made, 1 if it was refused because nobody runs the program, 2 if it failed: see reasons.",
    )
    comparing.add_argument(
        "program", type=program_name, help=f"the name of a folder below {CODE_FOLDER}, or of a file there without .py; with --files, any name"
    )
    comparing.add_argument("--contract", metavar="TITLE", help="the contract's title (default: the contract named for the nearest folder above the code)")
    comparing.add_argument("--sections", nargs="+", metavar="N", help="the numbers of the contract's sections about it (default: those whose heading names it)")
    comparing.add_argument(
        "--files", nargs="+", metavar="FILE", help="the code files, from the worktree's top (default: all that PROGRAM names, without tests)"
    )
    comparing.add_argument("--even_if_never_run", action="store_true", help="compare it even if nobody seems to run it")
    comparing.add_argument("--dry-run", action="store_true", help="read and check everything, but run no model and save nothing")
    recording = commands.add_parser(
        "record_answer",
        help="record what the program's manager decided on a finding",
        description="A declined finding isn't reported again. A second answer takes the place of the first. Exit 0 if recorded, 2 if not: see reasons.",
    )
    recording.add_argument("id", help="the finding's id, such as F12")
    recording.add_argument("answer", choices=ANSWERS, help="code or design: that side was changed or will be; declined: neither")
    recording.add_argument(
        "--case_happened",
        required=True,
        choices=CASE_HAPPENED,
        help="yes: it came up in real use, not only in a test; no: somebody looked and found none; not_checked: nobody looked",
    )
    recording.add_argument("--reason", required=True, type=non_empty, metavar="TEXT", help="why, in a sentence")
    return parser


def run_design_code_differences_find(
    arguments: Sequence[str] | None = None, paths: DesignCodeDifferencesPaths | None = None, run: Runner = subprocess.run
) -> int:
    options = build_parser().parse_args(arguments)
    used_paths = paths or DesignCodeDifferencesPaths()
    output = run_compare(used_paths, options, run) if options.command == "compare" else record_answer(used_paths, options)
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


def main() -> int:
    return run_design_code_differences_find()


if __name__ == "__main__":
    print(f"{TOOL_NAME}: run it as: uv run python -m {MODULE}", file=sys.stderr)
    sys.exit(COULD_NOT_ANSWER_EXIT_CODE)
