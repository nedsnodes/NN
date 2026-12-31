"""Build what a reviewer gets, its rules, its briefs and the PR's files, and run its two passes."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import sys
import tarfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    MiniAgentContextPack,
    MiniAgentSetup,
    MiniAgentStartError,
    build_mini_agent_context_pack,
    read_mini_agent_setup,
)
from nn.common.prompt_file__common import PromptFileError, read_prompt_file
from nn.design_to_main.code_review.pull_request_mini_agent_review.posted_review__common import (
    build_code_fence,
)
from nn.design_to_main.code_review.pull_request_mini_agent_review.review_answer_check__common import (
    REVIEW_FINDING_KEYS,
    validate_pull_request_mini_agent_review_answer,
)
from nn.design_to_main.code_review.pull_request_mini_agent_review.review_focus__common import (
    TEXT_BESIDE_CODE_FOCUS,
    ReviewFocus,
    choose_review_focus,
    read_agent_texts_beside_code,
)

PULL_REQUEST_MINI_AGENT_REVIEW_SETUP_PATH = "src/nn/design_to_main/code_review/code_review__mini_agent_setup.json"
# A one-week trial: the real reviews of pull requests with an even number get only these files in place of the setup's.
SMALL_PACK_FILES = ("src/nn/test_systems/docs/tests_worth_writing_rules.md", "src/nn/tools/tool_rules_4_to_6__prompt.md")
PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER = Path(__file__).parent
PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_PATH = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER / "pull_request_mini_agent_review__prompt.md"
# The first pass's standing context. codex's review uses it too.
PULL_REQUEST_MINI_AGENT_REVIEW_OPENING_PROMPT_PATH = Path(__file__).with_name("pull_request_mini_agent_review_opening__prompt.md")
# The brief's reporting rules run from the first of these to the second. The first pass gets the focus's find prompt in their place, and the second its rules, if it has any.
BRIEF_RULES_START = "What to look for, per your standing context"
BRIEF_RULES_END = "Answer with exactly one JSON object"
PULL_REQUEST_MINI_AGENT_REVIEW_RULES_COMMIT = "origin/main"
# What a review's two passes add up to; logged once per review.
PASS_TOTAL_KEYS = (
    "cost_usd",
    "wall_s",
    "num_turns",
    "input_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
    "output_tokens",
    "thinking_tokens",
    "permission_denials",
)
Runner = Callable[..., subprocess.CompletedProcess]


class PullRequestMiniAgentReviewError(RuntimeError):
    """A step failed; the message names the command or input, the cause, and what to do."""


def run_command(
    runner: Runner, cmd: list[str], *, cwd: Path | None = None, binary: bool = False, timeout: int = 300, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess:
    """Run one command; raise PullRequestMiniAgentReviewError with its stderr if it fails."""
    try:
        extra = {"env": env} if env is not None else {}
        proc = runner(cmd, capture_output=True, text=not binary, check=False, timeout=timeout, cwd=str(cwd) if cwd else None, **extra)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PullRequestMiniAgentReviewError(f"{' '.join(cmd[:4])} could not run: {exc}") from exc
    if proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", "replace") if binary else proc.stderr
        raise PullRequestMiniAgentReviewError(f"{' '.join(cmd[:4])} exited {proc.returncode}: {stderr.strip()[:300]}")
    return proc


def extract_git_tree(runner: Runner, repo_dir: Path, ref: str, dest: Path, paths: list[str] | None = None) -> None:
    """Write ref's files (or just paths) into dest, through git archive, refusing links and absolute paths."""
    proc = run_command(runner, ["git", "-C", str(repo_dir), "archive", "--format=tar", ref, *(["--", *paths] if paths else [])], binary=True)
    with tarfile.open(fileobj=io.BytesIO(proc.stdout)) as tar:
        tar.extractall(dest, filter="data")


def read_pull_request_mini_agent_review_prompt(path: Path, **fields: object) -> str:
    try:
        return read_prompt_file(path, **fields)
    except PromptFileError as exc:
        raise PullRequestMiniAgentReviewError(str(exc)) from exc


def replace_brief_rules(template: str, prompt_name: str, prompts: Path = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER) -> str:
    """The brief's template with the named prompt in place of its reporting rules. prompts is the folder to read it from."""
    start = template.find(BRIEF_RULES_START)
    end = template.find(BRIEF_RULES_END, start)
    if start < 0 or end < 0:
        raise PullRequestMiniAgentReviewError(
            f"{prompts / PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_PATH.name} doesn't have {BRIEF_RULES_START!r} followed by {BRIEF_RULES_END!r}, "
            "so the rules between them can't be replaced. Put both phrases back into that file. To change them for good, change "
            f"BRIEF_RULES_START and BRIEF_RULES_END in {Path(__file__).name} in the same pull request"
        )
    rules = read_pull_request_mini_agent_review_prompt(prompts / prompt_name).replace("{", "{{").replace("}", "}}")
    return f"{template[:start]}{rules.rstrip()}\n\n{template[end:]}"


def build_candidates(findings: list[dict]) -> list[dict]:
    """The first pass's findings as the second pass gets them: without a severity, which the first pass doesn't judge."""
    return [{key: finding.get(key) for key in REVIEW_FINDING_KEYS if key != "severity"} for finding in findings]


def build_check_brief(brief: str, findings: list[dict], role: str, focus: ReviewFocus, prompts: Path = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER) -> str:
    """The second pass's brief: the whole brief, then the first pass's findings to check, and role, what this reviewer does beyond that."""
    candidates = json.dumps(build_candidates(findings), indent=1)
    check = read_pull_request_mini_agent_review_prompt(prompts / focus.check_prompt, candidates=candidates, role=role)
    return f"{brief}\n\n{check}"


@dataclass(frozen=True)
class ReviewJob:
    """All that the two passes need: what to look for, the setup, the rules, both briefs, and the folder with the PR's files."""

    focus: ReviewFocus
    setup: MiniAgentSetup
    pack: MiniAgentContextPack
    find_brief: str
    brief: str
    head_dir: Path
    text_beside_code: ReviewJob | None = None  # the second review, if the PR changes agent texts and code together


def read_pull_request_diff(runner: Runner, repo_dir: Path, base: str, head_sha: str) -> tuple[str, str]:
    """The diff and its --stat, from repo_dir's own commits."""
    # Read as bytes, since a file in the PR may not be UTF-8.
    diff = run_command(runner, ["git", "-C", str(repo_dir), "diff", f"{base}...{head_sha}"], binary=True).stdout.decode("utf-8", "replace")
    return diff, run_command(runner, ["git", "-C", str(repo_dir), "diff", "--stat=150", f"{base}...{head_sha}"]).stdout


def build_review_briefs(
    repo: str,
    pr: dict,
    head_sha: str,
    diff: str,
    diff_stat: str,
    focus: ReviewFocus,
    prompts: Path = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER,
) -> tuple[str, str]:
    """The first and the second pass's brief, for every reviewer: claude, codex and agy."""
    description = (pr.get("body") or "").strip() or "(none)"
    prompt_path = prompts / PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_PATH.name
    fields = {
        "number": pr["number"],
        "repo": repo,
        "title": pr["title"],
        "description": description,
        "description_fence": build_code_fence(description),
        "branch": pr["head"]["ref"],
        "head_sha": head_sha,
        "base_ref": f"origin/{pr['base']['ref']}",
        "files_changed": pr.get("changed_files"),
        "additions": pr.get("additions"),
        "deletions": pr.get("deletions"),
        "diff_stat": diff_stat.rstrip(),
        "diff": diff.rstrip(),
        "diff_fence": build_code_fence(diff),
    }
    brief = read_pull_request_mini_agent_review_prompt(prompt_path, **fields)  # first, because its error names the file and the fault
    template = prompt_path.read_text(encoding="utf-8")
    if focus.rules_prompt:
        brief = replace_brief_rules(template, focus.rules_prompt, prompts).format(**fields)
    return replace_brief_rules(template, focus.find_prompt, prompts).format(**fields), brief


def build_review_job(
    runner: Runner,
    repo: str,
    pr: dict,
    head_sha: str,
    diff: str,
    diff_stat: str,
    *,
    folder: Path,
    repo_dir: Path,
    nn_dir: Path,
    rules_commit: str = PULL_REQUEST_MINI_AGENT_REVIEW_RULES_COMMIT,
    prompts: Path = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER,
    small_pack: bool = False,
) -> ReviewJob:
    """Write the PR's files into folder, and build the rules and the briefs. Only a replay passes rules_commit and prompts."""
    head_dir, base_dir = folder / "head", folder / "base"
    head_dir.mkdir()
    base_dir.mkdir()
    extract_git_tree(runner, repo_dir, head_sha, head_dir)
    extract_git_tree(runner, nn_dir, rules_commit, base_dir, [PULL_REQUEST_MINI_AGENT_REVIEW_SETUP_PATH])
    try:
        setup = read_mini_agent_setup(base_dir / PULL_REQUEST_MINI_AGENT_REVIEW_SETUP_PATH)
        if small_pack:
            setup = replace(setup, files=SMALL_PACK_FILES)
        extract_git_tree(runner, nn_dir, rules_commit, base_dir, list(setup.files))
        pack = build_mini_agent_context_pack(setup, base_dir)
    except MiniAgentStartError as exc:
        raise PullRequestMiniAgentReviewError(f"the code_review setup on {rules_commit} in {nn_dir} is unusable: {exc}") from exc
    focus = choose_review_focus(diff, "claude")
    find_brief, brief = build_review_briefs(repo, pr, head_sha, diff, diff_stat, focus, prompts)
    job = ReviewJob(focus, setup, pack, find_brief, brief, head_dir)
    if not read_agent_texts_beside_code(diff):
        return job
    text_briefs = build_review_briefs(repo, pr, head_sha, diff, diff_stat, TEXT_BESIDE_CODE_FOCUS, prompts)
    return replace(job, text_beside_code=ReviewJob(TEXT_BESIDE_CODE_FOCUS, setup, pack, *text_briefs, head_dir))


def run_find_pass(run_job: Callable[[MiniAgentContextPack, str], dict], find_brief: str, prompts: Path = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER) -> dict:
    """Run the first pass and return its record, as an error if its answer has the wrong shape."""
    opening = read_pull_request_mini_agent_review_prompt(prompts / PULL_REQUEST_MINI_AGENT_REVIEW_OPENING_PROMPT_PATH.name)
    first = run_job(MiniAgentContextPack(text=opening, sha256=hashlib.sha256(opening.encode("utf-8")).hexdigest()), find_brief)
    if first["output_state"] == "answered" and (problems := validate_pull_request_mini_agent_review_answer(first["answer"])):
        return {
            **{k: v for k, v in first.items() if k != "answer"},
            "output_state": "error",
            "state": "step_malfunctioned",
            "reasons": [f"first pass: {p}" for p in problems],
        }
    return first


def run_check_pass(
    run_job: Callable[[MiniAgentContextPack, str], dict],
    pack: MiniAgentContextPack,
    brief: str,
    candidates: list[dict],
    focus: ReviewFocus,
    prompts: Path = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER,
) -> dict:
    """Run the second pass on the first one's findings and return its record."""
    role = read_pull_request_mini_agent_review_prompt(prompts / focus.check_role_prompt)
    return run_job(pack, build_check_brief(brief, candidates, role, focus, prompts))


def run_two_pass_review(
    run_job: Callable[[MiniAgentContextPack, str], dict], pack: MiniAgentContextPack, find_brief: str, brief: str, focus: ReviewFocus
) -> dict:
    """Run the find pass, then the check pass on what it found; return the record of the last pass, with both passes' costs
    and suspected, the find pass's findings. Where the focus says so, a find pass that found nothing is the whole review.

    A pass that fails ends the review with its record, so unchecked findings are never returned as an answer."""
    first = run_find_pass(run_job, find_brief)
    if first["output_state"] != "answered":
        return first
    candidates = first["answer"]["findings"]
    if not candidates and focus.ends_if_nothing_found:
        return {**first, "answer": {**first["answer"], "output_state": "approve"}, "candidates": 0, "suspected": []}
    second = run_check_pass(run_job, pack, brief, candidates, focus)
    totals = {k: (first.get(k) or 0) + (second.get(k) or 0) for k in PASS_TOTAL_KEYS if first.get(k) is not None or second.get(k) is not None}
    return {**second, **totals, "candidates": len(candidates), "suspected": build_candidates(candidates)}


if __name__ == "__main__":
    sys.stderr.write(
        "pull_request_mini_agent_review: run the package instead: uv run --project ~/NN python -P -m nn.design_to_main.code_review.pull_request_mini_agent_review --help\n"
    )
    sys.exit(2)
