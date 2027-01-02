"""Plan a rename everywhere at once: code, docs, agents and this machine; or check that no old name is left.

Planning changes nothing. The plan groups every place by how it is changed, and lists apart what code alone can't decide.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from fnmatch import fnmatch
from itertools import pairwise, zip_longest
from pathlib import Path
from typing import Any

from nn.common.nn_agents_config__common import nn_agents_config_path, read_nn_agents_config
from nn.design_to_main.git_and_github.git_hooks_install.git_hook_check import TOKEN_ANYWHERE
from nn.pinfo.docs_system.plain_text_masters_export.plain_text_masters_export import PLAIN_TEXT_MASTERS
from nn.tools.meta_tools.rename_or_move_everywhere.name_matching import AGENT, GITHUB_APP, KINDS, WORD, CheckoutFiles, Hit, NameMatcher, Rename, stands_in_new

TOOL_NAME = "rename_or_move_everywhere"
MANIFEST = "docs_export_manifest.json"

REPO = "repo"  # edited in Git
REPO_NAME = "repo_name"  # the path of a file in the checkout that needs a decision or that no move changes; the others are under moves
REPO_LINK = "repo_link"  # where a link in the checkout leads
EXPORTED = "exported"  # written by an export: its Google Doc is changed, then exported
AGENTS_MD = "AGENTS.md"  # like exported, but agents only suggest changes in its doc
DOC = "doc"  # the text of a Google Doc
DOC_LINK = "doc_link"  # a link's address in a Google Doc
DOC_TITLE = "doc_title"
DOC_FOLDER = "doc_folder"
MACHINE = "machine"
MACHINE_NAME = "machine_name"  # a file's or folder's name on this machine that needs or has a decision
MACHINE_EXPORTED = "machine_exported"  # instructions, written from their Google Doc
_TITLES_OF_MASTERS = {
    **{path: title for title, path in PLAIN_TEXT_MASTERS.items()},
    "~/.claude/CLAUDE.md": "ned_box_claude__instructions",
    "~/.codex/AGENTS.md": "codex__instructions",
}
_TOKEN = re.compile(TOKEN_ANYWHERE.pattern.decode(), re.ASCII)
IS_DONE = "it has its new wording"
DECIDED_ELSEWHERE = (EXPORTED, AGENTS_MD, MACHINE_EXPORTED)  # the Google Doc's own places are decided, not their copies

# Where a name can stand on ned-box outside Git and the docs. A folder is searched without the folders below it.
MACHINE_PLACES = (
    ".config/nn-agents",
    ".config/nedsnodes",
    ".config/nedsnodes/github-apps",
    ".config/systemd/user",
    ".local/bin",
    ".claude/CLAUDE.md",
    ".codex/AGENTS.md",
    ".claude/settings.json",
    ".local/state/nn-agents",
    ".local/state/NN_logs",
    ".local/state/NN_logs/agent_systems",
    ".local/state/NN_logs/tools",
    "NN-worktrees",
)
MACHINE_INSTRUCTIONS = ("~/.claude/CLAUDE.md", "~/.codex/AGENTS.md", "*__instructions.md")  # each a copy of a Google Doc
SECRETS_FOLDER = "~/.config/nedsnodes/"  # only docs-export.json is read there: the rest holds tokens and keys, whose files a person renames
WORKFLOWS, WORKFLOWS_STAGED = ".github/workflows/", ".github/workflows-staged/"  # no agent can push the first; pull_request_workflow_push moves files there
MACHINE_WORKTREE_FILES = ".claude/settings.local.json"
# Copies, logs and records: they say what was, so they keep the old names.
MACHINE_HISTORY = (
    "*.before*",
    "*.bak*",
    "*.previous",
    "*.log",
    "*.jsonl",
    "agent_renames.txt",
    "named_agent_wake_daemon_state.json",
    "*.pem",
)
MACHINE_FILE_MAX_BYTES = 2_000_000
RETIRED_FILES = re.compile(r'"retired_files"\s*:\s*\[[^\]]*\]')  # in docs-export.json: paths that the export deletes, so they stay old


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
    drive_folders: tuple[dict[str, str], ...] = ()  # each with id, old and new
    files: CheckoutFiles = field(default_factory=CheckoutFiles)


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
    collisions: list[str] = field(default_factory=list)  # files that a move would overwrite
    already_there: list[str] = field(default_factory=list)  # where a new name stands before the rename
    not_searched: list[str] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)  # what should have been searched and couldn't be, so an old name may still be there


def read_job(text: str) -> Job:
    data = json.loads(text)
    unknown = set(data) - {"names", "keep", "decisions", "drive_folders"}
    if unknown or not data.get("names"):
        raise ValueError(f"the names file needs a list called names, and may have keep, decisions and drive_folders; it has also {sorted(unknown)}")
    renames = tuple(Rename(**item) for item in data["names"])
    for rename in renames:
        if rename.kind not in KINDS or not rename.old or not rename.new:
            raise ValueError(f"{rename}: old and new can't be empty, and kind is one of {', '.join(KINDS)}")
    olds = {rename.old for rename in renames}
    if both := sorted({rename.new for rename in renames} & olds):
        raise ValueError(f"{both[0]} is both an old name and a new one, so a second run would rename it again; use two names files, one after the other")
    if without_reason := [pattern for pattern, why in (data.get("keep") or {}).items() if not why]:
        raise ValueError(f"keep needs a reason for {without_reason[0]}")
    times = Counter((rename.old, rename.kind == WORD) for rename in renames)
    if twice := [old for (old, _), count in times.items() if count > 1]:
        raise ValueError(f"{twice[0]} is listed twice; the same old name can stand once as {WORD} and once as another kind")
    agents = Counter(rename.new for rename in renames if rename.kind == AGENT)
    if twice := [name for name, count in agents.items() if count > 1]:
        raise ValueError(f"two agents can't both become {twice[0]}")
    matcher = NameMatcher(renames)
    for rename in renames:
        if again := next((hit for hit in matcher.hits(rename.new, is_code=True) if not hit.unsure), None):
            raise ValueError(f"{rename.new} holds the old name {again.text}, so a second run would rename it again; use two names files, one after the other")
    given = [Decision(**item) for item in data.get("decisions") or []]
    decisions = []
    for decision in given:
        new_path = _new_name(decision.path, matcher, given)
        decisions += [decision, replace(decision, path=new_path)] if new_path != decision.path else [decision]  # its file may have moved already
    return Job(renames, data.get("keep") or {}, tuple(decisions), tuple(data.get("drive_folders") or ()))


class DecisionsClashError(ValueError):
    """The names file has decisions that can't be carried out. Every action finds this before its first write."""


def _line_of(text: str, at: int) -> tuple[int, str]:
    start = text.rfind("\n", 0, at) + 1
    end = text.find("\n", at)
    line = text[start : end if end >= 0 else len(text)]
    offset = at - start
    return text.count("\n", 0, at) + 1, line[max(0, offset - 160) : offset + 160].strip()


def without_tokens(text: str) -> str:
    """The text, as long as before, with * for each secret of a known shape. Use it before cutting a text to show it: half a token isn't recognized."""
    return _TOKEN.sub(lambda token: "*" * len(token[0]), text)


def hits_to_change(path: str, text: str, matcher: NameMatcher, decisions: Sequence[Decision], *, is_code: bool) -> list[Hit]:
    hits = matcher.hits(text, is_code=is_code)
    retired = RETIRED_FILES.search(text) if path.endswith("docs-export.json") else None
    leave = [retired.span()] if retired else []
    leave += [span for span in matcher.files.kept_path_spans(path, text) if not _is_reworded(path, text, span, decisions)]
    leave += [token.span() for token in _TOKEN.finditer(text)]  # a changed token doesn't work, and a hit in one would be shown
    hits = [hit for hit in hits if not any(start < hit.end and hit.start < end for start, end in leave)]
    return [replace(hit, longer_name=without_tokens(hit.longer_name)) for hit in hits]


def _is_reworded(path: str, text: str, span: tuple[int, int], decisions: Sequence[Decision]) -> bool:
    """Whether a decision gives this whole piece of text a new wording."""
    finds = [decision.find for decision in decisions if decision.new is not None and fnmatch(path, decision.path)]
    return any(text.find(find, max(0, span[1] - len(find)), span[0] + len(find)) >= 0 for find in finds if len(find) >= span[1] - span[0])


def decision_for(path: str, text: str, hit: Hit, decisions: Sequence[Decision]) -> tuple[int, Decision] | None:
    """The first decision whose find holds this hit, and where that find starts. A sure hit needs none, so only a find with more words around it is meant for it."""
    for decision in decisions:
        if not fnmatch(path, decision.path):
            continue
        if decision.new is not None and len(decision.new) > len(hit.text) and stands_in_new(text, hit.start, hit.end, hit.text, decision.new):
            return hit.start, replace(decision, new=None, why=IS_DONE)
        if not hit.unsure and len(decision.find) == hit.end - hit.start:
            continue
        at = text.find(decision.find, max(0, hit.start - len(decision.find)))
        while 0 <= at <= hit.start:
            if hit.end <= at + len(decision.find):
                is_done = decision.new is not None and stands_in_new(text, at, at + len(decision.find), decision.find, decision.new)
                return at, replace(decision, new=None, why=IS_DONE) if is_done else decision
            at = text.find(decision.find, at + 1)
    return None


def _decide(path: str, text: str, hit: Hit, decisions: Sequence[Decision]) -> tuple[str, str | None]:
    """The new text of this hit, and what was decided."""
    found = decision_for(path, text, hit, decisions)
    if not found:
        return hit.new, None
    decision = found[1]
    return (hit.text, f"keep: {decision.why}") if decision.new is None else (decision.new, "change")


@dataclass(frozen=True)
class Change:
    start: int
    end: int
    new: str
    is_sentence: bool  # the wording was decided by hand


def changes_in(path: str, text: str, matcher: NameMatcher, decisions: Sequence[Decision], *, is_code: bool) -> tuple[list[Change], list[Hit]]:
    """What the rename changes in this text, in order and without overlaps, and the hits that still need a decision."""
    names, sentences, kept, open_hits = [], set(), [], []
    kept_finds = []  # the whole text of each decision that keeps a hit
    hits = hits_to_change(path, text, matcher, decisions, is_code=is_code)
    for hit in hits:
        found = decision_for(path, text, hit, decisions)
        if not found and not hit.unsure:
            names.append(Change(hit.start, hit.end, hit.new, False))
        elif not found:
            open_hits.append(hit)
        elif found[1].new is not None:
            sentences.add(Change(found[0], found[0] + len(found[1].find), found[1].new, True))
        elif found[1].why != IS_DONE:
            kept.append(hit)
            kept_finds.append((hit, found[0], found[0] + len(found[1].find)))
    alone = [name for name in names if not any(sentence.start <= name.start and name.end <= sentence.end for sentence in sentences)]
    # The line itself isn't shown, because a line of settings can hold a secret.
    if lost := next((hit for hit in [*kept, *open_hits] for sentence in sentences if hit.start < sentence.end and sentence.start < hit.end), None):
        why = "one decision keeps it and another one changes the words around it" if lost in kept else "a decision changes a part of it"
        raise DecisionsClashError(f"{path}, line {_line_of(text, lost.start)[0]}: {lost.text!r} can't be changed, because {why}")
    changes = sorted([*alone, *sentences], key=lambda change: change.start)
    # After such a change, a second run wouldn't find the decision's text any more, and would change what it keeps.
    clashes = (
        (hit, start <= change.start and change.end <= end) for hit, start, end in kept_finds for change in changes if change.start < end and start < change.end
    )
    if clash := next(clashes, None):
        lost, holds_change = clash
        why = "a decision keeps it together with words around it, and an earlier decision changes some of them"
        advice = "put the longer one first" if holds_change else "they only overlap, so shorten the find of one of them"
        raise DecisionsClashError(f"{path}, line {_line_of(text, lost.start)[0]}: {lost.text!r} can't be kept, because {why}; {advice}")
    for before, after in pairwise(changes):
        if after.start < before.end:
            name = next(hit for hit in hits if after.start <= hit.start < after.end)
            why = "a decision overlaps another one, or cuts a name; change its find so that it holds the whole name and no part of another decision's find"
            raise DecisionsClashError(f"{path}, line {_line_of(text, name.start)[0]}: {name.text!r} can't be changed, because {why}")
    return changes, open_hits


def with_changes(text: str, changes: Sequence[Change]) -> str:
    for change in reversed(changes):
        text = text[: change.start] + change.new + text[change.end :]
    return text


def places_in(group: str, path: str, text: str, matcher: NameMatcher, decisions: Sequence[Decision], *, is_code: bool = False) -> list[Place]:
    if group in DECIDED_ELSEWHERE:
        decisions = [decision for decision in decisions if any(fnmatch(name, decision.path) for name in (path, _title_of_copy(path)))]
        escaped = [replace(decision, find=_escaped(decision.find), new=decision.new and _escaped(decision.new)) for decision in decisions]
        decisions = [replace(decision, path="*") for decision in (*decisions, *escaped)]
    text = without_tokens(text)  # none may get into the plan file with the words around a hit
    found = []
    for hit in hits_to_change(path, text, matcher, decisions, is_code=is_code):
        line, context = _line_of(text, hit.start)
        new, decided = _decide(path, text, hit, decisions)
        found.append(Place(group, path, line, hit.text, new, hit.unsure, hit.longer_name, context, decided))
    if found and group not in DECIDED_ELSEWHERE:
        changes_in(path, text, matcher, decisions, is_code=is_code)  # decisions that can't go together are an error before the first write
    return found


def _escaped(text: str) -> str:
    """The text as prose of exported Markdown writes it."""
    return text.replace("_", r"\_")


def _title_of_copy(path: str) -> str:
    """The title of the Google Doc that this file is a copy of."""
    return _TITLES_OF_MASTERS.get(path) or path.rsplit("/", 1)[-1].removesuffix(".md")


def _why_file_kept(path: str, exported: Collection[str], job: Job) -> str | None:
    return why_kept(path, job) or (why_kept(f"doc:{_title_of_copy(path)}", job) if path in exported else None)


def _new_name(name: str, matcher: NameMatcher, decisions: Sequence[Decision]) -> str:
    """The new path or title. What still needs a decision keeps its old name."""
    return with_changes(name, changes_in(name, name, matcher, decisions, is_code=True)[0])


def _with_new_folders(path: str, matcher: NameMatcher, decisions: Sequence[Decision]) -> str:
    """The new path of a file that keeps its own name."""
    return "/".join([*_new_name(path, matcher, decisions).split("/")[:-1], path.rsplit("/", 1)[-1]])


def with_checkout_files(job: Job, repo: Path) -> Job:
    """The job, with the files of this checkout that keep their old names. Where the new name is there too, the kept file only stands in
    for it, such as a module at its old path that starts the moved one, so texts get the new path."""
    if not job.keep:
        return job
    try:
        top = top_of_checkout(repo)
    except RuntimeError as error:
        of_checkout = next((pattern for pattern in job.keep if not pattern.startswith(("~/", "doc:"))), None)
        if of_checkout is None:
            return job
        raise ValueError(f"keep has {of_checkout}, a pattern for files of the checkout, but {repo} is in no checkout; name the checkout with --repo") from error
    tracked, matcher = tracked_files(top), NameMatcher(job.renames)
    exported, _ = exported_files(top, tracked, matcher, job.decisions)
    why = {path: _why_file_kept(path, exported, job) for path in tracked}
    # A folder stays where it is if all its files do.
    emptied_or_mixed = {str(folder) for path in tracked if not why[path] for folder in Path(path).parents}
    folders = {str(folder) for path in tracked for folder in Path(path).parents} - {"."}
    paths = frozenset(tracked) | folders
    stays = [path for path in paths if (why.get(path) or path in folders - emptied_or_mixed) and matcher.hits(path, is_code=True)]
    return replace(job, files=CheckoutFiles(paths, frozenset(path for path in stays if _new_name(path, matcher, job.decisions) not in paths - {path})))


def why_kept(path: str, job: Job) -> str | None:
    return next((why for pattern, why in job.keep.items() if fnmatch(path, pattern)), None)


def belongs_to(file_name: str, agent: str, other_agents: Iterable[str]) -> bool:
    """Whether a file or folder is this agent's by its name, such as car_manager_sessions.jsonl, and not that of car_manager_2."""
    return _starts_with_name(file_name, agent) and not any(_starts_with_name(other, agent) and _starts_with_name(file_name, other) for other in other_agents)


def _starts_with_name(text: str, name: str) -> bool:
    return bool(re.match(rf"{re.escape(name)}(?![A-Za-z0-9])", text))


def other_agents(home: Path, job: Job) -> list[str]:
    """The named agents that this rename leaves alone."""
    config = nn_agents_config_path(home)
    renamed = {name for rename in job.renames if rename.kind == AGENT for name in (rename.old, rename.new)}
    return [name for name in (read_nn_agents_config(config).get("agents") or {} if config.exists() else {}) if name not in renamed]


def _new_machine_name(shown: str, matcher: NameMatcher, decisions: Sequence[Decision], others: Sequence[str]) -> tuple[str, list[Hit]]:
    """The new name of a file or folder on this machine, and the old names in it that need a decision."""
    name = shown.rsplit("/", 1)[-1]
    changes, open_hits = changes_in(shown, name, matcher, decisions, is_code=True)
    of_agents = [hit for hit in open_hits if hit.start == 0 and hit.is_agent]
    changes += [Change(hit.start, hit.end, matcher.agents[hit.text], False) for hit in of_agents if belongs_to(name, hit.text, others)]
    return with_changes(name, sorted(changes, key=lambda change: change.start)), [hit for hit in open_hits if hit not in of_agents]


def _read_text(path: Path) -> str | None:
    """The text, with its line breaks as they are; None if there is no file or no text in it. A file that can't be read is an error."""
    try:
        return path.read_bytes().decode("utf-8")
    except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
        return None


def _is_program(path: Path) -> bool:
    """Whether this holds bytes that no text has, such as the programs in ~/.local/bin."""
    with path.open("rb") as file:
        return b"\0" in file.read(4096)


def _git(repo: Path, *arguments: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *arguments], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(arguments)} exited {done.returncode}: {done.stderr.strip()[-400:]}")
    return done.stdout


def repo_group(path: str, exported: set[str]) -> str:
    return AGENTS_MD if path == AGENTS_MD else EXPORTED if path in exported else REPO


def exported_files(repo: Path, files: Sequence[str], matcher: NameMatcher, decisions: Sequence[Decision]) -> tuple[set[str], str | None]:
    """The files that an export writes, and the path of the docs export's manifest."""
    names = (MANIFEST, _new_name(MANIFEST, matcher, decisions))
    manifest = next((path for path in files if path.rsplit("/", 1)[-1] in names), None)
    return {*PLAIN_TEXT_MASTERS.values(), *(json.loads((repo / manifest).read_text(encoding="utf-8"))["files"] if manifest else {})}, manifest


def top_of_checkout(folder: Path) -> Path:
    """Git lists the files of a folder inside a checkout without the rest, such as the docs export's manifest."""
    return Path(_git(folder, "rev-parse", "--show-toplevel").removesuffix("\n"))


def _is_never_moved(path: str) -> bool:
    """No agent can push a live workflow, a staged one waits to replace it, and a new file name for AGENTS.md needs the user's yes."""
    return path == AGENTS_MD or path.startswith((WORKFLOWS, WORKFLOWS_STAGED))


def _leads_to(repo: Path, path: str, new_path: str) -> bool:
    """Whether this is a link that stands at an old path and leads to the new one, as --exports_later makes them."""
    link = repo / path
    return link.is_symlink() and os.path.normpath(link.parent / link.readlink()) == str(repo / new_path)


def tracked_files(repo: Path) -> list[str]:
    return _git(repo, "ls-files", "-z").split("\0")[:-1]


def plan_repo(repo: Path, job: Job, matcher: NameMatcher, plan: Plan) -> None:
    files = tracked_files(repo)
    exported, manifest = exported_files(repo, files, matcher, job.decisions)
    # After the moves, until the manifest is written anew; with --exports_later only the folders get their new names.
    exported |= {name for path in exported for name in (_new_name(path, matcher, job.decisions), _with_new_folders(path, matcher, job.decisions))}
    for path in files:
        new_path = _new_name(path, matcher, job.decisions)
        why = _why_file_kept(path, exported, job)
        stays = _is_never_moved(path) or _leads_to(repo, path, new_path)
        if not why:
            plan.places += [place for place in places_in(REPO_NAME, path, path, matcher, job.decisions, is_code=True) if place.unsure or stays]
        if new_path != path and not why and not stays:
            plan.moves.append({"old": path, "new": new_path})
        full = repo / path
        if full.is_symlink():
            found = places_in(REPO_LINK, path, str(full.readlink()), matcher, job.decisions, is_code=True)
            if why:
                plan.kept[why] += len(found)
            else:
                plan.places += found
            continue
        text = _read_text(full)
        if text is None:
            continue
        found = places_in(repo_group(path, exported), path, text, matcher, job.decisions, is_code=not path.endswith(".md"))
        if why or path == manifest:
            plan.kept[why or "the export writes its manifest anew"] += len(found)
        else:
            plan.places += found
    plan.collisions += collisions_of(repo, plan.moves)
    for new in sorted({rename.new for rename in job.renames}):
        used = subprocess.run(
            ["git", "-C", str(repo), "grep", "-lwiF", "-e", new, "-e", new.replace("_", r"\_")], capture_output=True, text=True, check=False
        ).stdout.split()
        if used:
            plan.already_there.append(f"{new} already stands in {', '.join(used[:5])}")


def collisions_of(folder: Path, moves: Sequence[dict[str, str]]) -> list[str]:
    """The moves to a path where something is already, tracked or not, or where another move leads too."""
    times = Counter(move["new"] for move in moves)
    exists = [f"{move['old']} would become {move['new']}, which exists" for move in moves if os.path.lexists(folder / move["new"])]
    return [*exists, *(f"{count} files would become {new}" for new, count in times.items() if count > 1)]


def plan_docs(docs: Iterable[dict[str, Any]], job: Job, matcher: NameMatcher, plan: Plan) -> None:
    """docs: each with name, folder, and text and hrefs, or the error that kept them from being read."""
    folders = set()
    for doc in docs:
        title, folder = doc["name"], doc["folder"]
        folders |= {"/".join(folder.split("/")[: n + 1]) for n in range(folder.count("/") + 1)}
        why = why_kept(f"doc:{title}", job)
        in_title = places_in(DOC_TITLE, title, title, matcher, job.decisions, is_code=True)
        if why:
            plan.kept[why] += len(in_title)
        else:
            plan.places += in_title
        if "error" in doc:
            (plan.not_searched if why else plan.unread).append(f"the text of the doc {title}: {doc['error']}")
            continue
        found = places_in(DOC, title, doc["text"], matcher, job.decisions)
        for address in doc["hrefs"]:
            found += places_in(DOC_LINK, title, address, matcher, job.decisions, is_code=True)
        if why:
            plan.kept[why] += len(found)
        else:
            plan.places += found
    for folder in sorted(folders):
        plan.places += places_in(DOC_FOLDER, folder, folder.rsplit("/", 1)[-1] + "/", matcher, job.decisions, is_code=True)


def machine_files(home: Path) -> list[Path]:
    files = []
    for place in MACHINE_PLACES:
        path = home / place
        if path.is_dir():
            files += sorted(path.iterdir())
        elif path.exists():
            files.append(path)
    return [*files, *sorted((home / "NN-worktrees").glob(f"*/{MACHINE_WORKTREE_FILES}"))]


def plan_machine(home: Path, job: Job, matcher: NameMatcher, plan: Plan) -> None:
    others = other_agents(home, job)
    for path in machine_files(home):
        shown = f"~/{path.relative_to(home)}"
        is_history = any(fnmatch(path.name, pattern) for pattern in MACHINE_HISTORY)
        is_copy = any(fnmatch(shown, pattern) for pattern in MACHINE_INSTRUCTIONS)
        if why := _why_file_kept(shown, {shown} if is_copy else (), job):
            plan.kept[why] += 1
            continue
        new_name, open_hits = _new_machine_name(shown, matcher, job.decisions, others)
        if not is_history:
            plan.places += [Place(MACHINE_NAME, shown, 1, hit.text, hit.new, hit.unsure, hit.longer_name, shown) for hit in open_hits]
        if new_name != path.name:
            plan.machine_moves.append({"old": shown, "new": f"{shown.rsplit('/', 1)[0]}/{new_name}"})
        if shown.startswith(SECRETS_FOLDER) and path.name != "docs-export.json":
            continue
        if path.is_symlink():
            found = places_in(MACHINE, shown, str(path.readlink()), matcher, job.decisions, is_code=True)
            plan.places += [replace(place, path=f"{shown} (link)") for place in found]
            continue
        if is_history or not path.is_file():
            continue
        if path.stat().st_size > MACHINE_FILE_MAX_BYTES:
            if _is_program(path):
                continue
            plan.unread.append(f"{shown}: larger than {MACHINE_FILE_MAX_BYTES} bytes")
            continue
        text = _read_text(path)
        if text is not None:
            group = MACHINE_EXPORTED if is_copy else MACHINE
            found = places_in(group, shown, text, matcher, job.decisions, is_code=not shown.endswith(".md"))
            plan.places += [replace(place, context=place.longer_name) for place in found]  # a line of settings can hold a secret


def open_pull_requests(repo: Path) -> list[dict[str, Any]]:
    """Each open pull request, with the files it changes."""
    command = ["gh", "pr", "list", "--state", "open", "--limit", "200", "--json", "number,title,headRefName,files"]
    done = subprocess.run(command, cwd=repo, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"gh pr list failed: {' '.join(done.stderr.split())[-300:]}")
    return json.loads(done.stdout)


def plan_pull_requests(pull_requests: Iterable[dict[str, Any]], plan: Plan) -> None:
    """The open pull requests that change a file the rename also changes or moves, or add one to a folder that it renames."""
    touched = {path for move in plan.moves for path in (move["old"], move["new"])}
    changed = {place.path for place in plan.places if place.group in (REPO, REPO_NAME, REPO_LINK, EXPORTED, AGENTS_MD) and not _is_kept(place)}
    touched |= changed | {path.replace(WORKFLOWS, WORKFLOWS_STAGED, 1) for path in changed if path.startswith(WORKFLOWS)}
    folders = tuple(f"{folder}/" for folder in _renamed_folders(plan.moves))
    for pull_request in pull_requests:
        if len(pull_request["files"]) >= 100:
            plan.not_searched.append(f"the files of pull request {pull_request['number']} after the first 100, which is all that gh gives")
        shared = sorted(file["path"] for file in pull_request["files"] if file["path"] in touched or file["path"].startswith(folders))
        if shared:
            plan.pull_requests.append(
                {"number": pull_request["number"], "title": pull_request["title"], "branch": pull_request["headRefName"], "files": shared}
            )


def _is_kept(place: Place) -> bool:
    return (place.decided or "").startswith("keep")


def for_the_user(job: Job, plan: Plan) -> list[str]:
    asks = [f"Rename the GitHub App {rename.old} to {rename.new} on GitHub" for rename in job.renames if rename.kind == GITHUB_APP]
    if any(place.path == AGENTS_MD for place in plan.places if place.group == REPO_NAME and not _is_kept(place)):
        asks.append("Say yes to a new file name for AGENTS.md, which the tool never moves")
    return asks


def undecided(plan: Plan) -> list[Place]:
    return [place for place in plan.places if place.unsure and place.decided is None and place.group not in DECIDED_ELSEWHERE]


def _staged_workflow(path: str, matcher: NameMatcher, decisions: Sequence[Decision]) -> str:
    return _new_name(path, matcher, decisions).replace(WORKFLOWS, WORKFLOWS_STAGED, 1)


def _workflows_to_stage(plan: Plan) -> list[str]:
    """The live workflows that change. One with a place that needs a decision waits, because its staged copy would then have to change again."""
    places = [place for place in plan.places if place.group in (REPO, REPO_NAME) and place.path.startswith(WORKFLOWS)]
    return sorted({place.path for place in places} - {place.path for place in places if place.unsure and not place.decided})


def workflows_in_the_way(repo: Path, job: Job, plan: Plan, matcher: NameMatcher, names_for_later: frozenset[str]) -> list[str]:
    """The workflows, live or staged, that a renamed one would replace although they hold something else."""
    found, staged_from = [], Counter[str]()
    for path in _workflows_to_stage(plan):
        text = _read_text(repo / path) or ""
        new_path, new = _new_name(path, matcher, job.decisions), _new_text(path, text, job, matcher, names_for_later)
        if (new_path, new) == (path, text):
            continue
        staged = _staged_workflow(path, matcher, job.decisions)
        staged_from[staged] += 1
        if _read_text(repo / staged) not in (None, new):
            found.append(f"{staged} is there already with other changes; {path} can be renamed once those are live")
        if new_path != path and _read_text(repo / new_path) not in (None, new):
            found.append(f"{path} would replace the live workflow {new_path}, which holds something else")
    return [*found, *(f"{count} workflows would become {staged}" for staged, count in staged_from.items() if count > 1)]


def names_that_stay(plan: Plan, *, exports_later: bool) -> list[str]:
    """The file names that keep an old name though they are decided, and what to do about each. The caller warns of live workflows."""
    moved = {move["old"] for move in plan.moves}
    names = {place.path for place in plan.places if place.group == REPO_NAME and (not place.unsure or place.decided == "change")}
    left = []
    for path in sorted(names - moved):
        if path == AGENTS_MD:
            left.append(f"{path} keeps its file name until the user has said yes to a new one")
        elif path.startswith(WORKFLOWS_STAGED):
            left.append(
                f"{path} keeps its file name, because it may replace the workflow of that name in {WORKFLOWS}. If it is a new workflow that should have the new "
                "name, rename it by hand now. It goes live only when you run pull_request_workflow_push on the approved pull request (git_and_github_rules, section 1)"
            )
        elif not path.startswith(WORKFLOWS) and not exports_later:
            left.append(
                f"{path} is a link that leads old paths to the new place. Leave it for now, because other worktrees, settings and running sessions may still "
                "use the old path. Add a row to agent_tasks__list to delete it once a search finds no use of the old path in the last 24 hours of "
                "transcripts (transcript_search), in the repo, or in the settings and worktrees of ned-box and the Mac"
            )
    return left


def _new_text(path: str, text: str, job: Job, matcher: NameMatcher, names_for_later: frozenset[str], *, is_link: bool = False) -> str:
    changes, _ = changes_in(path, text, matcher, job.decisions, is_code=is_link or not path.endswith(".md"))
    stay = [match.span() for name in names_for_later for match in re.finditer(re.escape(name), text)]
    return with_changes(text, [change for change in changes if not any(start <= change.start and change.end <= end for start, end in stay)])


def change_repo(repo: Path, job: Job, plan: Plan, matcher: NameMatcher, *, groups: Sequence[str], later: LaterExports | None = None) -> list[str]:
    """Change the files of these groups and move the renamed ones with git mv; return the files and links that changed. Undo it with git."""
    later = later or LaterExports()
    changed = []
    files = {place.path for place in plan.places if place.group in groups and not place.path.startswith(WORKFLOWS)}
    for path in sorted(files.union(_workflows_to_stage(plan))):
        text = _read_text(repo / path) or ""
        new_text = _new_text(path, text, job, matcher, later.names)
        target = _staged_workflow(path, matcher, job.decisions) if path.startswith(WORKFLOWS) else path
        is_renamed = path.startswith(WORKFLOWS) and _new_name(path, matcher, job.decisions) != path
        if (new_text != text or is_renamed) and new_text != _read_text(repo / target):
            (repo / target).parent.mkdir(parents=True, exist_ok=True)
            (repo / target).write_bytes(new_text.encode())
            changed.append(target)
    for path in sorted({place.path for place in plan.places if place.group == REPO_LINK}):
        link = repo / path
        target = str(link.readlink())
        if (new_target := _new_text(path, target, job, matcher, later.names, is_link=True)) != target:
            link.unlink()
            link.symlink_to(new_target)
            changed.append(path)
    # Links first where their place is free, and each other one as soon as its old folder is empty, so that a run after a stop misses none.
    for path, target in later.links.items():
        if not os.path.lexists(repo / path):
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).symlink_to(target)
    for move in plan.moves:
        (repo / move["new"]).parent.mkdir(parents=True, exist_ok=True)
        _git(repo, "mv", move["old"], move["new"])
        for folder in (repo / move["old"]).parents:
            if folder == repo or any(folder.iterdir()):
                break
            folder.rmdir()
            if new_folder := later.links.get(str(folder.relative_to(repo))):
                folder.symlink_to(new_folder)
                break
    if later.manifest:  # last, because a run that goes on after a stop learns from the old one which files an export writes
        path, text = later.manifest
        if text != _read_text(repo / path):
            (repo / path).write_bytes(text.encode())
            changed.append(path)
    return changed


def _renamed_folders(moves: Iterable[dict[str, str]]) -> list[str]:
    """The old path of each folder that gets a new name, the outermost of each move."""
    renamed = set()
    for move in moves:
        old, new = move["old"].split("/")[:-1], move["new"].split("/")[:-1]
        first = next((at for at, names in enumerate(zip_longest(old, new)) if names[0] != names[1] and at < len(old)), None)
        if first is not None:
            renamed.add("/".join(old[: first + 1]))
    return sorted(renamed)


def folders_not_emptied(repo: Path, plan: Plan) -> list[str]:
    """The old folders that would still hold something after the moves, such as __pycache__, so that no link could take their place."""
    moved = {repo / move["old"] for move in plan.moves}
    emptied = {folder for path in moved for folder in path.parents}
    left = []
    for folder in _renamed_folders(plan.moves):
        staying = next((path for path in sorted((repo / folder).rglob("*")) if path not in moved and path not in emptied), None)
        if staying:
            left.append(f"{folder} would still hold {staying.relative_to(repo)}, so no link can take its place; move or delete what Git doesn't track there")
    return left


@dataclass
class LaterExports:
    """What lets exported files keep their own names until a later pull request, though their folders are renamed."""

    links: dict[str, str] = field(default_factory=dict)  # each old folder's path -> the new folder's name, so that old relative links still work
    names: frozenset[str] = frozenset()  # the files' names, which references must keep too
    manifest: tuple[str, str] | None = None  # its new path and new text


def leave_exports_for_later(repo: Path, job: Job, plan: Plan, matcher: NameMatcher) -> LaterExports:
    """Take the exported files' new names out of the plan's moves; write nothing."""
    exported, manifest = exported_files(repo, tracked_files(repo), matcher, job.decisions)
    links = {}
    new_paths = {path: path if _why_file_kept(path, exported, job) else _with_new_folders(path, matcher, job.decisions) for path in exported}
    names = {path.rsplit("/", 1)[-1] for path in exported if not _why_file_kept(path, exported, job)}
    names |= {name.replace("_", r"\_") for name in names}
    exported |= set(new_paths.values())
    for move in plan.moves:
        old, new = move["old"].split("/"), move["new"].split("/")
        if len(old) != len(new):
            raise DecisionsClashError(
                f"{move['old']} would become {move['new']}, in another depth, where no link can lead old paths; move it without --exports_later"
            )
        if move["old"] in exported:
            move["new"] = "/".join([*new[:-1], old[-1]])
        for at, (old_name, new_name) in enumerate(zip(old[:-1], new[:-1], strict=True)):
            if old_name != new_name:
                links["/".join([*new[:at], old_name])] = new_name
    new_manifest = None
    if manifest:
        text = _read_text(repo / manifest) or ""
        for old_path, new_path in new_paths.items():
            text = text.replace(f'"{old_path}"', f'"{new_path}"')
        new_manifest = (next((move["new"] for move in plan.moves if move["old"] == manifest), manifest), text)
    plan.moves = [move for move in plan.moves if move["old"] != move["new"]]
    plan.collisions = collisions_of(repo, plan.moves)
    return LaterExports(links, frozenset(names), new_manifest)


def plan_everything(repo: Path, home: Path, job: Job, docs: list[dict[str, Any]] | None, pull_requests: Callable[[Path], list[dict[str, Any]]]) -> Plan:
    matcher = NameMatcher(job.renames, job.files)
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
        "already_there": plan.already_there,
        "kept": dict(plan.kept),
        "not_searched": [*plan.not_searched, *plan.unread],
        "undecided": [place.fields() for place in undecided(plan)],
        "places": [place.fields() for place in plan.places],
    }


def plan_counts(plan: Plan) -> dict[str, dict[str, int]]:
    return {
        group: {"places": len(places), "in": len({place.path for place in places}), "undecided": sum(1 for place in undecided(plan) if place.group == group)}
        for group in (REPO, REPO_NAME, REPO_LINK, EXPORTED, AGENTS_MD, DOC, DOC_LINK, DOC_TITLE, DOC_FOLDER, MACHINE, MACHINE_NAME, MACHINE_EXPORTED)
        if (places := [place for place in plan.places if place.group == group])
    }


if __name__ == "__main__":
    sys.stderr.write(f"Run the tool instead: uv run python -m nn.tools.meta_tools.{TOOL_NAME} --help\n")
    sys.exit(2)
