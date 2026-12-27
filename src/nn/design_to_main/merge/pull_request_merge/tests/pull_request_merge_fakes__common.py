"""Fake GitHub answers for the tests of pull_request_merge, for PRs that are ready unless a test changes them."""

import json

from nn.design_to_main.merge.pull_request_merge.pull_request_merge import GhError

REPO = "nedsnodes/NN"
HEAD = "a" * 40
MAIN = "b" * 40
PULLS = f"repos/{REPO}/pulls"
DELETE_TOPIC = f"gh api -X DELETE repos/{REPO}/git/refs/heads/claude/topic"


def pr(state="open", draft=False, author="mac-claude", head_repo=REPO):
    return {
        "number": 7,
        "state": state,
        "draft": draft,
        "base": {"ref": "main", "sha": "b" * 40, "repo": {"full_name": REPO}},
        "user": {"login": author},
        "head": {"sha": HEAD, "ref": "claude/topic", "repo": None if head_repo is None else {"full_name": head_repo}},
    }


BOT = "nn-review1[bot]"


def marker(sha=HEAD, base="main", verdict="approve"):
    return f"<!-- pull_request_mini_agent_review sha={sha} base={base} verdict={verdict} -->"


def agy_marker(sha=HEAD, base="main", verdict="approve", model="gemini-4-neon-high"):
    return f"**Agy review.**\n<!-- pull_request_agy_review sha={sha} base={base} verdict={verdict} model={model} -->"


def review(login, state, commit=HEAD, at="2026-12-08T10:00:00Z", association="COLLABORATOR", body=None):
    user = {"login": login, "type": "Bot" if login.endswith("[bot]") else "User"}
    if login.endswith("[bot]"):
        association = "NONE"  # GitHub gives an App's review no repo association
        body = f"**Mini-agent first review.**\n\n{marker(commit)}" if body is None else body
    return {"user": user, "state": state, "commit_id": commit, "submitted_at": at, "author_association": association, "body": body or ""}


SECOND_APPROVAL = review("nn-codex", "APPROVED")
APPROVALS = [review(BOT, "APPROVED"), SECOND_APPROVAL]  # what every PR needs


def check(name="lint-and-test", status="completed", conclusion="success"):
    return {"name": name, "status": status, "conclusion": conclusion}


class FakeGh:
    """open_prs maps the number of each other open PR to its base branch. pulls_error is raised when asked which open
    PRs have a given base."""

    def __init__(self, the_pr, reviews, checks, fail_on=None, error=None, open_prs=None, pulls_error=None):
        self.open_prs = open_prs or {}
        self.pulls_error = pulls_error
        self.responses = {
            f"repos/{REPO}/pulls/7": the_pr,
            f"repos/{REPO}/pulls/7/reviews": [reviews],
            f"repos/{REPO}/commits/{HEAD}/check-runs": {"check_runs": checks},
            f"repos/{REPO}/pulls/7/merge": {"sha": "c" * 40, "merged": True},
            f"repos/{REPO}/git/refs/heads/claude/topic": {},
            f"repos/{REPO}/git/ref/heads/claude/topic": {"object": {"sha": HEAD}},
            f"repos/{REPO}/git/ref/heads/main": {"object": {"sha": MAIN}},
        }
        self.calls = []
        self.envs = []
        self.fail_on = fail_on
        self.error = error or GhError("(HTTP 405)")

    def __call__(self, args, env):
        self.envs.append(env)
        path = next(a for a in args if a.startswith("repos/"))
        self.calls.append((args, env.get("GH_TOKEN")))
        if self.fail_on and self.fail_on in path:
            raise type(self.error)(f"gh api {path} failed: {self.error}")
        if path == PULLS:
            return self.list_open_prs(args)
        return json.dumps(self.responses[path])

    def list_open_prs(self, args):
        assert "GET" in args and "state=open" in args, args  # without GET, gh would post the fields and open a PR
        if self.pulls_error:
            raise self.pulls_error
        base = next(a.removeprefix("base=") for a in args if a.startswith("base="))
        return json.dumps([{"number": number} for number, its_base in self.open_prs.items() if its_base == base])


def move_base(gh):
    gh.responses[f"repos/{REPO}/git/ref/heads/main"] = {"object": {"sha": "e" * 40}}
