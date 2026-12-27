"""Rename what stands on this machine outside Git: settings, links, and each parked agent's files and worktree; and take it back.

Every step is written into the journal first. A run that stopped halfway is finished by running it again, since the steps come from what still
holds an old name.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nn.tools.meta_tools.rename_or_move_everywhere.journal import Journal
from nn.tools.meta_tools.rename_or_move_everywhere.name_matching import AGENT, GITHUB_APP, NameMatcher
from nn.tools.meta_tools.rename_or_move_everywhere.rename_or_move_everywhere import MACHINE, Job, Plan, changes_in, plan_machine, with_changes

AGENTS_CONFIG = "~/.config/nn-agents/nn-agents.json"
EXPORT_CONFIG = "~/.config/nedsnodes/docs-export.json"  # changed together with the docs, before the export
GITHUB_APPS = "~/.config/nedsnodes/github-apps/"  # changed when the user has renamed the App on GitHub
UNITS = "~/.config/systemd/user/"
LINK_MARK = " (link)"  # how plan_machine shows a link's target
AGENT_RENAMES = ".local/state/NN_logs/agent_systems/named_agents/agent_renames.txt"
RESUME_DAEMON = "nn-named-agent-resume-daemon.service"
SESSION_SUFFIXES = ("", "-park", "-quiet-park")

TEXT, MOVE, LINK, WORKTREE = "text", "move", "link", "worktree"  # the kinds of steps in the journal


class RenameRefusedError(RuntimeError):
    """The rename can't start or go on; nothing after this point was changed."""


@dataclass
class Machine:
    home: Path
    journal: Journal
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run
    is_real: bool = True  # False for a trial folder: then no service of this machine is touched
    by_hand: list[str] = field(default_factory=list)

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

    def write(self, path: Path, new: str) -> None:
        number = self.journal.start(TEXT, path=str(path), before=path.read_text(encoding="utf-8") if path.exists() else None, after=new)
        _replace_file(path, new)
        self.journal.done(number)

    def move(self, old: Path, new: Path) -> None:
        if new.exists():
            raise RenameRefusedError(f"{old} can't become {new}, which exists")
        number = self.journal.start(MOVE, old=str(old), new=str(new))
        old.rename(new)
        self.journal.done(number)

    def link(self, path: Path, target: str) -> None:
        number = self.journal.start(LINK, path=str(path), before=str(path.readlink()), after=target)
        _replace_link(path, target)
        self.journal.done(number)

    def move_worktree(self, old: Path, new: Path) -> None:
        number = self.journal.start(WORKTREE, old=str(old), new=str(new))
        self.command("git", "-C", self.home / "NN", "worktree", "move", old, new)
        self.journal.done(number)

    def renew_environment(self, worktree: Path) -> None:
        """An environment holds its folder's old path, so make it anew, and check that nn comes from the new folder."""
        if self._nn_folder(worktree) != str(worktree / "src" / "nn"):
            shutil.rmtree(worktree / ".venv", ignore_errors=True)
            self.command("uv", "sync", "--quiet", cwd=worktree)
            if self._nn_folder(worktree) != str(worktree / "src" / "nn"):
                raise RuntimeError(f"in {worktree}, nn still comes from another folder after uv sync")
        for project in self._projects_inside(worktree):  # uv sync alone would keep scripts that start Python from the old path
            environment = project / ".venv"
            activate = environment / "bin" / "activate"
            if environment.is_dir() and not (activate.exists() and f"{environment}'" in activate.read_text(encoding="utf-8")):
                shutil.rmtree(environment)
                self.command("uv", "sync", "--quiet", "--frozen", cwd=project)

    def _projects_inside(self, worktree: Path) -> list[Path]:
        """The folders below the worktree's top that have a uv.lock, and so an environment of their own."""
        locks = self.command("git", "-C", worktree, "ls-files", "-z", "--", ":(glob)*/**/uv.lock").split("\0")
        return [(worktree / lock).parent for lock in locks if lock]

    def _nn_folder(self, worktree: Path) -> str:
        python = worktree / ".venv" / "bin" / "python"
        done = self.run([str(python), "-c", "import nn; print(list(nn.__path__)[0])"], capture_output=True, text=True, check=False) if python.exists() else None
        return done.stdout.strip() if done else ""


def _replace_file(path: Path, text: str) -> None:
    real = path.resolve()
    temporary = real.with_name(f"{real.name}.rename_tmp")
    temporary.write_text(text, encoding="utf-8")
    if real.exists():
        shutil.copymode(real, temporary)
    temporary.replace(real)


def _replace_link(path: Path, target: str) -> None:
    temporary = path.with_name(f"{path.name}.rename_tmp")
    temporary.symlink_to(target)
    temporary.replace(path)


def refuse_unless_parked(machine: Machine, old: str, new: str) -> None:
    """An agent is renamed only while it is parked, with nothing uncommitted."""
    state, worktrees = machine.home / ".local/state/nn-agents", machine.home / "NN-worktrees"
    config = json.loads(machine.path(AGENTS_CONFIG).read_text(encoding="utf-8"))["agents"]
    if old in config and new in config:
        raise RenameRefusedError(f"nn-agents.json has both {old} and {new}")
    if old not in config and new not in config:
        raise RenameRefusedError(f"nn-agents.json has no agent {old}")
    for session in (f"{old}{suffix}" for suffix in SESSION_SUFFIXES):
        if machine.run(["tmux", "has-session", "-t", f"={session}"], capture_output=True, text=True, check=False).returncode == 0:
            raise RenameRefusedError(f"the tmux session {session} is running; {old} must park first")
    if (state / f"{old}-session.json").exists():
        raise RenameRefusedError(f"{old}-session.json is there, so {old} crashed or never parked; start it and let it park")
    worktree = worktrees / old
    if worktree.exists():
        if machine.command("git", "-C", worktree, "status", "--porcelain").strip():
            raise RenameRefusedError(f"{worktree} has uncommitted work")
        if branch := machine.command("git", "-C", worktree, "branch", "--show-current").strip():
            raise RenameRefusedError(f"{worktree} is on the branch {branch}; park detaches it, so find out why {old} didn't park properly")


def renamed_config(text: str, job: Job, matcher: NameMatcher) -> str:
    """nn-agents.json with the new names. An agent whose GitHub App is renamed too works without it until the user has renamed the App."""
    changes, _ = changes_in(AGENTS_CONFIG, text, matcher, job.decisions, is_code=True)
    new = with_changes(text, changes)
    config = json.loads(new)
    apps = {rename.old for rename in job.renames if rename.kind == GITHUB_APP}
    waiting = [rename.new for rename in job.renames if rename.kind == AGENT and f"nn-{rename.old.replace('_', '-')}" in apps]
    for name in waiting:
        if config["agents"].get(name, {}).get("github_app"):
            config["agents"][name]["github_app"] = False
            new = json.dumps(config, indent=2, ensure_ascii=False) + "\n"
    return new


def refuse_undo_unless_parked(machine: Machine, job: Job) -> None:
    """An agent that already runs under its new name must park before its files go back."""
    config = json.loads(machine.path(AGENTS_CONFIG).read_text(encoding="utf-8"))["agents"]
    for rename in job.renames:
        if rename.kind == AGENT and rename.new in config:
            refuse_unless_parked(machine, rename.new, rename.old)


def _config_with_old_names(now: str, step: dict[str, Any], job: Job) -> str:
    """nn-agents.json was changed after the rename, so put back only the entries of the renamed agents."""
    config = json.loads(now)
    before = json.loads(step["before"])["agents"]
    old_names = {rename.new: rename.old for rename in job.renames if rename.kind == AGENT and rename.old in before}
    config["agents"] = {old_names.get(name, name): before[old_names[name]] if name in old_names else entry for name, entry in config["agents"].items()}
    return json.dumps(config, indent=2, ensure_ascii=False) + "\n"


def files_of_new_names(machine: Machine, job: Job) -> list[str]:
    """What an agent got under its new name only, which no step of the journal can take back."""
    folders = (".config/nn-agents", ".local/state/nn-agents", ".local/state/nn-agents/claude_tmp", "NN-worktrees")
    names = [rename.new for rename in job.renames if rename.kind == AGENT]
    paths = [path for folder in folders if (machine.home / folder).is_dir() for path in sorted((machine.home / folder).iterdir())]
    return [
        f"{path} is there from the time under the new name; look whether anything in it is still needed"
        for path in paths
        if any(re.match(rf"{re.escape(name)}(?![A-Za-z0-9])(?!_[a-z]+_manager)", path.name) for name in names)
    ]


def _transient_units(machine: Machine, matcher: NameMatcher) -> list[str]:
    """Timers set with systemd-run can't be changed in place, so whoever set one must set it again."""
    folder = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "systemd" / "transient"
    if not machine.is_real or not folder.is_dir():
        return []
    return [
        f"The timer {path.stem} runs {path} with an old name; set it again with the new one"
        for path in sorted(folder.glob("nn-*.service"))
        if matcher.hits(path.read_text(encoding="utf-8"), is_code=True)
    ]


def rename_machine(machine: Machine, job: Job) -> dict[str, Any]:
    """Make every change on this machine, the agents' settings first, so that a message to an old name starts nobody in the middle."""
    matcher = NameMatcher(job.renames)
    agents = [rename for rename in job.renames if rename.kind == AGENT]
    for agent in agents:
        refuse_unless_parked(machine, agent.old, agent.new)
    plan = Plan()
    plan_machine(machine.home, job, matcher, plan)
    _refuse_unless_all_can_change(machine, plan, job, matcher)
    first_step = len(machine.journal.steps)

    config = machine.path(AGENTS_CONFIG)
    old_text = config.read_text(encoding="utf-8")
    if (new_text := renamed_config(old_text, job, matcher)) != old_text:
        machine.write(config, new_text)
        machine.services("restart", RESUME_DAEMON)

    plan = Plan()
    plan_machine(machine.home, job, matcher, plan)
    for shown in sorted({place.path for place in plan.places if place.group == MACHINE}):
        _change_place(machine, shown, job, matcher)
    machine.services("daemon-reload")
    machine.by_hand += _transient_units(machine, matcher)

    worktrees = machine.home / "NN-worktrees"
    for move in plan.machine_moves:
        old, new = machine.path(move["old"]), machine.path(move["new"])
        if move["old"].startswith(GITHUB_APPS):
            machine.by_hand.append(f"{move['old']} becomes {move['new']} once the user has renamed the GitHub App")
        elif move["old"].startswith(UNITS):
            machine.by_hand.append(f"The unit {move['old']} must be installed anew as {move['new']}, and the old one disabled")
        elif old.parent == worktrees:
            machine.move_worktree(old, new)
        else:
            machine.move(old, new)
    for agent in agents:
        if (worktrees / agent.new).exists():
            machine.renew_environment(worktrees / agent.new)
    _record_agents(machine, [(agent.old, agent.new) for agent in agents])
    return {"changed": len(machine.journal.steps) > first_step, "steps": len(machine.journal.steps) - first_step, "by_hand": machine.by_hand}


def _refuse_unless_all_can_change(machine: Machine, plan: Plan, job: Job, matcher: NameMatcher) -> None:
    """Look at every place before the first change, so that a refusal leaves everything as it was."""
    for shown in sorted({place.path for place in plan.places if place.group == MACHINE}):
        if shown != EXPORT_CONFIG and not shown.startswith(GITHUB_APPS):
            _changes_of_place(machine, shown, job, matcher)
    for move in plan.machine_moves:
        if not move["old"].startswith((GITHUB_APPS, UNITS)) and machine.path(move["new"]).exists():
            raise RenameRefusedError(f"{move['old']} can't become {move['new']}, which exists")


def _changes_of_place(machine: Machine, shown: str, job: Job, matcher: NameMatcher) -> tuple[Path, str, str]:
    """The file or link, its text or target, and what that becomes."""
    path = machine.path(shown.removesuffix(LINK_MARK))
    text = str(path.readlink()) if shown.endswith(LINK_MARK) else path.read_text(encoding="utf-8")
    changes, open_hits = changes_in(shown, text, matcher, job.decisions, is_code=not shown.endswith(".md"))
    if open_hits:
        raise RenameRefusedError(f"{shown}: {open_hits[0].longer_name!r} needs a decision in the names file")
    return path, text, with_changes(text, changes)


def _change_place(machine: Machine, shown: str, job: Job, matcher: NameMatcher) -> None:
    if shown == EXPORT_CONFIG:
        machine.by_hand.append(f"{shown} still has old names: run apply_export_config")
        return
    if shown.startswith(GITHUB_APPS):
        return  # its file name is reported with the moves
    path, text, new_text = _changes_of_place(machine, shown, job, matcher)
    if new_text != text and shown.endswith(LINK_MARK):
        machine.link(path, new_text)
    elif new_text != text:
        machine.write(path, new_text)


def _record_agents(machine: Machine, agents: list[tuple[str, str]]) -> None:
    path = machine.home / AGENT_RENAMES
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    recorded = {tuple(line.split()[1:]) for line in text.splitlines()}
    lines = [f"{time.strftime('%F')} {old} {new}\n" for old, new in agents if (old, new) not in recorded]
    if lines:
        path.parent.mkdir(parents=True, exist_ok=True)
        machine.write(path, text + "".join(lines))


def rename_export_config(machine: Machine, job: Job) -> dict[str, Any]:
    """Change docs-export.json, whose retired_files keep the old paths. No exported path may be a retired one, because the export deletes those."""
    path = machine.path(EXPORT_CONFIG)
    text = path.read_text(encoding="utf-8")
    changes, open_hits = changes_in(EXPORT_CONFIG, text, NameMatcher(job.renames), job.decisions, is_code=True)
    if open_hits:
        raise RenameRefusedError(f"{EXPORT_CONFIG}: {open_hits[0].longer_name!r} needs a decision in the names file")
    new = with_changes(text, changes)
    config = json.loads(new)
    exported = set(json.dumps([config.get("doc_export_map"), config.get("redirect_map")]).split('"'))
    if both := sorted(exported & set(config.get("retired_files") or [])):
        raise RenameRefusedError(f"docs-export.json would both export and delete {', '.join(both)}")
    if changes:
        machine.write(path, new)
    return {"changed": bool(changes), "steps": int(bool(changes)), "by_hand": []}


def undo_machine_step(machine: Machine, step: dict[str, Any], job: Job) -> str | None:
    """Take one step back, or say why it was left. A step whose result was changed since then is left."""
    if step["kind"] == TEXT:
        path = Path(step["path"])
        now = path.read_text(encoding="utf-8") if path.exists() else None
        if now == step["before"]:
            return None
        if now != step["after"] and now is not None and path == machine.path(AGENTS_CONFIG):
            _replace_file(path, _config_with_old_names(now, step, job))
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
    if new.exists() == old.exists():
        return f"{new} can't become {old} again: {'both are there' if new.exists() else 'neither is there'}"
    if new.exists():
        if step["kind"] == WORKTREE:
            machine.command("git", "-C", machine.home / "NN", "worktree", "move", new, old)
        else:
            new.rename(old)
    if step["kind"] == WORKTREE:
        machine.renew_environment(old)
    return None


def after_undo(machine: Machine) -> None:
    machine.services("daemon-reload")
    machine.services("restart", RESUME_DAEMON)


if __name__ == "__main__":
    sys.stderr.write("Run the tool instead: uv run python -m nn.tools.meta_tools.rename_or_move_everywhere --help\n")
    sys.exit(2)
