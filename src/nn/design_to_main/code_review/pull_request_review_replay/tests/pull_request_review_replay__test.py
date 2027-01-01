"""pull_request_review_replay: section 11 of the contract. Git is real, on temporary repositories. GitHub and claude are fakes."""

from __future__ import annotations

import io
import json
import shutil
import sys
from collections.abc import Collection, Sequence
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from nn.design_to_main.code_review.pull_request_mini_agent_review.tests.review_tool_test_helpers__common import CLAUDE_VERSION, ClaudeCall, ClaudeError, World
from nn.design_to_main.code_review.pull_request_review_replay.pull_request_review_replay import run_pull_request_review_replay_cli
from nn.design_to_main.code_review.tests.code_review_test_helpers__common import (
    DESCRIPTION,
    DIFF_LIMIT_BYTES,
    GITHUB_TOKEN_NAMES,
    HEAD,
    NUMBER,
    OTHER_SHA,
    OWN_RULE,
    PRIVATE_NOTE_OF_ITS_OWN,
    REPO,
    RULES,
    SETTINGS_PATH,
    SETUP_PATH,
    FakeGitHub,
    Raw,
    answer,
    assert_bad_argument,
    assert_reasons_say,
    failure,
    files_on_the_default_branch,
    files_with_own_words,
    finding,
    git,
    github_review,
    run_command,
    values_after,
)

PROMPTS = Path(__file__).parents[2] / "pull_request_mini_agent_review"
MAIN_PROMPT = "pull_request_mini_agent_review__prompt.md"
OPENING = "pull_request_mini_agent_review_opening__prompt.md"
FIND = "pull_request_mini_agent_review_find__prompt.md"
CHECK = "pull_request_mini_agent_review_check__prompt.md"
CHECK_ROLE = "pull_request_mini_agent_review_check_role__prompt.md"
PROMPT_FILES = [MAIN_PROMPT, OPENING, FIND, CHECK, CHECK_ROLE]
AGENT_TEXT_FIND = "pull_request_mini_agent_review_agent_text_find__prompt.md"
AGENT_TEXT_CHECK = "pull_request_mini_agent_review_agent_text_check__prompt.md"
AGENT_TEXT_CHECK_ROLE = "pull_request_mini_agent_review_agent_text_check_role__prompt.md"
AGENT_TEXT_RULES = "pull_request_mini_agent_review_agent_text_rules__prompt.md"
PRIVATE_DATA_RULES = "pull_request_mini_agent_review_private_data_rules__prompt.md"
TEXT_BESIDE_CODE_FIND = "pull_request_mini_agent_review_text_beside_code_find__prompt.md"
TEXT_BESIDE_CODE_CHECK_ROLE = "pull_request_mini_agent_review_text_beside_code_check_role__prompt.md"
PRIVATE_DATA_CHECK_ROLE = "pull_request_mini_agent_review_private_data_check_role__prompt.md"
# For each focus: the files of a PR that has it, and the prompts that only the first pass gets, only the second, and both. The main prompt isn't listed.
FOCUSES = {
    "code": ({"x.py": "x = 2\n"}, {OPENING, FIND}, {CHECK, CHECK_ROLE}, set()),
    "agent_text": (
        {"x.py": "x = 0\n", "AGENTS.md": "Do it.\n"},
        {OPENING, AGENT_TEXT_FIND},
        {AGENT_TEXT_CHECK, AGENT_TEXT_CHECK_ROLE, AGENT_TEXT_RULES},
        set(),
    ),
    "private_data": ({"x.py": "x = 0\n", "docs/a.md": "B.\n"}, {OPENING}, {AGENT_TEXT_CHECK, PRIVATE_DATA_CHECK_ROLE}, {PRIVATE_DATA_RULES}),
    "text_beside_code": (
        {"AGENTS.md": "Do it.\n"},
        {OPENING, TEXT_BESIDE_CODE_FIND},
        {AGENT_TEXT_CHECK, TEXT_BESIDE_CODE_CHECK_ROLE, AGENT_TEXT_RULES},
        set(),
    ),
}
SUSPECT, SERIOUS = finding(summary="A suspicion."), finding("important", summary="A real problem.")
FOUND, CHECKED = answer("request_changes", SUSPECT), answer("request_changes", SERIOUS)
NO_SUMMARY = {name: value for name, value in FOUND.items() if name != "summary"}
REVIEW_S = 600
ACCOUNTS = {"claude": ("nn-review1[bot]", "Bot"), "codex": ("nn-codex", "User")}
MARKERS = {
    "claude": "<!-- pull_request_mini_agent_review sha={} base={} verdict={} -->",
    "codex": "<!-- pull_request_codex_review sha={} base={} verdict={} model=gpt-6.3-astra -->",
}


def as_github_writes(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def posted(reviewer: str, sha: str, at: datetime, *, account: str | None = None, base: str = "main") -> dict:
    state = "CHANGES_REQUESTED" if reviewer == "claude" else "COMMENTED"
    return github_review(*ACCOUNTS[account or reviewer], state, f"Text.\n\n{MARKERS[reviewer].format(sha, base, 'request_changes')}", as_github_writes(at))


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
        self.calls, self.reviews, self.text_reviews, self.minted = [], [], [], []
        log = self.log.read_text()
        fakes = {"runner": self, "nn_dir": self.nn_dir, "pack_dir": self.pack_dir, "log_path": self.log}
        with self.claude_on_path():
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
    """What claude is given, its jail included, without the names of the temporary folders."""
    names = {call.value("--system-prompt-file"): "FILE", str(call.cwd): "FOLDER"}

    def without_names(text: str) -> str:
        for name, word in names.items():
            text = text.replace(name, word)
        return text

    argv = [without_names(arg) for arg in (*call.jail, *call.argv)]
    return without_names(call.request), argv, call.rules, call.files, call.timeout_s


# case


@pytest.mark.parametrize("private", [False, True])
def test_a_case_holds_what_the_reviewer_could_know(world, private):
    world.github.title, world.github.private = "Today's title", private
    code, result = world.build_case()
    assert (code, result["output_state"]) == (0, "built")
    wanted = {"repo": REPO, "number": NUMBER, "title": "Today's title", "body": DESCRIPTION, "branch": "some_agent/a-task", "base_ref": "main"}
    assert result["case"] == wanted | {"is_private": private, "head_sha": world.head}


@pytest.mark.parametrize(
    ("edited_before", "wall_s", "text_wall_s"),
    [(True, REVIEW_S, None), (False, REVIEW_S, None), (True, 60, REVIEW_S), (True, REVIEW_S, 60)],
    ids=["edited before", "only the first text before", "the review of agent texts took longer", "the review of code took longer"],
)
def test_the_description_is_the_one_at_the_reviews_start(world, edited_before, wall_s, text_wall_s):
    world.write_log(world.line | {"wall_s": wall_s} | ({"text_beside_code": {"verdict": "approve", "wall_s": text_wall_s}} if text_wall_s else {}))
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
    code, result = world.replay_case(case)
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
    world.github.edits = [(world.began - timedelta(hours=1), DESCRIPTION), (world.began + timedelta(hours=1), "Now it tells the answer.")]
    world.github.body = "Now it tells the answer."
    _, case = world.build_case()
    code, result = world.replay_case(case)
    assert (code, result["output_state"], len(world.reviews)) == (0, "replayed", 2)
    assert [seen(call) for call in world.reviews] == [seen(call) for call in world.real_calls]


def test_a_replay_of_a_private_case_says_what_is_private_there_and_no_project_can_replace_that(world):
    """The real review refuses a private repo, so only a replay shows these words."""

    def given(private: bool, words: str) -> list[tuple[set[str], str]]:
        world.commit(files_with_own_words(f"## project_rules\n\n{OWN_RULE}\n\n{words}"), "Its own words")
        git(world.clone, "fetch", "--quiet")
        assert world.replay_case(case_of(world, is_private=private))[0] == 0
        assert len(world.reviews) == 2
        return [(set(seen(call)[0].splitlines()), call.rules) for call in world.reviews]

    in_private, in_public = given(True, ""), given(False, "")
    assert given(True, PRIVATE_NOTE_OF_ITS_OWN) == in_private
    assert OWN_RULE in "".join(in_private[1][0]) + in_private[1][1]  # so the project's own file was read
    for (private, private_rules), (public, public_rules) in zip(in_private, in_public, strict=True):
        assert private_rules == public_rules and "project's own name" in " ".join(private - public)


def test_a_replay_of_the_review_of_agent_texts_beside_code_gives_claude_what_the_real_one_gave_it(world):
    change_pr(world, FOCUSES["text_beside_code"][0])
    world.github.files.append({"filename": "AGENTS.md", "additions": 1, "deletions": 0})
    world.text_claude = [FOUND, CHECKED]
    world.run()
    real = [seen(call) for call in world.text_reviews]
    world.github.reviews, world.github.calls = [], []
    _, case = world.build_case()
    code, result = world.replay_case(case, "--text_beside_code")
    assert (code, result["focus"], result["check"]["answer"], world.reviews) == (0, "text_beside_code", CHECKED, [])
    assert len(real) == 2 and [seen(call) for call in world.text_reviews] == real


def test_a_case_without_agent_texts_beside_code_has_no_such_review_to_replay(world):
    code, result = world.replay_case(case_of(world), "--text_beside_code")
    assert (code, result["output_state"], world.reviews, world.text_reviews) == (2, "error", [], [])


def test_a_pr_with_an_even_number_gets_the_setups_rules_in_a_replay(world):
    code, result = world.replay_case(case_of(world, number=NUMBER + 1))
    assert (code, result["number"]) == (0, NUMBER + 1) and world.reviews[1].rules == world.real_calls[1].rules


def test_the_output_holds_a_record_of_each_pass(world):
    world.claude = [FOUND, CHECKED]
    code, result = world.replay_case(case_of(world))
    assert (code, result["output_state"], result["repo"], result["number"], result["head_sha"]) == (0, "replayed", REPO, NUMBER, world.head)
    assert (result["review_rules_commit"], result["model"], result["claude_version"]) == ("origin/main", "some-model", CLAUDE_VERSION)
    assert {"prompts", "effort", "reasons"} <= set(result)
    for name, given in (("find", FOUND), ("check", CHECKED)):
        record = result[name]
        assert (record["answer"], record["cost_usd"], record["input_tokens"], record["output_tokens"]) == (given, 0.18, 10, 50)
        assert record["wall_s"] >= 0 and record["output_state"]


def test_a_finding_without_evidence_is_moved_from_the_second_passs_answer_to_dropped(world):
    world.claude = [FOUND, answer("request_changes", SERIOUS, failure("x = 2", summary="Only a guess."))]
    code, result = world.replay_case(case_of(world))
    assert (code, result["check"]["answer"]["findings"]) == (0, [SERIOUS])
    assert [found["summary"] for found in result["dropped"]] == ["Only a guess."]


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
    files = {"image.png": b"\x89PNG\x00\xff\xfe", "latin.txt": "caf\u00e9\n".encode("latin-1")}
    world.push_to_pr(files)
    git(world.clone, "fetch", "--quiet", "origin", world.head)
    code, result = world.replay_case(case_of(world))
    assert code == 0, result["reasons"]
    assert len(world.reviews) == 2 and all(call.files.items() >= files.items() for call in world.reviews)


def test_claude_gets_only_the_promised_environment_variables(world, monkeypatch):
    for name in (*GITHUB_TOKEN_NAMES, "ANTHROPIC_API_KEY", "MADE_UP", "CLAUDE_CODE_PROMPT_CACHE_TTL"):
        monkeypatch.setenv(name, "the-callers")
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.delenv("LOGNAME", raising=False)
    world.replay_case(case_of(world))
    (env,) = [options["env"] for cmd, options in world.calls if Path(cmd[0]).name == "claude"]  # claude --version
    assert set(env) <= {"HOME", "PATH", "LANG", "USER", "TMPDIR", "CLAUDE_CODE_PROMPT_CACHE_TTL"} and env["LANG"] == "C.UTF-8"
    assert len(world.reviews) == 2
    for call in world.reviews:
        given = dict(values_after(call.jail, "--setenv", 2))
        assert "--clearenv" in call.jail and set(call.env) == {"PATH"} and set(given) == {"PATH", "HOME", "CLAUDE_CODE_PROMPT_CACHE_TTL"}
        assert given["CLAUDE_CODE_PROMPT_CACHE_TTL"] in {"5m", "1h"} and "the-callers" not in " ".join(call.jail)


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


def test_the_rules_and_the_setup_come_from_the_review_rules_commit_and_never_from_disk(world):
    """The settings and rules are those of the commit in DIR, and the setup that of the commit of the same name in the NN checkout."""
    git(world.clone, "switch", "--quiet", "--create", "other")
    git(world.clone, "merge", "--quiet", "--ff-only", "origin/main")
    settings, rules = world.clone / SETTINGS_PATH, world.clone / "other_rules.md"
    settings.write_text(files_on_the_default_branch(review_rules=[rules.name])[SETTINGS_PATH])
    rules.write_text("Rules of another commit.\n")
    git(world.clone, "add", "--all")
    git(world.clone, "commit", "--quiet", "--message=Other rules")
    git(world.nn_dir, "switch", "--quiet", "--create", "other")
    setup = world.nn_dir / SETUP_PATH
    setup.write_text(json.dumps(json.loads(setup.read_text()) | {"model": "other-model", "effort": "high"}))
    git(world.nn_dir, "commit", "--quiet", "--all", "--message=Other setup")
    rules.write_text("Rules on disk.\n")
    settings.write_text("Not settings.")
    setup.write_text("Not a setup.")
    for argv, wanted, model in (([], RULES, "some-model"), (["--review_rules_commit", "other"], "Rules of another commit.\n", "other-model")):
        code, result = world.replay_case(case_of(world), *argv)
        assert (code, result["review_rules_commit"]) == (0, argv[-1] if argv else "origin/main")
        assert wanted.strip() in world.reviews[1].rules and "Rules on disk." not in world.reviews[1].rules
        assert result["model"] == model and [call.value("--model") for call in world.reviews] == [model] * 2
        efforts = [call.value("--effort") if "--effort" in call.argv else None for call in world.reviews]
        assert efforts == [result["effort"]] * 2 and (result["effort"] == "high") is bool(argv)
    git(world.clone, "branch", "older", "origin/main~")  # a commit from before there were settings
    git(world.nn_dir, "branch", "older")
    for ref in ("no-such-ref", "older"):
        assert world.replay_case(case_of(world), "--review_rules_commit", ref)[0] == 2 and world.reviews == []


# run: other prompts


def copy_prompts(world: World, files: Collection[str] = PROMPT_FILES) -> str:
    """A folder with these prompt files and no other, with a mark at the end of each."""
    folder = world.folder / "prompts"
    folder.mkdir()
    for file in files:
        shutil.copy(PROMPTS / file, folder)
    for file in folder.iterdir():
        with file.open("a") as prompt:
            prompt.write(f"\nMARK OF {file.name}\n")
    return str(folder)


def change_pr(world: World, files: dict[str, str]) -> None:
    world.push_to_pr(files)
    git(world.clone, "fetch", "--quiet", "origin", world.head)


@pytest.mark.parametrize("focus", FOCUSES)
def test_each_prompt_of_a_focus_reaches_its_pass(world, focus):
    files, only_first, only_second, both = FOCUSES[focus]
    change_pr(world, files)
    folder = copy_prompts(world, {MAIN_PROMPT} | only_first | only_second | both)
    world.claude = world.text_claude = [FOUND, CHECKED]
    beside = focus == "text_beside_code"
    code, result = world.replay_case(case_of(world), "--prompts", folder, *(["--text_beside_code"] if beside else []))
    assert code == 0, result["reasons"]
    assert (code, result["prompts"], result["focus"]) == (0, folder, focus), result["reasons"]
    given = [f"{call.request}\n{call.rules}\n{' '.join(call.argv)}" for call in (world.text_reviews if beside else world.reviews)]
    marks = [{file.name for file in Path(folder).iterdir() if f"MARK OF {file.name}" in text} for text in given]
    assert [found - {MAIN_PROMPT} for found in marks] == [only_first | both, only_second | both]
    assert focus != "code" or MAIN_PROMPT in marks[1]  # only here does a pass get the main prompt whole


def test_docs_without_private_data_get_no_second_pass_unless_candidates_are_given(world):
    change_pr(world, FOCUSES["private_data"][0])
    code, found = world.replay_case(case_of(world))
    assert (code, found["output_state"], found["focus"], len(world.reviews)) == (0, "replayed", "private_data", 1) and not found.get("check")
    code, result = world.replay_case(case_of(world), "--candidates", world.save(found, "run.json"))
    assert (code, result["check"]["answer"], len(world.reviews)) == (0, answer(), 1)


@pytest.mark.parametrize(
    ("file", "fault"), [*((file, "{no_such_field}") for file in PROMPT_FILES), (MAIN_PROMPT, "{"), (MAIN_PROMPT, "}"), (FIND, "{"), (CHECK_ROLE, "}")]
)
def test_a_fault_in_a_prompt_is_an_error_that_names_the_file_before_claude_is_started(world, file, fault):
    prompt = Path(copy_prompts(world)) / file
    prompt.write_text(prompt.read_text() + f"{fault}\n")
    code, result = world.replay_case(case_of(world), "--prompts", str(prompt.parent))
    assert (code, result["output_state"], world.reviews) == (2, "error", [])
    assert [name for name in PROMPT_FILES if name in " ".join(result["reasons"])] == [file]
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
