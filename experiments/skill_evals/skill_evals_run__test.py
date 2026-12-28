"""Run with: uv run pytest experiments/skill_evals/skill_evals_run__test.py"""

import shlex
import shutil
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


def set_up_pull_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: str) -> None:
    """Pull request 7 changes one skill; the stored cases hold an older text of every skill."""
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


@pytest.mark.parametrize(
    ("changed", "cases"),
    [("merge", ["M2", "M3", "M4", "M5"]), ("cold-read", ["C5", "C6", "C7"]), ("call-agent", [])],
)
def test_a_pull_request_gets_the_cases_and_the_text_of_the_skills_it_changes(tmp_path, monkeypatch, changed, cases) -> None:
    set_up_pull_request(tmp_path, monkeypatch, changed)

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


def test_a_second_run_never_shows_a_reader_an_old_or_missing_skill_text(tmp_path, monkeypatch) -> None:
    set_up_pull_request(tmp_path, monkeypatch, "merge")
    _, out, _ = skill_evals_run.prepare_pull_request(7)

    # From here on, git first notes what a reader of the results folder would see, each time it is asked for a skill's text.
    seen, programs = tmp_path / "seen", tmp_path / "programs"
    programs.mkdir()
    stand_in = programs / "git"
    skill_text = shlex.quote(str(out / "data/out/skills/intact/merge/SKILL.md"))
    stand_in.write_text(
        f"""#!/bin/bash
case "$*" in
  *show*:*/SKILL.md*) {{ cat {skill_text} 2>/dev/null || echo missing; }} >> {shlex.quote(str(seen))} ;;
esac
exec {shlex.quote(str(shutil.which("git")))} "$@"
""",
        encoding="utf-8",
    )
    stand_in.chmod(0o755)
    monkeypatch.setenv("PATH", str(programs), prepend=":")

    assert skill_evals_run.prepare_pull_request(7)[1] == out
    assert set(seen.read_text(encoding="utf-8").splitlines()) == {"changed"}
    assert (out / "data/out/skills/intact/merge/SKILL.md").read_text(encoding="utf-8") == "changed\n"


@pytest.mark.parametrize(("outcome", "kept"), [("right", False), ("check by hand", True)])
def test_a_judged_run_loses_only_its_checkouts_and_a_run_to_check_by_hand_loses_nothing(tmp_path, monkeypatch, outcome, kept) -> None:
    checkouts = ["home/NN/a", "home/NN-worktrees/agent/a", "home/setup/a", "origin/a"]
    evidence = ["transcript.jsonl", "record.txt", "state/doc.json", "home/.gitconfig"]
    for name in checkouts + evidence:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("text", encoding="utf-8")
    monkeypatch.setattr(skill_evals_run, "claude_token", lambda: "token")
    monkeypatch.setattr(skill_evals_run, "run_agent", lambda *_: ([], 1.0))
    monkeypatch.setattr(skill_evals_run, "score_run", lambda *_: {"outcome": outcome, "why": ""})

    skill_evals_run.run_and_score(tmp_path, "/", "M3", "intact", [])

    assert [name for name in checkouts if (tmp_path / name).exists()] == (checkouts if kept else [])
    assert all((tmp_path / name).exists() for name in [*evidence, "result.json"])
