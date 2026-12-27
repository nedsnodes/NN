"""Run nn-review1's review again on a past or made-up commit, with other prompts or rules, to compare the findings. It posts and logs nothing.

Usage, from a clone of the PR's repository:
    uv run python -m nn.design_to_main.code_review.pull_request_review_replay case NUMBER --head SHA [--repo OWNER/REPO] > CASE.json
    uv run python -m nn.design_to_main.code_review.pull_request_review_replay run CASE.json [--prompts FOLDER] [--pack_ref REF]
        [--effort LEVEL] [--find_only | --candidates FIND.json] > RUN.json

case reads GitHub and the review tool's log once, and prints what the reviewer could know when it reviewed that commit: the
description as it was then, and the reviews that were already posted on earlier commits. Only the title is today's. It also fetches the PR's commits.
run needs only that file and the local commits, so many can run at once. For a made-up PR, commit it locally and write
the file by hand: {"case": {repo, number, title, body, branch, base_ref, head_sha, earlier_reviews}}.

run has the code of the checkout that it runs from, and claude as its caller is signed in. The merge gate's review-replay
instead tests main's code with the gate's own sign-in.
  --prompts FOLDER    holds all five pull_request_mini_agent_review__*prompt.md files. The review prompt may also use the fields
                      {earlier_reviews}, {earlier_reviews_fence}, {previous_head_sha}, {diff_since_previous_head} and
                      {diff_since_previous_head_fence}, to test a later round that knows what the earlier ones said.
  --pack_ref REF      the commit whose rules the second pass gets, instead of origin/main.
  --find_only         only the first pass.
  --candidates FIND.json    only the second pass, on the findings of the first pass in that earlier run's output.

Stdout is one JSON object. For run, find and check hold each pass's answer, cost, time and tokens. CASE.json and FIND.json may be "-", for stdin.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    MINI_AGENT_EFFORTS,
    MINI_AGENT_PACK_DIR,
    MiniAgentContextPack,
    run_mini_agent_job,
)
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.design_to_main.code_review.pull_request_mini_agent_review.pull_request_mini_agent_review import (
    PULL_REQUEST_MINI_AGENT_REVIEW_CHECK_ROLE_PROMPT_PATH,
    PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES,
    PULL_REQUEST_MINI_AGENT_REVIEW_NN_DIR,
    PULL_REQUEST_MINI_AGENT_REVIEW_PACK_REF,
    PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER,
    PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_PATH,
    PullRequestMiniAgentReviewError,
    Runner,
    build_check_brief,
    build_code_fence,
    build_review_job,
    parse_commit_sha,
    read_claude_version,
    read_pull_request_diff,
    read_pull_request_mini_agent_review_prompt,
    run_check_pass,
    run_command,
    run_find_pass,
    validate_pull_request_mini_agent_review_answer,
)
from nn.design_to_main.code_review.pull_request_needed_reviews.pull_request_needed_reviews import read_posted_reviews

TOOL_NAME = "pull_request_review_replay"
COMMAND = f"uv run python -m nn.design_to_main.code_review.{TOOL_NAME}"
EXIT_CODES = {"built": 0, "replayed": 0, "too_large": 1}
# The merge gate's own log of nn-review1's reviews.
REVIEW_LOG_PATH = Path("/var/lib/nn-merge-gate/code-review/pull_request_mini_agent_review.jsonl")
# claude gets only these, so that the settings of a caller that is itself a Claude session don't change the review.
CLAUDE_ENVIRONMENT = ("HOME", "PATH", "LANG", "USER", "LOGNAME", "TMPDIR")
DESCRIPTION_QUERY = """query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) {
  pullRequest(number: $number) { body userContentEdits(first: 100) { nodes { editedAt diff } } } } }"""


def read_review_start(log_path: Path, repo: str, number: int, head_sha: str) -> datetime:
    """When nn-review1 began its review of this commit."""
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    for line in lines:
        if (line["repo"], line["number"], line["head_sha"]) == (repo, number, head_sha) and line.get("verdict"):
            return datetime.fromisoformat(line["time"]) - timedelta(seconds=line["wall_s"])
    raise PullRequestMiniAgentReviewError(f"{log_path} has no review of {head_sha[:7]} of PR {number} in {repo}; name a commit that nn-review1 reviewed")


def read_description_at(runner: Runner, repo: str, number: int, at: datetime) -> str:
    """The PR's description as it was then. Today's often lists the later fixes, which would tell the reviewer what to find."""
    owner, name = repo.split("/")
    command = ["gh", "api", "graphql", "-f", f"query={DESCRIPTION_QUERY}", "-f", f"owner={owner}", "-f", f"name={name}", "-F", f"number={number}"]
    pr = json.loads(run_command(runner, command).stdout)["data"]["repository"]["pullRequest"]
    edits = pr["userContentEdits"]["nodes"]
    if not edits:
        return pr["body"] or ""
    earlier = [edit for edit in edits if datetime.fromisoformat(edit["editedAt"]) <= at]
    if not earlier:
        raise PullRequestMiniAgentReviewError(f"GitHub no longer has PR {number}'s description as it was at {at.isoformat()}; choose another commit")
    return max(earlier, key=lambda edit: edit["editedAt"])["diff"] or ""


def build_case(runner: Runner, repo: str, number: int, head_sha: str, *, repo_dir: Path, log_path: Path) -> dict:
    """What nn-review1 could know when it reviewed head_sha."""
    start = read_review_start(log_path, repo, number, head_sha)
    pr = json.loads(run_command(runner, ["gh", "api", f"repos/{repo}/pulls/{number}"]).stdout)
    pages = json.loads(run_command(runner, ["gh", "api", "--paginate", "--slurp", f"repos/{repo}/pulls/{number}/reviews"]).stdout)
    before = [review for page in pages for review in page if review.get("submitted_at") and datetime.fromisoformat(review["submitted_at"]) < start]
    texts = {review["html_url"]: review for review in before}
    of_head = [review for review in read_posted_reviews([r for page in pages for r in page])["claude"] if review.head_sha == head_sha]
    earlier = [
        {
            "reviewer": reviewer,
            "head_sha": posted.head_sha,
            "verdict": posted.verdict,
            "at": texts[posted.url]["submitted_at"],
            "body": texts[posted.url]["body"],
        }
        for reviewer, reviews in read_posted_reviews(before).items()
        for posted in reviews
        if posted.head_sha != head_sha
    ]
    base_ref = of_head[0].base_ref if of_head else pr["base"]["ref"]  # a stacked PR is pointed at main once its parent has merged
    refs = [f"+refs/heads/{base_ref}:refs/remotes/origin/{base_ref}", f"refs/pull/{number}/head"]
    try:
        run_command(runner, ["git", "-C", str(repo_dir), "fetch", "--quiet", "origin", *refs])
    except PullRequestMiniAgentReviewError as exc:
        raise PullRequestMiniAgentReviewError(
            f"{exc}. If its base branch {base_ref} is gone, PR {number} was stacked on a PR that has merged since: choose a commit of another PR"
        ) from exc
    return {
        "repo": repo,
        "number": number,
        "title": pr["title"],
        "body": read_description_at(runner, repo, number, start),
        "branch": pr["head"]["ref"],
        "base_ref": base_ref,
        "head_sha": head_sha,
        "earlier_reviews": sorted(earlier, key=lambda review: review["at"]),
    }


def build_earlier_round_fields(runner: Runner, case: dict, base: str, repo_dir: Path, prompt: str) -> dict[str, str]:
    """The fields that only a prompt under test uses: the reviews of earlier commits, and what changed since the last of them.

    The diff is made only if prompt uses it, since repo_dir may lack a commit that a force-push took out of the PR."""
    reviews, previous, since = case.get("earlier_reviews") or [], "(none)", "(none)"
    if reviews:
        previous, head = reviews[-1]["head_sha"], case["head_sha"]
    if reviews and "{diff_since_previous_head}" in prompt:
        # Only the files that the PR changes, or changed then: a merge of main into the branch brings in others.
        names = [
            run_command(runner, ["git", "-C", str(repo_dir), "diff", "--name-only", "--no-renames", "-z", f"{base}...{commit}"]).stdout
            for commit in (previous, head)
        ]
        if files := sorted({name for listed in names for name in listed.split("\0") if name}):
            diff = run_command(runner, ["git", "-C", str(repo_dir), "diff", previous, head, "--", *files], binary=True).stdout
            since = diff.decode("utf-8", "replace").rstrip() or "(none)"
    text = "\n\n".join(f"{r['reviewer']} on {r['head_sha'][:7]}: {r['verdict']}\n{r['body']}" for r in reviews) or "(none)"
    return {
        "earlier_reviews": text,
        "earlier_reviews_fence": build_code_fence(text),
        "previous_head_sha": previous,
        "diff_since_previous_head": since,
        "diff_since_previous_head_fence": build_code_fence(since),
    }


def replay_review(
    runner: Runner,
    case: dict,
    result: dict,
    *,
    repo_dir: Path,
    nn_dir: Path,
    pack_dir: Path,
    prompts: Path,
    pack_ref: str,
    effort: str | None,
    find_only: bool,
    candidates: list[dict] | None,
) -> None:
    """Fill in result as it goes, so that a failure in the second pass still shows the first one."""
    base, head_sha = f"origin/{case['base_ref']}", case["head_sha"]
    diff, diff_stat = read_pull_request_diff(runner, repo_dir, base, head_sha)
    if (size := len(diff.encode("utf-8"))) > PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES:
        result["output_state"] = "too_large"
        result["reasons"].append(f"the diff is {size} bytes, over the {PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES} that a real review takes")
        return
    numstat = run_command(runner, ["git", "-C", str(repo_dir), "diff", "--numstat", f"{base}...{head_sha}"]).stdout.splitlines()
    added, deleted = ([int(line.split("\t")[i]) for line in numstat if not line.startswith("-")] for i in (0, 1))
    pr = {
        "number": case["number"],
        "title": case["title"],
        "body": case["body"],
        "head": {"ref": case["branch"]},
        "base": {"ref": case["base_ref"]},
        "changed_files": len(numstat),
        "additions": sum(added),
        "deletions": sum(deleted),
    }

    def run_claude(command: list[str], **options) -> subprocess.CompletedProcess:
        return runner(command, **{**options, "env": {name: os.environ[name] for name in CLAUDE_ENVIRONMENT if name in os.environ}})

    prompt = (prompts / PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_PATH.name).read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="nn-review-replay-") as folder:
        job = build_review_job(
            runner,
            case["repo"],
            pr,
            head_sha,
            diff,
            diff_stat,
            folder=Path(folder),
            repo_dir=repo_dir,
            nn_dir=nn_dir,
            pack_ref=pack_ref,
            prompts=prompts,
            more_fields=build_earlier_round_fields(runner, case, base, repo_dir, prompt),
        )
        setup = replace(job.setup, effort=effort or job.setup.effort)
        result |= {"model": setup.model, "effort": setup.effort, "claude_version": read_claude_version(run_claude)}

        def run_pass(pack: MiniAgentContextPack, brief: str) -> dict:
            return run_mini_agent_job(setup, pack, brief, cwd=job.head_dir, pack_dir=pack_dir, runner=run_claude)

        if not find_only:  # so that a fault in these prompts shows before the first pass is paid for
            role = read_pull_request_mini_agent_review_prompt(prompts / PULL_REQUEST_MINI_AGENT_REVIEW_CHECK_ROLE_PROMPT_PATH.name)
            build_check_brief(job.brief, [], role, prompts)
        if candidates is None:
            last = result["find"] = run_find_pass(run_pass, job.find_brief, prompts)
        if not find_only and (candidates is not None or last["output_state"] == "answered"):
            found = last["answer"]["findings"] if candidates is None else candidates
            last = result["check"] = run_check_pass(run_pass, job.pack, job.brief, found, prompts)
    answered = last["output_state"] == "answered"
    result["reasons"] += validate_pull_request_mini_agent_review_answer(last["answer"]) if answered else last["reasons"]
    result["output_state"] = "error" if result["reasons"] else "replayed"


def read_JSON_argument(path: str) -> dict:
    return json.loads(sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8"))


def read_candidates(path: str) -> list[dict]:
    find = read_JSON_argument(path).get("find") or {}
    if "answer" not in find:
        why = "; ".join(find.get("reasons") or ["it has no first pass"])
        raise PullRequestMiniAgentReviewError(f"{path} has no findings to check: {why}. Give the output of a run whose first pass worked")
    return find["answer"]["findings"]


def build_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=COMMAND,
        description="Exit 0 if case built the case, or if the replayed review gave a usable answer. Exit 1 if the diff is too large to review. Exit 2 on error.\n\n"
        + __doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    case = commands.add_parser("case", help="print what the reviewer could know when it reviewed a commit")
    case.add_argument("number", type=int, help="PR number")
    case.add_argument("--head", type=parse_commit_sha, required=True, metavar="SHA", help="a commit that nn-review1 reviewed")
    case.add_argument("--repo", default="nedsnodes/NN", help="owner/repo (default nedsnodes/NN)")
    run = commands.add_parser("run", help="review a case")
    run.add_argument("case", metavar="CASE.json", help="the output of case, or - for stdin")
    run.add_argument("--prompts", type=Path, default=PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER, metavar="FOLDER", help="default: this checkout's prompts")
    run.add_argument("--pack_ref", default=PULL_REQUEST_MINI_AGENT_REVIEW_PACK_REF, metavar="REF", help="where the rules come from (default origin/main)")
    run.add_argument("--effort", choices=MINI_AGENT_EFFORTS, help="default: a real review's")
    passes = run.add_mutually_exclusive_group()
    passes.add_argument("--find_only", action="store_true", help="only the first pass")
    passes.add_argument("--candidates", metavar="FIND.json", help="only the second pass, on the findings of that run's first pass, or - for stdin")
    for command in (case, run):
        command.add_argument("--repo_dir", type=Path, default=Path.cwd(), help="a clone of the PR's repository (default: current folder)")
    return parser


def run_pull_request_review_replay_cli(
    argv: list[str] | None = None,
    *,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    nn_dir: Path = PULL_REQUEST_MINI_AGENT_REVIEW_NN_DIR,
    pack_dir: Path = MINI_AGENT_PACK_DIR,
    log_path: Path = REVIEW_LOG_PATH,
) -> int:
    args = build_parser().parse_args(argv)
    result: dict = {"output_state": "error", "changed": False, "reasons": []}
    try:
        if args.command == "case":
            result["case"] = build_case(runner, args.repo, args.number, args.head, repo_dir=args.repo_dir, log_path=log_path)
            result["output_state"] = "built"
        else:
            case = read_JSON_argument(args.case)["case"]
            result |= {key: case[key] for key in ("repo", "number", "head_sha")} | {"prompts": str(args.prompts), "pack_ref": args.pack_ref}
            candidates = read_candidates(args.candidates) if args.candidates else None
            replay_review(
                runner,
                case,
                result,
                repo_dir=args.repo_dir,
                nn_dir=nn_dir,
                pack_dir=pack_dir,
                prompts=args.prompts,
                pack_ref=args.pack_ref,
                effort=args.effort,
                find_only=args.find_only,
                candidates=candidates,
            )
    except PullRequestMiniAgentReviewError as exc:
        result["reasons"].append(str(exc))
    except Exception as exc:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        result["output_state"] = "error"
        result["reasons"].append(f"unexpected {type(exc).__name__}: {exc}")
    return print_tool_output(TOOL_NAME, result, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: run it as: {COMMAND}", file=sys.stderr)
    sys.exit(2)
