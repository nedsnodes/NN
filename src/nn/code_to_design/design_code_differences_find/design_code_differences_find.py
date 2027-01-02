"""Ask a model where a program's code and its contract disagree, and write down what the program's manager decides on each finding.

Usage, from the top of the worktree that has the code:
    uv run python -m nn.code_to_design.design_code_differences_find compare PROGRAM [--contract TITLE] [--sections N ...] [--files FILE ...] [--dry-run]
    uv run python -m nn.code_to_design.design_code_differences_find record_answer ID ANSWER --case_happened HAPPENED --reason TEXT
    uv run --project ~/NN python -m nn.code_to_design.design_code_differences_find compare_due [--dry-run]

compare never says which side is right: the program's manager decides that. It is run once for a new program or a large new section of a contract,
when the code is complete and pushed and before the reviews (design_to_main__AA). code_to_design__contract lists all that it promises.

compare_due is for programs that are on main, in ~/NN, wherever it is started: a timer starts it every hour. It compares one program that was never compared, or whose code
has grown by more than LINES_LIMIT lines since, and sends the contract's owner the findings. due_programs.py says which one.

~/.local/state/design_code_differences_find/findings.jsonl holds every finding, and comparisons.jsonl there a line for each comparison. Contracts stand only in Drive, so nothing from there may go into the repo.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MINI_AGENT_START_MODULE, read_mini_agent_setup
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.code_to_design.design_code_differences_find.due_programs import DueProgram, find_due_programs, find_programs
from nn.code_to_design.design_code_differences_find.texts_to_compare import (
    CODE_FOLDER,
    CompareInputError,
    LeftOut,
    build_code_text,
    build_design_text,
    count_words,
    find_code_files,
    find_contract_title,
    find_heading_above,
    find_program_files,
    find_quote_place,
    format_part,
    pick_sections,
    split_contract,
)
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import COULD_NOT_ANSWER_EXIT_CODE, ToolArgumentParser, print_tool_output
from nn.common.command_run__common import run_command
from nn.common.file_lock__common import hold_lock
from nn.common.json_file__common import append_json_line, read_JSON_lines, write_state_file
from nn.common.nn_agents_config__common import nn_agents_config_path, read_nn_agents_config
from nn.common.nn_gdocs_run__common import run_nn_gdocs
from nn.common.prompt_file__common import read_prompt_file

TOOL_NAME = "design_code_differences_find"
MODULE = "nn.code_to_design.design_code_differences_find"
EXIT_CODES = {"found": 0, "none_found": 0, "would_compare": 0, "recorded": 0, "nothing_due": 0, "message_sent": 0, "busy": 0}
REPO_OF_THIS_CODE = Path(__file__).resolve().parents[4]
SETUP_FILE = Path(__file__).with_name("design_code_differences_find__mini_agent_setup.json")
PROMPT_FILE = Path(__file__).with_name("design_code_differences_find__prompt.md")
ANSWERS = ("code", "design", "declined")
CASE_HAPPENED = ("yes", "no", "not_checked")
GIT_TIMEOUT_S = 60
LOCK_WAIT_S = 30
PASS_OVER_FAILED = timedelta(hours=24)
SENDER = "code_to_design_manager"
WHAT_TO_DO = """\
Before you decide, look for an open pull request that changes one of the compared files: a contract is changed before its code, so a difference can be a change under way.
If you aren't the program's manager, give it the findings: it decides each one, by changing the code, changing the contract, or declining.
If the contract differs from the code, change its sentence only if it is wrong about what the program should do, never just because the code does something else.
If you change the contract, tell the test_manager which sentences changed.
Never show the findings to a test_manager or test_coder, because they tell what the code does.
Never put them into a pull request or the repo, because contracts aren't public.
Once a finding is decided, record it. ANSWER is code, design or declined, and HAPPENED is yes, no or not_checked:"""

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

    @property
    def findings_file(self) -> Path:
        return self.state_folder / "findings.jsonl"

    @property
    def comparisons_file(self) -> Path:
        return self.state_folder / "comparisons.jsonl"

    @property
    def failed_file(self) -> Path:
        return self.state_folder / "compare_due_failed.json"  # the time of the last failure of each program that compare_due passes over

    @property
    def unsent_message_file(self) -> Path:
        return self.state_folder / "unsent_message.json"  # what the contract's owner hasn't been told yet


@dataclass(frozen=True)
class TextsToCompare:
    program: str
    contract: str
    sections: list[str]
    files: list[Path]
    hld: str | None
    brief: str
    code: dict[str, str]  # the whole text of each code file that the model sees something of
    design: dict[str, str]  # what the model sees of the contract, and the whole HLD
    left_out: list[LeftOut]


def run_git(repo: Path, arguments: Sequence[str], run: Runner) -> str:
    return run_command(["git", "-C", str(repo), *arguments], run, timeout=GIT_TIMEOUT_S, error=CompareError).stdout


def read_findings(paths: DesignCodeDifferencesPaths) -> list[Finding]:
    return read_JSON_lines(paths.findings_file)


@contextmanager
def change_findings(paths: DesignCodeDifferencesPaths) -> Iterator[list[Finding]]:
    """Yield all findings to change in place, and save them if they did change, while no other run changes them."""
    paths.state_folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_file = paths.state_folder / "lock"
    with hold_lock(lock_file, wait_s=LOCK_WAIT_S) as is_held:
        if not is_held:
            raise CompareError(f"another run has held {lock_file} for {LOCK_WAIT_S} seconds, so nothing was saved; run the command again")
        findings = read_findings(paths)
        before = deepcopy(findings)
        yield findings
        if findings != before:
            write_file_atomically(paths.findings_file, "".join(json.dumps(finding, ensure_ascii=False) + "\n" for finding in findings), 0o600)


def list_NN_folder(paths: DesignCodeDifferencesPaths, run: Runner) -> list[dict[str, str]]:
    folder_id = read_nn_agents_config(paths.config).get("folder_id")
    if not folder_id:
        raise CompareError(f"{paths.config} has no folder_id, the ID of the NN folder in Drive")
    return run_nn_gdocs(["list-folder", folder_id], account="claude", run=run)["files"]


def read_doc(doc_id: str, run: Runner) -> dict[str, Any]:
    return run_nn_gdocs(["read", doc_id, "--pending_suggestions", "apply"], account="claude", run=run)


def gather_texts(paths: DesignCodeDifferencesPaths, options: argparse.Namespace, run: Runner, declined: list[Finding], files: list[Path]) -> TextsToCompare:
    """Read the code from the worktree and the contract from Google Docs, and build the model's brief."""
    files_in_drive = list_NN_folder(paths, run)
    doc_ids = {file["name"]: file["id"] for file in files_in_drive}
    contract = options.contract or find_contract_title(files, doc_ids)
    if contract not in doc_ids:
        raise CompareInputError(f"the NN folder has no doc titled {contract}")
    if sum(file["name"] == contract for file in files_in_drive) > 1:
        raise CompareInputError(
            f"the NN folder has several docs titled {contract}, so it isn't clear which one counts; give all but one another title, or name another doc with --contract"
        )
    hld = f"{options.program}__HLD" if f"{options.program}__HLD" in doc_ids else None
    design = {title: read_doc(doc_ids[title], run)["text"] for title in filter(None, (contract, hld))}
    opening, sections = split_contract(design[contract])
    own = pick_sections(options.program, sections, options.sections)
    code_text, code, code_left_out = build_code_text(paths.repo, files, find_code_files(paths.repo))
    design_text, design_left_out = build_design_text(opening, sections, own)
    parts = [code_text, format_part(f"DESIGN: from {contract}", design_text)]
    if hld:
        parts.append(format_part(f"DESIGN: {hld}", design[hld]))
    if declined:
        quotes = "\n\n".join(f"- {finding['title']}\n  design: {finding['design']}\n  code: {finding['code']}" for finding in declined)
        parts.append(format_part("DIFFERENCES THAT THE OWNER KNOWS AND DECLINED: leave these out", quotes))
    brief = "".join(parts) + read_prompt_file(PROMPT_FILE)
    return TextsToCompare(
        options.program,
        contract,
        [section.number or section.heading for section in own],
        files,
        hld,
        brief,
        code,
        {**design, contract: design_text},
        design_left_out + code_left_out,
    )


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
    answer = record.get("answer") or {}
    differences = answer.get("differences")
    if answer.get("output_state") != "compared" or not isinstance(differences, list) or not all(map(is_difference, differences)):
        raise CompareError(
            "the model's answer has the wrong form: it isn't output_state compared and a list of differences with title, design, code, difference and case",
            cost_usd,
        )
    return differences, cost_usd


def is_difference(item: object) -> bool:
    if not isinstance(item, dict) or not all(isinstance(item.get(key), str) for key in ("title", "difference", "case")):
        return False
    return all(key in item and (item[key] is None or isinstance(item[key], str)) for key in ("design", "code"))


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
                "design_at": {"doc": design_at[0], "heading": find_heading_above(texts.design[design_at[0]], design_at[1])} if design_at else None,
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


def build_what_to_do(findings: list[Finding]) -> str:
    """One instruction on each line, and then the command for each finding."""
    commands = [f'uv run python -m {MODULE} record_answer {finding["id"]} ANSWER --case_happened HAPPENED --reason "REASON"' for finding in findings]
    return "\n".join([WHAT_TO_DO, *commands])


def compare(paths: DesignCodeDifferencesPaths, options: argparse.Namespace, now: datetime, run: Runner, output: dict[str, Any]) -> None:
    """Make the comparison, or plan it, and fill in output."""
    if options.files:
        files = [Path(name) for name in options.files]
        if missing := [str(path) for path in files if path.is_absolute() or ".." in path.parts or not (paths.repo / path).is_file()]:
            raise CompareInputError(f"not a file in {paths.repo}: {', '.join(missing)}; give each path from the worktree's top")
    else:
        files = find_program_files(options.program, find_code_files(paths.repo))
    commit = run_git(paths.repo, ["rev-parse", "HEAD"], run).strip()
    declined = [finding for finding in read_findings(paths) if finding["program"] == options.program and finding["answer"] == "declined"]
    texts = gather_texts(paths, options, run, declined, files)
    output["compared"] = {"files": list(map(str, files)), "contract": texts.contract, "sections": texts.sections, "hld": texts.hld}
    output["compared"]["left_out"] = [asdict(text) for text in texts.left_out]
    if options.dry_run:
        output |= {"output_state": "would_compare", "words": count_words(texts.brief)}
        return
    differences, output["cost_usd"] = ask_model(paths, texts.brief, run)
    found = place_findings(paths, texts, differences, declined, run)
    output["findings"] = save_findings(paths, texts, found, commit, now)
    if not (options.files or options.contract or options.sections):  # else it may have been only a part of the program
        compared_at = now.isoformat(timespec="seconds")
        append_json_line(paths.comparisons_file, {"program": texts.program, "commit": commit, "compared_at": compared_at, "cost_usd": output["cost_usd"]})
    output["dropped"] = len(differences) - len(found)
    output["changed"] = bool(found)
    output["output_state"] = "found" if found else "none_found"
    if found:
        output["what_to_do"] = build_what_to_do(output["findings"])


def run_compare(paths: DesignCodeDifferencesPaths, options: argparse.Namespace, now: datetime, run: Runner) -> dict[str, Any]:
    output: dict[str, Any] = {"output_state": "error", "findings": [], "dropped": 0, "compared": None, "what_to_do": None, "cost_usd": 0.0}
    output |= {"reasons": [], "changed": False} | ({"dry_run": True} if options.dry_run else {})
    try:
        compare(paths, options, now, run, output)
    except Exception as error:  # noqa: BLE001
        output |= {
            "output_state": "error",
            "reasons": [str(error) if isinstance(error, CompareError | CompareInputError) else f"{type(error).__name__}: {error}"],
        }
        if isinstance(error, CompareError) and error.cost_usd:
            output["cost_usd"] = error.cost_usd
    return output


def find_due_now(paths: DesignCodeDifferencesPaths, doc_ids: dict[str, str], now: datetime, run: Runner) -> tuple[list[DueProgram], list[DueProgram]]:
    """The due programs in their order, and those of them that compare_due passes over because they failed in the last 24 hours."""
    contracts = {title: split_contract(read_doc(doc_id, run)["text"])[1] for title, doc_id in doc_ids.items() if title.endswith("__contract")}

    def diffs_since(commit: str) -> list[str]:
        git = ["git", "-C", str(paths.repo)]
        if run([*git, "cat-file", "-e", f"{commit}^{{commit}}"], capture_output=True, text=True, timeout=GIT_TIMEOUT_S, check=False).returncode != 0:
            return []
        return [run_git(paths.repo, ["diff", "-M", "--numstat", "-z", span, "--", str(CODE_FOLDER)], run) for span in (f"{commit}..HEAD", f"{commit}...HEAD")]

    due = find_due_programs(find_programs(paths.repo, contracts), read_JSON_lines(paths.comparisons_file), read_findings(paths), diffs_since)
    failed = {name for name, at in read_failed(paths).items() if now - datetime.fromisoformat(at) < PASS_OVER_FAILED}
    return [program for program in due if program.name not in failed], [program for program in due if program.name in failed]


def read_failed(paths: DesignCodeDifferencesPaths) -> dict[str, str]:
    return json.loads(paths.failed_file.read_text(encoding="utf-8")) if paths.failed_file.exists() else {}


def build_message(program: str, compared: dict[str, Any], findings: list[Finding], what_to_do: str) -> str:
    """What the contract's owner gets."""
    lines = [
        f"{program} and {compared['contract']} disagree in {len(findings)} place(s): please decide each one.",
        "A job, compare_due of design_code_differences_find, compared them, because the code was never compared or has grown.",
        "A model found these, and nobody has checked them. No answer to this message is needed.",
    ]
    for finding in findings:
        design_at = finding["design_at"]
        lines += [
            f"\n{finding['id']}: {finding['title']}",
            f"- Difference: {finding['difference']}",
            f"- Case: {finding['case']}",
            f"- {design_at['doc']}, {design_at['heading']}: {finding['design']}" if design_at else "- The contract and the HLD say nothing.",
            f"- {finding['code_at']}, changed {finding['code_changed']}:\n{finding['code']}" if finding["code_at"] else "- The code has nothing.",
        ]
    return "\n".join([*lines, "\nWhat to do, from your worktree:", what_to_do])


def send_message(paths: DesignCodeDifferencesPaths, doc_ids: dict[str, str], run: Runner, output: dict[str, Any]) -> None:
    """Send the message in unsent_message_file to the owner that the contract has now, and delete the file once it has gone."""
    message = json.loads(paths.unsent_message_file.read_text(encoding="utf-8"))
    output |= {"program": message["program"], "findings": message["findings"]}
    untold = f"nobody was told of {', '.join(message['findings'])}, and the next run tries again"
    if message["contract"] not in doc_ids:
        raise CompareError(f"the NN folder has no doc titled {message['contract']}, so {untold}")
    doc = read_doc(doc_ids[message["contract"]], run)
    if doc.get("drive_values_error"):  # else its owner would be taken for unknown
        raise CompareError(f"the owner of {message['contract']} can't be read now ({doc['drive_values_error']}), so {untold}")
    owner = doc.get("owner")
    if not owner:
        raise CompareError(f"{message['contract']} has no owner, so {untold}")
    if problem := run_send_named_agent_message(SENDER, owner, message["text"], run, can_wait=True).problem:
        raise CompareError(f"{untold}: {problem}")
    paths.unsent_message_file.unlink()
    output |= {"sent_to": owner, "changed": True}


def compare_due(paths: DesignCodeDifferencesPaths, options: argparse.Namespace, now: datetime, run: Runner, output: dict[str, Any]) -> None:
    """Send the message that an earlier run couldn't send, or else compare the first due program and tell the contract's owner. Fill in output."""
    doc_ids = {file["name"]: file["id"] for file in list_NN_folder(paths, run)}
    if paths.unsent_message_file.exists() and not options.dry_run:
        send_message(paths, doc_ids, run, output)
        output["output_state"] = "message_sent"
        return
    due, passed_over = find_due_now(paths, doc_ids, now, run)
    output["due"] = [program.name for program in [*due, *passed_over]]
    if not due:
        output["output_state"] = "nothing_due"
        return
    program = due[0]
    output |= {"program": program.name, "lines": program.lines}
    if options.dry_run:
        output["output_state"] = "would_compare"
        return
    compared = run_compare(paths, argparse.Namespace(program=program.name, contract=None, sections=None, files=None, dry_run=False), now, run)
    output |= {"cost_usd": compared["cost_usd"], "changed": compared["changed"], "findings": [finding["id"] for finding in compared["findings"]]}
    failed = {name: at for name, at in read_failed(paths).items() if name != program.name}
    if compared["output_state"] == "error":
        write_state_file(paths.failed_file, {**failed, program.name: now.isoformat()})
        raise CompareError(f"{program.name}: {'; '.join(compared['reasons'])}")
    write_state_file(paths.failed_file, failed)
    if compared["findings"]:
        text = build_message(program.name, compared["compared"], compared["findings"], compared["what_to_do"])
        message = {"program": program.name, "contract": compared["compared"]["contract"], "findings": output["findings"], "text": text}
        write_state_file(paths.unsent_message_file, message)
        send_message(paths, doc_ids, run, output)
    output["output_state"] = compared["output_state"]


def run_compare_due(paths: DesignCodeDifferencesPaths, options: argparse.Namespace, now: datetime, run: Runner) -> dict[str, Any]:
    output: dict[str, Any] = {"output_state": "error", "program": None, "lines": None, "due": [], "findings": [], "sent_to": None, "cost_usd": 0.0}
    output |= {"reasons": [], "changed": False} | ({"dry_run": True} if options.dry_run else {})
    try:
        # A dry run writes nothing, not even the lock's file.
        with nullcontext(True) if options.dry_run else hold_lock(paths.state_folder / "compare_due.lock") as is_held:
            if is_held:
                compare_due(paths, options, now, run, output)
            else:
                output["output_state"] = "busy"
    except Exception as error:  # noqa: BLE001
        output |= {"output_state": "error", "reasons": [str(error) if isinstance(error, CompareError) else f"{type(error).__name__}: {error}"]}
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
            finding = next(finding for finding in findings if finding["id"] == options.id)
            is_new = {key: finding.get(key) for key in answer} != answer
            finding.update(answer)
        output |= {"output_state": "recorded", "changed": is_new}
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
        "Exit 0 if the comparison was made, 2 if it failed: see reasons.",
    )
    comparing.add_argument(
        "program", type=program_name, help=f"the name of a folder below {CODE_FOLDER}, or of a file there without .py; with --files, any name"
    )
    comparing.add_argument("--contract", metavar="TITLE", help="the contract's title (default: the contract named for the nearest folder above the code)")
    comparing.add_argument("--sections", nargs="+", metavar="N", help="the numbers of the contract's sections about it (default: those whose heading names it)")
    comparing.add_argument(
        "--files", nargs="+", metavar="FILE", help="the code files, from the worktree's top (default: all that PROGRAM names, without tests)"
    )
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
    comparing_due = commands.add_parser(
        "compare_due",
        help="compare one program on main that was never compared, or whose code has grown, and tell the contract's owner",
        description="It looks at ~/NN, wherever it is started; a timer starts it every hour. One JSON object on stdout. Exit 0, also if nothing is due; 2 if it failed: see reasons.",
    )
    comparing_due.add_argument("--dry-run", action="store_true", help="say which programs are due, but run no model, save nothing and send nothing")
    return parser


def run_design_code_differences_find(
    arguments: Sequence[str] | None = None,
    paths: DesignCodeDifferencesPaths | None = None,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    options = build_parser().parse_args(arguments)
    # compare_due is about main, wherever it is started; compare is about the worktree that it is started in.
    used_paths = paths or (DesignCodeDifferencesPaths(repo=Path.home() / "NN") if options.command == "compare_due" else DesignCodeDifferencesPaths())
    if options.command == "compare":
        output = run_compare(used_paths, options, now().astimezone(UTC), run)
    elif options.command == "compare_due":
        output = run_compare_due(used_paths, options, now().astimezone(UTC), run)
    else:
        output = record_answer(used_paths, options)
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


def main() -> int:
    return run_design_code_differences_find()


if __name__ == "__main__":
    print(f"{TOOL_NAME}: run it as: uv run python -m {MODULE}", file=sys.stderr)
    sys.exit(COULD_NOT_ANSWER_EXIT_CODE)
