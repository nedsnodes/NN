"""What codex's and agy's tools both promise, in section 3 of the contract. Each test runs both commands, and agy's with and without --token-file,
with the real pull_request_review behind them."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from nn.design_to_main.code_review.pull_request_agy_review.pull_request_agy_review import run_pull_request_agy_review_cli
from nn.design_to_main.code_review.pull_request_codex_review.pull_request_codex_review import (
    build_pull_request_codex_review_gh,
    run_pull_request_codex_review_cli,
)
from nn.design_to_main.code_review.pull_request_review.pull_request_review import PullRequestReviewError, review_pull_request
from nn.design_to_main.code_review.tests.code_review_test_helpers__common import (
    DIFF_LIMIT_BYTES,
    GITHUB_TOKEN_NAMES,
    HEAD,
    NUMBER,
    OTHER_SHA,
    REPO,
    SMALL_DIFF,
    TIMEOUT,
    FakeGitHub,
    FakeReviewers,
    Raw,
    answer,
    assert_bad_argument,
    assert_posted_review_holds,
    assert_reasons_say,
    codex_login_copy,
    finding,
    finding_without_line,
    github_review,
    make_codex_environ,
    markdown_outside_code,
    run_command,
    write_nn_files,
)

FIELDS = {"output_state", "repo", "number", "head_sha", "base_ref", "changed", "summary", "findings", "review_url", "body", "reasons", "dry_run"}
TOKEN = "github_pat_made_up"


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
    """Runs one of the two commands with a fake GitHub and a fake codex or agy, in temporary folders. codex's always gets a token file."""

    def __init__(self, tool: Tool, tmp_path: Path, capsys, *, token: bool = True) -> None:
        self.tool, self.capsys, self.log = tool, capsys, tmp_path / "logs" / "review.jsonl"
        self.nn_dir, self.environ = write_nn_files(tmp_path / "NN"), make_codex_environ(tmp_path)
        self.token_file = tmp_path / "github-token"
        self.token_file.write_text(f"{TOKEN}\n")
        self.token_argv = ["--token-file", str(self.token_file)] if token else []
        self.built: list[tuple] = []  # what each gh of the runs was made from: a token, or nothing
        self.builder = "build_token_gh" if token and tool is AGY else "build_gh"  # the argument that makes the gh of this run

    def github(self, **more) -> FakeGitHub:
        return FakeGitHub(**{"login": self.tool.login, **more})

    def reviewers(self, given=None, during: Callable | None = None) -> FakeReviewers:
        return FakeReviewers(during=during, **{self.tool.family: given or answer()})

    def command(self, github: FakeGitHub, reviewers: FakeReviewers) -> tuple[Callable[..., int], dict]:
        """The command's function and its fakes."""

        def review(repo, number, **asked):
            fakes = {"nn_dir": self.nn_dir, "runner": reviewers, "environ": self.environ, "log_path": self.log}
            return review_pull_request(repo, number, **{**asked, **fakes})

        def build(*token):
            self.built.append(token)
            return github

        def refuse(*args):
            self.built.append(("the wrong gh", *args))
            raise AssertionError("this run may not use this gh")

        if self.tool is CODEX:
            return run_pull_request_codex_review_cli, {"review": review, "build_gh": build}
        return run_pull_request_agy_review_cli, {"review": review, "build_gh": refuse, "build_token_gh": refuse, self.builder: build}

    def run(self, github=None, reviewers=None, *argv: str, number: int = NUMBER) -> tuple[int, dict]:
        cli, fakes = self.command(github or self.github(), reviewers or self.reviewers())
        code, result = run_command(cli, [str(number), *self.token_argv, *argv], self.capsys, **fakes)
        assert set(result) >= FIELDS and set(self.built) <= {(TOKEN,) if self.token_argv else ()}
        return code, result

    def standing(self, state: str = "APPROVED", *, login=None, user_type="User", body=None, at="2026-12-11T10:00:00Z", **marker) -> dict:
        return github_review(login or self.tool.login, user_type, state, body or f"Fine.\n\n{self.tool.marker(**marker)}", at)


@pytest.fixture(params=[(CODEX, True), (AGY, False), (AGY, True)], ids=["codex", "agy", "agy with a token file"])
def setting(request, tmp_path, capsys) -> Setting:
    tool, token = request.param
    return Setting(tool, tmp_path, capsys, token=token)


@pytest.fixture(params=[CODEX, AGY], ids=lambda tool: tool.name)
def token_setting(request, tmp_path, capsys) -> Setting:
    return Setting(request.param, tmp_path, capsys)


# Cases, exit codes and what is posted


@pytest.mark.parametrize("worst", [None, "minor", "important", "blocking"])
@pytest.mark.parametrize("said", ["approve", "request_changes"])
def test_the_verdict_is_what_the_reviewer_said_unless_a_finding_is_serious(setting, said, worst):
    findings = [finding(worst)] if worst else []
    verdict = "request_changes" if worst in ("important", "blocking") else said
    github = setting.github()
    code, result = setting.run(github, setting.reviewers(answer(said, *findings)))
    assert (code, result["output_state"], result["changed"]) == (0 if verdict == "approve" else 1, verdict, True)
    assert [post["event"] for post in github.posts] == ["APPROVE" if verdict == "approve" else "COMMENT"]
    assert github.posts[0]["commit_id"] == HEAD and github.posts[0]["body"].splitlines()[-1] == setting.tool.marker(verdict=verdict)
    assert (result["repo"], result["number"], result["head_sha"], result["base_ref"], result["dry_run"]) == (REPO, NUMBER, HEAD, "main", False)
    assert result["summary"] == "Sets x to 1." and result["findings"] == findings and result["review_url"].startswith("https://github.com/")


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


def test_a_pr_that_closes_during_the_review_gets_no_review(setting):
    github = setting.github()
    reviewers = setting.reviewers(during=lambda call: setattr(github, "state", "closed"))
    assert_posts_nothing(setting, github, 1, "not_open", reviewers, reviewed=True)


@pytest.mark.parametrize(("part", "value"), [("head", OTHER_SHA), ("base", "release")])
def test_a_head_or_base_that_changes_during_the_review_gets_no_review(setting, part, value):
    github = setting.github()
    reviewers = setting.reviewers(during=lambda call: setattr(github, part, value))
    assert_posts_nothing(setting, github, 1, "head_moved", reviewers, reviewed=True)


@pytest.mark.parametrize("size", [DIFF_LIMIT_BYTES, DIFF_LIMIT_BYTES + 1])
def test_a_diff_over_200000_bytes_is_too_large(setting, size):
    github = setting.github(diff=b"+" * size)
    if size > DIFF_LIMIT_BYTES:
        assert_posts_nothing(setting, github, 1, "too_large", reviewed=False)
    else:
        assert setting.run(github)[0] == 0


def test_a_diff_that_github_refuses_to_give_is_an_error(setting):
    assert_posts_nothing(setting, setting.github(refuse="github.diff"), 2, "error", reviewed=False)


@pytest.mark.parametrize(
    "given", [TIMEOUT, Raw("words"), Raw('{"status": "SUCCESS", "response": ""}'), OSError("not installed"), answer("approve", finding("huge"))]
)
def test_a_reviewer_without_a_usable_answer_is_an_error(setting, given):
    assert_posts_nothing(setting, setting.github(), 2, "error", setting.reviewers(given), reviewed=True)


def test_a_pr_that_cannot_be_read_is_an_error(setting):
    assert_posts_nothing(setting, setting.github(refuse=f"pulls/{NUMBER}"), 2, "error", reviewed=False)


def test_a_link_that_leaves_the_repo_is_an_error(setting):
    assert_posts_nothing(setting, setting.github(links={"docs/link.md": "/etc/passwd"}), 2, "error", reviewed=False)


def test_a_failure_that_nobody_foresaw_is_an_error_and_nothing_is_posted(setting):
    github = setting.github()
    cli, fakes = setting.command(github, setting.reviewers())

    def review(*args, **asked):
        raise ZeroDivisionError("unforeseen")

    code, result = run_command(cli, [str(NUMBER), *setting.token_argv], setting.capsys, **{**fakes, "review": review})
    assert (code, result["changed"], github.posts) == (2, False, [])


@pytest.mark.parametrize("number", [0])
def test_a_number_below_1_is_an_error_before_github_is_asked(setting, number):
    github = setting.github()
    code, result = setting.run(github, number=number)
    assert (code, result["changed"], github.calls) == (2, False, [])


def test_a_log_that_cannot_be_written_is_an_error_and_nothing_is_posted(setting):
    setting.log.mkdir(parents=True)
    github = setting.github()
    code, result = setting.run(github)
    assert (code, result["changed"], github.posts) == (2, False, [])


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

    class HeadMovesWithTheDiff(FakeGitHub):
        def __call__(self, args):
            answered = super().__call__(args)
            if any("github.diff" in arg for arg in args):
                self.head = OTHER_SHA
            return answered

    assert_posts_nothing(setting, HeadMovesWithTheDiff(login=setting.tool.login, diff=too_large), 1, "too_large", reviewed=False)


def test_bad_arguments(setting):
    cli, fakes = setting.command(setting.github(), setting.reviewers())
    for argv in ([], ["seven"], ["7", "8"], ["7", "--no-such-option"]):
        assert_bad_argument(cli, argv, setting.capsys, **fakes)


def test_nothing_else_is_written_to_github(setting):
    github = setting.github()
    setting.run(github)
    assert len(github.posts) == 1
    github.calls = [call for call in github.calls if "POST" not in call]
    github.assert_only_read()


# Standing reviews


@pytest.mark.parametrize("state", ["APPROVED", "COMMENTED", "CHANGES_REQUESTED"])
def test_its_own_review_in_any_of_three_states_stands(setting, state):
    assert_posts_nothing(setting, setting.github(reviews=[setting.standing(state)]), 1, "already_reviewed", reviewed=False)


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
        {"state": "PENDING"},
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


@pytest.mark.parametrize("before", ["", "```\n", "````\n", "~~~\n", "`", "text\n\n", "</details>\n"])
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


@pytest.mark.parametrize(
    "name", ["[x](https:evil.invalid).py", "a`[x](https:evil.invalid)`b.py", "``[x](https:evil.invalid)", "x.py\n\n[x](https:evil.invalid)"]
)
def test_a_findings_file_name_forms_no_link(setting, name):
    github = setting.github()
    setting.run(github, setting.reviewers([answer("approve", finding(file=name))] * 2))
    body = github.posts[0]["body"]
    assert "evil.invalid" in body and "evil.invalid" not in markdown_outside_code(body)


def test_the_review_holds_no_email_address(setting):
    address = "a.person+x@mail.example.com"
    found = finding(file=f"docs/{address}.md", summary=f"Signed in as {address}.")
    github = setting.github()
    setting.run(github, setting.reviewers([answer("approve", found, summary=f"By {address}, for <{address}>.")] * 2))
    body = github.posts[0]["body"]
    assert "example.com" not in body and "a.person" not in body and "Signed in as" in body


def test_a_finding_without_a_line_is_posted(setting):
    github = setting.github()
    code, result = setting.run(github, setting.reviewers([answer("request_changes", finding_without_line(severity="important"))] * 2))
    assert (code, result["findings"]) == (1, [finding("important", line=None)])
    assert "The name is unclear." in github.posts[0]["body"] and "None" not in github.posts[0]["body"]


# --dry-run, the time limit and the log


def test_a_dry_run_reviews_and_logs_and_posts_nothing(setting):
    github, reviewers = setting.github(), setting.reviewers()
    code, result = setting.run(github, reviewers, "--dry-run")
    assert (code, result["output_state"], result["changed"], result["dry_run"]) == (0, "planned", True, True)
    assert len(reviewers.calls) == 1 and len(setting.log.read_text().splitlines()) == 1
    github.assert_only_read()
    setting.run(github)
    assert result["body"] == github.posts[0]["body"]


def test_a_dry_run_that_would_not_post_says_why(setting):
    assert setting.run(setting.github(state="closed"), None, "--dry-run")[1]["output_state"] == "not_open"
    assert setting.run(setting.github(), setting.reviewers(TIMEOUT), "--dry-run")[0] == 2


def test_only_its_own_reviewer_runs_for_at_most_1800_seconds(setting):
    reviewers = setting.reviewers()
    setting.run(None, reviewers)
    assert [call.family for call in reviewers.calls] == [setting.tool.family] and 1795 <= reviewers.calls[0].timeout_s <= 1800
    line = json.loads(setting.log.read_text())
    assert (line["family"], line["model"], line["output_state"]) == (setting.tool.family, setting.tool.model, "approve")


def test_a_diff_that_is_not_utf8_is_reviewed(setting):
    github = setting.github(diff=SMALL_DIFF + b"+name = 'caf\xe9'\n")
    assert setting.run(github)[0] == 0 and len(github.posts) == 1


def test_another_repo_is_the_one_reviewed(setting):
    github = setting.github()
    _, result = setting.run(github, None, "--repo", "someone/else")
    about_a_repo = [call for call in github.calls if call[:2] != ["api", "user"]]
    assert result["repo"] == "someone/else" and about_a_repo and all("someone/else" in " ".join(call) for call in about_a_repo)


# The token file


@pytest.mark.parametrize("content", [None, b"", b" \n", b"one two", b"one\ntwo\n", b"\xff\xfe"])
def test_a_token_file_without_exactly_one_token_is_an_error_before_anything_is_read(token_setting, content):
    if content is None:
        token_setting.token_file.unlink()
    else:
        token_setting.token_file.write_bytes(content)
    github, reviewers = token_setting.github(), token_setting.reviewers()
    code, result = token_setting.run(github, reviewers)
    assert (code, result["changed"], token_setting.built, github.calls, reviewers.calls) == (2, False, [], [], [])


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
def test_every_call_uses_only_the_files_token_which_is_never_shown(token_setting, monkeypatch, problem):
    for name in GITHUB_TOKEN_NAMES:
        monkeypatch.setenv(name, "the-callers-token")
    program, reviewers = FakeGhProgram(token_setting.github(**problem)), token_setting.reviewers()
    cli, fakes = token_setting.command(program.github, reviewers)
    fakes[token_setting.builder] = lambda token: build_pull_request_codex_review_gh(token, run=program)
    code = cli([str(NUMBER), *token_setting.token_argv], **fakes)
    out, err = token_setting.capsys.readouterr()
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


def test_codexs_second_answer_is_the_one_posted(codex):
    github = codex.github()
    reviewers = codex.reviewers([answer("request_changes", finding("blocking", summary="A wrong guess.")), answer(summary="Checked.")])
    assert codex.run(github, reviewers)[0] == 0
    assert "Checked." in github.posts[0]["body"] and "A wrong guess." not in github.posts[0]["body"]


@pytest.mark.parametrize("answers", [[answer("approve", finding()), TIMEOUT], [Raw("words"), answer()]])
def test_nothing_is_posted_when_one_of_codexs_runs_fails(codex, answers):
    assert_posts_nothing(codex, codex.github(), 2, "error", codex.reviewers(answers), reviewed=True)


def test_without_codexs_login_nothing_is_reviewed(codex):
    (Path(codex.environ["CODEX_HOME"]) / "auth.json").unlink()
    assert_posts_nothing(codex, codex.github(), 2, "error", reviewed=False)


def test_only_the_log_says_that_codexs_login_could_not_be_saved_back(codex):
    reviewers = codex.reviewers(during=lambda call: codex_login_copy(call).write_text("not JSON"))
    code, result = codex.run(None, reviewers)
    assert code == 0 and not result["reasons"] and json.loads(codex.log.read_text())["problems"]
