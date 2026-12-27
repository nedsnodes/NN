"""The command line of rename_or_move_everywhere."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from itertools import groupby
from pathlib import Path
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.tools.meta_tools.rename_or_move_everywhere import docs_rename, machine_rename
from nn.tools.meta_tools.rename_or_move_everywhere.journal import Journal
from nn.tools.meta_tools.rename_or_move_everywhere.name_matching import KINDS, NameMatcher
from nn.tools.meta_tools.rename_or_move_everywhere.rename_or_move_everywhere import (
    AGENTS_MD,
    REPO,
    TOOL_NAME,
    WORKFLOWS_STAGED,
    Job,
    LaterExports,
    Plan,
    change_repo,
    folders_not_emptied,
    for_the_user,
    leave_exports_for_later,
    open_pull_requests,
    plan_counts,
    plan_everything,
    plan_fields,
    plan_repo,
    read_job,
    undecided,
    warn_of_chains,
    workflows_in_the_way,
)

EXIT_CODES = {
    "planned": 0,
    "needs_decisions": 1,
    "nothing_left": 0,
    "names_left": 1,
    "applied": 0,
    "would_apply": 0,
    "partly_applied": 1,
    "refused": 1,
    "undone": 0,
    "partly_undone": 1,
}
PLAN, CHECK = "plan", "check"
TITLES, TEXT, REPO_FILES, EXPORT_CONFIG, MACHINE = "apply_titles", "apply_text", "apply_repo", "apply_export_config", "apply_machine"
UNDO = "undo"


def _parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=TOOL_NAME,
        description="Rename names everywhere: in code, docs, agents and this machine. "
        "plan and check change nothing: plan exits 0 if every place is decided and 1 if some need a decision, check exits 0 if no old name is left and 1 if some are. "
        "The other actions each change one part. apply_titles renames docs and Drive folders; apply_text changes the text of docs, with the words of links; "
        "apply_repo changes and moves the files of the checkout that no export writes, and puts a changed GitHub workflow in .github/workflows-staged/ (undo it with git); apply_export_config changes docs-export.json; "
        "apply_machine changes this machine's settings and links, and each parked agent's files and worktree. "
        "undo takes back what the journal holds, the last step first. "
        "They exit 0 if all was done, and 1 if something was refused or left, which is then under left. Every action exits 2 if it could not finish; running it again goes on from there.",
    )
    parser.add_argument("action", choices=(PLAN, CHECK, TITLES, TEXT, REPO_FILES, EXPORT_CONFIG, MACHINE, UNDO))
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
        "and a link stands at each old folder, so that old paths still work. Remove the links once the exports are in; pytest must ignore them",
    )
    parser.add_argument(
        "--journal",
        type=Path,
        help="all actions that change something, except apply_repo: the file that records each step, for undo. It holds old and new texts",
    )
    parser.add_argument(
        "--docs",
        help="apply_titles and apply_text: the IDs of the docs and Drive folders that may be changed, with commas between them, or all, which leaves out the doc of AGENTS.md",
    )
    parser.add_argument("--account", default="claude", help="the account nn-gdocs uses (default: claude)")
    parser.add_argument("--folder", help="apply_titles: the ID of the NN folder")
    parser.add_argument(
        "--suggest_docs",
        choices=("suggest", "edit"),
        default="suggest",
        help="apply_text: how to change the text of a #suggest doc: as suggestions (default) or directly, which the user must have approved",
    )
    parser.add_argument(
        "--what",
        choices=(docs_rename.ALL, docs_rename.NAMES, docs_rename.SENTENCES),
        default=docs_rename.ALL,
        help="apply_text: only the names, only the sentences whose wording is under decisions, or all (default)",
    )
    parser.add_argument(
        "--home",
        type=Path,
        help="all actions but apply_repo: a trial folder in place of the home folder; then no service is touched, whichever folder it is",
    )
    parser.add_argument("--dry-run", action="store_true", help="apply_titles and apply_text: list the changes and write nothing")
    return parser


def _read_file(name: str) -> str:
    return sys.stdin.read() if name == "-" else Path(name).read_text(encoding="utf-8")


def _home(args: argparse.Namespace) -> Path:
    return (args.home or Path.home()).resolve()


def _plan_or_check(args: argparse.Namespace, job: Job) -> dict[str, Any]:
    docs = json.loads(_read_file(args.docs_file)) if args.docs_file else None
    plan = plan_everything(args.repo.resolve(), _home(args), job, docs, open_pull_requests)
    args.plan_file.write_text(json.dumps(plan_fields(job, plan), indent=1, ensure_ascii=False), encoding="utf-8")
    left = undecided(plan)
    if args.action == PLAN:
        state = "needs_decisions" if left else "planned"
        reasons = [f"{len(left)} places need a decision; they are under undecided in {args.plan_file}"] if left else []
    else:
        still = [place for place in plan.places if not (place.decided or "").startswith("keep")]
        names = len(plan.moves) + len(plan.machine_moves)
        state = "names_left" if still or names else "nothing_left"
        reasons = [f"{len(still)} places and {names} file names still hold an old name"] if state == "names_left" else []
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
        "warnings": [f"Not searched: {what}" for what in plan.not_searched],
    }


def _docs_only_if_named(home: Path) -> frozenset[str]:
    """The ID of the doc that is exported to AGENTS.md."""
    config = json.loads((home / machine_rename.EXPORT_CONFIG.removeprefix("~/")).read_text(encoding="utf-8"))
    ids = frozenset(document_id for document_id, path in config["doc_export_map"].items() if path == AGENTS_MD)
    if not ids:
        raise ValueError(f"{machine_rename.EXPORT_CONFIG} maps no doc to {AGENTS_MD}, so the doc that --docs all must leave out isn't known")
    return ids


def _apply_docs(args: argparse.Namespace, job: Job, journal: Journal) -> dict[str, Any]:
    only = None if args.docs == "all" else frozenset(document_id.strip() for document_id in args.docs.split(","))
    scope = docs_rename.DocsScope(
        args.folder or "", only, "edit" if args.suggest_docs == "edit" else "auto", args.what, _docs_only_if_named(_home(args)) if only is None else frozenset()
    )
    docs = docs_rename.Docs(args.account, journal)
    apply = docs_rename.rename_titles if args.action == TITLES else docs_rename.rename_text
    report = apply(docs, job, scope, dry_run=args.dry_run)
    unknown = sorted((only or frozenset()) - set(report.pop("seen")))
    warnings = []
    if args.action == TITLES:
        report["left"] += [f"--docs: {document_id} is no file in the NN folder and not under drive_folders" for document_id in unknown]
    else:
        warnings = [f"--docs: {document_id} holds no old or new name, or isn't an NN doc" for document_id in unknown]
    return {
        "warnings": warnings,
        "output_state": "partly_applied" if report["left"] else "would_apply" if args.dry_run else "applied",
        "dry_run": args.dry_run,
        **report,
        "reasons": [f"{len(report['left'])} places were left or need a look; they are under left"] if report["left"] else [],
    }


def _apply_repo(args: argparse.Namespace, job: Job) -> dict[str, Any]:
    matcher, plan, repo = NameMatcher(job.renames), Plan(), args.repo.resolve()
    plan_repo(repo, job, matcher, plan)
    not_emptied = folders_not_emptied(repo, plan) if args.exports_later else []
    later = leave_exports_for_later(repo, job, plan, matcher) if args.exports_later else LaterExports()
    if refusals := [*plan.collisions, *not_emptied, *workflows_in_the_way(repo, job, plan, matcher)]:
        return {"output_state": "refused", "changed": False, "reasons": refusals}
    files = change_repo(repo, job, plan, matcher, groups=(REPO,), later=later)
    left = [f"{place.path}, line {place.line}: {place.longer_name!r} needs a decision" for place in undecided(plan)]
    staged = [path for path in files if path.startswith(WORKFLOWS_STAGED)]
    return {
        "output_state": "partly_applied" if left else "applied",
        "changed": bool(files or plan.moves),
        "files_changed": len(files),
        "files_moved": len(plan.moves),
        "links": later.links,
        "left": left,
        "reasons": [f"{len(left)} places need a decision; they are under left"] if left else [],
        "warnings": [
            f"{path} takes the place of the live workflow through pull_request_workflow_push, because no agent can push it; if its file name changed, ask nn-leader to delete the old one"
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
        return {"output_state": state, "changed": bool(made), "steps": made, "reasons": [str(refusal)], "warnings": machine.warnings}
    return {"output_state": "applied", **report, "reasons": [], "warnings": machine.warnings}


def undo(journal: Journal, docs: docs_rename.Docs, machine: machine_rename.Machine, job: Job) -> dict[str, Any]:
    """Take back every step, the last one first; steps of the same kind on docs go together."""
    left = []
    steps = journal.to_undo()
    has_agents = any(step["kind"] == machine_rename.WORKTREE or step.get("path", "").endswith("nn-agents.json") for step in steps)
    if has_agents:
        try:
            machine_rename.refuse_undo_unless_parked(machine, job)
        except machine_rename.RenameRefusedError as refusal:
            return {"output_state": "refused", "changed": False, "reasons": [str(refusal)]}
    entries = journal.entries
    for is_text, group in groupby(steps, key=lambda step: step["kind"] == docs_rename.DOC_TEXT):
        if is_text:
            left += docs_rename.undo_doc_steps(docs, list(group))
            continue
        for step in group:
            if step["kind"] == docs_rename.TITLE:
                left += docs_rename.undo_title(docs, step)
            elif problem := machine_rename.undo_machine_step(machine, step, job):
                left.append(problem)
    if any(step["kind"] not in (docs_rename.DOC_TEXT, docs_rename.TITLE) for step in steps):
        machine_rename.after_undo(machine)
    if has_agents:
        left += machine_rename.files_of_new_names(machine, job)
    return {
        "output_state": "partly_undone" if left else "undone",
        "changed": journal.entries > entries,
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
    if args.action in (TITLES, TEXT, EXPORT_CONFIG, MACHINE, UNDO) and not args.journal:
        parser.error(f"{args.action} needs --journal")
    if args.action in (TITLES, TEXT) and not args.docs:
        parser.error(f"{args.action} needs --docs: the IDs that may be changed, or all")
    if args.action == TITLES and not args.folder:
        parser.error("apply_titles needs --folder, the ID of the NN folder")
    if args.exports_later and args.action != REPO_FILES:
        parser.error("--exports_later works only with apply_repo")
    if args.dry_run and args.action not in (TITLES, TEXT):
        parser.error("--dry-run works only with apply_titles and apply_text; plan shows the rest")


def _run(args: argparse.Namespace) -> dict[str, Any]:
    job = read_job(_read_file(args.names_file))
    output = _run_job(args, job)
    return {**output, "warnings": [*warn_of_chains(job), *output.get("warnings", [])]}


def _run_job(args: argparse.Namespace, job: Job) -> dict[str, Any]:
    if args.action in (PLAN, CHECK):
        return _plan_or_check(args, job)
    if args.action == REPO_FILES:
        return _apply_repo(args, job)
    journal = Journal(args.journal)
    machine = machine_rename.Machine(_home(args), journal, is_real=args.home is None)
    if args.action == UNDO:
        return undo(journal, docs_rename.Docs(args.account, journal), machine, job)
    return _apply_docs(args, job, journal) if args.action in (TITLES, TEXT) else _apply_machine(args, job, machine)


def _how_to_go_on(args: argparse.Namespace) -> list[str]:
    if args.action in (PLAN, CHECK) or args.dry_run:
        return []
    if args.action == REPO_FILES:
        return ["Some files may be changed already: git status shows them, and the same command goes on from there."]
    return [f"What was done until then is in {args.journal}. Once the cause is gone, the same command goes on from there; undo takes it back."]


def run_rename_or_move_everywhere_cli(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    _check_arguments(parser, args)
    try:
        output = _run(args)
    except Exception as error:  # noqa: BLE001
        changed = False if args.action in (PLAN, CHECK) or args.dry_run else None
        output = {"output_state": "error", "changed": changed, "reasons": [f"{type(error).__name__}: {error}", *_how_to_go_on(args)], "warnings": []}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"Run the tool instead: uv run python -m nn.tools.meta_tools.{TOOL_NAME} --help\n")
    sys.exit(2)
