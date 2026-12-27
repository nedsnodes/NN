"""check_changes: which mistakes of a commit it finds, which it leaves to others, and what it reads."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from nn.PIA.directory_structure.path_rules.path_rules import GLOSSARY, ROSTER
from nn.tools.changed_files_check.__main__ import main
from nn.tools.changed_files_check.check_changes import check_changes
from nn.tools.changed_files_check.findings_log import read_lines
from nn.tools.changed_files_check.judging import EXPORT_MAPS
from nn.tools.changed_files_check.rule_sets import RULE_SETS, RuleSet
from nn.tools.changed_files_check.worktree_files import GitFiles

TOOLS = "src/nn/tools"


class Repo:
    def __init__(self, folder: Path):
        self.folder = folder
        self.home = folder.parent

    def git(self, *arguments: str) -> None:
        subprocess.run(["git", "-C", str(self.folder), "-c", "user.name=x", "-c", "user.email=x@example.com", *arguments], check=True, capture_output=True)

    def write(self, path: str, text: str = "x\n") -> Path:
        file = self.folder / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        return file

    def commit(self) -> None:
        self.git("add", ".")
        self.git("commit", "--quiet", "--message", "x")


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    repo = Repo(tmp_path / "repo")
    repo.write(GLOSSARY, "| `__test` | A test. |\n| `__HLD` | A design. |\n")
    repo.write(ROSTER, "| `tools_manager` | Tools. |\n")
    repo.write(f"{TOOLS}/old-name.py", "one\ntwo\nthree\n")
    repo.git("init", "--quiet", "--template=")
    repo.commit()
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    return repo


@pytest.fixture
def check(repo: Repo, capsys: pytest.CaptureFixture[str]):
    def run(*arguments: str) -> tuple[int, dict]:
        code = main(["check_changes", *(arguments or ("--staged",))], repo.folder, repo.home)
        return code, json.loads(capsys.readouterr().out)

    return run


def test_a_staged_new_file_with_a_wrong_name_is_found_and_logged(repo: Repo, check) -> None:
    repo.write(f"{TOOLS}/sort-lines.py")
    assert check()[0] == 0  # not staged yet
    repo.git("add", ".")
    code, output = check()
    assert (code, output["output_state"]) == (1, "findings")
    [finding] = output["findings"]
    assert (finding["path"], finding["rule"], finding["right_path"]) == (f"{TOOLS}/sort-lines.py", "path_rules.file_name", f"{TOOLS}/sort_lines.py")
    text = "\n".join(output["reasons"])
    assert "git -C" in text and "keep_file" in text and "tell directory_structure_manager" in text
    check()
    assert len({line["id"] for line in read_lines(repo.home)}) == 1 and len(read_lines(repo.home)) == 2
    repo.commit()
    assert check()[0] == 0 and check("--base", "HEAD^")[0] == 1 and len(read_lines(repo.home)) == 2


def test_only_mistakes_that_the_commit_makes_count(repo: Repo, check) -> None:
    repo.write(f"{TOOLS}/old-name.py", "one\ntwo\nfour\n")
    repo.git("add", ".")
    assert check()[0] == 0
    (repo.folder / "src/nn/pages").mkdir()
    repo.git("mv", f"{TOOLS}/old-name.py", "src/nn/pages/old-name.py")
    assert check()[0] == 0  # it had the same mistake at its old path
    repo.git("mv", "src/nn/pages/old-name.py", "src/nn/pages/old-name__test.py")
    code, output = check()
    assert code == 1 and [finding["rule"] for finding in output["findings"]] == ["path_rules.tests_folder"]


def test_it_reads_the_index_that_git_names_and_not_the_folder(repo: Repo, check, monkeypatch: pytest.MonkeyPatch) -> None:
    file = repo.write(f"{TOOLS}/sort-lines.py")
    other_index = repo.home / "other-index"
    monkeypatch.setenv("GIT_INDEX_FILE", str(other_index))
    repo.git("add", ".")
    file.unlink()
    assert check()[0] == 1
    monkeypatch.delenv("GIT_INDEX_FILE")
    assert check()[0] == 0


def test_a_committed_reason_answers_the_finding_until_the_file_goes(repo: Repo, check, capsys: pytest.CaptureFixture[str]) -> None:
    repo.write(f"{TOOLS}/sort-lines.py")
    assert main(["keep_file", f"{TOOLS}/sort-lines.py", "--reason", "A tool needs it."], repo.folder, repo.home) == 0
    kept_file = json.loads(capsys.readouterr().out)["kept_file"]
    repo.git("add", f"{TOOLS}/sort-lines.py")
    assert check()[0] == 1  # the reason isn't staged yet
    repo.git("add", ".")
    assert check()[0] == 0
    repo.commit()
    repo.git("rm", "--quiet", f"{TOOLS}/sort-lines.py")
    code, output = check()
    assert code == 1 and [(finding["path"], finding["rule"]) for finding in output["findings"]] == [(kept_file, "changed_files_check.left_reason")]
    repo.git("rm", "--quiet", kept_file)
    assert check()[0] == 0


def test_a_damaged_reason_answers_nothing(repo: Repo, check) -> None:
    repo.write(f"{TOOLS}/sort-lines.py")
    repo.write(f"src/nn/tools/changed_files_check/kept_files/{TOOLS}/sort-lines.py.json", "[]")
    repo.git("add", ".")
    assert check()[0] == 1


def test_nothing_is_judged_while_a_merge_is_unfinished(repo: Repo, check) -> None:
    repo.write(f"{TOOLS}/sort-lines.py")
    repo.git("add", ".")
    (repo.folder / ".git/MERGE_HEAD").write_text("0" * 40)
    assert check() == (0, {"output_state": "passed", "findings": [], "warnings": [], "reasons": []})


def test_an_export_of_a_google_doc_is_not_told_to_move(repo: Repo, check) -> None:
    repo.write(f"{TOOLS}/sort__judge__HLD.md")
    repo.write(EXPORT_MAPS[0], json.dumps({f"{TOOLS}/sort__judge__HLD.md": "doc"}))
    repo.git("add", ".")
    text = "\n".join(check()[1]["reasons"])
    assert "ask prose_info_manager" in text and "git -C" not in text


def test_it_says_when_it_cant_tell(repo: Repo, check) -> None:
    repo.write(f"{TOOLS}/sort_lines.py")
    repo.git("add", ".")
    repo.git("update-ref", "-d", "refs/remotes/origin/main")
    code, output = check()
    assert (code, output["output_state"]) == (2, "error") and "path_rules didn't judge" in output["warnings"][0]
    assert check("--base", "no-such-commit")[1]["output_state"] == "error"


def test_one_broken_rule_set_is_a_warning(repo: Repo) -> None:

    repo.write(f"{TOOLS}/sort-lines.py")
    repo.git("add", ".")
    output, _ = check_changes(repo.folder, "HEAD", "", (RuleSet("gone", "nn.no_such_module", "maker", frozenset({"commit"})), *RULE_SETS))
    assert output["output_state"] == "findings" and "gone didn't judge" in output["warnings"][0]


@pytest.mark.parametrize("commit", ["", "HEAD"])
def test_git_files_reads_what_git_has(repo: Repo, commit: str) -> None:
    repo.write(f"{TOOLS}/old-name.py", "only on disk\n")
    files = GitFiles(repo.folder, commit)
    assert files.read(f"{TOOLS}/old-name.py") == "one\ntwo\nthree\n" and files.read(f"{TOOLS}/gone.py") is None and files.read(TOOLS) is None
    assert files.exists(TOOLS) and files.exists(f"{TOOLS}/old-name.py") and not files.exists(f"{TOOLS}/old") and not files.exists(f"{TOOLS}/gone.py")
    assert files.read_on_main(f"{TOOLS}/gone.py") is None and files.read_on_main(ROSTER).startswith("| `tools_manager`")
