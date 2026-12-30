"""Tests of citation_check against sections 8 and 12 of docs_system__contract.

git runs for real on a test repo. nn-gdocs is a fake that shows a doc and its suggestions as section 8 says.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from nn.pinfo.docs_system.citation_check.citation_check import check_citation, run_citation_check_cli
from nn.pinfo.docs_system.citation_check.quote_match import find_quote

NN_GDOCS = ["fake-nn-gdocs", "--account", "claude"]
DOC_ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-AbCdE"
DOC = f"https://docs.google.com/document/d/{DOC_ID}/edit"
FIELDS = {"output_state", "source", "quote", "spots", "more_spots", "reasons", "warnings"}
EXITS = {"found": 0, "not_found": 1, "error": 2}
NO_COPIES = Path("/no/such/folder")  # of deleted threads: without it, a test would search this machine's real ones


# What counts as the same words (12.2)

SAME_IN_PROSE = {  # quote, source, and the words found
    "one space for a line break and spaces": ("tool uses a code", "No tool\nuses  \t a\n  code above", "tool\nuses  \t a\n  code"),
    "a line break for one space": ("tool\n\n uses", "No tool uses it", "tool uses"),
    "a Windows line break": ("tool uses", "No tool\r\nuses it", "tool\r\nuses"),
    "a space that keeps words on one line": ("tool uses", "No tool\u00a0uses it", "tool\u00a0uses"),
    "capitals": ("no TOOL", "No tool uses", "No tool"),
    "straight quotation marks for curly ones": ('says "why" and don\'t', "it says \u201cwhy\u201d and don\u2019t stop", "says \u201cwhy\u201d and don\u2019t"),
    "curly quotation marks for straight ones": ("says \u201cwhy\u201d and don\u2019t", 'it says "why" and don\'t stop', 'says "why" and don\'t'),
    "marks in the source": ("a code above 2", "uses a **code** `above` 2 now", "a **code** `above` 2"),
    "marks in the quote": ("a **code** `above` 2", "uses a code above 2 now", "a code above 2"),
    "a backslash in the source": ("a new_page is", "so a new\\_page is one", "a new\\_page is"),
    "marks inside a word": ("the root cause", "the ro**ot** cause", "the ro**ot** cause"),
    "a link in the source": ("the exit codes first", "Read the [exit codes](https://a.example/codes) first", "the [exit codes](https://a.example/codes) first"),
    "a link in the quote": ("the [exit codes](https://a.example) first", "Read the exit codes first", "the exit codes first"),
    "links to two addresses": ("the [codes](https://a.example) first", "the [codes](https://b.example) first", "the [codes](https://b.example) first"),
    "a short link in the source": ("see root_cause first", "see [[root_cause]] first", "see [[root_cause]] first"),
    "a short link in the quote": ("see [[root_cause]] first", "see root_cause first", "see root_cause first"),
    "both kinds of link": ("see [[NN Glossary]] first", "see [NN Glossary](https://a.example) first", "see [NN Glossary](https://a.example) first"),
    "bold words in a link": ("the exit codes first", "the [**exit** codes](https://a.example) first", "the [**exit** codes](https://a.example) first"),
    "a table's bar": ("Tool | Limit", "| Tool | Limit |", "Tool | Limit"),
    "the end of a sentence": ("is 5", "The limit is 5.", "is 5"),
    "before 's": ("the system", "That is the system's rule", "the system"),
    "before a curly 's": ("the system", "That is the system\u2019s rule", "the system"),
    "a whole number": ("5,000 tokens", "at most 5,000 tokens", "5,000 tokens"),
    "a word with n't": ("you can't", "Here you can't stop", "you can't"),
    "in brackets": ("root cause", "Find it (root cause).", "root cause"),
    "after letters that are longer in small letters": ("No tool", "\u0130\u0130\u0130 and No tool uses", "No tool"),
    "the whole source": ("No tool uses it.", "No tool uses it.", "No tool uses it."),
}


@pytest.mark.parametrize("quote, source, words", SAME_IN_PROSE.values(), ids=SAME_IN_PROSE.keys())
def test_these_are_the_same_words_in_prose(quote: str, source: str, words: str) -> None:
    assert [source[start:end] for start, end in find_quote(quote, source, is_prose=True)] == [words]


@pytest.mark.parametrize(
    "quote, source",
    [
        ("exit codes", "the [exit codes](https://a.example) first"),
        ("exit", "the [exit codes](https://a.example) first"),
        ("codes first", "the [exit codes](https://a.example) first"),
        ("root_cause", "see [[root_cause]] first"),
        ("exit codes", "the **exit codes** first"),
    ],
)
def test_words_beside_the_edge_of_a_link_or_a_mark_are_found(quote: str, source: str) -> None:
    ((start, end),) = find_quote(quote, source, is_prose=True)
    assert 0 <= start < end <= len(source) and quote.split()[-1] in source[start:end]


NOT_THE_SAME = {  # in prose and in any other file
    "other words": ("Every tool", "No tool uses it"),
    "another order": ("uses tool", "No tool uses it"),
    "a word between": ("No uses", "No tool uses it"),
    "a comma left out": ("first second", "first, second"),
    "a comma added": ("first, second", "first second"),
    "another end of a sentence": ("Is it done?", "Is it done."),
    "no space between": ("root cause", "a rootcause here"),
    "a space between": ("rootcause", "a root cause here"),
    "the start of a word": ("cod", "a code here"),
    "the end of a word": ("ode", "a code here"),
    "the start of a name": ("root", "see [[root_cause]] here"),
    "the end of a name": ("cause", "see root_cause here"),
    "the start of a longer number": ("5", "at most 50 of them"),
    "the end of a longer number": ("5", "at most 15 of them"),
    "the start of a decimal number": ("5", "it costs 5.50 today"),
    "the end of a decimal number": ("50", "it costs 5.50 today"),
    "the start of a decimal number with its dot": ("costs 5.", "it costs 5.50 today"),
    "the end of a decimal number with its dot": (".50", "it costs 5.50 today"),
    "the end of a decimal number with its dot and a word": (".8 minutes", "it took 1.8 minutes"),
    "a word cut before an accented letter": ("caf", "the caf\u00e9 here"),
    "a longer quote than the source": ("No tool uses it", "No tool"),
    "an empty source": ("No tool", ""),
}
NOT_THE_SAME_IN_PROSE = {
    "the start of a number with a comma": ("5", "at most 5,000 tokens"),
    "the end of a number with a comma": ("000", "at most 5,000 tokens"),
    "the end of a number with its comma": (",000", "at most 5,000 tokens"),
    "the middle of a number with commas": ("000", "at most 5,000,000 tokens"),
    "the opposite": ("you can", "Here you can't stop"),
    "the opposite, curly": ("you can", "Here you can\u2019t stop"),
    "a word cut at a mark": ("root", "see `root`_cause here"),
    "an address": ("a.example", "the [exit codes](https://a.example/codes) first"),
    "an address with the words after it": ("codes) first", "the [exit codes](https://a.example/codes) first"),
}


@pytest.mark.parametrize("is_prose", [True, False])
@pytest.mark.parametrize("quote, source", NOT_THE_SAME.values(), ids=NOT_THE_SAME.keys())
def test_these_are_not_the_same_words(quote: str, source: str, is_prose: bool) -> None:
    assert list(find_quote(quote, source, is_prose=is_prose)) == []


@pytest.mark.parametrize("quote, source", NOT_THE_SAME_IN_PROSE.values(), ids=NOT_THE_SAME_IN_PROSE.keys())
def test_these_are_not_the_same_words_in_prose(quote: str, source: str) -> None:
    assert list(find_quote(quote, source, is_prose=True)) == []


@pytest.mark.parametrize(
    "quote, source",
    [
        ("max_rounds", "MAX_ROUNDS = 3"),
        ("'a'", '"a"'),
        ("'a'", "\u2018a\u2019"),
        ("a * b", "a b"),
        ("a b", "a * b"),
        ("`a`", "a"),
        ("a\\_b", "a_b"),
        ("a_b", "a\\_b"),
        ("the codes here", "the [codes](https://a.example) here"),
        ("see page here", "see [[page]] here"),
    ],
)
def test_capitals_marks_and_links_count_outside_prose(quote: str, source: str) -> None:
    assert list(find_quote(quote, source, is_prose=False)) == []


@pytest.mark.parametrize(
    "quote, source", [("a * b", "x = a * b;"), ("a * b", "x = a  *\n b;"), ("[page](x)", "see [page](x) here"), ("5", "f(5,000)"), (",000", "f(5,000)")]
)
def test_words_with_their_marks_are_found_outside_prose(quote: str, source: str) -> None:
    ((start, end),) = find_quote(quote, source, is_prose=False)
    assert source[start:end].split() == quote.split()


@pytest.mark.parametrize("is_prose", [True, False])
@pytest.mark.parametrize(
    "quote, source",
    [
        ("urlsafe_b64encode", "x = base64.urlsafe_b64encode(y)"),
        ("is 5.", "The limit is 5. No more"),
        ("is 5.", "The limit is 5."),
        (".5", "a limit of .5 here"),
    ],
)
def test_a_dot_beside_a_digit_only_joins_numbers(quote: str, source: str, is_prose: bool) -> None:
    assert [source[start:end] for start, end in find_quote(quote, source, is_prose=is_prose)] == [quote]


@pytest.mark.parametrize("is_prose", [True, False])
def test_every_place_is_found_in_order(is_prose: bool) -> None:
    source = "ab cd, abc, ab cd\nab  cd"
    assert [tuple(place) for place in find_quote("ab cd", source, is_prose=is_prose)] == [(0, 5), (12, 17), (18, 24)]


# The fake nn-gdocs


def run_of(text: str, **more: Any) -> dict[str, Any]:
    return {"text": text, **more}


def ins(text: str, *ids: str, **more: Any) -> dict[str, Any]:
    return run_of(text, ins=list(ids or ["suggest.ins"]), **more)


def dele(text: str, *ids: str) -> dict[str, Any]:
    return run_of(text, dele=list(ids or ["suggest.del"]))


def code(text: str) -> dict[str, Any]:
    return run_of(text, code=True)


class Tab:
    """One tab of a doc: its text with markers, its suggestions and its code blocks, all as section 8 describes them."""

    def __init__(self, *runs: str | dict[str, Any]) -> None:
        self.text, self.suggestions, self.code_blocks, position = "", [], [], 1
        for run in (run_of(part) if isinstance(part, str) else part for part in runs):
            words, before = run["text"], len(self.text)
            body, end = (words[:-1], "\n") if words.endswith("\n") else (words, "")
            shown = f"[{body}]({run['link']})" if "link" in run else body
            for name, kind in (("ins", "insertion"), ("dele", "deletion"), ("style", "style")):
                if name in run:
                    self.suggestions.append({"ids": run[name], "type": kind, "text": words, "start": position})
            marker = next(
                (marker for name, marker in (("dele", "-SUGGESTED_DEL"), ("ins", "+SUGGESTED_INS"), ("style", "+SUGGESTED_LINK")) if name in run), None
            )
            inside = body if "dele" in run else shown
            if run.get("cell"):
                inside = inside.replace("|", "\\|")
            self.text += (f"[{marker}:{inside}]" if marker and body else inside) + end
            if "code" in run:
                self.code_blocks.append([before, len(self.text)])
            position += len(words)


def post(user: str, content: str | None, time: str = "2026-12-20T10:00:00Z", **more: Any) -> dict[str, Any]:
    words = {} if content is None else {"content": content}
    return {"author": {"displayName": user, "user": f"users/{len(user)}"}, **words, "createTime": time, "updateTime": time, **more}


def comment(thread_id: str, head: dict[str, Any], *replies: dict[str, Any], status: str = "OPEN", on: str = "some words") -> dict[str, Any]:
    return {"commentId": thread_id, "status": status, "plainTextQuote": on, "text_gone": False, "headPost": head, "replies": list(replies)}


def suggestion_thread(thread_id: str, summary: str, *replies: dict[str, Any], status: str = "OPEN") -> dict[str, Any]:
    return {"suggestionId": thread_id, "status": status, "summaryText": summary, "headPost": post("Ned", None), "replies": list(replies)}


class Doc:
    """A Google Doc. run stands in for subprocess.run: it answers nn-gdocs itself and lets git through."""

    def __init__(self, *tabs: Tab, comments: tuple[dict[str, Any], ...] = (), suggestion_threads: tuple[dict[str, Any], ...] = ()) -> None:
        self.tabs = {f"t.{number}": tab for number, tab in enumerate(tabs)}
        self.comments, self.suggestion_threads = list(comments), list(suggestion_threads)
        self.failures: dict[str, Any] = {}  # by tab: an exception to raise, or an exit code, stdout and stderr
        self.calls: list[list[str]] = []
        self.program = NN_GDOCS

    def run(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[Any]:
        self.calls.append(list(command))
        if command[0] == "git":
            assert not options.get("text")
            return subprocess.run(command, check=False, **options)
        assert command[: len(self.program) + 1] == [*self.program, "read"], command
        assert options["text"] is True and options["timeout"] == 120
        rest = command[len(self.program) + 1 :]
        tab_id = "t.0"
        if "--tab" in rest:
            place = rest.index("--tab")
            tab_id = rest[place + 1]
            del rest[place : place + 2]
        assert "--include-closed" in rest
        rest.remove("--include-closed")
        place = rest.index("--pending_suggestions")
        assert rest[place + 1] == "mark", command
        del rest[place : place + 2]
        assert len(rest) == 1 and DOC_ID in rest[0], command
        if tab_id in self.failures:
            failure = self.failures[tab_id]
            if isinstance(failure, BaseException):
                raise failure
            return subprocess.CompletedProcess(command, *failure)
        tab = self.tabs[tab_id]
        output = {
            "output_state": "ok",
            "title": "A page",
            "text": tab.text,
            "header_before_first_hr": "",
            "links": [],
            "suggestions": tab.suggestions,
            "tab_id": tab_id,
            "tabs": [{"tab_id": name, "title": f"Title {name[2:]}"} for name in self.tabs],
            "code_blocks": tab.code_blocks,
            "comments": self.comments,
            "suggestion_threads": self.suggestion_threads,
            "threads_awaiting_agent": [],
        }
        return subprocess.CompletedProcess(command, 0, json.dumps(output), "")

    def check(self, quote: str, source: str = DOC, **more: Any) -> dict[str, Any]:
        output = check_citation(source, quote, nn_gdocs=NN_GDOCS, run=self.run, **{"deleted_threads_dir": NO_COPIES, **more})
        assert output.keys() >= FIELDS and output["output_state"] in EXITS
        assert output["output_state"] != "error" or (output["reasons"] and not output["spots"])
        assert (output["output_state"] == "found") == bool(output["spots"])
        return output


def check_file(path: Path | str, quote: str, **more: Any) -> dict[str, Any]:
    doc = Doc()
    output = doc.check(quote, str(path), **more)
    assert more or doc.calls == []  # a file on disk needs no other program
    return output


def write(path: Path, text: str) -> Path:
    path.write_bytes(text.encode())
    return path


# A file on disk


def test_a_spot_in_a_page_has_its_words_path_line_and_heading(tmp_path: Path) -> None:
    text = "Start\n\n# One\n\nNo tool.\n\n## 2. The `read` **command**\n\nHere no\ntool uses **it**.\n#not_a_heading\nNo tool again.\n"
    page = write(tmp_path / "page.md", text)
    output = check_file(page, "no tool")
    assert (output["output_state"], output["source"], output["quote"], output["more_spots"]) == ("found", str(page), "no tool", 0)
    assert [spot["words"] for spot in output["spots"]] == ["No tool", "no\ntool", "No tool"]
    assert [spot["line"] for spot in output["spots"]] == [5, 9, 12]
    assert [spot["heading"] for spot in output["spots"]] == ["One", "2. The read command", "2. The read command"]
    assert all(Path(spot["path"]).name == "page.md" for spot in output["spots"])
    second = output["spots"][1]
    assert second["before"].endswith("Here ") or second["before"].endswith("Here")
    assert second["after"].split()[:2] == ["uses", "**it**."] and "\n" in second["after"].strip()
    assert check_file(page, "Start")["spots"][0]["heading"] is None
    assert check_file(page, "2. the read command")["spots"][0]["heading"] == "2. The read command"


@pytest.mark.parametrize(
    "text, words, before, after",
    [
        ("so **No tool** then", "No tool", "so **", "** then"),
        ("so [No tool](x) then", "No tool", "so [", "](x) then"),
        ("so No **tool** then", "No **tool", "so ", "** then"),
    ],
)
def test_marks_and_brackets_outside_the_quoted_words_are_beside_them(tmp_path: Path, text: str, words: str, before: str, after: str) -> None:
    (spot,) = check_file(write(tmp_path / "page.md", text), "No tool")["spots"]
    assert (spot["words"], spot["before"], spot["after"]) == (words, before, after)


def test_a_heading_has_no_link_addresses(tmp_path: Path) -> None:
    text = "## See [the page](https://a.example/x)\nNo tool.\n"
    for output in (check_file(write(tmp_path / "page.md", text), "No tool"), Doc(Tab(text)).check("No tool")):
        assert output["spots"][0]["heading"] == "See the page"


@pytest.mark.parametrize("commit", [False, True])
def test_a_file_is_searched_where_nn_gdocs_is_not_installed(repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path, commit: bool) -> None:
    git_program = shutil.which("git")
    assert git_program
    (tmp_path / "programs").mkdir()
    (tmp_path / "programs/git").symlink_to(git_program)
    monkeypatch.setenv("PATH", str(tmp_path / "programs"))  # the home folder is empty too, so there is no nn-gdocs anywhere
    page = repo[0] / "docs/page.md"
    quote, more = ("No tool then", {"commit": repo[1]}) if commit else ("Every tool now", {})
    assert check_citation(str(page), quote, **more)["output_state"] == "found"
    assert check_citation(str(page), "Nobody wrote this", **more)["output_state"] == "not_found"


@pytest.mark.parametrize("fence", ["```", "~~~", "```python"])
def test_a_line_in_a_code_block_is_no_heading(tmp_path: Path, fence: str) -> None:
    page = write(tmp_path / "page.md", f"# Real\n\n{fence}\n# a remark\nrun it\n{fence[:3]}\n\nThe end.\n")
    assert [check_file(page, quote)["spots"][0]["heading"] for quote in ("run it", "The end.")] == ["Real", "Real"]


def test_a_spot_in_another_file_has_no_heading(tmp_path: Path) -> None:
    script = write(tmp_path / "script.py", "# Set it\nMAX_ROUNDS = 3\n")
    (spot,) = check_file(script, "MAX_ROUNDS = 3")["spots"]
    assert (spot["words"], spot["line"]) == ("MAX_ROUNDS = 3", 2) and "heading" not in spot
    assert check_file(script, "max_rounds = 3")["output_state"] == "not_found"


@pytest.mark.parametrize("end", ["\r\n", "\n"])
def test_lines_are_counted_as_an_editor_does(tmp_path: Path, end: str) -> None:
    page = write(tmp_path / "page.md", end.join(["one\u2028still one", "two\x0cstill two", "No tool"]))
    assert check_file(page, "No tool")["spots"][0]["line"] == 3


def test_a_spot_has_a_hundred_words_on_each_side(tmp_path: Path) -> None:
    left, right = [f"l{number}" for number in range(150)], [f"r{number}" for number in range(150)]
    page = write(tmp_path / "page.md", f"{' '.join(left)}\n(No tool).\n{' '.join(right)}\n")
    (spot,) = check_file(page, "No tool")["spots"]
    assert spot["before"].split() == [*left[-100:], "("]
    assert spot["after"].split() == [").", *right[:100]]
    assert "\n" in spot["before"] and "\n" in spot["after"]
    first, last = check_file(page, "l0")["spots"][0], check_file(page, "r149")["spots"][0]
    assert (first["before"].strip(), last["after"].strip()) == ("", "")
    assert (first["after"].split(), last["before"].split()) == (left[1:101], right[49:149])


@pytest.mark.parametrize("number, more", [(10, 0), (11, 1), (25, 15)])
def test_the_first_ten_spots_are_listed_and_the_others_counted(tmp_path: Path, number: int, more: int) -> None:
    output = check_file(write(tmp_path / "page.md", "No tool.\n" * number), "No tool")
    assert ([spot["line"] for spot in output["spots"]], output["more_spots"]) == (list(range(1, 11)), more)


def test_a_quote_that_is_not_in_the_file_is_not_found(tmp_path: Path) -> None:
    for text in ("Every tool.\n", ""):
        output = check_file(write(tmp_path / "page.md", text), "No tool")
        assert (output["output_state"], output["more_spots"], output["warnings"]) == ("not_found", 0, [])


@pytest.mark.parametrize("quote", ["", " \n\t", "**", "`\\` *"])
def test_a_quote_with_nothing_to_compare_is_an_error_in_prose(tmp_path: Path, quote: str) -> None:
    assert check_file(write(tmp_path / "page.md", "A ** and ` here\n"), quote)["output_state"] == "error"
    assert Doc(Tab("A ** and ` here\n")).check(quote)["output_state"] == "error"


def test_a_quote_of_marks_alone_can_be_found_in_code(tmp_path: Path) -> None:
    script = write(tmp_path / "script.py", "x = 2 ** 3\n")
    assert [check_file(script, quote)["output_state"] for quote in ("**", " \n")] == ["found", "error"]


def test_a_file_that_cannot_be_read_as_text_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "folder.md").mkdir()
    (tmp_path / "bytes.md").write_bytes(b"No tool \xff\xfe\n")
    for name in ("folder.md", "bytes.md", "missing.md"):
        assert check_file(tmp_path / name, "No tool")["output_state"] == "error"


@pytest.mark.parametrize(
    "source", ["https://example.com/page.md", "https://github.com/nedsnodes/NN/blob/main/README.md", f"https://docs.google.com/spreadsheets/d/{DOC_ID}/edit"]
)
def test_another_kind_of_link_is_an_error(source: str) -> None:
    assert check_file(source, "No tool")["output_state"] == "error"


# --commit


@pytest.fixture(scope="session")
def built_repo(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, str]:
    """A repo in which the files of its first commit are changed, moved or deleted, and that commit."""
    repo = tmp_path_factory.mktemp("built") / "repo"
    (repo / "docs/old").mkdir(parents=True)
    write(repo / "docs/page.md", "# Rules\n\nNo **tool** then.\n")
    write(repo / "docs/old/gone.md", "No tool gone.\n")
    write(repo / "docs/listed_name.md", "x\n")
    (repo / "docs/bytes.md").write_bytes(b"No tool \xff\n")
    git(repo, "init", "-q", "--template=", "-b", "main")
    git(repo, "add", "-A")
    commit = ["-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-qm", "x"]
    git(repo, *commit)
    first = git(repo, "rev-parse", "HEAD")
    write(repo / "docs/page.md", "Every tool now.\n")
    write(repo / "docs/bytes.md", "x\n")
    shutil.rmtree(repo / "docs/old")
    write(repo / "docs/new.md", "No tool new.\n")
    git(repo, "add", "-A")
    git(repo, *commit)
    return repo, first


@pytest.fixture
def repo(built_repo: tuple[Path, str], tmp_path: Path) -> tuple[Path, str]:
    shutil.copytree(built_repo[0], tmp_path / "repo")
    return tmp_path / "repo", built_repo[1]


def git(repo: Path, *arguments: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *arguments], check=True, capture_output=True, text=True).stdout.strip()


@pytest.mark.parametrize("path, words, heading", [("docs/page.md", "No **tool** then", "Rules"), ("docs/old/gone.md", "No tool gone", None)])
@pytest.mark.parametrize("start", ["the repo", "a folder in it", "elsewhere"])
def test_a_file_is_searched_as_it_was_at_the_commit(
    repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path, path: str, words: str, heading: str | None, start: str
) -> None:
    folder, commit = repo
    here, source = {"the repo": (folder, path), "a folder in it": (folder / "docs", path[5:]), "elsewhere": (tmp_path, str(folder / path))}[start]
    monkeypatch.chdir(here)
    for name in (commit, commit[:10]):
        (spot,) = check_file(source, words.replace("*", ""), commit=name)["spots"]
        assert (spot["words"], spot["heading"]) == (words, heading)
    assert check_file(source, "Every tool", commit=commit)["output_state"] == "not_found"


def test_what_git_does_not_have_at_the_commit_is_an_error(repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    folder, commit = repo
    monkeypatch.chdir(folder)
    for source in ("docs/new.md", "docs/missing.md", "docs/bytes.md"):
        assert check_file(source, "No tool", commit=commit)["output_state"] == "error", source
    assert check_file("docs", "listed_name.md", commit=commit)["output_state"] == "error"  # not a list of the folder's files
    assert check_file("docs/page.md", "Every tool", commit="0" * 40)["output_state"] == "error"
    outside = write(tmp_path / "outside.md", "No tool.\n")
    assert check_file(outside, "No tool", commit=commit)["output_state"] == "error"


def test_an_empty_commit_is_an_error_though_the_file_on_disk_has_the_quote(repo: tuple[Path, str], capsys: pytest.CaptureFixture[str]) -> None:
    page = repo[0] / "docs/page.md"
    assert check_file(page, "Every tool now", commit="")["output_state"] == "error"
    assert command(capsys, Doc(), str(page), "--quote", "Every tool now", "--commit", "")[0] == 2


def test_a_commit_that_looks_like_an_option_writes_nothing(repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch) -> None:
    folder, _ = repo
    monkeypatch.chdir(folder)
    before = sorted(folder.rglob("*"))
    assert check_file("docs/page.md", "No tool", commit="--output=leak")["output_state"] == "error"
    assert sorted(folder.rglob("*")) == before and git(folder, "status", "--porcelain") == ""


@pytest.mark.parametrize("failure", [FileNotFoundError("git"), subprocess.TimeoutExpired("git", 120)], ids=["missing", "slow"])
def test_a_git_that_fails_is_an_error(repo: tuple[Path, str], failure: Exception) -> None:
    def run(command: list[str], **options: Any) -> subprocess.CompletedProcess[Any]:
        raise failure

    output = check_citation(str(repo[0] / "docs/page.md"), "Every tool", commit=repo[1], nn_gdocs=NN_GDOCS, run=run)
    assert output["output_state"] == "error" and output["reasons"]


def test_a_commit_with_a_google_doc_is_an_error() -> None:
    assert Doc(Tab("No tool.\n")).check("No tool", commit="abc1234")["output_state"] == "error"


# A Google Doc


def test_a_spot_in_a_doc_has_a_link_and_a_heading() -> None:
    doc = Doc(Tab("Start here.\n# Real\n", code("# a remark\nrun it\n"), "No tool uses [[root_cause]] or [this](https://a.example) one.\n"))
    output = doc.check("no tool uses root_cause or this one", f"{DOC}?tab=t.0#heading=h.abc")
    (spot,) = output["spots"]
    assert (output["output_state"], spot["heading"], DOC_ID in spot["link"]) == ("found", "Real", True)
    assert spot["words"] == "No tool uses [[root_cause]] or [this](https://a.example) one" and "tab" not in spot and "path" not in spot
    assert spot["after"].strip() == "." and "run it\n" in spot["before"]
    assert doc.check("run it")["spots"][0]["heading"] == "Real"
    assert doc.check("Start here")["spots"][0]["heading"] is None
    assert not spot.get("pending_suggestions")


@pytest.mark.parametrize("variable, account", [(None, "claude"), ("agy", "agy"), ("", "")])
def test_nn_gdocs_is_called_with_the_account_in_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variable: str | None, account: str) -> None:
    program = write(tmp_path / "nn-gdocs", "#!/bin/sh\nexit 9\n")
    program.chmod(0o755)
    monkeypatch.setenv("NN_GDOCS_BIN", str(program))
    if variable is not None:
        monkeypatch.setenv("NN_GDOCS_ACCOUNT", variable)
    else:
        monkeypatch.delenv("NN_GDOCS_ACCOUNT", raising=False)
    doc = Doc(Tab("No tool.\n"), Tab("x\n"))
    doc.program = [str(program), "--account", account]
    assert check_citation(DOC, "No tool", run=doc.run, deleted_threads_dir=NO_COPIES)["output_state"] == "found"
    assert len(doc.calls) == 2


def test_every_tab_is_searched_and_named() -> None:
    first, second = Tab("# One\nNo tool here. The last\n"), Tab("words are here. No tool there.\n")
    output = Doc(first, second).check("No tool")
    assert [spot["tab"] for spot in output["spots"]] == ["Title 0", "Title 1"]
    assert [spot["heading"] for spot in output["spots"]] == ["One", None]
    assert "t.1" in output["spots"][1]["link"] and "t.1" not in output["spots"][0]["link"]
    assert all("One" not in spot["before"] for spot in output["spots"][1:])
    assert Doc(first, second).check("The last words are")["output_state"] == "not_found"


def test_a_link_as_google_workspace_writes_it_is_a_link_to_a_doc() -> None:
    link = f"https://docs.google.com/a/example.com/document/d/{DOC_ID}/edit"
    assert Doc(Tab("No tool.\n")).check("No tool", link)["output_state"] == "found"


THREADS = {
    "a comment": (
        {"comments": (comment("C1", post("Ned", "Say: No **tool** uses it.", "2026-12-20T09:00:00Z"), post("nn-claude", "Done.")),)},
        "C1",
        "some words",
    ),
    "a reply": ({"comments": (comment("C2", post("Agy", "Why?"), post("Ned", "Say: No **tool** uses it.", "2026-12-20T09:00:00Z")),)}, "C2", "some words"),
    "a reply to a resolved comment": (
        {"comments": (comment("C3", post("Agy", "Why?"), post("Ned", "Say: No **tool** uses it.", "2026-12-20T09:00:00Z"), status="RESOLVED"),)},
        "C3",
        "some words",
    ),
    "a reply to a suggestion": (
        {
            "suggestion_threads": (
                suggestion_thread("suggest.1", "Add: more", post("Ned", "Say: No **tool** uses it.", "2026-12-20T09:00:00Z"), status="REJECTED"),
            )
        },
        "suggest.1",
        "Add: more",
    ),
}


@pytest.mark.parametrize("threads, thread_id, on", THREADS.values(), ids=THREADS.keys())
@pytest.mark.parametrize("tabs", [1, 2])
def test_a_spot_in_a_thread_says_who_wrote_it_when_and_where(threads: dict[str, Any], thread_id: str, on: str, tabs: int) -> None:
    (spot,) = Doc(*[Tab("Other words.\n")] * tabs, **threads).check("no tool uses")["spots"]
    assert (spot["words"], spot["comment_id"], spot["author"], spot["attached_to"]) == ("No **tool** uses", thread_id, "Ned", on)
    assert spot["time"].startswith("2026-12-20T09:00:00") and DOC_ID in spot["link"]
    assert (spot["before"].split(), spot["after"].split()) == (["Say:"], ["it."])


def test_the_words_a_thread_is_attached_to_are_not_html_escaped() -> None:
    escaped, plain = "the user&#39;s &quot;rule&quot; &lt;a&gt; &amp;amp;", 'the user\'s "rule" <a> &amp;'
    threads = (comment("C1", post("Ned", "No tool."), on=escaped),)
    doc = Doc(Tab("x\n"), comments=threads, suggestion_threads=(suggestion_thread("suggest.1", f"Add: {escaped}", post("Ned", "No tool.")),))
    assert {spot["comment_id"]: spot["attached_to"] for spot in doc.check("No tool")["spots"]} == {"C1": plain, "suggest.1": f"Add: {plain}"}


def test_spots_in_threads_come_after_those_in_the_text_and_count_towards_the_ten() -> None:
    doc = Doc(Tab("No tool.\n" * 6), Tab("No tool.\n" * 3), comments=tuple(comment(f"C{n}", post("Ned", "No tool.")) for n in range(3)))
    output = doc.check("No tool")
    assert [spot.get("comment_id") for spot in output["spots"]] == [None] * 9 + ["C0"]
    assert output["more_spots"] == 2


def test_words_that_only_a_thread_is_attached_to_or_that_run_over_two_posts_are_not_found() -> None:
    threads = (comment("C1", post("Ned", "It ends here."), post("Agy", "And goes on."), on="No tool"),)
    doc = Doc(Tab("The last line\n"), comments=threads, suggestion_threads=(suggestion_thread("suggest.1", "Add: No tool"),))
    for quote in ("No tool", "here. And", "line It"):
        assert doc.check(quote)["output_state"] == "not_found", quote


def save_copy(folder: Path, day: int, *threads: dict[str, Any], doc_id: str = DOC_ID) -> str:
    """A copy as dead_thread_sweep saves it (10.2), on that day of December. Returns its path."""
    saved_at = datetime(2026, 12, day, 12, 50, tzinfo=UTC)
    entries = [
        {"kind": "comment" if "commentId" in thread else "suggestion", "id": thread.get("commentId") or thread["suggestionId"], "thread": thread}
        for thread in threads
    ]
    path = folder / doc_id / f"{saved_at:%Y-%m-%dT%H%M%S.%fZ}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    write(path, json.dumps({"doc_id": doc_id, "doc_title": "A page", "saved_at_utc": saved_at.isoformat(), "threads": entries}))
    return str(path)


def test_a_thread_that_is_no_longer_in_the_doc_is_searched_in_its_newest_copy(tmp_path: Path) -> None:
    # The newer copy is written first: the time in the name decides, not the file's own.
    new = save_copy(
        tmp_path,
        25,
        suggestion_thread("suggest.1", "Add: more", post("Ned", "Yes, merge it.", "2026-12-21T09:00:00Z"), status="REJECTED"),
        comment("TWICE", post("Ned", "Only the newer copy says this.")),
    )
    old = save_copy(
        tmp_path,
        24,
        comment("GONE", post("Agy", "May I?"), post("Ned", "Yes, **merge** it.", "2026-12-20T09:00:00Z"), status="RESOLVED", on="Ned&#39;s rule"),
        comment("KEPT", post("Ned", "Only the copy of a kept thread says this.")),
        comment("TWICE", post("Ned", "Only the older copy says this.")),
    )
    save_copy(tmp_path, 26, comment("C9", post("Ned", "This is about another doc.")), doc_id="1AnotherDoc")
    doc = Doc(Tab("Merge it.\n"), comments=(comment("KEPT", post("Agy", "Shall I merge it?")),))

    def check(quote: str) -> dict[str, Any]:
        return doc.check(quote, deleted_threads_dir=tmp_path)

    output = check("merge it")
    in_the_text, in_the_doc, *in_copies = output["spots"]
    assert (in_the_text.get("comment_id"), in_the_doc["comment_id"], output["warnings"]) == (None, "KEPT", [])
    assert "deleted_thread_copy" not in in_the_text.keys() | in_the_doc.keys()
    fields = ("comment_id", "author", "attached_to", "words", "deleted_thread_copy")
    assert sorted(tuple(spot[field] for field in fields) for spot in in_copies) == [
        ("GONE", "Ned", "Ned's rule", "merge** it", old),
        ("suggest.1", "Ned", "Add: more", "merge it", new),
    ]
    assert sorted(spot["time"][:13] for spot in in_copies) == ["2026-12-20T09", "2026-12-21T09"]
    assert all(DOC_ID in spot["link"] for spot in in_copies)
    assert [spot["deleted_thread_copy"] for spot in check("Only the newer copy says this")["spots"]] == [new]
    for quote in ("Only the older copy says this", "Only the copy of a kept thread says this", "This is about another doc"):
        assert check(quote)["output_state"] == "not_found", quote

    empty = tmp_path / "empty"
    empty.mkdir()
    for folder, named in ((NO_COPIES, True), (empty, False)):  # only without the folder were deleted threads not searched
        output = doc.check("Nobody wrote this", deleted_threads_dir=folder)
        assert (output["output_state"], "ned-box" in " ".join(output["reasons"])) == ("not_found", named)

    damaged = write(tmp_path / DOC_ID / "2026-12-23T125000.000000Z.json", '{"threads": [')
    output = check("Only the newer copy says this")
    assert output["output_state"] == "found" and damaged.name in " ".join(output["warnings"]) and "incomplete" in " ".join(output["warnings"])
    output = check("Nobody wrote this")
    assert output["output_state"] == "error" and damaged.name in " ".join(output["reasons"])


UNREADABLE = {
    "not found": (1, json.dumps({"output_state": "not_found", "reasons": ["no such doc"]}), ""),
    "an error": (2, "", "nn-gdocs: no login"),
    "nothing printed": (0, "", ""),
    "no JSON": (0, "No tool", ""),
    "a list": (0, "[]", ""),
    "no text": (0, "{}", ""),
    "too slow": subprocess.TimeoutExpired("nn-gdocs", 120),
    "no program": FileNotFoundError("nn-gdocs"),
}


@pytest.mark.parametrize("failure", UNREADABLE.values(), ids=UNREADABLE.keys())
def test_a_doc_that_cannot_be_read_is_an_error(failure: Any) -> None:
    doc = Doc(Tab("Every tool.\n"))
    doc.failures["t.0"] = failure
    assert doc.check("No tool")["output_state"] == "error"


@pytest.mark.parametrize("name", [name for name in UNREADABLE if name != "no program"])
def test_a_tab_that_cannot_be_read_is_named_and_never_gives_a_no(name: str) -> None:
    doc = Doc(Tab("Here no tool.\n"), Tab("x\n"), Tab("There a rule.\n"), comments=(comment("C1", post("Ned", "Some remark.")),))
    doc.failures["t.1"] = UNREADABLE[name]
    for quote in ("no tool", "a rule", "Some remark"):
        output = doc.check(quote)
        assert (output["output_state"], len(output["spots"])) == ("found", 1)
        warnings = " ".join(output["warnings"])
        assert ("Title 1" in warnings or "t.1" in warnings) and "incomplete" in warnings
    output = doc.check("Nobody wrote this")
    reasons = " ".join(output["reasons"])
    assert output["output_state"] == "error" and ("Title 1" in reasons or "t.1" in reasons)


# Pending suggestions (12.3)

I, D = "insertion", "deletion"
FOUND = {  # the doc, the quote, and what its pending_suggestions lists: type, text and ids
    "words that a suggestion deletes": ((["No ", dele("tool uses"), " it.\n"]), "No tool uses it", [(D, "tool uses", ["suggest.del"])]),
    "an insertion between the words": (["No tool ", ins("ever "), "uses it.\n"], "tool uses", [(I, "ever ", ["suggest.ins"])]),
    "an insertion before the first word": ([ins("Now "), "no tool uses it.\n"], "no tool", []),
    "an insertion after the last word": (["No tool", ins(" ever"), " uses it.\n"], "No tool", []),
    "a deletion beside the words": (["No tool ", dele("ever "), "uses it.\n"], "uses it", []),
    "an insertion elsewhere": (["No tool.\n", ins("More.\n"), "Every tool.\n"], "No tool", []),
    "replaced words": (
        ["at most ", dele("2", "suggest.r"), ins("3", "suggest.r"), " rounds\n"],
        "most 2 rounds",
        [(D, "2", ["suggest.r"]), (I, "3", ["suggest.r"])],
    ),
    "a replaced last word": (["at most ", dele("2"), ins("3"), " rounds\n"], "at most 2", [(D, "2", ["suggest.del"])]),
    "an insertion of two suggestions": (["No ", ins("more ", "s.1", "s.2"), "tool\n"], "No tool", [(I, "more ", ["s.1", "s.2"])]),
    "the end of a longer word": (["see root", ins("_cause"), " here\n"], "see root", []),
    "a changed address": (["No ", run_of("tool", link="https://a.example", style=["s.1"]), " uses it.\n"], "No tool uses", []),
    "brackets in an insertion": (["No ", ins("[one] (or]) "), "tool\n"], "No tool", [(I, "[one] (or]) ", ["suggest.ins"])]),
    "brackets in a deletion": (["No ", dele("[one] or] "), "tool\n"], "No [one] or] tool", [(D, "[one] or] ", ["suggest.del"])]),
    "a link in an insertion": (["No ", ins("this", link="https://a.example/x_(y)"), " tool\n"], "No tool", [(I, "this", ["suggest.ins"])]),
    "a bar in an insertion": (["| No ", ins("a|b ", cell=True), "tool | 2 |\n"], "No tool | 2", [(I, "a|b ", ["suggest.ins"])]),
    "a suggested new line": (["No tool\n", ins("Every rule.\n"), "uses it.\n"], "tool uses", [(I, "Every rule.", ["suggest.ins"])]),
    "words inserted and deleted again": (["No ", run_of("ever ", ins=["s.1"], dele=["s.2"]), "tool\n"], "No tool", None),
    "a marker in the doc's own words": (["Write [+SUGGESTED_INS:new words] here.\n"], "Write [+SUGGESTED_INS:new words] here", []),
    "a deletion's marker in the doc's own words": (["Write [-SUGGESTED_DEL:old words] here.\n", ins("More.\n")], "[-SUGGESTED_DEL:old words] here", []),
    "a marker in the doc's own words before a suggestion": (
        ["Write [+SUGGESTED_INS:...] here. No ", ins("more "), "tool.\n"],
        "[+SUGGESTED_INS:...] here. No tool",
        [(I, "more ", ["suggest.ins"])],
    ),
    "a numbered item that is only suggested": (["1. one\n2. ", ins("two"), "\n3. three\n"], "1. one 3. three", [(I, "two", ["suggest.ins"])]),
    "a numbered item that is only suggested, in several runs": (
        ["1. one\n2. ", ins("two ", "s.1"), ins("more", "s.2", link="https://a.example"), "\n3. three\n"],
        "1. one 3. three",
        [(I, "two ", ["s.1"]), (I, "more", ["s.2"])],
    ),
    "the item after one that is only suggested, in several runs": (
        ["1. one\n2. ", ins("two ", "s.1"), ins("more", "s.2", link="https://a.example"), "\n3. three\n"],
        "3. three",
        [],
    ),
    "a bullet that is only suggested": (["- one\n- ", ins("two"), "\n- three\n"], "- one - three", [(I, "two", ["suggest.ins"])]),
    "an item with some suggested words": (["1. one\n2. two", ins(" more"), "\n3. three\n"], "1. one 2. two 3. three", [(I, " more", ["suggest.ins"])]),
    "an item whose words are replaced": (
        ["1. one\n2. ", dele("two"), ins("2nd"), "\n3. three\n"],
        "1. one 2. two 3. three",
        [(D, "two", ["suggest.del"]), (I, "2nd", ["suggest.ins"])],
    ),
}


@pytest.mark.parametrize("runs, quote, pending", FOUND.values(), ids=FOUND.keys())
def test_words_are_found_as_they_stand_without_the_suggestions(runs: list[Any], quote: str, pending: list[Any] | None) -> None:
    output = Doc(Tab("# Rules\n", *runs, "The end.\n")).check(quote)
    (spot,) = output["spots"]
    assert output["output_state"] == "found" and spot["heading"] == "Rules"
    if pending is not None:
        assert [(entry["type"], entry["text"].rstrip("\n"), entry["ids"]) for entry in spot.get("pending_suggestions") or []] == pending


NOT_FOUND = {  # the doc, the quote, and the suggestions that would bring it, or None if they wouldn't
    "only suggested words": (["No tool.\n", ins("Every rule.\n")], "every rule", [I]),
    "a replacement": (["at most ", dele("2"), ins("3"), " rounds\n"], "most 3 rounds", [D, I]),
    "words on both sides of a deletion": (["No tool ", dele("ever "), "uses it.\n"], "tool uses", [D]),
    "a new word beside the one it replaces": (["at most ", dele("2"), ins("3"), " rounds\n"], "3", [D, I]),
    "a longer name": (["see root", ins("_cause"), " here\n"], "root_cause", [I]),
    "a shorter name": (["see root", dele("_cause"), " here\n"], "see root", [D]),
    "words inserted and deleted again": (["No ", run_of("ever ", ins=["s.1"], dele=["s.2"]), "tool\n"], "No ever tool", None),
    "the items around a deleted numbered item": (["1. one\n2. ", dele("two"), "\n3. three\n"], "1. one 3. three", [D]),
    "the items around a deleted bullet": (["- one\n- ", dele("two"), "\n- three\n"], "- one - three", [D]),
    "nowhere": (["No tool.\n", ins("Every rule.\n")], "Nobody wrote this", None),
    "a marker's name": (["No ", ins("more "), "tool\n"], "SUGGESTED_INS:more", None),
    "the words around a marker in the doc's own words": (["Write [+SUGGESTED_INS:new words] here.\n"], "Write here", None),
}


@pytest.mark.parametrize("runs, quote, bring", NOT_FOUND.values(), ids=NOT_FOUND.keys())
@pytest.mark.parametrize("tabs", [1, 2])
def test_words_that_need_a_suggestion_are_not_found(runs: list[Any], quote: str, bring: list[str] | None, tabs: int) -> None:
    output = Doc(*[Tab("Other words.\n")] * (tabs - 1), Tab(*runs, "The end.\n")).check(quote)
    assert output["output_state"] == "not_found"
    if bring is None:
        assert not output.get("if_accepted")
        return
    (place,) = output["if_accepted"]
    assert DOC_ID in place["link"] and [entry["type"] for entry in place["pending_suggestions"]] == bring
    assert all(entry["ids"] and entry["text"] for entry in place["pending_suggestions"])
    assert place.get("tab") == ("Title 1" if tabs == 2 else None) and (tabs == 1 or "t.1" in place["link"])


def test_equal_suggestions_and_a_marker_in_another_tab_are_no_clash() -> None:
    twice = Tab("One ", ins("new ", "s.1"), "tool. Two ", ins("new ", "s.2"), "tools.\n")
    output = Doc(twice, Tab("Write [+SUGGESTED_INS:new ] here.\n")).check("Two tools")
    assert (output["output_state"], output["warnings"]) == ("found", [])
    assert output["spots"][0]["pending_suggestions"][0]["ids"] == ["s.2"]


def test_only_the_spot_with_a_suggestion_lists_it() -> None:
    output = Doc(Tab("No tool.\nNo ", ins("other "), "tool.\nNo tool.\n")).check("No tool")
    assert [bool(spot.get("pending_suggestions")) for spot in output["spots"]] == [False, True, False]
    assert not output.get("if_accepted")


def test_at_most_ten_places_are_listed_that_suggestions_would_bring() -> None:
    runs = [part for number in range(12) for part in ("At ", ins("most ", f"suggest.{number}"), "2.\n")]
    output = Doc(Tab(*runs)).check("At most 2")
    assert (output["output_state"], len(output["if_accepted"])) == ("not_found", 10)
    assert output["if_accepted"][0]["pending_suggestions"][0]["ids"] == ["suggest.0"]


# The command


def command(capsys: pytest.CaptureFixture[str], doc: Doc, *arguments: str) -> tuple[int, dict[str, Any], str]:
    exit_code = run_citation_check_cli(list(arguments), nn_gdocs=NN_GDOCS, run=doc.run, deleted_threads_dir=NO_COPIES)
    printed = capsys.readouterr()
    return exit_code, json.loads(printed.out), printed.err


@pytest.mark.parametrize("quote, state", [("No tool", "found"), ("Every tool", "not_found"), ("**", "error")])
def test_the_command_prints_the_same_output_and_its_exit_code(capsys: pytest.CaptureFixture[str], quote: str, state: str) -> None:
    doc = Doc(Tab("No tool.\n"))
    exit_code, output, stderr = command(capsys, doc, DOC, "--quote", quote)
    assert (exit_code, output["output_state"], output) == (EXITS[state], state, doc.check(quote))
    assert "Traceback" not in stderr and (state != "error" or stderr.strip())


@pytest.mark.parametrize("quote", ['it says "why" & don\'t', "- a list item", "--dry-run", "--quote", "-x"])
def test_a_quote_with_quotation_marks_or_a_hyphen_first(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path, quote: str
) -> None:
    page = str(write(tmp_path / "page.txt", f"Here:\n{quote} and more\n"))
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(quote.encode()), encoding="utf-8"))
    for arguments in ((f"--quote={quote}",), ("--quote", "-")):
        exit_code, output, _ = command(capsys, Doc(), page, *arguments)
        assert (exit_code, output["quote"].strip(), output["spots"][0]["line"]) == (0, quote, 2)


def help_part_on_the_user(capsys: pytest.CaptureFixture[str]) -> str:
    with pytest.raises(SystemExit) as stop:
        run_citation_check_cli(["--help"])
    assert stop.value.code == 0
    _, start, part = capsys.readouterr().out.partition("to check that the user said something")
    assert start
    return part


def test_the_help_says_how_to_check_that_the_user_said_something(capsys: pytest.CaptureFixture[str]) -> None:
    text = " ".join(help_part_on_the_user(capsys).split())
    parts = [  # how each part begins, and what it must name
        ("In a chat", ["--only_user", "--since DATE", "pasted"]),
        ("In a comment on a Google Doc", ["comment_id", "the user's own account", "deleted_thread_copy"]),
        ("In a Google Doc's text", ["DOC_ID", "coalesced_with_agent_edit", "only the newest report counts", "no longer in the doc", "more than one question"]),
        (
            "By accepting a suggestion in a Google Doc",
            ["ACCOUNT", "DOC_ID", "SUGGESTION_ID", "decided_by", "ACCEPTED", "the user's own account", "only to the text of that suggestion"]
            + ["can limit the yes or take it back", "ask nn-leader what the user saw"],
        ),
        ("look again for up to 5 minutes", ["accepted suggestion", "must clearly cover what you are about to do"]),
        ("you have no approval", ["ask nn-leader"]),
    ]
    starts = [text.find(begin) for begin, _ in parts]
    assert -1 not in starts
    assert starts == sorted(starts)
    missing = [words for (_, named), start, end in zip(parts, starts, [*starts[1:], len(text)], strict=True) for words in named if words not in text[start:end]]
    assert missing == []


# One line that human-edits-watch really printed, for a made-up doc: this environment can't import nn_gdocs to run it.
WATCHER_LINE = r"""{"kind": "answer", "document_id": "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-AbCdE", "item_title": "Task: merge three approved PRs", "answer": "Yes: café {a} and \"b\" }, then {", "settled": true, "settle_reason": "quiet_timeout", "text_sha": "87816b1f306e4e6a2ca291590944f67c0488a422bb751c1f342968128a76e5ef", "timestamp_utc": "2026-12-26T23:43:06Z"}"""


def answer_report(answer: str, document_id: str = DOC_ID, **more: object) -> dict[str, object]:
    time = "2026-12-26T23:00:00Z"
    return {"kind": "answer", "document_id": document_id, "item_title": "Q1", "answer": answer, "timestamp_utc": time} | more


def user_record(content: object, **more: object) -> str:
    return json.dumps({"type": "user", "message": {"content": content}} | more)


def message(report: str, origin: str) -> str:
    """A message that started a turn: from a background task, or from another agent (peer)."""
    return user_record(f"<{origin}>\n<event>{report}</event>\n</{origin}>", origin={"kind": origin})


def message_during_a_turn(report: str, origin: str) -> str:
    prompt = f"<{origin}>\n<event>{report}</event>\n</{origin}>"
    return json.dumps({"type": "attachment", "attachment": {"type": "queued_command", "origin": {"kind": origin}, "prompt": prompt}})


def changed_file(filename: str, *lines: str) -> str:
    """What Claude Code records when a file that the session had read has changed."""
    snippet = "\n".join(f"{number}\t{line}" for number, line in enumerate(lines, 1))
    shown = f"<system-reminder>\nNote: {filename} changed on disk since you last read it.\n{snippet}\n</system-reminder>"
    attachment = {"type": "edited_text_file", "filename": filename, "snippet": snippet}
    return json.dumps({"attachment": attachment, "type": "attachment", "rendered": [{"content": shown}]})


def tool_result(content: object) -> str:
    return user_record([{"type": "tool_result", "content": content}])


def test_the_command_in_the_help_lists_the_answers_the_user_typed_in_a_doc(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    part = help_part_on_the_user(capsys)
    start = part.rindex("\n", 0, part.index("~/.local/state/nn-agents/mac-transcripts/"))
    last_line = part.index("DOC_ID", start)
    shell_command = part[start : part.index("\n", last_line)].replace("DOC_ID", DOC_ID)

    in_a_result = answer_report("yes")
    after_other_output = answer_report('use {a} and "b" }, then {', item_title=None, coalesced_with_agent_edit=True)
    in_a_text_block = answer_report("caf\u00e9\nand a second line")
    in_a_notification = answer_report("no } yet")
    during_a_turn = answer_report("in the middle of {a turn")
    in_the_output_file = [answer_report("first {of two"), answer_report("second of two")]
    in_another_session = answer_report("later")
    from_the_watcher = json.loads(WATCHER_LINE)
    shown = [in_a_result, after_other_output, in_a_text_block, in_a_notification, during_a_turn, *in_the_output_file, in_another_session, from_the_watcher]
    quoted = json.dumps(answer_report("only quoted"))

    records = tmp_path / ".local/state/nn-agents/mac-transcripts"
    session, other_session = records / "-Users-x-nn-leader/one.jsonl", records / "-Users-x-NN-worktrees-nn-leader-2/two.jsonl"
    lines = {
        session: [
            tool_result(json.dumps(in_a_result)),
            tool_result(f"Watching.\n{json.dumps(after_other_output)}\nDone."),
            tool_result([{"type": "text", "text": "Watching."}, {"type": "text", "text": json.dumps(in_a_text_block)}]),
            tool_result(WATCHER_LINE),
            message(json.dumps(in_a_notification), "task-notification"),
            message_during_a_turn(json.dumps(during_a_turn), "task-notification"),
            changed_file("/private/tmp/x/one/tasks/b9x1.output", *map(json.dumps, in_the_output_file), "", "[exited with code 0]"),
            changed_file("/Users/x/NN/notes.output", quoted),
            changed_file("/Users/x/NN/tasks/notes.output.md", quoted),
            message(quoted, "peer"),
            message_during_a_turn(quoted, "peer"),
            json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": quoted}]}}),
            tool_result(json.dumps(answer_report("another doc", "1AnotherDoc"))),
        ],
        other_session: [tool_result(json.dumps(in_another_session))],
        session.parent / "one/subagents/agent-1.jsonl": [tool_result(quoted)],
        records / "-Users-x-docs/three.jsonl": [tool_result(quoted)],
    }
    for path, texts in lines.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        cut_off = tool_result(quoted)[:-5]  # the session is still writing its last line
        path.write_text("".join(f"{line}\n" for line in texts) + cut_off)

    env = {"HOME": str(tmp_path), "PATH": os.environ["PATH"]}
    done = subprocess.run(["bash", "-c", shell_command], check=False, env=env, capture_output=True, text=True, timeout=60)
    assert (done.returncode, done.stderr) == (0, "")
    printed = [json.loads(line) for line in done.stdout.splitlines()]
    assert sorted(printed, key=str) == sorted(shown, key=str)


def suggestion_reply(author: str, hour: int, action: str | None = None, content: str | None = None, edited: int | None = None) -> dict[str, object]:
    """A reply as Google gives it: a field without a value is left out."""
    created, updated = (hour and f"2026-12-26T{hour:02}:00:00.000Z" for hour in (hour, edited))
    fields = {"author": {"displayName": author}, "createTime": created, "updateTime": updated, "suggestionAction": action, "content": content}
    return {name: value for name, value in fields.items() if value is not None}


def suggestion_record(name: str, status: str, *replies: dict[str, object]) -> dict[str, object]:
    """An entry of suggestion_threads. Google leaves out replies when there are none."""
    head = {"author": {"displayName": "Claude"}, "createTime": "2026-12-26T01:00:00.000Z"}
    record = {"suggestionId": f"suggest.{name}", "status": status, "summaryText": f"Add {name}", "headPost": head}
    return record | ({"replies": list(replies)} if replies else {})


def test_the_command_in_the_help_says_who_decided_a_suggestion(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    part = help_part_on_the_user(capsys)
    lines = part[part.rindex("\n", 0, part.index("nn-gdocs --account ACCOUNT read DOC_ID")) + 1 :].splitlines()
    indent = len(lines[0]) - len(lines[0].lstrip())
    length = next(number for number, line in enumerate(lines) if len(line) - len(line.lstrip()) < indent)  # the text after it is less indented
    template = "\n".join(lines[:length])

    in_the_doc = [
        suggestion_record("yes", "ACCEPTED", suggestion_reply("The User", 5, "ACCEPT")),
        suggestion_record("yes_2", "ACCEPTED", suggestion_reply("The User", 5, "ACCEPT")),
        suggestion_record("no", "REJECTED", suggestion_reply("The User", 5, "REJECT")),
        suggestion_record(
            "by_agent",
            "ACCEPTED",
            suggestion_reply("The User", 3, "REJECT"),
            suggestion_reply("Claude", 5, "ACCEPT"),
            suggestion_reply("The User", 7, "ANOTHER"),
        ),
        suggestion_record("newest_first", "ACCEPTED", suggestion_reply("The User", 5, "ACCEPT"), suggestion_reply("Claude", 3, "REJECT")),
        suggestion_record("open", "OPEN", suggestion_reply("The User", 5, "ANOTHER")),
        suggestion_record("no_replies", "OPEN"),
        suggestion_record(
            "with_words",
            "ACCEPTED",
            suggestion_reply("The User", 3, content='Yes, but "shorter".\nAnd later.', edited=9),
            suggestion_reply("Claude", 4, content="Done."),
            suggestion_reply("The User", 5, "ACCEPT"),
            suggestion_reply("The User", 6, "ACCEPT", ""),
            suggestion_reply("The User", 7, content="Wait, not yet."),
        ),
        suggestion_record("yes_with_words", "ACCEPTED", suggestion_reply("The User", 5, "ACCEPT", "Only here.", edited=8)),
        suggestion_record("in_both", "ACCEPTED", suggestion_reply("The User", 5, "ACCEPT")),
    ]
    saved_words = suggestion_reply("The User", 4, content="Only in the copy.")
    copies = {
        f"{DOC_ID}/one.json": [{"commentId": "AAAA", "replies": []}, suggestion_record("saved", "REJECTED", suggestion_reply("The User", 5, "REJECT"))],
        f"{DOC_ID}/two.json": [suggestion_record("saved_2", "ACCEPTED", saved_words, suggestion_reply("The User", 5, "ACCEPT")), in_the_doc[-1]],
        "1AnotherDoc/one.json": [suggestion_record("elsewhere", "ACCEPTED", suggestion_reply("The User", 5, "ACCEPT"))],
    }
    doc = write(tmp_path / "doc.json", json.dumps({"title": "A doc", "suggestion_threads": in_the_doc}))
    program = tmp_path / ".local/share/nn-gdocs-venv/bin/nn-gdocs"  # not on the PATH
    program.parent.mkdir(parents=True)
    fake = write(program, f'#!/bin/bash\n[ "$*" = "--account codex read {DOC_ID} --include-closed" ] && cat "{doc}"\n')
    fake.chmod(0o755)

    def hour(time: str | None) -> str | None:
        return time and time[11:13]

    def look_up(name: str) -> list[tuple[Any, ...]]:
        """For each record: its status, who decided it and when, and of each reply the author, when it was written and edited, and the text."""
        shell_command = template.replace("SUGGESTION_ID", f"suggest.{name}").replace("DOC_ID", DOC_ID).replace("ACCOUNT", "codex")
        env = {"HOME": str(tmp_path), "PATH": os.environ["PATH"]}
        done = subprocess.run(["bash", "-c", shell_command], check=False, env=env, capture_output=True, text=True, timeout=60)
        assert (done.returncode, done.stderr) == (0, ""), name
        records = [json.loads(line) for line in done.stdout.splitlines()]
        assert all(record["summaryText"] == f"Add {name}" for record in records)
        return [
            (
                record["status"],
                record["decided_by"],
                hour(record["decided_at"]),
                [(reply["author"], hour(reply["createTime"]), hour(reply["updateTime"]), reply["content"]) for reply in record["replies"]],
            )
            for record in records
        ]

    assert (look_up("yes"), look_up("saved"), look_up("nowhere")) == ([("ACCEPTED", "The User", "05", [])], [], [])  # there are no copies yet
    for path, threads in copies.items():
        copy = tmp_path / ".local/state/nn-agents/deleted_threads" / path
        copy.parent.mkdir(parents=True, exist_ok=True)
        write(copy, json.dumps({"threads": [{"thread": thread} for thread in threads]}))
    expected = {
        "yes": [("ACCEPTED", "The User", "05", [])],
        "no": [("REJECTED", "The User", "05", [])],
        "by_agent": [("ACCEPTED", "Claude", "05", [])],
        "newest_first": [("ACCEPTED", "The User", "05", [])],
        "open": [("OPEN", None, None, [])],
        "no_replies": [("OPEN", None, None, [])],
        "with_words": [
            (
                "ACCEPTED",
                "The User",
                "06",
                [
                    ("The User", "03", "09", 'Yes, but "shorter".\nAnd later.'),
                    ("Claude", "04", None, "Done."),
                    ("The User", "07", None, "Wait, not yet."),
                ],
            )
        ],
        "yes_with_words": [("ACCEPTED", "The User", "05", [("The User", "05", "08", "Only here.")])],
        "in_both": [("ACCEPTED", "The User", "05", [])] * 2,
        "saved": [("REJECTED", "The User", "05", [])],
        "saved_2": [("ACCEPTED", "The User", "05", [("The User", "04", None, "Only in the copy.")])],
        "elsewhere": [],
        "nowhere": [],
    }
    assert {name: look_up(name) for name in expected} == expected


def test_the_command_searches_a_file_at_a_commit(capsys: pytest.CaptureFixture[str], repo: tuple[Path, str]) -> None:
    page = str(repo[0] / "docs/page.md")
    assert command(capsys, Doc(), page, "--quote", "No tool", "--commit", repo[1])[0] == 0
    assert command(capsys, Doc(), page, "--quote", "No tool")[0] == 1


@pytest.mark.parametrize("on_stdin", [True, False])
def test_as_a_real_process_a_quote_that_is_not_utf_8_is_an_error(tmp_path: Path, on_stdin: bool) -> None:
    page, quote = write(tmp_path / "page.md", "No tool.\n"), b"No tool \xff"
    words = [sys.executable, "-m", "nn.pinfo.docs_system.citation_check", str(page), "--quote", "-" if on_stdin else quote]
    done = subprocess.run(words, check=False, input=quote if on_stdin else b"", capture_output=True, timeout=60)
    output = json.loads(done.stdout)
    assert (done.returncode, output["output_state"], output["quote"], bool(output["reasons"])) == (2, "error", None, True)
    assert done.stderr.strip() and b"Traceback" not in done.stderr


def test_as_a_real_process_a_missing_file_gives_no_traceback(tmp_path: Path) -> None:
    words = [sys.executable, "-m", "nn.pinfo.docs_system.citation_check", str(tmp_path / "missing.md"), "--quote", "x"]
    done = subprocess.run(words, check=False, capture_output=True, text=True, timeout=60)
    assert (done.returncode, json.loads(done.stdout)["output_state"]) == (2, "error")
    assert done.stderr.strip() and "Traceback" not in done.stderr
