"""Fake GitHub answers for the tests of pull_request_merge, for PRs that are ready unless a test changes them."""

import itertools
import json
import re

from nn.design_to_main.merge.pull_request_merge.pull_request_merge_blockers__common import GhError

REPO = "nedsnodes/NN"
HEAD = "a" * 40
MAIN = "b" * 40
PULLS = f"repos/{REPO}/pulls"
REPO_NODE_ID = "R_nn"
BASE_REPO = {"full_name": REPO, "node_id": REPO_NODE_ID, "default_branch": "main"}
MERGE_SETTINGS = {"main_branch": "main", "reviewers": ["claude", "codex_or_agy"], "github_checks": "required"}


def pr(state="open", draft=False, author="mac-claude", head_repo=REPO):
    return {
        "number": 7,
        "state": state,
        "draft": draft,
        "base": {"ref": "main", "sha": "b" * 40, "repo": BASE_REPO},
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


NN_GDOCS_FILE = "src/nn/tools/gdocs_tools/nn_gdocs/src/nn_gdocs/google_docs_client.py"


def changed_file(filename=NN_GDOCS_FILE, status="modified", **previous):
    return {"filename": filename, "status": status, **previous}


def nn_gdocs_line(state="success", sha=HEAD):
    return f"nn_gdocs_end_to_end_test: {state} {sha}"


def comment(body, login="mac-claude", at="2026-12-08T10:00:00Z", association="COLLABORATOR"):
    """A comment on the PR, by its author unless a test names someone else, or None for a deleted account."""
    user = None if login is None else {"login": login, "type": "Bot" if login.endswith("[bot]") else "User"}
    return {"user": user, "author_association": association, "created_at": at, "body": body}


def nn_gdocs_result(state="success", sha=HEAD, **changes):
    """The comment with the result of a run of nn_gdocs on real Google."""
    return comment(f"The run edited a scratch doc.\n\n{nn_gdocs_line(state, sha)}", **changes)


def find_path(args):
    """What gh api is asked for: a path in the repo, or graphql. As on GitHub, upper and lower case of the repo's name don't matter."""
    path = next(a for a in args if a.startswith("repos/") or a == "graphql")
    return re.sub(rf"^repos/{REPO}(?=/)", f"repos/{REPO}", path, flags=re.IGNORECASE)


def answer_in_pages(args, items, make_page):
    """As GitHub does: 30 items per page, or as many as per_page asks, up to 100."""
    asked = " ".join(args)
    size = min(int(found[1]) if (found := re.search(r"\bper_page=(\d+)", asked)) else 30, 100)
    first = int(found[1]) if (found := re.search(r"\bpage=(\d+)", asked)) else 1
    last = max(first, -(-len(items) // size)) if "--paginate" in args else first
    pages = [make_page(items[(n - 1) * size : n * size]) for n in range(first, last + 1)]
    return json.dumps(pages) if "--slurp" in args else "".join(json.dumps(page) for page in pages)


class FakeGh:
    """newest_commits maps each branch to its newest commit, and deleted lists the branches that were deleted. open_prs maps
    the number of each other open PR to its base branch. pulls_error is raised when asked which open PRs have a given base.
    files maps a PR's number to the files that it changes, if not only README.md. comments maps a PR's number to its comments.
    To ask for those of any other PR is an error, because the tool may ask only when a PR changes nn_gdocs's own code.
    settings is the text of project_settings.json on the default branch, or None if it isn't there. To ask for another branch's is an error."""

    def __init__(self, the_pr, reviews, checks, fail_on=None, error=None, open_prs=None, pulls_error=None):
        self.open_prs = open_prs or {}
        self.pulls_error = pulls_error
        self.files, self.comments = {}, {}
        self.settings = json.dumps(MERGE_SETTINGS)
        self.responses = {
            f"repos/{REPO}/pulls/7": the_pr,
            f"repos/{REPO}/pulls/7/reviews": [reviews],
            f"repos/{REPO}/commits/{HEAD}/check-runs": {"check_runs": checks},
            f"repos/{REPO}/pulls/7/merge": {"sha": "c" * 40, "merged": True},
            f"repos/{REPO}/git/ref/heads/main": {"object": {"sha": MAIN}},
        }
        self.newest_commits = {"claude/topic": HEAD}
        self.deleted = []
        self.calls = []
        self.envs = []
        self.fail_on = fail_on
        self.error = error or GhError("(HTTP 405)")

    def __call__(self, args, env):
        self.envs.append(env)
        path = find_path(args)
        self.calls.append((args, env.get("GH_TOKEN")))
        if self.fail_on and self.fail_on in path:
            raise type(self.error)(f"gh api {path} failed: {self.error}")
        if path == PULLS:
            return self.list_open_prs(args)
        if path == "graphql":
            return self.delete_branch(args)
        if found := re.fullmatch(rf"{PULLS}/(\d+)/files(\?.*)?", path):
            return answer_in_pages(args, self.files.get(int(found[1]), [changed_file("README.md")]), list)
        if found := re.fullmatch(rf"repos/{REPO}/issues/(\d+)/comments(\?.*)?", path):
            return answer_in_pages(args, self.comments[int(found[1])], list)
        if path == f"repos/{REPO}/contents/project_settings.json?ref=main":
            assert "Accept: application/vnd.github.raw+json" in args, args  # without it, GitHub puts JSON around the file
            if self.settings is None:
                raise GhError("gh: Not Found (HTTP 404)")
            return self.settings
        return json.dumps(self.responses[path])

    def delete_branch(self, args):
        """As GitHub does, refuse if the branch isn't at the commit that the call names."""
        fields = dict(value.split("=", 1) for flag, value in itertools.pairwise(args) if flag == "-f")
        assert "updateRefs" in fields["query"] and fields["repo"] == REPO_NODE_ID and fields["none"] == "0" * 40, args
        branch = fields["ref"].removeprefix("refs/heads/")
        assert branch != fields["ref"], args
        if self.newest_commits.get(branch) != fields["head"]:
            raise GhError("gh: the branch is not at the commit that was given")
        del self.newest_commits[branch]
        self.deleted.append(branch)
        return json.dumps({"data": {"updateRefs": {"clientMutationId": None}}})

    def list_open_prs(self, args):
        assert "GET" in args and "state=open" in args, args  # without GET, gh would post the fields and open a PR
        if self.pulls_error:
            raise self.pulls_error
        base = next(a.removeprefix("base=") for a in args if a.startswith("base="))
        return json.dumps([{"number": number} for number, its_base in self.open_prs.items() if its_base == base])


def move_base(gh):
    gh.responses[f"repos/{REPO}/git/ref/heads/main"] = {"object": {"sha": "e" * 40}}


def head_of(number):
    return HEAD if number == 7 else f"{number:040x}"


def merged_sha_of(number):
    return f"{number:c>40}"


class GroupGh(FakeGh):
    """Answers for several ready PRs, and remembers what was merged. Each run can use the same one."""

    def __init__(self, *numbers):
        super().__init__(pr(), [], [])
        self.responses = {f"repos/{REPO}/git/ref/heads/{base}": {"object": {"sha": MAIN}} for base in ("main", "release")}
        self.merge_calls, self.merged = [], []
        self.merge_errors = {}  # the errors of a PR's next merge calls, by its number
        self.after_merge = {}  # what to do right after a PR has merged, by its number
        self.commits = {"main": [(MAIN, "base")], "release": [(MAIN, "base")]}  # the sha and message of each commit on a base, oldest first
        self.comparisons = []  # the two commits of each comparison that was asked for
        self.outdated = set()  # PRs that get main's new commit as their base commit only once they have been read
        for number in numbers:
            self.put(number)

    def put(self, number, base="main", head=None, checks=None, reviews=None, files=None, comments=None, **changes):
        """Add a ready PR, or replace it, with these changes."""
        head = head or head_of(number)
        its_head = {"sha": head, "ref": f"claude/topic-{number}", "repo": {"full_name": REPO}}
        its_base = {"ref": base, "sha": MAIN, "repo": BASE_REPO}
        approvals = [review(BOT, "APPROVED", commit=head, body=marker(head, base)), review("nn-codex", "APPROVED", commit=head)]
        self.responses |= {
            f"repos/{REPO}/pulls/{number}": pr() | {"number": number, "head": its_head, "base": its_base} | changes,
            f"repos/{REPO}/pulls/{number}/reviews": [approvals if reviews is None else reviews],
            f"repos/{REPO}/commits/{head}/check-runs": {"check_runs": [check()] if checks is None else checks},
        }
        self.newest_commits[f"claude/topic-{number}"] = head
        self.files[number] = files or [changed_file("README.md")]
        if comments is not None:
            self.comments[number] = comments

    def compare(self, old, new):
        """What came to main after old, up to new, as GitHub gives it in one page."""
        self.comparisons.append((old, new))
        shas = [sha for sha, _ in self.commits["main"]]
        came = self.commits["main"][shas.index(old) + 1 if old in shas else 0 : shas.index(new) + 1]
        commits = [{"sha": sha, "commit": {"message": message}} for sha, message in came[:250]]
        return json.dumps({"status": "ahead" if old in shas else "diverged", "total_commits": len(came), "commits": commits})

    def set_merged(self, number):
        self.responses[f"repos/{REPO}/pulls/{number}"] |= {"state": "closed", "merged": True, "merge_commit_sha": merged_sha_of(number)}

    def __call__(self, args, env):
        if (found := re.fullmatch(rf"repos/{REPO}/compare/(\w+)\.\.\.(\w+)", find_path(args))) and self.fail_on != "/compare/":
            return self.compare(*found.groups())
        if "PUT" not in args:
            answer = super().__call__(args, env)
            for number in [number for number in self.outdated if find_path(args).endswith(f"/pulls/{number}")]:
                self.responses[find_path(args)]["base"]["sha"] = "e" * 40
                self.outdated.remove(number)
            return answer
        number = int(find_path(args).split("/")[-2])
        self.merge_calls.append(number)
        assert f"sha={head_of(number)}" in args and "merge_method=squash" in args, args
        if self.merge_errors.get(number):
            raise self.merge_errors[number].pop(0)
        self.set_merged(number)
        self.merged.append(number)
        base = self.responses[find_path(args).removesuffix("/merge")]["base"]["ref"]
        self.commits[base].append((merged_sha_of(number), f"PR {number} (#{number})\n\nIts description."))
        self.after_merge.get(number, lambda: None)()
        return json.dumps({"sha": merged_sha_of(number), "merged": True})
