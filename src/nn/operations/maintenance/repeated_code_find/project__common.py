"""The projects whose code is searched for repeats: NN, and those in projects.json, a file of ned-box, because they may be private."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from nn.common.json_file__common import read_JSON_file

STATE_FOLDER = Path(".local/state/nn-agents/maintenance_manager/repeated_code_find")  # in the home folder
PROJECTS_FILE = STATE_FOLDER / "projects.json"
NN = "NN"
WHAT_TO_DO = 'It must hold {"PROJECT": {"repo": PATH, "typescript": PATH of its TypeScript package, or null, "judge": AGENT}}.'


class ProjectError(Exception):
    """The project can't be searched; the message says why and what to do."""


@dataclass(frozen=True)
class Project:
    name: str
    repo: Path
    records: Path  # the folder of its verdicts
    typescript: Path | None = None  # without it, its JavaScript and TypeScript files aren't searched
    judge: str | None = None  # the agent that judges its repeats; None for NN, where two agents do

    def find_record_file(self, *, tests: bool) -> Path:
        return self.records / ("tests.jsonl" if tests else "code.jsonl")


def list_projects(home: Path) -> dict[str, Project]:
    """The projects by name, NN first."""
    projects = {NN: Project(NN, home / NN, home / STATE_FOLDER)}
    file = home / PROJECTS_FILE
    if not file.exists():
        return projects
    for name, fields in read_JSON_file(file, dict, WHAT_TO_DO).items():
        try:
            repo, typescript, judge = home / fields["repo"], fields["typescript"], fields["judge"]
        except (KeyError, TypeError) as error:
            raise ProjectError(f"{file} isn't right for {name} ({type(error).__name__}: {error}). {WHAT_TO_DO}") from error
        projects[name] = Project(name, repo, home / STATE_FOLDER / "projects" / name, repo / typescript if typescript else None, judge)
    return projects


def find_project(home: Path, name: str) -> Project:
    projects = list_projects(home)
    if name not in projects:
        raise ProjectError(f"no project {name}. There are: {', '.join(projects)}. Others are added in {home / PROJECTS_FILE}. {WHAT_TO_DO}")
    return projects[name]


if __name__ == "__main__":
    print("repeated_code_find: Run the package instead: uv run python -m nn.operations.maintenance.repeated_code_find", file=sys.stderr)
    sys.exit(2)
