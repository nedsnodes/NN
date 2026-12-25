import io
import json
import os
import subprocess
import sys

import pytest

from nn.PIA.prose_info.bare_citation_rewrite import bare_citation_rewrite as node
from nn.PIA.prose_info.bare_citation_rewrite.bare_citation_rewrite import (
    GitHubItem,
    GitHubLookupError,
    fetch_github_item,
    rewrite_bare_citations,
)

NN = "nedsnodes/NN"
NN_GDOCS = "nedsnodes/nn-gdocs"
NN_PR_8 = GitHubItem("pr", "Slim AGENTS.md to lean invariants + read-on-demand router", "https://github.com/nedsnodes/NN/pull/8")
NN_PR_9 = GitHubItem("pr", "Add always-on Naming Rules & Glossary pointer to AGENTS.md", "https://github.com/nedsnodes/NN/pull/9")
NN_GDOCS_PR_9 = GitHubItem("pr", "Add nn-gdocs watch to wake agents on new coordination-doc entries", "https://github.com/nedsnodes/nn-gdocs/pull/9")
NN_GDOCS_GHI_8 = GitHubItem("issue", "nn-gdocs: add 'nn-gdocs watch <doc-id>' subcommand", "https://github.com/nedsnodes/nn-gdocs/issues/8")
NN_COMMIT = GitHubItem(
    "commit",
    "Add always-on Naming Rules & Glossary pointer to AGENTS.md (#9)",
    "https://github.com/nedsnodes/NN/commit/bf2abe5aaaaaaa",
    short_sha="bf2abe5",
)
TRICKY_PR = GitHubItem("pr", "Slim `AGENTS.md` [draft] (#9)", "https://github.com/nedsnodes/NN/pull/21")
TRICKY_COMMIT = GitHubItem("commit", 'Fix "quote" handling (#9)', "https://github.com/nedsnodes/NN/commit/0802922bbbbbb", short_sha="0802922")
ITEMS = {
    (NN, "8", "number"): NN_PR_8,
    (NN, "9", "number"): NN_PR_9,
    (NN, "21", "number"): TRICKY_PR,
    (NN_GDOCS, "9", "number"): NN_GDOCS_PR_9,
    (NN_GDOCS, "8", "number"): NN_GDOCS_GHI_8,
    (NN, "bf2abe5", "commit"): NN_COMMIT,
    (NN, "0802922", "commit"): TRICKY_COMMIT,
}
CALLS: list[tuple[str, str, str]] = []


def fake_lookup(repo: str, ref: str, ref_kind: str) -> GitHubItem:
    CALLS.append((repo, ref, ref_kind))
    if ref_kind == "commit":
        ref = ref[:7]  # gh accepts any unique prefix or the full sha
    try:
        return ITEMS[(repo, ref, ref_kind)]
    except KeyError:
        raise GitHubLookupError(f"gh api repos/{repo}/issues/{ref} failed: Not Found (HTTP 404)") from None


def rewrite(text: str, default_repo: str | None = NN):
    return rewrite_bare_citations(text, default_repo, lookup=fake_lookup)


# Rewrites: type and repo known, lookup succeeds.


@pytest.mark.parametrize("bare", ["PR #8", "PR 8", "pull request 8", "pr #8"])
def test_typed_pr_reference_is_rewritten_with_its_title_and_link(bare):
    result = rewrite(f"I slimmed AGENTS.md via {bare}.")
    assert result.text == f"I slimmed AGENTS.md via PR [{NN_PR_8.title}]({NN_PR_8.url})."
    assert result.output_state == "fixed"


def test_issue_reference_is_written_as_ghi():
    result = rewrite("Closes GHI 8.", default_repo=NN_GDOCS)
    assert result.text == f"Closes GHI [{NN_GDOCS_GHI_8.title}]({NN_GDOCS_GHI_8.url})."


def test_repo_qualified_reference_uses_its_own_repo_not_the_default():
    result = rewrite("See nedsnodes/nn-gdocs#9 for the watcher.")
    assert result.text == f"See PR [{NN_GDOCS_PR_9.title}]({NN_GDOCS_PR_9.url}) for the watcher."


def test_bare_github_url_is_rewritten():
    result = rewrite("Merged: https://github.com/nedsnodes/NN/pull/9")
    assert result.text == f"Merged: PR [{NN_PR_9.title}]({NN_PR_9.url})"


@pytest.mark.parametrize(
    "link",
    [
        "[https://github.com/nedsnodes/NN/pull/9](https://github.com/nedsnodes/NN/pull/9)",
        "[#9](https://github.com/nedsnodes/NN/pull/9)",
        "PR [#9](https://github.com/nedsnodes/NN/pull/9)",
    ],
)
def test_link_whose_text_is_a_url_or_number_gets_the_title(link):
    result = rewrite(f"Merged {link} today.")
    assert result.text == f"Merged PR [{NN_PR_9.title}]({NN_PR_9.url}) today."


def test_commit_reference_gets_short_hash_link_and_subject():
    result = rewrite("Landed in commit bf2abe5.")
    assert result.text == f'Landed in commit [bf2abe5]({NN_COMMIT.url}) "{NN_COMMIT.title}".'


# Left alone: already cited, tags, code.


@pytest.mark.parametrize(
    "text",
    [
        f"PR [{NN_PR_9.title}]({NN_PR_9.url})",
        f'commit [bf2abe5]({NN_COMMIT.url}) "{NN_COMMIT.title}"',
        "Tag it #root-cause and #last-fast-review: 2026-12-08.",
        "Run `gh pr view 9` or:\n```\ngit show bf2abe5\nPR #8\n```\n",
        "The user's 42 threads sit in 7 docs.",
    ],
)
def test_cited_tagged_or_code_text_is_unchanged_and_passes(text):
    result = rewrite(text)
    assert result.text == text
    assert result.output_state == "pass"
    assert result.rewrites == []


# Reported, never guessed: these are the slips the user actually saw.


@pytest.mark.parametrize(
    "text, reason_part",
    [
        ("Independent review #14, for the user only.", "untyped number"),
        ("BOLD #6: merge the review docs.", "untyped number"),
        ("#1 of its 15, and a real contradiction.", "untyped number"),
        ("the merge step we ran on nn-gdocs PRs 9 and 10", "several items"),
        ("PR 9", "repo unknown"),
        ("Fixed in bf2abe5.", "commit hash"),
        ("See https://docs.google.com/document/d/abcDEF123_-x/edit for details.", "Google Docs"),
        ("[9](https://docs.google.com/document/d/abcDEF123_-x/edit)", "bare number"),
    ],
)
def test_ambiguous_citation_is_reported_not_rewritten(text, reason_part):
    default_repo = None if text == "PR 9" else NN
    result = rewrite(text, default_repo=default_repo)
    assert result.text == text
    assert result.output_state == "needs_human"
    assert any(reason_part in u["reason"] for u in result.unresolved), result.unresolved


def test_failed_lookup_is_reported_and_text_kept():
    result = rewrite("Fixed by PR #404.")
    assert result.text == "Fixed by PR #404."
    assert result.output_state == "needs_human"
    assert "404" in result.unresolved[0]["reason"]


def test_pr_reference_that_is_really_an_issue_is_reported():
    result = rewrite("See PR 8.", default_repo=NN_GDOCS)
    assert result.text == "See PR 8."
    assert "is an issue, not a PR" in result.unresolved[0]["reason"]


# The gh lookup itself.


def completed(stdout: str = "", returncode: int = 0, stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=["gh"], returncode=returncode, stdout=stdout, stderr=stderr)


def test_fetch_github_item_reads_pr_issue_and_commit(monkeypatch):
    responses = {
        "repos/nedsnodes/NN/issues/9": {"title": NN_PR_9.title, "html_url": NN_PR_9.url, "pull_request": {"url": "x"}},
        "repos/nedsnodes/nn-gdocs/issues/8": {"title": NN_GDOCS_GHI_8.title, "html_url": NN_GDOCS_GHI_8.url},
        "repos/nedsnodes/NN/commits/bf2abe5": {
            "sha": "bf2abe5aaaaaaa",
            "html_url": NN_COMMIT.url,
            "commit": {"message": NN_COMMIT.title + "\n\nBody text."},
        },
    }
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: completed(json.dumps(responses[args[2]])))
    assert fetch_github_item(NN, "9", "number") == NN_PR_9
    assert fetch_github_item(NN_GDOCS, "8", "number") == NN_GDOCS_GHI_8
    assert fetch_github_item(NN, "bf2abe5", "commit") == NN_COMMIT


def test_fetch_github_item_reports_gh_failure(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: completed(returncode=1, stderr="gh: Not Found (HTTP 404)"))
    with pytest.raises(GitHubLookupError, match="Not Found"):
        fetch_github_item(NN, "999", "number")


def test_fetch_github_item_reports_missing_gh(monkeypatch):
    def no_gh(args, **kw):
        raise FileNotFoundError("gh")

    monkeypatch.setattr(subprocess, "run", no_gh)
    with pytest.raises(GitHubLookupError, match="gh CLI not found"):
        fetch_github_item(NN, "9", "number")


def test_fetch_github_item_reports_timeout(monkeypatch):
    def slow(args, **kw):
        raise subprocess.TimeoutExpired(args, 30)

    monkeypatch.setattr(subprocess, "run", slow)
    with pytest.raises(GitHubLookupError, match="timed out"):
        fetch_github_item(NN, "9", "number")


# The CLI: JSON out, exit 0 on pass or fixed, 1 on needs_human.


def run_cli(monkeypatch, capsys, text: str, *argv: str) -> tuple[int, dict]:
    monkeypatch.setattr(node, "fetch_github_item", fake_lookup)
    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    code = node.run_bare_citation_rewrite_cli(list(argv))
    return code, json.loads(capsys.readouterr().out)


def test_cli_passes_and_rewrites(monkeypatch, capsys):
    code, out = run_cli(monkeypatch, capsys, "See PR 9.", "--default-repo", NN)
    assert code == 0
    assert out["output_state"] == "fixed"
    assert out["text"] == f"See PR [{NN_PR_9.title}]({NN_PR_9.url})."


def test_cli_exits_1_when_something_needs_a_human(monkeypatch, capsys):
    code, out = run_cli(monkeypatch, capsys, "Item #14 is open.")
    assert code == 1
    assert out["output_state"] == "needs_human"


# Findings from agy's and Codex's review of the first version.


IDEMPOTENT_INPUTS = [
    "I slimmed AGENTS.md via PR #8.",
    "See PR 21 and commit 0802922.",
    "Merged https://github.com/nedsnodes/NN/pull/9#issuecomment-12345 today.",
    "Fixes nedsnodes/nn-gdocs#8",
    "[bf2abe5](https://github.com/nedsnodes/NN/commit/bf2abe5aaaaaaa) landed.",
]


@pytest.mark.parametrize("text", IDEMPOTENT_INPUTS)
def test_running_the_node_on_its_own_output_changes_nothing(text):
    first = rewrite(text)
    assert first.output_state == "fixed", first.unresolved
    second = rewrite(first.text)
    assert second.text == first.text
    assert second.output_state == "pass", second.unresolved


def test_title_with_backticks_brackets_and_hash_number_is_escaped_and_stable():
    result = rewrite("See PR 21.")
    assert result.text == "See PR [Slim `AGENTS.md` \\[draft\\] (#9)](https://github.com/nedsnodes/NN/pull/21)."


def test_commit_subject_quotes_are_escaped():
    result = rewrite("Landed in commit 0802922.")
    assert result.text == 'Landed in commit [0802922](https://github.com/nedsnodes/NN/commit/0802922bbbbbb) "Fix \\"quote\\" handling (#9)".'


def test_all_digit_commit_sha_is_looked_up_as_a_commit():
    CALLS.clear()
    rewrite("commit 0802922")
    assert CALLS == [(NN, "0802922", "commit")]


@pytest.mark.parametrize(
    "text, default_repo, expected",
    [
        ("Fixes nedsnodes/nn-gdocs#8", NN, f"Fixes nedsnodes/nn-gdocs#8 (GHI [{NN_GDOCS_GHI_8.title}]({NN_GDOCS_GHI_8.url}))"),
        ("Closes #8", NN_GDOCS, f"Closes #8 (GHI [{NN_GDOCS_GHI_8.title}]({NN_GDOCS_GHI_8.url}))"),
    ],
)
def test_github_closing_keyword_is_kept_and_the_citation_appended(text, default_repo, expected):
    result = rewrite(text, default_repo=default_repo)
    assert result.text == expected
    assert result.output_state == "fixed"


def test_closing_keyword_without_a_repo_is_reported():
    result = rewrite("Fixes #8", default_repo=None)
    assert result.text == "Fixes #8"
    assert "repo unknown" in result.unresolved[0]["reason"]


@pytest.mark.parametrize(
    "text",
    [
        "Run ``PR #9`` here.",
        "~~~\nPR #9\n~~~\n",
        "```\nPR #9 never closed",
        "```python\ngit show bf2abe5\n```\n",
    ],
)
def test_code_of_every_kind_is_left_alone(text):
    result = rewrite(text)
    assert result.text == text
    assert result.output_state == "pass"


def test_github_url_fragment_is_kept_in_the_link():
    result = rewrite("See https://github.com/nedsnodes/NN/pull/9#issuecomment-12345 for it.")
    assert result.text == f"See PR [{NN_PR_9.title}](https://github.com/nedsnodes/NN/pull/9#issuecomment-12345) for it."


@pytest.mark.parametrize(
    "link",
    [
        "commit [bf2abe5](https://github.com/nedsnodes/NN/commit/bf2abe5aaaaaaa)",
        "commit [https://github.com/nedsnodes/NN/commit/bf2abe5aaaaaaa](https://github.com/nedsnodes/NN/commit/bf2abe5aaaaaaa)",
    ],
)
def test_commit_link_missing_its_subject_gets_one(link):
    result = rewrite(link)
    assert result.text == f'commit [bf2abe5]({NN_COMMIT.url}) "{NN_COMMIT.title}"'


def test_typed_commit_with_quoted_subject_is_already_cited():
    text = 'Landed in commit bf2abe5 "Add always-on Naming Rules & Glossary pointer to AGENTS.md (#9)".'
    result = rewrite(text)
    assert result.text == text
    assert result.output_state == "pass"


def test_quoted_prose_after_a_pr_link_is_kept():
    text = f'PR [{NN_PR_9.title}]({NN_PR_9.url}) "said the user", see PR 8.'
    result = rewrite(text)
    assert result.text == f'PR [{NN_PR_9.title}]({NN_PR_9.url}) "said the user", see PR [{NN_PR_8.title}]({NN_PR_8.url}).'


def test_link_whose_text_is_a_google_docs_url_is_reported():
    url = "https://docs.google.com/document/d/abcDEF123_-x/edit"
    result = rewrite(f"[{url}]({url})")
    assert result.output_state == "needs_human"
    assert "Google Docs" in result.unresolved[0]["reason"]


def test_each_item_is_looked_up_once_per_text():
    CALLS.clear()
    rewrite("PR 9, PR #9, nedsnodes/NN#9 and https://github.com/nedsnodes/NN/pull/9")
    assert CALLS == [(NN, "9", "number")]


def test_fetch_github_item_handles_an_empty_commit_message(monkeypatch):
    payload = {"sha": "bf2abe5aaaaaaa", "html_url": NN_COMMIT.url, "commit": {"message": ""}}
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: completed(json.dumps(payload)))
    assert fetch_github_item(NN, "bf2abe5", "commit").title == ""


# Findings from the second review round (agy and Codex, on the fix commit).


def test_closing_keyword_inside_a_quoted_commit_subject_is_kept_whole():
    text = 'Landed in commit bf2abe5 "Fixes nedsnodes/nn-gdocs#8".'
    result = rewrite(text)
    assert result.text == text
    assert "\x00" not in result.text


@pytest.mark.parametrize("quoted", ['"run `PR #8`"', '"See PR 8"'])
def test_quoted_prose_after_a_pr_link_is_scanned_like_any_prose(quoted):
    link = f"PR [{NN_PR_9.title}]({NN_PR_9.url})"
    first = rewrite(f"{link} {quoted}")
    second = rewrite(first.text)
    assert second.text == first.text
    if "`" in quoted:
        assert first.text == f"{link} {quoted}"


@pytest.mark.parametrize("punctuation", [".", ",", ";", ":", "!", "?"])
def test_sentence_punctuation_after_a_url_stays_outside_the_link(punctuation):
    result = rewrite(f"See https://github.com/nedsnodes/NN/pull/9#issuecomment-12345{punctuation}")
    assert result.text == f"See PR [{NN_PR_9.title}](https://github.com/nedsnodes/NN/pull/9#issuecomment-12345){punctuation}"


def test_google_docs_url_report_excludes_trailing_punctuation():
    result = rewrite("See https://docs.google.com/document/d/abcDEF123_-x/edit.")
    assert result.unresolved[0]["original"] == "https://docs.google.com/document/d/abcDEF123_-x/edit"


def test_closing_keyword_with_a_colon_is_kept():
    result = rewrite("Fixes: nedsnodes/nn-gdocs#8")
    assert result.text == f"Fixes: nedsnodes/nn-gdocs#8 (GHI [{NN_GDOCS_GHI_8.title}]({NN_GDOCS_GHI_8.url}))"


def test_closing_keyword_followed_by_an_unrelated_link_still_gets_its_citation():
    result = rewrite("Fixes nedsnodes/nn-gdocs#8 ([runbook](https://example.com))")
    assert result.text.startswith(f"Fixes nedsnodes/nn-gdocs#8 (GHI [{NN_GDOCS_GHI_8.title}]")


@pytest.mark.parametrize(
    "text",
    [
        "~~~\nPR #9\n~~~~\nPR 8 is outside.",
        "```\nPR #9\n   ```\nPR 8 is outside.",
    ],
)
def test_longer_or_indented_closing_fence_ends_the_block(text):
    result = rewrite(text)
    assert "PR #9" in result.text
    assert result.text.endswith(f"PR [{NN_PR_8.title}]({NN_PR_8.url}) is outside.")


# Third review round (Codex; triaged with agy).


def test_question_mark_after_a_url_is_punctuation_not_a_query():
    result = rewrite("Did you mean https://github.com/nedsnodes/NN/pull/9?")
    assert result.text == f"Did you mean PR [{NN_PR_9.title}]({NN_PR_9.url})?"


def test_url_inside_a_quoted_commit_subject_is_left_alone():
    text = 'commit bf2abe5 "Fixes https://github.com/nedsnodes/nn-gdocs/issues/8"'
    result = rewrite(text)
    assert result.text == text


def test_tilde_fence_is_not_closed_by_a_backtick_line():
    text = "~~~\nPR #9\n~~~`\nPR #9 still code\n~~~\n"
    result = rewrite(text)
    assert result.text == text


# The command as a caller runs it: a real process, with a fake gh as the only program on PATH.


def run_command(tmp_path, stdin: bytes, gh_output: bytes) -> tuple[int, dict]:
    gh = tmp_path / "gh"
    gh.write_text(f"#!{sys.executable}\nimport sys\nsys.stdout.buffer.write({gh_output!r})\n", encoding="utf-8")
    gh.chmod(0o755)
    command = [sys.executable, "-m", "nn.PIA.prose_info.bare_citation_rewrite", "--default-repo", NN]
    done = subprocess.run(command, check=False, input=stdin, capture_output=True, timeout=60, env={**os.environ, "PATH": str(tmp_path)})
    has_traceback = b"Traceback" in done.stderr
    assert not has_traceback
    if done.returncode == 2:
        assert done.stderr.strip()
    return done.returncode, json.loads(done.stdout)


def test_command_rewrites_a_citation_with_what_gh_prints(tmp_path):
    item = {"title": NN_PR_9.title, "html_url": NN_PR_9.url, "pull_request": {"url": NN_PR_9.url}}
    code, output = run_command(tmp_path, b"See PR 9.", json.dumps(item).encode())
    assert (code, output["output_state"]) == (0, "fixed")
    assert output["text"] == f"See PR [{NN_PR_9.title}]({NN_PR_9.url})."


def test_command_input_that_is_not_utf8_is_an_error(tmp_path):
    code, output = run_command(tmp_path, b"Caf\xe9, see PR 9.", b"{}")
    assert (code, output["output_state"]) == (2, "error")
    assert output["reasons"]


PR_ANSWER = {"title": "A title", "html_url": "https://github.com/nedsnodes/NN/pull/9", "pull_request": {"url": "x"}}


# Each answer that is an object describes a pull request, as the citation does, and has one thing wrong with it.
@pytest.mark.parametrize(
    "gh_output",
    [
        b"",
        b"not JSON",
        b"[1, 2]",
        b"null",
        *(json.dumps({name: value for name, value in PR_ANSWER.items() if name != missing}).encode() for missing in ("title", "html_url")),
        *(json.dumps({**PR_ANSWER, name: value}).encode() for name in ("title", "html_url") for value in (None, 5)),
        json.dumps(PR_ANSWER).encode().replace(b"A title", b"Caf\xe9"),
    ],
)
def test_command_reports_a_citation_when_gh_prints_something_unusable(tmp_path, gh_output):
    code, output = run_command(tmp_path, b"See PR 9.", gh_output)
    assert (code, output["output_state"], output["text"]) == (1, "needs_human", "See PR 9.")
    assert [entry["original"] for entry in output["unresolved"]] == ["PR 9"]


@pytest.mark.parametrize("gh_output", [b"[]", b'{"sha": "bf2abe5aaaaaaa"}', b'{"sha": "bf2abe5aaaaaaa", "html_url": "https://x.test", "commit": null}'])
def test_command_reports_a_commit_when_gh_prints_something_unusable(tmp_path, gh_output):
    code, output = run_command(tmp_path, b"See commit bf2abe5.", gh_output)
    assert (code, output["output_state"], output["text"]) == (1, "needs_human", "See commit bf2abe5.")
    assert [entry["original"] for entry in output["unresolved"]] == ["commit bf2abe5"]
