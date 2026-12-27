"""check_changes: which mistakes of a commit it finds, which it leaves to others, and what it reads."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from nn.pinfo.directory_structure.path_rules.path_rules import GLOSSARY, ROSTER
from nn.tools.changed_files_check.__main__ import main
from nn.tools.changed_files_check.check_changes import check_changes
from nn.tools.changed_files_check.findings_log import read_lines
from nn.tools.changed_files_check.judging import EXPORT_MAPS
from nn.tools.changed_files_check.rule_sets import RULE_SETS, RuleSet
from nn.tools.changed_files_check.worktree_files import GitFiles, WorktreeFiles

TOOLS = "src/nn/tools"
GATE_COMMANDS = Path(__file__).parents[3] / "design_to_main/merge/pull_request_merge/pull_request_combined_test__commands.json"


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
    assert "ID of the finding" in text and "with the ID" in text
    repo.commit()
    code, output = check("--base", "HEAD^")
    assert code == 1 and "ID" not in "\n".join(output["reasons"])  # the merge gate logs nothing
    assert check()[0] == 0 and len(read_lines(repo.home)) == 2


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
    text = "\n".join(output["reasons"])
    assert f"rm --cached -- {kept_file}" in text and "keep_file" in text and "--reason" not in text and "move it yourself" not in text
    assert all(line["rule"] != "changed_files_check.left_reason" for line in read_lines(repo.home))
    repo.git("rm", "--quiet", kept_file)
    assert check()[0] == 0


def test_a_reason_that_is_staged_without_its_file_can_be_taken_out_as_the_message_says(repo: Repo, check, capsys: pytest.CaptureFixture[str]) -> None:
    repo.write(f"{TOOLS}/sort-lines.py")
    main(["keep_file", f"{TOOLS}/sort-lines.py", "--reason", "A tool needs it."], repo.folder, repo.home)
    capsys.readouterr()
    repo.git("add", "src/nn/tools/changed_files_check")
    text = "\n".join(check()[1]["reasons"])
    assert f"If you forgot to stage {TOOLS}/sort-lines.py, stage it" in text
    command = text.split("then delete the file: ")[1].split(". If the file")[0]
    subprocess.run(["bash", "-c", command], cwd=repo.home, check=True, capture_output=True)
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
    for base in ("no-such-commit", "", "--stat"):
        assert check(f"--base={base}")[1]["output_state"] == "error"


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


# What a commit holds


def _found(output: dict) -> set[tuple[str, str]]:
    return {(finding["path"], finding["rule"].rpartition(".")[2]) for finding in output["findings"]}


def _files(folder: Path) -> dict[str, bytes]:
    """The text of each file below the folder, Git's own too."""
    return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def test_what_is_staged_counts_when_the_folder_has_something_else(repo: Repo, check) -> None:
    repo.write(f"{TOOLS}/sort-lines.py")
    repo.git("add", ".")
    (repo.folder / TOOLS / "sort-lines.py").rename(repo.folder / TOOLS / "sort_lines.py")
    assert _found(check()[1]) == {(f"{TOOLS}/sort-lines.py", "file_name")}
    repo.git("add", "--all")
    repo.write(f"{TOOLS}/join-lines.py")
    assert check()[0] == 0


@pytest.mark.parametrize("arguments", [["right_one.py"], ["wrong-one.py"], ["--all"]], ids=["right_file", "wrong_file", "all"])
@pytest.mark.parametrize("linked", [False, True], ids=["checkout", "worktree"])
def test_gits_hook_judges_only_what_the_commit_takes(repo: Repo, tmp_path: Path, arguments: list[str], *, linked: bool) -> None:
    """With git commit FILE, Git names a temporary index, and the real one holds the other staged file too."""
    folder = repo.folder
    if linked:
        folder = tmp_path / "NN-worktrees/tools_manager"
        repo.git("worktree", "add", "--quiet", "-b", "tools_manager/task", str(folder))
    hook = repo.write(".git/hooks/pre-commit", f'#!/bin/sh\nexec "{sys.executable}" -m nn.tools.changed_files_check check_changes --staged\n')
    hook.chmod(0o755)
    for name in ("right_one.py", "wrong-one.py"):
        (folder / TOOLS / name).write_text("x\n")
    command = ["git", "-C", str(folder / TOOLS), "-c", "user.name=x", "-c", "user.email=x@example.com"]
    subprocess.run([*command, "add", "."], check=True)
    environment = os.environ | {"HOME": str(repo.home), "GIT_CONFIG_NOSYSTEM": "1"}
    done = subprocess.run([*command, "commit", "--quiet", "--message", "x", *arguments], capture_output=True, text=True, env=environment, check=False)
    assert (done.returncode == 0) is (arguments == ["right_one.py"]), done.stderr
    assert ("wrong_one.py" in done.stdout + done.stderr) is (arguments != ["right_one.py"])


@pytest.mark.parametrize(("lines_changed", "passes"), [(1, True), (20, False)], ids=["edited", "rewritten"])
def test_a_renamed_file_keeps_its_old_mistakes_only_while_it_is_the_same_file(repo: Repo, check, lines_changed: int, *, passes: bool) -> None:
    lines = [f"line {number}\n" for number in range(20)]
    repo.write(f"{TOOLS}/older-name.py", "".join(lines))
    repo.commit()
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    repo.git("config", "diff.renames", "false")  # the user's own settings must not matter
    repo.git("mv", f"{TOOLS}/older-name.py", f"{TOOLS}/newer-name.py")
    repo.write(f"{TOOLS}/newer-name.py", "".join(["another text here\n"] * lines_changed + lines[lines_changed:]))
    repo.git("add", ".")
    assert (check()[0] == 0) is passes


STRANGE_NAMES = ["sort lines's.py", 'sort-"lines".py', "s\u00f6rt-lines.py", "-sort-lines.py", "sort-\nlines.py", ":(glob)sort-lines.py", "sort-\tlines.py"]


@pytest.mark.parametrize("how", ["--staged", "--base"])
def test_strange_names_are_found_as_they_are(repo: Repo, check, how: str) -> None:
    for name in STRANGE_NAMES:
        repo.write(f"{TOOLS}/{name}")
    repo.git("add", ".")
    if how == "--base":
        repo.commit()
    code, output = check(*(["--staged"] if how == "--staged" else ["--base", "HEAD^"]))
    assert code == 1
    assert {finding["path"] for finding in output["findings"]} == {f"{TOOLS}/{name}" for name in STRANGE_NAMES}


def test_a_name_that_is_no_text_stops_nothing(repo: Repo) -> None:
    Path(os.fsdecode(os.fsencode(repo.folder / TOOLS) + b"/caf\xe9-lines.py")).write_text("x\n")
    repo.write(f"{TOOLS}/sort-lines.py")
    repo.git("add", ".")
    environment = os.environ | {"HOME": str(repo.home)}
    command = [sys.executable, "-m", "nn.tools.changed_files_check", "check_changes", "--staged"]  # pytest's own stderr refuses such a name
    done = subprocess.run(command, cwd=repo.folder, env=environment, capture_output=True, text=True, check=False)
    assert done.returncode == 1
    assert (f"{TOOLS}/sort-lines.py", "file_name") in _found(json.loads(done.stdout))


def test_links_folders_of_other_repos_and_empty_entries_stop_nothing(repo: Repo, check) -> None:
    (repo.folder / TOOLS / "a_link").symlink_to("nowhere")
    repo.git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},src/nn/another_repo")
    repo.write(f"{TOOLS}/planned-lines.py")
    repo.git("add", f"{TOOLS}/a_link")
    repo.git("add", "--intent-to-add", f"{TOOLS}/planned-lines.py")
    assert check()[0] in (0, 1)
    repo.write(f"{TOOLS}/sort-lines.py")
    repo.git("add", f"{TOOLS}/sort-lines.py")
    code, output = check()
    assert code == 1
    assert (f"{TOOLS}/sort-lines.py", "file_name") in _found(output)


def test_base_judges_all_commits_since_and_only_what_head_has(repo: Repo, check) -> None:
    repo.git("tag", "start")
    for name in ("first-one.py", "second-one.py", "gone-again.py"):
        repo.write(f"{TOOLS}/{name}")
        repo.commit()
    repo.git("rm", "--quiet", f"{TOOLS}/gone-again.py")
    repo.commit()
    repo.write(f"{TOOLS}/not-committed.py")
    repo.git("add", ".")
    assert _found(check("--base", "start")[1]) == {(f"{TOOLS}/first-one.py", "file_name"), (f"{TOOLS}/second-one.py", "file_name")}


def test_base_of_a_merge_judges_what_the_branch_brings(repo: Repo, check) -> None:
    repo.git("switch", "--quiet", "--create", "work")
    repo.write(f"{TOOLS}/from-the-branch.py")
    repo.commit()
    repo.git("switch", "--quiet", "-")
    repo.write(f"{TOOLS}/from-main.py")
    repo.commit()
    repo.git("merge", "--quiet", "--no-edit", "work")
    assert _found(check("--base", "HEAD^")[1]) == {(f"{TOOLS}/from-the-branch.py", "file_name")}


@pytest.mark.parametrize("how", ["--staged", "--base"])
def test_it_changes_no_file_and_only_staged_writes_to_the_log(repo: Repo, check, how: str) -> None:
    repo.write(f"{TOOLS}/sort-lines.py")
    repo.git("add", ".")
    if how == "--base":
        repo.commit()
    before = _files(repo.home)
    assert check(*(["--staged"] if how == "--staged" else ["--base", "HEAD^"]))[0] == 1
    changed = {path for path, text in _files(repo.home).items() if before.get(path) != text}
    assert all(path.startswith(".local/state/NN_logs/tools/changed_files_check/") for path in changed)
    assert bool(changed) is (how == "--staged")


def test_a_log_that_cannot_be_written_hides_no_finding(repo: Repo, check) -> None:
    (repo.home / ".local").write_text("in the way\n")
    repo.write(f"{TOOLS}/sort-lines.py")
    repo.git("add", ".")
    code, output = check()
    assert (code, output["output_state"]) == (1, "findings")


@pytest.mark.parametrize("command", ["merge", "rebase", "cherry-pick", "revert"])
def test_nothing_is_refused_while_a_conflict_is_resolved(repo: Repo, check, command: str) -> None:
    path = f"{TOOLS}/lines.txt"
    repo.write(path, "one\n")
    repo.commit()
    repo.git("branch", "work")
    repo.write(path, "two\n")
    repo.commit()
    if command != "revert":
        repo.git("switch", "--quiet", "work")
        repo.write(path, "three\n")
        repo.commit()
        repo.git("branch", "base", "HEAD")
    else:
        repo.write(path, "three\n")
        repo.commit()
    target = {"merge": "main", "rebase": "main", "cherry-pick": "main", "revert": "HEAD^"}[command]
    names = [branch for branch in ("main", "master") if (repo.folder / ".git/refs/heads" / branch).exists()]
    with pytest.raises(subprocess.CalledProcessError):
        repo.git(command, *(["--no-edit"] if command in ("merge", "revert") else []), names[0] if target == "main" else target)
    repo.write(f"{TOOLS}/sort-lines.py")
    repo.git("add", ".")
    assert check()[0] == 0


# Reasons


def test_a_reason_holds_for_its_rules_only(repo: Repo, check, capsys: pytest.CaptureFixture[str]) -> None:
    path = f"{TOOLS}/sort-lines.py"
    repo.write(path)
    assert main(["keep_file", path, "--reason", "A tool needs it."], repo.folder, repo.home) == 0
    capsys.readouterr()
    [kept] = (repo.folder / "src/nn/tools/changed_files_check/kept_files").rglob("*.json")
    said = json.loads(kept.read_text())
    assert said["rules"] == ["path_rules.file_name"]
    check_output = kept.read_text()
    kept.write_text(check_output.replace("path_rules.file_name", "path_rules.another_rule"))
    repo.git("add", ".")
    assert _found(check()[1]) >= {(path, "file_name")}
    kept.write_text(check_output)
    repo.git("add", ".")
    assert check()[0] == 0


@pytest.mark.parametrize("how", ["--staged", "--base"])
def test_a_reason_goes_with_its_file(repo: Repo, check, capsys: pytest.CaptureFixture[str], how: str) -> None:
    path = f"{TOOLS}/sort-lines.py"
    repo.write(path)
    main(["keep_file", path, "--reason", "A tool needs it."], repo.folder, repo.home)
    capsys.readouterr()
    repo.commit()
    repo.git("mv", path, f"{TOOLS}/sort_lines.py")
    if how == "--base":
        repo.commit()
    code, output = check(*(["--staged"] if how == "--staged" else ["--base", "HEAD^"]))
    assert code == 1
    assert {rule for _, rule in _found(output)} == {"left_reason"}


# Rule sets that fail


@pytest.fixture
def make_rules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Makes a rule set for the commit check, whose judge has the body given."""
    monkeypatch.syspath_prepend(tmp_path)

    def make(name: str, body: str) -> RuleSet:
        lines = [
            "import os",
            "import sys",
            "from nn.tools.changed_files_check.rule_set_types import Finding",
            "",
            "def judge(changes, file_lookup):",
            f"    {body}",
        ]
        (tmp_path / f"{name}.py").write_text("\n".join(lines) + "\n")
        (tmp_path / f"{name}__prompt.md").write_text("# Messages\n\n## a_rule\n\nWhy.\n")
        return RuleSet(name, name, "maker", frozenset({"commit", "merge"}))

    return make


@pytest.mark.parametrize("body", ["raise ValueError('broken')", "sys.exit(0)", "return None", "return ['no finding']", "print('noise'); return []"])
def test_a_rule_set_that_fails_stops_neither_the_others_nor_the_answer(repo: Repo, make_rules, body: str) -> None:
    repo.write(f"{TOOLS}/sort-lines.py")
    repo.git("add", ".")
    broken = make_rules(f"rules_{abs(hash(body))}", body)
    output, _ = check_changes(repo.folder, "HEAD", "", (broken, *RULE_SETS))
    assert output["output_state"] == "findings"
    assert _found(output) == {(f"{TOOLS}/sort-lines.py", "file_name")}
    assert (broken.name in str(output["warnings"])) is ("noise" not in body)
    alone, _ = check_changes(repo.folder, "HEAD", "", (broken,))
    assert alone["output_state"] == ("passed" if "noise" in body else "error")


@pytest.mark.parametrize("arguments", [[], ["--staged", "--base", "HEAD"], ["--base"], ["--unknown"]])
def test_wrong_usage(repo: Repo, capsys: pytest.CaptureFixture[str], arguments: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(["check_changes", *arguments], repo.folder, repo.home)
    assert error.value.code == 2
    assert "usage" in capsys.readouterr().err


def test_no_move_command_is_given_that_cannot_work(repo: Repo, check) -> None:
    repo.write(f"{TOOLS}/sort-lines.py")
    repo.write(f"{TOOLS}/sort_lines.py")
    (repo.home / "outside").mkdir()
    (repo.folder / TOOLS / "tests").symlink_to(repo.home / "outside")
    repo.write(f"{TOOLS}/cut_lines__test.py")
    repo.git("add", ".")
    text = "\n".join(check()[1]["reasons"])
    assert "that file exists already" in text and "cut_lines__test.py breaks a rule" in text and "git -C" not in text


def test_a_moved_file_with_quite_other_text_keeps_its_old_mistake(repo: Repo, check) -> None:
    (repo.folder / f"{TOOLS}/old-name.py").unlink()
    repo.write("src/nn/pages/old-name.py", "nothing of this was there\n" * 5)
    repo.git("add", "--all", ".")
    assert check()[0] == 0


def test_nothing_is_judged_in_a_conflicted_squash_merge(repo: Repo, check) -> None:
    repo.git("switch", "--quiet", "--create", "theirs")
    repo.write(f"{TOOLS}/old-name.py", "theirs\n")
    repo.write(f"{TOOLS}/sort-lines.py")
    repo.commit()
    repo.git("switch", "--quiet", "--create", "ours", "HEAD^")
    repo.write(f"{TOOLS}/old-name.py", "ours\n")
    repo.commit()
    with pytest.raises(subprocess.CalledProcessError):
        repo.git("merge", "--squash", "theirs")
    assert check()[0] == 0


def test_a_folder_that_is_gone_still_gets_an_answer(tmp_path: Path) -> None:
    gone = tmp_path / "gone"
    command = f"mkdir {gone} && cd {gone} && rmdir {gone} && exec {sys.executable} -m nn.tools.changed_files_check check_path x"
    done = subprocess.run(["bash", "-c", command], capture_output=True, text=True, check=False)
    assert done.returncode == 2 and json.loads(done.stdout)["output_state"] == "error"


def test_text_that_isnt_utf_8_or_is_larger_than_1_mb_is_not_read(repo: Repo) -> None:
    texts = {"latin": b"caf\xe9", "largest": b"x" * 1_000_000, "too_large": b"x" * 1_000_001}
    for name, text in texts.items():
        (repo.folder / name).write_bytes(text)
    repo.commit()
    for files in (WorktreeFiles(repo.folder), GitFiles(repo.folder, ""), GitFiles(repo.folder, "HEAD")):
        assert [files.read(name) and len(files.read(name)) for name in texts] == [None, 1_000_000, None]


def _clone_as_the_gate(repo: Repo) -> None:
    """GitHub's checkout and the combined test's clone have the last two commits of one branch, and no origin/main."""
    clone = repo.home / "clone"
    repo.git("branch", "combined-test")
    subprocess.run(["git", "clone", "--quiet", "--depth", "2", "--branch", "combined-test", repo.folder.as_uri(), str(clone)], check=True)
    repo.folder = clone


def test_base_needs_no_origin_main(repo: Repo, check) -> None:
    repo.write(f"{TOOLS}/sort-lines.py")
    repo.write(f"{TOOLS}/docs/sort_lines__HLD.md")
    (repo.folder / TOOLS / "tests").mkdir()
    repo.git("mv", f"{TOOLS}/old-name.py", f"{TOOLS}/tests/old-name.py")  # it had its mistake before
    repo.commit()
    _clone_as_the_gate(repo)
    code, output = check("--base", "HEAD^")
    assert (code, output["warnings"]) == (1, []) and _found(output) == {(f"{TOOLS}/sort-lines.py", "file_name")}


@pytest.mark.parametrize(("change", "code"), [("right", 0), ("wrong", 1), ("broken", 0)])
def test_the_command_of_the_merge_gate_stops_a_mistake_but_not_for_a_broken_check(repo: Repo, change: str, code: int) -> None:
    if change == "broken":
        repo.git("rm", "--quiet", GLOSSARY)
        repo.commit()
    repo.write(f"{TOOLS}/sort-lines.py" if change == "wrong" else f"{TOOLS}/sort_lines.py")
    repo.commit()
    _clone_as_the_gate(repo)
    [command] = [command for _, command in json.loads(GATE_COMMANDS.read_text())["nedsnodes/NN"]["commands"] if "changed_files_check" in command]
    command = command.replace("uv run python", shlex.quote(sys.executable))
    done = subprocess.run(["bash", "-ec", command], cwd=repo.folder, capture_output=True, text=True, check=False)
    assert done.returncode == code, done.stderr
    assert ("sort_lines.py" in done.stdout) == (change == "wrong") and ("NN_glossary" in done.stdout) == (change == "broken")


def test_base_takes_the_subtypes_from_the_base_not_from_the_change(repo: Repo, check) -> None:
    repo.write(GLOSSARY, "| `__test` | A test. |\n| `__words` | Words. |\n")
    repo.write(f"{TOOLS}/sort_lines__words.json")
    repo.commit()
    assert _found(check("--base", "HEAD^")[1]) == {(f"{TOOLS}/sort_lines__words.json", "known_subtype")}


def test_base_gives_commands_that_work_in_the_makers_worktree(repo: Repo, check) -> None:
    repo.write(f"{TOOLS}/sort-lines.py")
    repo.commit()
    text = "\n".join(check("--base", "HEAD^")[1]["reasons"])
    assert "top of your worktree" in text and str(repo.folder) not in text
    command = f"mkdir -p {text.split('mkdir -p ')[1].splitlines()[0]}"
    subprocess.run(["bash", "-c", command], cwd=repo.folder, check=True, capture_output=True)
    assert (repo.folder / TOOLS / "sort_lines.py").exists()


def _run_on_github(repo: Repo, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> tuple[int, str, list[str]]:
    """The exit code, the output_state, and the lines that GitHub shows as warnings."""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    code = main(["check_changes", "--base", "HEAD^"], repo.folder, repo.home)
    out, err = capsys.readouterr()
    return code, json.loads(out)["output_state"], [line for line in err.splitlines() if line.startswith("::")]


def test_github_shows_why_no_rule_could_judge(repo: Repo, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    repo.git("rm", "--quiet", GLOSSARY)
    repo.commit()
    repo.write(f"{TOOLS}/sort_lines.py")
    repo.commit()
    code, state, [line] = _run_on_github(repo, capsys, monkeypatch)
    assert (code, state) == (2, "error")
    assert line.startswith("::warning::") and "NN_glossary" in line and "Tell directory_structure_manager" in line


def test_github_shows_which_rule_set_failed_beside_others(repo: Repo, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    broken = RuleSet("gone", "nn.no_such_module", "maker", frozenset({"merge"}))
    monkeypatch.setattr("nn.tools.changed_files_check.__main__.check_changes", lambda *given: check_changes(*given, (broken, *RULE_SETS)))
    repo.write(f"{TOOLS}/sort_lines.py")
    repo.commit()
    code, state, [line] = _run_on_github(repo, capsys, monkeypatch)
    assert (code, state) == (0, "passed") and "Tell maker" in line


def test_github_shows_an_error_outside_the_rules_on_one_line(repo: Repo, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*given: object) -> None:
        raise OSError("100% full\nsecond line")

    monkeypatch.setattr("nn.tools.changed_files_check.__main__.check_changes", fail)
    repo.write(f"{TOOLS}/sort_lines.py")
    repo.commit()
    code, state, [line] = _run_on_github(repo, capsys, monkeypatch)
    assert (code, state) == (2, "error") and line.endswith("100%25 full%0Asecond line")
