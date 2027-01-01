"""Rename what stands on this machine outside Git: settings, links, and each parked agent's files and worktree; and take it back.

Every step is written into the journal first. A run that stopped halfway is finished by running it again, since the steps come from what still
holds an old name.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.named_agent_context_handoff_hook import SESSION_RECORD_FILE_NAME, find_session_record
from nn.agent_systems.named_agents.named_agent_start_inputs import check_named_agent_start_argument
from nn.common.nn_agents_config__common import read_nn_agents_config
from nn.tools.meta_tools.rename_or_move_everywhere.journal import Journal
from nn.tools.meta_tools.rename_or_move_everywhere.name_matching import AGENT, NameMatcher
from nn.tools.meta_tools.rename_or_move_everywhere.rename_or_move_everywhere import (
    MACHINE,
    MACHINE_NAME,
    MACHINE_PLACES,
    SECRETS_FOLDER,
    Job,
    Plan,
    belongs_to,
    changes_in,
    machine_files,
    other_agents,
    plan_machine,
    why_kept,
    with_changes,
)

AGENTS_CONFIG = "~/.config/nn-agents/nn-agents.json"
EXPORT_CONFIG = "~/.config/nedsnodes/docs-export.json"  # changed together with the docs, before the export
GITHUB_APPS = "~/.config/nedsnodes/github-apps/"  # changed when the user has renamed the App on GitHub
UNITS = "~/.config/systemd/user/"
LINK_MARK = " (link)"  # how plan_machine shows a link's target
AGENT_RENAMES = ".local/state/NN_logs/agent_systems/named_agents/agent_renames.txt"
WAKE_DAEMON = "nn-named-agent-wake-daemon.service"
SESSION_SUFFIXES = ("", "-park", "-quiet-park", "-automatic-park")

TEXT, MOVE, LINK, WORKTREE, ENVIRONMENT, SERVICES = "text", "move", "link", "worktree", "environment", "services"  # the kinds of steps in the journal


WAITS_FOR_MOVE = "The steps before that one wait for it, so that no agent is left half renamed; run undo again once it can be taken back"


class RenameRefusedError(RuntimeError):
    """The rename can't start or go on; nothing after this point was changed."""


@dataclass
class Machine:
    home: Path
    journal: Journal
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run
    is_real: bool = True  # False for a trial folder: then no service of this machine is touched
    has_undone: bool = False  # whether this undo has taken back a step
    by_hand: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def path(self, shown: str) -> Path:
        return self.home / shown.removeprefix("~/")

    def command(self, *command: str | Path, cwd: Path | None = None) -> str:
        done = self.run([str(part) for part in command], capture_output=True, text=True, check=False, cwd=cwd)
        if done.returncode != 0:
            raise RuntimeError(f"{' '.join(map(str, command))} exited {done.returncode}: {(done.stderr or done.stdout).strip()[-400:]}")
        return done.stdout

    def services(self, *arguments: str) -> None:
        if self.is_real:
            self.command("systemctl", "--user", *arguments)

    def refuse_outside(self, *places: Path) -> None:
        """A folder or file below the home folder can be a link that leads out of it, as in a trial home that links to the real settings."""
        for place in places:
            if not place.resolve().is_relative_to(self.home):
                raise RenameRefusedError(f"{place} leads to {place.resolve()}, which isn't in {self.home}")

    def write(self, path: Path, new: str, *, before: str | None) -> None:
        """before is the text that new was made from; None if there was no file."""
        self.refuse_outside(path.resolve())
        if _text_of(path) != before:
            raise RenameRefusedError(f"{path} was changed by someone else just now; run the same command again")
        number = self.journal.start(TEXT, path=str(path), before=before, after=new)
        _replace_file(path, new)
        self.journal.done(number)

    def move(self, old: Path, new: Path) -> None:
        self.refuse_outside(old.parent, new.parent)
        if os.path.lexists(new):
            raise RenameRefusedError(f"{old} can't become {new}, which exists")
        number = self.journal.start(MOVE, old=str(old), new=str(new))
        old.rename(new)
        self.journal.done(number)

    def link(self, path: Path, target: str, *, before: str) -> None:
        self.refuse_outside(path.parent)
        if str(path.readlink()) != before:
            raise RenameRefusedError(f"{path} was changed by someone else just now; run the same command again")
        number = self.journal.start(LINK, path=str(path), before=before, after=target)
        _replace_link(path, target)
        self.journal.done(number)

    def move_worktree(self, old: Path, new: Path) -> None:
        self.refuse_outside(self.home / "NN", old.parent, new.parent)
        if os.path.lexists(new):  # git worktree move would put the worktree inside a folder that is there
            raise RenameRefusedError(f"{old} can't become {new}, which exists")
        number = self.journal.start(WORKTREE, old=str(old), new=str(new))
        self.command("git", "-C", self.home / "NN", "worktree", "move", old, new)
        self.journal.done(number)

    def renew_environments(self, worktree: Path, *, must_have_one: bool) -> None:
        """Make each environment in a moved worktree anew, because it holds the old path; check that nn comes from the new folder."""
        for project in self.old_environments(worktree, must_have_one=must_have_one):
            self._make_environment(project)
            if project == worktree and self._nn_folder(worktree) != str(worktree / "src" / "nn"):
                raise RuntimeError(f"in {worktree}, nn still comes from another folder after uv sync")

    def old_environments(self, worktree: Path, *, must_have_one: bool) -> list[Path]:
        """The projects in this worktree whose environment was made at another path, or not finished. uv sync alone would keep scripts that start Python there.

        The journal says which environments were deleted, so that a run after a failed uv sync still builds them.
        """
        old = []
        environment = worktree / ".venv"
        is_expected = must_have_one or environment.exists()
        is_made_here = self._is_made_here(environment) and self._nn_folder(worktree) == str(worktree / "src" / "nn")
        if self._is_unfinished(worktree) or (is_expected and not is_made_here):
            old.append(worktree)
        for project in self._projects_inside(worktree):
            environment = project / ".venv"
            if self._is_unfinished(project) or (environment.is_dir() and not self._is_made_here(environment)):
                old.append(project)
        return old

    def _is_made_here(self, environment: Path) -> bool:
        """Whether the scripts of this environment start Python at its present path."""
        activate = environment / "bin" / "activate"
        return activate.exists() and f"{environment}'" in activate.read_text(encoding="utf-8")

    def _make_environment(self, project: Path) -> None:
        self.refuse_outside(project)
        number = self.journal.start(ENVIRONMENT, project=str(project))
        if (project / ".venv").exists():
            shutil.rmtree(project / ".venv")
        self.command("uv", "sync", "--quiet", "--frozen", cwd=project)  # the lock file may hold somebody's unfinished work
        self.journal.done(number, result="made")

    def _is_unfinished(self, project: Path) -> bool:
        """Whether an environment of this project was deleted and never finished, under either name of its worktree."""
        names = {str(project)}
        for step in self.journal.steps.values():
            if step["kind"] == WORKTREE:
                for one, other in ((step["old"], step["new"]), (step["new"], step["old"])):
                    if project.is_relative_to(one):
                        names.add(str(Path(other) / project.relative_to(one)))
        last = [step for step in self.journal.steps.values() if step["kind"] == ENVIRONMENT and step["project"] in names][-1:]
        return any(step.get("result") != "made" for step in last)

    def _projects_inside(self, worktree: Path) -> list[Path]:
        """The folders below the worktree's top that have a uv.lock, and so an environment of their own."""
        locks = self.command("git", "-C", worktree, "ls-files", "-z", "--", ":(glob)*/**/uv.lock").split("\0")
        return [(worktree / lock).parent for lock in locks if lock]

    def _nn_folder(self, worktree: Path) -> str:
        python = worktree / ".venv" / "bin" / "python"
        done = (
            self.run([str(python), "-c", "import nn; print(list(nn.__path__)[0])"], capture_output=True, text=True, check=False, cwd=worktree)
            if python.exists()
            else None
        )
        return done.stdout.strip() if done else ""

    def refresh_services(self) -> None:
        """Let systemd read its units again, and start the wake daemon, which was stopped if agents are renamed."""
        self.services("daemon-reload")
        self.services("restart", WAKE_DAEMON)


def _text_of(path: Path) -> str | None:
    return path.read_bytes().decode("utf-8") if path.exists() else None


def _replace_file(path: Path, text: str) -> None:
    real = path.resolve()
    number, temporary = tempfile.mkstemp(dir=real.parent, prefix=f"{real.name}.rename_tmp")  # only its owner can read it
    try:
        with os.fdopen(number, "wb") as file:
            file.write(text.encode())
        if real.exists():
            shutil.copymode(real, temporary)
        else:
            Path(temporary).chmod(0o644)
        Path(temporary).replace(real)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _replace_link(path: Path, target: str) -> None:
    temporary = path.with_name(f"{path.name}.rename_tmp{os.getpid()}")
    try:
        temporary.symlink_to(target)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def refuse_if_running(machine: Machine, agent: str) -> None:
    for session in (f"{agent}{suffix}" for suffix in SESSION_SUFFIXES):
        if machine.run(["tmux", "has-session", "-t", f"={session}"], capture_output=True, text=True, check=False).returncode == 0:
            raise RenameRefusedError(f"the tmux session {session} is running; {agent} must park first")
    record = _text_of(find_session_record(machine.home / ".local/state/nn-agents", agent))
    if record is not None and json.loads(record).get("parked") is not True:  # a coder may park with its session kept for the next start
        raise RenameRefusedError(f"{agent}/session_record.json is there, so {agent} crashed or never parked; start it and let it park")


def _refuse_if_owner_runs(machine: Machine, file_name: str, job: Job) -> None:
    """A renamed agent's files, under its old or new name. It can have a worktree for a task beside its own, such as car_manager-task."""
    others = other_agents(machine.home, job)
    for rename in job.renames:
        if rename.kind == AGENT and (belongs_to(file_name, rename.old, others) or belongs_to(file_name, rename.new, others)):
            refuse_if_running(machine, rename.old)
            refuse_if_running(machine, rename.new)


def refuse_unless_parked(machine: Machine, old: str, new: str) -> None:
    """An agent is renamed only while it is parked, with nothing uncommitted."""
    state, worktrees = machine.home / ".local/state/nn-agents", machine.home / "NN-worktrees"
    config = read_nn_agents_config(machine.path(AGENTS_CONFIG))["agents"]
    if old in config and new in config:
        raise RenameRefusedError(f"nn-agents.json has both {old} and {new}")
    if old not in config and new not in config:
        raise RenameRefusedError(f"nn-agents.json has no agent {old}")
    refuse_if_running(machine, old)
    if old in config and find_session_record(state, new).exists():
        raise RenameRefusedError(
            f"{new}/session_record.json is there from an earlier time under that name; look whether its session is still needed, then delete it"
        )
    worktree = worktrees / old
    if worktree.exists():
        if machine.command("git", "-C", worktree, "status", "--porcelain").strip():
            raise RenameRefusedError(f"{worktree} has uncommitted work")
        if branch := machine.command("git", "-C", worktree, "branch", "--show-current").strip():
            raise RenameRefusedError(f"{worktree} is on the branch {branch}. Make sure that its commits are pushed, then run git -C {worktree} switch --detach")


def renamed_config(text: str, job: Job, matcher: NameMatcher) -> str:
    """nn-agents.json with the new names. An agent's GitHub App is found by the agent's name, so it works without one until the user has renamed the App."""
    changes, _ = changes_in(AGENTS_CONFIG, text, matcher, job.decisions, is_code=True)
    new = with_changes(text, changes)
    config = json.loads(new)
    for name in _renamed_with_app(text, job):
        if config["agents"].get(name, {}).get("github_app"):
            config["agents"][name]["github_app"] = False
            new = json.dumps(config, indent=2, ensure_ascii=False) + "\n"
    return new


def _renamed_with_app(text: str, job: Job) -> list[str]:
    """The new names of the agents that work through a GitHub App of their own."""
    agents = json.loads(text)["agents"]
    return [rename.new for rename in job.renames if rename.kind == AGENT and agents.get(rename.old, {}).get("github_app")]


def renamed_agents(machine: Machine, steps: list[dict[str, Any]]) -> bool:
    """Whether these steps renamed an agent, whose settings always change."""
    return any(step.get("path") == str(machine.path(AGENTS_CONFIG)) for step in steps)


def _refuse_journal_among_places(machine: Machine, plan: Plan) -> None:
    """A journal that this rename also searches or moves would get the new names itself, and could not be read or undone any more."""
    folder = machine.journal.path.resolve().parent
    moved = [machine.path(move["old"]).resolve() for move in plan.machine_moves]
    if folder in {(machine.home / place).resolve() for place in MACHINE_PLACES} or any(folder.is_relative_to(path) for path in moved):
        raise RenameRefusedError(f"the journal can't be in {folder}, because this action changes the files there; put it in a folder of its own")


def _refuse_other_home(machine: Machine, steps: list[dict[str, Any]]) -> None:
    paths = [Path(step[key]) for step in steps for key in ("path", "old", "new", "project") if key in step]
    if outside := [path for path in paths if not path.is_relative_to(machine.home)]:
        raise RenameRefusedError(f"the journal changed {outside[0]}, which isn't in {machine.home}; each home folder needs a journal of its own")
    machine.refuse_outside(*(path.parent for path in paths))


def refuse_wrong_undo(machine: Machine, job: Job) -> None:
    """The journal must be of this home folder and this names file, and an agent that already runs under its new name must park before its files go back."""
    steps = [step for step in machine.journal.to_undo() if step["kind"] in (TEXT, MOVE, LINK, WORKTREE, ENVIRONMENT)]
    _refuse_other_home(machine, steps)
    agents = {rename.old: rename.new for rename in job.renames if rename.kind == AGENT}
    config = machine.path(AGENTS_CONFIG)
    for step in steps:
        if step.get("path") != str(config):
            continue
        before, after = (json.loads(step[key])["agents"].keys() for key in ("before", "after"))
        if other := sorted(old for old in before - after if agents.get(old) not in after - before):
            raise RenameRefusedError(
                f"the journal gave the agent {other[0]} another new name than the names file; give undo the names file that the rename had"
            )
    now = read_nn_agents_config(config)["agents"] if agents and renamed_agents(machine, steps) else {}
    for old, new in agents.items():
        if new in now:
            refuse_unless_parked(machine, new, old)


def _config_with_old_names(now: str, step: dict[str, Any], job: Job) -> tuple[str, list[str]]:
    """nn-agents.json was changed after the rename, so put back only what the rename changed; name the settings that were changed since."""
    current, before, after = json.loads(now), json.loads(step["before"]), json.loads(step["after"])
    old_names = {rename.new: rename.old for rename in job.renames if rename.kind == AGENT and rename.old in before["agents"]}
    for config in (current, after):
        config["agents"] = {old_names.get(name, name): entry for name, entry in config["agents"].items()}
    changed_since: list[str] = []
    return json.dumps(_taken_back(current, before, after, "", changed_since), indent=2, ensure_ascii=False) + "\n", changed_since


def _taken_back(now: Any, before: Any, after: Any, path: str, changed_since: list[str]) -> Any:
    """now, with before wherever it still is as after; path and changed_since are for naming the places where both changed."""
    if now == after:
        return before
    if isinstance(now, dict) and isinstance(before, dict) and isinstance(after, dict):
        is_added = {key for key in now if key in after and key not in before and now[key] == after[key]}  # by the rename
        inner = {
            key: _taken_back(value, before.get(key), after.get(key), f"{path}.{key}".strip("."), changed_since)
            for key, value in now.items()
            if key not in is_added
        }
        return {**inner, **{key: value for key, value in before.items() if key not in after and key not in now}}
    if before != after:
        changed_since.append(path)
    return now


def files_of_new_names(machine: Machine, job: Job) -> list[str]:
    """What an agent got under its new name only, which no step of the journal can take back."""
    folders = (".config/nn-agents", ".local/state/nn-agents", ".local/state/nn-agents/claude_tmp", "NN-worktrees")
    names = [rename.new for rename in job.renames if rename.kind == AGENT]
    others = [*other_agents(machine.home, job), *(rename.old for rename in job.renames if rename.kind == AGENT)]
    paths = [path for folder in folders if (machine.home / folder).is_dir() for path in sorted((machine.home / folder).iterdir())]
    return [
        f"{path} is there from the time under the new name; look whether anything in it is still needed"
        for path in paths
        if any(belongs_to(path.name, name, others) for name in names)
    ]


def _transient_units(machine: Machine, job: Job, matcher: NameMatcher) -> list[str]:
    """Timers set with systemd-run can't be changed in place, so whoever set one must set it again."""
    folder = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "systemd" / "transient"
    if not machine.is_real or not folder.is_dir():
        return []
    return [
        f"The timer {path.stem} runs {path} with an old name; set it again with the new one"
        for path in sorted(folder.glob("*.service"))
        if any(changes_in(str(path), path.read_text(encoding="utf-8"), matcher, job.decisions, is_code=True))
    ]


def wake_daemon_warning(job: Job) -> list[str]:
    """For a run that ended before its last step."""
    if not any(rename.kind == AGENT for rename in job.renames):
        return []
    return [
        (
            f"{WAKE_DAEMON} may be stopped, so that no parked agent on ned-box can be woken. Don't start it by hand, because it could start an agent whose files "
            "aren't ready. It starts when this command, or undo, has run to its end."
        )
    ]


def is_unfinished(machine: Machine) -> bool:
    return any(step["kind"] == SERVICES and step["state"] == "started" for step in machine.journal.steps.values())


def rename_machine(machine: Machine, job: Job) -> dict[str, Any]:
    """Make every change on this machine: nn-agents.json first, so that a message to an old name starts nobody in the middle.

    The wake daemon reads nn-agents.json as soon as it changes, so it is stopped before that and starts again last: it can't start an agent whose files
    aren't ready. If the rename fails in between, it stays stopped until the rename or its undo has been run to the end.
    """
    matcher = NameMatcher(job.renames, job.files)
    agents = [rename for rename in job.renames if rename.kind == AGENT]
    for agent in agents:
        refuse_unless_parked(machine, agent.old, agent.new)
    plan = Plan()
    plan_machine(machine.home, job, matcher, plan)
    _refuse_other_home(machine, machine.journal.to_undo())
    _refuse_journal_among_places(machine, plan)
    _refuse_unless_all_can_change(machine, plan, job, matcher)
    _refuse_unless_agents_are_whole(machine, plan, job, matcher)
    first_step = len(machine.journal.steps)
    machine.warnings += [f"Not searched: {what}" for what in [*plan.not_searched, *plan.unread]]
    others = other_agents(machine.home, job)
    for_services = {place.path for place in plan.places if place.group == MACHINE and (place.path == AGENTS_CONFIG or place.path.startswith(UNITS))}
    services = next((number for number, step in machine.journal.steps.items() if step["kind"] == SERVICES and step["state"] == "started"), None)
    if services is None and any(text != new for _, text, new in (_changes_of_place(machine, shown, job, matcher) for shown in for_services)):
        services = machine.journal.start(SERVICES)

    if agents:
        config = machine.path(AGENTS_CONFIG)
        old_text = config.read_bytes().decode("utf-8")
        first_text = next(
            (step["before"] for step in machine.journal.steps.values() if step.get("path") == str(config) and step["state"] != "undone"), old_text
        )
        machine.by_hand += [
            f"{name} works without its GitHub App; once the user has renamed the App, rename its files in {GITHUB_APPS}, put the new name into the JSON there, "
            "check the sign-in as identity_and_security_manager__runbook says, and set github_app to true"
            for name in _renamed_with_app(first_text, job)
            if not json.loads(old_text)["agents"].get(name, {}).get("github_app")  # it is on again
        ]
        if services is not None:
            machine.services("stop", WAKE_DAEMON)
        if (new_text := renamed_config(old_text, job, matcher)) != old_text:
            machine.write(config, new_text, before=old_text)
        for agent in agents:
            # A parked session belongs to its old worktree path. Without its record, the next start is a fresh one.
            record = find_session_record(machine.home / ".local/state/nn-agents", agent.old)
            if record.exists():
                refuse_if_running(machine, agent.old)
                machine.move(record, record.with_name(f"{record.name}.before_rename_{time.strftime('%Y%m%d_%H%M%S')}"))

    plan = Plan()
    plan_machine(machine.home, job, matcher, plan)
    for shown in sorted({place.path for place in plan.places if place.group == MACHINE}):
        if shown != AGENTS_CONFIG or not agents:  # it has its new names already
            _change_place(machine, shown, job, matcher)
    machine.by_hand += _transient_units(machine, job, matcher)

    worktrees = machine.home / "NN-worktrees"
    for move in sorted(plan.machine_moves, key=lambda move: -move["old"].count("/")):  # what is in a folder moves before the folder
        old, new = machine.path(move["old"]), machine.path(move["new"])
        if by_hand := _moved_by_hand(move):
            machine.by_hand.append(by_hand)
        else:
            _refuse_if_owner_runs(machine, old.name, job)  # a message that was on its way at the start may have woken it
            (machine.move_worktree if old.parent == worktrees else machine.move)(old, new)
    moved = {step["new"] for step in machine.journal.steps.values() if step["kind"] == WORKTREE and step["state"] != "undone"}
    for worktree in sorted(worktrees.iterdir()) if worktrees.is_dir() else ():
        if str(worktree) in moved or any(belongs_to(worktree.name, agent.new, others) for agent in agents):
            must_have_one = any(worktree.name == agent.new for agent in agents)
            if machine.old_environments(worktree, must_have_one=must_have_one):
                _refuse_if_owner_runs(machine, worktree.name, job)
                machine.renew_environments(worktree, must_have_one=must_have_one)
    _record_agents(machine, [(agent.old, agent.new) for agent in agents])
    if services is not None:
        machine.refresh_services()
        machine.journal.done(services)
    return {
        "changed": len(machine.journal.steps) > first_step or services is not None,
        "steps": len(machine.journal.steps) - first_step,
        "by_hand": machine.by_hand,
    }


def _moved_by_hand(move: dict[str, str]) -> str | None:
    if move["old"].startswith(GITHUB_APPS):
        return f"{move['old']} becomes {move['new']} once the user has renamed the GitHub App"
    if move["old"].startswith(SECRETS_FOLDER):
        return f"{move['old']} keeps its name, because programs find their tokens and settings by it; rename it by hand to {move['new']} if they all look there"
    if move["old"].startswith(UNITS):
        return f"The unit {move['old']} must be installed anew as {move['new']}, and the old one disabled"
    return None


def _refuse_unless_all_can_change(machine: Machine, plan: Plan, job: Job, matcher: NameMatcher) -> None:
    """Look at every place before the first change, so that a refusal leaves everything as it was."""
    for shown in sorted({place.path for place in plan.places if place.group == MACHINE}):
        if shown != EXPORT_CONFIG:
            _changes_of_place(machine, shown, job, matcher)
    for move in plan.machine_moves:
        if _moved_by_hand(move):
            continue
        machine.refuse_outside(machine.path(move["old"]).parent)
        if os.path.lexists(machine.path(move["new"])):
            raise RenameRefusedError(f"{move['old']} can't become {move['new']}, which exists")
    if twice := [new for new, count in Counter(move["new"] for move in plan.machine_moves).items() if count > 1]:
        raise RenameRefusedError(f"more than one file would become {twice[0]}")
    if open_names := [place for place in plan.places if place.group == MACHINE_NAME]:
        raise RenameRefusedError(f"{open_names[0].path}: {open_names[0].longer_name!r} needs a decision in the names file")


def _refuse_unless_agents_are_whole(machine: Machine, plan: Plan, job: Job, matcher: NameMatcher) -> None:
    """An agent is renamed with all its places or not at all, and only as an agent, because only then is it checked that it is parked."""
    config = machine.path(AGENTS_CONFIG)
    if not config.exists():
        return
    agents = {rename.old: rename.new for rename in job.renames if rename.kind == AGENT}
    if agents and (why := why_kept(AGENTS_CONFIG, job)):
        raise RenameRefusedError(f"keep has {AGENTS_CONFIG} ({why}), so no agent can be renamed")
    text = config.read_bytes().decode("utf-8")
    now = json.loads(text)["agents"]
    after = now if why_kept(AGENTS_CONFIG, job) else json.loads(renamed_config(text, job, matcher))["agents"]
    moved = {Path(move["old"]).name for move in plan.machine_moves if machine.path(move["old"]).parent == machine.home / "NN-worktrees"}
    unnamed = now.keys() - agents.keys()
    files_of_others = [(name, move) for name in sorted(unnamed) for move in plan.machine_moves if belongs_to(Path(move["old"]).name, name, now.keys() - {name})]
    renamed = {name for name, move in files_of_others if not belongs_to(Path(move["new"]).name, name, ())}
    if others := sorted(((now.keys() - after.keys()) & unnamed) | renamed):
        raise RenameRefusedError(f"{others[0]} is a named agent, so list it under names with its own new name and the kind {AGENT}")
    if files_of_others:
        name, move = files_of_others[0]
        raise RenameRefusedError(
            f"{move['old']} belongs to {name}, which isn't renamed and may be using it; put {move['old']}* under keep, or run again once it is gone"
        )
    if after.keys() != {agents.get(name, name) for name in now}:
        raise RenameRefusedError(f"with the decisions in the names file, {AGENTS_CONFIG} would not get exactly the new names of the agents")
    for new in agents.values():
        try:
            check_named_agent_start_argument(new)
        except ValueError as error:
            raise RenameRefusedError(str(error)) from error
    owners = [*other_agents(machine.home, job), *agents.values()]
    moves = {move["old"]: Path(move["new"]).name for move in plan.machine_moves}
    for path in machine_files(machine.home):
        shown = f"~/{path.relative_to(machine.home)}"
        new_names = [new for old, new in agents.items() if belongs_to(path.name, old, [*owners, *(agents.keys() - {old})])]
        is_kept = any(not moves.get(shown, "").startswith(new) for new in new_names)
        is_in_worktree = path.is_relative_to(machine.home / "NN-worktrees") and any(old in path.parts for old in agents)
        if is_kept or (is_in_worktree and why_kept(shown, job)):
            raise RenameRefusedError(f"the names file keeps {shown} as it is, but it belongs to an agent that is renamed")
    for old, new in agents.items():
        worktree = machine.home / "NN-worktrees" / new
        # A stopped run is about to go on, and the agent may have been started under its new name since.
        if new in now and worktree.is_dir() and (old in moved or machine.old_environments(worktree, must_have_one=True)):
            refuse_unless_parked(machine, new, old)


def _changes_of_place(machine: Machine, shown: str, job: Job, matcher: NameMatcher) -> tuple[Path, str, str]:
    """The file or link, its text or target, and what that becomes."""
    of_file = shown.removesuffix(LINK_MARK)
    path = machine.path(of_file)
    text = str(path.readlink()) if shown.endswith(LINK_MARK) else path.read_bytes().decode("utf-8")
    changes, open_hits = changes_in(of_file, text, matcher, job.decisions, is_code=not shown.endswith(".md"))
    if open_hits:
        raise RenameRefusedError(f"{shown}: {open_hits[0].longer_name!r} needs a decision in the names file")
    return path, text, with_changes(text, changes)


def _change_place(machine: Machine, shown: str, job: Job, matcher: NameMatcher) -> None:
    if shown == EXPORT_CONFIG:
        if any(changes_in(shown, machine.path(shown).read_bytes().decode("utf-8"), matcher, job.decisions, is_code=True)):
            machine.by_hand.append(f"{shown} still has old names: run apply_export_config")
        return
    path, text, new_text = _changes_of_place(machine, shown, job, matcher)
    if new_text != text and shown.endswith(LINK_MARK):
        machine.link(path, new_text, before=text)
    elif new_text != text:
        machine.write(path, new_text, before=text)


def _record_agents(machine: Machine, agents: list[tuple[str, str]]) -> None:
    path = machine.home / AGENT_RENAMES
    before = _text_of(path)
    text = before or ""
    recorded = {tuple(line.split()[1:]) for line in text.splitlines()}
    if text and not text.endswith("\n"):
        text += "\n"
    lines = [f"{time.strftime('%F')} {old} {new}\n" for old, new in agents if (old, new) not in recorded]
    if lines:
        path.parent.mkdir(parents=True, exist_ok=True)
        machine.write(path, text + "".join(lines), before=before)


def rename_export_config(machine: Machine, job: Job) -> dict[str, Any]:
    """Change docs-export.json, whose retired_files keep the old paths. No exported path may be a retired one, because the export deletes those."""
    _refuse_other_home(machine, machine.journal.to_undo())
    path = machine.path(EXPORT_CONFIG)
    if why := why_kept(EXPORT_CONFIG, job):
        return {"changed": False, "steps": 0, "by_hand": [f"{EXPORT_CONFIG} keeps its old names: {why}"]}
    text = path.read_bytes().decode("utf-8")
    changes, open_hits = changes_in(EXPORT_CONFIG, text, NameMatcher(job.renames, job.files), job.decisions, is_code=True)
    if open_hits:
        raise RenameRefusedError(f"{EXPORT_CONFIG}: {open_hits[0].longer_name!r} needs a decision in the names file")
    new = with_changes(text, changes)
    config = json.loads(new)
    exported = set(json.dumps([config.get("doc_export_map"), config.get("redirect_map")], ensure_ascii=False).split('"'))
    if both := sorted(exported & set(config.get("retired_files") or [])):
        raise RenameRefusedError(f"docs-export.json would both export and delete {', '.join(both)}")
    if twice := [name for name, count in Counter(config["doc_export_map"].values()).items() if count > 1]:
        raise RenameRefusedError(f"docs-export.json would export more than one doc to {', '.join(twice)}")
    if changes:
        machine.write(path, new, before=text)
    paths = zip(json.loads(text)["doc_export_map"].values(), config["doc_export_map"].values(), strict=True)
    names = [(old.rsplit("/", 1)[-1], *new_path.rsplit("/", 1)) for old, new_path in paths if old != new_path and "/" in new_path]
    old_files = [
        f"The next export writes {folder}/{name}; if {folder}/{old_name} is still there then, delete it in the same pull request"
        for old_name, folder, name in names
        if old_name != name
    ]
    return {"changed": bool(changes), "steps": int(bool(changes)), "by_hand": old_files}


def undo_machine_step(machine: Machine, step: dict[str, Any], job: Job) -> str | None:
    """Take one step back, or say why it was left. A step whose result was changed since then is left, and the next undo tries it again.

    After a worktree or file that couldn't move back, the caller stops: with the older steps undone, an agent would have its old name and files under the new one.
    """
    if step["kind"] == SERVICES:
        _undo_services(machine, step["step"])
        return None
    try:
        problem = _take_back(machine, step, job)
    except RenameRefusedError as refusal:
        problem = str(refusal)
    if problem is None:
        machine.journal.undone(step["step"])
        machine.has_undone = True
    return problem


def _undo_services(machine: Machine, number: int) -> None:
    """This step was started before the settings changed, so it comes last. It stays in the journal while a setting is left, for the undo that takes that back."""
    others = [step for step in machine.journal.to_undo() if step["kind"] in (TEXT, MOVE, LINK, WORKTREE, ENVIRONMENT)]
    is_last = all(step.get("path") == str(machine.path(EXPORT_CONFIG)) for step in others)  # no service reads that file
    if machine.has_undone or is_last:
        machine.refresh_services()
    if is_last:
        machine.journal.undone(number)


def _take_back(machine: Machine, step: dict[str, Any], job: Job) -> str | None:
    if step["kind"] == ENVIRONMENT:
        return None  # the worktree's own step makes it anew
    if step["kind"] == TEXT:
        path = Path(step["path"])
        now = _text_of(path)
        if now == step["before"]:
            return None
        if now != step["after"] and now is not None and path == machine.path(AGENTS_CONFIG):
            text, changed_since = _config_with_old_names(now, step, job)
            _replace_file(path, text)
            if changed_since:
                machine.warnings.append(f"{path}: someone changed {', '.join(changed_since)} after the rename; look whether an old name must go back there")
            return None
        if now not in (None, step["after"]) and path == machine.home / AGENT_RENAMES:  # another rename has added or removed its own lines
            added = "".join(step["after"].splitlines(keepends=True)[len((step["before"] or "").splitlines()) :])
            if added in now:
                now = now.replace(added, "", 1)
                if now or step["before"] is not None:
                    _replace_file(path, now)
                else:
                    path.unlink()
                return None
        if now != step["after"]:
            return f"{path} was changed after the rename, so it is left as it is; its old text is in the journal"
        if step["before"] is None:
            path.unlink()
        else:
            _replace_file(path, step["before"])
        return None
    if step["kind"] == LINK:
        path = Path(step["path"])
        now = str(path.readlink()) if path.is_symlink() else None
        if now not in (step["before"], step["after"]):
            return f"the link {path} was changed after the rename, so it is left as it is"
        if now == step["after"]:
            _replace_link(path, step["before"])
        return None
    old, new = Path(step["old"]), Path(step["new"])
    is_moved = os.path.lexists(new)
    if is_moved and old.name == SESSION_RECORD_FILE_NAME and old.exists():
        machine.warnings.append(f"{old} is from after the rename, so it stays, and the agent goes on with that session; the older record is still in {new}")
        return None
    if is_moved == os.path.lexists(old):
        return f"{new} can't become {old} again: {'both are there' if is_moved else 'neither is there'}"
    if is_moved:
        if step["kind"] == WORKTREE:
            _refuse_if_owner_runs(machine, old.name, job)
            machine.command("git", "-C", machine.home / "NN", "worktree", "move", new, old)
        else:
            new.rename(old)
    if step["kind"] == WORKTREE:
        last = len(machine.journal.steps)
        machine.renew_environments(old, must_have_one=any(old.name == rename.old for rename in job.renames if rename.kind == AGENT))
        for number in range(last + 1, len(machine.journal.steps) + 1):
            machine.journal.undone(number)  # nothing of the rename is left in what the undo has just built
    return None


if __name__ == "__main__":
    sys.stderr.write("Run the tool instead: uv run python -m nn.tools.meta_tools.rename_or_move_everywhere --help\n")
    sys.exit(2)
