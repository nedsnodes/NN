"""Tests of citation_check on GitHub, against sections 8 and 12 of docs_system__contract.

gh is a fake that answers as section 8 says. Where a test expects an error, the fake has the quote, so a tool that overlooks the problem finds it.
"""

from __future__ import annotations

import json
import re
import subprocess
from datetime import date, datetime
from typing import Any

import pytest

from nn.pinfo.docs_system.citation_check.citation_check import check_citation, run_citation_check_cli

REPO = "https://github.com/nedsnodes/NN"
PULL, ISSUE = f"{REPO}/pull/12", f"{REPO}/issues/12"
API = "https://api.github.com/repos/nedsnodes/NN"
HASH = "abc1234" + "0" * 33
GH = ["gh", "api", "--hostname", "github.com", "--paginate", "--slurp"]
Json = dict[str, Any]


def at(hour: int) -> str:
    return f"2026-12-20T{hour:02d}:00:00Z"


def post(number: int, body: str | None, hour: int = 10, *, kind: str = "issuecomment-", user: str | None = "ned", of: int = 12, page: str = PULL) -> Json:
    """A comment on item number `of`, whose web address is page. It was edited later than it was posted."""
    return {
        "id": number,
        "body": body,
        "html_url": f"{page}#{kind}{number}",
        "user": user and {"login": user},
        "created_at": at(hour),
        "updated_at": at(23),
        "issue_url": f"{API}/issues/{of}",
    }


def review_comment(number: int, body: str | None, hour: int = 10, *, user: str | None = "ned", of: int = 12) -> Json:
    fields = post(number, body, hour, kind="discussion_r", user=user)
    del fields["issue_url"]
    return {**fields, "pull_request_url": f"{API}/pulls/{of}"}


def review(number: int, body: str | None, hour: int | None = 10, *, user: str | None = "ned", of: int = 12) -> Json:
    fields = post(number, body, kind="pullrequestreview-", user=user)
    for name in ("created_at", "updated_at", "issue_url"):
        del fields[name]
    submitted = {} if hour is None else {"submitted_at": at(hour)}  # missing until the review is submitted
    return {**fields, **submitted, "pull_request_url": f"{API}/pulls/{of}"}


def commit(message: str, login: str | None = "ned", sha: str = HASH) -> Json:
    author = {"name": "Ned L", "email": "ned@example.com", "date": at(9)}
    return {"sha": sha, "html_url": f"{REPO}/commit/{sha}", "author": login and {"login": login}, "commit": {"message": message, "author": author}}


class GitHub:
    """Item 12, its posts and some commits. run stands in for subprocess.run, and check looks at the calls afterwards, because the tool may catch an assertion."""

    def __init__(
        self,
        title: str = "A title",
        body: str | None = "A description",
        *,
        comments: tuple[Json, ...] = (),
        reviews: tuple[Json, ...] = (),
        review_comments: tuple[Json, ...] = (),
        commits: tuple[Json, ...] = (),
        is_pull: bool = True,
        user: str | None = "ned",
        page_size: int = 100,
    ) -> None:
        self.page_size, self.commits = page_size, commits
        item = {"title": title, "body": body, "html_url": PULL if is_pull else ISSUE, "user": user and {"login": user}, "created_at": at(1)}
        self.one: dict[str, Json] = {"issues/12": {**item, "updated_at": at(23), **({"pull_request": {"url": "x"}} if is_pull else {})}}
        self.one |= {f"issues/comments/{entry['id']}": entry for entry in comments}
        self.one |= {f"pulls/comments/{entry['id']}": entry for entry in review_comments}
        self.one |= {f"pulls/12/reviews/{entry['id']}": entry for entry in reviews}
        self.lists = {"issues/12/comments": comments}
        if is_pull:
            self.lists |= {"pulls/12/reviews": reviews, "pulls/12/comments": review_comments}
        self.failures: dict[str, Any] = {}  # by path: an exception to raise, or an exit code, stdout and stderr
        self.calls: list[tuple[list[str], Json]] = []

    def run(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
        self.calls.append((list(command), options))
        path, _, query = command[-1].partition("?")
        path = path.lower().removeprefix("repos/nedsnodes/nn/")  # GitHub ignores capitals in the names of owners and repos
        if path in self.failures:
            failure = self.failures[path]
            if isinstance(failure, BaseException):
                raise failure
            return failed(command, failure)
        pages: list[Any]
        if path in self.lists and query == "per_page=100":
            entries, size = self.lists[path], self.page_size
            pages = [list(entries[start : start + size]) for start in range(0, len(entries), size)] or [[]]
        elif path in self.one:
            pages = [self.one[path]]
        else:
            name = path.removeprefix("commits/")
            pages = [entry for entry in self.commits if name != path and entry["sha"].startswith(name)]
            if not pages:
                return failed(command, NOT_FOUND)
        return subprocess.CompletedProcess(command, 0, json.dumps(pages, ensure_ascii=False).encode(), b"")

    def check(self, quote: str, source: str = PULL, **more: Any) -> Json:
        self.calls.clear()
        output = check_citation(source, quote, nn_gdocs=["no-nn-gdocs"], run=self.run, **more)
        for command, options in self.calls:
            assert command[:-1] == GH and command[-1].lower().startswith("repos/nedsnodes/nn/"), command
            assert not options.get("text") and 0 < options["timeout"] <= 120
            assert not quote.strip() or quote not in f"{command} {options}"
        assert output.keys() >= {"output_state", "source", "quote", "spots", "more_spots", "reasons", "warnings"}
        assert (output["output_state"] == "found") == bool(output["spots"])
        assert output["output_state"] != "error" or output["reasons"]
        return output

    def state(self, quote: str, source: str = PULL, **more: Any) -> str:
        return self.check(quote, source, **more)["output_state"]


def not_read(number: int, message: str) -> tuple[int, None, bytes]:
    return 1, None, f"gh: {message} (HTTP {number})\n".encode()


def failed(command: list[str], failure: tuple[int, bytes | None, bytes]) -> subprocess.CompletedProcess[bytes]:
    """How gh fails. It still prints JSON: here, a page that has the quote and would be right for this path, so that only the exit code shows the failure."""
    code, stdout, stderr = failure
    if stdout is None:
        entry = {**commit("No tool."), **review(3, "No tool."), **post(99, "No tool."), "title": "No tool"}
        stdout = json.dumps([[entry] if "?" in command[-1] else entry]).encode()
    return subprocess.CompletedProcess(command, code, stdout, stderr)


NOT_FOUND = not_read(404, "Not Found")
FAILURES = {
    "not found": NOT_FOUND,
    "forbidden": not_read(403, "Forbidden"),
    "no login": (4, b"", b"To get started with GitHub CLI, please run:  gh auth login\n"),
    "nothing printed": (0, b"", b""),
    "no JSON": (0, b"No tool", b""),
    "not UTF-8": (0, b'[{"title":"No tool \xff"}]', b""),
    "no list of pages": (0, b'{"title":"No tool"}', b""),
    "no page": (0, b"[]", b""),
    "too slow": subprocess.TimeoutExpired("gh", 120),
    "no program": FileNotFoundError("gh"),
}
EXITS = [FAILURES[name] for name in ("not found", "forbidden", "no login")]  # gh ran and failed


# Where the quote is found


def everywhere(words: str = "Say: No **tool**\r\nuses it.") -> GitHub:
    """The words stand in every part. The lists are in another order than the times, and gh needs several pages for each."""
    return GitHub(
        words,
        words,
        comments=(post(1, words, 15), post(2, words, 11, user=None)),
        reviews=(review(3, words, 14), review(4, words, 12)),
        review_comments=(review_comment(5, words, 13), review_comment(6, words, 10, user="agy")),
        page_size=1,
    )


@pytest.mark.parametrize("source", [PULL, ISSUE])
def test_every_part_of_a_pull_request_is_searched_in_order(source: str) -> None:
    output = everywhere().check("no tool uses", source)
    assert (output["output_state"], output["source"], output["more_spots"], output["warnings"]) == ("found", source, 0, [])
    assert [(spot["part"], spot["link"].partition("#")[2], spot["author"], datetime.fromisoformat(spot["time"]).hour) for spot in output["spots"]] == [
        ("title", "", "ned", 1),
        ("description", "", "ned", 1),
        ("review comment", "discussion_r6", "agy", 10),
        ("comment", "issuecomment-2", None, 11),
        ("review", "pullrequestreview-4", "ned", 12),
        ("review comment", "discussion_r5", "ned", 13),
        ("review", "pullrequestreview-3", "ned", 14),
        ("comment", "issuecomment-1", "ned", 15),
    ]
    for spot in output["spots"]:
        assert spot["link"].startswith(PULL)
        assert (spot["words"].split(), spot["before"].split(), spot["after"].split()) == (["No", "**tool**", "uses"], ["Say:"], ["it."])


@pytest.mark.parametrize("source", [PULL, ISSUE])
def test_an_issue_has_no_reviews_and_that_is_no_problem(source: str) -> None:
    issue = GitHub("No tool", "None", comments=(post(1, "No tool.", page=ISSUE),), is_pull=False, user=None)
    output = issue.check("No tool", source)
    comment = ("comment", "ned", f"{ISSUE}#issuecomment-1")
    assert [(spot["part"], spot["author"], spot["link"]) for spot in output["spots"]] == [("title", None, ISSUE), comment]
    assert output["warnings"] == []
    (spot,) = issue.check("No tool", f"{source}#issuecomment-1")["spots"]
    assert (spot["part"], spot["author"], spot["link"]) == comment
    assert issue.state("Every tool", source) == "not_found"


def test_a_quote_stands_in_one_part() -> None:
    github = GitHub("It ends", "here and", comments=(post(1, "goes on", 10), post(2, "and on", 11)), reviews=(review(3, "for ever", 12),))
    for quote in ("ends here", "here and goes", "on and on", "on for"):
        assert github.state(quote) == "not_found", quote
    (spot,) = github.check("goes on")["spots"]
    assert (spot["before"].strip(), spot["after"].strip()) == ("", "")


def test_the_first_ten_spots_are_listed_and_the_others_counted() -> None:
    github = GitHub("No tool", comments=tuple(post(number, "No tool.", number) for number in range(12, 0, -1)), page_size=5)
    output = github.check("No tool")
    links = [spot["link"].partition("#")[2] for spot in output["spots"]]
    assert (links, output["more_spots"]) == (["", *(f"issuecomment-{number}" for number in range(1, 10))], 3)


def test_empty_texts_are_no_error() -> None:
    for empty in (None, ""):
        github = GitHub("", empty, comments=(post(1, empty),), reviews=(review(2, empty),), review_comments=(review_comment(3, empty),))
        output = github.check("No tool")
        assert (output["output_state"], output["warnings"]) == ("not_found", [])
        for ending in ("issuecomment-1", "pullrequestreview-2", "discussion_r3"):
            assert github.state("No tool", f"{PULL}#{ending}") == "not_found"


@pytest.mark.parametrize("ending", ["pull/12", "issues/12", "pull/12#issuecomment-1", f"commit/{HASH}"])
def test_a_no_says_that_changed_files_and_commit_messages_of_a_pull_request_are_not_searched(ending: str) -> None:
    output = GitHub(comments=(post(1, "Yes."),), commits=(commit("Yes."),)).check("No tool", f"{REPO}/{ending}")
    left_out = [re.split(r"\b(?:not|neither)\b|n't\b", reason, maxsplit=1)[-1] for reason in output["reasons"]]  # what follows the no
    assert output["output_state"] == "not_found"
    assert any("changed files" in words and re.search("commit.*message|message.*commit", words) for words in left_out), output["reasons"]


@pytest.mark.parametrize("source", [PULL, ISSUE])
def test_words_only_in_a_changed_file_or_a_commit_message_are_not_in_the_pull_request(source: str) -> None:
    """The fake would give both lists, so a tool that searched them would find the words."""
    github = GitHub(commits=(commit("No tool uses it."),))
    github.lists |= {"pulls/12/files": ({"filename": "a.py", "patch": "+Every tool uses it."},), "pulls/12/commits": github.commits}
    for quote in ("Every tool uses it", "No tool uses it"):
        assert github.state(quote, source) == "not_found", quote
    for link in (f"{REPO}/commit/{HASH}", f"{PULL}/commits/{HASH}"):
        assert [spot["part"] for spot in github.check("No tool uses it", link)["spots"]] == ["commit message"]


def test_a_review_that_is_not_submitted_yet_is_searched() -> None:
    github = GitHub(reviews=(review(3, "No tool.", None), review(4, "No tool.", 12)))
    assert {spot["link"].rpartition("-")[2]: bool(spot["time"]) for spot in github.check("No tool")["spots"]} == {"3": False, "4": True}
    (spot,) = github.check("No tool", f"{PULL}#pullrequestreview-3")["spots"]
    assert spot["time"] is None


# A link to one comment, review or commit

ONE_POST = {
    "issuecomment-1": ("comment", "issuecomment-1", 15),
    "pullrequestreview-3": ("review", "pullrequestreview-3", 14),
    "discussion_r5": ("review comment", "discussion_r5", 13),
}


def assert_only_this_one(source: str, part: str, link_end: str, hour: int) -> None:
    (spot,) = everywhere().check("no tool uses", source)["spots"]
    assert (spot["part"], spot["link"], spot["author"]) == (part, f"{PULL}#{link_end}", "ned")
    assert datetime.fromisoformat(spot["time"]).hour == hour


@pytest.mark.parametrize("ending", ONE_POST)
@pytest.mark.parametrize("item", [PULL, ISSUE, f"{PULL}?x=1", "https://github.com/NedsNodes/nn/pull/12"])
def test_a_link_to_one_post_searches_only_that_one(item: str, ending: str) -> None:
    assert_only_this_one(f"{item}#{ending}", *ONE_POST[ending])


@pytest.mark.parametrize("ending", ["#r5", "/files#r5", "/changes#r5", "/files?diff=split#r5"])
def test_the_short_form_of_a_link_to_a_review_comment_searches_it(ending: str) -> None:
    assert_only_this_one(f"{PULL}{ending}", *ONE_POST["discussion_r5"])


def test_what_stands_after_a_question_mark_is_ignored() -> None:
    assert len(everywhere().check("no tool uses", f"{PULL}?notification=No_tool")["spots"]) == 8


@pytest.mark.parametrize("item", [1, 112, 120])
@pytest.mark.parametrize("ending", ONE_POST)
def test_a_post_of_another_item_than_the_links_is_an_error(ending: str, item: int) -> None:
    github = GitHub(
        comments=(post(1, "No tool.", of=item),), reviews=(review(3, "No tool.", of=item),), review_comments=(review_comment(5, "No tool.", of=item),)
    )
    assert github.state("No tool", f"{PULL}#{ending}") == "error"


@pytest.mark.parametrize("path", ["commit/{}", "pull/12/commits/{}", "pull/12/changes/{}", "commit/{}?diff=split"])
@pytest.mark.parametrize("length", [7, 40])
def test_a_link_to_a_commit_searches_its_message(path: str, length: int) -> None:
    github = GitHub("No tool", commits=(commit("Say: caf\u00e9\n\nNo tool\nuses it."),))
    source = f"{REPO}/{path.format(HASH[:length])}"
    (spot,) = github.check("caf\u00e9 no tool uses", source)["spots"]
    assert (spot["part"], spot["link"], spot["author"]) == ("commit message", f"{REPO}/commit/{HASH}", "ned")
    assert (datetime.fromisoformat(spot["time"]).hour, spot["before"].split(), spot["after"].split()) == (9, ["Say:"], ["it."])
    assert github.state("Every tool", source) == "not_found"


def test_a_commit_in_several_pages_has_one_message() -> None:
    page = commit("No tool\nuses it.")
    github = GitHub()
    github.failures[f"commits/{HASH}"] = (0, json.dumps([{**page, "files": [{"filename": name}]} for name in ("a.py", "b.py", "c.py")]).encode(), b"")
    source = f"{REPO}/commit/{HASH}"
    output = github.check("No tool uses", source)
    assert (len(output["spots"]), output["more_spots"], output["warnings"]) == (1, 0, [])
    assert github.state("uses it. No tool", source) == "not_found"  # the end of one page and the start of the next


def test_a_commit_without_an_account_has_the_name_in_it() -> None:
    (spot,) = GitHub(commits=(commit("No tool.", None),)).check("No tool", f"{REPO}/commit/{HASH}")["spots"]
    assert spot["author"] == "Ned L"


OTHER_LINKS = [
    f"{PULL}/files",
    f"{PULL}/changes",
    f"{PULL}/commits",
    f"{PULL}/checks",
    f"{PULL}#diff-1",
    f"{PULL}/files#diff-1",
    f"{PULL}#issuecomment-",
    f"{PULL}#issuecomment-1x",
    f"{PULL}x",
    f"{REPO}/pull/",
    f"{REPO}/issues",
    f"{REPO}/commit/{HASH[:6]}",
    f"{REPO}/commit/{HASH}0",
    f"{REPO}/pull/12/commits/{HASH[:6]}",
    f"{REPO}/commit/{HASH}#diff-1",
    f"{REPO}/blob/main/README.md",
    REPO,
]


@pytest.mark.parametrize("source", OTHER_LINKS)
def test_a_link_with_another_ending_is_an_error(source: str) -> None:
    github = everywhere("No tool.")
    github.commits = (commit("No tool."), commit("No tool.", sha=HASH + "0"))
    assert github.state("No tool", source) == "error"


# What can't be read


@pytest.mark.parametrize("failure", FAILURES.values(), ids=FAILURES.keys())
@pytest.mark.parametrize(
    "ending, path",
    [
        ("pull/12", "issues/12"),
        ("pull/12#issuecomment-1", "issues/comments/1"),
        ("pull/12#pullrequestreview-3", "pulls/12/reviews/3"),
        ("pull/12#discussion_r5", "pulls/comments/5"),
        (f"commit/{HASH}", f"commits/{HASH}"),
    ],
)
def test_a_source_that_gh_cannot_read_is_an_error(ending: str, path: str, failure: Any) -> None:
    github = GitHub()
    github.failures[path] = (0, None, b"")
    assert github.state("No tool", f"{REPO}/{ending}") == "found"
    github.failures[path] = failure
    output = github.check("No tool", f"{REPO}/{ending}")
    assert output["output_state"] == "error"
    if failure in EXITS:
        assert_says_what_to_check(output["reasons"])
    assert any(command[-1].endswith(path) for command, _ in github.calls)


def assert_says_what_to_check(messages: list[str]) -> None:
    words = " ".join(messages)
    assert "check the link" in words.lower() and "account" in words, words


PARTS = {"issues/12/comments": r"(?<!review )comments", "pulls/12/reviews": "reviews", "pulls/12/comments": "review comments"}


@pytest.mark.parametrize("name_of_failure", [name for name in FAILURES if name != "no program"])
@pytest.mark.parametrize("path, name", PARTS.items())
def test_a_part_that_cannot_be_read_is_named_and_never_gives_a_no(path: str, name: str, name_of_failure: str) -> None:
    github = GitHub("Every tool", comments=(post(1, "Every tool."),), reviews=(review(3, "Every tool."),), review_comments=(review_comment(5, "Every tool."),))
    github.failures[path] = (0, None, b"")
    assert github.state("No tool") == "found"
    github.failures[path] = FAILURES[name_of_failure]
    assert github.state("No tool") == "error"
    output = github.check("Every tool")
    assert (output["output_state"], len(output["spots"])) == ("found", 3)
    assert re.search(name, " ".join(output["warnings"])) and "incomplete" in " ".join(output["warnings"])
    output = github.check("Nobody wrote this")
    assert output["output_state"] == "error" and re.search(name, " ".join(output["reasons"]))
    if FAILURES[name_of_failure] in EXITS:
        assert_says_what_to_check(output["reasons"])


@pytest.mark.parametrize("path", [*PARTS, "issues/12"])
def test_pages_of_another_shape_are_an_error_though_the_quote_is_found(path: str) -> None:
    github = GitHub("No tool")
    entry = {"title": "No tool", "html_url": PULL, "user": None, "created_at": at(1), "submitted_at": at(1)}  # no body
    github.failures[path] = (0, json.dumps([entry if path == "issues/12" else [entry]]).encode(), b"")
    assert github.state("No tool") == "error"


# The options and the command


@pytest.mark.parametrize("more", [{"commit": HASH}, {"commit": ""}, {"since": date(2026, 12, 1)}, {"only_user": True}], ids=str)
@pytest.mark.parametrize("source", [PULL, f"{PULL}#issuecomment-1", f"{REPO}/commit/{HASH}"])
def test_the_options_for_other_sources_are_an_error(source: str, more: Json) -> None:
    github = everywhere("No tool.")
    github.commits = (commit("No tool."),)
    assert github.state("No tool", source) == "found"
    assert github.state("No tool", source, **more) == "error"


def test_a_quote_of_marks_alone_is_an_error() -> None:
    assert everywhere().state("**") == "error"


@pytest.mark.parametrize("quote, code, state", [("No tool", 0, "found"), ("Every tool", 1, "not_found"), ("**", 2, "error")])
def test_the_command_prints_the_same_output_and_its_exit_code(capsys: pytest.CaptureFixture[str], quote: str, code: int, state: str) -> None:
    github = everywhere()
    assert run_citation_check_cli([PULL, "--quote", quote], nn_gdocs=["no-nn-gdocs"], run=github.run) == code
    printed = capsys.readouterr()
    output = json.loads(printed.out)
    assert output["output_state"] == state and output == github.check(quote)
    assert "Traceback" not in printed.err and (state != "error" or printed.err.strip())
