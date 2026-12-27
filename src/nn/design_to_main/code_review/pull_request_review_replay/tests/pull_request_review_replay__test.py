"""pull_request_review_replay: section 11 of the contract. Git is real, on temporary repositories. GitHub and claude are fakes."""

from __future__ import annotations

import io
import json
import shutil
import sys
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from nn.design_to_main.code_review.pull_request_mini_agent_review.tests.review_tool_test_helpers__common import CLAUDE_VERSION, ClaudeCall, ClaudeError, World
from nn.design_to_main.code_review.pull_request_review_replay.pull_request_review_replay import run_pull_request_review_replay_cli
from nn.design_to_main.code_review.tests.code_review_test_helpers__common import (
    DIFF_LIMIT_BYTES,
    GITHUB_TOKEN_NAMES,
    HEAD,
    NUMBER,
    OTHER_SHA,
    REPO,
    RULES,
    RULES_PATH,
    SETUP_PATH,
    FakeGitHub,
    Raw,
    answer,
    assert_bad_argument,
    assert_reasons_say,
    assert_stands_in_a_block,
    finding,
    git,
    github_review,
    run_command,
)

PROMPTS = Path(__file__).parents[2] / "pull_request_mini_agent_review"
MAIN_PROMPT = "pull_request_mini_agent_review__prompt.md"
SUSPECT, SERIOUS = finding(summary="A suspicion."), finding("important", summary="A real problem.")
FOUND, CHECKED = answer("request_changes", SUSPECT), answer("request_changes", SERIOUS)
NO_SUMMARY = {name: value for name, value in FOUND.items() if name != "summary"}
REVIEW_S = 600
ACCOUNTS = {"claude": ("nn-review1[bot]", "Bot"), "codex": ("nn-codex", "User"), "agy": ("nn-agy", "User")}
MARKERS = {
    "claude": "<!-- pull_request_mini_agent_review sha={} base={} verdict={} -->",
    "codex": "<!-- pull_request_codex_review sha={} base={} verdict={} model=gpt-6.3-astra -->",
    "agy": "<!-- pull_request_agy_review sha={} base={} verdict={} model=gemini-4-neon-high -->",
}


def as_github_writes(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def posted(reviewer: str, sha: str, at: datetime, *, text: str = "Text.", account: str | None = None, base: str = "main") -> dict:
    state = "CHANGES_REQUESTED" if reviewer == "claude" else "COMMENTED"
    return github_review(*ACCOUNTS[account or reviewer], state, f"{text}\n\n{MARKERS[reviewer].format(sha, base, 'request_changes')}", as_github_writes(at))


class GitHubWithEdits(FakeGitHub):
    """A FakeGitHub that also tells how the description was edited: when, and the whole description after it."""

    edits: Sequence[tuple[datetime, str]] = ()

    def __call__(self, args: list[str]) -> bytes:
        if args[:2] != ["api", "graphql"]:
            return super().__call__(args)
        assert not any("mutation" in arg for arg in args)
        newest_first = sorted(self.edits, reverse=True)
        nodes = [{"editedAt": as_github_writes(at), "diff": text} for at, text in newest_first]
        return json.dumps({"data": {"repository": {"pullRequest": {"body": self.body, "userContentEdits": {"nodes": nodes}}}}}).encode()


class ReplayWorld(World):
    """The review tool's world, with a PR whose head was really reviewed once, in REVIEW_S seconds from self.began."""

    def __post_init__(self) -> None:
        super().__post_init__()
        self.github = GitHubWithEdits(login="nn-review1[bot]", user_type="Bot", head=self.head)
        self.run()
        (self.line,) = self.logged()
        self.line["wall_s"] = REVIEW_S
        self.began = datetime.fromisoformat(self.line["time"]) - timedelta(seconds=REVIEW_S)
        self.real_calls, self.calls, self.reviews = self.reviews, [], []
        self.github.reviews, self.github.posts, self.github.calls = [], [], []
        self.write_log(self.line)

    def write_log(self, *lines: dict) -> None:
        self.log.write_text("".join(json.dumps(line) + "\n" for line in lines))

    def replay(self, *argv: str) -> tuple[int, dict]:
        """Runs the command, and checks that it posts, logs and mints nothing."""
        self.calls, self.reviews, self.minted = [], [], []
        log = self.log.read_text()
        fakes = {"runner": self, "nn_dir": self.nn_dir, "pack_dir": self.pack_dir, "log_path": self.log}
        code, result = run_command(run_pull_request_review_replay_cli, list(argv), self.capsys, **fakes)
        self.github.assert_only_read()
        assert self.log.read_text() == log and self.minted == []
        return code, result

    def build_case(self) -> tuple[int, dict]:
        return self.replay("case", str(NUMBER), "--head", self.head, "--repo_dir", str(self.clone))

    def save(self, result: dict, name: str = "case.json") -> str:
        path = self.folder / name
        path.write_text(json.dumps(result))
        return str(path)

    def replay_case(self, case: dict, *argv: str) -> tuple[int, dict]:
        """run with this case. It asks GitHub nothing and fetches nothing."""
        code, result = self.replay("run", self.save(case), "--repo_dir", str(self.clone), *argv)
        assert not [cmd for cmd, _ in self.calls if Path(cmd[0]).name == "gh" or {"fetch", "pull", "clone"} & set(cmd)]
        assert result["changed"] is False
        return code, result


@pytest.fixture
def world(tmp_path, capsys) -> ReplayWorld:
    return ReplayWorld(tmp_path, capsys)


def case_of(world: World, **more) -> dict:
    """A hand-written case of the world's PR."""
    case = {"repo": REPO, "number": NUMBER, "title": "Set x to 1", "body": "Sets x to 1.", "branch": "some_agent/a-task", "base_ref": "main"}
    return {"case": case | {"head_sha": world.head} | more}


def seen(call: ClaudeCall) -> tuple:
    """What claude is given, without the names of the temporary folders."""
    argv = list(call.argv)
    argv[argv.index("--system-prompt-file") + 1] = "FILE"
    return call.request.replace(str(call.cwd), "FOLDER"), [arg.replace(str(call.cwd), "FOLDER") for arg in argv], call.rules, call.files, call.timeout_s


# case


def test_a_case_holds_what_the_reviewer_could_know(world):
    world.github.title = "Today's title"
    code, result = world.build_case()
    assert (code, result["output_state"]) == (0, "built")
    wanted = {"repo": REPO, "number": NUMBER, "title": "Today's title", "body": "Sets x to 1.", "branch": "some_agent/a-task", "base_ref": "main"}
    assert result["case"] == wanted | {"head_sha": world.head, "earlier_reviews": []}


@pytest.mark.parametrize("edited_before", [True, False], ids=["edited before", "only the first text before"])
def test_the_description_is_the_one_at_the_reviews_start(world, edited_before):
    minute = timedelta(minutes=1)
    edits = [(world.began - 90 * minute, "The first text."), (world.began - minute, "The text at the start.")]
    during_and_after = [(world.began + minute, "Edited while the review ran."), (world.began + 60 * minute, "It tells what the review found.")]
    before = edits if edited_before else edits[:1]
    world.github.edits, world.github.body = [*before, *during_and_after], during_and_after[-1][1]
    assert world.build_case()[1]["case"]["body"] == before[-1][1]


def test_a_description_that_github_shows_only_after_later_edits_is_an_error(world):
    world.github.edits = [(world.began + timedelta(minutes=1), "Edited while the review ran."), (world.began + timedelta(hours=1), "Edited later.")]
    world.github.body = "Edited later."
    code, result = world.build_case()
    assert code == 2 and "Edited" not in json.dumps(result)


def test_the_start_is_that_of_the_first_line_with_a_verdict_about_this_commit(world):
    began = datetime.fromisoformat(world.line["time"])
    hours = [-5, -4, -3, -2]
    others = [{"verdict": None}, {"repo": "someone/else"}, {"number": NUMBER + 1}, {"head_sha": OTHER_SHA}]
    earlier = [world.line | other | {"time": (began + timedelta(hours=hour)).isoformat()} for hour, other in zip(hours, others, strict=True)]
    world.write_log(*earlier, world.line, world.line | {"time": (began + timedelta(days=1)).isoformat()})
    world.github.edits = [(world.began + timedelta(hours=hour), f"Text of hour {hour}.") for hour in (-9, -1, 1)]
    assert world.build_case()[1]["case"]["body"] == "Text of hour -1."


@pytest.mark.parametrize("other", [{"verdict": None}, {"head_sha": OTHER_SHA}], ids=["no verdict", "another commit"])
def test_a_commit_without_a_review_in_the_log_is_an_error(world, other):
    world.write_log(world.line | other)
    assert world.build_case()[0] == 2


def test_the_earlier_reviews_are_those_of_other_commits_before_the_start(world):
    def at(hours: float) -> datetime:
        return world.began + timedelta(hours=hours)

    wanted = [posted("codex", HEAD, at(-3)), posted("agy", OTHER_SHA, at(-2)), posted("claude", OTHER_SHA, at(-1))]
    not_wanted = [
        posted("codex", OTHER_SHA, at(0.05)),  # while the review ran
        posted("claude", world.head, at(-1)),
        posted("codex", OTHER_SHA, at(-1), account="agy"),
        github_review("nn-codex", "User", "COMMENTED", "No marker.", as_github_writes(at(-1))),
    ]
    reviews = [wanted[1], *not_wanted, wanted[2], wanted[0]]
    world.github.reviews = [review | {"html_url": f"https://github.com/{REPO}/pull/{NUMBER}#{place}"} for place, review in enumerate(reviews)]
    code, result = world.build_case()
    assert code == 0, result["reasons"]
    reviews = result["case"]["earlier_reviews"]
    assert [(review["reviewer"], review["head_sha"], review["verdict"]) for review in reviews] == [
        ("codex", HEAD, "request_changes"),
        ("agy", OTHER_SHA, "request_changes"),
        ("claude", OTHER_SHA, "request_changes"),
    ]
    assert [datetime.fromisoformat(review["at"]) for review in reviews] == [at(-3), at(-2), at(-1)]
    assert all("Text." in review["body"] for review in reviews)


def test_the_base_is_that_of_nn_review1s_first_review_of_the_commit(world):
    """A stacked PR now points at main, but was reviewed against the branch below it."""
    git(world.origin, "branch", "below", "main")
    reviews = [
        posted("claude", OTHER_SHA, world.began - timedelta(hours=3), base="of-another-commit"),
        posted("claude", world.head, world.began - timedelta(hours=2), base="by-another-account", account="codex"),
        posted("codex", world.head, world.began - timedelta(hours=1), base="by-codex"),
        posted("claude", world.head, world.began + timedelta(minutes=10), base="below"),
        posted("claude", world.head, world.began + timedelta(hours=9)),
    ]
    world.github.reviews = [review | {"html_url": f"https://github.com/{REPO}/pull/{NUMBER}#{place}"} for place, review in enumerate(reviews)]
    code, case = world.build_case()
    assert code == 0, case["reasons"]
    assert case["case"]["base_ref"] == "below"
    code, result = world.replay_case({"case": case["case"] | {"earlier_reviews": []}})
    assert code == 0, result["reasons"]


def test_a_case_whose_base_branch_is_gone_is_an_error_that_says_what_to_do(world):
    """The parent branch of a stacked PR was deleted after its merge, and the PR points at main today."""
    review = posted("claude", world.head, world.began + timedelta(minutes=10), base="deleted-parent")
    world.github.reviews = [review | {"html_url": f"https://github.com/{REPO}/pull/{NUMBER}#0"}]
    code, result = world.build_case()
    assert (code, result["output_state"]) == (2, "error")
    assert_reasons_say(result, "choose a commit of another PR")


# run: the same review as the real one


def test_a_replay_of_a_case_gives_claude_what_the_real_review_gave_it(world):
    """The description was changed since, so today's would give another request."""
    world.github.edits = [(world.began - timedelta(hours=1), "Sets x to 1."), (world.began + timedelta(hours=1), "Now it tells the answer.")]
    world.github.body = "Now it tells the answer."
    _, case = world.build_case()
    code, result = world.replay_case(case)
    assert (code, result["output_state"], len(world.reviews)) == (0, "replayed", 2)
    assert [seen(call) for call in world.reviews] == [seen(call) for call in world.real_calls]


def test_the_usual_prompts_do_not_need_the_commit_of_an_earlier_review(world):
    """A force-push took that commit out of the PR, so DIR may not hold it."""
    world.github.reviews = [posted("claude", OTHER_SHA, world.began - timedelta(hours=1)) | {"html_url": f"https://github.com/{REPO}/pull/{NUMBER}#0"}]
    _, case = world.build_case()
    assert [review["head_sha"] for review in case["case"]["earlier_reviews"]] == [OTHER_SHA]
    code, result = world.replay_case(case)
    assert code == 0, result["reasons"]
    assert [seen(call) for call in world.reviews] == [seen(call) for call in world.real_calls]


def test_the_output_holds_a_record_of_each_pass(world):
    world.claude = [FOUND, CHECKED]
    code, result = world.replay_case(case_of(world))
    assert (code, result["output_state"], result["repo"], result["number"], result["head_sha"]) == (0, "replayed", REPO, NUMBER, world.head)
    assert (result["pack_ref"], result["model"], result["claude_version"]) == ("origin/main", "some-model", CLAUDE_VERSION)
    assert {"prompts", "effort", "reasons"} <= set(result)
    for name, given in (("find", FOUND), ("check", CHECKED)):
        record = result[name]
        assert (record["answer"], record["cost_usd"], record["input_tokens"], record["output_tokens"]) == (given, 0.18, 10, 50)
        assert record["wall_s"] >= 0 and record["output_state"]


def test_case_fetches_the_commit_that_run_needs(world):
    old = world.head
    world.push_to_pr({"x.py": "x = 2\n"})
    code, _ = world.replay_case(case_of(world))
    assert code == 2 and world.reviews == []
    world.write_log(world.line, world.line | {"head_sha": world.head})
    _, case = world.build_case()
    assert world.replay_case(case)[0] == 0 and world.reviews[0].files["x.py"] == b"x = 2\n"
    assert world.replay_case(case_of(world, head_sha=old))[0] == 0 and world.reviews[0].files["x.py"] == b"x = 1\n"


@pytest.mark.parametrize("bad", [Raw("words"), Raw("[]"), NO_SUMMARY, ClaudeError("Overloaded")], ids=["words", "a list", "no summary", "error"])
def test_a_pass_that_fails_is_an_error(world, bad):
    world.claude = [bad, answer()]
    code, result = world.replay_case(case_of(world))
    assert (code, result["output_state"], len(world.reviews)) == (2, "error", 1)
    assert "find" in result and not result.get("check")
    world.claude = [FOUND, bad]
    code, result = world.replay_case(case_of(world))
    assert (code, result["output_state"], len(world.reviews)) == (2, "error", 2) and result["find"]["answer"] == FOUND


def test_a_diff_that_is_too_large_exits_1_and_claude_is_not_started(world):
    world.push_to_pr({"large.txt": "x" * DIFF_LIMIT_BYTES + "\n"})
    git(world.clone, "fetch", "--quiet", "origin", world.head)
    code, result = world.replay_case(case_of(world))
    assert (code, result["output_state"], world.reviews) == (1, "too_large", [])
    argv = ["run", world.save(case_of(world)), "--repo_dir", str(world.clone)]
    assert run_pull_request_review_replay_cli(argv, runner=world, nn_dir=world.nn_dir, pack_dir=world.pack_dir, log_path=world.log) == 1
    assert len(world.capsys.readouterr().err.splitlines()) == 1


def test_a_diff_with_files_that_are_not_text_can_be_replayed(world):
    previous, files = world.head, {"image.png": b"\x89PNG\x00\xff\xfe", "latin.txt": "caf\u00e9\n".encode("latin-1")}
    world.push_to_pr(files)
    assert "image.png" in diff_since(world, previous)
    assert len(world.reviews) == 2 and all(call.files.items() >= files.items() for call in world.reviews)


def test_claude_gets_only_six_environment_variables(world, monkeypatch):
    for name in (*GITHUB_TOKEN_NAMES, "ANTHROPIC_API_KEY", "MADE_UP"):
        monkeypatch.setenv(name, "the-callers")
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.delenv("LOGNAME", raising=False)
    world.replay_case(case_of(world))
    environments = [options["env"] for cmd, options in world.calls if Path(cmd[0]).name == "claude"]
    assert len(environments) == 3  # claude --version and the two passes
    for env in environments:
        assert set(env) <= {"HOME", "PATH", "LANG", "USER", "TMPDIR"} and env["LANG"] == "C.UTF-8"


# run: one pass, and other input


def test_the_find_pass_of_one_run_can_be_checked_by_another(world, monkeypatch):
    world.claude = [FOUND, CHECKED]
    case = case_of(world)
    world.replay_case(case)
    find, check = map(seen, world.reviews)

    code, found = world.replay_case(case, "--find_only")
    assert (code, found["output_state"], found["find"]["answer"]) == (0, "replayed", FOUND) and not found.get("check")
    assert [seen(call) for call in world.reviews] == [find]

    world.claude = CHECKED
    code, result = world.replay_case(case, "--candidates", world.save(found, "run.json"))
    assert (code, result["output_state"], result["check"]["answer"]) == (0, "replayed", CHECKED)
    assert [seen(call) for call in world.reviews] == [check]

    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(found).encode())))
    assert world.replay_case(case, "--candidates", "-")[0] == 0 and [seen(call) for call in world.reviews] == [check]


def test_the_case_may_come_on_stdin(world, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(case_of(world, title="From stdin")).encode())))
    assert world.replay("run", "-", "--repo_dir", str(world.clone))[0] == 0 and "From stdin" in world.reviews[0].request


@pytest.mark.parametrize("bad", [Raw("words"), NO_SUMMARY], ids=["words", "no summary"])
def test_a_first_pass_that_failed_has_nothing_to_check(world, bad):
    world.claude = bad
    _, failed = world.replay_case(case_of(world), "--find_only")
    code, result = world.replay_case(case_of(world), "--candidates", world.save(failed, "run.json"))
    assert code == 2 and world.reviews == [] and failed["find"]["reasons"]
    assert_reasons_say(result, "first pass worked", *failed["find"]["reasons"])


@pytest.mark.parametrize(("argv", "effort"), [([], "low"), (["--effort", "max"], "max")], ids=["the setup's", "given"])
def test_effort_replaces_the_setups(tmp_path, capsys, argv, effort):
    world = ReplayWorld(tmp_path, capsys, setup={"effort": "low"})
    _, result = world.replay_case(case_of(world), *argv)
    assert result["effort"] == effort and [call.value("--effort") for call in world.reviews] == [effort] * 2


def test_the_rules_and_the_setup_come_from_the_pack_ref_and_never_from_disk(world):
    rules = world.nn_dir / RULES_PATH
    rules.write_text("Rules of another commit.\n")
    setup = world.nn_dir / SETUP_PATH
    setup.write_text(json.dumps(json.loads(setup.read_text()) | {"model": "other-model", "effort": "high"}))
    git(world.nn_dir, "commit", "--quiet", "--all", "--message=Other rules")
    ref = git(world.nn_dir, "rev-parse", "HEAD")
    rules.write_text("Rules on disk.\n")
    setup.write_text("Not a setup.")
    for argv, wanted, model in (([], RULES, "some-model"), (["--pack_ref", ref], "Rules of another commit.\n", "other-model")):
        code, result = world.replay_case(case_of(world), *argv)
        assert (code, result["pack_ref"]) == (0, argv[-1] if argv else "origin/main")
        assert wanted.strip() in world.reviews[1].rules and "Rules on disk." not in world.reviews[1].rules
        assert result["model"] == model and [call.value("--model") for call in world.reviews] == [model] * 2
        efforts = [call.value("--effort") if "--effort" in call.argv else None for call in world.reviews]
        assert efforts == [result["effort"]] * 2 and (result["effort"] == "high") is bool(argv)
    assert world.replay_case(case_of(world), "--pack_ref", "no-such-ref")[0] == 2 and world.reviews == []


# run: other prompts


def copy_prompts(world: World, more: str = "") -> str:
    """A folder with the five prompt files, with more text at the end of the main one, and a mark at the end of each."""
    folder = world.folder / "prompts"
    folder.mkdir()
    for file in PROMPTS.glob("*__prompt.md"):
        shutil.copy(file, folder)
    assert len(list(folder.iterdir())) == 5
    for file in folder.iterdir():
        with file.open("a") as prompt:
            prompt.write(f"{more if file.name == MAIN_PROMPT else ''}\nMARK OF {file.name}\n")
    return str(folder)


EARLIER_FIELDS = """
PREVIOUS={previous_head_sha}=

{earlier_reviews_fence}
{earlier_reviews}
{earlier_reviews_fence}

{diff_since_previous_head_fence}
{diff_since_previous_head}
{diff_since_previous_head_fence}
"""


def request_with_earlier_fields(world: World) -> str:
    (request,) = [call.request for call in world.reviews if "PREVIOUS=" in call.request][:1]
    return request.partition("PREVIOUS=")[2]


def test_other_prompts_may_name_the_earlier_reviews_and_the_diff_since_then(world):
    old = world.head
    git(world.origin, "switch", "--quiet", "main")
    world.commit({"docs/a.md": "Changed on main.\n"}, "Second on main")
    git(world.origin, "switch", "--quiet", "--detach", old)
    git(world.origin, "merge", "--quiet", "--no-ff", "--message=Merge main", "main")
    world.head = git(world.origin, "rev-parse", "HEAD")
    world.push_to_pr({"x.py": "x = 2\n", "fence.md": "`````\n"})
    git(world.clone, "fetch", "--quiet", "origin", "main", world.head)
    earlier = [
        {"reviewer": "codex", "head_sha": OTHER_SHA, "verdict": "approve", "at": "2026-12-19T10:00:00Z", "body": "The older one."},
        {"reviewer": "claude", "head_sha": old, "verdict": "request_changes", "at": "2026-12-19T11:00:00Z", "body": "The newer one.\n``````\ncode\n``````"},
    ]
    code, result = world.replay_case(case_of(world, earlier_reviews=earlier), "--prompts", copy_prompts(world, EARLIER_FIELDS))
    assert (code, result["output_state"]) == (0, "replayed")
    request = request_with_earlier_fields(world)
    sha, reviews, diff = request.partition("=")[0], *split_blocks(request)
    assert sha == old
    assert reviews.index("The older one.") < reviews.index("The newer one.") and "``````\ncode\n``````" in reviews
    assert "-x = 1" in diff and "+x = 2" in diff and "+`````" in diff and "docs/a.md" not in diff


def diff_since(world: ReplayWorld, previous: str) -> str:
    """What {diff_since_previous_head} becomes when previous was the last commit reviewed before world.head."""
    git(world.clone, "fetch", "--quiet", "origin", "main", world.head)
    earlier = [{"reviewer": "claude", "head_sha": previous, "verdict": "request_changes", "at": "2026-12-19T10:00:00Z", "body": "Text."}]
    code, result = world.replay_case(case_of(world, earlier_reviews=earlier), "--prompts", copy_prompts(world, EARLIER_FIELDS))
    assert code == 0, result["reasons"]
    return split_blocks(request_with_earlier_fields(world))[1]


def test_the_diff_since_the_previous_head_shows_what_was_taken_out_of_the_pr_again(world):
    previous = world.push_to_pr({"added.py": "added = 1\n"})
    world.push_to_pr({"added.py": None, "x.py": "x = 0\n", "docs/a.md": None, "docs/b.md": "A.\n"})
    diff = diff_since(world, previous)
    assert "-added = 1" in diff and "-x = 1" in diff and "+x = 0" in diff and "docs/a.md" in diff and "docs/b.md" in diff


@pytest.mark.parametrize("merges_main", [False, True], ids=["empty commit", "nothing but a merge of main"])
def test_the_diff_since_the_previous_head_is_none_if_nothing_is_left_to_show(world, merges_main):
    previous = world.push_to_pr({"x.py": "x = 0\n"} if merges_main else {})
    if merges_main:
        world.commit({"docs/a.md": "Changed on main.\n"}, "Second on main")
        git(world.origin, "switch", "--quiet", "--detach", previous)
        git(world.origin, "merge", "--quiet", "--no-ff", "--message=Merge main", "main")
        world.head = git(world.origin, "rev-parse", "HEAD")
    world.push_to_pr({})
    assert diff_since(world, previous) == "(none)"


def split_blocks(request: str) -> tuple[str, str]:
    """The texts of the first two blocks. Each stands between fences that are longer than any run of backticks in it."""
    blocks, lines = [], iter(request.splitlines())
    for line in lines:
        if line.startswith("```") and len(blocks) < 2:
            text = []
            for inner in lines:
                if inner == line:
                    break
                text.append(inner)
            blocks.append("\n".join(text))
            assert_stands_in_a_block(request, blocks[-1])
    return blocks[0], blocks[1]


def test_without_earlier_reviews_the_three_texts_are_none(world):
    assert world.replay_case(case_of(world), "--prompts", copy_prompts(world, EARLIER_FIELDS))[0] == 0
    request = request_with_earlier_fields(world)
    assert request.startswith("(none)=") and split_blocks(request) == ("(none)", "(none)")


def test_each_of_the_five_prompts_reaches_its_pass(world):
    folder = copy_prompts(world)
    code, result = world.replay_case(case_of(world), "--prompts", folder)
    assert (code, result["prompts"]) == (0, folder)
    given = [f"{call.request}\n{call.rules}\n{' '.join(call.argv)}" for call in world.reviews]
    marks = [{file.name for file in Path(folder).iterdir() if f"MARK OF {file.name}" in text} for text in given]
    name = "pull_request_mini_agent_review__{}__prompt.md".format
    first, second = {name("opening"), name("find")}, {name("check"), name("check_role"), MAIN_PROMPT}
    assert first <= marks[0] <= first | {MAIN_PROMPT} and marks[1] == second


PROMPT_FILES = [MAIN_PROMPT, *(f"pull_request_mini_agent_review__{name}__prompt.md" for name in ("opening", "find", "check", "check_role"))]


@pytest.mark.parametrize("file", PROMPT_FILES)
def test_a_fault_in_a_prompt_is_an_error_before_claude_is_started(world, file):
    prompt = Path(copy_prompts(world)) / file
    prompt.write_text(prompt.read_text() + "{no_such_field}\n")
    code, result = world.replay_case(case_of(world), "--prompts", str(prompt.parent))
    assert (code, result["output_state"], world.reviews) == (2, "error", []) and result["reasons"]
    if "check" in file:
        assert world.replay_case(case_of(world), "--prompts", str(prompt.parent), "--find_only")[0] == 0 and len(world.reviews) == 1


# Bad arguments


@pytest.mark.parametrize(
    "argv",
    [[], ["case", "7"], ["case", "seven", "--head", HEAD], ["run"], ["run", "-", "--effort", "huge"], ["run", "-", "--find_only", "--candidates", "run.json"]],
    ids=" ".join,
)
def test_bad_arguments(world, argv):
    assert_bad_argument(run_pull_request_review_replay_cli, argv, world.capsys, runner=world, nn_dir=world.nn_dir, pack_dir=world.pack_dir, log_path=world.log)
    assert world.calls == []


def test_the_error_line_of_a_bad_argument_starts_with_the_tools_name(world):
    with pytest.raises(SystemExit):
        run_pull_request_review_replay_cli(["run"], runner=world, nn_dir=world.nn_dir, pack_dir=world.pack_dir, log_path=world.log)
    assert world.capsys.readouterr().err.splitlines()[-1].startswith("pull_request_review_replay: ")
