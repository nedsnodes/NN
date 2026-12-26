"""Run with: uv run pytest experiments/skill_evals/skill_evals_run__test.py"""

import subprocess
from pathlib import Path

import pytest

from experiments.skill_evals import skill_evals_run


def git(folder: Path, *arguments: str) -> None:
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *arguments], check=True, capture_output=True)


def write_skill(folder: Path, name: str, text: str) -> None:
    skill = folder / f"{name}/SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_text(text, encoding="utf-8")


@pytest.mark.parametrize(
    ("changed", "cases"),
    [("merge", ["M1", "M2", "M3", "M4", "M5"]), ("cold-read", ["C5", "C6", "C7"]), ("call-agent", [])],
)
def test_a_pull_request_gets_the_cases_and_the_text_of_the_skills_it_changes(tmp_path, monkeypatch, changed, cases) -> None:
    origin, clone, folder = tmp_path / "origin", tmp_path / "clone", tmp_path / "cases"
    git(tmp_path, "init", "-q", "-b", "main", str(origin))
    for name in ("merge", "cold-read", "call-agent"):
        write_skill(origin / ".agents/skills", name, "main\n")
        write_skill(folder / "out/skills/intact", name, "old\n")
    git(origin, "add", "-A")
    git(origin, "commit", "-qm", "main")
    git(tmp_path, "clone", "-q", str(origin), str(clone))
    git(origin, "switch", "-qc", "change")
    write_skill(origin / ".agents/skills", changed, "changed\n")
    git(origin, "commit", "-qam", "change")
    git(origin, "update-ref", "refs/pull/7/head", "HEAD")
    git(origin, "switch", "-q", "main")
    monkeypatch.setattr(skill_evals_run, "ROOT", clone)
    monkeypatch.setattr(skill_evals_run, "STATE", tmp_path / "state")
    monkeypatch.setattr(skill_evals_run, "CASES_FOLDER", folder)

    for _ in range(2):  # the second run uses the same results folder
        head, out, chosen = skill_evals_run.prepare_pull_request(7)
        assert chosen == cases
        assert out == tmp_path / f"state/pr7_{head[:8]}"
    if cases:
        intact = out / "data/out/skills/intact"
        assert {name: (intact / name / "SKILL.md").read_text(encoding="utf-8") for name in ("merge", "cold-read")} == {
            name: "changed\n" if name == changed else "main\n" for name in ("merge", "cold-read")
        }
    else:
        assert not out.exists()
