"""pull_request_needed_reviews: section 9 of the contract. GitHub and the merge gate's launcher are fakes."""

from __future__ import annotations

import json
import subprocess
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.design_to_main.code_review.pull_request_mini_agent_review.posted_review__common import build_description_line
from nn.design_to_main.code_review.pull_request_mini_agent_review.tests.review_tool_test_helpers__common import ClaudeError, World
from nn.design_to_main.code_review.pull_request_needed_reviews.pull_request_needed_reviews import (
    build_pull_request_needed_reviews_gh,
    run_pull_request_needed_reviews_cli,
)
from nn.design_to_main.code_review.pull_request_review.pull_request_review import review_pull_request
from nn.design_to_main.code_review.pull_request_second_family_review.pull_request_second_family_review import run_pull_request_second_family_review_cli
from nn.design_to_main.code_review.tests.code_review_test_helpers__common import (
    DESCRIPTION,
    HEAD,
    MANAGER,
    NUMBER,
    OTHER_SHA,
    OWN_WORDS_PATH,
    REPO,
    RULES_PATH,
    SETTINGS_PATH,
    SHORT_WAY_REQUEST,
    UNUSABLE_SETTINGS,
    FakeGitHub,
    FakeReviewers,
    answer,
    assert_reasons_say,
    files_on_the_default_branch,
    files_with_nns_words,
    files_with_own_words,
    finding,
    github_review,
    let_companies_read,
    make_codex_environ,
    once_agy_is_not_spared,
    once_codex_is_not_spared,
    read_fake_codex_version,
    run_command,
    short_way_pr,
    while_agy_is_spared,
    while_codex_is_spared,
)
from nn.design_to_main.merge.short_way_check.short_way__common import find_request
from nn.identity_and_security.github_token_mint.github_token_mint import GitHubToken

LAUNCHER = "/usr/local/bin/nn-merge-gate"
COMMANDS = {"claude_review": "claude", "codex_review": "codex", "agy_review": "agy"}
ACCOUNTS = {"claude": ("nn-review1[bot]", "Bot"), "codex": ("nn-codex", "User"), "agy": ("nn-agy", "User")}
SECOND_ACCOUNTS = ("nn-codex", "nn-agy")
MARKERS = {
    "claude": "<!-- pull_request_mini_agent_review sha={} base={} verdict={} -->",
    "codex": "<!-- pull_request_codex_review sha={} base={} verdict={} model=gpt-6.3-astra -->",
    "agy": "<!-- pull_request_agy_review sha={} base={} verdict={} model=gemini-4-neon-high -->",
}
BOTH_COMPANIES = ["openai", "google"]  # codex's and agy's
OLD, OLDER = OTHER_SHA, "c" * 40
YES, NO = "approve", "request_changes"
TODAYS = "the line of the PR's description, as it is when the review is posted"
BEFORE = "The description before the author declined the findings."
BETWEEN = "The description after the author had declined the first findings, but not the later ones."
FAILS = "fails"  # exit 2
NO_JSON = "no JSON"  # exit 1, and nothing on stdout
STILL_GOING = "still going"  # exit 2, because another run of the same review holds the lock
SILENT = "silent"  # says that it approved, but GitHub has no such review
# When an agy that was started with start does its work
AT_ONCE = "at once"  # before start returns
AFTER_CODEX = "after codex"  # as soon as codex's review is posted
POSTS_AFTER_CODEX = "posts after codex"  # the same, but it ends only when the command waits for it
WHEN_POLLED = "when polled"  # just before the command first asks whether it has ended
LATE = "late"  # only if the command waits for it


def posted(
    reviewer: str,
    verdict: str,
    sha: str = HEAD,
    *,
    base: str = "main",
    account: str | None = None,
    state: str | None = None,
    read: str | None = TODAYS,
    request: str | None = None,
) -> dict:
    """A review on GitHub as reviewer's tool posts it. account is the reviewer whose account it is posted by, if another, or a user's name.

    read is the description that the reviewer read, or None for an older review, which has no line about it.
    request is the line on the short way that claude's review repeats.
    """
    refused = "CHANGES_REQUESTED" if reviewer == "claude" else "COMMENTED"
    state = state or ("APPROVED" if verdict == YES else refused)
    login, user_type = ACCOUNTS.get(account or reviewer, (account, "User"))
    line = "" if read is None else f"{TODAYS if read == TODAYS else build_description_line(read)}\n"
    line = f"{request}\n\n{line}" if request else line
    review = github_review(login, user_type, state, f"Text.\n\n{line}{MARKERS[reviewer].format(sha, base, verdict)}")
    return review | {"html_url": f"https://github.com/{REPO}/pull/{NUMBER}#{reviewer}-{sha[0]}"}


def time_of(place: int) -> str:
    """When the review at this place in GitHub's list was posted: each a minute after the one before it."""
    return f"2026-12-20T10:{place:02}:00Z"


def add_reviews(github: FakeGitHub, *reviews: dict, place: int | None = None) -> None:
    """GitHub gets these reviews, of the description that the PR has now unless they name another."""
    for review in reviews:
        body = review["body"].replace(TODAYS, build_description_line(github.body))
        github.reviews.append(review | {"body": body, "submitted_at": time_of(len(github.reviews) if place is None else place)})


class StartedAgy:
    """What FakeLauncher.start returns: an agy that writes its JSON to the file it was given."""

    def __init__(self, launcher: FakeLauncher, does, stdout) -> None:
        self.launcher, self.does, self.stdout, self.code = launcher, does, stdout, None
        self.reviewed: tuple[int, dict | None] | None = None

    def review(self) -> None:
        self.reviewed = self.reviewed or self.launcher.review("agy", self.does)

    def work(self) -> None:
        if self.code is None:
            self.review()
            code, result = self.reviewed
            self.stdout.write("" if result is None else json.dumps(result))
            self.stdout.flush()
            self.code = code

    def poll(self) -> int | None:
        if self.launcher.agy_works == WHEN_POLLED:
            self.work()
        return self.code

    def wait(self, timeout: float | None = None) -> int:
        self.launcher.waited = True
        self.work()
        return self.code


class FakeLauncher:
    """The merge gate's launcher, given as run, and its start as start. Each reviewer does the same in every run, or a list with one thing for each run.

    A thing to do is one of the words above, or the exit code, the result and the review on GitHub, if there is one, of a real tool's run.
    during(reviewer) runs while the review does. agy_works says when an agy that was started with start does its work.
    """

    def __init__(self, github: FakeGitHub, during: Callable[[str], None] | None = None, agy_works: str = AT_ONCE, repo: str = REPO, **does) -> None:
        self.github, self.during, self.agy_works, self.repo, self.lock = github, during, agy_works, repo, threading.RLock()
        self.codex_is_done = self.waited = False
        self.started: list[StartedAgy] = []
        self.does = {reviewer: list(given) if isinstance(given, list) else given for reviewer, given in does.items()}
        self.ran: list[str] = []  # those that were started with start too

    def begin(self, argv: list[str]) -> tuple[str, str | tuple]:
        """The reviewer that argv runs, and what it does this time."""
        assert [argv[0], *argv[2:]] == [LAUNCHER, str(NUMBER), "--repo", self.repo]
        reviewer = COMMANDS[argv[1]]
        with self.lock:
            self.ran.append(reviewer)
            does = self.does.get(reviewer, YES)
            if isinstance(does, list):
                does = does.pop(0)
        if self.during:
            self.during(reviewer)
        return reviewer, does

    def start(self, argv, *, stdin, stdout, stderr, start_new_session, cwd):
        assert start_new_session is True and Path(cwd) == Path.home()
        reviewer, does = self.begin(argv)
        assert reviewer == "agy"
        with self.lock:
            self.started.append(StartedAgy(self, does, stdout))
            if self.agy_works == AT_ONCE or (self.agy_works == AFTER_CODEX and self.codex_is_done):
                self.started[-1].work()
            elif self.agy_works == POSTS_AFTER_CODEX and self.codex_is_done:
                self.started[-1].review()
        return self.started[-1]

    def __call__(self, argv, **options):
        reviewer, does = self.begin(argv)
        with self.lock:
            code, result = self.review(reviewer, does)
            if reviewer == "codex":
                self.codex_is_done = True
                for agy in self.started:
                    if self.agy_works == AFTER_CODEX:
                        agy.work()
                    elif self.agy_works == POSTS_AFTER_CODEX:
                        agy.review()
        out = "" if result is None else json.dumps(result)
        is_text = options.get("text") or options.get("encoding") or options.get("universal_newlines")
        return subprocess.CompletedProcess(argv, code, out if is_text else out.encode(), "" if is_text else b"")

    def post(self, review: dict) -> None:
        with self.lock:
            add_reviews(self.github, review)

    def review(self, reviewer: str, does: str | tuple) -> tuple[int, dict | None]:
        if isinstance(does, tuple):
            code, result, *reviews = does
            for review in reviews:
                self.post(review)
            return code, result
        if does == NO_JSON:
            return 1, None
        head, base = self.github.head, self.github.base
        result = {"output_state": does, "repo": self.repo, "number": NUMBER, "head_sha": head, "base_ref": base, "changed": False}
        result |= {"summary": None, "findings": [], "review_url": None, "body": None, "reasons": [], "dry_run": False}
        if does in (YES, NO, SILENT):
            verdict = NO if does == NO else YES
            asked = (
                reviewer == "claude"
                and "short_way" in self.github.labels
                and not any(given["user"]["login"] in SECOND_ACCOUNTS for given in self.github.reviews)
            )
            review = posted(reviewer, verdict, head, base=base, request=find_request({"body": self.github.body}) if asked else None)
            if does != SILENT:
                self.post(review)
            found = [finding("important", summary=f"Found by {reviewer}.")] if does == NO else []
            result |= {"output_state": verdict, "changed": True, "summary": f"Summary of {reviewer}.", "findings": found, "review_url": review["html_url"]}
            code = 1 if does == NO else 0
        elif does in (FAILS, STILL_GOING):
            reason = f"{reviewer} gave no usable answer" if does == FAILS else f"A review of PR {NUMBER} by {reviewer} is still going"
            code, result = 2, result | {"output_state": "error", "reasons": [reason]}
        else:
            code, result = 1, result | {"reasons": [f"The PR is {does}"]}
        if reviewer == "claude":  # its tool leaves out what is null or empty, and has no base_ref, body or dry_run
            result = {
                name: value for name, value in result.items() if name == "changed" or (value not in (None, []) and name not in ("base_ref", "body", "dry_run"))
            }
        return code, result


@pytest.fixture
def not_awaited_log(tmp_path) -> Path:
    return tmp_path / "missing folder" / "agy_not_awaited.jsonl"


@pytest.fixture
def run(capsys, not_awaited_log, tmp_path):
    """Runs the command, and returns its exit code, its result and the fake launcher."""

    def run_it(
        *reviews: dict,
        argv: tuple[str, ...] = (),
        during=None,
        agy_works=AT_ONCE,
        github: FakeGitHub | None = None,
        sleep=lambda _: None,
        now=once_codex_is_not_spared,
        companies: list[str] | None = BOTH_COMPANIES,  # None: the file is missing
        repo: str = REPO,
        **does,
    ):
        github = github or FakeGitHub()
        github.reviews = []
        add_reviews(github, *reviews)
        launcher = FakeLauncher(github, during, agy_works, repo, **does)
        read_by = let_companies_read(tmp_path / "installation_settings.json", {repo: companies, "someone/else": BOTH_COMPANIES})
        if companies is None:
            read_by.unlink()
        build_gh = {repo: github}.__getitem__  # the command names the repo that it wants to read
        fakes = {
            "build_gh": build_gh,
            "installation_settings": read_by,
            "run": launcher,
            "start": launcher.start,
            "not_awaited_log": not_awaited_log,
            "sleep": sleep,
            "now": now,
        }
        code, result = run_command(run_pull_request_needed_reviews_cli, [str(NUMBER), *(() if repo == REPO else ("--repo", repo)), *argv], capsys, **fakes)
        github.assert_only_read()
        if "short_way" not in github.labels:
            assert not any("graphql" in call for call in github.calls)  # nothing of the short way's trial is read
        if "tell nobody" not in (result.get("next_step") or "").lower():  # nn-leader hears of Claude's usage limit, whatever the project
            assert "nn-leader" not in json.dumps(result)  # the project's own manager decides
        return code, result, launcher

    return run_it


# Who must review


def was(reviewer: str, verdict: str) -> dict:
    """A review of the head from before the description changed."""
    return posted(reviewer, verdict, read=BEFORE)


# The reviews before the run, and who reviews at once
WHO_MUST_REVIEW = {
    "first round": ([], ["codex", "agy"]),
    "first round, codex has approved": ([posted("codex", YES)], ["claude", "agy"]),
    "first round, codex approved with an older description": ([was("codex", YES)], ["claude", "agy"]),
    "first round, codex has requested changes": ([posted("codex", NO), posted("agy", YES)], []),
    "first round, partly done": ([posted("claude", YES), posted("codex", NO)], ["agy"]),
    "new commit, nobody had requested changes": ([posted("claude", YES, OLD), posted("codex", YES, OLD), posted("agy", YES, OLD)], ["codex"]),
    "new commit, nobody had requested changes, and agy stood in for codex": (
        [posted("claude", YES, OLD), posted("codex", YES, OLD), posted("claude", YES), posted("agy", YES)],
        [],
    ),
    "new commit, only claude had": ([posted("claude", NO, OLD), posted("codex", YES, OLD), posted("agy", YES, OLD)], ["codex"]),
    "new commit, codex had": ([posted("claude", YES, OLD), posted("codex", NO, OLD), posted("agy", YES, OLD)], ["codex"]),
    "new commit, agy had": ([posted("claude", YES, OLD), posted("codex", YES, OLD), posted("agy", NO, OLD)], ["codex", "agy"]),
    "new commit, both had": ([posted("claude", YES, OLD), posted("codex", NO, OLD), posted("agy", NO, OLD)], ["codex", "agy"]),
    "agy requested changes, then approved": ([posted("agy", NO, OLDER), posted("agy", YES, OLD)], ["codex"]),
    "agy approved, then requested changes": ([posted("agy", YES, OLDER), posted("agy", NO, OLD)], ["codex", "agy"]),
    "new commit, partly done": ([posted("agy", NO, OLD), posted("claude", YES)], ["codex", "agy"]),
    "new commit, only agy left, who had requested changes": ([posted("agy", NO, OLD), posted("claude", YES), posted("codex", YES)], ["agy"]),
    "new commit, only codex left, who had requested changes": ([posted("codex", NO, OLD), posted("claude", YES), posted("agy", YES)], ["codex"]),
    "both had to review again, and one repeats its request": (
        [posted("codex", NO, OLD), posted("agy", NO, OLD), posted("claude", YES), posted("codex", NO), posted("agy", YES)],
        [],
    ),
    "all done": ([posted("claude", YES, OLD), posted("claude", YES), posted("codex", YES)], []),
    "codex repeats its request": ([posted("codex", NO, OLD), posted("claude", YES), posted("codex", NO)], ["agy"]),
    "agy repeats its request, and codex has not reviewed": ([posted("agy", NO, OLD), posted("claude", YES), posted("agy", NO)], ["codex"]),
    "agy repeats its request, and codex approves": ([posted("agy", NO, OLD), posted("claude", YES), posted("codex", YES), posted("agy", NO)], []),
    "codex has approved, and the author hasn't answered agy's request": ([posted("codex", YES), posted("agy", NO)], []),
    "codex has approved, and the author has answered agy's request": ([was("codex", YES), was("agy", NO)], ["claude", "agy"]),
    "codex has approved, and agy repeats its request": ([posted("agy", NO, OLD), posted("codex", YES), posted("agy", NO)], ["claude"]),
    "codex repeats its request, and claude waits": ([posted("codex", NO, OLD), posted("codex", NO)], ["agy"]),
    "a tie-break settled codex's request while claude waited": ([posted("codex", NO, OLD), posted("codex", NO), posted("agy", YES)], ["claude"]),
    "new commit, and agy stood in for codex": ([posted("claude", YES, OLD), posted("codex", YES, OLD), posted("agy", YES)], ["claude"]),
    "a first request on the head": ([posted("codex", YES, OLD), posted("claude", YES), posted("codex", NO)], []),
    "a request, an approval and a new request": (
        [posted("codex", NO, OLDER), posted("codex", YES, OLD), posted("claude", YES), posted("codex", NO)],
        [],
    ),
    "the description changed after codex's request": ([was("claude", YES), was("codex", NO), was("agy", YES)], ["codex"]),
    "the description changed after claude's request": ([was("claude", NO), was("codex", YES), was("agy", YES)], ["claude"]),
    "the description changed after claude's request, and nobody else had reviewed": ([was("claude", NO)], ["codex", "agy"]),
    "the description changed after agy's request": ([was("claude", YES), was("codex", YES), was("agy", NO)], ["agy"]),
    "the description changed after three requests": ([was("claude", NO), was("codex", NO), was("agy", NO)], ["codex", "agy"]),
    "the description changed before agy had answered in the first round": ([was("claude", YES), was("codex", NO)], ["codex"]),
    "only spaces and line breaks changed": (
        [posted("claude", YES), posted("codex", NO, read=DESCRIPTION.replace(" ", "  ").replace("\n\n", "\n")), posted("agy", YES)],
        [],
    ),
    "older reviews, which don't say what they read": ([posted(name, NO if name == "codex" else YES, read=None) for name in ACCOUNTS], ["codex"]),
    "the description changed after codex repeated its request": ([posted("codex", NO, OLD), was("claude", YES), was("codex", NO)], ["codex"]),
    "codex repeats its request on the same head, and agy approved before": (
        [was("claude", YES), was("agy", YES), was("codex", NO), posted("codex", NO)],
        ["agy"],
    ),
    "codex repeats its request on the same head, and agy, which had to review it too, approved before": (
        [posted("agy", NO, OLD), was("claude", YES), was("agy", YES), was("codex", NO), posted("codex", NO)],
        ["agy"],
    ),
    "codex repeats its request on the same head, and agy approved what codex read": (
        [was("claude", YES), was("codex", NO), posted("agy", YES), posted("codex", NO)],
        [],
    ),
    "the description changed after a tie-break had settled codex's request": (
        [posted("codex", NO, OLD), was("claude", YES), was("codex", NO), was("agy", YES)],
        [],
    ),
    "agy repeats its request on the same head, and codex read another description": (
        [was("claude", YES), was("codex", YES), was("agy", NO), posted("agy", NO)],
        ["codex"],
    ),
    "the description changed after a tie-break that requested changes": (
        [posted("codex", NO, OLD), was("claude", YES), was("codex", NO), was("agy", NO)],
        ["codex", "agy"],
    ),
    "agy repeats its request on the same head, codex read another description, and claude's first request is open": (
        [was("codex", YES), was("agy", NO), posted("agy", NO), posted("claude", NO)],
        [],
    ),
    "tie-break done": ([posted("codex", NO, OLD), posted("claude", YES), posted("codex", NO), posted("agy", YES)], []),
}


@pytest.mark.parametrize("case", WHO_MUST_REVIEW)
def test_who_must_review(run, not_awaited_log, case):
    reviews, wanted = WHO_MUST_REVIEW[case]
    code, result, launcher = run(*reviews, argv=("--dry-run",))
    assert (code, result["output_state"], result["changed"], result["dry_run"]) == (0, "planned", bool(wanted), True)
    assert sorted(result["planned"]) == sorted(wanted) and launcher.ran == [] and not not_awaited_log.exists()
    assert (result["repo"], result["number"], result["head_sha"]) == (REPO, NUMBER, HEAD)


@pytest.mark.parametrize("pr", [{"opened_by": "nn-{}"}, {"branch": "{}/a-task"}], ids=["opened by", "branch"])
@pytest.mark.parametrize(("author", "other"), [("codex", "agy"), ("agy", "codex")])
def test_codex_and_agy_never_review_their_own_pr(run, pr, author, other):
    def planned(*reviews: dict) -> list[str]:
        github = FakeGitHub(**{name: value.format(author) for name, value in pr.items()})
        return sorted(run(*reviews, github=github, argv=("--dry-run",))[1]["planned"])

    at_once = ["codex"] if other == "codex" else ["agy", "claude"]  # claude waits for codex, unless codex wrote the PR
    assert planned() == at_once
    assert planned(posted("claude", YES, OLD), posted(other, YES, OLD)) == at_once
    assert planned(posted(other, NO, OLD), posted("claude", YES), posted(other, NO)) == []


# While codex is spared: files that the PR changes, old name first if there are two, and whether agy reviews them in codex's place
EXPORT_LIST = "src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json"
PLAIN_PAGES: dict[str, tuple[list[str | tuple[str, str]], bool]] = {
    "a page": (["docs/a.md"], True),
    "two pages and the export list": (["docs/a.md", EXPORT_LIST, "README.md"], True),
    "the export list alone": ([EXPORT_LIST], False),
    "a renamed page": ([("docs/a.md", "docs/b.md")], True),
    "an export list in another folder": (["docs/a.md", "src/nn/docs_export_manifest.json"], False),
    "code on the second page of GitHub's list": ([*(f"docs/{i}.md" for i in range(30)), "x.py"], False),
    "code renamed to a page": ([("x.py", "docs/x.md")], False),
    "a prompt renamed to a page": ([("docs/a__prompt.md", "docs/a.md")], False),
    **{
        name: (["docs/a.md", name], False)
        for name in (
            "skills/some-skill/SKILL.md",
            "AGENTS.md",
            "docs/CLAUDE.md",
            "docs/a__prompt.md",
            "docs/a__messages.md",
            "docs/a__instructions.md",
            "docs/a__skills.md",
            "docs/a__path_scoped_rules.md",
            RULES_PATH,
            "NN__AA.md",  # this one and the next: pages that agents get in their first prompt
            "src/nn/agent_systems/named_agents/agents_roster.md",
        )
    },
}


NO_TRIALS = {"default_files": files_on_the_default_branch(trials=False)}


def pr_that_changes(*names: str | tuple[str, str], **more) -> FakeGitHub:
    pairs = [(name, name) if isinstance(name, str) else name for name in names]
    files = [{"filename": new, "additions": 1, "deletions": 1} | ({} if old == new else {"previous_filename": old, "status": "renamed"}) for old, new in pairs]
    return FakeGitHub(files=files, **more)


@pytest.mark.parametrize("case", PLAIN_PAGES)
def test_while_codex_is_spared_agy_reviews_plain_pages_in_its_place(run, case):
    names, is_plain = PLAIN_PAGES[case]
    for now, spares in ((while_codex_is_spared, is_plain), (once_codex_is_not_spared, False)):
        github = pr_that_changes(*names, base="release")  # the settings are still those of the default branch
        _, result, _ = run(github=github, argv=("--dry-run",), now=now)
        assert sorted(result["planned"]) == (["agy", "claude"] if spares else ["agy", "codex"])


def test_the_file_with_the_projects_own_words_is_no_plain_page(run):
    github = pr_that_changes(OWN_WORDS_PATH, default_files=files_with_own_words("## project_rules\nBe brief.\n"))
    _, result, _ = run(github=github, argv=("--dry-run",), now=while_codex_is_spared)
    assert sorted(result["planned"]) == ["agy", "codex"]


def test_without_nns_trials_neither_codex_nor_agy_is_spared(run):
    for name in ("docs/a.md", "x.py"):
        _, result, _ = run(github=pr_that_changes(name, **NO_TRIALS), argv=("--dry-run",), now=while_agy_is_spared)
        assert sorted(result["planned"]) == ["agy", "codex"]


@pytest.mark.parametrize("case", ["no settings", "settings without review_rules"])
def test_unusable_settings_are_an_error_and_nobody_reviews(run, case):
    code, _, launcher = run(github=FakeGitHub(default_files=UNUSABLE_SETTINGS[case]))
    assert code == 2 and launcher.ran == []


def test_plain_pages_merge_without_codex_after_a_new_commit_too(run):
    reviews = [posted("claude", YES, OLD), posted("agy", YES, OLD)]
    code, result, launcher = run(*reviews, github=pr_that_changes("docs/a.md"), now=while_codex_is_spared)
    assert (code, result["output_state"], sorted(launcher.ran)) == (0, YES, ["agy", "claude"])


@pytest.mark.parametrize(
    ("branch", "codex", "state", "codex_runs"),
    [("some_agent/a-task", YES, YES, 1), ("some_agent/a-task", NO, NO, 1), ("codex/a-task", YES, "incomplete", 0)],
    ids=["codex approves", "codex requests changes", "codex wrote it"],
)
def test_codex_stands_in_on_plain_pages_when_agy_fails_twice(run, branch, codex, state, codex_runs):
    github = pr_that_changes("docs/a.md", branch=branch)
    _, result, launcher = run(github=github, now=while_codex_is_spared, agy=FAILS, codex=codex)
    assert (result["output_state"], [unable["reviewer"] for unable in result["couldnt_review"]]) == (state, ["agy"])
    assert (launcher.ran.count("agy"), launcher.ran.count("codex"), launcher.ran.count("claude")) == (2, codex_runs, 1)


# The reviews before the run, who opened the PR, and who reviews at once
CODEX_REVIEWS_PLAIN_PAGES = {
    "agy wrote it": ([], "nn-agy", ["codex"]),
    "codex requested changes on the head, and the author has answered": ([was("claude", YES), was("codex", NO), was("agy", YES)], "nn-claude", ["codex"]),
    "codex and agy requested changes on an earlier commit, and claude and agy approved the head": (
        [posted("codex", NO, OLD), posted("agy", NO, OLD), posted("claude", YES), posted("agy", YES)],
        "nn-claude",
        ["codex"],
    ),
    "codex's review of an earlier commit was dismissed": ([posted("codex", YES, OLD, state="DISMISSED"), posted("claude", YES)], "nn-claude", ["codex"]),
}


@pytest.mark.parametrize("case", CODEX_REVIEWS_PLAIN_PAGES)
def test_codex_reviews_plain_pages_that_agy_wrote_or_that_it_has_reviewed_before(run, case):
    reviews, opened_by, wanted = CODEX_REVIEWS_PLAIN_PAGES[case]
    github = pr_that_changes("docs/a.md", opened_by=opened_by)
    _, result, _ = run(*reviews, github=github, argv=("--dry-run",), now=while_codex_is_spared)
    assert result["planned"] == wanted
    _, result, _ = run(*reviews, github=github, now=while_codex_is_spared, codex=NO)
    assert result["output_state"] == NO


# While agy is spared, and codex too: files that the PR changes, and whether agy reviews in the first round all the same
RISKY_PROGRAMS: dict[str, tuple[list[str | tuple[str, str]], bool]] = {
    "an ordinary program": (["src/nn/operations/x.py", "docs/a.md"], False),
    "a workflow": ([".github/workflows/x.yml"], True),
    "a staged workflow": ([".github/workflows-staged/x.yml"], True),
    "a program that gives named agents their GitHub tokens": (["src/nn/agent_systems/named_agents/named_agent_git_credential.py"], True),
    "another program of named agents": (["src/nn/agent_systems/named_agents/named_agent_start.py"], False),
    "the program for the agents' Google tokens": (["src/nn/tools/gdocs_tools/nn_gdocs/src/nn_gdocs/agent_oauth_tokens.py"], True),
    "the code of reviews": (["src/nn/design_to_main/code_review/x.py"], True),
    "the code of Git and GitHub, on the second page of GitHub's list": ([*(f"{i}.py" for i in range(30)), "src/nn/design_to_main/git_and_github/a/x.py"], True),
    "the code of merges": (["src/nn/design_to_main/merge/x.json"], True),
    "the code of identities": (["src/nn/identity_and_security/x.py"], True),
    "a program moved out of a risky folder": ([("src/nn/design_to_main/merge/x.py", "src/nn/operations/x.py")], True),
    "a program moved into a risky folder": ([("src/nn/operations/x.py", "src/nn/design_to_main/merge/x.py")], True),
    "another folder of design_to_main": (["src/nn/design_to_main/other/x.py"], False),
    "tests in a risky folder": (["src/nn/design_to_main/merge/a/tests/x__test.py"], False),
    "a page in a risky folder, and code elsewhere": (["src/nn/design_to_main/merge/merge__AA.md", "x.py"], False),
    "a prompt in a risky folder": (["src/nn/design_to_main/code_review/a__prompt.md"], True),
    "NN's own words for the reviewers' prompts": (["src/nn/design_to_main/code_review/NN_review_brief_parts__messages.md"], True),
    "the project's settings, which name the reviewers' rules": ([SETTINGS_PATH], True),
    "a file of that name in another folder": ([f"src/nn/operations/{SETTINGS_PATH}"], False),
    "other messages in a risky folder": (["src/nn/design_to_main/code_review/a__messages.md"], False),
}


@pytest.mark.parametrize("case", RISKY_PROGRAMS)
def test_while_agy_is_spared_it_reviews_only_risky_programs_in_the_first_round(run, case):
    names, is_risky = RISKY_PROGRAMS[case]
    for now, reviews in ((while_agy_is_spared, is_risky), (once_agy_is_not_spared, True)):
        _, result, _ = run(github=pr_that_changes(*names), argv=("--dry-run",), now=now)
        assert sorted(result["planned"]) == (["agy", "codex"] if reviews else ["codex"])


# The reviews before the run, the PR, and who reviews at once while agy is spared
AGY_IS_SPARED = {
    "codex wrote it": ([], FakeGitHub(branch="codex/a-task"), ["agy", "claude"]),
    "plain pages": ([], pr_that_changes("docs/a.md"), ["agy", "claude"]),
    "codex has approved": ([posted("codex", YES)], FakeGitHub(), ["claude"]),
    "a first request by codex, which the author has answered": ([was("codex", NO)], FakeGitHub(), ["codex"]),
    "codex repeats its request on the same head": ([was("codex", NO), posted("codex", NO)], FakeGitHub(), ["agy"]),
    "a first request by claude, whose review was started alone, which the author has answered": ([was("claude", NO)], FakeGitHub(), ["codex"]),
    "the same, on a risky program": ([was("claude", NO)], pr_that_changes("src/nn/design_to_main/merge/x.py"), ["agy", "codex"]),
    "agy had requested changes on an earlier commit": ([posted("codex", YES, OLD), posted("agy", NO, OLD)], FakeGitHub(), ["agy", "codex"]),
    "a new commit after codex's request": ([posted("codex", NO, OLD)], FakeGitHub(), ["codex"]),
    "the same new commit, on a risky program": ([posted("codex", NO, OLD)], pr_that_changes("src/nn/design_to_main/merge/x.py"), ["agy", "codex"]),
    "the same, and agy has reviewed the risky program once": (
        [posted("codex", NO, OLD), posted("agy", YES, OLD)],
        pr_that_changes("src/nn/design_to_main/merge/x.py"),
        ["codex"],
    ),
}


@pytest.mark.parametrize("case", AGY_IS_SPARED)
def test_while_agy_is_spared_it_still_stands_in_for_codex_and_breaks_ties(run, case):
    reviews, github, wanted = AGY_IS_SPARED[case]
    _, result, _ = run(*reviews, github=github, argv=("--dry-run",), now=while_agy_is_spared)
    assert sorted(result["planned"]) == wanted


@pytest.mark.parametrize(("codex", "ran"), [(YES, ["claude", "codex"]), (FAILS, ["agy", "claude", "codex", "codex"])], ids=["codex approves", "codex fails"])
def test_a_first_round_without_agy_approves_and_agy_runs_only_if_codex_fails_twice(run, not_awaited_log, codex, ran):
    code, result, launcher = run(now=while_agy_is_spared, codex=codex, agy_works=LATE)
    assert (code, result["output_state"], sorted(launcher.ran)) == (0, YES, ran)
    assert result["not_awaited"] == [] and not not_awaited_log.exists()


def test_an_approval_by_agys_medium_model_counts(run):
    by_medium = posted("agy", YES)
    by_medium["body"] = by_medium["body"].replace("gemini-4-neon-high", "gemini-4-neon-medium")
    code, result, launcher = run(posted("claude", YES), by_medium, github=FakeGitHub(branch="codex/a-task"))
    assert (code, result["output_state"], launcher.ran) == (0, YES, [])


def before_round(number: int, last: dict | None = None, by: str = "codex") -> list[dict]:
    """The reviews before this round: by requested changes on each earlier commit, or on the last one there is only the review last."""
    reviews = [posted(by, NO, str(commit) * 40) for commit in range(1, number)]
    return [*reviews[:-1], last] if last else reviews


def decided(number: int, decision: str = "go on") -> str:
    return f"Sets x to 1.\n\nRound {number} decision by some_manager: {decision}: Its parts need each other.\n\nThe end."


ROUND_5_COMMIT = "5" * 40
ROUND_6_NEEDED_NO_DECISION = [*before_round(5), posted("claude", YES, ROUND_5_COMMIT), posted("codex", YES, ROUND_5_COMMIT), posted("codex", NO, "6" * 40)]
# The head's round, its reviews and the PR, and whether the run stops for a decision
DECISIONS = {
    "round 5": (5, before_round(5), {}, False),
    "round 6": (6, before_round(6), {}, True),
    "round 5, with two reviews of one commit": (5, [*before_round(5), posted("claude", YES, "4" * 40)], {}, False),
    "round 6, with dismissed reviews": (6, [posted("codex", NO, "1" * 40, state="DISMISSED"), *before_round(6)[1:]], {}, True),
    "take out": (6, before_round(6), {"body": decided(6, "take out")}, False),
    "split": (6, before_round(6), {"body": decided(6, "split")}, False),
    "rewrite": (6, before_round(6), {"body": decided(6, "rewrite")}, False),
    "simpler promise": (6, before_round(6), {"body": decided(6, "simpler promise")}, False),
    "count": (6, before_round(6), {"body": decided(6, "count")}, False),
    "go on": (6, before_round(6), {"body": decided(6)}, False),
    "another decision": (6, before_round(6), {"body": decided(6, "wait")}, True),
    "without a reason": (6, before_round(6), {"body": "Round 6 decision by some_manager: go on\n\nThe design: code_review__HLD"}, True),
    "in capitals, behind a list mark": (6, before_round(6), {"body": "- ROUND 6 DECISION BY some_manager: GO ON: It is nearly done."}, False),
    "behind a quote mark": (6, before_round(6), {"body": "> Round 6 decision by some_manager: go on: It is nearly done."}, False),
    "made in round 5": (6, before_round(6), {"body": decided(5)}, True),
    "for a later round": (6, before_round(6), {"body": decided(7)}, True),
    "round 8, decided in round 6": (8, before_round(8), {"body": decided(6)}, False),
    "round 7, after a round 6 that needed no decision": (7, ROUND_6_NEEDED_NO_DECISION, {}, True),
    "round 7, decided in round 7": (7, ROUND_6_NEEDED_NO_DECISION, {"body": decided(7)}, False),
    "round 9, decided in round 8": (9, before_round(9), {"body": decided(8)}, True),
    "round 9, decided in round 9": (9, before_round(9), {"body": decided(9)}, False),
    "a review of the head stands": (6, [*before_round(6), posted("claude", YES)], {}, False),
    "claude requested changes last": (6, before_round(6, posted("claude", NO, ROUND_5_COMMIT)), {}, True),
    "claude and codex approved last": (6, [*before_round(6, posted("codex", YES, ROUND_5_COMMIT)), posted("claude", YES, ROUND_5_COMMIT)], {}, False),
    "claude and codex approved last, and the push dismissed both": (
        6,
        [*before_round(5), *(posted(name, YES, ROUND_5_COMMIT, state="DISMISSED") for name in ("claude", "codex"))],
        {},
        False,
    ),
    "only agy requested changes last": (
        6,
        [*before_round(6, posted("codex", YES, ROUND_5_COMMIT)), posted("agy", NO, ROUND_5_COMMIT)],
        {},
        True,
    ),
    "agy stood in for codex last, and requested changes": (
        6,
        [*before_round(5, posted("codex", YES, "4" * 40)), posted("claude", YES, ROUND_5_COMMIT), posted("agy", NO, ROUND_5_COMMIT)],
        {},
        True,
    ),
    "agy's tie-break settled codex's repeated request": (
        6,
        [*before_round(6), posted("claude", YES, ROUND_5_COMMIT), posted("agy", YES, ROUND_5_COMMIT)],
        {},
        False,
    ),
    "agy's tie-break settled the request that codex had repeated on the same commit": (
        6,
        [
            *before_round(5, posted("codex", YES, "4" * 40)),
            posted("claude", YES, ROUND_5_COMMIT, read=BEFORE),
            posted("codex", NO, ROUND_5_COMMIT, read=BEFORE),
            posted("codex", NO, ROUND_5_COMMIT, read=BETWEEN),
            posted("agy", YES, ROUND_5_COMMIT, read=BETWEEN),
        ],
        {},
        False,
    ),
    "claude has not reviewed since its request of the round before the last": (
        6,
        [*before_round(5, posted("claude", NO, "4" * 40)), posted("codex", YES, ROUND_5_COMMIT)],
        {},
        True,
    ),
    "nobody decided on codex's request of the round before the last": (6, [*before_round(5), posted("claude", YES, ROUND_5_COMMIT)], {}, True),
    "agy requested changes late, on the commit before the last": (
        6,
        [
            *before_round(5, posted("codex", YES, "4" * 40)),
            posted("claude", YES, ROUND_5_COMMIT),
            posted("codex", YES, ROUND_5_COMMIT),
            posted("agy", NO, "4" * 40),
        ],
        {},
        False,
    ),
    "agy requested changes last on codex's PR": (6, before_round(6, posted("agy", NO, ROUND_5_COMMIT)), {"branch": "codex/a-task"}, True),
}


@pytest.mark.parametrize("case", DECISIONS)
def test_from_round_6_on_no_review_starts_without_a_decision(run, not_awaited_log, case):
    number, reviews, pr, stops = DECISIONS[case]
    code, result, launcher = run(*reviews, github=FakeGitHub(**pr), argv=("--dry-run",))
    assert (code, result["output_state"], result["round"]) == ((1, "decision_needed", number) if stops else (0, "planned", number))
    if not stops:
        assert result["planned"]
        return
    for argv in [(), ("--dry-run",)]:
        code, result, launcher = run(*reviews, github=FakeGitHub(**pr), argv=argv)
        assert (code, result["output_state"], result["changed"], launcher.ran) == (1, "decision_needed", False, [])
        assert_says(result, f"round {number} decision by", *THE_DECISIONS, "manager", "run this command again")
    assert not not_awaited_log.exists()


NO_PAGES = "Sets x to 1."
# The PR on GitHub, the reviews it has, and whether the run stops because the description has no Pages line
PAGES_LINE_CASES: dict[str, tuple[dict, list[dict], bool]] = {
    "no line": ({"body": NO_PAGES}, [], True),
    "an empty description": ({"body": None}, [], True),
    "a PR by codex": ({"body": NO_PAGES, "opened_by": "nn-codex"}, [], True),
    "a title": ({"body": f"{NO_PAGES}\r\n\r\nPages: merge__HLD\r\n"}, [], False),
    "none, with a reason, in bold and lower case": ({"body": "**pages:** none, because no page names x."}, [], False),
    "none, without a reason": ({"body": f"Pages: none\r\n\r\n{NO_PAGES}"}, [], True),
    "nothing after the colon": ({"body": f"Pages:\r\n\r\n{NO_PAGES}"}, [], True),
    "in the middle of a line": ({"body": f"{NO_PAGES} Pages: merge__HLD"}, [], True),
    "an earlier commit was reviewed": ({"body": NO_PAGES}, [posted("codex", NO, OLD)], False),
    "an earlier commit was reviewed, and the push dismissed it": ({"body": NO_PAGES}, [posted("claude", YES, OLD, state="DISMISSED")], False),
    "the head was reviewed": ({"body": NO_PAGES}, [posted("claude", YES)], False),
    "only a dismissed review of the head": ({"body": NO_PAGES}, [posted("claude", YES, state="DISMISSED")], True),
}


@pytest.mark.parametrize("case", PAGES_LINE_CASES)
def test_no_first_review_starts_without_a_pages_line(run, not_awaited_log, case):
    pr, reviews, stops = PAGES_LINE_CASES[case]
    code, result, launcher = run(*reviews, github=FakeGitHub(**pr), argv=("--dry-run",))
    if not stops:
        assert (code, result["output_state"]) == (0, "planned") and result["planned"]
        return
    for argv in [(), ("--dry-run",)]:
        code, result, launcher = run(*reviews, github=FakeGitHub(**pr), argv=argv)
        assert (code, result["output_state"], result["changed"], launcher.ran) == (1, "pages_line_needed", False, [])
        edit = f"gh pr edit {NUMBER} --repo {REPO}".lower()
        assert_says(result, "pages: title, title", "pages: none, because reason", edit, "run this command again")
        assert_reasons_say(result, "Pages:")
    assert not not_awaited_log.exists()


NOT_STANDING = {
    "dismissed": {"state": "DISMISSED"},
    "against another base": {"base": "other"},
    "by another account": {"account": "agy"},
}


@pytest.mark.parametrize("why", NOT_STANDING)
def test_a_review_that_does_not_stand_does_not_count(run, why):
    not_standing = posted("claude", YES, **NOT_STANDING[why])
    others = [posted("codex", YES), posted("agy", YES)]
    assert run(not_standing, *others, argv=("--dry-run",))[1]["planned"] == ["claude"]
    code, result, _ = run(not_standing, *others, claude=FAILS)
    assert (code, result["output_state"]) == (1, "incomplete")


@pytest.mark.parametrize("reviewer", ["codex", "agy"])
def test_a_strangers_review_with_codexs_or_agys_marker_does_not_count(run, reviewer):
    others = [posted(other, YES) for other in ACCOUNTS if other != reviewer]
    assert run(posted(reviewer, YES, account="a-stranger"), *others, argv=("--dry-run",))[1]["planned"] == [reviewer]


def test_reviews_on_later_pages_count(run):
    reviews = [posted("claude", YES), posted("codex", YES), posted("agy", YES)]
    assert run(*reviews, github=FakeGitHub(page_size=1), argv=("--dry-run",))[1]["planned"] == []


# How it runs them


def test_codex_and_agy_run_at_the_same_time_and_one_answer_holds_all_reviews(run):
    agy_started = threading.Event()

    def codex_waits_for_agy(reviewer):
        if reviewer == "agy":
            agy_started.set()
        elif reviewer == "codex":
            assert agy_started.wait(timeout=20)

    code, result, launcher = run(during=codex_waits_for_agy, claude=NO)
    assert (code, result["output_state"], result["changed"], result["dry_run"]) == (1, NO, True, False)
    assert sorted(launcher.ran) == ["agy", "claude", "codex"]
    reviews = {review["reviewer"]: review for review in result["reviews"]}
    assert len(result["reviews"]) == 3
    for reviewer, verdict in {"claude": NO, "codex": YES, "agy": YES}.items():
        url = posted(reviewer, verdict)["html_url"]
        wanted = {"reviewer": reviewer, "verdict": verdict, "summary": f"Summary of {reviewer}.", "review_url": url}
        assert reviews[reviewer].items() >= wanted.items()
    (found,) = result["findings"]
    assert found.items() >= {**finding("important", summary="Found by claude."), "reviewer": "claude"}.items()


@pytest.mark.parametrize(
    ("earlier", "github", "does", "now"),
    [
        ([], FakeGitHub(branch="codex/a-task"), {}, once_agy_is_not_spared),
        ([posted("codex", NO, OLD)], FakeGitHub(), {"codex": FAILS}, once_agy_is_not_spared),
        ([posted("codex", NO, OLD)], FakeGitHub(**NO_TRIALS), {"codex": FAILS}, while_agy_is_spared),
    ],
    ids=["codex wrote it", "codex fails twice", "codex fails twice in a project without trials"],
)
def test_when_agy_is_not_spared_claude_runs_at_the_same_time_as_an_agy_in_codexs_place(run, earlier, github, does, now):
    claude_and_agy = threading.Barrier(2, timeout=20)
    code, result, launcher = run(*earlier, github=github, during=lambda name: name == "codex" or claude_and_agy.wait(), now=now, **does)
    assert (code, result["output_state"]) == (0, YES) and sorted(launcher.ran) == ["agy", "claude", *(["codex"] * 2 if does else [])]


# The reviews before the run, the PR, and what codex does
AGY_AFTER_CLAUDE = {
    "codex fails twice": ([], FakeGitHub(), {"codex": FAILS}),
    "codex fails twice on a risky program that agy has never reviewed": (
        [posted("codex", NO, OLD)],
        pr_that_changes("src/nn/design_to_main/merge/x.py"),
        {"codex": FAILS},
    ),
    "codex wrote it": ([], FakeGitHub(branch="codex/a-task"), {}),
    "plain pages": ([], pr_that_changes("docs/a.md"), {}),
    "a risky program": ([], pr_that_changes("src/nn/design_to_main/merge/x.py"), {}),
    "a risky program, whose first round ended before agy could start": (
        [posted("codex", NO, OLD)],
        pr_that_changes("src/nn/design_to_main/merge/x.py"),
        {},
    ),
    "agy had requested changes on an earlier commit": ([posted("codex", YES, OLD), posted("agy", NO, OLD)], FakeGitHub(), {}),
    "agy's second look": ([was("codex", YES), was("agy", NO)], FakeGitHub(), {}),
}


@pytest.mark.parametrize(("claude", "state"), [(YES, YES), (NO, NO), (FAILS, "incomplete"), ([FAILS, YES], YES)], ids=str)
@pytest.mark.parametrize("case", AGY_AFTER_CLAUDE)
def test_while_agy_is_spared_it_starts_only_once_claude_has_approved(run, not_awaited_log, case, claude, state):
    reviews, github, does = AGY_AFTER_CLAUDE[case]
    agy_began = threading.Event()
    seen = []  # whether claude's approval was on GitHub each time that agy began

    def look(reviewer):
        if reviewer == "claude":
            agy_began.wait(0.3)  # time for an agy that doesn't wait for claude
        elif reviewer == "agy":
            agy_began.set()
            seen.append(any(MARKERS["claude"].format(HEAD, "main", YES) in review["body"] for review in github.reviews))

    _, result, _launcher = run(*reviews, github=github, during=look, now=while_agy_is_spared, agy_works=LATE, claude=claude, **does)
    assert (result["output_state"], seen) == (state, [True] if state == YES else [])
    assert result["not_awaited"] == [] and not not_awaited_log.exists()


AGY_IS_WAITED_FOR = AGY_AFTER_CLAUDE | {
    "a risky program that claude and codex had approved before the run": (
        [posted("codex", YES), posted("claude", YES)],
        pr_that_changes("src/nn/design_to_main/merge/x.py"),
        {},
    ),
}


@pytest.mark.parametrize("case", AGY_IS_WAITED_FOR)
def test_the_request_of_an_agy_that_started_after_claudes_approval_is_in_the_answer(run, case):
    reviews, github, does = AGY_IS_WAITED_FOR[case]
    code, result, _ = run(*reviews, github=github, now=while_agy_is_spared, agy_works=LATE, agy=NO, **does)
    assert (code, result["output_state"], result["not_awaited"]) == (1, NO, [])
    assert [found["reviewer"] for found in result["findings"]] == ["agy"]


@pytest.mark.parametrize(
    ("reviews", "github", "does", "state", "ran"),
    [
        ([posted("claude", YES)], FakeGitHub(), {"codex": FAILS}, YES, ["codex", "codex", "agy"]),
        ([posted("claude", NO)], FakeGitHub(), {"codex": FAILS}, NO, ["codex", "codex"]),
        ([], pr_that_changes("src/nn/design_to_main/merge/x.py"), {"codex": NO}, NO, ["codex"]),
        ([posted("codex", NO, OLD), posted("codex", NO)], FakeGitHub(), {}, YES, ["agy", "claude"]),
        ([posted("codex", NO, OLD), posted("codex", NO)], pr_that_changes("src/nn/design_to_main/merge/x.py"), {}, YES, ["agy", "claude"]),
        ([posted("codex", NO, OLD), posted("agy", NO, OLD), posted("codex", NO)], FakeGitHub(), {}, NO, ["agy"]),
        ([was("codex", NO), was("agy", NO), posted("codex", NO)], FakeGitHub(), {}, NO, ["agy"]),
        ([], pr_that_changes("docs/a.md"), {"agy": FAILS}, YES, ["claude", "agy", "agy", "codex"]),
        ([], pr_that_changes("src/nn/design_to_main/merge/x.py"), {"agy": FAILS}, YES, ["codex", "claude", "agy", "agy"]),
    ],
    ids=[
        "claude approved before",
        "claude requested changes before",
        "claude isn't due",
        "tie-break",
        "tie-break on a risky program that agy has never reviewed",
        "codex repeats its request, and agy had requested changes on an earlier commit",
        "codex repeats its request, and agy had requested changes on the same head",
        "plain pages, and agy fails twice",
        "a risky program, and agy fails twice",
    ],
)
def test_who_runs_in_which_order_while_agy_is_spared(run, reviews, github, does, state, ran):
    _, result, launcher = run(*reviews, github=github, now=while_agy_is_spared, **does)
    assert (result["output_state"], launcher.ran) == (state, ran)


# The reviews before the run, what codex or agy does, and whose approval lets claude start, if it starts
CLAUDE_WAITS = {
    "first round": ([], {}, "codex"),
    "codex requests changes": ([], {"codex": NO}, None),
    "codex approves, and agy requests changes": ([], {"agy": NO}, None),
    "second look": ([was("codex", NO), was("agy", YES)], {}, "codex"),
    "tie-break": ([posted("codex", NO, OLD), posted("codex", NO)], {}, "agy"),
    "tie-break, and agy requests changes too": ([posted("codex", NO, OLD), posted("codex", NO)], {"agy": NO}, None),
}


@pytest.mark.parametrize("case", CLAUDE_WAITS)
def test_claude_starts_in_the_same_run_once_codexs_side_is_settled(run, case):
    reviews, does, approves = CLAUDE_WAITS[case]
    github, seen = FakeGitHub(), []

    def look(reviewer):
        if reviewer == "claude":
            seen.extend(review["user"]["login"] for review in github.reviews if MARKERS[approves].format(HEAD, "main", YES) in review["body"])

    code, result, launcher = run(*reviews, github=github, during=look, **does)
    assert (code, result["output_state"]) == ((0, YES) if approves else (1, NO))
    assert launcher.ran.count("claude") == (1 if approves else 0)
    assert seen == ([ACCOUNTS[approves][0]] if approves else [])


def test_a_review_that_stood_already_is_listed_without_a_summary(run):
    code, result, launcher = run(posted("claude", YES), posted("codex", YES), posted("agy", YES))
    assert (code, result["output_state"], result["changed"], launcher.ran) == (0, YES, False, [])
    assert sorted(review["reviewer"] for review in result["reviews"]) == ["agy", "claude", "codex"]
    assert all(review["summary"] is None and review["verdict"] == YES and review["review_url"] for review in result["reviews"])


@pytest.mark.parametrize(
    ("reviewer", "branch", "fails"),
    [("claude", "some_agent/a-task", FAILS), ("codex", "some_agent/a-task", NO_JSON), ("agy", "codex/a-task", FAILS)],
)
def test_a_review_that_fails_is_run_once_more(run, reviewer, branch, fails):
    code, result, launcher = run(github=FakeGitHub(branch=branch), **{reviewer: [fails, YES]})
    others = {"claude", "agy"} if reviewer == "agy" else set(ACCOUNTS)
    assert (code, result["output_state"]) == (0, YES) and sorted(launcher.ran) == sorted([*others, reviewer])
    assert not result["couldnt_review"]


def test_agy_replaces_codex_when_it_fails_twice(run):
    code, result, launcher = run(posted("claude", YES, OLD), posted("codex", NO, OLD), codex=FAILS)
    assert (code, result["output_state"]) == (0, YES) and sorted(launcher.ran) == ["agy", "claude", "codex", "codex"]
    (failed,) = result["couldnt_review"]
    assert failed["reviewer"] == "codex" and any("no usable answer" in reason for reason in failed["reasons"])


def test_an_agy_that_had_to_review_anyway_does_not_replace_a_codex_that_fails_twice(run):
    earlier = [posted("claude", YES, OLD), posted("codex", NO, OLD), posted("agy", NO, OLD)]
    for on_head, ran in (([], ["agy", "claude"]), ([posted("claude", YES), posted("agy", YES)], [])):
        code, result, launcher = run(*earlier, *on_head, codex=FAILS)
        assert (code, result["output_state"]) == (1, "incomplete") and sorted(launcher.ran) == [*ran, "codex", "codex"]
        assert [failed["reviewer"] for failed in result["couldnt_review"]] == ["codex"]
        assert_says(result, MANAGER)


def test_when_both_codex_and_agy_fail_the_result_is_incomplete(run):
    for earlier in ([], [posted("claude", YES, OLD), posted("codex", YES, OLD)]):
        code, result, launcher = run(*earlier, codex=FAILS, agy=FAILS)
        assert (code, result["output_state"]) == (1, "incomplete") and result["reasons"] and result["next_step"]
        assert sorted(launcher.ran) == ["agy", "agy", "claude", "codex", "codex"]
        assert sorted(failed["reviewer"] for failed in result["couldnt_review"]) == ["agy", "codex"]
        assert all(f"{reviewer} gave no usable answer" in " ".join(result["reasons"]) for reviewer in ("codex", "agy"))


def test_nobody_replaces_claude(run):
    code, result, launcher = run(claude=FAILS)
    assert (code, result["output_state"]) == (1, "incomplete") and sorted(launcher.ran) == ["agy", "claude", "claude", "codex"]


@pytest.mark.parametrize(
    ("branch", "agy", "state", "limit", "when"),
    [
        ("some_agent/a-task", YES, "incomplete", "You've hit your 5-hour limit · resets 7am (America/Los_Angeles)", "resets"),
        ("codex/a-task", NO, NO, "You've hit your session limit", "once an hour"),
    ],
    ids=["alone", "beside a request, and no time named"],
)
def test_when_claude_has_hit_a_usage_limit_the_author_waits_for_the_reset_and_tells_nobody(run, tmp_path, capsys, branch, agy, state, limit, when):
    world = World(tmp_path, capsys)
    world.claude = ClaudeError(limit)
    code, result, _ = run(github=FakeGitHub(branch=branch), claude=world.run(), agy=agy)
    assert (code, result["output_state"]) == (1, state)
    assert_reasons_say(result, limit)
    assert limit in result["next_step"]
    assert_says(result, "only claude's own review", "resets", when, "run this command again", "tell nobody")
    assert not says(result, "code_review_system_manager") and not says(result, "not before")


def test_the_author_does_not_replace_a_reviewer_that_fails_twice(run):
    code, result, launcher = run(github=FakeGitHub(branch="codex/a-task"), agy=FAILS)
    assert (code, result["output_state"]) == (1, "incomplete") and sorted(launcher.ran) == ["agy", "agy", "claude"]


def test_a_reviewer_that_has_reviewed_the_head_does_not_replace_the_other(run):
    earlier = [posted("codex", NO, OLD), posted("agy", NO, OLD), posted("agy", YES)]
    _, _, launcher = run(*earlier, codex=FAILS)
    assert sorted(launcher.ran) == ["claude", "codex", "codex"]


@pytest.mark.parametrize("reviewer", ["claude", "codex"])
def test_a_review_that_is_still_going_is_not_run_again_or_replaced(run, reviewer):
    code, result, launcher = run(posted("claude", YES, OLD), posted("codex", YES, OLD), **{reviewer: STILL_GOING})
    assert (code, result["output_state"], result["still_running"]) == (1, "incomplete", [reviewer])
    assert sorted(launcher.ran) == (["claude", "codex"] if reviewer == "claude" else ["codex"]) and not result["couldnt_review"]
    assert_says(result, "wait", reviewer, "push nothing", "run this command again")


def test_a_dry_run_shows_the_reviews_that_the_head_already_has(run):
    _, result, _ = run(posted("claude", YES), posted("codex", YES, OLD), argv=("--dry-run",))
    (review,) = result["reviews"]
    assert (review["reviewer"], review["verdict"], review["summary"]) == ("claude", YES, None) and review["review_url"]


# An agy that isn't awaited


@pytest.mark.parametrize(
    ("earlier", "codex", "code"),
    [([], YES, 0), ([posted("codex", YES, OLD), posted("agy", NO, OLD)], NO, 1)],
    ids=["first round, codex approves", "agy had requested changes, and codex does now"],
)
def test_it_answers_without_an_agy_that_posts_after_claude_and_codex(run, not_awaited_log, earlier, codex, code):
    exit_code, result, launcher = run(*earlier, agy_works=LATE, codex=codex, agy=NO)
    assert (exit_code, result["output_state"], result["not_awaited"]) == (code, codex, ["agy"])
    assert len(launcher.started) == 1 and not launcher.waited and sorted(launcher.ran) == ["agy", *(["claude"] if codex == YES else []), "codex"]
    assert not result["couldnt_review"] and not result["still_running"]
    assert "agy" not in [found["reviewer"] for found in result["findings"]] + [review["reviewer"] for review in result["reviews"]]
    assert_says(result, "don't wait", *(["merge", "decline"] if codex == YES else ["push"]), "run this command again")
    (line,) = map(json.loads, not_awaited_log.read_text().splitlines())
    assert line.items() >= {"repo": REPO, "number": NUMBER, "head_sha": HEAD, "branch": "some_agent/a-task"}.items()
    at = datetime.fromisoformat(line["at"])
    assert abs(datetime.now(UTC) - (at if at.tzinfo else at.replace(tzinfo=UTC))) < timedelta(minutes=5)


def test_each_run_that_does_not_wait_adds_a_line_to_the_log(run, not_awaited_log):
    for head in (HEAD, "d" * 40):
        run(github=FakeGitHub(head=head), agy_works=LATE)
    assert [json.loads(line)["head_sha"] for line in not_awaited_log.read_text().splitlines()] == [HEAD, "d" * 40]


@pytest.mark.parametrize("agy_works", [AT_ONCE, AFTER_CODEX, POSTS_AFTER_CODEX])
def test_the_answer_holds_the_findings_of_an_agy_that_posts_in_time(run, not_awaited_log, agy_works):
    code, result, launcher = run(agy_works=agy_works, agy=NO)
    assert (code, result["output_state"], len(launcher.started)) == (1, NO, 1)
    assert not result["not_awaited"] and not not_awaited_log.exists()
    assert [(found["reviewer"], found["summary"]) for found in result["findings"]] == [("agy", "Found by agy.")]
    (review,) = [review for review in result["reviews"] if review["reviewer"] == "agy"]
    assert (review["verdict"], review["summary"]) == (NO, "Summary of agy.")


def test_a_request_that_agy_posts_just_as_the_answer_is_made_is_not_lost(run, not_awaited_log):
    """It is in the answer, or the commit is in the log, from which late_agy_finding_alert tells the author."""
    _, result, _ = run(agy_works=WHEN_POLLED, agy=NO)
    assert result["output_state"] == NO or (result["not_awaited"] == ["agy"] and not_awaited_log.exists())


@pytest.mark.parametrize("why", ["dismissed", "against another base"])
def test_an_agy_review_that_does_not_stand_is_not_waited_for_as_if_posted(run, not_awaited_log, why):
    code, result, launcher = run(posted("agy", NO, **NOT_STANDING[why]), agy_works=LATE)
    assert (code, result["output_state"], result["not_awaited"]) == (0, YES, ["agy"])
    assert not launcher.waited and len(not_awaited_log.read_text().splitlines()) == 1


@pytest.mark.parametrize(("earlier", "does"), [([], NO_JSON), ([posted("agy", NO, OLD)], FAILS)], ids=["first round", "agy had requested changes"])
def test_an_agy_that_fails_before_claude_and_codex_are_done_is_named_and_not_run_again(run, not_awaited_log, earlier, does):
    code, result, launcher = run(*earlier, agy=does)
    assert (code, result["output_state"], launcher.ran.count("agy")) == (0, YES, 1)
    (failed,) = result["couldnt_review"]
    assert failed["reviewer"] == "agy" and failed["reasons"]
    assert does == NO_JSON or "agy gave no usable answer" in " ".join(failed["reasons"])
    assert not result["not_awaited"] and not result["still_running"] and not not_awaited_log.exists()
    assert_says(result, "merge", "agy", "couldn't review")


@pytest.mark.parametrize("earlier", [[], [posted("agy", NO, OLD)]], ids=["first round", "agy had requested changes"])
def test_the_merge_does_not_need_an_agy_that_was_busy_with_an_earlier_review(run, not_awaited_log, earlier):
    code, result, launcher = run(*earlier, agy=STILL_GOING)
    assert (code, result["output_state"], launcher.ran.count("agy")) == (0, YES, 1)
    assert not result["not_awaited"] and not result["still_running"] and not result["couldnt_review"]
    assert_reasons_say(result, "agy was still busy")
    assert not not_awaited_log.exists()


def run_real_agy_tool_on_a_reviewed_head(tmp_path, capsys, review: dict) -> tuple[int, dict]:
    """The exit code and the result of agy's tool when this review of the head stands already. It starts no reviewer."""
    token_file, github = tmp_path / "github-token", FakeGitHub(login="nn-agy")
    token_file.write_text("github_pat_made_up\n")
    add_reviews(github, review)
    argv = [str(NUMBER), "--reviewer", "agy", "--token-file", str(token_file)]
    fakes = {
        "review": None,
        "build_gh": lambda _: github,
        "installation_settings": let_companies_read(tmp_path / "installation_settings.json", {REPO: BOTH_COMPANIES}),
    }
    code, result = run_command(run_pull_request_second_family_review_cli, argv, capsys, **fakes)
    assert (code, result["output_state"]) == (1, "already_reviewed")
    return code, result


@pytest.mark.parametrize(
    ("posts_during", "agy", "words"),
    [("claude", STILL_GOING, "was posted by a run that began earlier"), ("agy", None, "already reviewed")],
    ids=["later", "before the started agy looked"],  # agy None: what agy's real tool prints then
)
@pytest.mark.parametrize(("verdict", "code"), [(YES, 0), (NO, 1)])
def test_the_review_that_an_earlier_runs_agy_posts_during_a_rerun_counts(run, tmp_path, capsys, not_awaited_log, verdict, code, posts_during, agy, words):
    github, review = FakeGitHub(), posted("agy", verdict)
    agy = agy or run_real_agy_tool_on_a_reviewed_head(tmp_path, capsys, review)

    def earlier_agy_posts(reviewer):
        if reviewer == posts_during:
            add_reviews(github, review, place=30)

    exit_code, result, launcher = run(posted("codex", YES), github=github, during=earlier_agy_posts, agy=agy)
    assert (exit_code, result["output_state"], launcher.ran.count("agy")) == (code, verdict, 1)
    assert ("agy", verdict, review["html_url"]) in [(shown["reviewer"], shown["verdict"], shown["review_url"]) for shown in result["reviews"]]
    assert not [found for found in result["findings"] if found["reviewer"] == "agy"]
    assert_reasons_say(result, words)
    assert not result["not_awaited"] and not result["still_running"] and not result["couldnt_review"] and not not_awaited_log.exists()


def test_the_help_says_that_agys_review_may_still_run_afterwards(capsys):
    with pytest.raises(SystemExit) as exited:
        run_pull_request_needed_reviews_cli(["--help"])
    said = " ".join(capsys.readouterr().out.split())
    assert exited.value.code == 0 and "agy" in said and "after this command has ended" in said


AWAITED = {
    "codex wrote it": ([], "codex/a-task"),
    "tie-break": ([posted("codex", NO, OLD), posted("claude", YES), posted("codex", NO)], "some_agent/a-task"),
}


@pytest.mark.parametrize("case", AWAITED)
def test_it_waits_for_agy_when_codex_is_the_author_and_in_a_tie_break(run, not_awaited_log, case):
    reviews, branch = AWAITED[case]
    code, result, launcher = run(*reviews, github=FakeGitHub(branch=branch), agy_works=LATE)
    assert (code, result["output_state"]) == (0, YES)
    assert launcher.ran.count("agy") == 1 and launcher.started == []
    assert not result["not_awaited"] and not not_awaited_log.exists()


@pytest.mark.parametrize(("agy", "runs"), [(YES, 1), ([FAILS, YES], 2), ([NO_JSON, YES], 2)], ids=str)
def test_when_codex_fails_twice_it_waits_for_the_agy_that_it_started(run, not_awaited_log, agy, runs):
    code, result, launcher = run(agy_works=LATE, codex=FAILS, agy=agy)
    assert (code, result["output_state"], launcher.waited) == (0, YES, True)
    assert launcher.ran.count("agy") == runs and len(launcher.started) == 1
    assert [failed["reviewer"] for failed in result["couldnt_review"]] == ["codex"]
    assert not result["not_awaited"] and not not_awaited_log.exists()


# The verdict


@pytest.mark.parametrize("asks", ["claude", "codex", "agy"])
def test_one_request_for_changes_on_the_head_is_open(run, asks):
    code, result, _ = run(**{asks: NO})
    assert (code, result["output_state"]) == (1, NO) and result["next_step"]
    standing = [posted(reviewer, NO if reviewer == asks else YES) for reviewer in ACCOUNTS]
    code, result, launcher = run(*standing)
    assert (code, result["output_state"], launcher.ran) == (1, NO, [])


@pytest.mark.parametrize(("verdict", "code"), [(YES, 0), (NO, 1)])
def test_agy_decides_when_codex_had_repeated_its_request(run, verdict, code):
    exit_code, result, launcher = run(posted("codex", NO, OLD), posted("claude", YES), posted("codex", NO), agy=verdict)
    assert (exit_code, result["output_state"], launcher.ran) == (code, verdict, ["agy"])


AGY_REPEATS_ITS_REQUEST_AND_CODEX_APPROVES = {
    "in this run": ([posted("agy", NO, OLD)], {"agy": NO}),
    "already on the head": ([posted("agy", NO, OLD), posted("claude", YES), posted("codex", YES), posted("agy", NO)], {}),
    "in this run, and claude fails": ([posted("agy", NO, OLD)], {"agy": NO, "claude": FAILS}),
    "codex approves after it": ([posted("agy", NO, OLD), posted("claude", YES), posted("agy", NO)], {}),
}


@pytest.mark.parametrize("case", AGY_REPEATS_ITS_REQUEST_AND_CODEX_APPROVES)
def test_a_repeated_request_by_agy_alone_stays_open_and_the_author_settles_it(run, case):
    reviews, does = AGY_REPEATS_ITS_REQUEST_AND_CODEX_APPROVES[case]
    code, result, _ = run(*reviews, **does)
    assert (code, result["output_state"]) == (1, NO) and not says(result, MANAGER)
    assert_says(result, "decline", "push nothing", "codex has approved", "merge", "once claude has approved")


# The second look: the same reviewer reviews the same head once the description has changed


def first_round(asks: str) -> list[dict]:
    """asks requested changes, after the others had approved, and then the description changed."""
    return [*(was(reviewer, YES) for reviewer in ACCOUNTS if reviewer != asks), was(asks, NO)]


@pytest.mark.parametrize("asks", ACCOUNTS)
def test_only_the_reviewer_that_requested_changes_looks_again_and_can_approve(run, not_awaited_log, asks):
    code, result, launcher = run(*first_round(asks), agy_works=LATE)
    assert (code, result["output_state"], result["round"], launcher.ran) == (0, YES, 1, [asks])
    assert launcher.started == [] and not result["not_awaited"] and not not_awaited_log.exists()


@pytest.mark.parametrize(("asks", "decides"), [("claude", MANAGER), ("codex", "agy"), ("agy", "codex")])
def test_a_request_that_is_repeated_on_the_same_head_stays_open_and_the_next_step_names_who_decides(run, asks, decides):
    code, result, launcher = run(*first_round(asks), **{asks: NO})
    assert (code, result["output_state"], result["round"], launcher.ran) == (1, NO, 1, [asks])
    assert_says(result, "push nothing", "run this command again", decides)
    if decides != MANAGER:
        assert_says(result, "leave the description as it is")
        assert not says(result, MANAGER)


@pytest.mark.parametrize(("verdict", "code"), [(YES, 0), (NO, 1)])
def test_agy_decides_when_codex_repeated_its_request_on_the_same_head(run, verdict, code):
    slow_agy = [was("claude", YES), was("codex", NO), posted("codex", NO), was("agy", YES)]  # its approval of the old description comes last
    agy_had_to_review = [posted("agy", NO, OLD), *slow_agy]
    for reviews in ([*first_round("codex"), posted("codex", NO)], slow_agy, agy_had_to_review):
        exit_code, result, launcher = run(*reviews, agy=verdict, agy_works=LATE)
        assert (exit_code, result["output_state"], launcher.ran, launcher.started) == (code, verdict, ["agy"], [])


def test_codex_looks_again_when_agy_repeated_its_request_on_the_same_head_and_the_author_settles_it(run):
    code, result, launcher = run(*first_round("agy"), posted("agy", NO))
    assert (code, result["output_state"], launcher.ran) == (1, NO, ["codex"]) and not says(result, MANAGER)
    assert_says(result, "decline", "push nothing", "codex has approved", "merge", "once claude has approved")


def test_when_codex_cannot_decide_on_the_request_that_agy_repeated_the_manager_does(run):
    code, result, launcher = run(*first_round("agy"), posted("agy", NO), codex=FAILS)
    assert (code, result["output_state"], launcher.ran) == (1, NO, ["codex", "codex"])
    assert_says(result, "push nothing", MANAGER, "couldn't review", "codex")
    assert not says(result, "codex has approved")


@pytest.mark.parametrize(("verdict", "code"), [(YES, 0), (NO, 1)])
def test_it_waits_for_agys_second_look_when_codex_looks_again_too(run, not_awaited_log, verdict, code):
    reviews = [was("claude", YES), was("codex", NO), was("agy", NO)]
    exit_code, result, launcher = run(*reviews, agy_works=LATE, agy=verdict)
    assert (exit_code, result["output_state"], result["not_awaited"]) == (code, verdict, [])
    assert sorted(launcher.ran) == ["agy", "codex"] and launcher.started == [] and not not_awaited_log.exists()
    assert [found["reviewer"] for found in result["findings"]] == (["agy"] if verdict == NO else [])


def test_codex_does_not_decide_on_agys_repeated_request_beside_one_by_claude(run):
    code, result, launcher = run(was("codex", YES), was("claude", NO), was("agy", NO), claude=NO, agy=NO)
    assert (code, result["output_state"]) == (1, NO) and sorted(launcher.ran) == ["agy", "claude"]
    assert_says(result, "push nothing", MANAGER)
    assert not says(result, "leave the description as it is") and not says(result, "codex has approved")  # as when codex can decide
    repeated = [was("codex", YES), was("claude", NO), was("agy", NO), posted("claude", NO), posted("agy", NO)]
    code, result, launcher = run(*repeated)
    assert (code, result["output_state"], launcher.ran) == (1, NO, [])


def test_the_reviews_hold_a_request_whose_second_look_is_missing(run):
    for asks, options in (("codex", {"argv": ("--dry-run",)}), ("claude", {"claude": FAILS})):
        _, result, _ = run(*first_round(asks), **options)
        verdicts = {review["reviewer"]: review["verdict"] for review in result["reviews"]}
        assert verdicts == {reviewer: NO if reviewer == asks else YES for reviewer in ACCOUNTS} and len(result["reviews"]) == 3


# The reviews before the run, the PR's branch, what the reviewers do, the state after it and who ran
SECOND_LOOK_FAILS = {
    "codex, and agy approves now": (first_round("codex"), "", {"codex": FAILS}, YES, ["codex", "codex", "agy"]),
    "codex, and agy requests changes now": (first_round("codex"), "", {"codex": FAILS, "agy": NO}, NO, ["codex", "codex", "agy"]),
    "codex, and agy approved only before the request": (
        first_round("codex"),
        "",
        {"codex": FAILS, "agy": FAILS},
        "incomplete",
        ["codex", "codex", "agy", "agy"],
    ),
    "codex, and agy approves now but had to look again itself": (
        [was("claude", YES), was("codex", NO), was("agy", NO)],
        "",
        {"codex": FAILS},
        "incomplete",
        ["codex", "codex", "agy"],
    ),
    "agy, in whose place codex isn't run": (first_round("agy"), "", {"agy": FAILS}, "incomplete", ["agy", "agy"]),
    "agy, and codex's own second look approves": (
        [was("claude", YES), was("codex", NO), was("agy", NO)],
        "",
        {"agy": FAILS},
        "incomplete",
        ["codex", "agy", "agy"],
    ),
    "codex, and agy approved after the request but read the same description": (
        [was("claude", YES), was("codex", NO), was("agy", YES)],
        "",
        {"codex": FAILS, "agy": FAILS},
        "incomplete",
        ["codex", "codex", "agy", "agy"],
    ),
    "codex, which had repeated its request, and agy approves now": (
        [was("claude", YES), was("codex", NO), posted("codex", NO, read=BETWEEN)],
        "",
        {"codex": FAILS},
        YES,
        ["codex", "codex", "agy"],
    ),
    "codex, which had repeated its request, and agy approved after that but read the first description": (
        [was("claude", YES), was("codex", NO), posted("codex", NO, read=BETWEEN), was("agy", YES)],
        "",
        {"codex": FAILS, "agy": FAILS},
        "incomplete",
        ["codex", "codex", "agy", "agy"],
    ),
    "codex on a new commit, and agy, which had to review it too, approved the same description and approves now": (
        [posted("codex", NO, OLD), posted("agy", NO, OLD), was("claude", YES), was("codex", NO), was("agy", YES)],
        "",
        {"codex": FAILS},
        YES,
        ["codex", "codex", "agy"],
    ),
    "codex on a new commit, and agy, which had to review it too, approved the same description": (
        [posted("codex", NO, OLD), posted("agy", NO, OLD), was("claude", YES), was("codex", NO), was("agy", YES)],
        "",
        {"codex": FAILS, "agy": FAILS},
        "incomplete",
        ["codex", "codex", "agy", "agy"],
    ),
    "agy, and codex approved today's description before agy's request on the old one came": (
        [was("claude", YES), posted("codex", YES), was("agy", NO)],
        "",
        {"agy": FAILS},
        "incomplete",
        ["agy", "agy"],
    ),
    "agy, on codex's PR": ([was("claude", YES), was("agy", NO)], "codex/a-task", {"agy": FAILS}, "incomplete", ["agy", "agy"]),
    "codex on a new commit, and agy, which had to review it too, approved it before claude's second look": (
        [posted("codex", NO, OLD), posted("agy", NO, OLD), was("agy", YES), was("claude", NO)],
        "",
        {"codex": FAILS},
        "incomplete",
        ["claude", "codex", "codex"],
    ),
    "claude, for whom nobody stands in": (first_round("claude"), "", {"claude": FAILS}, "incomplete", ["claude", "claude"]),
    "codex, and claude repeats its request": (
        [was("agy", YES), was("claude", NO), was("codex", NO)],
        "",
        {"claude": NO, "codex": FAILS},
        NO,
        ["claude", "codex", "codex", "agy"],
    ),
}


@pytest.mark.parametrize("case", SECOND_LOOK_FAILS)
def test_when_a_second_look_fails_only_an_approval_from_after_the_request_settles_it(run, case):
    reviews, branch, does, state, ran = SECOND_LOOK_FAILS[case]
    github = FakeGitHub(branch=branch or "some_agent/a-task")
    code, result, launcher = run(*reviews, github=github, **does)
    assert (code, result["output_state"]) == (0 if state == YES else 1, state)
    assert sorted(launcher.ran) == sorted(ran)
    failed = {reviewer for reviewer, what in does.items() if what == FAILS}
    assert {each["reviewer"] for each in result["couldnt_review"]} == failed
    if state == "incomplete" and "claude" not in failed:
        assert_says(result, MANAGER, *failed)


def post_during(github: FakeGitHub, starts: str, *reviews: dict) -> Callable[[str], None]:
    """Has GitHub get these reviews when the reviewer named by starts begins."""

    def post(reviewer):
        if reviewer == starts:
            add_reviews(github, *reviews)

    return post


def test_claude_waits_after_a_first_request_by_agy_that_comes_during_the_run_whichever_description_it_read(run):
    github = FakeGitHub()
    code, result, launcher = run(was("codex", NO), github=github, during=post_during(github, "codex", posted("agy", NO, read=BEFORE)))
    assert (code, result["output_state"], launcher.ran) == (1, NO, ["codex"])


@pytest.mark.parametrize(
    ("looks_again", "verdict", "had_approved", "read"),
    [
        ("codex", YES, "claude", BEFORE),
        ("claude", YES, "codex", BEFORE),
        ("codex", YES, "claude", TODAYS),
        ("codex", NO, "claude", BEFORE),
        ("codex", NO, "claude", TODAYS),
    ],
)
def test_a_first_request_by_agy_that_comes_during_a_second_look_stays_open(run, looks_again, verdict, had_approved, read):
    github = FakeGitHub()
    late_request = post_during(github, looks_again, posted("agy", NO, read=read))
    code, result, launcher = run(was(had_approved, YES), was(looks_again, NO), github=github, during=late_request, **{looks_again: verdict})
    assert (code, result["output_state"], launcher.ran) == (1, NO, [looks_again])
    assert {review["reviewer"]: review["verdict"] for review in result["reviews"]} == {looks_again: verdict, had_approved: YES, "agy": NO}
    assert_says(result, "push", "decline", "description", "run this command again")  # the author answers agy first, also if codex repeats its request
    assert not says(result, "leave the description as it is") and not says(result, MANAGER)
    assert says(result, AGY_AGREES) == (verdict == NO and read == TODAYS)  # only then has agy read why the author declined what codex repeats


DISMISSED_BY_A_PUSH = [posted("claude", YES, OLD, state="DISMISSED"), posted("codex", YES, OLD, state="DISMISSED")]
REQUEST_THAT_CODEX_COULD_NOT_SEE_ANSWERED = {
    "comes during codex's review": ([], "codex", {"agy": STILL_GOING}),
    "comes during the run, after codex's review": ([posted("codex", YES)], "claude", {"agy": STILL_GOING}),
    "comes during the run, after an older request": ([posted("agy", NO, OLDER)], "codex", {"agy": STILL_GOING}),
    "came before the run, after codex's review": ([posted("codex", YES), posted("agy", NO, OLD)], None, {"agy_works": LATE}),
    "came before the run, after both reviews": ([posted("claude", YES), posted("codex", YES), posted("agy", NO, OLD)], None, {"agy": FAILS}),
    "came after codex's review, and dismissed reviews came before both": (
        [*DISMISSED_BY_A_PUSH, posted("codex", YES), posted("agy", NO, OLD), posted("claude", YES)],
        None,
        {"agy_works": LATE},
    ),
}


@pytest.mark.parametrize("case", REQUEST_THAT_CODEX_COULD_NOT_SEE_ANSWERED)
def test_a_request_on_an_earlier_commit_whose_answer_codex_could_not_read_does_not_stop_the_merge(run, case):
    reviews, starts, does = REQUEST_THAT_CODEX_COULD_NOT_SEE_ANSWERED[case]
    github = FakeGitHub()
    code, result, _ = run(*reviews, github=github, during=post_during(github, starts, posted("agy", NO, OLD)), **does)
    assert (code, result["output_state"]) == (0, YES)
    assert_reasons_say(result, OLD[:7])
    assert_says(result, OLD[:7], "before you merge", "follow-up", "agent_tasks__list", "do harm", "push nothing")


def test_when_claude_fails_a_request_that_came_too_late_for_codex_leaves_the_next_step_as_it_is(run):
    code, result, _ = run(posted("codex", YES), posted("agy", NO, OLD), agy_works=LATE, claude=FAILS)
    assert (code, result["output_state"]) == (1, "incomplete")
    assert_reasons_say(result, OLD[:7])
    assert result["next_step"] == run(posted("codex", YES), agy_works=LATE, claude=FAILS)[1]["next_step"]


SETTLED = {
    "codex reviews after it": ([posted("agy", NO, OLD)], [], {"agy_works": LATE}),
    "codex had reviewed after it": ([posted("agy", NO, OLD), posted("claude", YES), posted("codex", YES)], [], {"agy_works": LATE}),
    "codex had reviewed after it, and dismissed reviews came before it": (
        [*DISMISSED_BY_A_PUSH, posted("agy", NO, OLD), posted("codex", YES), posted("claude", YES)],
        [],
        {"agy_works": LATE},
    ),
    "agy approves the head": ([], [posted("agy", NO, OLD)], {"agy": YES}),
    "agy approves a later commit during the run": ([posted("agy", NO, OLDER)], [posted("agy", YES, OLD)], {"agy": STILL_GOING}),
}


@pytest.mark.parametrize("case", SETTLED)
def test_a_request_by_agy_on_an_earlier_commit_can_be_settled(run, case):
    reviews, during, does = SETTLED[case]
    github = FakeGitHub()
    code, result, _ = run(*reviews, github=github, during=post_during(github, "codex", *during), **does)
    assert (code, result["output_state"]) == (0, YES)
    assert not says(result, OLD[:7]) and OLD[:7] not in " ".join(result["reasons"])


def test_an_open_request_on_the_head_comes_before_agys_on_an_earlier_commit(run):
    github = FakeGitHub()
    code, result, _ = run(github=github, during=post_during(github, "codex", posted("agy", NO, OLD)), claude=NO, agy=STILL_GOING)
    assert (code, result["output_state"], result["round"]) == (1, NO, 2)  # agy's review of the earlier commit came during the run
    assert_reasons_say(result, OLD[:7])
    assert_says(result, "push", "run this command again")


@pytest.mark.parametrize(("agy_works", "in_turn"), [(AFTER_CODEX, ("codex", "agy")), (AT_ONCE, ("agy", "codex"))], ids=["codex first", "agy first"])
def test_an_approval_by_an_agy_that_had_to_review_anyway_does_not_close_codexs_request(run, agy_works, in_turn):
    earlier = [posted("claude", YES, OLD), posted("codex", NO, OLD), posted("agy", NO, OLD)]
    code, result, launcher = run(*earlier, agy_works=agy_works, codex=NO)
    assert (code, result["output_state"]) == (1, NO) and sorted(launcher.ran) == ["agy", "codex"]
    assert_says(result, "push nothing", MANAGER)
    assert CLAUDES_REVIEW_ALONE in result["next_step"]
    on_head = [posted("claude", YES), *(posted(reviewer, NO if reviewer == "codex" else YES) for reviewer in in_turn)]
    code, result, launcher = run(*earlier, *on_head)
    assert (code, result["output_state"], launcher.ran) == (1, NO, [])


def test_the_tie_break_does_not_start_in_the_run_that_repeats_the_request(run):
    code, result, launcher = run(posted("codex", NO, OLD), codex=NO)
    assert (code, result["output_state"], launcher.ran) == (1, NO, ["codex"])


AGYS_APPROVAL = {
    "codex failed": ({"codex": FAILS}, 0, YES, ["codex"], []),
    "codex still runs": ({"codex": STILL_GOING}, 1, "incomplete", [], ["codex"]),
    "codex failed and agy still runs": ({"codex": FAILS, "agy": STILL_GOING}, 1, "incomplete", ["codex"], ["agy"]),
}


@pytest.mark.parametrize("case", AGYS_APPROVAL)
def test_agys_approval_is_enough_if_codex_failed_but_not_if_a_review_still_runs(run, case):
    does, code, state, failed, still_running = AGYS_APPROVAL[case]
    exit_code, result, _ = run(**does)
    assert (exit_code, result["output_state"], result["still_running"]) == (code, state, still_running)
    assert [each["reviewer"] for each in result["couldnt_review"]] == failed


def test_an_approval_of_the_other_does_not_close_claudes_request(run):
    repeated = [posted("claude", NO, OLD), posted("codex", NO, OLD), posted("claude", NO), posted("codex", NO)]
    code, result, launcher = run(*repeated, agy=YES)
    assert (code, result["output_state"], launcher.ran) == (1, NO, ["agy"])


def test_an_approval_that_is_not_on_github_does_not_count(run):
    code, result, _ = run(claude=SILENT)
    assert (code, result["output_state"]) == (1, "incomplete")


@pytest.mark.parametrize("author", ["codex", "agy"])
def test_an_approval_by_the_author_does_not_count(run, author):
    other = {"codex": "agy", "agy": "codex"}[author]
    code, result, _ = run(posted("claude", YES), posted(author, YES), github=FakeGitHub(branch=f"{author}/a-task"), **{other: FAILS})
    assert (code, result["output_state"]) == (1, "incomplete")


@pytest.mark.parametrize(
    ("change", "state"),
    [({"head": "d" * 40}, "incomplete"), ({"base": "other"}, "incomplete"), ({"state": "closed"}, "not_open")],
    ids=["head", "base", "closed"],
)
@pytest.mark.parametrize("branch", ["some_agent/a-task", "codex/a-task"], ids=["claude waits", "codex wrote it"])
def test_a_pr_that_changes_during_the_reviews_is_not_approved(run, change, state, branch):
    """The reviews are of the PR as it is after the change, so they approve what GitHub shows at the end. A claude that waited isn't started."""
    github = FakeGitHub(branch=branch)

    def change_pr(_):
        for name, value in change.items():
            setattr(github, name, value)

    code, result, launcher = run(github=github, during=change_pr)
    assert (code, result["output_state"]) == (1, state) and result["reasons"]
    assert sorted(launcher.ran) == (["agy", "claude"] if branch == "codex/a-task" else ["agy", "codex"])
    if state == "incomplete":
        assert_says(result, "push nothing", "run this command again")


def test_a_pr_that_changes_during_the_reviews_need_not_wait_for_agy(run):
    github = FakeGitHub()
    _, result, _ = run(github=github, during=lambda _: setattr(github, "head", "d" * 40), agy_works=LATE)
    assert result["output_state"] == "incomplete" and result["not_awaited"] == ["agy"]
    assert_says(result, "don't wait", "push nothing", "run this command again")


def test_a_closed_pr_gets_no_review(run):
    code, result, launcher = run(github=FakeGitHub(state="closed", body=NO_PAGES))
    assert (code, result["output_state"], result["changed"], launcher.ran) == (1, "not_open", False, [])
    assert result["round"] is None


def test_a_pr_that_conflicts_gets_no_review_and_is_not_approved(run):
    for argv in [(), ("--dry-run",)]:
        code, result, launcher = run(posted("claude", YES, base="stable"), argv=argv, github=FakeGitHub(mergeable=False, base="stable"))
        assert (code, result["output_state"], result["changed"], result["planned"], launcher.ran) == (1, "incomplete", False, [], [])
        assert [review["reviewer"] for review in result["reviews"]] == ["claude"]
        assert_says(result, "git merge origin/stable", "run this command again")
    code, result, launcher = run(*before_round(6), github=FakeGitHub(mergeable=False))
    assert (code, result["output_state"], launcher.ran) == (1, "incomplete", [])
    code, result, launcher = run(github=FakeGitHub(mergeable=False, body=NO_PAGES))
    assert (code, result["output_state"], launcher.ran) == (1, "incomplete", [])
    github = FakeGitHub(mergeable=None)
    code, result, launcher = run(github=github, sleep=lambda _: setattr(github, "mergeable", False))
    assert (code, result["output_state"], launcher.ran) == (1, "incomplete", [])
    github.mergeable = None
    code, result, _ = run(github=github)
    assert (code, result["output_state"]) == (0, "approve")
    code, result, _ = run(github=github, during=lambda _: setattr(github, "mergeable", False))
    assert (code, result["output_state"]) == (1, "incomplete")
    assert_says(result, "git merge origin/main")


def test_a_diff_that_is_too_large_for_the_reviewers_is_too_large(run):
    code, result, _ = run(claude="too_large", codex="too_large", agy="too_large")
    assert (code, result["output_state"], result["changed"]) == (1, "too_large", False)
    assert_says(result, "split")


def test_when_github_cannot_be_read_the_result_is_an_error(run):
    code, _, launcher = run(github=FakeGitHub(refuse="pulls"))
    assert code == 2 and launcher.ran == []
    github = FakeGitHub()
    code, result, _ = run(github=github, during=lambda _: setattr(github, "refuse", "pulls"), codex=NO)
    assert (code, result["changed"], result["head_sha"]) == (2, True, HEAD)
    assert [(found["reviewer"], found["summary"]) for found in result["findings"]] == [("codex", "Found by codex.")]


# What the author does next


THE_DECISIONS = ["take out", "split", "rewrite", "simpler promise", "count", "go on"]


def says(result: dict, words: str) -> bool:
    """next_step holds the words, in any letter case. The launcher's name, nn-merge-gate, isn't the word merge."""
    return words in result["next_step"].lower().replace("nn-merge-gate", "")


def assert_says(result: dict, *promised: str) -> None:
    assert all(says(result, words) for words in promised), result["next_step"]


def test_after_an_approval_the_next_step_is_to_merge(run):
    assert_says(run()[1], "decline", "merge", "only if it is a plain bug", "run this command again")
    assert_says(run(codex=FAILS)[1], "merge", "codex", "couldn't review")


@pytest.mark.parametrize("case", ["approved", *AGY_REPEATS_ITS_REQUEST_AND_CODEX_APPROVES])
def test_the_next_step_names_the_page_on_merging_for_that_repo(run, case):
    reviews, does = AGY_REPEATS_ITS_REQUEST_AND_CODEX_APPROVES.get(case, ([], {}))
    assert_says(run(*reviews, **does)[1], "merge as the merge skill says")
    result = run(*reviews, repo="nedsnodes/zebra", **does)[1]
    assert_says(result, "hand the PR over to whoever may merge it in this project, as external_projects__AA (in ~/NN-pages) says".lower())
    assert not says(result, "merge skill")


LOST_TIE_BREAK = "agy, in the tie-break after codex repeated its request"
CLAUDES_REVIEW_ALONE = f"nn-merge-gate claude_review {NUMBER} --repo {REPO}"
AGY_AGREES = "agy agrees with"  # the author must fix these findings of codex, and may no longer decline them
FIRST_REQUESTS = {
    "first round": ([], {"codex": NO}),
    "first round, agy": ([], {"agy": NO}),
    "first round, agy, already on the head": ([posted("claude", YES), posted("codex", YES), posted("agy", NO)], {}),
    "agy had approved, and requests changes now": (
        [posted("codex", YES, OLD), posted("agy", YES, OLD), posted("claude", YES), posted("codex", YES), posted("agy", NO)],
        {},
    ),
    "first round, claude and agy": ([], {"claude": NO, "agy": NO}),
    "first round, codex and agy": ([], {"codex": NO, "agy": NO}),
    LOST_TIE_BREAK: ([posted("codex", NO, OLD), posted("claude", YES), posted("codex", NO)], {"agy": NO}),
    "claude had requested changes, and codex does now": ([posted("claude", NO, OLD), posted("codex", YES, OLD)], {"codex": NO}),
    "codex had requested changes, and claude does now": ([posted("claude", YES, OLD), posted("codex", NO, OLD)], {"claude": NO}),
}


@pytest.mark.parametrize("case", FIRST_REQUESTS)
def test_after_a_first_request_the_next_step_is_a_push_without_the_manager(run, case):
    earlier, does = FIRST_REQUESTS[case]
    _, result, _ = run(*earlier, **does)
    assert result["output_state"] == NO and not says(result, MANAGER) and not says(result, "codex has approved")
    assert_says(result, "push", "run this command again", "decline", "description")
    assert not says(result, "empty commit")
    assert says(result, AGY_AGREES) == (case == LOST_TIE_BREAK), result["next_step"]


COMMON_PART_ANSWERS = ["taken out", "simpler promise", "counted", "rewritten", "unchanged"]
# The head's round, the PR's description, who requests changes on the head, and the round that next_step wants a decision for
ROUNDS_OF_AN_OPEN_REQUEST = {
    "round 3": (3, "", "codex", None),
    "round 4": (4, "", "codex", None),
    "round 5": (5, "", "codex", 6),
    "round 5, claude requests changes": (5, "", "claude", 6),
    "round 5, already decided for round 6": (5, decided(6), "codex", None),
    "round 5, only agy requests changes": (5, "", "agy", 6),
    "round 6, decided": (6, decided(6), "codex", None),
    "round 8, decided in round 6": (8, decided(6), "codex", 9),
}


@pytest.mark.parametrize("case", ROUNDS_OF_AN_OPEN_REQUEST)
def test_beside_an_open_request_the_next_step_asks_for_a_decision_and_the_common_part(run, case):
    number, body, asks, decision_for = ROUNDS_OF_AN_OPEN_REQUEST[case]
    earlier = before_round(number, by="claude" if asks == "codex" else "codex")  # so that the request on the head is a first one
    code, result, _ = run(*earlier, *(posted(name, NO if name == asks else YES) for name in ACCOUNTS), github=FakeGitHub(body=body))
    assert (code, result["output_state"], result["round"]) == (1, NO, number)
    assert_says(result, "push", "run this command again")
    if decision_for:
        assert_says(result, f"round {decision_for} decision by", *THE_DECISIONS, "manager")
    else:
        assert not says(result, "decision by")
    if number >= 4:
        line = f"common part after round {number}: "
        assert_says(result, line + "part: answer: reason", line + "none", *COMMON_PART_ANSWERS)
    else:
        assert not any(says(result, words) for words in ["common part after", *COMMON_PART_ANSWERS])


@pytest.mark.parametrize(("repeats", "other"), [("codex", "agy"), ("agy", "codex")])
def test_after_a_repeated_request_the_next_step_names_who_decides(run, repeats, other):
    earlier = [posted("claude", YES, OLD), posted(repeats, NO, OLD)]
    if repeats == "codex":
        assert_says(run(*earlier, codex=NO)[1], "push nothing", "run this command again", "agy")
        code, result, _ = run(*before_round(5), codex=NO)  # the next round needs a decision too
        assert (code, result["output_state"], result["round"]) == (1, NO, 5)
        assert_says(result, "push nothing", "run this command again", "agy", "round 6 decision by", *THE_DECISIONS, "manager")
    by_the_other = FakeGitHub(branch=f"{other}/a-task")
    assert_says(run(*earlier, github=by_the_other, **{repeats: NO})[1], "push nothing", "run this command again", MANAGER)


def test_after_claude_repeats_its_request_the_manager_decides_and_codexs_still_has_a_tie_breaker(run):
    earlier = [posted("claude", NO, OLD), posted("codex", YES, OLD)]
    assert_says(run(*earlier, claude=NO)[1], "push nothing", "run this command again", MANAGER)
    earlier = [posted("claude", NO, OLD), posted("codex", NO, OLD), posted("claude", NO)]
    code, result, launcher = run(*earlier, codex=NO)
    assert (code, result["output_state"], launcher.ran) == (1, NO, ["codex"])
    assert_says(result, "push nothing", "run this command again", MANAGER, "agy")


@pytest.mark.parametrize(("repeats", "other", "does"), [("codex", "agy", FAILS), ("agy", "codex", NO), ("agy", "codex", FAILS)])
def test_when_the_other_does_not_approve_after_a_repeated_request_the_manager_decides(run, repeats, other, does):
    code, result, launcher = run(posted(repeats, NO, OLD), posted("claude", YES), posted(repeats, NO), **{other: does})
    assert (code, result["output_state"]) == (1, NO) and launcher.ran == [other] * (2 if does == FAILS else 1)
    assert_says(result, "push nothing", MANAGER, *(["couldn't review", other] if does == FAILS else []))


def test_when_codex_and_agy_both_repeat_their_requests_after_a_tie_break_the_manager_decides(run):
    code, result, _ = run(posted("codex", NO, OLD), was("claude", YES), was("codex", NO), was("agy", NO), codex=NO, agy=NO)
    assert (code, result["output_state"]) == (1, NO)
    assert_says(result, "push nothing", MANAGER)
    assert not says(result, AGY_AGREES)


def test_an_approval_that_agy_gave_in_codexs_place_does_not_close_the_request_that_codex_then_repeats(run):
    code, result, _ = run(posted("claude", YES, OLD), posted("codex", NO, OLD), posted("agy", YES), codex=NO)
    assert (code, result["output_state"]) == (1, NO)
    assert_says(result, "push nothing", MANAGER)
    assert CLAUDES_REVIEW_ALONE in result["next_step"]


def test_when_claude_cannot_review_the_next_step_names_who_mends_it(run):
    assert_says(run(claude=FAILS)[1], "code_review_system_manager")
    _, result, _ = run(github=FakeGitHub(branch="codex/a-task"), claude=FAILS, agy=NO)  # so claude doesn't wait for the answer to agy
    assert result["output_state"] == NO and not says(result, MANAGER)
    assert_says(result, "push", "run this command again", "code_review_system_manager")


REQUEST_BESIDE_A_FAILURE = {
    "agy asks, codex fails": ([], {"agy": NO, "codex": FAILS}, ["codex"]),
    "claude asks, codex fails and agy stands in": ([posted("claude", YES, OLD), posted("codex", YES, OLD)], {"claude": NO, "codex": FAILS}, ["codex"]),
    "claude asks, codex and agy fail": ([], {"claude": NO, "codex": FAILS, "agy": FAILS}, ["codex", "agy"]),
}


@pytest.mark.parametrize("case", REQUEST_BESIDE_A_FAILURE)
def test_beside_a_first_request_the_next_step_names_who_could_not_review(run, case):
    earlier, does, failed = REQUEST_BESIDE_A_FAILURE[case]
    _, result, launcher = run(*earlier, **does)
    assert result["output_state"] == NO and not says(result, MANAGER) and "claude" in launcher.ran
    assert_says(result, "push", "run this command again", "couldn't review", *failed)


def test_beside_a_request_on_codexs_pr_the_next_step_names_an_agy_that_could_not_review(run):
    _, result, _ = run(github=FakeGitHub(branch="codex/a-task"), claude=NO, agy=FAILS)
    assert result["output_state"] == NO and not says(result, MANAGER)
    assert_says(result, "push", "run this command again", "couldn't review", "agy")


NEITHER_CODEX_NOR_AGY = {
    "first round": ([], "some_agent/a-task"),
    "codex had requested changes": ([posted("codex", NO, OLD)], "some_agent/a-task"),
    "agy had requested changes": ([posted("agy", NO, OLD)], "some_agent/a-task"),
    "codex wrote it": ([], "codex/a-task"),
    "agy wrote it": ([], "agy/a-task"),
}


@pytest.mark.parametrize("case", NEITHER_CODEX_NOR_AGY)
def test_when_neither_codex_nor_agy_can_review_the_pr_stays_open_and_the_manager_decides(run, case):
    earlier, branch = NEITHER_CODEX_NOR_AGY[case]
    _, result, _ = run(*earlier, github=FakeGitHub(branch=branch), codex=FAILS, agy=FAILS)
    assert result["output_state"] == "incomplete" and not says(result, "merge skill")
    assert_says(result, MANAGER, "leave the pull request open")


# In any project: its settings say whose approval a merge needs and who decides, and the computer's say which companies may read it


CLAUDE_ALONE = {"default_files": files_on_the_default_branch(reviewers=["claude"], pages_line=False, trials=False)}
ALL_REVIEWERS = {"default_files": files_on_the_default_branch(pages_line=False, trials=False)}


@pytest.mark.parametrize(
    ("companies", "private"),
    [(BOTH_COMPANIES, False), ([], False), (None, False), ([], True)],
    ids=["both companies", "no company", "no file", "a private repo, no company"],
)
@pytest.mark.parametrize(("claude", "code", "state", "runs"), [(YES, 0, YES, 1), (NO, 1, NO, 1), (FAILS, 1, "incomplete", 2)])
def test_where_only_claude_reviews_its_review_alone_decides(run, claude, code, state, runs, companies, private):
    github = FakeGitHub(body=NO_PAGES, private=private, **CLAUDE_ALONE)
    _, result, _ = run(github=github, argv=("--dry-run",), companies=companies)
    assert (result["output_state"], result["planned"]) == ("planned", ["claude"])
    assert not {"codex", "agy"} & set(" ".join(result["reasons"]).lower().split())
    exit_code, result, launcher = run(github=github, companies=companies, claude=claude)
    assert (exit_code, result["output_state"], launcher.ran) == (code, state, ["claude"] * runs)


# The reviews before the run, the PR, the state, and whether claude runs
ONLY_CLAUDE_REVIEWS = {
    "a new commit after its request": ([posted("claude", NO, OLD)], {}, YES, True),
    "a second look": ([was("claude", NO)], {}, YES, True),
    "it has approved": ([posted("claude", YES)], {}, YES, False),
    "codex wrote it": ([], {"branch": "codex/a-task"}, YES, True),
    "plain pages": ([], {"files": [{"filename": "docs/a.md", "additions": 1, "deletions": 1}]}, YES, True),
    "a first request": ([posted("claude", NO)], {}, NO, False),
}


@pytest.mark.parametrize("case", ONLY_CLAUDE_REVIEWS)
def test_where_only_claude_reviews_no_other_review_is_missing_later_either(run, case):
    reviews, pr, state, runs = ONLY_CLAUDE_REVIEWS[case]
    _, result, launcher = run(*reviews, github=FakeGitHub(**CLAUDE_ALONE, **pr), now=while_agy_is_spared)
    assert (result["output_state"], launcher.ran) == (state, ["claude"] if runs else [])


# The companies that may read the repo, the reviews before the run, the PR, what the reviewers do, the state, and who ran
ONE_COMPANY = {
    "codex's": (["openai"], [], {}, {}, YES, ["codex", "claude"]),
    "codex's, and codex fails twice": (["openai"], [], {}, {"codex": FAILS}, "incomplete", ["codex", "codex", "claude"]),
    "codex's, and codex repeats its request": (["openai"], [posted("codex", NO, OLD), posted("codex", NO)], {}, {}, NO, []),
    "codex's, and codex wrote it": (["openai"], [], {"branch": "codex/a-task"}, {}, "incomplete", ["claude"]),
    "agy's": (["google"], [], {}, {}, YES, ["claude", "agy"]),
    "agy's, and agy fails twice": (["google"], [], {}, {"agy": FAILS}, "incomplete", ["claude", "agy", "agy"]),
}


@pytest.mark.parametrize("case", ONE_COMPANY)
def test_a_reviewer_whose_company_may_not_read_the_repo_never_starts_and_the_other_is_enough(run, case):
    companies, reviews, pr, does, state, ran = ONE_COMPANY[case]
    _, result, launcher = run(*reviews, github=FakeGitHub(**ALL_REVIEWERS, **pr), companies=companies, **does)
    assert (result["output_state"], sorted(launcher.ran)) == (state, sorted(ran))
    if state != YES:
        assert_says(result, MANAGER, *(["leave the pull request open"] if state == "incomplete" else []))


@pytest.mark.parametrize("companies", [[], None], ids=["no company", "no file"])
def test_where_neither_codex_nor_agy_may_read_the_repo_nobody_reviews(run, companies):
    for argv in ((), ("--dry-run",)):
        code, result, launcher = run(github=FakeGitHub(**ALL_REVIEWERS), companies=companies, argv=argv)
        assert (code, launcher.ran) == (2, [])
        assert_reasons_say(result, "lets neither read it", MANAGER)
    code, result, _ = run(github=FakeGitHub(state="closed", **ALL_REVIEWERS), companies=companies)
    assert (code, result["output_state"]) == (1, "not_open")


def test_where_only_claude_reviews_the_manager_decides_on_a_request_that_it_repeats(run):
    code, result, launcher = run(posted("claude", NO, OLD), posted("claude", NO), github=FakeGitHub(**CLAUDE_ALONE))
    assert (code, result["output_state"], launcher.ran) == (1, NO, [])
    assert_says(result, "push nothing", MANAGER)


@pytest.mark.parametrize(("pages_line", "state"), [(True, "pages_line_needed"), (False, YES)])
def test_only_a_project_whose_settings_say_so_needs_a_pages_line(run, pages_line, state):
    github = FakeGitHub(body=NO_PAGES, default_files=files_on_the_default_branch(pages_line=pages_line))
    assert run(github=github)[1]["output_state"] == state


# The short way, a trial in NN: Claude's approval alone is enough


MERGED_TWO_DAYS_AGO = {  # no other company has read it yet, so the short way is closed
    "number": 5,
    "state": "MERGED",
    "mergedAt": "2027-01-04T01:48:00Z",
    "body": SHORT_WAY_REQUEST,
    "headRefOid": OLD,
    "labels": {"nodes": [{"name": "short_way"}]},
    "files": {"pageInfo": {"hasNextPage": False}, "nodes": [{"path": "y.py", "additions": 1, "deletions": 1}]},
    "reviews": {"nodes": []},
}
OTHER_REQUEST = 'Short way: "Set x to 2."'
# The reviews before the run, what claude does, the state, and how often claude runs
THE_SHORT_WAY = {
    "first round": ([], YES, YES, 1),
    "claude requests changes": ([], NO, NO, 1),
    "claude fails": ([], FAILS, "incomplete", 2),
    "a new commit after claude's request": ([posted("claude", NO, OLD, request=SHORT_WAY_REQUEST)], YES, YES, 1),
    "claude has approved the change for this request": ([posted("claude", YES, request=SHORT_WAY_REQUEST)], YES, YES, 0),
    "the same, and then other words of the description changed": ([posted("claude", YES, read=BEFORE, request=SHORT_WAY_REQUEST)], YES, YES, 0),
    "claude has approved the change, but not for a request": ([posted("claude", YES)], YES, YES, 1),
    "claude has approved the change for another request": ([posted("claude", YES, read=BEFORE, request=OTHER_REQUEST)], YES, YES, 1),
}


@pytest.mark.parametrize("case", THE_SHORT_WAY)
def test_on_the_short_way_only_claude_reviews_and_for_the_request_as_it_is_now(run, case):
    reviews, does, state, runs = THE_SHORT_WAY[case]
    _, result, _ = run(*reviews, github=FakeGitHub(**short_way_pr()), argv=("--dry-run",))
    assert (result["output_state"], result["planned"]) == ("planned", ["claude"] if runs else [])
    _, result, launcher = run(*reviews, github=FakeGitHub(**short_way_pr()), claude=does)
    assert (result["output_state"], launcher.ran) == (state, ["claude"] * runs)
    assert "the short way isn't open to it" not in " ".join(result["reasons"])


@pytest.mark.parametrize(
    "earlier",
    [posted("claude", YES), posted("claude", YES, read=BEFORE, request=OTHER_REQUEST), posted("claude", NO)],
    ids=["an approval for no request", "an approval for another request", "a request for changes"],
)
def test_on_the_short_way_claudes_review_for_another_request_counts_for_nothing_when_the_new_one_fails(run, earlier):
    code, result, launcher = run(earlier, github=FakeGitHub(**short_way_pr()), claude=FAILS)
    assert (code, result["output_state"], launcher.ran) == (1, "incomplete", ["claude"] * 2)
    assert_reasons_say(result, "doesn't count")


@pytest.mark.parametrize("verdict", [YES, NO])
def test_on_the_short_way_claudes_review_counts_for_nothing_if_the_request_changes_meanwhile(run, verdict):
    github = FakeGitHub(**short_way_pr())
    review = posted("claude", verdict, read=github.body, request=SHORT_WAY_REQUEST)
    answered = {"output_state": verdict, "repo": REPO, "number": NUMBER, "head_sha": HEAD, "changed": True}
    answered |= {"summary": "Summary of claude.", "review_url": review["html_url"]}
    if verdict == NO:
        answered["findings"] = [finding("important")]

    def change_the_request(_: str) -> None:
        github.body = github.body.replace(SHORT_WAY_REQUEST, OTHER_REQUEST)

    code, result, launcher = run(github=github, during=change_the_request, claude=(0 if verdict == YES else 1, answered, review))
    assert OTHER_REQUEST in github.body and set(launcher.ran) == {"claude"}
    assert (code, result["output_state"]) == (1, "incomplete")
    assert_reasons_say(result, "doesn't count")


# A pull request with the label, the reviews before the run, and words of the reason. Each differs in one thing from a pull request that may go the short way
NOT_THE_SHORT_WAY = {
    "its description quotes no request": (short_way_pr(None), [], "QUOTE"),
    "31 lines of code": ({"files": [{"filename": "x.py", "additions": 31, "deletions": 0}]}, [], "31 lines"),
    "codex has reviewed it": ({}, [posted("codex", YES, OLD)], "nn-codex"),
    "a change that nobody has read waits too long": ({"trial": [MERGED_TWO_DAYS_AGO]}, [], "external_benchmarks_manager"),
    "GitHub doesn't show the trial": ({"refuse": "graphql"}, [], ""),
}


@pytest.mark.parametrize("case", NOT_THE_SHORT_WAY)
def test_a_pr_to_which_the_short_way_is_not_open_gets_the_ordinary_reviews(run, case):
    pr, reviews, words = NOT_THE_SHORT_WAY[case]
    code, result, launcher = run(*reviews, github=FakeGitHub(**short_way_pr() | pr))
    assert (code, result["output_state"]) == (0, YES) and {"codex", "claude"} <= set(launcher.ran)
    assert_reasons_say(result, "the short way isn't open to it", words)


@pytest.mark.parametrize("more", [{"labels": ()}, {"repo": "nedsnodes/zebra"}], ids=["no label", "another repo"])
def test_without_the_label_or_outside_nn_claude_is_not_enough(run, more):
    fields = short_way_pr() | {name: value for name, value in more.items() if name == "labels"}
    _, result, launcher = run(github=FakeGitHub(**fields), repo=more.get("repo", REPO))
    assert sorted(launcher.ran) == ["agy", "claude", "codex"] and result["output_state"] == YES


# With the real review tools


def test_it_reads_what_the_real_review_tools_print_and_post(run, tmp_path, capsys):
    """Each tool runs by itself first, with a fake reviewer. The launcher then gives back what it printed and posted."""
    world = World(tmp_path, capsys)
    does = {"claude": (*world.run(), *world.github.reviews)}
    environ, installation_settings = make_codex_environ(tmp_path), let_companies_read(tmp_path / "installation_settings.json", {REPO: BOTH_COMPANIES})
    token_file = tmp_path / "github-token"
    token_file.write_text("github_pat_made_up\n")
    reviewers = FakeReviewers(gemini=answer(NO, finding("important")))

    def review(repo, number, **asked):
        fakes = {"runner": reviewers, "environ": environ, "log_path": tmp_path / "log.jsonl", "now": once_codex_is_not_spared}
        return review_pull_request(repo, number, read_codex_version=read_fake_codex_version, **asked | fakes)

    for reviewer in ("codex", "agy"):
        github = FakeGitHub(login=ACCOUNTS[reviewer][0], head=world.head)
        argv = [str(NUMBER), "--reviewer", reviewer, "--token-file", str(token_file)]
        fakes = {"review": review, "build_gh": lambda _, github=github: github, "now": once_codex_is_not_spared}
        code, result = run_command(run_pull_request_second_family_review_cli, argv, capsys, **fakes, installation_settings=installation_settings)
        does[reviewer] = (code, result, *github.reviews)

    code, result, _ = run(github=FakeGitHub(head=world.head), claude=does["claude"], codex=does["codex"])
    assert (code, result["output_state"], result["couldnt_review"]) == (0, YES, [])
    assert {review["reviewer"]: review["summary"] for review in result["reviews"]}["claude"] == "Sets x to 1."

    code, result, _ = run(github=FakeGitHub(head=world.head), **does)  # claude waits, because agy requests changes
    assert (code, result["output_state"], result["changed"], result["couldnt_review"]) == (1, NO, True, [])
    assert {review["reviewer"]: (review["verdict"], review["summary"]) for review in result["reviews"]} == {
        "codex": (YES, "Sets x to 1."),
        "agy": (NO, "Sets x to 1."),
    }
    assert result["findings"] == [finding("important") | {"reviewer": "agy"}]


def test_it_finds_the_request_of_the_short_way_in_the_real_review(run, tmp_path, capsys):
    world = World(tmp_path, capsys)
    world.commit(files_with_nns_words(), "NN's own words")
    for name, value in short_way_pr().items():
        setattr(world.github, name, value)
    assert world.run()[0] == 0
    code, result, launcher = run(*world.github.reviews, github=FakeGitHub(head=world.head, **short_way_pr()))
    assert (code, result["output_state"], launcher.ran) == (0, YES, [])


def test_when_the_label_comes_after_claudes_approval_claude_really_reviews_the_head_again(run, tmp_path, capsys):
    world = World(tmp_path, capsys)
    world.commit(files_with_nns_words(), "NN's own words")
    world.github.body = short_way_pr()["body"]
    assert world.run()[0] == 0
    earlier = list(world.github.reviews)
    world.github.labels = ("short_way",)
    _, second = world.run()
    assert second["changed"] is True and SHORT_WAY_REQUEST in world.github.posts[-1]["body"].splitlines()
    github = FakeGitHub(head=world.head, **short_way_pr())
    code, result, launcher = run(*earlier, github=github, claude=(0, second, world.github.reviews[-1]))
    assert (code, result["output_state"], launcher.ran) == (0, YES, ["claude"])


def test_it_reads_github_with_a_token_for_that_repo_alone_that_can_only_read_and_is_renewed_after_45_minutes():
    minted, used, minutes = [], [], [0]

    def mint(app, repos, permissions) -> GitHubToken:
        minted.append((app, repos, permissions))
        return GitHubToken(
            role=app, token=f"token-{len(minted)}", expires_at="2027-01-01T01:00:00Z", permissions={}, repository_selection="selected", repositories=None
        )

    def run(cmd, **options) -> subprocess.CompletedProcess:
        used.append(options["env"]["GH_TOKEN"])
        return subprocess.CompletedProcess(cmd, 0, b"{}", b"")

    gh = build_pull_request_needed_reviews_gh("someone/zebra", mint_token=mint, run=run, clock=lambda: 1000 + 60 * minutes[0])
    for minutes[0] in (0, 44, 46, 89, 92):
        gh(["api", "repos/someone/zebra/pulls/7"])
    assert used == ["token-1", "token-1", "token-2", "token-2", "token-3"]
    assert minted == [("nn-review1", ["zebra"], {"contents": "read", "pull_requests": "read"})] * 3
