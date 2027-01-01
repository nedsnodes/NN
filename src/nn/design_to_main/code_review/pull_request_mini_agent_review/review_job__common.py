"""Build what a reviewer gets, its rules, its briefs and the PR's files, and run its two passes."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import sys
import tarfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    MiniAgentContextPack,
    MiniAgentSetup,
    MiniAgentStartError,
    build_mini_agent_context_pack,
    check_mini_agent_setup_file_path,
    read_mini_agent_setup,
)
from nn.common.project_settings__common import PROJECT_SETTINGS_FILE_NAME, ProjectSettingsError, ReviewSettings, parse_review_settings
from nn.common.prompt_file__common import PromptFileError, read_prompt_file
from nn.design_to_main.code_review.pull_request_mini_agent_review.posted_review__common import (
    build_code_fence,
)
from nn.design_to_main.code_review.pull_request_mini_agent_review.review_answer_check__common import (
    REVIEW_FINDING_KEYS,
    validate_pull_request_mini_agent_review_answer,
)
from nn.design_to_main.code_review.pull_request_mini_agent_review.review_focus__common import (
    ReviewFocus,
    choose_review_focus,
)
from nn.design_to_main.git_and_github.git_and_github_messages__common import read_messages

PULL_REQUEST_MINI_AGENT_REVIEW_SETUP_PATH = "src/nn/design_to_main/code_review/code_review__mini_agent_setup.json"
SETUP_FILE = Path(__file__).parent.parent / "code_review__mini_agent_setup.json"
# What stands in the prompts' {slots}, for every project that has no words of its own there.
GENERAL_BRIEF_PARTS_FILE = SETUP_FILE.with_name("review_brief_parts__messages.md")
# A one-week trial: the real reviews of pull requests with an even number get only these files in place of the project's review_rules.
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


def check_repo_is_public(repo: str, pr: dict) -> None:
    """Raise if the PR's repo is private. Claude's reviewer runs outside the jail of codex and agy, so a review of any project could read what
    the merge gate keeps of a private one, such as its clone. Without reviews, the gate never has any of it."""
    if pr["base"]["repo"]["private"]:
        raise PullRequestMiniAgentReviewError(
            f"{repo} is private, and no private repo is reviewed until Claude's reviewer runs in a jail, as codex's and agy's do. Nothing was reviewed or "
            "posted, and running this again doesn't help before then. Leave the pull request open. code_review_system_manager is building the jail"
        )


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


@dataclass(frozen=True)
class ReviewPrompts:
    """The reviewers' prompts, for one project."""

    parts: Mapping[str, str]  # what stands in the prompts' {slots}
    parts_files: tuple[Path, ...]  # where it comes from
    folder: Path = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER

    def read(self, name: str, **fields: object) -> str:
        return read_pull_request_mini_agent_review_prompt(self.folder / name, **self.parts, **fields)


@dataclass(frozen=True)
class ProjectReview:
    """What a project's default branch says about its reviews."""

    settings: ReviewSettings
    pack: MiniAgentContextPack  # the rules
    prompts: ReviewPrompts
    is_small_pack: bool


def read_project_review(
    read_file: Callable[[str], bytes],
    repo: str,
    pr: dict,
    folder: Path,
    *,
    setup: MiniAgentSetup | None = None,
    use_small_pack: bool = False,
    prompt_folder: Path = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER,
) -> ProjectReview:
    """Read the project's settings, rules and words for the prompts into folder. read_file gives a file of the default branch by its path."""
    try:
        settings = parse_review_settings(read_file(PROJECT_SETTINGS_FILE_NAME).decode("utf-8"))
        is_small_pack = use_small_pack and settings.trials
        rules = SMALL_PACK_FILES if is_small_pack else settings.review_rules
        for name in {*rules, *filter(None, [settings.review_brief_parts])}:
            if problem := check_mini_agent_setup_file_path(name):
                raise MiniAgentStartError(problem)
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(read_file(name))
        pack = build_mini_agent_context_pack(replace(setup or read_mini_agent_setup(SETUP_FILE), files=rules), folder)
    except (ProjectSettingsError, MiniAgentStartError, UnicodeDecodeError) as exc:
        raise PullRequestMiniAgentReviewError(f"the review settings or rules on the default branch of {repo} are unusable: {exc}") from exc
    parts_files = (GENERAL_BRIEF_PARTS_FILE, *([folder / settings.review_brief_parts] if settings.review_brief_parts else []))
    parts = {name: text for file in parts_files for name, text in read_messages(file).items()}
    private_note = read_messages(GENERAL_BRIEF_PARTS_FILE)["private_repository_note"]  # never a project's own, which could loosen what is private
    parts["repository_note"] = f" {private_note}" if pr["base"]["repo"]["private"] else ""
    if settings.reviewers == ("claude",):
        parts["names_left_to_other_reviewers"] = ""
    parts["project"] = repo.rpartition("/")[2]
    return ProjectReview(settings, pack, ReviewPrompts(parts, parts_files, prompt_folder), is_small_pack)


def replace_brief_rules(template: str, prompt_name: str, prompts: ReviewPrompts) -> str:
    """The brief's template with the named prompt in place of its reporting rules."""
    start = template.find(BRIEF_RULES_START)
    end = template.find(BRIEF_RULES_END, start)
    if start < 0 or end < 0:
        raise PullRequestMiniAgentReviewError(
            f"{prompts.folder / PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_PATH.name} doesn't have {BRIEF_RULES_START!r} followed by {BRIEF_RULES_END!r}, "
            "so the rules between them can't be replaced. Put both phrases back into that file. To change them for good, change "
            f"BRIEF_RULES_START and BRIEF_RULES_END in {Path(__file__).name} in the same pull request"
        )
    rules = prompts.read(prompt_name).replace("{", "{{").replace("}", "}}")
    return f"{template[:start]}{rules.rstrip()}\n\n{template[end:]}"


def build_candidates(findings: list[dict]) -> list[dict]:
    """The first pass's findings as the second pass gets them: without a severity, which the first pass doesn't judge."""
    return [{key: finding.get(key) for key in REVIEW_FINDING_KEYS if key != "severity"} for finding in findings]


def build_check_brief(brief: str, findings: list[dict], role: str, focus: ReviewFocus, prompts: ReviewPrompts) -> str:
    """The second pass's brief: the whole brief, then the first pass's findings to check, and role, what this reviewer does beyond that."""
    candidates = json.dumps(build_candidates(findings), indent=1)
    check = prompts.read(focus.check_prompt, candidates=candidates, role=role)
    return f"{brief}\n\n{check}"


@dataclass(frozen=True)
class ReviewJob:
    """All that the two passes need: what to look for, the setup, the project's rules and prompts, both briefs, and the folder with the PR's files."""

    focus: ReviewFocus
    setup: MiniAgentSetup
    project: ProjectReview
    find_brief: str
    brief: str
    head_dir: Path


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
    prompts: ReviewPrompts,
) -> tuple[str, str]:
    """The first and the second pass's brief, for every reviewer: claude, codex and agy."""
    description = (pr.get("body") or "").strip() or "(none)"
    prompt_name = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_PATH.name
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
    brief = prompts.read(prompt_name, **fields)  # first, because its error names the file and the fault
    template = (prompts.folder / prompt_name).read_text(encoding="utf-8")
    fields |= prompts.parts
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
    project_commit: str,
    setup_commit: str = PULL_REQUEST_MINI_AGENT_REVIEW_RULES_COMMIT,
    prompt_folder: Path = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER,
    use_small_pack: bool = False,
    focus: ReviewFocus | None = None,
) -> ReviewJob:
    """Write the PR's files into folder, and build the rules and the briefs. project_commit: the commit of repo_dir
    that the project's settings and rules come from. setup_commit: that of nn_dir for the model, effort, tools and time limit. Only a replay passes it, prompt_folder and focus."""
    head_dir, base_dir = folder / "head", folder / "base"
    head_dir.mkdir()
    base_dir.mkdir()
    extract_git_tree(runner, repo_dir, head_sha, head_dir)
    extract_git_tree(runner, nn_dir, setup_commit, base_dir, [PULL_REQUEST_MINI_AGENT_REVIEW_SETUP_PATH])
    try:
        setup = read_mini_agent_setup(base_dir / PULL_REQUEST_MINI_AGENT_REVIEW_SETUP_PATH)
    except MiniAgentStartError as exc:
        raise PullRequestMiniAgentReviewError(f"the code_review setup on {setup_commit} in {nn_dir} is unusable: {exc}") from exc

    def read_file(path: str) -> bytes:
        return run_command(runner, ["git", "-C", str(repo_dir), "show", f"{project_commit}:{path}"], binary=True).stdout

    project = read_project_review(read_file, repo, pr, base_dir, setup=setup, use_small_pack=use_small_pack, prompt_folder=prompt_folder)
    focus = focus or choose_review_focus(diff, "claude", project.settings.reviewer_texts, is_only_reviewer=project.settings.reviewers == ("claude",))
    find_brief, brief = build_review_briefs(repo, pr, head_sha, diff, diff_stat, focus, project.prompts)
    return ReviewJob(focus, setup, project, find_brief, brief, head_dir)


def run_find_pass(run_job: Callable[[MiniAgentContextPack, str], dict], find_brief: str, prompts: ReviewPrompts) -> dict:
    """Run the first pass and return its record, as an error if its answer has the wrong shape."""
    opening = prompts.read(PULL_REQUEST_MINI_AGENT_REVIEW_OPENING_PROMPT_PATH.name)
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
    project: ProjectReview,
    brief: str,
    candidates: list[dict],
    focus: ReviewFocus,
) -> dict:
    """Run the second pass on the first one's findings and return its record."""
    role = project.prompts.read(focus.check_role_prompt)
    return run_job(project.pack, build_check_brief(brief, candidates, role, focus, project.prompts))


def run_two_pass_review(run_job: Callable[[MiniAgentContextPack, str], dict], project: ProjectReview, find_brief: str, brief: str, focus: ReviewFocus) -> dict:
    """Run the find pass, then the check pass on what it found; return the record of the last pass, with both passes' costs
    and suspected, the find pass's findings. Where the focus says so, a find pass that found nothing is the whole review.

    A pass that fails ends the review with its record, so unchecked findings are never returned as an answer."""
    first = run_find_pass(run_job, find_brief, project.prompts)
    if first["output_state"] != "answered":
        return first
    candidates = first["answer"]["findings"]
    if not candidates and focus.ends_if_nothing_found:
        return {**first, "answer": {**first["answer"], "output_state": "approve"}, "candidates": 0, "suspected": []}
    second = run_check_pass(run_job, project, brief, candidates, focus)
    totals = {k: (first.get(k) or 0) + (second.get(k) or 0) for k in PASS_TOTAL_KEYS if first.get(k) is not None or second.get(k) is not None}
    return {**second, **totals, "candidates": len(candidates), "suspected": build_candidates(candidates)}


if __name__ == "__main__":
    sys.stderr.write(
        "pull_request_mini_agent_review: run the package instead: uv run --project ~/NN python -P -m nn.design_to_main.code_review.pull_request_mini_agent_review --help\n"
    )
    sys.exit(2)
