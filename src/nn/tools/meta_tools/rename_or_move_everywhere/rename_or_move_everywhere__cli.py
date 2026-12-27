"""The command line of rename_or_move_everywhere."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.tools.meta_tools.rename_or_move_everywhere import machine_rename
from nn.tools.meta_tools.rename_or_move_everywhere.journal import Journal
from nn.tools.meta_tools.rename_or_move_everywhere.name_matching import KINDS, NameMatcher
from nn.tools.meta_tools.rename_or_move_everywhere.rename_or_move_everywhere import (
    REPO,
    TOOL_NAME,
    WORKFLOWS_STAGED,
    DecisionsClashError,
    Job,
    LaterExports,
    Plan,
    change_repo,
    folders_not_emptied,
    for_the_user,
    leave_exports_for_later,
    names_that_stay,
    open_pull_requests,
    plan_counts,
    plan_everything,
    plan_fields,
    plan_repo,
    read_job,
    top_of_checkout,
    undecided,
    workflows_in_the_way,
)

EXIT_CODES = {
    "planned": 0,
    "needs_decisions": 1,
    "nothing_left": 0,
    "names_left": 1,
    "not_all_searched": 2,
    "applied": 0,
    "partly_applied": 1,
    "refused": 1,
    "undone": 0,
    "partly_undone": 1,
}
PLAN, CHECK = "plan", "check"
REPO_FILES, EXPORT_CONFIG, MACHINE = "apply_repo", "apply_export_config", "apply_machine"
UNDO = "undo"


def _parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=TOOL_NAME,
        description="Rename names everywhere: in code, docs, agents and this machine. "
        "plan and check change nothing: plan exits 0 if every place is decided and 1 if some need a decision, check exits 0 if no old name is left, 1 if some are, and 2 if it found none but couldn't read every doc or file. "
        "The other actions each change one part. "
        "apply_repo changes and moves the files of the checkout; those that an export writes move too but keep their text, so CI passes only after the next export, or with --exports_later. It puts a changed GitHub workflow in .github/workflows-staged/ (undo it with git); apply_export_config changes docs-export.json; "
        "apply_machine changes this machine's settings and links, and each parked agent's files and worktree, and lists under by_hand what a person must still do, which doesn't change its exit code. "
        "undo takes back what the journal holds, the last step first. "
        "They exit 0 if all was done, and 1 if something was refused or left, which is then under left. Every action exits 2 if it could not finish; running it again goes on from there.",
    )
    parser.add_argument("action", choices=(PLAN, CHECK, REPO_FILES, EXPORT_CONFIG, MACHINE, UNDO))
    parser.add_argument(
        "names_file",
        help='JSON: {"names": [{"old", "new", "kind"}], "keep": {PATH PATTERN: WHY}, "decisions": [{"find", "new" or null to keep, "why", "path"}], '
        '"drive_folders": [{"id", "old", "new"}]}; '
        f'kind is one of {", ".join(KINDS)}; "-" reads it from stdin. A keep pattern for a Google Doc starts with doc:',
    )
    parser.add_argument("--plan_file", type=Path, help="plan and check: write the full plan here, as JSON; stdout has only the counts")
    parser.add_argument(
        "--docs_file",
        help='plan and check: JSON list of the Google Docs, each with name, folder, text and hrefs; without it, no doc is searched; "-" reads it from stdin',
    )
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="the checkout to search or change (default: this folder)")
    parser.add_argument(
        "--exports_later",
        action="store_true",
        help="apply_repo: the first of several pull requests. Files that an export writes move with their folders but keep their names and text, "
        "and a link stands at each old folder, so that old paths still work. Remove the links once the exports are in. Until then pytest must ignore them, and retired_files in docs-export.json must not get the old paths, because the export would delete the new files through the links",
    )
    parser.add_argument(
        "--journal",
        type=Path,
        help="all actions that change something, except apply_repo: the file that records each step, for undo. Each names file and each home folder needs a journal of its own. It holds old and new texts",
    )
    parser.add_argument(
        "--home",
        type=Path,
        help="all actions but apply_repo: a trial folder in place of the home folder; then no service is touched, whichever folder it is",
    )
    return parser


def _read_file(name: str) -> str:
    return sys.stdin.read() if name == "-" else Path(name).read_text(encoding="utf-8")


def _home(args: argparse.Namespace) -> Path:
    return (args.home or Path.home()).resolve()


def _plan_or_check(args: argparse.Namespace, job: Job) -> dict[str, Any]:
    docs = json.loads(_read_file(args.docs_file)) if args.docs_file else None
    if args.docs_file and not isinstance(docs, list):
        raise ValueError("--docs_file needs a JSON list of docs")
    plan = plan_everything(top_of_checkout(args.repo), _home(args), job, docs, open_pull_requests)
    args.plan_file.write_text(json.dumps(plan_fields(job, plan), indent=1, ensure_ascii=False), encoding="utf-8")
    left = undecided(plan)
    if args.action == PLAN:
        state = "needs_decisions" if left else "planned"
        reasons = [f"{len(left)} places need a decision; they are under undecided in {args.plan_file}"] if left else []
    else:
        still = [place for place in plan.places if not (place.decided or "").startswith("keep")]
        names = len(plan.moves) + len(plan.machine_moves)
        state = "names_left" if still or names else "not_all_searched" if plan.unread else "nothing_left"
        reasons = [f"{len(still)} places and {names} file names still hold an old name"] if state == "names_left" else []
        reasons += [f"An old name may still be in {what}" for what in plan.unread] if state == "not_all_searched" else []
    return {
        "output_state": state,
        "changed": False,
        "plan_file": str(args.plan_file),
        "counts": plan_counts(plan),
        "moves": len(plan.moves),
        "machine_moves": len(plan.machine_moves),
        "kept": dict(plan.kept),
        "pull_requests": [pull_request["number"] for pull_request in plan.pull_requests],
        "for_the_user": for_the_user(job, plan),
        "collisions": plan.collisions,
        "already_there": plan.already_there,
        "reasons": reasons,
        "warnings": [f"Not searched: {what}" for what in [*plan.not_searched, *plan.unread]],
    }


def _apply_repo(args: argparse.Namespace, job: Job) -> dict[str, Any]:
    matcher, plan, repo = NameMatcher(job.renames), Plan(), top_of_checkout(args.repo)
    plan_repo(repo, job, matcher, plan)
    not_emptied = folders_not_emptied(repo, plan) if args.exports_later else []
    later = leave_exports_for_later(repo, job, plan, matcher) if args.exports_later else LaterExports()
    if refusals := [*plan.collisions, *not_emptied, *workflows_in_the_way(repo, job, plan, matcher, later.names)]:
        return {"output_state": "refused", "changed": False, "left": [], "reasons": refusals, "warnings": []}
    files = change_repo(repo, job, plan, matcher, groups=(REPO,), later=later)
    new_paths = {move["old"]: move["new"] for move in plan.moves}
    open_places = [f"{new_paths.get(place.path, place.path)}, line {place.line}: {place.longer_name!r} needs a decision" for place in undecided(plan)]
    left = [*open_places, *names_that_stay(plan, exports_later=args.exports_later)]
    staged = [path for path in files if path.startswith(WORKFLOWS_STAGED)]
    return {
        "output_state": "partly_applied" if left else "applied",
        "changed": bool(files or plan.moves),
        "files_changed": len(files),
        "files_moved": len(plan.moves),
        "links": later.links,
        "left": left,
        "reasons": [f"{len(left)} places need a decision or a person; they are under left"] if left else [],
        "warnings": [
            f"{path} takes the place of the live workflow through pull_request_workflow_push, because no agent can push it; only nn-leader renames a workflow, so if its file name changed, ask nn-leader to delete the old file"
            for path in staged
        ],
    }


def _apply_machine(args: argparse.Namespace, job: Job, machine: machine_rename.Machine) -> dict[str, Any]:
    apply = machine_rename.rename_export_config if args.action == EXPORT_CONFIG else machine_rename.rename_machine
    before = len(machine.journal.steps)
    try:
        report = apply(machine, job)
    except machine_rename.RenameRefusedError as refusal:
        made = len(machine.journal.steps) - before
        state = "partly_applied" if made else "refused"
        return {
            "output_state": state,
            "changed": bool(made),
            "steps": made,
            "by_hand": machine.by_hand,
            "reasons": [str(refusal)],
            "warnings": machine.warnings,
        }
    return {"output_state": "applied", **report, "reasons": [], "warnings": machine.warnings}


def undo(machine: machine_rename.Machine, job: Job) -> dict[str, Any]:
    """Take back every step, the last one first."""
    steps, entries = machine.journal.to_undo(), machine.journal.entries
    try:
        machine_rename.refuse_wrong_undo(machine, job)
    except machine_rename.RenameRefusedError as refusal:
        return {"output_state": "refused", "changed": False, "reasons": [str(refusal)], "warnings": machine.warnings}
    left = []
    has_stopped = False
    for step in steps:
        if problem := machine_rename.undo_machine_step(machine, step, job):
            left.append(problem)
            if step["kind"] in (machine_rename.WORKTREE, machine_rename.MOVE):
                left.append(machine_rename.WAITS_FOR_MOVE)
                has_stopped = True
                break
    if not has_stopped and machine_rename.renamed_agents(machine, steps):
        machine.warnings += machine_rename.files_of_new_names(machine, job)
    return {
        "output_state": "partly_undone" if left else "undone",
        "changed": machine.journal.entries > entries,
        "steps": len(steps),
        "left": left,
        "reasons": [f"{len(left)} places were left as they are; they are under left. undo tries them again"] if left else [],
        "warnings": machine.warnings,
    }


def _check_arguments(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.action in (PLAN, CHECK) and not args.plan_file:
        parser.error(f"{args.action} needs --plan_file")
    if args.names_file == args.docs_file == "-":
        parser.error("only one of the names file and --docs_file can come from stdin")
    if args.action in (EXPORT_CONFIG, MACHINE, UNDO) and not args.journal:
        parser.error(f"{args.action} needs --journal")
    if args.exports_later and args.action != REPO_FILES:
        parser.error("--exports_later works only with apply_repo")


def _run(args: argparse.Namespace, job: Job) -> dict[str, Any]:
    if args.action in (PLAN, CHECK):
        return _plan_or_check(args, job)
    if args.action == REPO_FILES:
        return _apply_repo(args, job)
    if args.action == UNDO and not args.journal.exists():
        raise FileNotFoundError(f"there is no journal {args.journal}, so there is nothing to undo from it")
    machine = machine_rename.Machine(_home(args), Journal(args.journal), is_real=args.home is None)
    return undo(machine, job) if args.action == UNDO else _apply_machine(args, job, machine)


def _how_to_go_on(args: argparse.Namespace) -> list[str]:
    if args.action == REPO_FILES:
        return [
            "Some files may be changed already: git status shows them, and the same command goes on from there.",
            "If the rename moves the tool's own modules, run it from another checkout with --repo, or undo the changes with git first.",
        ]
    if not args.journal.exists():
        return []
    return [f"What was done until then is in {args.journal}. Once the cause is gone, the same command goes on from there; undo takes it back."]


def run_rename_or_move_everywhere_cli(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    _check_arguments(parser, args)
    job = None
    try:
        job = read_job(_read_file(args.names_file))
        output = _run(args, job)
    except Exception as error:  # noqa: BLE001
        may_have_changed = job is not None and not isinstance(error, DecisionsClashError) and args.action not in (PLAN, CHECK)
        reasons = [f"{type(error).__name__}: {error}", *(_how_to_go_on(args) if may_have_changed else [])]
        output = {"output_state": "error", "changed": None if may_have_changed else False, "reasons": reasons, "warnings": []}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"Run the tool instead: uv run python -m nn.tools.meta_tools.{TOOL_NAME} --help\n")
    sys.exit(2)
