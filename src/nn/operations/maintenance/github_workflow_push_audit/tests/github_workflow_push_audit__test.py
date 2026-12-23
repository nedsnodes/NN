import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.operations.maintenance.github_workflow_push_audit.github_workflow_push_audit import (
    AuditPaths,
    find_tree_change_problems,
    has_marker_approval,
    run_github_workflow_push_audit_cli,
)

# Real GitHub records (trimmed trees) of the first two pull_request_workflow_push runs and code_review_manager's
# announced wf-test branches, 2026-12-10.
FIXTURES = json.loads(Path(__file__).with_name("github_workflow_push_audit__fixtures.json").read_text())
NN_PUSH = ("nedsnodes/NN", "0326f423a2cf2ec2c23e0da590bcd821e915f6de", "35496ae21802269ca1792276d61bd36a8411f6b6", 114, "code-review-manager/workflow-push")
GDOCS_PUSH = ("nedsnodes/nn-gdocs", "7f9c9876ead833f199e208805b4b0357d69a629f", "a717baf573a5c4ce631ef6c17282b7a1275e4fb2", 52, "code-review-manager/ci")
NOW = datetime(2026, 12, 11, 1, 0, tzinfo=UTC)


def _marker_review(sha, state="DISMISSED", login="nn-review1[bot]", kind="Bot", verdict="approve"):
    body = f"Looks fine.\n<!-- pull_request_mini_agent_review sha={sha} base=main verdict={verdict} -->"
    return {
        "id": 1,
        "user": {"login": login, "type": kind},
        "state": state,
        "body": body,
        "commit_id": sha,
        "author_association": "NONE",
        "submitted_at": "2026-12-10T23:34:24Z",
    }


def _agy_review(sha, state="DISMISSED", at="2026-12-10T23:37:19Z", review_id=2, login="nn-agy"):
    return {
        "id": review_id,
        "user": {"login": login, "type": "User"},
        "state": state,
        "body": "",
        "commit_id": sha,
        "author_association": "MEMBER",
        "submitted_at": at,
    }


def _dismissals(*review_ids, state="approved"):
    return [{"event": "commented"}] + [{"event": "review_dismissed", "dismissed_review": {"review_id": i, "state": state}} for i in review_ids]


class _GitHub:
    """Fake gh api over the fixtures; every call is recorded. fail names a path prefix that errors."""

    def __init__(self, commits=None, activity=None, fail=None):
        self.commits = json.loads(json.dumps(commits or FIXTURES["commits"]))
        self.activity = activity if activity is not None else FIXTURES["activity"]
        self.pulls = {
            after: [{"number": n, "user": {"login": "nn-claude"}, "head": {"ref": ref, "repo": {"full_name": repo}}, "base": {"ref": "main"}}]
            for repo, _, after, n, ref in (NN_PUSH, GDOCS_PUSH)
        }
        self.reviews = {(repo, n): [_marker_review(before), _agy_review(before)] for repo, before, _, n, _ in (NN_PUSH, GDOCS_PUSH)}
        self.timeline = {(repo, n): _dismissals(1, 2) for repo, _, _, n, _ in (NN_PUSH, GDOCS_PUSH)}
        self.fail, self.calls, self.post_returncode, self.post_stdout = fail, [], 0, "{}"

    def __call__(self, argv, **kwargs):
        self.calls.append([*argv, *filter(None, [kwargs.get("input")])])  # a message's text comes on stdin
        if argv[0] != "gh":
            return subprocess.CompletedProcess(argv, self.post_returncode, stdout=self.post_stdout, stderr="quota" if self.post_returncode else "")
        path = argv[-1]
        if self.fail and path.startswith(self.fail):
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="HTTP 502")
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(self._answer(path, "--paginate" in argv)), stderr="")

    def _answer(self, path, paginated):
        parts = path.split("?")[0].split("/")
        if parts[0] == "orgs":
            answer = [{"full_name": name} for name in ("nedsnodes/NN", "nedsnodes/nn-gdocs", "nedsnodes/nn-canary")]
        elif parts[3] == "activity":
            answer = self.activity.get("/".join(parts[1:3]), [])
        elif parts[3:5] == ["git", "commits"]:
            commit = self.commits["/".join(parts[1:3]) + "@" + parts[5]]
            return {"tree": {"sha": "/".join(parts[1:3]) + "@" + parts[5]}, "parents": [{"sha": p} for p in commit["parents"]]}
        elif parts[3:5] == ["git", "trees"]:
            commit = self.commits[path.split("git/trees/")[1].split("?")[0]]
            return {"truncated": commit.get("truncated", False), "tree": [{"path": p, "sha": s, "type": "blob"} for p, s in commit["blobs"].items()]}
        elif parts[3] == "commits":
            return self.pulls.get(parts[4], [])
        elif parts[3] == "issues":
            answer = self.timeline.get(("/".join(parts[1:3]), int(parts[4])), [])
        elif parts[3] == "pulls":
            answer = self.reviews.get(("/".join(parts[1:3]), int(parts[4])), [])
        else:
            raise AssertionError(path)
        return [answer] if paginated else answer


def _paths(tmp_path, logged=(NN_PUSH, GDOCS_PUSH), at=NOW - timedelta(hours=2)):
    paths = AuditPaths(home=tmp_path)
    paths.push_log.parent.mkdir(parents=True)
    lines = [
        {"at": at.isoformat(), "output_state": "pushed", "dry_run": False, "changed": True, "repo": r, "number": n, "reviewed_head": b, "pushed_head": a}
        for r, b, a, n, _ in logged
    ]
    lines.append(
        {
            "at": at.isoformat(),
            "output_state": "blocked",
            "dry_run": False,
            "changed": False,
            "repo": "nedsnodes/NN",
            "number": 9,
            "reviewed_head": "x",
            "pushed_head": None,
        }
    )
    paths.push_log.write_text("".join(json.dumps(line) + "\n" for line in lines))
    return paths


def _run(paths, github, argv=(), now=NOW):
    code = run_github_workflow_push_audit_cli(list(argv), paths=paths, run=github, now=lambda: now)
    return code


def _out(capsys):
    return json.loads(capsys.readouterr().out)


def test_the_real_workflow_pushes_pass_and_the_wf_test_branches_flag(tmp_path, capsys):
    code = _run(_paths(tmp_path), _GitHub())
    out = _out(capsys)
    assert (code, out["output_state"]) == (1, "flagged")
    assert out["checked_pushes"] == ["nedsnodes/NN@35496ae", "nedsnodes/nn-gdocs@a717baf"]
    assert [(f["kind"], f["activity_type"], f["ref"]) for f in out["flags"]] == [
        ("nn_tools_activity_unexpected", "branch_creation", "refs/heads/code-review-manager/wf-test-head"),
        ("nn_tools_activity_unexpected", "branch_creation", "refs/heads/code-review-manager/wf-test-base"),
        ("nn_tools_activity_unexpected", "branch_deletion", "refs/heads/code-review-manager/wf-test-head"),
        ("nn_tools_activity_unexpected", "branch_deletion", "refs/heads/code-review-manager/wf-test-base"),
    ]
    assert "Only pull_request_workflow_push may use nn-tools" in out["reasons"][0] and "says why in a message" in out["reasons"][0]


def test_only_pushes_clean_when_nothing_else_happened(tmp_path, capsys):
    activity = {repo: [a for a in acts if a["activity_type"] == "push"] for repo, acts in FIXTURES["activity"].items()}
    code = _run(_paths(tmp_path), _GitHub(activity=activity))
    out = _out(capsys)
    assert (code, out["output_state"], out["flags"]) == (0, "clean", [])
    assert out["repos"] == ["nedsnodes/NN", "nedsnodes/nn-canary", "nedsnodes/nn-gdocs"]  # every org repository is read


def _push_only(repo_push):
    repo, before, after, _, ref = repo_push
    return {repo: [{"id": 1, "activity_type": "push", "ref": f"refs/heads/{ref}", "before": before, "after": after, "timestamp": "2026-12-10T23:39:52Z"}]}


def test_a_valid_push_with_no_log_line_is_flagged_as_unlogged(tmp_path, capsys):
    code = _run(_paths(tmp_path, logged=()), _GitHub(activity=_push_only(NN_PUSH)))
    out = _out(capsys)
    assert code == 1 and [f["kind"] for f in out["flags"]] == ["nn_tools_push_unlogged"]
    assert "has no line for it" in out["reasons"][0]


def test_a_log_line_with_no_push_on_github_is_flagged_only_inside_the_window(tmp_path, capsys):
    github = _GitHub(activity={})
    assert _run(_paths(tmp_path, logged=(NN_PUSH,)), github) == 1
    out = _out(capsys)
    assert [(f["kind"], f["pull_request"]) for f in out["flags"]] == [("workflow_push_log_unmatched", 114)]
    assert "GitHub shows no such nn-tools push" in out["reasons"][0]
    for age in (timedelta(minutes=5), timedelta(days=8)):  # too new to show, or already out of the week read
        assert _run(_paths(tmp_path / str(age), logged=(NN_PUSH,), at=NOW - age), _GitHub(activity={})) == 0
        capsys.readouterr()


def test_a_push_that_changes_more_than_the_move_is_unverified(tmp_path, capsys):
    github = _GitHub(activity=_push_only(GDOCS_PUSH))
    github.commits[f"nedsnodes/nn-gdocs@{GDOCS_PUSH[2]}"]["blobs"]["src/extra.py"] = "abc"
    assert _run(_paths(tmp_path, logged=(GDOCS_PUSH,)), github) == 1
    out = _out(capsys)
    assert [f["kind"] for f in out["flags"]] == ["nn_tools_push_unverified"]
    assert "src/extra.py changed outside the workflow folders" in out["reasons"][0] and "code_review_manager: check" in out["reasons"][0]


def test_a_push_with_another_parent_is_unverified(tmp_path, capsys):
    github = _GitHub(activity=_push_only(GDOCS_PUSH))
    github.commits[f"nedsnodes/nn-gdocs@{GDOCS_PUSH[2]}"]["parents"] = ["f" * 40]
    _run(_paths(tmp_path), github)
    assert "parents are ['fffffff'], not just 7f9c987" in _out(capsys)["reasons"][0]


def test_a_push_to_a_branch_with_no_pr_is_unverified(tmp_path, capsys):
    github = _GitHub(activity=_push_only(GDOCS_PUSH))
    github.pulls = {}
    _run(_paths(tmp_path), github)
    out = _out(capsys)
    assert out["flags"][0]["pull_request"] is None and "no PR in nedsnodes/nn-gdocs has code-review-manager/ci as its head" in out["reasons"][0]


@pytest.mark.parametrize(
    "review",
    [
        _marker_review(GDOCS_PUSH[1], login="nn-agy", kind="User"),  # a marker anyone else wrote
        _marker_review(GDOCS_PUSH[1], kind="User"),  # a user account named like the App
        _marker_review(GDOCS_PUSH[1], verdict="request_changes"),
        _marker_review(GDOCS_PUSH[2]),  # approves the pushed commit, not the reviewed one
        _marker_review(GDOCS_PUSH[1], state="COMMENTED"),
    ],
)
def test_a_push_without_nn_review1s_marker_approval_of_before_is_unverified(tmp_path, capsys, review):
    github = _GitHub(activity=_push_only(GDOCS_PUSH))
    github.reviews = {("nedsnodes/nn-gdocs", 52): [review, _agy_review(GDOCS_PUSH[1])]}
    assert _run(_paths(tmp_path), github) == 1
    assert "nn-review1[bot] never approved 7f9c987 on PR 52" in _out(capsys)["reasons"][0]


AFTER_PUSH = "2026-12-10T23:40:00Z"  # _push_only's push is at 23:39:52Z


@pytest.mark.parametrize(
    ("agy_reviews", "dismissals"),
    [
        ([], _dismissals(1)),  # nn-review1 alone, as a hand push after only its review would be
        ([_agy_review(GDOCS_PUSH[1])], _dismissals(1, 2, state="changes_requested")),  # dismissed from a change request
        ([_agy_review(GDOCS_PUSH[1])], _dismissals(1)),  # dismissed, but the timeline doesn't say from what
        ([_agy_review(GDOCS_PUSH[1], "APPROVED", at="2026-12-10T23:37:00Z"), _agy_review(GDOCS_PUSH[1], "CHANGES_REQUESTED", review_id=3)], []),
        ([_agy_review("e" * 40, "APPROVED")], []),  # approves another commit
        ([_agy_review(GDOCS_PUSH[1], "APPROVED", at=AFTER_PUSH)], []),  # only after the push
        ([_agy_review(GDOCS_PUSH[1], "APPROVED", login="nn-claude")], []),  # not another model family
        ([{**_agy_review(GDOCS_PUSH[1], "APPROVED"), "author_association": "NONE"}], []),  # an outside account named like the agent
    ],
)
def test_a_push_without_another_model_familys_approval_of_before_is_unverified(tmp_path, capsys, agy_reviews, dismissals):
    github = _GitHub(activity=_push_only(GDOCS_PUSH))
    github.reviews = {("nedsnodes/nn-gdocs", 52): [_marker_review(GDOCS_PUSH[1]), *agy_reviews]}
    github.timeline = {("nedsnodes/nn-gdocs", 52): dismissals}
    assert _run(_paths(tmp_path, logged=(GDOCS_PUSH,)), github) == 1
    out = _out(capsys)
    assert [f["kind"] for f in out["flags"]] == ["nn_tools_push_unverified"]
    assert "no approval of 7f9c987 from another model family (nn-agy or nn-codex) on PR 52" in out["reasons"][0]


def test_the_pr_authors_own_approval_is_not_another_familys(tmp_path, capsys):
    github = _GitHub(activity=_push_only(GDOCS_PUSH))
    github.pulls[GDOCS_PUSH[2]][0]["user"]["login"] = "nn-agy"
    assert _run(_paths(tmp_path), github) == 1
    assert "from another model family" in _out(capsys)["reasons"][0]


def test_a_standing_approval_passes_without_reading_the_timeline(tmp_path, capsys):
    github = _GitHub(activity=_push_only(GDOCS_PUSH))
    github.reviews = {("nedsnodes/nn-gdocs", 52): [_marker_review(GDOCS_PUSH[1]), _agy_review(GDOCS_PUSH[1], "APPROVED", login="nn-codex")]}
    assert _run(_paths(tmp_path, logged=(GDOCS_PUSH,)), github) == 0
    assert _out(capsys)["output_state"] == "clean" and not [c for c in github.calls if "/timeline" in c[-1]]


def test_a_marker_approval_counts_whether_approved_or_dismissed():
    sha = "a" * 40
    assert has_marker_approval([_marker_review(sha, state="APPROVED")], sha, "main")
    assert has_marker_approval([_marker_review(sha, state="DISMISSED")], sha, "main")
    assert not has_marker_approval([_marker_review(sha)], sha, "other-base")


@pytest.mark.parametrize(
    ("before", "after", "problem"),
    [
        ({".github/workflows-staged/ci.yml": "1"}, {".github/workflows/ci.yml": "1"}, None),  # added
        ({".github/workflows-staged/ci.yml": "2", ".github/workflows/ci.yml": "1"}, {".github/workflows/ci.yml": "2"}, None),  # replaced
        ({".github/workflows-staged/ci.yml": "1"}, {".github/workflows/ci.yml": "9"}, "isn't the staged .github/workflows-staged/ci.yml byte for byte"),
        (
            {".github/workflows-staged/a.yml": "1", ".github/workflows-staged/b.yml": "2"},
            {".github/workflows/a.yml": "1", ".github/workflows-staged/b.yml": "2"},
            ".github/workflows-staged/b.yml is still staged",
        ),
        ({".github/workflows-staged/ci.yml": "1"}, {".github/workflows-staged/ci.yml": "3"}, "changed but is still staged"),
        ({".github/workflows/ci.yml": "1"}, {}, "isn't the staged"),  # a workflow deleted
        ({"a": "1"}, {"a": "1"}, "the push changed no file"),
        ({".github/workflows-staged/ci.yml": "1"}, {}, "the push moved no staged workflow"),  # staged file only deleted
    ],
)
def test_tree_change_rules(before, after, problem):
    problems = find_tree_change_problems(before, after)
    assert problems == [] if problem is None else any(problem in p for p in problems), problems


def test_a_truncated_tree_is_an_error_never_clean(tmp_path, capsys):
    github = _GitHub(activity=_push_only(GDOCS_PUSH))
    github.commits[f"nedsnodes/nn-gdocs@{GDOCS_PUSH[2]}"]["truncated"] = True
    assert _run(_paths(tmp_path, logged=(GDOCS_PUSH,)), github) == 2
    out = _out(capsys)
    assert (out["output_state"], out["flags"], out["checked_pushes"]) == ("error", [], [])
    assert "too big for one read (truncated)" in out["reasons"][0] and "nothing there was judged clean" in out["reasons"][0]


def test_an_unreadable_repo_is_a_check_error_that_keeps_the_other_repos_flags(tmp_path, capsys):
    paths = _paths(tmp_path)
    github = _GitHub(fail="repos/nedsnodes/nn-gdocs/git/commits")
    assert _run(paths, github, ["--post-new"]) == 2
    out = _out(capsys)
    assert out["output_state"] == "error" and out["checked_pushes"] == ["nedsnodes/NN@35496ae"]
    assert [f["kind"] for f in out["flags"]] == ["nn_tools_activity_unexpected"] * 4  # nn-gdocs's log line isn't called unmatched
    assert out["reasons"][-1].startswith("nedsnodes/nn-gdocs: gh api repos/nedsnodes/nn-gdocs/git/commits/") and "went unchecked" in out["reasons"][-1]
    (post,) = [call for call in github.calls if call[0] != "gh"]
    assert "(5 new)" in post[-1] and "Check error: nedsnodes/nn-gdocs" in post[-1]
    assert (out["dry_run"], out["changed"], len(out["posted"])) == (False, True, 5)


def test_without_post_new_it_is_a_dry_run_that_changes_nothing(tmp_path, capsys):
    paths = _paths(tmp_path)
    assert _run(paths, _GitHub()) == 1
    out = _out(capsys)
    assert (out["dry_run"], out["changed"], "posted" in out) == (True, False, False) and not paths.seen_file.exists()


def test_an_unreadable_repository_list_exits_2_and_is_posted_once(tmp_path, capsys):
    paths = _paths(tmp_path)
    github = _GitHub(fail="orgs/")
    assert _run(paths, github, ["--post-new"]) == 2
    out = _out(capsys)
    assert "HTTP 502" in out["reasons"][0] and "nothing was judged clean" in out["reasons"][0] and len(out["posted"]) == 1
    (post,) = [call for call in github.calls if call[0] != "gh"]
    assert post[2:7] == [
        "nn.agent_systems.named_agents.send_named_agent_message",
        "--from",
        "github-workflow-push-audit",
        "--to",
        "maintenance_manager,code_review_manager",
    ]
    assert "Check error:" in post[-1]
    github = _GitHub(fail="orgs/")
    _run(paths, github, ["--post-new"], now=NOW + timedelta(hours=1))
    assert [call for call in github.calls if call[0] != "gh"] == [] and _out(capsys)["posted"] == []


def test_post_new_posts_each_flag_once_and_a_failed_post_is_retried(tmp_path, capsys):
    paths = _paths(tmp_path)
    github = _GitHub()
    github.post_returncode = 1
    assert _run(paths, github, ["--post-new"]) == 2
    assert "couldn't post new flags" in _out(capsys)["reasons"][-1] and not paths.seen_file.exists()
    github = _GitHub()
    assert _run(paths, github, ["--post-new"]) == 1
    (post,) = [call for call in github.calls if call[0] != "gh"]
    assert post[-1].startswith("nn-tools GitHub audit (4 new):") and len(_out(capsys)["posted"]) == 4
    github = _GitHub()
    assert _run(paths, github, ["--post-new"], now=NOW + timedelta(hours=1)) == 1
    assert [call for call in github.calls if call[0] != "gh"] == [] and _out(capsys)["posted"] == []


def test_flags_that_code_review_manager_missed_are_posted_again(tmp_path, capsys):
    paths, github = _paths(tmp_path), _GitHub()
    github.post_returncode, github.post_stdout = 1, '{"sent": ["maintenance_manager"], "refused": {"code_review_manager": "it is parked"}}'
    assert _run(paths, github, ["--post-new"]) == 2
    assert "code_review_manager: it is parked" in _out(capsys)["reasons"][-1] and not paths.seen_file.exists()


def test_flags_that_only_code_review_manager_got_are_not_posted_again_and_the_output_warns(tmp_path, capsys):
    paths, github = _paths(tmp_path), _GitHub()
    github.post_returncode, github.post_stdout = 1, '{"sent": ["code_review_manager"]}'
    assert _run(paths, github, ["--post-new"]) == 1
    out = _out(capsys)
    assert len(out["posted"]) == len(json.loads(paths.seen_file.read_text())) == 4
    assert "not every recipient got the new flags" in out["warnings"][0] and "quota" in out["warnings"][0]


@pytest.mark.parametrize(("text", "problem"), [("[]", "is not a JSON object"), ('{"half', "is not valid JSON")])
def test_a_corrupt_seen_file_exits_2_naming_it(tmp_path, capsys, text, problem):
    paths = _paths(tmp_path)
    paths.seen_file.parent.mkdir(parents=True)
    paths.seen_file.write_text(text)
    assert _run(paths, _GitHub(), ["--post-new"]) == 2
    assert f"{paths.seen_file} {problem}" in _out(capsys)["reasons"][-1]


def test_usage_error_exits_2():
    with pytest.raises(SystemExit) as exc:
        run_github_workflow_push_audit_cli(["--nope"])
    assert exc.value.code == 2


def test_running_the_module_directly_says_how_to_run_the_package():
    module = Path(__file__).parents[1] / "github_workflow_push_audit.py"
    done = subprocess.run(["uv", "run", "python", str(module)], capture_output=True, text=True, check=False)
    assert done.returncode == 2 and "python -m nn.operations.maintenance.github_workflow_push_audit" in done.stderr
