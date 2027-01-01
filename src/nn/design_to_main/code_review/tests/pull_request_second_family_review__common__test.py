"""What codex's and agy's reviews both promise, in section 3 of the contract. Each test runs the command for both,
with the real review_pull_request behind them."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from nn.design_to_main.code_review.pull_request_mini_agent_review.posted_review__common import build_description_line
from nn.design_to_main.code_review.pull_request_review.pull_request_review import PullRequestReviewError, review_pull_request
from nn.design_to_main.code_review.pull_request_second_family_review.pull_request_second_family_review import run_pull_request_second_family_review_cli
from nn.design_to_main.code_review.pull_request_second_family_review__common import build_second_family_review_gh
from nn.design_to_main.code_review.tests.code_review_test_helpers__common import (
    AGY_TRIAL_END,
    DIFF_LIMIT_BYTES,
    GITHUB_TOKEN_NAMES,
    HEAD,
    NUMBER,
    OTHER_SHA,
    REPO,
    RULES,
    FakeGitHub,
    FakeReviewers,
    Raw,
    ReviewerCall,
    answer,
    assert_bad_argument,
    assert_kept_with_its_evidence,
    assert_posted_review_holds,
    assert_reasons_say,
    failure,
    files_on_the_default_branch,
    finding,
    github_review,
    make_codex_environ,
    markdown_outside_code,
    once_agy_is_not_spared,
    once_codex_is_not_spared,
    read_fake_codex_version,
    read_run_lines,
    run_command,
    while_agy_is_spared,
    while_codex_is_spared,
)

FIELDS = {"output_state", "repo", "number", "head_sha", "base_ref", "changed", "summary", "findings", "review_url", "body", "reasons", "dry_run"}
TOKEN = "github_pat_made_up"
DESCRIPTION_LINE = f"{build_description_line(FakeGitHub().body)}\n"


@dataclass(frozen=True)
class Tool:
    name: str
    login: str
    family: str
    model: str

    def marker(self, sha: str = HEAD, base: str = "main", verdict: str = "approve") -> str:
        return f"<!-- {self.name} sha={sha} base={base} verdict={verdict} model={self.model} -->"


CODEX = Tool("pull_request_codex_review", "nn-codex", "gpt", "gpt-6.3-astra")
AGY = Tool("pull_request_agy_review", "nn-agy", "gemini", "gemini-4-neon-high")


class Setting:
    """Runs the command for one of the two reviewers with a fake GitHub and a fake codex or agy, in temporary folders."""

    def __init__(self, tool: Tool, tmp_path: Path, capsys) -> None:
        self.tool, self.capsys, self.log = tool, capsys, tmp_path / "logs" / "review.jsonl"
        self.environ, self.installation_settings = make_codex_environ(tmp_path), tmp_path / "installation_settings.json"
        self.let_companies_read({REPO: ["openai", "google"], "someone/else": ["openai", "google"]})
        self.token_file = tmp_path / "github-token"
        self.token_file.write_text(f"{TOKEN}\n")
        self.token_argv = ["--reviewer", tool.login.removeprefix("nn-"), "--token-file", str(self.token_file)]
        self.now = once_codex_is_not_spared
        self.built: list[str] = []  # the token that each gh of the runs was made from

    def let_companies_read(self, companies: dict[str, list[str]]) -> None:
        self.installation_settings.write_text(json.dumps({"repos": {repo: {"companies": names} for repo, names in companies.items()}}))

    def github(self, **more) -> FakeGitHub:
        return FakeGitHub(**{"login": self.tool.login, **more})

    def reviewers(self, given=None, during: Callable | None = None) -> FakeReviewers:
        return FakeReviewers(during=during, **{self.tool.family: given or answer()})

    def command(self, github: FakeGitHub, reviewers: FakeReviewers) -> tuple[Callable[..., int], dict]:
        """The command's function and its fakes."""

        def review(repo, number, **asked):
            fakes = {"runner": reviewers, "environ": self.environ, "log_path": self.log}
            fakes |= {"read_codex_version": read_fake_codex_version, "now": self.now}
            return review_pull_request(repo, number, **{**asked, **fakes})

        def build_gh(token):
            self.built.append(token)
            return github

        fakes = {"review": review, "build_gh": build_gh, "now": self.now, "installation_settings": self.installation_settings}
        return run_pull_request_second_family_review_cli, fakes

    def run(self, github=None, reviewers=None, *argv: str) -> tuple[int, dict]:
        github = github or self.github()
        cli, fakes = self.command(github, reviewers or self.reviewers())
        code, result = run_command(cli, [str(github.number), *self.token_argv, *argv], self.capsys, **fakes)
        assert set(result) >= FIELDS and set(self.built) <= {TOKEN}
        return code, result

    def standing(self, state: str = "APPROVED", *, login=None, user_type="User", body=None, at="2026-12-11T10:00:00Z", read=DESCRIPTION_LINE, **marker) -> dict:
        return github_review(login or self.tool.login, user_type, state, body or f"Fine.\n\n{read}{self.tool.marker(**marker)}", at)


@pytest.fixture(params=[CODEX, AGY], ids=["codex", "agy"])
def setting(request, tmp_path, capsys) -> Setting:
    return Setting(request.param, tmp_path, capsys)


# Cases, exit codes and what is posted


@pytest.mark.parametrize("worst", [None, "minor", "important", "blocking"])
@pytest.mark.parametrize("said", ["approve", "request_changes"])
def test_the_verdict_depends_only_on_whether_a_finding_is_serious(setting, said, worst):
    findings = [finding(worst)] if worst else []
    verdict = "request_changes" if worst in ("important", "blocking") else "approve"
    github = setting.github()
    code, result = setting.run(github, setting.reviewers(answer(said, *findings)))
    assert (code, result["output_state"], result["changed"]) == (0 if verdict == "approve" else 1, verdict, True)
    assert [post["event"] for post in github.posts] == ["APPROVE" if verdict == "approve" else "COMMENT"]
    assert github.posts[0]["commit_id"] == HEAD
    assert github.posts[0]["body"].splitlines()[-2:] == [DESCRIPTION_LINE.strip(), setting.tool.marker(verdict=verdict)]
    assert (result["repo"], result["number"], result["head_sha"], result["base_ref"], result["dry_run"]) == (REPO, NUMBER, HEAD, "main", False)
    assert result["summary"] == "Sets x to 1." and result["findings"] == findings and result["review_url"].startswith("https://github.com/")


def test_a_finding_without_evidence_is_only_in_the_log_and_one_with_it_is_posted_with_its_quote(setting):
    given = {
        "x.py": failure("x = 1", "x.py", summary="A: in a file."),
        "the description": failure("Changes one number.", "description", summary="B: in the description."),
        "NN's rules": failure("every name says what it holds", "x.py", summary="C: in the rules.", kind="broken_rule"),
    }
    guess = failure("x = 2", severity="blocking", summary="Only a guess.")
    github = setting.github(body="Changes one number.")
    code, result = setting.run(github, setting.reviewers(answer("request_changes", *given.values(), guess)))
    kept = sorted(result["findings"], key=lambda found: found["summary"])
    body = github.posts[0]["body"]
    for found, (place, finding_given) in zip(kept, given.items(), strict=True):
        assert_kept_with_its_evidence(found, finding_given, place)
        assert finding_given["evidence_quote"] in body
    assert (code, result["output_state"]) == (1, "request_changes")
    assert "Only a guess." not in body + json.dumps(result)
    line = json.loads(setting.log.read_text())
    assert line["findings"] == result["findings"] and [found["summary"] for found in line["dropped"]] == ["Only a guess."]


def test_the_verdict_is_approve_when_the_only_serious_finding_has_no_evidence(setting):
    github = setting.github()
    code, result = setting.run(github, setting.reviewers(answer("request_changes", failure("x = 2"))))
    assert (code, result["output_state"], result["findings"], github.posts[0]["event"]) == (0, "approve", [], "APPROVE")


def assert_posts_nothing(setting, github, expected_code, state, reviewers=None, *, reviewed: bool) -> dict:
    reviewers = reviewers or setting.reviewers()
    code, result = setting.run(github, reviewers)
    assert (code, result["output_state"], result["changed"], github.posts) == (expected_code, state, False, [])
    assert bool(reviewers.calls) is reviewed and setting.log.exists() is reviewed
    return result


@pytest.mark.parametrize("verdict", ["approve", "request_changes"])
def test_a_head_it_already_reviewed_is_not_reviewed_again(setting, verdict):
    result = assert_posts_nothing(setting, setting.github(reviews=[setting.standing(verdict=verdict)]), 1, "already_reviewed", reviewed=False)
    assert_reasons_say(result, "push a new commit")


def test_a_closed_pr_is_not_reviewed(setting):
    assert_posts_nothing(setting, setting.github(state="closed"), 1, "not_open", reviewed=False)


CLOSED, MERGED = {"state": "closed"}, {"state": "closed", "merged": True}
NEW_HEAD, NEW_BASE = {"head": OTHER_SHA}, {"base": "release"}


def change_during_the_review(setting, verdict: str, change: dict) -> tuple[FakeGitHub, FakeReviewers]:
    """A GitHub on which the PR changes while the reviewer runs, and that reviewer."""
    github = setting.github()
    findings = [finding("important")] if verdict == "request_changes" else []
    return github, setting.reviewers(answer(verdict, *findings), during=lambda call: vars(github).update(change))


@pytest.mark.parametrize(
    ("verdict", "change", "state"),
    [
        ("approve", CLOSED, "not_open"),
        ("approve", MERGED, "not_open"),
        ("approve", NEW_HEAD, "head_moved"),
        ("approve", NEW_BASE, "head_moved"),
        ("request_changes", CLOSED, "not_open"),
        ("request_changes", NEW_BASE, "head_moved"),
    ],
    ids=str,
)
def test_a_pr_that_changes_during_the_review_gets_no_review(setting, verdict, change, state):
    github, reviewers = change_during_the_review(setting, verdict, change)
    assert_posts_nothing(setting, github, 1, state, reviewers, reviewed=True)


@pytest.mark.parametrize("change", [NEW_HEAD, MERGED], ids=["new commit", "merged"])
def test_a_late_request_for_changes_is_still_posted_on_the_reviewed_commit(setting, change):
    github, reviewers = change_during_the_review(setting, "request_changes", change)
    code, result = setting.run(github, reviewers)
    assert (code, result["output_state"], result["changed"], result["head_sha"]) == (1, "request_changes", True, HEAD)
    (post,) = github.posts
    assert (post["event"], post["commit_id"]) == ("COMMENT", HEAD)
    assert post["body"].splitlines()[-1] == setting.tool.marker(verdict="request_changes")


@pytest.mark.parametrize("size", [DIFF_LIMIT_BYTES, DIFF_LIMIT_BYTES + 1])
def test_a_diff_over_200000_bytes_is_too_large(setting, size):
    github = setting.github(diff=b"+" * (size % 2) + "é".encode() * (size // 2))  # in characters of two bytes
    if size > DIFF_LIMIT_BYTES:
        assert_posts_nothing(setting, github, 1, "too_large", reviewed=False)
    else:
        assert setting.run(github)[0] == 0


@pytest.mark.parametrize("given", [Raw("words"), Raw('{"status": "SUCCESS", "response": ""}')])
def test_a_reviewer_without_a_usable_answer_is_an_error(setting, given):
    assert_posts_nothing(setting, setting.github(), 2, "error", setting.reviewers(given), reviewed=True)


@pytest.mark.parametrize("target", ["/etc/passwd", "../../outside.md"])
def test_a_link_that_leaves_the_repo_is_an_error(setting, target):
    assert_posts_nothing(setting, setting.github(links={"docs/link.md": target}), 2, "error", reviewed=False)


@pytest.mark.parametrize("problem", ["refused", "saved"])
def test_a_post_that_fails_may_have_been_saved(setting, problem):
    github = setting.github(post_problem=problem)
    code, result = setting.run(github)
    assert (code, result["output_state"], result["changed"]) == (2, "error", None)
    assert_reasons_say(result, "may have saved it", "run this again")


def test_a_second_run_after_a_failed_post_that_was_saved_posts_nothing(setting):
    github = setting.github(post_problem="saved")
    setting.run(github)
    code, result = setting.run(github)
    assert (code, result["output_state"], len(github.posts)) == (1, "already_reviewed", 1)


def test_the_checks_run_in_order(setting):
    too_large = b"+" * (DIFF_LIMIT_BYTES + 1)
    everything = {"reviews": [setting.standing()], "diff": too_large}
    assert_posts_nothing(setting, setting.github(state="closed", **everything), 1, "not_open", reviewed=False)
    assert_posts_nothing(setting, setting.github(**everything), 1, "already_reviewed", reviewed=False)


def test_bad_arguments(setting):
    cli, fakes = setting.command(setting.github(), setting.reviewers())
    for argv in ([], ["seven"], ["7", "8"], ["7", "--no-such-option"]):
        assert_bad_argument(cli, [*argv, *setting.token_argv], setting.capsys, **fakes)


def test_nothing_else_is_written_to_github(setting):
    github = setting.github()
    setting.run(github)
    assert len(github.posts) == 1
    github.calls = [call for call in github.calls if "POST" not in call]
    github.assert_only_read()


COMPANIES = {"codex": "openai", "agy": "google"}


@pytest.mark.parametrize("case", ["no file", "no entry", "only the other company", "no company"])
def test_a_repo_that_its_company_may_not_read_is_never_read_or_reviewed(setting, case):
    reviewer = setting.tool.login.removeprefix("nn-")
    others = [company for name, company in COMPANIES.items() if name != reviewer]
    entries = {"no entry": {}, "only the other company": {REPO: others}, "no company": {REPO: []}}
    setting.let_companies_read({"someone/else": list(COMPANIES.values())} | entries.get(case, {}))
    if case == "no file":
        setting.installation_settings.unlink()
    github = setting.github()
    result = assert_posts_nothing(setting, github, 2, "error", reviewed=False)
    assert_reasons_say(result, "may not read")
    assert not [call for call in github.calls if call[:2] != ["api", "user"]]
    setting.let_companies_read({REPO: [COMPANIES[reviewer]]})
    assert setting.run(github)[0] == 0


# Standing reviews


@pytest.mark.parametrize("state", ["APPROVED", "COMMENTED", "CHANGES_REQUESTED"])
def test_its_own_review_in_any_of_three_states_stands(setting, state):
    assert_posts_nothing(setting, setting.github(reviews=[setting.standing(state)]), 1, "already_reviewed", reviewed=False)


@pytest.mark.parametrize("read", [f"{build_description_line('Another text.')}\n", ""], ids=["another description", "an older review"])
@pytest.mark.parametrize("verdict", ["approve", "request_changes"])
def test_a_head_is_reviewed_again_once_the_description_has_changed(setting, verdict, read):
    github = setting.github(reviews=[setting.standing(verdict=verdict, read=read)])
    code, result = setting.run(github)
    assert (code, result["output_state"], result["changed"], len(github.posts)) == (0, "approve", True, 1)
    code, result = setting.run(github)
    assert (code, result["output_state"], result["changed"], len(github.posts)) == (1, "already_reviewed", False, 1)


def test_a_standing_review_is_found_on_any_page_and_beside_others(setting):
    others = [setting.standing(login=f"reviewer-{i}") for i in range(65)]
    for reviews in (
        [setting.standing(), *others],
        [*others, setting.standing()],
        [setting.standing("DISMISSED", at="2026-12-12T10:00:00Z"), setting.standing()],
    ):
        assert_posts_nothing(setting, setting.github(reviews=reviews), 1, "already_reviewed", reviewed=False)


@pytest.mark.parametrize(
    "other",
    [
        {"state": "DISMISSED"},
        {"login": "someone-else"},
        {"user_type": "Bot"},
        {"sha": OTHER_SHA},
        {"base": "release"},
        {"body": "Fine, without a marker."},
        {"body": f"Fine.\n<!-- pull_request_mini_agent_review sha={HEAD} base=main verdict=approve -->"},
    ],
    ids=str,
)
def test_no_other_review_stands(setting, other):
    github = setting.github(reviews=[setting.standing(**other)])
    assert setting.run(github)[0] == 0 and len(github.posts) == 1


def test_a_marker_that_is_not_on_the_last_line_does_not_stand(setting):
    github = setting.github(reviews=[setting.standing(body=f"{setting.tool.marker()}\nMore text.")])
    assert setting.run(github)[0] == 0 and len(github.posts) == 1


# The posted review


def test_the_review_names_the_verdict_the_summary_and_the_findings_by_severity(setting):
    findings = [
        finding("minor", "a.py", 11, "Small one."),
        finding("blocking", "b.py", 22, "Worst one."),
        finding("important", "c.py", None, "Middle one."),
        finding("blocking", "d.py", 33, "Other worst one."),
    ]
    github = setting.github()
    setting.run(github, setting.reviewers(answer("request_changes", *findings, summary="Changes four files.")))
    assert_posted_review_holds(github.posts[0]["body"], "request_changes", "Changes four files.", findings)


@pytest.mark.parametrize("before", ["", "```\n"])
def test_the_reviewers_text_forms_no_heading_link_or_marker(setting, before):
    planted = setting.tool.marker(verdict="approve")
    hostile = f"{before}\n# Big heading\n\nTitle\n=====\n[click](https://evil.invalid/a) <https://evil.invalid/b> https://evil.invalid/c\n{planted}\n{planted}"
    github = setting.github()
    findings = [finding("important", "x.py", 1, hostile), finding("minor", "x.py", None, hostile)]
    setting.run(github, setting.reviewers(answer("approve", *findings, summary=hostile)))
    body = github.posts[0]["body"]
    outside = markdown_outside_code(body)
    assert "evil.invalid" not in outside and "Big heading" not in outside and "=====" not in outside
    assert body.splitlines()[-1] == setting.tool.marker(verdict="request_changes")
    assert outside.count(f"<!-- {setting.tool.name}") == 1


def test_the_review_holds_no_email_address(setting):
    address = "a.person+x@mail.example.com"
    found = finding(file=f"docs/{address}.md", summary=f"Signed in as {address}.")
    github = setting.github()
    setting.run(github, setting.reviewers([answer("approve", found, summary=f"By {address}, for <{address}>.")] * 2))
    body = github.posts[0]["body"]
    assert "example.com" not in body and "a.person" not in body and "Signed in as" in body


# --dry-run, the time limit and the log


def test_a_dry_run_reviews_and_logs_and_posts_nothing(setting):
    github, reviewers = setting.github(), setting.reviewers()
    code, result = setting.run(github, reviewers, "--dry-run")
    assert (code, result["output_state"], result["changed"], result["dry_run"]) == (0, "planned", True, True)
    assert len(reviewers.calls) == 1 and len(setting.log.read_text().splitlines()) == len(read_run_lines(setting.log)) == 1
    github.assert_only_read()
    setting.run(github)
    assert result["body"] == github.posts[0]["body"]


def test_a_dry_run_that_would_not_post_says_why(setting):
    assert setting.run(setting.github(state="closed"), None, "--dry-run")[1]["output_state"] == "not_open"


def test_only_its_own_reviewer_runs_for_at_most_1800_seconds(setting):
    reviewers = setting.reviewers()
    setting.run(None, reviewers)
    assert [call.family for call in reviewers.calls] == [setting.tool.family] and 1795 <= reviewers.calls[0].timeout_s <= 1800
    line = json.loads(setting.log.read_text())
    assert (line["family"], line["model"], line["output_state"]) == (setting.tool.family, setting.tool.model, "approve")


def test_another_repo_is_the_one_reviewed(setting):
    github = setting.github()
    _, result = setting.run(github, None, "--repo", "someone/else")
    about_a_repo = [call for call in github.calls if call[:2] != ["api", "user"]]
    assert result["repo"] == "someone/else" and about_a_repo and all("someone/else" in " ".join(call) for call in about_a_repo)


# The token file


def test_a_missing_token_file_is_an_error_before_anything_is_read(setting):
    setting.token_file.unlink()
    github, reviewers = setting.github(), setting.reviewers()
    code, result = setting.run(github, reviewers)
    assert (code, result["changed"], setting.built, github.calls, reviewers.calls) == (2, False, [], [], [])


class FakeGhProgram:
    """The gh program, called as subprocess.run is."""

    def __init__(self, github: FakeGitHub) -> None:
        self.github, self.calls = github, []

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs["env"]))
        try:
            return subprocess.CompletedProcess(cmd, 0, self.github(cmd[1:]), b"")
        except PullRequestReviewError as problem:
            return subprocess.CompletedProcess(cmd, 1, b"", f"{problem}\n".encode())


@pytest.mark.parametrize("problem", [{}, {"refuse": "pulls/7"}, {"post_problem": "refused"}], ids=str)
def test_every_call_uses_only_the_files_token_which_is_never_shown(setting, monkeypatch, problem):
    for name in GITHUB_TOKEN_NAMES:
        monkeypatch.setenv(name, "the-callers-token")
    program, reviewers = FakeGhProgram(setting.github(**problem)), setting.reviewers()
    cli, fakes = setting.command(program.github, reviewers)
    fakes["build_gh"] = lambda token: build_second_family_review_gh(token, run=program)
    code = cli([str(NUMBER), *setting.token_argv], **fakes)
    out, err = setting.capsys.readouterr()
    assert code == (2 if problem else 0) and program.calls and TOKEN not in out + err
    for cmd, env in program.calls:
        assert cmd[0] == "gh" and TOKEN not in " ".join(cmd)
        assert env["GH_TOKEN"] == TOKEN and "the-callers-token" not in env.values()
    for call in reviewers.calls:
        assert TOKEN not in " ".join([*call.argv, *call.env.values()])


# codex only


@pytest.fixture
def codex(tmp_path, capsys) -> Setting:
    return Setting(CODEX, tmp_path, capsys)


@pytest.mark.parametrize(("answers", "models"), [([answer()], "gpt-6.2-sol"), ([answer("approve", finding()), answer()], "gpt-6.2-sol, then gpt-6.3-astra")])
def test_the_posted_review_names_only_the_models_that_ran(codex, answers, models):
    github = codex.github()
    assert codex.run(github, codex.reviewers(answers))[0] == 0
    assert f"by codex ({models}) on" in github.posts[0]["body"]


def test_codexs_second_answer_is_the_one_posted(codex):
    github = codex.github()
    reviewers = codex.reviewers([answer("request_changes", finding("blocking", summary="A wrong guess.")), answer(summary="Checked.")])
    assert codex.run(github, reviewers)[0] == 0
    assert "Checked." in github.posts[0]["body"] and "A wrong guess." not in github.posts[0]["body"]


# codex's short repeat reviews, while it is spared

OLDER, OLDEST = "c" * 40, "d" * 40


def short_of(sha: str) -> str:
    """The line in a short review that names the commit of the last review of the whole PR."""
    return f"<!-- short_repeat_review since={sha} -->"


def earlier(sha: str = OTHER_SHA, short_since: str | None = None, tool: Tool = CODEX, **more) -> dict:
    """A review of an earlier commit. OLDEST was reviewed first, then OLDER, then OTHER_SHA."""
    read = build_description_line(more.pop("description", FakeGitHub().body))
    line = f"{short_of(short_since)}\n" if short_since else ""
    marker = tool.marker(sha, base=more.pop("base", "main"), verdict=more.pop("verdict", "approve"))
    body = f"{more.pop('said', f'Said about {sha}.')}\n\n{line}{read}\n{marker}"
    at = more.pop("at", f"2026-12-{ {OLDEST: '09', OLDER: '10'}.get(sha, '11') }T10:00:00Z")
    return github_review(more.pop("login", tool.login), "User", more.pop("state", "COMMENTED"), body, at)


def change(*lines: tuple[int, int], status: str = "ahead") -> tuple[str, list[tuple[int, int]], bytes]:
    """What GitHub says of the commits since an earlier one: the added and removed lines of each file."""
    return status, list(lines), b"diff --git a/x.py b/x.py\n+only_the_new_line = 1\n"


LINES_40, LINES_41 = change((15, 5), (4, 16)), change((15, 5), (4, 17))
# The earlier reviews, what changed since each of their commits, and the commit since which codex reviews, or None if it reviews the whole PR
REPEATS: dict[str, tuple[list[dict], dict[str, tuple], str | None]] = {
    "40 lines": ([earlier(OLDER), earlier()], {OLDER: LINES_41, OTHER_SHA: LINES_40}, OTHER_SHA),
    "41 lines": ([earlier(OLDER), earlier()], {OLDER: LINES_41, OTHER_SHA: LINES_41}, None),
    "both whole reviews were dismissed": (
        [earlier(OLDER, state="DISMISSED"), earlier(state="DISMISSED")],
        {OLDER: LINES_41, OTHER_SHA: LINES_40},
        OTHER_SHA,
    ),
    "40 lines since the last whole review, and a short one between": (
        [earlier(OLDEST), earlier(OLDER), earlier(short_since=OLDER)],
        {OLDER: LINES_40, OTHER_SHA: change((1, 0))},
        OLDER,
    ),
    "41 lines since the last whole review, and a short one between": (
        [earlier(OLDEST), earlier(OLDER), earlier(short_since=OLDER)],
        {OLDER: LINES_41, OTHER_SHA: change((1, 0))},
        None,
    ),
    "only the description changed": ([earlier(OLDER), earlier(HEAD, description="Another text.")], {OLDER: LINES_41}, HEAD),
    "no longer an ancestor": ([earlier(OLDER), earlier()], {OLDER: LINES_41, OTHER_SHA: change((1, 0), status="diverged")}, None),
    "the last review is against another base": (
        [earlier(OLDEST), earlier(OLDER), earlier(base="release")],
        {OLDER: LINES_41, OTHER_SHA: change((1, 0))},
        None,
    ),
    "the last review is a stranger's": (
        [earlier(OLDEST), earlier(OLDER), earlier(login="a-stranger")],
        {OLDER: LINES_41, OTHER_SHA: change((1, 0))},
        None,
    ),
    "only one whole review": ([earlier()], {OTHER_SHA: change((1, 0))}, None),
    "only one whole review, and a short one": (
        [earlier(OLDER), earlier(short_since=OLDER)],
        {OLDER: change((1, 0)), OTHER_SHA: change((1, 0))},
        None,
    ),
    "two whole reviews, the first against another base": (
        [earlier(OLDER, base="release"), earlier()],
        {OLDER: change((1, 0)), OTHER_SHA: change((1, 0))},
        None,
    ),
    "no review": ([], {}, None),
}


def run_repeat(setting: Setting, github: FakeGitHub) -> tuple[dict, FakeReviewers]:
    """A run in which the reviewer reports a real problem and a guess, in each pass. The guess is always dropped."""
    given = failure("x = 1", summary="A real problem."), failure("x = 2", severity="blocking", summary="Only a guess.")
    reviewers = setting.reviewers(answer("approve", *given))
    code, result = setting.run(github, reviewers)
    assert (code, result["output_state"], len(result["findings"])) == (1, "request_changes", 1)
    assert "A real problem." in github.posts[-1]["body"] and "Only a guess." not in github.posts[-1]["body"]
    return json.loads(setting.log.read_text().splitlines()[-1]), reviewers


def assert_reviewed_whole(setting: Setting, github: FakeGitHub) -> None:
    line, reviewers = run_repeat(setting, github)
    assert (len(reviewers.calls), line["short_repeat_since"]) == (2, None)
    assert "short_repeat_review" not in github.posts[-1]["body"]


def assert_reviewed_since(setting: Setting, github: FakeGitHub, since: str) -> ReviewerCall:
    line, reviewers = run_repeat(setting, github)
    (call,) = reviewers.calls
    assert call.argv[call.argv.index("-m") + 1] == CODEX.model and RULES.strip() in call.request
    marker = CODEX.marker(github.head, verdict="request_changes")
    assert github.posts[-1]["body"].splitlines()[-3:] == [short_of(since), build_description_line(github.body), marker]
    fields = ("short_repeat_since", "candidates", "suspected", "model", "find_model")
    assert [line[name] for name in fields] == [since, None, None, CODEX.model, CODEX.model]
    (reader,) = read_run_lines(setting.log)[-1]["readers"]
    assert (reader["effort"], [part["name"] for part in reader["passes"]]) == ("medium", ["short_repeat"])
    return call


@pytest.mark.parametrize("case", REPEATS)
def test_while_codex_is_spared_a_small_change_after_two_whole_reviews_gets_a_short_review(codex, case):
    reviews, changes, since = REPEATS[case]
    codex.now = while_codex_is_spared
    github = codex.github(reviews=list(reviews), changes_since=changes)
    if since is None:
        assert_reviewed_whole(codex, github)
        return
    call = assert_reviewed_since(codex, github, since)
    assert ("only_the_new_line" in call.request) is (since in changes)
    since_then = reviews[1:]  # in each short case, the last whole review is the second one
    assert all(review["body"].splitlines()[0] in call.request for review in since_then)


@pytest.mark.parametrize("last_verdict", ["request_changes", "approve"])
def test_a_short_review_gets_agys_latest_review_only_if_that_requests_changes(codex, last_verdict):
    """codex approved the head in its only review, and agy requested changes. Then the author declined agy's finding in the description, and agy reviewed again."""
    codex.now = while_codex_is_spared
    before = {"sha": HEAD, "description": "Another text."}
    agys_first = earlier(**before, tool=AGY, verdict="request_changes", said="agy's first request.", at="2026-12-11T11:00:00Z")
    agys_last = earlier(HEAD, tool=AGY, verdict=last_verdict, said="agy's last word.", at="2026-12-11T12:00:00Z")
    github = codex.github(reviews=[earlier(**before), agys_first, agys_last])
    call = assert_reviewed_since(codex, github, HEAD)
    if last_verdict == "request_changes":
        assert "agy's last word." in call.request
    else:
        assert "agy's first request." not in call.request
    # Another commit needs two whole reviews, and there has been only one
    vars(github).update(head=OTHER_SHA, changes_since={HEAD: change((1, 0))})
    assert_reviewed_whole(codex, github)


def test_a_short_review_never_counts_as_the_last_whole_one(codex):
    """The tool's own reviews of five commits, one after the other. The last commit has 41 lines more than the second, and 1 more than the fourth."""
    codex.now = while_codex_is_spared
    first, second, third, fourth, fifth = (digit * 40 for digit in "12345")
    github = codex.github(head=first)
    assert_reviewed_whole(codex, github)
    vars(github).update(head=second, changes_since={first: change((1, 0))})
    assert_reviewed_whole(codex, github)
    vars(github).update(head=third, changes_since={first: LINES_41, second: change((1, 0))})
    assert_reviewed_since(codex, github, second)
    vars(github).update(head=fourth, changes_since={first: LINES_41, second: LINES_40, third: change((1, 0))})
    assert_reviewed_since(codex, github, second)
    vars(github).update(head=fifth, changes_since={first: LINES_41, second: LINES_41, third: LINES_40, fourth: change((1, 0))})
    assert_reviewed_whole(codex, github)
    assert codex.run(github)[1]["output_state"] == "already_reviewed"


@pytest.mark.parametrize(("tool", "now"), [(CODEX, once_codex_is_not_spared), (AGY, while_codex_is_spared)], ids=["codex, no longer spared", "agy"])
def test_there_is_no_other_short_review(tmp_path, capsys, tool, now):
    setting = Setting(tool, tmp_path, capsys)
    setting.now = now
    assert_reviewed_whole(
        setting, setting.github(reviews=[earlier(OLDER, tool=tool), earlier(tool=tool)], changes_since={OLDER: LINES_40, OTHER_SHA: LINES_40})
    )


def test_without_nns_trials_codex_reviews_the_whole_pr_with_high_effort_and_its_deciding_model_in_both_runs(codex):
    codex.now = while_codex_is_spared
    reviews, changes, _ = REPEATS["40 lines"]
    github = codex.github(reviews=reviews, changes_since=changes, default_files=files_on_the_default_branch(trials=False))
    line, reviewers = run_repeat(codex, github)
    assert line["short_repeat_since"] is None and "short_repeat_review" not in github.posts[-1]["body"]
    assert [call.argv[call.argv.index("-m") + 1] for call in reviewers.calls] == [CODEX.model] * 2
    assert (line["model"], line["find_model"]) == (CODEX.model, CODEX.model)
    assert f"by codex ({CODEX.model}) on" in github.posts[-1]["body"]
    assert read_run_lines(codex.log)[-1]["readers"][0]["effort"] == "high"


# agy's model


HIGH, MEDIUM = AGY.model, "gemini-4-neon-medium"


def in_the_last_second_of_the_trial() -> datetime:
    return AGY_TRIAL_END - timedelta(seconds=1)


def once_the_trial_has_ended() -> datetime:
    return AGY_TRIAL_END


@pytest.mark.parametrize(
    ("number", "now", "model", "trials"),
    [
        (9, while_agy_is_spared, HIGH, True),
        (8, once_agy_is_not_spared, HIGH, True),
        (9, once_agy_is_not_spared, MEDIUM, True),
        (9, once_agy_is_not_spared, HIGH, False),
        (10, in_the_last_second_of_the_trial, MEDIUM, True),
        (11, in_the_last_second_of_the_trial, HIGH, True),
        (10, once_the_trial_has_ended, HIGH, True),
    ],
)
def test_during_the_trial_agys_model_depends_on_the_prs_number(tmp_path, capsys, number, now, model, trials):
    setting = Setting(AGY, tmp_path, capsys)
    setting.now = now
    github = setting.github(number=number, default_files=files_on_the_default_branch(trials=trials))
    reviewers = setting.reviewers(answer("approve", finding()))
    assert setting.run(github, reviewers)[0] == 0
    assert [call.argv[call.argv.index("--model") + 1] for call in reviewers.calls] == [model] * 2
    assert github.posts[0]["body"].splitlines()[-1] == replace(AGY, model=model).marker()
    line = json.loads(setting.log.read_text())
    assert (line["model"], line["find_model"]) == (model, model)
    (run,) = read_run_lines(setting.log)
    assert run["readers"][0]["model"] == model


@pytest.mark.parametrize(
    ("then", "today"), [(HIGH, once_agy_is_not_spared), (MEDIUM, once_the_trial_has_ended)], ids=["high, then medium", "medium, then high"]
)
def test_a_head_that_agy_reviewed_with_its_other_model_is_not_reviewed_again(tmp_path, capsys, then, today):
    setting = Setting(replace(AGY, model=then), tmp_path, capsys)
    setting.now = today
    assert_posts_nothing(setting, setting.github(number=9, reviews=[setting.standing()]), 1, "already_reviewed", reviewed=False)


# The arguments


@pytest.mark.parametrize("left_out", ["--reviewer", "--token-file"])
def test_leaving_out_the_reviewer_or_the_token_file_is_a_bad_argument(setting, left_out):
    at = setting.token_argv.index(left_out)
    argv = [str(NUMBER), *setting.token_argv[:at], *setting.token_argv[at + 2 :]]
    assert_bad_argument(run_pull_request_second_family_review_cli, argv, setting.capsys, review=None, build_gh=None)


def test_another_users_token_is_an_error_before_the_pr_is_read(setting):
    github = setting.github(login="nedlern")
    code, result = setting.run(github)
    assert (code, result["changed"]) == (2, False) and [call[:2] for call in github.calls] == [["api", "user"]]
    assert_reasons_say(result, setting.tool.login)
