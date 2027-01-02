"""A trial home folder, checkout and set of Google Docs in which the tests run rename_or_move_everywhere. Nothing outside it can be reached."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from functools import cache
from pathlib import Path
from typing import Any

from nn.tools.meta_tools.rename_or_move_everywhere.tests.fake_nn_gdocs__common import GOOGLE_DOC, NnGdocsAnswers
from nn.tools.meta_tools.rename_or_move_everywhere.tests.warm_module__common import WarmModule

Json = dict[str, Any]

FOLDER_ID = "folder_of_nn"
AGENTS_DOC = "agents_doc"
TOOL = "nn.tools.meta_tools.rename_or_move_everywhere"
NAME = {"old": "red_car", "new": "blue_van", "kind": "name"}
AGENT = {"old": "red_car_manager", "new": "blue_van_manager", "kind": "agent"}

# The shell fakes start no other program where they needn't, because the tests call them thousands of times.
FAKE_TMUX = """#!/bin/sh
echo "tmux $*" >> "{calls}"
[ "$1" = has-session ] || exit 1
while read -r session; do
  if [ "$session" = "${{3#=}}" ]; then exit 0; fi
done < "{sessions}"
exit 1
"""
FAKE_SYSTEMCTL = """#!/bin/sh
echo "systemctl $*" >> "{calls}"
if [ -e "{on_systemctl}" ]; then . "{on_systemctl}"; fi
"""
FAKE_GH = """#!/bin/sh
echo "gh $*" >> "{calls}"
cat "{pull_requests}"
"""
FAKE_UV = """#!/bin/sh
echo "uv $* in $PWD" >> "{calls}"
if [ -e "{on_uv}" ]; then . "{on_uv}"; fi
[ -d .venv/bin ] || mkdir -p .venv/bin
printf '#!/bin/sh\\nPYTHONPATH="%s/src" exec "{python}" "$@"\\n' "$PWD" > .venv/bin/python
[ -x .venv/bin/python ] || chmod +x .venv/bin/python
echo "VIRTUAL_ENV='$PWD/.venv'" > .venv/bin/activate
"""


def git(folder: Path, *arguments: str) -> str:
    environment = {"PATH": "/usr/bin:/bin", "HOME": str(folder), "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    author = ["-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "init.defaultBranch=main"]
    done = subprocess.run(["git", "-C", str(folder), *author, *arguments], check=True, capture_output=True, text=True, env=environment)
    return done.stdout


def put(path: Path, content: str | Json | list[Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content if isinstance(content, str) else json.dumps(content, indent=2) + "\n")
    return path


def snapshot(*folders: Path) -> dict[str, str]:
    """Every file, link and folder below the folders, with its content. Git's own files and Python's caches don't count."""
    found = {}
    for folder in folders:
        for path in sorted(folder.rglob("*")):
            if {".git", "__pycache__"} & set(path.relative_to(folder).parts):
                continue
            if path.is_symlink():
                found[str(path)] = f"link to {os.readlink(path)}"
            elif path.is_dir():
                found[str(path)] = "folder"
            else:
                found[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return found


@cache
def _environment() -> dict[str, tuple[str, int]]:
    """The files that the fake uv sync makes in a project's .venv, with PROJECT for the project's folder, and their modes."""
    with tempfile.TemporaryDirectory() as made:
        folder = str(Path(made).resolve())
        script = FAKE_UV.format(calls="/dev/null", on_uv="/dev/null", python=sys.executable)
        subprocess.run(["/bin/sh", "-c", script, "uv", "sync"], cwd=folder, check=True)
        files = [path for path in (Path(folder) / ".venv").rglob("*") if path.is_file()]
        return {str(path.relative_to(Path(folder) / ".venv")): (path.read_text().replace(folder, "PROJECT"), path.stat().st_mode) for path in files}


class RenameTrial:
    """One trial: self.home and self.repo are changed by the tool, and self.docs says what the Google Docs hold."""

    def __init__(self, folder: Path, tool: WarmModule, nn_gdocs: NnGdocsAnswers) -> None:
        self.folder, self.tool = folder, tool
        self.home, self.repo, self.real_home = folder / "home", folder / "repo", folder / "real_home"
        self.names_file, self.journal = folder / "names.json", folder / "journal"
        self.plan_file, self.docs_file = folder / "plan.json", folder / "docs.json"
        self.calls, self.sessions = folder / "calls.txt", folder / "sessions.txt"
        self.on_uv, self.pull_requests = folder / "on_uv.sh", folder / "pull_requests.json"
        self.on_systemctl = folder / "on_systemctl.sh"
        self.variables: dict[str, str] = {}  # more of the environment
        self.docs_state, self.programs = folder / "google_docs.json", folder / "programs"
        for path in (self.home, self.repo, self.real_home):
            path.mkdir()
        for path in (self.calls, self.sessions):
            path.write_text("")
        put(self.pull_requests, [])
        paths = {
            "calls": self.calls,
            "sessions": self.sessions,
            "pull_requests": self.pull_requests,
            "on_uv": self.on_uv,
            "on_systemctl": self.on_systemctl,
            "python": sys.executable,
        }
        fakes = {"tmux": FAKE_TMUX, "systemctl": FAKE_SYSTEMCTL, "gh": FAKE_GH, "uv": FAKE_UV}
        texts = {name: text.format(**paths) for name, text in fakes.items()}
        for name, text in texts.items():
            put(self.programs / name, text).chmod(0o755)
        nn_gdocs.write_program(self.programs / "nn-gdocs", self.docs_state, self.journal)
        self.write_names([NAME])
        self.save_docs(
            {
                "docs": {},
                "folders": {},
                "writes": [],
                "fail_at": 0,
                "fail_after_the_change": False,
                "fail_as": "error",
                "changed_before_a_write": {},
                "not_found_by_search": [],
                "frozen": {},  # the ID of each frozen doc -> its page's file, or null
                "refused_changes": {},
                "accounts": [],
            }
        )
        self.write_export_config({AGENTS_DOC: "AGENTS.md"})

    # What the tool reads

    def write_names(self, names: list[Json], **fields: Any) -> None:
        put(self.names_file, {"names": names, **fields})

    def write_export_config(self, doc_export_map: dict[str, str], **fields: Any) -> Path:
        return put(self.export_config, {"doc_export_map": doc_export_map, **fields})

    @property
    def export_config(self) -> Path:
        return self.home / ".config/nedsnodes/docs-export.json"

    def commit(self, files: dict[str, str]) -> None:
        """Make self.repo a Git checkout of these files."""
        for name, text in files.items():
            put(self.repo / name, text)
        if not (self.repo / ".git").exists():
            git(self.repo, "init")
        git(self.repo, "add", "--all")
        git(self.repo, "commit", "--message", "files")

    # The Google Docs

    def save_docs(self, state: Json) -> None:
        put(self.docs_state, state)

    @property
    def docs(self) -> Json:
        state: Json = json.loads(self.docs_state.read_text())
        return state

    def add_doc(self, doc_id: str, title: str, *tabs: Any, suggest: bool = False, folder: str = "NN", links: list[tuple[str, str]] | None = None) -> None:
        """A doc whose tabs are texts, or lists of runs as fake_nn_gdocs__common describes them. links gives words of the first tab's text an address."""
        state = self.docs
        runs = {f"t.{number}": [[tab, "plain", None]] if isinstance(tab, str) else tab for number, tab in enumerate(tabs)}
        for words, address in links or []:
            at, text = next((n, run[0]) for n, run in enumerate(runs["t.0"]) if run[2] is None and words in run[0])
            before, after = text.split(words, 1)
            parts = [[before, "plain", None], [words, "plain", address], [after, "plain", None]]
            runs["t.0"][at : at + 1] = [run for run in parts if run[0]]
        state["docs"][doc_id] = {"title": title, "folder": folder, "mime_type": GOOGLE_DOC, "suggest": suggest, "tabs": runs}
        self.save_docs(state)

    def change_docs(self, **fields: Any) -> None:
        self.save_docs(self.docs | fields)

    def text(self, doc_id: str, tab: str = "t.0") -> str:
        """The tab's text, with what is pending deletion as {-WORDS} and what is only suggested as {+WORDS}."""
        shown = {"plain": "%s", "deleted": "{-%s}", "inserted": "{+%s}"}
        return "".join(shown[state] % text for text, state, _ in self.docs["docs"][doc_id]["tabs"][tab])

    def links(self, doc_id: str) -> list[tuple[str, str]]:
        """The words and the address of each link in the first tab."""
        return [(text, address) for text, _, address in self.docs["docs"][doc_id]["tabs"]["t.0"] if address]

    def set_text(self, doc_id: str, *runs: Any) -> None:
        """Give the first tab this text, or these runs."""
        state = self.docs
        state["docs"][doc_id]["tabs"]["t.0"] = [[run, "plain", None] if isinstance(run, str) else run for run in runs]
        self.save_docs(state)

    def title(self, doc_id: str) -> str:
        state = self.docs
        title: str = (state["docs"].get(doc_id) or state["folders"][doc_id])["title"]
        return title

    def contents(self) -> Json:
        """What a reader finds in Drive: the titles, texts and links."""
        state = self.docs
        docs = {doc_id: [doc["title"], doc["tabs"]] for doc_id, doc in state["docs"].items()}
        return {"docs": docs, "folders": state["folders"]}

    @property
    def written(self) -> set[str]:
        """The IDs of the docs and folders that got a write."""
        return {write["target"] for write in self.docs["writes"]}

    # Agents

    def uv_does(self, script: str) -> None:
        """What the fake uv does first, in shell. It runs in the folder that uv runs in."""
        self.on_uv.write_text(script + "\n")

    def add_agents(self, *names: str) -> None:
        """Parked agents, each with an entry, files of its own and a worktree of home/NN, which holds two uv projects, one with a .venv."""
        checkout = self.home / "NN"
        if not checkout.exists():
            put(checkout / "src/nn/__init__.py", "")
            put(checkout / "projects/used/uv.lock", "")
            put(checkout / "projects/unused/uv.lock", "")
            put(checkout / ".gitignore", ".venv/\n__pycache__/\n.claude/settings.local.json\n")
            git(checkout, "init")
            git(checkout, "add", "--all")
            git(checkout, "commit", "--message", "files")
        config = json.loads(self.agents_file.read_text()) if self.agents_file.exists() else {"agents": {}}
        for name in names:
            config["agents"][name] = {"github_account": "nn-claude", "harness": "claude", "note": f"entry {len(config['agents'])}"}
            put(self.agents_file.with_name(f"{name}__instructions.md"), f"You are {name}.\n")
            put(self.state_folder / name / "notes.txt", "a note\n")
            put(self.state_folder / f"{name}_sessions.jsonl", '{"session": 1}\n')
            self.add_worktree(name)
        put(self.agents_file, config)
        self.calls.write_text("")

    def add_worktree(self, name: str) -> Path:
        """A worktree of home/NN, in which the checkout and one of its two projects have a .venv."""
        worktree = self.home / "NN-worktrees" / name
        git(self.home / "NN", "worktree", "add", "--detach", str(worktree))
        put(worktree / ".claude/settings.local.json", {"folder": str(worktree)})
        for project in (worktree, worktree / "projects/used"):
            for file, (text, mode) in _environment().items():
                put(project / ".venv" / file, text.replace("PROJECT", str(project))).chmod(mode)
        return worktree

    @property
    def agents_file(self) -> Path:
        return self.home / ".config/nn-agents/nn-agents.json"

    @property
    def state_folder(self) -> Path:
        return self.home / ".local/state/nn-agents"

    @property
    def agent_renames(self) -> Path:
        return self.home / ".local/state/NN_logs/agent_systems/named_agents/agent_renames.txt"

    # Running the tool

    def command(self, action: str, *options: str, home_option: bool = True) -> subprocess.CompletedProcess[str]:
        """Run one action. Without home_option, HOME itself is the trial home."""
        used = [*options, "--repo", str(self.repo)]
        if action in ("plan", "check"):
            used += ["--plan_file", str(self.plan_file)]
        elif action != "apply_repo":
            used += ["--journal", str(self.journal)]
        if home_option:
            used += ["--home", str(self.home)]
        return self.raw_command(action, str(self.names_file), *used, home=self.real_home if home_option else self.home)

    def raw_command(self, *arguments: str, home: Path, stdin: str = "", new_python: bool = False) -> subprocess.CompletedProcess[str]:
        """Run the tool with these arguments. With new_python, Python starts anew, as it does for a user, which takes 0.12 seconds longer."""
        environment = {
            "PATH": f"{self.programs}:/usr/bin:/bin",
            "HOME": str(home),
            "XDG_RUNTIME_DIR": str(self.folder),
            "NN_GDOCS_BIN": str(self.programs / "nn-gdocs"),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "NN_GDOCS_ACCOUNT": "claude",
            **self.variables,
            "PYTEST_VERSION": "trial",  # program_run_log__common then writes nothing into HOME
        }
        before = snapshot(self.real_home)
        if new_python:
            command = [sys.executable, "-m", TOOL, *arguments]
            done = subprocess.run(command, check=False, cwd=self.repo, env=environment, input=stdin, capture_output=True, text=True, timeout=60)
        else:
            done = self.tool.run(list(arguments), folder=self.repo, environment=environment, stdin=stdin)
        assert snapshot(self.real_home) == before, "the tool wrote to HOME although --home names another folder"
        return done

    def run(self, action: str, *options: str, exit_code: int | None = 0, home_option: bool = True) -> Json:
        """Run one action and give its JSON."""
        done = self.command(action, *options, home_option=home_option)
        assert exit_code in (None, done.returncode), f"exit {done.returncode}\n{done.stdout[-3000:]}\n{done.stderr[-600:]}"
        result: Json = json.loads(done.stdout)
        return result

    def titles(self, docs: str = "all", *options: str, exit_code: int | None = 0) -> Json:
        return self.run("apply_titles", "--docs", docs, "--folder", FOLDER_ID, *options, exit_code=exit_code)

    def texts(self, docs: str = "all", *options: str, exit_code: int | None = 0) -> Json:
        return self.run("apply_text", "--docs", docs, *options, exit_code=exit_code)
