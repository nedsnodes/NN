"""fetch_pages with real git, on local folders: the Mac shows ned-box's pages, and nothing that was once fetched is lost."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.mac_files_push.pages_fetch import fetch_pages

FOLDERS = ("NN-pages", "NN-closed-pages")
PAGES, CLOSED = FOLDERS


def git(repo: Path, *arguments: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *arguments], check=True, capture_output=True, text=True).stdout.strip()


def commit(repo: Path, **pages: str | None) -> None:
    """Commit pages with these texts. None deletes a page."""
    for name, text in pages.items():
        (repo / f"{name}.md").unlink() if text is None else (repo / f"{name}.md").write_text(text)
    git(repo, "add", "--all")
    git(repo, "commit", "--quiet", "-m", "change")


def make_repository(repo: Path) -> None:
    repo.mkdir(exist_ok=True)
    git(repo, "init", "--quiet", "-b", "master")


def shown(repo: Path) -> dict[str, str]:
    return {path.name: path.read_text() for path in repo.iterdir() if path.name != ".git"}


def branches(repo: Path) -> dict[str, str]:
    lines = git(repo, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads").splitlines()
    return dict(line.split() for line in lines)


def files(top: Path) -> dict[str, bytes]:
    return {str(path.relative_to(top)): path.read_bytes() for path in top.rglob("*") if path.is_file()}


class Stopped(BaseException):
    """The Mac was switched off in the middle of a run."""


class Pages:
    """ned-box's two repositories, each with the branches master and work, and an empty home folder for the Mac."""

    def __init__(self, root: Path) -> None:
        self.home, self.source = root / "mac", root / "box"
        self.now = datetime(2026, 12, 25, 20, 30, tzinfo=UTC)
        self.home.mkdir()
        self.source.mkdir()
        for folder in FOLDERS:
            repo = self.source / folder
            make_repository(repo)
            commit(repo, a="first", b="first")
            git(repo, "switch", "--quiet", "-c", "work")
            commit(repo, a="work")
            git(repo, "switch", "--quiet", "master")
            commit(repo, a="second")
        self.box, self.mac = self.source / PAGES, self.home / PAGES

    def run(self, run: Callable[..., Any] = subprocess.run) -> list[str]:
        """The texts of the folders that failed. Whatever happens, ned-box's folders must stay as they are."""
        self.now += timedelta(minutes=1)
        before = files(self.source)
        try:
            return fetch_pages(self.home, f"{self.source}/", "ssh", run, self.now)
        finally:
            assert files(self.source) == before

    def fetch(self) -> None:
        assert self.run() == []
        for folder in FOLDERS:
            self.assert_is_as_on_ned_box(folder)

    def assert_is_as_on_ned_box(self, folder: str) -> None:
        theirs = branches(self.source / folder)
        assert theirs.items() <= branches(self.home / folder).items()
        assert shown(self.source / folder).items() <= shown(self.home / folder).items()

    def commits(self) -> set[str]:
        """Every commit that a branch or another ref of the Mac's NN-pages holds."""
        return set(git(self.mac, "rev-list", "--all").splitlines())

    def kept(self) -> set[str]:
        return {ref for ref in git(self.mac, "for-each-ref", "--format=%(refname)").splitlines() if "kept/" in ref}


@pytest.fixture
def pages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Pages:
    settings = tmp_path / "gitconfig"
    settings.write_text("[fetch]\n\tprune = true\n\tpruneTags = true\n")  # a user's own settings, which must delete no branch
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "t")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "t@example.com")
    return Pages(tmp_path)


def test_the_mac_shows_the_pages_of_ned_box_and_keeps_only_its_own_other_files(pages: Pages) -> None:
    before = os.umask(0o022)
    pages.fetch()
    os.umask(before)
    assert [stat.S_IMODE((pages.home / folder).stat().st_mode) for folder in FOLDERS] == [0o700, 0o700]
    (pages.mac / "a.md").write_text("changed on the Mac")
    (pages.mac / "b.md").unlink()
    (pages.mac / "only_mac.md").write_text("mine")
    (pages.mac / "c.md").write_text("made on the Mac before ned-box had it")
    pages.fetch()  # with nothing new on ned-box
    assert shown(pages.mac) == {"a.md": "second", "b.md": "first", "only_mac.md": "mine", "c.md": "made on the Mac before ned-box had it"}
    commit(pages.box, a="third", b=None, c="new")
    git(pages.box, "branch", "later")
    (pages.mac / "a.md").write_text("changed again")
    pages.fetch()
    assert shown(pages.mac) == {"a.md": "third", "c.md": "new", "only_mac.md": "mine"}
    assert pages.kept() == set()


def rewrite(pages: Pages) -> None:
    git(pages.box, "reset", "--quiet", "--hard", "HEAD~1")
    commit(pages.box, a="another second")


def make_anew(pages: Pages) -> None:
    shutil.rmtree(pages.box)
    make_repository(pages.box)
    commit(pages.box, z="anew")


def make_empty(pages: Pages) -> None:
    shutil.rmtree(pages.box)
    make_repository(pages.box)


def commit_on_the_mac(pages: Pages) -> None:
    commit(pages.mac, a="mine", mine="mine")


def commit_on_another_branch_of_the_mac(pages: Pages) -> None:
    git(pages.mac, "switch", "--quiet", "work")
    commit(pages.mac, a="mine")


CHANGES: dict[str, Callable[[Pages], object]] = {
    "history lost its newest commit": lambda pages: git(pages.box, "reset", "--quiet", "--hard", "HEAD~1"),
    "history was rewritten": rewrite,
    "another branch lost a commit": lambda pages: git(pages.box, "branch", "--force", "work", "master~1"),
    "repository made anew": make_anew,
    "repository emptied": make_empty,
    "branch deleted": lambda pages: git(pages.box, "branch", "-D", "work"),
    "commit on the Mac": commit_on_the_mac,
    "commit on another branch of the Mac": commit_on_another_branch_of_the_mac,
}


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES.keys())
def test_no_commit_is_lost_and_it_is_kept_once(pages: Pages, change: Callable[[Pages], object]) -> None:
    pages.fetch()
    change(pages)
    held, on_branches = pages.commits(), branches(pages.mac)
    failed = pages.run()
    assert len(failed) == (change is make_empty)  # which has no master to show
    if not failed:
        pages.assert_is_as_on_ned_box(PAGES)
    pages.assert_is_as_on_ned_box(CLOSED)
    assert held <= pages.commits()
    assert on_branches.keys() <= branches(pages.mac).keys()  # also a branch that ned-box no longer has
    kept = pages.kept()
    if change is not CHANGES["branch deleted"] and change is not make_empty:  # there every branch still stands as it was
        assert {name for name in on_branches if any(ref.endswith(f"/{name}") for ref in kept)} == on_branches.keys()
    pages.run()
    commit(pages.box, a="more")  # an ordinary change
    pages.fetch()
    pages.fetch()
    assert held <= pages.commits()
    if change is not make_empty:  # its first commit is a change of its own
        assert pages.kept() == kept


def test_a_branch_made_on_the_mac_is_kept_once_for_each_new_commit_of_its_own(pages: Pages) -> None:
    pages.fetch()
    git(pages.mac, "branch", "recovery")
    kept = pages.kept()
    for text in ("mine", "mine again"):
        git(pages.mac, "switch", "--quiet", "recovery")
        commit(pages.mac, a=text)
        newest = git(pages.mac, "rev-parse", "recovery")
        pages.fetch()
        assert pages.kept() > kept
        kept = pages.kept()
        assert any(git(pages.mac, "rev-parse", ref) == newest for ref in kept)
        pages.fetch()
        commit(pages.box, a=f"ned-box's, after {text}")
        pages.fetch()
        assert pages.kept() == kept
    held = pages.commits()
    git(pages.box, "branch", "recovery")  # ned-box's branch of this name takes the place of the Mac's
    pages.fetch()
    assert held <= pages.commits()


def break_source(pages: Pages) -> Callable[[], object]:
    pages.box.rename(pages.source / "away")
    return lambda: (pages.source / "away").rename(pages.box)


def empty_source(pages: Pages) -> Callable[[], object]:
    put_back = break_source(pages)
    make_repository(pages.box)

    def mend() -> None:
        shutil.rmtree(pages.box)
        put_back()

    return mend


def rename_master(pages: Pages) -> Callable[[], object]:
    git(pages.box, "branch", "-m", "master", "other")
    return lambda: git(pages.box, "branch", "-m", "other", "master")


def lock_index(pages: Pages) -> Callable[[], object]:
    lock = pages.mac / ".git/index.lock"
    lock.write_text("")
    commit(pages.box, a="third")
    return lock.unlink


@pytest.mark.parametrize(("break_it", "words"), [(break_source, PAGES), (empty_source, PAGES), (rename_master, PAGES), (lock_index, "index.lock")])
def test_a_folder_that_fails_is_named_and_the_other_is_fetched(pages: Pages, break_it: Callable[[Pages], Callable[[], object]], words: str) -> None:
    pages.fetch()
    before = shown(pages.mac)
    mend = break_it(pages)
    commit(pages.source / CLOSED, a="new")
    [text] = pages.run()
    assert PAGES in text and words in text and CLOSED not in text
    assert shown(pages.mac) == before
    pages.assert_is_as_on_ned_box(CLOSED)
    mend()
    pages.fetch()


def stop_run(call: int, *, after_it: bool) -> Callable[..., Any]:
    """A run that is stopped at this call of git, counted from 0: before git starts, or when it has ended."""
    calls = iter(range(1000))

    def run(*arguments: Any, **options: Any) -> Any:
        is_the_call = next(calls) == call
        if is_the_call and not after_it:
            raise Stopped
        done = subprocess.run(*arguments, check=options.pop("check", False), **options)
        if is_the_call:
            raise Stopped
        return done

    return run


@pytest.mark.parametrize("after_it", [False, True])
@pytest.mark.parametrize("fetched_before", [False, True])
def test_a_run_stopped_at_any_call_of_git_stops_no_later_run_and_loses_nothing(tmp_path: Path, pages: Pages, fetched_before: bool, after_it: bool) -> None:
    if fetched_before:
        pages.fetch()
        rewrite(pages)
    held = pages.commits() if fetched_before else set()
    start = tmp_path / "start"
    shutil.copytree(pages.home, start)
    for call in range(100):
        try:
            pages.run(stop_run(call, after_it=after_it))
        except Stopped:
            pages.fetch()
            assert held <= pages.commits()
        else:
            break  # the run has fewer calls than this
        shutil.rmtree(pages.home)
        shutil.copytree(start, pages.home)
    assert 2 * len(FOLDERS) <= call < 99


def test_a_repository_that_was_only_half_made_stops_no_run(pages: Pages) -> None:
    (pages.mac / ".git").mkdir(parents=True)
    pages.fetch()
