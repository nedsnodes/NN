"""Plan a rename everywhere at once: code, docs, agents and this machine; or check that no old name is left.

It changes nothing. The plan groups every place by how it is changed, and lists apart what code alone can't decide.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.PIA.prose_info.plain_text_masters_export.plain_text_masters_export import PLAIN_TEXT_MASTERS
from nn.tools.meta_tools.rename_or_move_everywhere.name_matching import AGENT, GITHUB_APP, KINDS, Hit, NameMatcher, Rename, with_new_names

TOOL_NAME = "rename_or_move_everywhere"
EXIT_CODES = {"planned": 0, "needs_decisions": 1, "nothing_left": 0, "names_left": 1}
MANIFEST = "docs_export_manifest.json"

REPO = "repo"  # edited in Git
EXPORTED = "exported"  # written by an export: its Google Doc is changed, then exported
AGENTS_MD = "AGENTS.md"  # like exported, but the user must say yes
DOC = "doc"  # the text of a Google Doc
DOC_LINK = "doc_link"  # a link's address in a Google Doc
DOC_TITLE = "doc_title"
DOC_FOLDER = "doc_folder"
MACHINE = "machine"
MACHINE_EXPORTED = "machine_exported"  # an agent's instructions, written from their Google Doc
DECIDED_ELSEWHERE = (EXPORTED, AGENTS_MD, MACHINE_EXPORTED)  # the Google Doc's own places are decided, not their copies

# Where a name can stand on ned-box outside Git and the docs. A folder is searched without the folders below it.
MACHINE_PLACES = (
    ".config/nn-agents",
    ".config/nedsnodes",
    ".config/nedsnodes/github-apps",
    ".config/systemd/user",
    ".local/bin",
    ".claude/CLAUDE.md",
    ".claude/settings.json",
    ".local/state/nn-agents",
    ".local/state/NN_logs",
    ".local/state/NN_logs/agent_systems",
    ".local/state/NN_logs/tools",
    "NN-worktrees",
)
MACHINE_WORKTREE_FILES = ".claude/settings.local.json"
# Copies, logs and records: they say what was, so they keep the old names.
MACHINE_HISTORY = ("*.before*", "*.bak*", "*.previous", "*_previous_dialog.md", "*.log", "*.jsonl", "*_standing_text.md", "agent_renames.txt", "*.pem")
MACHINE_FILE_MAX_BYTES = 2_000_000


@dataclass(frozen=True)
class Decision:
    """What to do with an unsure hit: the new text of the piece, or None to keep it."""

    find: str
    new: str | None
    why: str = ""
    path: str = "*"


@dataclass(frozen=True)
class Job:
    renames: tuple[Rename, ...]
    keep: dict[str, str]  # path pattern -> why its old names stay
    decisions: tuple[Decision, ...]


@dataclass
class Place:
    group: str
    path: str
    line: int
    old: str
    new: str
    unsure: str | None
    longer_name: str
    context: str
    decided: str | None = None  # "keep: WHY" or "change"

    def fields(self) -> dict[str, Any]:
        return {key: value for key, value in vars(self).items() if value is not None}


@dataclass
class Plan:
    places: list[Place] = field(default_factory=list)
    moves: list[dict[str, str]] = field(default_factory=list)
    machine_moves: list[dict[str, str]] = field(default_factory=list)
    kept: Counter[str] = field(default_factory=Counter)
    pull_requests: list[dict[str, Any]] = field(default_factory=list)
    collisions: list[str] = field(default_factory=list)
    not_searched: list[str] = field(default_factory=list)


def read_job(text: str) -> Job:
    data = json.loads(text)
    unknown = set(data) - {"names", "keep", "decisions"}
    if unknown or not data.get("names"):
        raise ValueError(f"the names file needs a list called names, and may have keep and decisions; it has also {sorted(unknown)}")
    renames = tuple(Rename(**item) for item in data["names"])
    for rename in renames:
        if rename.kind not in KINDS or not rename.old or not rename.new:
            raise ValueError(f"{rename}: old and new can't be empty, and kind is one of {', '.join(KINDS)}")
    return Job(renames, data.get("keep") or {}, tuple(Decision(**item) for item in data.get("decisions") or []))


def _line_of(text: str, at: int) -> tuple[int, str]:
    start = text.rfind("\n", 0, at) + 1
    end = text.find("\n", at)
    line = text[start : end if end >= 0 else len(text)]
    offset = at - start
    return text.count("\n", 0, at) + 1, line[max(0, offset - 160) : offset + 160].strip()


def _decide(path: str, text: str, hit: Hit, decisions: Sequence[Decision]) -> tuple[str, str | None]:
    """The new text of this hit, and what was decided. A decision's find holds the hit; its new text must differ only there."""
    for decision in decisions:
        if not fnmatch(path, decision.path):
            continue
        at = text.find(decision.find, max(0, hit.start - len(decision.find)))
        while 0 <= at <= hit.start:
            if hit.end <= at + len(decision.find):
                return (hit.text, f"keep: {decision.why}") if decision.new is None else (decision.new, "change")
            at = text.find(decision.find, at + 1)
    return hit.new, None


def places_in(group: str, path: str, text: str, matcher: NameMatcher, decisions: Sequence[Decision], *, is_code: bool = False) -> list[Place]:
    found = []
    for hit in matcher.hits(text, is_code=is_code):
        line, context = _line_of(text, hit.start)
        new, decided = _decide(path, text, hit, decisions) if hit.unsure else (hit.new, None)
        found.append(Place(group, path, line, hit.text, new, hit.unsure, hit.longer_name, context, decided))
    return found


def _new_path(path: str, matcher: NameMatcher) -> str:
    return with_new_names(path, [hit for hit in matcher.hits(path, is_code=True) if not hit.unsure])


def _new_machine_name(name: str, matcher: NameMatcher, decisions: Sequence[Decision]) -> str:
    """The new name of a file or folder on this machine. An agent's files start with its name: pia_manager_sessions.jsonl."""
    for decision in decisions:
        if decision.new is not None and fnmatch(name, decision.path):
            name = name.replace(decision.find, decision.new)
    hits = matcher.hits(name, is_code=True)
    return with_new_names(name, [hit for hit in hits if not hit.unsure or (hit.start == 0 and hit.is_agent)])


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None


def _git(repo: Path, *arguments: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *arguments], capture_output=True, text=True, check=True).stdout


def repo_group(path: str, exported: set[str]) -> str:
    return AGENTS_MD if path == AGENTS_MD else EXPORTED if path in exported else REPO


def plan_repo(repo: Path, job: Job, matcher: NameMatcher, plan: Plan) -> None:
    files = _git(repo, "ls-files", "-z").split("\0")[:-1]
    manifest = next((path for path in files if path.endswith(f"/{MANIFEST}")), None)
    exported = {*PLAIN_TEXT_MASTERS.values(), *(json.loads((repo / manifest).read_text())["files"] if manifest else {})}
    names = set(files)
    for path in files:
        new_path = _new_path(path, matcher)
        why_kept = next((why for pattern, why in job.keep.items() if fnmatch(path, pattern)), None)
        if new_path != path and not why_kept:
            plan.moves.append({"old": path, "new": new_path})
            if new_path in names:
                plan.collisions.append(f"{path} would become {new_path}, which exists")
        full = repo / path
        text = None if full.is_symlink() else _read_text(full)
        if text is None:
            continue
        found = places_in(repo_group(path, exported), path, text, matcher, job.decisions, is_code=not path.endswith(".md"))
        if why_kept or path == manifest:
            plan.kept[why_kept or "the export writes its manifest anew"] += len(found)
        else:
            plan.places += found
    for new in sorted({rename.new for rename in job.renames}):
        used = subprocess.run(["git", "-C", str(repo), "grep", "-lwiF", "-e", new], capture_output=True, text=True, check=False).stdout.split()
        if used:
            plan.collisions.append(f"{new} already stands in {', '.join(used[:5])}")


def plan_docs(docs: Iterable[dict[str, Any]], job: Job, matcher: NameMatcher, plan: Plan) -> None:
    """docs: each with name, folder, and text and hrefs, or the error that kept them from being read."""
    folders = set()
    for doc in docs:
        title, folder = doc["name"], doc["folder"]
        folders |= {"/".join(folder.split("/")[: n + 1]) for n in range(folder.count("/") + 1)}
        plan.places += places_in(DOC_TITLE, title, title, matcher, job.decisions, is_code=True)
        if "error" in doc:
            plan.not_searched.append(f"the text of the doc {title}: {doc['error']}")
            continue
        why_kept = next((why for pattern, why in job.keep.items() if fnmatch(f"doc:{title}", pattern)), None)
        found = places_in(DOC, title, doc["text"], matcher, job.decisions)
        for address in doc["hrefs"]:
            found += places_in(DOC_LINK, title, address, matcher, job.decisions, is_code=True)
        if why_kept:
            plan.kept[why_kept] += len(found)
        else:
            plan.places += found
    for folder in sorted(folders):
        if _new_path(folder.rsplit("/", 1)[-1], matcher) != folder.rsplit("/", 1)[-1]:
            plan.places.append(Place(DOC_FOLDER, folder, 1, folder, _new_path(folder, matcher), None, folder, ""))


def plan_machine(home: Path, job: Job, matcher: NameMatcher, plan: Plan) -> None:
    files = []
    for place in MACHINE_PLACES:
        path = home / place
        if path.is_dir():
            files += sorted(path.iterdir())
        elif path.exists():
            files.append(path)
    files += sorted((home / "NN-worktrees").glob(f"*/{MACHINE_WORKTREE_FILES}"))
    for path in files:
        shown = f"~/{path.relative_to(home)}"
        if any(fnmatch(path.name, pattern) for pattern in MACHINE_HISTORY) and not matcher.hits(path.name):
            continue
        new_name = _new_machine_name(path.name, matcher, job.decisions)
        if new_name != path.name:
            plan.machine_moves.append({"old": shown, "new": f"{shown.rsplit('/', 1)[0]}/{new_name}"})
        if path.is_symlink():
            plan.places += places_in(MACHINE, f"{shown} (link)", str(path.readlink()), matcher, job.decisions, is_code=True)
            continue
        if any(fnmatch(path.name, pattern) for pattern in MACHINE_HISTORY) or not path.is_file():
            continue
        if path.stat().st_size > MACHINE_FILE_MAX_BYTES:
            plan.not_searched.append(f"{shown}: larger than {MACHINE_FILE_MAX_BYTES} bytes")
            continue
        text = _read_text(path)
        if text is not None:
            group = MACHINE_EXPORTED if path.name.endswith("__instructions.md") else MACHINE
            plan.places += places_in(group, shown, text, matcher, job.decisions, is_code=not shown.endswith(".md"))


def open_pull_requests(repo: Path) -> list[dict[str, Any]]:
    """Each open pull request, with the files it changes."""
    command = ["gh", "pr", "list", "--state", "open", "--limit", "200", "--json", "number,title,headRefName,files"]
    done = subprocess.run(command, cwd=repo, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"gh pr list failed: {' '.join(done.stderr.split())[-300:]}")
    return json.loads(done.stdout)


def plan_pull_requests(pull_requests: Iterable[dict[str, Any]], plan: Plan) -> None:
    """The open pull requests that change a file the rename also changes or moves."""
    touched = {move["old"] for move in plan.moves} | {place.path for place in plan.places if place.group in (REPO, EXPORTED, AGENTS_MD)}
    for pull_request in pull_requests:
        shared = sorted(touched & {file["path"] for file in pull_request["files"]})
        if shared:
            plan.pull_requests.append(
                {"number": pull_request["number"], "title": pull_request["title"], "branch": pull_request["headRefName"], "files": shared}
            )


def for_the_user(job: Job, plan: Plan) -> list[str]:
    asks = [f"Rename the GitHub App {rename.old} to {rename.new} on GitHub" for rename in job.renames if rename.kind == GITHUB_APP]
    lines = sorted({place.line for place in plan.places if place.group == AGENTS_MD})
    if lines:
        asks.append(f"Say yes to the new text of AGENTS.md, line {', '.join(map(str, lines))}")
    return asks


def undecided(plan: Plan) -> list[Place]:
    return [place for place in plan.places if place.unsure and place.decided is None and place.group not in DECIDED_ELSEWHERE]


def change_repo(repo: Path, job: Job, plan: Plan, matcher: NameMatcher, *, groups: Sequence[str]) -> int:
    """Change the files of these groups and move the renamed ones with git mv; return how many files changed. Undo it with git."""
    paths = {place.path for place in plan.places if place.group in groups}
    for path in sorted(paths):
        full = repo / path
        text = full.read_text(encoding="utf-8")
        for decision in job.decisions:
            if decision.new is not None and fnmatch(path, decision.path):
                text = text.replace(decision.find, decision.new)
        sure = [hit for hit in matcher.hits(text, is_code=not path.endswith(".md")) if not hit.unsure]
        full.write_text(with_new_names(text, sure), encoding="utf-8")
    for move in plan.moves:
        (repo / move["new"]).parent.mkdir(parents=True, exist_ok=True)
        _git(repo, "mv", move["old"], move["new"])
    return len(paths)


def plan_everything(repo: Path, home: Path, job: Job, docs: list[dict[str, Any]] | None, pull_requests: Callable[[Path], list[dict[str, Any]]]) -> Plan:
    matcher = NameMatcher(job.renames)
    plan = Plan()
    with ThreadPoolExecutor(1) as pool:
        waiting = pool.submit(pull_requests, repo)
        plan_repo(repo, job, matcher, plan)
        plan_machine(home, job, matcher, plan)
        if docs is None:
            plan.not_searched.append("the Google Docs: no --docs_file was given")
        else:
            plan_docs(docs, job, matcher, plan)
        plan_pull_requests(waiting.result(), plan)
    return plan


def plan_fields(job: Job, plan: Plan) -> dict[str, Any]:
    return {
        "names": [vars(rename) for rename in job.renames],
        "agents": [vars(rename) for rename in job.renames if rename.kind == AGENT],
        "for_the_user": for_the_user(job, plan),
        "moves": plan.moves,
        "machine_moves": plan.machine_moves,
        "pull_requests": plan.pull_requests,
        "collisions": plan.collisions,
        "kept": dict(plan.kept),
        "not_searched": plan.not_searched,
        "undecided": [place.fields() for place in undecided(plan)],
        "places": [place.fields() for place in plan.places],
    }


def _counts(plan: Plan) -> dict[str, dict[str, int]]:
    return {
        group: {"places": len(places), "in": len({place.path for place in places}), "undecided": sum(1 for place in undecided(plan) if place.group == group)}
        for group in (REPO, EXPORTED, AGENTS_MD, DOC, DOC_LINK, DOC_TITLE, DOC_FOLDER, MACHINE, MACHINE_EXPORTED)
        if (places := [place for place in plan.places if place.group == group])
    }


def _parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=TOOL_NAME,
        description="Plan a rename of names in code, docs, agents and this machine, or check that no old name is left. Changes nothing. "
        "plan: exit 0 if every place is decided, 1 if some need a decision. check: exit 0 if no old name is left, 1 if some are. Both: 2 if it could not tell.",
    )
    parser.add_argument("action", choices=("plan", "check"))
    parser.add_argument(
        "names_file",
        help='JSON: {"names": [{"old", "new", "kind"}], "keep": {PATH PATTERN: WHY}, "decisions": [{"find", "new" or null to keep, "why", "path"}]}; '
        f'kind is one of {", ".join(KINDS)}; "-" reads it from stdin. A keep pattern for a Google Doc starts with doc:',
    )
    parser.add_argument("--plan_file", type=Path, required=True, help="write the full plan here, as JSON; stdout has only the counts")
    parser.add_argument("--docs_file", type=Path, help="JSON list of the Google Docs, each with name, folder, text and hrefs; without it, no doc is searched")
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="the checkout to search (default: this folder)")
    return parser


def run_rename_or_move_everywhere_cli(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        job = read_job(sys.stdin.read() if args.names_file == "-" else Path(args.names_file).read_text(encoding="utf-8"))
        docs = json.loads(args.docs_file.read_text(encoding="utf-8")) if args.docs_file else None
        plan = plan_everything(args.repo.resolve(), Path.home(), job, docs, open_pull_requests)
        args.plan_file.write_text(json.dumps(plan_fields(job, plan), indent=1, ensure_ascii=False), encoding="utf-8")
        left = undecided(plan)
        if args.action == "plan":
            state = "needs_decisions" if left else "planned"
            reasons = [f"{len(left)} places need a decision; they are under undecided in {args.plan_file}"] if left else []
        else:
            still = [place for place in plan.places if not (place.decided or "").startswith("keep")]
            state = "names_left" if still or plan.moves or plan.machine_moves else "nothing_left"
            reasons = (
                [f"{len(still)} places and {len(plan.moves) + len(plan.machine_moves)} file names still hold an old name"] if state == "names_left" else []
            )
        output = {
            "output_state": state,
            "changed": False,
            "plan_file": str(args.plan_file),
            "counts": _counts(plan),
            "moves": len(plan.moves),
            "machine_moves": len(plan.machine_moves),
            "kept": dict(plan.kept),
            "pull_requests": [pull_request["number"] for pull_request in plan.pull_requests],
            "for_the_user": for_the_user(job, plan),
            "collisions": plan.collisions,
            "reasons": reasons,
            "warnings": [f"Not searched: {what}" for what in plan.not_searched],
        }
    except Exception as error:  # noqa: BLE001
        output = {"output_state": "error", "changed": False, "reasons": [f"{type(error).__name__}: {error}"], "warnings": []}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"Run the tool instead: uv run python -m nn.tools.meta_tools.{TOOL_NAME} --help\n")
    sys.exit(2)
