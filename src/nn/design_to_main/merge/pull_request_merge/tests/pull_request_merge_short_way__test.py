"""The short way: small, exact changes to NN merge with Claude's approval alone (section 1.6 of design_to_main__contract)."""

import fcntl
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote

import pytest

from nn.design_to_main.merge.pull_request_merge import pull_request_merge_blockers__common as blockers
from nn.design_to_main.merge.pull_request_merge.pull_request_merge import merge_pull_request
from nn.design_to_main.merge.pull_request_merge.pull_request_merge_blockers__common import GhError, GhTimeoutError
from nn.design_to_main.merge.pull_request_merge.tests.pull_request_merge_fakes__common import (
    BOT,
    HEAD,
    MAIN,
    REPO,
    GroupGh,
    answer_in_pages,
    check,
    find_path,
    head_of,
    marker,
    merged_sha_of,
    nn_gdocs_result,
    review,
)
from nn.design_to_main.merge.short_way_check import short_way_check
from nn.design_to_main.merge.short_way_check.short_way__common import ChangedFile, find_change_disqualifications
from nn.tools.changed_files_check.rule_sets import RULE_SETS

pytestmark = pytest.mark.usefixtures("combined_tests")

LINE = 'Short way: "Please fix the typo in the message"'
BODY = f"Fixes a typo.\n\n{LINE}\n\nPages: none"
PROGRAM = "src/nn/tools/line_count/line_count.py"
OLD_HEAD = "d" * 40
RUN_REVIEWS = f"nn-merge-gate run_reviews 7 --repo {REPO}"
OWN_TEMPORARY_FILES = "temporary.unlink()\nPath(temporary.name).unlink()\nos.unlink(tmp_name)\n"


@pytest.fixture(autouse=True)
def no_merges_yet():
    """What one run remembers must not reach the next test."""
    blockers.MERGED_IN_THIS_RUN.clear()
    yield
    blockers.MERGED_IN_THIS_RUN.clear()


def change(path=PROGRAM, additions=3, deletions=2, status="modified", before="x = 1\n", after="x = 2\n", previous=None):
    """A changed file, with its whole text before and after."""
    file = {"filename": path, "status": status, "additions": additions, "deletions": deletions, "before": before, "after": after}
    return file | ({"previous_filename": previous} if previous else {})


def all_tests(conclusion="success", run_id=2):
    return run("all-tests", conclusion, run_id)


def run(name, conclusion="success", run_id=1):
    times = {"started_at": "2026-12-08T09:00:00Z", "completed_at": "2026-12-08T09:05:00Z" if conclusion else None}
    about = {"id": run_id, "app": {"id": 1}, "html_url": f"https://github.com/{REPO}/runs/{run_id}"}
    return check(name, "completed" if conclusion else "in_progress", conclusion) | about | times


def claudes(line=LINE, head=HEAD, at="2026-12-08T10:00:00Z"):
    """Claude's approval. Its review repeats the line with the quote."""
    return review(BOT, "APPROVED", commit=head, body=f"Good.\n\n{line}\n\n{marker(head)}", at=at)


def merged_change(number, lines=5, hours=1, labels=(), reviews=(), path=None, merged=True):
    """A PR of the trial, as GitHub lists it. It merged that many hours ago."""
    merged_at = (datetime.now(UTC) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "number": number,
        "state": "MERGED" if merged else "CLOSED",
        "mergedAt": merged_at if merged else None,
        "body": BODY,
        "headRefOid": head_of(number),
        "labels": {"nodes": [{"name": name} for name in ("short_way", *labels)]},
        "files": {
            "pageInfo": {"hasNextPage": False},
            "nodes": [
                {"path": path or f"src/nn/tools/line_count/part_{number}.py", "additions": lines, "deletions": 0},
                {"path": f"src/nn/tools/line_count/tests/part_{number}__test.py", "additions": 500, "deletions": 0},
            ],
        },
        "reviews": {"nodes": [trial_review(*one) for one in reviews]},
    }


def trial_review(login, state="APPROVED", head=None):
    return {"author": login and {"login": login}, "state": state, "commit": {"oid": head}}


def batch_of(changes, number=900, line=None, reviews=(("nn-codex", "COMMENTED"),), state="OPEN", leave_out=()):
    """A PR on which codex or agy reads these merged changes together."""
    files = [file for one in changes for file in one["files"]["nodes"] if file["path"] not in leave_out]
    return {
        "number": number,
        "state": state,
        "mergedAt": None,
        "body": f"For reading only.\n{line or 'Short way batch: ' + ', '.join(str(one['number']) for one in changes)}\n",
        "headRefOid": head_of(number),
        "labels": {"nodes": [{"name": "short_way_batch"}]},
        "files": {"pageInfo": {"hasNextPage": False}, "nodes": files},
        "reviews": {"nodes": [trial_review(login, verdict, *(head or [head_of(number)])) for login, verdict, *head in reviews]},
    }


class ShortWayGh(GroupGh):
    """trial holds the earlier PRs with a label of the trial. shows_merges: whether GitHub already lists this run's own merges as merged.
    trouble maps a part of a path to the error that asking for it gives."""

    def __init__(self, *numbers, trial=()):
        self.trial, self.shows_merges, self.trouble = list(trial), False, {}
        self.texts, self.has_more_prs = {}, False
        super().__init__(*numbers)

    def put(self, number, files=None, labels=("short_way",), body=BODY, reviews=None, checks=None, **changes):
        files = files or [change(f"src/nn/tools/line_count/part_{number}.py")]
        head = head_of(number)
        for file in files:
            if file["status"] != "added":
                self.texts[file.get("previous_filename", file["filename"]), MAIN] = file["before"]
            if file["status"] != "removed":
                self.texts[file["filename"], head] = file["after"]
        listed = [{name: value for name, value in file.items() if name not in ("before", "after")} for file in files]
        reviews = [claudes(head=head)] if reviews is None else reviews
        checks = [run("lint-and-test"), all_tests()] if checks is None else checks
        super().put(number, files=listed, reviews=reviews, checks=checks, labels=[{"name": name} for name in labels], body=body, merged_at=None, **changes)

    def set_merged(self, number):
        super().set_merged(number)
        self.responses[f"repos/{REPO}/pulls/{number}"]["merged_at"] = "2026-12-08T12:00:00Z"

    def list_trial(self, args):
        """Every PR with one of the labels that were asked for, those that are about to merge too."""
        asked = {arg.removeprefix("labels[]=") for arg in args if arg.startswith("labels[]=")}
        assert asked and "owner=nedsnodes" in args and "name=NN" in args, args
        nodes = list(self.trial)
        for path, answer in self.responses.items():
            if re.fullmatch(rf"repos/{REPO}/pulls/\d+", path):
                number, is_merged = answer["number"], self.shows_merges and answer.get("merged", False)
                node = merged_change(number, hours=0, merged=is_merged)
                files = [{"path": file["filename"], "additions": file["additions"], "deletions": file["deletions"]} for file in self.files[number]]
                node["files"]["nodes"] = files
                node["labels"]["nodes"], node["body"] = answer["labels"], answer["body"]
                node["state"] = "MERGED" if is_merged else "OPEN"
                [reviews] = self.responses[f"{path}/reviews"]
                node["reviews"]["nodes"] = [trial_review(one["user"]["login"].removesuffix("[bot]"), one["state"], one["commit_id"]) for one in reviews]
                nodes.append(node)
        nodes = [node for node in nodes if asked & {label["name"] for label in node["labels"]["nodes"]}]
        found = {"pageInfo": {"hasNextPage": self.has_more_prs}, "nodes": nodes}
        return json.dumps({"data": {"repository": {"pullRequests": found}}})

    def __call__(self, args, env):
        path = find_path(args)
        is_trial = path == "graphql" and any(arg.startswith("query=query") for arg in args)
        for part, error in self.trouble.items():
            if part == "trial" if is_trial else part in path:
                self.calls.append((args, env.get("GH_TOKEN")))
                raise error
        if is_trial:
            self.calls.append((args, env.get("GH_TOKEN")))
            return self.list_trial(args)
        if (found := re.fullmatch(rf"repos/{REPO}/contents/(.+)\?ref=(\w{{40}})", path)) and "project_settings.json" not in path:
            assert "Accept: application/vnd.github.raw+json" in args, args
            self.calls.append((args, env.get("GH_TOKEN")))
            if (text := self.texts.get((unquote(found[1]), found[2]))) is None:
                raise GhError("gh: Not Found (HTTP 404)")
            return text
        if found := re.fullmatch(rf"repos/{REPO}/pulls/(\d+)/reviews\?.*", path):
            self.calls.append((args, env.get("GH_TOKEN")))
            return answer_in_pages(args, self.responses[f"repos/{REPO}/pulls/{found[1]}/reviews"][0], list)
        return super().__call__(args, env)

    def is_trial_read(self):
        return any(arg.startswith("query=query") for args, _ in self.calls for arg in args)


def merge(gh, number=7, dry_run=False):
    return merge_pull_request(REPO, number, "merge-token", gh=gh, dry_run=dry_run)


def assert_needs_the_second_approval(gh, result, more_reasons=1):
    """An error of the run would be wrong too: with a second approval, the PR merges all the same."""
    assert (result.output_state, result.changed) == ("blocked", False) and gh.merge_calls == [], result
    missing = [reason for reason in result.reasons if "nn-agy" in reason and "nn-codex" in reason]
    assert len(missing) == 1 and RUN_REVIEWS in missing[0], result.reasons
    assert len(result.reasons) == 1 + more_reasons, result.reasons


def read_log(tmp_path):
    path = tmp_path / ".local/state/NN_logs/design_to_main/merge/short_way.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


GOOD = {
    "30 lines in two programs": {"files": [change(additions=10, deletions=9), change("src/nn/tools/line_count/page.css", additions=0, deletions=11)]},
    "long tests": {
        "files": [
            change(),
            change("src/nn/tools/line_count/tests/line_count__test.py", additions=400, after="shutil.rmtree(folder)\n"),
            change("src/nn/tools/line_count/tests/answers.json", additions=400),
        ]
    },
    "a new program": {"files": [change(status="added", deletions=0)]},
    "a program that goes": {"files": [change(), change("src/nn/tools/line_count/old_count.py", status="removed", additions=0)]},
    "a renamed program": {"files": [change(status="renamed", previous="src/nn/tools/line_count/count.py")]},
    "a program that deletes its own temporary files": {"files": [change(before=OWN_TEMPORARY_FILES, after=OWN_TEMPORARY_FILES)]},
    "curly quotes, upper case": {
        "body": "SHORT WAY: \u201cfix the typo\u201d",
        "reviews": [claudes("SHORT WAY: \u201cfix the typo\u201d")],
    },
}


@pytest.mark.parametrize("why", GOOD)
def test_a_small_exact_change_merges_with_claudes_approval_alone(tmp_path, why):
    gh = ShortWayGh()
    gh.put(7, **GOOD[why])
    result = merge(gh)
    assert result.output_state == "merged" and gh.merged == [7], result.reasons
    assert any("external_benchmarks_manager" in warning for warning in result.warnings)
    [line] = read_log(tmp_path)
    assert line["went_short_way"] is True and line["code_lines"] == (30 if why == "30 lines in two programs" else line["code_lines"])


WITHOUT_THE_LINE = {  # Claude's review didn't see the quote
    "approved before it was asked for": {"reviews": [claudes("")]},
    "another quote since the approval": {"reviews": [claudes(LINE.replace("typo", "bug"))]},
    "the line only in a review of an older commit": {"reviews": [claudes(head=OLD_HEAD, at="2026-12-08T09:00:00Z"), claudes("")]},
    "the line only in someone else's review": {"reviews": [claudes(""), review("mac-claude", "COMMENTED", body=LINE)]},
}
NOT_GOOD = WITHOUT_THE_LINE | {
    "no line with a quote": {"body": "Fixes a typo."},
    "no description": {"body": None},
    "nothing in the quote": {"body": 'Short way: "..."', "reviews": [claudes('Short way: "..."')]},
    "not at the start of a line": {"body": f"It goes the {LINE}"},
    "codex commented on an older commit": {"reviews": [claudes(), review("nn-codex", "COMMENTED", commit=OLD_HEAD)]},
    "agy's request was dismissed": {"reviews": [claudes(), review("nn-agy", "DISMISSED")]},
    "31 lines": {"files": [change(additions=16, deletions=15)]},
    "31 lines in two programs": {"files": [change(additions=16, deletions=0), change("src/nn/tools/line_count/page.js", additions=0, deletions=15)]},
    "31 lines in a program named almost like a test": {"files": [change("src/nn/tools/line_count/contests/line_count_test.py", additions=31, deletions=0)]},
    "only a test": {"files": [change("src/nn/tools/line_count/tests/line_count__test.py")]},
    "a file of another kind": {"files": [change(), change("src/nn/tools/line_count/limits.json")]},
    "a risky place": {"files": [change("src/nn/design_to_main/merge/line_count.py")]},
    "code that the merge program imports": {"files": [change("src/nn/common/project_settings__common.py")]},
    "code that several programs use": {"files": [change("src/nn/pinfo/doc_header__common.py")]},
    "rules that the merge gate loads by name": {"files": [change("src/nn/pinfo/directory_structure/path_rules/path_rules.py")]},
    "a program of nn_gdocs": {
        "files": [change("src/nn/tools/gdocs_tools/nn_gdocs/src/nn_gdocs/google_docs_client.py")],
        "comments": [nn_gdocs_result(sha=head_of(7))],
    },
    "a program that changes pages": {"files": [change("src/nn/pinfo/docs_system/page_change/page_change.py")]},
    "a program that pushes": {"files": [change("src/nn/operations/maintenance/mac_files_push/mac_files_push.py")]},
    "a test in a risky place": {"files": [change(), change("src/nn/design_to_main/merge/tests/line_count__test.py")]},
    "a conftest.py": {"files": [change(), change("src/nn/tools/line_count/tests/conftest.py")]},
    "moved out of a risky place": {"files": [change(status="renamed", previous="src/nn/operations/backup/line_count.py")]},
    "a page": {"files": [change(), change("src/nn/tools/line_count/docs/line_count__notes.md")]},
    "a risky call is new": {"files": [change(after="shutil.rmtree(folder)\n")]},
    "it ends a tmux session": {"files": [change(after='run(["tmux", "kill-session", "-t", name])\n')]},
    "a risky call goes": {"files": [change(before="path.unlink()\n")]},
    "it deletes its own temporary file and another": {"files": [change(after=f"{OWN_TEMPORARY_FILES}path.unlink()\n")]},
    "it deletes a file whose name only begins like a temporary one's": {"files": [change(after="template.unlink()\n")]},
    "all-tests is missing": {"checks": [run("lint-and-test")]},
    "all-tests was skipped": {"checks": [run("lint-and-test"), all_tests("skipped")]},
    "all-tests was skipped after it passed": {"checks": [run("lint-and-test"), all_tests(run_id=2), all_tests("skipped", run_id=3)]},
    "all-tests failed": {"checks": [run("lint-and-test"), all_tests("failure")]},
    "all-tests still runs": {"checks": [run("lint-and-test"), all_tests(None)]},
}


@pytest.mark.parametrize("why", NOT_GOOD)
def test_any_other_change_needs_the_second_approval(why):
    gh = ShortWayGh()
    gh.put(7, **NOT_GOOD[why])
    result = merge(gh)
    assert_needs_the_second_approval(gh, result, more_reasons=2 if why in ("all-tests failed", "all-tests still runs") else 1)
    if why in WITHOUT_THE_LINE:  # a new review is enough, and its reader must know how to get it
        assert any(LINE in reason and RUN_REVIEWS in reason for reason in result.reasons), result.reasons


# Imports these modules, and every module of those that are packages, and prints which files of NN that loaded: LOAD MODULE ...
LOAD = """
import contextlib, importlib, io, pkgutil, sys
names, sys.argv = sys.argv[1:], ["program", "--help"]
files = set()
with contextlib.redirect_stdout(io.StringIO()):
    for name in names:
        package = importlib.import_module(name)
        for module in pkgutil.iter_modules(getattr(package, "__path__", []), name + "."):
            if not module.ispkg:
                with contextlib.suppress(SystemExit):  # a __main__ that runs even when it is only imported shows its help
                    importlib.import_module(module.name)
for name, module in list(sys.modules.items()):
    if name.split(".")[0] == "nn" and getattr(module, "__file__", None):
        print(module.__file__)
"""


def test_no_file_that_the_merge_gate_loads_can_go_the_short_way():
    """Otherwise Claude's approval alone could change what decides about the next merge."""
    root = Path(blockers.__file__).parents[5]
    launcher = (root / "src/nn/design_to_main/merge/merge_gate/merge_gate_launch.py").read_text()
    tools = set(re.findall(r"""["'](nn(?:\.\w+)+)["']""", launcher))
    settings = json.loads((root / "project_settings.json").read_text())
    commands = [command for _, command in (*settings["checks"], *settings["tests"])]
    checks = {module for command in commands for module in re.findall(r"-m (nn(?:\.\w+)+)", command)}
    rules = {rule_set.module for rule_set in RULE_SETS if "merge" in rule_set.callers}  # loaded by name, only when they run
    assert {"nn.design_to_main.merge.pull_request_merge", "nn.design_to_main.code_review.pull_request_needed_reviews"} <= tools
    # These full names also make affected_tests_run choose this test when one of the three changes.
    assert {"nn.tools.changed_files_check", "nn.test_systems.affected_tests_run", "nn.pinfo.docs_system.docs_export"} <= checks and rules
    command = [sys.executable, "-c", LOAD, *sorted(tools | checks | rules)]
    run = subprocess.run(command, check=False, capture_output=True, text=True, timeout=60, cwd=root)
    assert run.returncode == 0, run.stderr[-500:]
    loaded = {str(Path(file).relative_to(root)) for file in run.stdout.split()}
    assert {"src/nn/pinfo/doc_header__common.py", "src/nn/design_to_main/merge/pull_request_merge/pull_request_merge.py"} <= loaded
    may_go = sorted(path for path in loaded if not find_change_disqualifications((ChangedFile(path, 1),)))
    assert may_go == [], f"add these files to RISKY_PLACES in short_way__common, because the merge gate loads them: {may_go}"


@pytest.mark.parametrize("unreadable", ["trial", "the program's text", "more PRs", "more files"])
@pytest.mark.parametrize("error", [GhError("gh: Bad Gateway (HTTP 502)"), GhTimeoutError("timed out")])
def test_what_cannot_be_read_never_helps_and_is_no_error(unreadable, error):
    earlier = merged_change(100)
    gh = ShortWayGh(7, trial=[earlier])
    if unreadable == "more PRs":
        gh.has_more_prs = True
    elif unreadable == "more files":
        earlier["files"]["pageInfo"]["hasNextPage"] = True
    else:
        gh.trouble = {"trial" if unreadable == "trial" else "contents/src": error}
    assert_needs_the_second_approval(gh, merge(gh))


def many(count, **about):
    return [merged_change(number, **about) for number in range(100, 100 + count)]


def read(changes, **about):
    return [*changes, batch_of(changes, **about)]


OLD = merged_change(164, hours=25)
FAULTS = ("short_way_fault", "short_way_second_fault")
OPEN_TO_ALL = {
    "2 faults": [merged_change(100, labels=FAULTS)],
    "a third fault on a change with two approvals": [
        merged_change(100, labels=FAULTS),
        merged_change(101, labels=FAULTS[:1], reviews=[("nn-codex", "APPROVED", head_of(101))]),
    ],
    "19 merged": read(many(19)),
    "9 unread": many(9),
    "199 unread lines": [*many(6, lines=30), merged_change(200, lines=19)],
    "unread for 23 hours": [merged_change(100, hours=23)],
    "an old one that was read": read([OLD]),
    "an old one read by agy, who asks for changes, on a closed PR": read([OLD], reviews=[("nn-agy", "CHANGES_REQUESTED")], state="CLOSED"),
    "an old one that codex approved": [merged_change(164, hours=25, reviews=[("nn-codex", "APPROVED", head_of(164))])],
    "an old one that never merged": [merged_change(164, hours=25, merged=False)],
}
CLOSED_TO_ALL = {
    "3 faults on two changes": [merged_change(100, labels=FAULTS), merged_change(101, labels=FAULTS[:1])],
    "20 merged": read(many(20)),
    "10 unread": many(10),
    "200 unread lines": [*many(6, lines=30), merged_change(200, lines=20)],
    "unread for 25 hours": [OLD],
    "codex approved only an older commit": [merged_change(164, hours=25, reviews=[("nn-codex", "APPROVED", OLD_HEAD)])],
    "a batch without a review": read([OLD], reviews=[]),
    "a batch that only Claude reviewed": read([OLD], reviews=[("nn-review1", "APPROVED")]),
    "a batch with a new commit": read([OLD], reviews=[("nn-codex", "APPROVED", OLD_HEAD)]),
    "a batch without one of its files": read([OLD], leave_out=["src/nn/tools/line_count/part_164.py"]),
    "a batch that names it in another line": read([OLD], line="Short way batch: 1641\nNot in it: 164"),
    "a batch that names 1641": read([OLD], line="Short way batch: 1641, 16"),
}


@pytest.mark.parametrize(("why", "is_closed"), [*((why, False) for why in OPEN_TO_ALL), *((why, True) for why in CLOSED_TO_ALL)])
def test_the_short_way_closes_at_its_limits(why, is_closed):
    gh = ShortWayGh(7, trial=(CLOSED_TO_ALL if is_closed else OPEN_TO_ALL)[why])
    result = merge(gh, dry_run=True)
    if is_closed:
        assert_needs_the_second_approval(gh, result)
    else:
        assert result.output_state == "merged", result.reasons


@pytest.mark.parametrize(
    ("changes", "named"),
    [
        ({"draft": True}, "draft"),
        ({"checks": [run("lint-and-test", "failure"), all_tests()]}, "lint-and-test"),
        ({"reviews": [claudes(), review("mac-codex", "CHANGES_REQUESTED")]}, "mac-codex"),
        ({"reviews": [review(BOT, "COMMENTED", body=LINE)]}, BOT),
    ],
)
def test_a_pr_on_the_short_way_needs_everything_else(changes, named):
    gh = ShortWayGh()
    gh.put(7, **changes)
    result = merge(gh)
    assert result.output_state == "blocked" and gh.merge_calls == [], result
    assert any(named in reason for reason in result.reasons), result.reasons


def test_without_the_label_nothing_changes():
    gh = ShortWayGh()
    gh.put(7, labels=["a label"])
    result = merge(gh)
    assert_needs_the_second_approval(gh, result, more_reasons=0)
    assert not gh.is_trial_read()


def test_in_another_repo_the_label_does_not_help():
    fake = ShortWayGh(7)

    def gh(args, env):
        return fake([arg.replace("nedsnodes/wiki", REPO).replace("name=wiki", "name=NN") for arg in args], env).replace(REPO, "nedsnodes/wiki")

    result = merge_pull_request("nedsnodes/wiki", 7, "merge-token", gh=gh)
    assert result.output_state == "blocked" and fake.merge_calls == [], result.reasons


def test_with_the_second_approval_a_pr_with_the_label_merges_like_any_other(tmp_path):
    gh = ShortWayGh(trial=many(20))
    gh.trouble = {"trial": GhError("(HTTP 502)")}
    gh.put(7, files=[change("src/nn/design_to_main/merge/line_count.py", additions=300)], body=None, reviews=[claudes(""), review("nn-codex", "APPROVED")])
    result = merge(gh)
    assert result.output_state == "merged" and result.warnings == [], result.reasons
    assert [(line["went_short_way"], line["code_lines"]) for line in read_log(tmp_path)] == [(False, 302)]


@pytest.mark.parametrize(
    ("checks", "blocked_by"),
    [
        ([run("lint-and-test"), all_tests("skipped")], None),
        ([all_tests("skipped")], "check"),
        ([run("lint-and-test"), all_tests("failure")], "failure"),
        ([run("lint-and-test"), all_tests("skipped", run_id=2), all_tests(None, run_id=3)], "in_progress"),
    ],
)
def test_only_a_skipped_all_tests_is_as_if_it_were_not_there(checks, blocked_by):
    """In a PR without the label, GitHub always skips it."""
    gh = ShortWayGh()
    gh.put(7, labels=[], checks=checks, reviews=[claudes(""), review("nn-codex", "APPROVED")])
    result = merge(gh)
    assert result.output_state == ("blocked" if blocked_by else "merged"), result.reasons
    if blocked_by:
        assert len(result.reasons) == 1 and blocked_by in result.reasons[0], result.reasons


@pytest.mark.parametrize("repo", [REPO, "nedsnodes/wiki"])
def test_a_batch_is_never_merged(repo):
    """Its changes are on main already."""
    fake = ShortWayGh()
    fake.put(7, labels=["short_way_batch"], reviews=[claudes(""), review("nn-codex", "APPROVED")])

    def gh(args, env):
        return fake([arg.replace(repo, REPO) for arg in args], env).replace(REPO, repo)

    result = merge_pull_request(repo, 7, "merge-token", gh=gh)
    assert result.output_state == "blocked" and fake.merge_calls == [] and "short_way_batch" in " ".join(result.reasons), result


@pytest.mark.parametrize("shows_merges", [False, True])
@pytest.mark.parametrize(
    ("unread", "second_approval", "merged"),
    [
        (many(8), False, [7, 8]),
        (many(9), False, [7]),
        (many(9), True, [7, 8]),  # then PR 7 doesn't go the short way, and doesn't count
        ([*many(6, lines=30), merged_change(200, lines=15)], False, [7]),
    ],
)
def test_the_limits_hold_before_each_merge_of_a_group(tmp_path, unread, second_approval, merged, shows_merges):
    """GitHub may show a merge a moment late."""
    gh = ShortWayGh(8, trial=unread)
    gh.put(7, reviews=[claudes(), review("nn-codex", "APPROVED")] if second_approval else None)
    gh.shows_merges = shows_merges
    note = tmp_path / ".local/state/pull_request_merge/nedsnodes-NN.waiting/8.json"
    note.parent.mkdir(parents=True)
    about = {"number": 8, "head": head_of(8), "base": "main", "state": "waiting", "group": [], "merged_sha": None, "problem": ""}
    note.write_text(json.dumps(about))
    with note.open("a") as run_of_8:
        fcntl.flock(run_of_8, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = merge(gh)
    assert result.output_state == "merged" and result.group == [7, 8], result
    assert gh.merged == gh.merge_calls == merged
    assert json.loads(note.read_text())["state"] == ("merged" if 8 in merged else "waiting")


def test_each_real_run_for_a_pr_with_the_label_leaves_a_log_line(tmp_path):
    gh = ShortWayGh(7, 8)
    merge(gh, dry_run=True)
    gh.put(9, labels=[])
    merge(gh, number=9)
    assert read_log(tmp_path) == []
    gh.put(7, checks=[run("lint-and-test")])
    blocked = merge(gh)
    gh.merge_errors[8] = [GhError(f"gh: Forbidden {'x' * 300} (HTTP 403)")]
    refused = merge(gh, number=8)
    assert max(len(reason) for reason in refused.reasons) > 300
    gh.put(7)
    merged = merge(gh)
    lines = read_log(tmp_path)
    assert [line["output_state"] for line in lines] == ["blocked", "error", "merged"]
    for line, result in zip(lines, (blocked, refused, merged), strict=True):
        assert all(line[name] == getattr(result, name) for name in ("repo", "number", "merged_sha"))
        assert line["reasons"] == [reason[:300] for reason in result.reasons]
        assert line["head"] == head_of(result.number) and line["code_lines"] == 5
        assert datetime.fromisoformat(line["time"]).utcoffset() is not None
    last = lines[-1]
    assert last["merged_sha"] == merged_sha_of(7) and last["approved_at"] == {BOT: "2026-12-08T10:00:00Z"}
    fields = ("name", "conclusion", "started_at", "completed_at", "html_url")
    expected = [{name: one[name] for name in fields} for one in (run("lint-and-test"), all_tests())]
    assert sorted(last["checks"], key=lambda one: one["name"]) == sorted(expected, key=lambda one: one["name"])


def test_a_log_that_cannot_be_written_is_only_a_warning(tmp_path):
    (tmp_path / ".local/state/NN_logs/design_to_main/merge/short_way.jsonl").mkdir(parents=True)
    result = merge(ShortWayGh(7))
    assert result.output_state == "merged" and result.changed is True and result.merged_sha == merged_sha_of(7)
    assert any("short_way.jsonl" in warning for warning in result.warnings), result.warnings


# Merges PR 7 with fakes, and sends itself SIGTERM when the short way first asks GitHub for something: STOPPED_RUN PART_OF_THE_CALL
STOPPED_RUN = """
import os, signal, sys
from types import SimpleNamespace
from nn.design_to_main.merge.pull_request_merge import pull_request_merge as node
from nn.design_to_main.merge.pull_request_merge.tests.pull_request_merge_short_way__test import ShortWayGh

gh, stops = ShortWayGh(7), []

def ask(args, env):
    if not stops and any(sys.argv[1] in arg for arg in args):
        stops.append(args)
        print("stopped here", file=sys.stderr)
        os.kill(os.getpid(), signal.SIGTERM)
    return gh(args, env)

signal.signal(signal.SIGTERM, node.stop_merge_on_sigterm)
sys.exit(node.run_pull_request_merge_cli(["nedsnodes/NN", "7", "--app", "nn-merge"], gh=ask, mint_token=lambda *_: SimpleNamespace(token="t")))
"""


@pytest.mark.parametrize("call", ["query=query", "contents/src/"])
def test_a_stop_while_the_short_way_asks_github_is_no_refusal(tmp_path, call):
    command = [sys.executable, "-c", STOPPED_RUN, call]
    run = subprocess.run(command, check=False, capture_output=True, text=True, timeout=30, env=os.environ | {"HOME": str(tmp_path)})
    assert "stopped here" in run.stderr, run.stderr
    output = json.loads(run.stdout)
    assert (run.returncode, output["output_state"], output["changed"]) == (2, "error", False), output
    assert "stopped" in " ".join(output["reasons"]) and read_log(tmp_path) == []


def run_check(capsys, gh, *arguments):
    code = short_way_check.main(list(arguments), gh=gh)
    output = json.loads(capsys.readouterr().out)
    assert gh.merge_calls == [] and not any(set(args) & {"PUT", "POST", "PATCH", "DELETE"} for args, _ in gh.calls)
    may_go = {one["number"]: one["may_go_short_way"] for one in output["pull_requests"]}
    return code, output, may_go


def test_short_way_check_says_which_prs_may_go_the_short_way(capsys):
    """Its author runs it before the reviews and all-tests."""
    gh = ShortWayGh()
    gh.put(7, reviews=[], checks=[])
    gh.put(8, reviews=[], checks=[], files=[change(additions=29)])
    gh.put(9, reviews=[], checks=[], labels=[])
    code, output, may_go = run_check(capsys, gh, "7")
    assert (code, output["output_state"], output["past"], output["reasons"], may_go) == (0, "all_may_go_short_way", False, [], {7: True})
    code, output, may_go = run_check(capsys, gh, "7", "8", "9")
    assert (code, output["output_state"], may_go) == (1, "not_all_may_go_short_way", {7: True, 8: False, 9: False})
    assert [(one["code_lines"], bool(one["reasons"])) for one in output["pull_requests"]] == [(5, False), (31, True), (5, True)]
    gh.trial = many(10)
    code, output, may_go = run_check(capsys, gh, "7")
    assert (code, may_go) == (1, {7: False}) and output["reasons"]
    gh.trouble = {"trial": GhError("gh: Bad Gateway (HTTP 502)")}
    code, output, may_go = run_check(capsys, gh, "7")
    assert (code, output["output_state"], may_go) == (2, "error", {}) and output["reasons"]


def test_short_way_check_past_looks_only_at_the_changed_files_of_merged_prs(capsys):
    gh = ShortWayGh(trial=many(20))
    reviews = [claudes(""), review("nn-codex", "APPROVED")]
    for number, lines in ((7, 5), (8, 31), (9, 5)):
        gh.put(number, labels=[], body=None, reviews=reviews, files=[change(additions=lines, deletions=0)])
    gh.set_merged(7)
    gh.set_merged(8)
    code, output, may_go = run_check(capsys, gh, "7", "--past")
    assert (code, output["past"], may_go) == (0, True, {7: True}), output
    code, _, may_go = run_check(capsys, gh, "7", "8", "9", "--past")
    assert (code, may_go) == (1, {7: True, 8: False, 9: False})


@pytest.mark.parametrize("number", ["0", "-7"])
def test_short_way_check_refuses_a_number_that_is_not_positive(capsys, number):
    gh = ShortWayGh(7)
    with pytest.raises(SystemExit) as stopped:
        short_way_check.main(["7", number], gh=gh)
    shown = capsys.readouterr()
    assert (stopped.value.code, shown.out, gh.calls) == (2, "", []) and "usage" in shown.err


def test_short_way_check_runs_as_a_module():
    command = [sys.executable, "-m", "nn.design_to_main.merge.short_way_check", "--help"]
    shown = subprocess.run(command, check=False, capture_output=True, text=True, timeout=30, env=dict(os.environ))
    assert shown.returncode == 0 and "--past" in shown.stdout
