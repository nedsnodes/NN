"""Tests of bare_citation_rewrite against section 5 of docs_system__contract. lookup is a fake GitHub that notes each question."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from nn.pinfo.docs_system.bare_citation_rewrite.bare_citation_rewrite import (
    BareCitationRewriteResult,
    GitHubItem,
    GitHubLookupError,
    rewrite_bare_citations,
    run_bare_citation_rewrite_cli,
)

SITE = "https://github.com/o/r"
HASH = "1a2b3c4" + "d5e6f" * 6 + "abc"
PR = f"PR [Add a door]({SITE}/pull/12)"
GHI = f"GHI [The door sticks]({SITE}/issues/7)"
COMMIT = f'commit [1a2b3c4]({SITE}/commit/{HASH}) "Oil the door"'
DOC = "https://docs.google.com/document/d/abcDEF123_-x/edit"


class GitHub:
    """Item 12 of o/r is a pull request, 7 is an issue, and HASH is a commit. Nothing else can be found."""

    def __init__(self, **titles: str) -> None:
        self.titles = {"pr": "Add a door", "issue": "The door sticks", "commit": "Oil the door", **titles}
        self.asked: list[tuple[str, str]] = []

    def __call__(self, repo: str, ref: str, ref_kind: str) -> GitHubItem:
        self.asked.append((repo, ref))
        if repo == "o/r" and ref_kind == "number" and ref == "12":
            return GitHubItem("pr", self.titles["pr"], f"{SITE}/pull/12")
        if repo == "o/r" and ref_kind == "number" and ref == "7":
            return GitHubItem("issue", self.titles["issue"], f"{SITE}/issues/7")
        if repo == "o/r" and ref_kind == "commit" and HASH.startswith(ref):
            return GitHubItem("commit", self.titles["commit"], f"{SITE}/commit/{HASH}", short_sha=HASH[:7])
        raise GitHubLookupError(f"no {ref_kind} {ref} in {repo}")


def rewrite(text: str, repo: str | None = "o/r", github: GitHub | None = None) -> BareCitationRewriteResult:
    return rewrite_bare_citations(text, repo, lookup=github or GitHub())


# What is rewritten


@pytest.mark.parametrize(
    "bare, citation",
    [
        ("PR 12", PR),
        ("PR #12", PR),
        ("pull request 12", PR),
        ("pr #12", PR),
        ("Pull Request 12", PR),
        ("GHI 7", GHI),
        ("GHI #7", GHI),
        ("issue 7", GHI),
        ("issue #7", GHI),
        ("Issue #7", GHI),
        ("commit 1a2b3c4", COMMIT),
        ("Commit 1a2b3c4", COMMIT),
        (f"commit {HASH[:12]}", COMMIT),
        (f"commit {HASH}", COMMIT),
        ("o/r#12", PR),
        ("o/r#7", GHI),
        (f"{SITE}/pull/12", PR),
        (f"{SITE}/issues/7", GHI),
        (f"{SITE}/commit/{HASH}", COMMIT),
        (f"[{SITE}/issues/7]({SITE}/issues/7)", GHI),
        (f"[7]({SITE}/issues/7)", GHI),
        (f"[#12]({SITE}/pull/12)", PR),
        (f"PR [#12]({SITE}/pull/12)", PR),
        (f"[1a2b3c4]({SITE}/commit/{HASH})", COMMIT),
        (f"commit [1a2b3c4]({SITE}/commit/{HASH})", COMMIT),
        (f"commit [{SITE}/commit/{HASH}]({SITE}/commit/{HASH})", COMMIT),
        (f"{SITE}/pull/12#issuecomment-5", f"PR [Add a door]({SITE}/pull/12#issuecomment-5)"),
        (f"[12]({SITE}/pull/12#issuecomment-5)", f"PR [Add a door]({SITE}/pull/12#issuecomment-5)"),
    ],
)
def test_each_form_becomes_its_title_and_link(bare: str, citation: str) -> None:
    result = rewrite(f"Before {bare}, after.")
    assert (result.output_state, result.text, result.unresolved) == ("fixed", f"Before {citation}, after.", [])
    (entry,) = result.rewrites
    assert (entry["original"], entry["citation"]) == (bare, citation)


@pytest.mark.parametrize("default", [None, "other/repo"])
@pytest.mark.parametrize("bare, citation", [("o/r#12", PR), (f"{SITE}/issues/7", GHI), (f"{SITE}/commit/{HASH}", COMMIT), (f"[#12]({SITE}/pull/12)", PR)])
def test_a_citation_that_names_its_repo_uses_that_one_and_no_default(bare: str, citation: str, default: str | None) -> None:
    assert rewrite(f"See {bare} now.", repo=default).text == f"See {citation} now."


@pytest.mark.parametrize(
    "verb", ["close", "closes", "closed", "fix", "fixes", "fixed", "resolve", "resolves", "resolved", "Fixes", "Closes", "Resolved", "Fixes:"]
)
@pytest.mark.parametrize("item, repo", [("o/r#7", None), ("o/r#7", "other/repo"), ("#7", "o/r")])
def test_words_that_close_an_issue_stay_as_written(verb: str, item: str, repo: str | None) -> None:
    result = rewrite(f"This {verb} {item}.\n", repo)
    assert (result.output_state, result.text) == ("fixed", f"This {verb} {item} ({GHI}).\n")
    again = rewrite(result.text, repo)
    assert (again.output_state, again.text) == ("pass", result.text)


def test_a_closing_word_gets_its_citation_though_an_unrelated_link_follows() -> None:
    assert rewrite("Fixes o/r#7 ([runbook](https://example.com))").text == f"Fixes o/r#7 ({GHI}) ([runbook](https://example.com))"


def test_a_hash_of_digits_alone_is_looked_up_as_a_commit_when_the_word_says_so() -> None:
    asked = []

    def lookup(repo: str, ref: str, ref_kind: str) -> GitHubItem:
        asked.append((repo, ref, ref_kind))
        return GitHubItem("commit", "Oil the door", f"{SITE}/commit/0802922", short_sha="0802922")

    assert rewrite_bare_citations("commit 0802922", "o/r", lookup=lookup).output_state == "fixed"
    assert asked == [("o/r", "0802922", "commit")]


# What is reported, with the promised words

REPORTED = [
    ("#12", "o/r", ["untyped number"]),
    ("PRs 9 and 10", "o/r", ["several items"]),
    ("PR 12", None, ["repo unknown", "--default-repo"]),
    ("GHI 7", None, ["repo unknown", "--default-repo"]),
    ("issue #7", None, ["repo unknown", "--default-repo"]),
    ("commit 1a2b3c4", None, ["repo unknown", "--default-repo"]),
    ("Fixes #7", None, ["repo unknown", "--default-repo"]),
    ("1a2b3c4", "o/r", ["commit hash"]),
    (HASH, "o/r", ["commit hash"]),
    (DOC, "o/r", ["Google Docs"]),
    (f"[{DOC}]({DOC})", "o/r", ["Google Docs"]),
    ("[12](https://example.com/page)", "o/r", ["bare number"]),
    ("PR 7", "o/r", ["is an issue, not a PR"]),
    ("GHI 12", "o/r", ["is a PR, not an issue"]),
    ("issue #12", "o/r", ["is a PR, not an issue"]),
    ("PR 404", "o/r", []),
    ("commit 9f9f9f9", "o/r", []),
    ("o/r#404", "o/r", []),
]


@pytest.mark.parametrize("bare, repo, words", REPORTED)
def test_what_it_cannot_identify_stays_and_is_reported_while_the_rest_is_rewritten(bare: str, repo: str | None, words: list[str]) -> None:
    result = rewrite(f"See {bare} and o/r#12 too.", repo)
    assert (result.output_state, result.text) == ("needs_human", f"See {bare} and {PR} too.")
    (entry,) = result.unresolved
    assert entry["original"] and entry["original"] in bare
    assert entry["reason"] and all(word in entry["reason"] for word in words)
    assert len(result.rewrites) == 1


# What is left alone


@pytest.mark.parametrize(
    "text",
    [
        "",
        "No citation here.",
        "The words defaced, effaced and deadbeef have letters only, and 1234567 has digits only.",
        "abc123 is too short, and " + "a1" * 21 + " is too long.",
        "APR 12 is a date.",
        "Tag it #root-cause and #last_edit: 2026-12-08. The 42 threads are in 7 docs.",
        'Landed in commit 1a2b3c4 "Oil the door".',
        f'commit 1a2b3c4 "Fixes {SITE}/issues/7 and o/r#7, see PR 12"',
        'commit 1a2b3c4 "Fixes o/r#7"',
        f"{PR}, {GHI} and {COMMIT}.",
        f"Fixes o/r#7 ({GHI})",
        f"`PR 12` and ``#12 `{HASH}` `` and `{DOC}`",
        f"```\nPR 12\n#12\n{SITE}/pull/12\n```\n",
        "Text.\n\n```\nPR 12, never closed\n\nissue #7\n",
        f"- item\n\n  ```\n  {HASH}\n  ```\n",
        "Windows\r\nline ends\r\n",
    ],
)
def test_text_without_a_bare_citation_passes_unchanged(text: str) -> None:
    github = GitHub()
    result = rewrite(text, github=github)
    assert (result.output_state, result.text, result.rewrites, result.unresolved, github.asked) == ("pass", text, [], [], [])


@pytest.mark.parametrize(
    "block", ["~~~\nPR 12\n~~~~\n", "```\nPR 12\n   ```\n", "~~~\nPR 12\n~~~`\nPR 12\n```\nPR 12\n~~~\n", "````\nPR 12\n```\nPR 12\n````\n"]
)
def test_a_code_block_ends_only_at_its_own_kind_of_fence(block: str) -> None:
    assert rewrite(f"{block}GHI 7 is outside.").text == f"{block}{GHI} is outside."


def test_words_in_quotation_marks_after_a_cited_pr_are_read_like_any_others() -> None:
    assert rewrite(f'{PR} "see GHI 7, not `GHI 7`"').text == f'{PR} "see {GHI}, not `GHI 7`"'


def test_the_address_of_a_doc_is_reported_without_the_punctuation_after_it() -> None:
    (entry,) = rewrite(f"See {DOC}.").unresolved
    assert entry["original"] == DOC


def test_everything_around_a_citation_stays_exactly_the_same() -> None:
    before = "\ufeff# Títle  \r\n\r\n\tTab, trailing spaces   \r\n| a | b |\r\n| --- | --- |\r\n| "
    after = " | \u2028 é \U0001f600 |\r\n\n\n* `PR 12`\\\n<!-- x -->\x0c end  "
    assert rewrite(f"{before}PR 12{after}").text == f"{before}{PR}{after}"


@pytest.mark.parametrize("fence", ["```", "~~~"])
@pytest.mark.parametrize("line_end", ["\n", "\r\n"])
def test_a_citation_after_a_code_block_is_rewritten_and_one_inside_is_not(fence: str, line_end: str) -> None:
    lines = ["PR 12", "", f"{fence}python", "PR 12", fence, "PR 12", "", fence, "PR 12", fence, "", "GHI 7", ""]
    result = rewrite(line_end.join(lines))
    expected = [PR, "", f"{fence}python", "PR 12", fence, PR, "", fence, "PR 12", fence, "", GHI, ""]
    assert (result.output_state, result.text) == ("fixed", line_end.join(expected))


@pytest.mark.parametrize("end", [".", ",", ";", ":", "!", "?", ")", "**", "\n"])
@pytest.mark.parametrize("bare, citation", [("PR 12", PR), (f"{SITE}/pull/12", PR), ("o/r#7", GHI), ("commit 1a2b3c4", COMMIT)])
def test_what_follows_a_citation_is_not_taken_into_it(bare: str, citation: str, end: str) -> None:
    assert rewrite(f"See ({bare}{end} Next").text == f"See ({citation}{end} Next"


@pytest.mark.parametrize("end", [".", ",", ";", ":", "!", "?", ")", "\n"])
def test_what_follows_the_address_of_a_comment_is_not_taken_into_it(end: str) -> None:
    address = f"{SITE}/pull/12#issuecomment-5"
    assert rewrite(f"See ({address}{end} Next").text == f"See (PR [Add a door]({address}){end} Next"


# An address with a # or a ? part, and one that ends in its number
ADDRESSES = [f"{SITE}/pull/12#issuecomment-5", f"{SITE}/pull/12?diff=split", f"{SITE}/pull/12"]


@pytest.mark.parametrize("mark", ["**", "_", "~~", ">", '"', "'", "`"])
@pytest.mark.parametrize("address", ADDRESSES)
def test_a_mark_after_an_address_is_not_taken_into_it(address: str, mark: str) -> None:
    assert rewrite(f"See {address}{mark} Next").text == f"See PR [Add a door]({address}){mark} Next"


@pytest.mark.parametrize("after", ["|Next|", "\u2014and so on", "'s end", "~~(old)", "**bold", "<br>Next", "--and so on", "_--details"])
@pytest.mark.parametrize("address", ADDRESSES)
def test_a_mark_with_a_word_right_behind_it_is_not_taken_into_the_address(address: str, after: str) -> None:
    assert rewrite(f"See {address}{after}").text == f"See PR [Add a door]({address}){after}"


def test_a_dash_after_an_address_in_italics_stays_outside_the_link() -> None:
    address = f"{SITE}/pull/12#issuecomment-5"
    assert rewrite(f"See _{address}_--details").text == f"See _PR [Add a door]({address})_--details"


@pytest.mark.parametrize("name", ["related_issue", "related__issue", "my_PR", "last_commit"])
def test_a_name_that_ends_in_a_type_word_stays_before_a_link(name: str) -> None:
    assert rewrite(f"See {name} [#12]({SITE}/pull/12).").text == f"See {name} {PR}."


@pytest.mark.parametrize("mark", ["**", "_", "__"])
def test_a_type_word_and_link_inside_marks_are_rewritten_together(mark: str) -> None:
    assert rewrite(f"See {mark}pull request [#12]({SITE}/pull/12){mark}.").text == f"See {mark}{PR}{mark}."


def test_a_slash_after_the_address_of_a_comment_leaves_that_address_whole() -> None:
    address = f"{SITE}/pull/12#issuecomment-5"
    assert rewrite(f"See {address}/ Next").text in (f"See PR [Add a door]({address})/ Next", f"See PR [Add a door]({address}/) Next")


@pytest.mark.parametrize("address", [f"{SITE}/pull/12_extra", f"{SITE}/pull/12\u00e9"])
def test_a_number_with_a_letter_behind_it_is_another_address(address: str) -> None:
    result = rewrite(f"See {address} and PR 12.")
    assert (result.text, len(result.rewrites)) == (f"See {address} and {PR}.", 1)


@pytest.mark.parametrize("part", ["?id=MDE4Ok5v==", "?source=release_", "#issuecomment-5"])
@pytest.mark.parametrize("words", ["#12", "12", "its address"])
def test_a_link_keeps_its_address_whatever_that_ends_in(words: str, part: str) -> None:
    address = f"{SITE}/pull/12{part}"
    assert rewrite(f"See [{address if words == 'its address' else words}]({address}).").text == f"See PR [Add a door]({address})."


@pytest.mark.parametrize("mark", ["**", "_", "__", "~~", '"', "'"])
@pytest.mark.parametrize("address", [*ADDRESSES, f"{SITE}/issues/7", f"{SITE}/commit/{HASH}"])
def test_marks_around_an_address_stay_and_a_second_run_changes_nothing(address: str, mark: str) -> None:
    citation = {f"{SITE}/issues/7": GHI, f"{SITE}/commit/{HASH}": COMMIT}.get(address, f"PR [Add a door]({address})")
    first = rewrite(f"See {mark}{address}{mark}.")
    assert first.text == f"See {mark}{citation}{mark}."
    second = rewrite(first.text)
    assert (second.output_state, second.text) == ("pass", first.text)


@pytest.mark.parametrize(
    "title",
    [
        "Fix [a](b) and [c",
        "Close ] early",
        'Say "hi" and "bye',
        "A path C:\\dir\\",
        "Use `x` and a lone ` mark",
        "Revert PR 12 and #7, see 1a2b3c4",
        "Fixes o/r#7",
        f"Copy {DOC} and {SITE}/pull/12",
        "Stars *a* _b_ <c> (d",
        "12",
        "#12",
        "B2B",
        "abc1234",
    ],
)
@pytest.mark.parametrize("bare", ["PR 12", "GHI 7", "commit 1a2b3c4", "Fixes #7", f"[#12]({SITE}/pull/12)"])
def test_a_second_run_changes_nothing_whatever_the_title(title: str, bare: str) -> None:
    github = GitHub(pr=title, issue=title, commit=title)
    first = rewrite(f"First {bare}, then `PR 12` and more.", github=github)
    assert first.output_state == "fixed"
    second = rewrite(first.text, github=github)
    assert (second.output_state, second.text, second.rewrites) == ("pass", first.text, [])


@pytest.mark.parametrize("title", ["Fix [a](b) and [c", "Close ] early", 'Say "hi" and "bye'])
def test_a_title_with_brackets_or_quotation_marks_is_shown_whole(title: str) -> None:
    """In Markdown, a backslash before a punctuation mark isn't shown, and the mark doesn't end the link text or the quotation."""
    github = GitHub(pr=title, commit=title)
    pr = re.fullmatch(rf"PR \[((?:\\.|[^\\\[\]])*)\]\({SITE}/pull/12\)", rewrite("PR 12", github=github).text)
    commit = re.fullmatch(rf'commit \[1a2b3c4\]\({SITE}/commit/{HASH}\) "((?:\\.|[^\\"])*)"', rewrite("commit 1a2b3c4", github=github).text)
    assert pr and commit
    assert [re.sub(r"\\([^\w\s])", r"\1", shown[1]) for shown in (pr, commit)] == [title, title]


def test_each_item_is_looked_up_once_even_when_it_is_not_found() -> None:
    github = GitHub()
    result = rewrite(f"PR 12, o/r#12, {SITE}/pull/12, PR 404, o/r#404 and PR #404", github=github)
    assert sorted(github.asked) == [("o/r", "12"), ("o/r", "404")]
    assert (len(result.rewrites), len(result.unresolved)) == (3, 3)


# The command as a real process, with a fake gh as the only program on PATH

FAKE_GH = """#!{python}
import json, sys
answers = {answers!r}
with open({log!r}, "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[2] not in answers:
    sys.exit("a first line\\ngh: Not Found (HTTP 404)")
answer = answers[sys.argv[2]]
sys.stdout.buffer.write(answer if isinstance(answer, bytes) else json.dumps(answer).encode())
"""


class Command:
    def __init__(self, folder: Path) -> None:
        self.folder, self.log, self.gh = folder, folder / "log", folder / "gh"
        answers: dict[str, Any] = {
            "repos/o/r/issues/12": {"title": "Add a dóor", "html_url": f"{SITE}/pull/12", "pull_request": {"url": "x"}, "unknown": 1},
            "repos/o/r/issues/7": {"title": "The door sticks", "html_url": f"{SITE}/issues/7"},
            "repos/o/r/commits/1a2b3c4": {"sha": HASH, "html_url": f"{SITE}/commit/{HASH}", "commit": {"message": "Oil the door\n\nIt was stiff."}},
        }
        self.answer(answers)

    def answer(self, answers: dict[str, Any]) -> None:
        self.gh.write_text(FAKE_GH.format(python=sys.executable, answers=answers, log=str(self.log)), encoding="utf-8")
        self.gh.chmod(0o755)

    def run(self, text: str | bytes, *arguments: str) -> tuple[int, dict[str, Any]]:
        command = [sys.executable, "-m", "nn.pinfo.docs_system.bare_citation_rewrite", *arguments]
        environment = {**os.environ, "PATH": str(self.folder)}
        done = subprocess.run(command, check=False, input=text.encode() if isinstance(text, str) else text, env=environment, capture_output=True, timeout=60)
        assert b"Traceback" not in done.stderr
        assert done.returncode != 2 or done.stderr.strip()
        return done.returncode, json.loads(done.stdout)


@pytest.fixture
def command(tmp_path: Path) -> Command:
    return Command(tmp_path)


def test_the_command_rewrites_from_what_gh_says_and_keeps_line_endings(command: Command) -> None:
    code, output = command.run("É PR 12\r\nGHI 7\rcommit 1a2b3c4\n\n", "--default-repo", "o/r")
    assert (code, output["output_state"], output["unresolved"]) == (0, "fixed", [])
    assert output["text"] == f"É PR [Add a dóor]({SITE}/pull/12)\r\n{GHI}\r{COMMIT}\n\n"
    assert [entry["original"] for entry in output["rewrites"]] == ["PR 12", "GHI 7", "commit 1a2b3c4"]
    assert command.run(output["text"], "--default-repo", "o/r") == (0, {**output, "output_state": "pass", "rewrites": []})
    assert len(command.log.read_text().splitlines()) == 3


def test_the_command_reports_what_gh_cannot_find_and_does_the_rest(command: Command) -> None:
    code, output = command.run("PR 404 and PR 12", "--default-repo", "o/r")
    assert (code, output["output_state"], output["text"]) == (1, "needs_human", f"PR 404 and PR [Add a dóor]({SITE}/pull/12)")
    (entry,) = output["unresolved"]
    assert entry["original"] == "PR 404" and "gh: Not Found (HTTP 404)" in entry["reason"]


def test_the_command_needs_no_default_repo(command: Command) -> None:
    code, output = command.run("Item #12 and o/r#7.")
    assert (code, output["output_state"], output["text"]) == (1, "needs_human", f"Item #12 and {GHI}.")
    (entry,) = output["unresolved"]
    assert entry["original"] == "#12" and "untyped number" in entry["reason"]


def test_input_that_is_not_utf8_is_an_error(command: Command) -> None:
    code, output = command.run(b"Caf\xe9, see PR 12.", "--default-repo", "o/r")
    assert (code, output["output_state"], bool(output["reasons"])) == (2, "error", True)


PR_ANSWER = {"title": "Add a door", "html_url": f"{SITE}/pull/12", "pull_request": {"url": "x"}}
UNUSABLE = {
    # Each answer that is an object describes a pull request, as the citation does, and has one thing wrong with it.
    "PR 12": [
        *(b"", b"not JSON", b"[1, 2]", b"null", json.dumps(PR_ANSWER).encode().replace(b"Add a door", b"Caf\xe9")),
        *({name: value for name, value in PR_ANSWER.items() if name != missing} for missing in ("title", "html_url")),
        *({**PR_ANSWER, name: value} for name in ("title", "html_url") for value in (None, 5)),
    ],
    "commit 1a2b3c4": [b"[]", {"sha": HASH}, {"sha": HASH, "html_url": f"{SITE}/commit/{HASH}", "commit": None}],
}


@pytest.mark.parametrize("bare, answer", [(bare, answer) for bare, answers in UNUSABLE.items() for answer in answers])
def test_a_citation_is_reported_when_gh_prints_something_unusable(command: Command, bare: str, answer: Any) -> None:
    command.answer({"repos/o/r/issues/12": answer, "repos/o/r/commits/1a2b3c4": answer})
    code, output = command.run(f"See {bare}.", "--default-repo", "o/r")
    assert (code, output["output_state"], output["text"]) == (1, "needs_human", f"See {bare}.")
    assert [entry["original"] for entry in output["unresolved"]] == [bare]


def test_the_command_reports_citations_when_gh_is_missing(command: Command) -> None:
    command.gh.unlink()
    code, output = command.run("PR 12", "--default-repo", "o/r")
    assert (code, output["output_state"], output["text"]) == (1, "needs_human", "PR 12")
    assert "gh CLI not found" in output["unresolved"][0]["reason"]


@pytest.mark.parametrize("arguments, code", [(["--help"], 0), (["--no-such-option"], 2), (["--default-repo"], 2)])
def test_help_and_a_bad_argument_print_no_json(arguments: list[str], code: int, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        run_bare_citation_rewrite_cli(arguments)
    assert stopped.value.code == code
    captured = capsys.readouterr()
    assert "output_state" not in captured.out
    assert code == 0 or captured.err.strip()
