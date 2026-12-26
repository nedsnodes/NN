"""Review one NN pull request with the code_review mini-agent and post its review on GitHub as a comment.

Usage:
    uv run --project ~/NN python -P -m nn.design_to_main.code_review.pull_request_mini_agent_review NUMBER (--gdocs-account ACCOUNT | --no-scratchpad-entry)
        [--repo OWNER/REPO] [--repo-dir DIR] [--config FILE] [--dry-run] [--replay-head SHA [--effort LEVEL] [--empty-home] [--capture-requests]]

Its verdict is the one that gates merging: pull_request_merge counts only this tool's approval, posted as the
GitHub App nn-review1 (the user, 2026-12-10; NN GitHub Accounts and Tokens__hld). Steps, all code
except the review itself:
  1. Read the PR from GitHub (gh, as the GitHub App nn-review1, with a token minted for this run). A PR that is closed, or whose head commit already
     carries this tool's review, ends here: nothing is run or posted.
  2. Fetch the PR head and its base into --repo-dir (a clone of the repo), and diff base...head. A diff over
     PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES is not reviewed (output_state too_large): split it, since
     pull_request_merge needs this tool's approval.
  3. Export the head commit into a temporary folder, where the mini-agent runs and reads, and build its context pack
     from the code_review setup's files on NN's origin/main, read from the NN checkout this tool runs from (fetched
     first), so a PR can't change its own reviewer's rules, PRs in other repos (nedsnodes/nn-gdocs) get NN's rules,
     and the pack stays byte-identical (and cached) across PRs. Since its verdict gates merging, the tool also
     refuses to run unless the NN code it runs from (src/nn) matches origin/main.
  4. Run the mini-agent (NN Mini-Agent__hld) twice, and check each answer against the answer shape before acting on it.
     The first pass gets no context pack, and the find prompt in place of the brief's reporting rules, so it reports
     every problem it suspects. The second gets the pack and the brief in pull_request_mini_agent_review__prompt.md,
     checks those findings, drops the wrong and trivial ones, and looks for broken NN rules, which the first can't know.
  5. Post a GitHub review on the head commit as nn-review1, built only from the answer's checked fields: APPROVE
     or REQUEST_CHANGES. pull_request_merge counts only nn-review1[bot]'s approval of the head commit (the user,
     2026-12-10), so this verdict is the one that lets a PR merge. Its body's last line is a marker naming the
     commit, the base branch it was diffed against and the verdict, which step 1 and pull_request_merge read: a
     retargeted PR has a new diff, so it needs a new review.
  6. If the verdict is request_changes, post one scratchpad entry to the author agent, the branch's first path
     part (code_review_system_manager/TASK goes to code_review_system_manager). Skip it when --repo-dir has the PR's branch
     checked out: git checks a branch out in only one worktree, so the caller is the author, who already has this
     tool's exit code, and an entry to itself would only cost it a watcher turn. Skip it too with
     --no-scratchpad-entry, which the merge gate's launcher (nn.design_to_main.merge.merge_gate.merge_gate_launch) passes: it has no
     Google login, so its caller tells the author.
  7. Append one line per mini-agent run to PULL_REQUEST_MINI_AGENT_REVIEW_LOG_PATH: PR, commit, verdict, cost,
     time and tokens.

--replay-head SHA instead reviews that commit of the PR, open or merged, to measure the reviewer: same steps 2 to 4, with
--effort in place of the setup's (default: claude's own default) and, with --empty-home, claude's HOME an empty temporary
folder (to tell what its home changes; the login must then come from the environment), but its GitHub token can only read, nothing is posted
or logged, and the answer, turns, tokens and refused tool calls go to stdout (output_state replayed, exit 0; error, exit 2,
if there is no usable answer). With
--capture-requests, replay.capture also holds what claude sent to and got from Anthropic's API, with credentials removed
(nn.agent_systems.mini_agents.claude_request_capture__common), to find what differs between two logins or machines.

Stdout is one JSON object. Exit 0 if the mini-agent approves the head commit (with --dry-run, output_state
planned: if it would run), 1 if it requests changes or the PR
was not reviewed (closed or too large), 2 on error.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import NoReturn

from nn.agent_systems.mini_agents.claude_request_capture__common import EMAIL_PATTERN, ClaudeRequestCapture, ClaudeRequestCaptureError
from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    MINI_AGENT_EFFORTS,
    MINI_AGENT_PACK_DIR,
    NN_GDOCS_DEFAULT_BIN,
    MiniAgentContextPack,
    MiniAgentStartError,
    build_mini_agent_context_pack,
    read_mini_agent_setup,
    run_mini_agent_job,
)
from nn.common.prompt_file__common import PromptFileError, read_prompt_file
from nn.identity_and_security.github_token_mint.github_token_mint import (
    GitHubToken,
    GitHubTokenMintError,
    build_github_token_environment,
    mint_github_token,
)

PULL_REQUEST_MINI_AGENT_REVIEW_TOOL_NAME = "pull_request_mini_agent_review"
# Main's code (--project ~/NN) with the working folder off the import path (-P), from the author's own worktree.
PULL_REQUEST_MINI_AGENT_REVIEW_COMMAND = "uv run --project ~/NN python -P -m nn.design_to_main.code_review.pull_request_mini_agent_review"
PULL_REQUEST_MINI_AGENT_REVIEW_EXIT_CODES = {"approve": 0, "planned": 0, "replayed": 0, "request_changes": 1, "not_open": 1, "too_large": 1, "error": 2}
PULL_REQUEST_MINI_AGENT_REVIEW_DEFAULT_REPO = "nedsnodes/NN"
# The review tool reads PRs and posts its verdict as this GitHub App; pull_request_merge counts only its approvals.
PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP = "nn-review1"
# The GitHub review event for each verdict.
PULL_REQUEST_MINI_AGENT_REVIEW_EVENTS = {"approve": "APPROVE", "request_changes": "REQUEST_CHANGES"}
# About 50K tokens of diff: past that a cheap single pass misses too much, and the PR needs the full review.
PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES = 200_000
PULL_REQUEST_MINI_AGENT_REVIEW_LOG_PATH = Path.home() / ".local" / "state" / "nn-agents" / "code-review" / "pull_request_mini_agent_review.jsonl"
PULL_REQUEST_MINI_AGENT_REVIEW_CONFIG_PATH = Path.home() / ".config" / "nn-agents" / "nn-agents.json"
PULL_REQUEST_MINI_AGENT_REVIEW_SETUP_PATH = "src/nn/design_to_main/code_review/code_review__mini_agent_setup.json"
PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_PATH = Path(__file__).with_name("pull_request_mini_agent_review__prompt.md")
# The first pass's standing context, and what it and the second pass are told to do. codex's review uses these three too.
PULL_REQUEST_MINI_AGENT_REVIEW_OPENING_PROMPT_PATH = Path(__file__).with_name("pull_request_mini_agent_review__opening__prompt.md")
PULL_REQUEST_MINI_AGENT_REVIEW_FIND_PROMPT_PATH = Path(__file__).with_name("pull_request_mini_agent_review__find__prompt.md")
PULL_REQUEST_MINI_AGENT_REVIEW_CHECK_PROMPT_PATH = Path(__file__).with_name("pull_request_mini_agent_review__check__prompt.md")
# What this tool's second pass does beyond checking; codex's, whose verdict gates nothing, has its own.
PULL_REQUEST_MINI_AGENT_REVIEW_CHECK_ROLE_PROMPT_PATH = Path(__file__).with_name("pull_request_mini_agent_review__check_role__prompt.md")
# The brief's reporting rules run from the first of these to the second. The first pass gets the find prompt in their place.
BRIEF_RULES_START = "What to look for, per your standing context"
BRIEF_RULES_END = "Answer with exactly one JSON object"
# The NN checkout this file is in: src/nn/design_to_main/code_review/pull_request_mini_agent_review/ is five folders below it.
PULL_REQUEST_MINI_AGENT_REVIEW_NN_DIR = Path(__file__).resolve().parents[5]
PULL_REQUEST_MINI_AGENT_REVIEW_PACK_REF = "origin/main"
# The scratchpad sender; never a named agent's handle, because watchers skip entries a recipient sent to itself.
PULL_REQUEST_MINI_AGENT_REVIEW_SENDER = "code-review-mini-agent"
# This tool's verdict gates merging, so it runs only when the NN code it runs from (this file, its brief and everything
# it imports, all under src/nn) is main's: a PR can't review itself with an edited reviewer. Of the setup's standing
# docs, AGENTS.md is a gate file and the runbooks deliberately aren't: the pack always comes from origin/main, so a PR
# can't change the rules of its own review, and a PR that changes them is reviewed under the old ones.
PULL_REQUEST_MINI_AGENT_REVIEW_SOURCE_PATH = "src/nn"
PULL_REQUEST_MINI_AGENT_REVIEW_MARKER_PREFIX = "<!-- pull_request_mini_agent_review sha="
PULL_REQUEST_MINI_AGENT_REVIEW_MARKER_PATTERN = re.compile(
    re.escape(PULL_REQUEST_MINI_AGENT_REVIEW_MARKER_PREFIX) + r"([0-9a-f]{40}) base=(\S+) verdict=(approve|request_changes) -->"
)
# nn-review1's token is narrowed to the PR's repository and what reviewing needs: read the PR, post the review.
PULL_REQUEST_MINI_AGENT_REVIEW_TOKEN_PERMISSIONS = {"contents": "read", "pull_requests": "write"}
PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES = ("blocking", "important", "minor")
HANDLE_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]*")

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


@dataclass
class PullRequestMiniAgentReviewResult:
    output_state: str = "error"
    repo: str = ""
    number: int = 0
    head_sha: str | None = None
    dry_run: bool = False
    changed: bool | None = False
    review_url: str | None = None
    summary: str | None = None
    findings: list[dict] = field(default_factory=list)
    cost_usd: float | None = None
    wall_s: float | None = None
    planned_actions: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    scratchpad_entry: str | None = None
    replay: dict | None = None

    def to_json(self) -> dict:
        data = {k: v for k, v in self.__dict__.items() if v not in (None, [])}
        data.setdefault("changed", self.changed)
        if not self.dry_run:
            data.pop("dry_run", None)
            data.pop("planned_actions", None)
        return data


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


def read_claude_version(runner: Runner) -> str | None:
    """The installed claude's version for the log (None if it can't say), since how deeply claude reviews can change with it."""
    try:
        return run_command(runner, ["claude", "--version"], timeout=30).stdout.strip() or None
    except PullRequestMiniAgentReviewError:
        return None


def parse_pull_request_mini_agent_review_marker(body: str | None) -> tuple[str, str, str] | None:
    """(sha, base, verdict) from the marker on a review body's last line, or None if that line isn't one.

    Only the last line counts: the tool always writes the marker there, after the mini-agent's text, so a marker
    the PR's text talked the mini-agent into quoting can't stand in for it."""
    lines = (body or "").rstrip().splitlines()
    match = PULL_REQUEST_MINI_AGENT_REVIEW_MARKER_PATTERN.fullmatch(lines[-1].strip()) if lines else None
    return (match[1], match[2], match[3]) if match else None


def find_pull_request_mini_agent_review_verdict(reviews: list[dict], head_sha: str, base_ref: str) -> str | None:
    """The verdict of this tool's latest standing review of head_sha against base_ref, or None if there is none.

    Only nn-review1[bot]'s approvals and change requests count: a marker in anyone else's review, in a comment, or in a
    dismissed review would otherwise stop the tool from posting the approval pull_request_merge needs."""
    verdict = None
    for review in sorted(reviews, key=lambda r: r.get("submitted_at") or ""):
        user = review.get("user") or {}
        if user.get("login") != f"{PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP}[bot]" or user.get("type") != "Bot":
            continue
        if review.get("state") not in ("APPROVED", "CHANGES_REQUESTED"):
            continue
        marker = parse_pull_request_mini_agent_review_marker(review.get("body"))
        if marker and marker[:2] == (head_sha, base_ref):
            verdict = marker[2]
    return verdict


def build_code_fence(text: str) -> str:
    """A backtick fence longer than any backtick run in text, so the text can't close it and escape its data block."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def validate_pull_request_mini_agent_review_answer(answer: dict) -> list[str]:
    """Return why the mini-agent's answer can't be acted on; empty if it matches the answer shape in the prompt."""
    problems = []
    if answer.get("output_state") not in ("approve", "request_changes"):
        problems.append(f"output_state must be approve or request_changes, got {answer.get('output_state')!r}")
    if not isinstance(answer.get("summary"), str) or not answer["summary"].strip():
        problems.append("summary must be a non-empty string")
    findings = answer.get("findings")
    if not isinstance(findings, list):
        return [*problems, "findings must be a list"]
    for i, finding in enumerate(findings):
        if not isinstance(finding, dict):
            problems.append(f"findings[{i}] must be an object")
            continue
        if finding.get("severity") not in PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES:
            problems.append(f"findings[{i}].severity must be one of {list(PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES)}")
        file = finding.get("file")
        if not isinstance(file, str) or not file or file.startswith("/") or ".." in Path(file).parts:
            problems.append(f"findings[{i}].file must be a path relative to the repository root, got {file!r}")
        line = finding.get("line")
        if line is not None and (isinstance(line, bool) or not isinstance(line, int) or line < 1):
            problems.append(f"findings[{i}].line must be a positive integer or null")
        if not isinstance(finding.get("summary"), str) or not finding["summary"].strip():
            problems.append(f"findings[{i}].summary must be a non-empty string")
    return problems


def remove_email_addresses(text: str) -> str:
    """text without email addresses: a reviewer's context can hold the signed-in account's address, and reviews are public."""
    return EMAIL_PATTERN.sub("(email removed)", text)


def build_pull_request_mini_agent_review_body(answer: dict, head_sha: str, base_ref: str, *, model: str, scrub: list[str]) -> str:
    """The GitHub review body, from the answer's checked fields only, with each scrub path (the temp folders) and every
    email address removed."""
    scrub = sorted(set(scrub), key=len, reverse=True)  # longest first, so /private/var/x is removed before /var/x

    def clean(text: str) -> str:
        for path in scrub:
            text = text.replace(path + "/", "").replace(path, ".")
        return " ".join(remove_email_addresses(text).split())

    verdict = "Approve" if answer["output_state"] == "approve" else "Request changes"
    lines = [f"**Mini-agent first review: {verdict}.** {clean(answer['summary'])}", ""]
    for severity in PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES:
        group = [f for f in answer["findings"] if f["severity"] == severity]
        if not group:
            continue
        lines += [f"### {severity.capitalize()}", ""]
        for n, finding in enumerate(group, 1):
            where = f"{finding['file']}:{finding['line']}" if finding.get("line") else finding["file"]
            lines.append(f"{n}. `{clean(where)}`: {clean(finding['summary'])}")
        lines.append("")
    lines.append(
        f"_Read-only review by the code_review mini-agent ({model}) on {head_sha[:7]}; it read the code but ran nothing. "
        f"Posted as {PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP}, whose approval of the head commit is the one pull_request_merge counts._"
    )
    lines.append(f"{PULL_REQUEST_MINI_AGENT_REVIEW_MARKER_PREFIX}{head_sha} base={base_ref} verdict={answer['output_state']} -->")
    return "\n".join(lines)


def find_modules_loaded_outside(allowed: Path, folder: Path) -> list[str]:
    """Modules imported from folder (the caller's working folder, first on sys.path) rather than from allowed or a venv."""
    # The interpreter's own standard library and site-packages are never shadowing, wherever they live (uv keeps
    # Pythons under ~/.local/share/uv, inside a working folder of $HOME).
    interpreter = {Path(sys.prefix).resolve(), Path(sys.base_prefix).resolve()}
    found = []
    for module in list(sys.modules.values()):
        path = getattr(module, "__file__", None)
        if not path:
            continue
        resolved = Path(path).resolve()
        if any(resolved.is_relative_to(prefix) for prefix in interpreter) or ".venv" in resolved.parts:
            continue
        if resolved.is_relative_to(folder) and not resolved.is_relative_to(allowed):
            found.append(str(resolved))
    return sorted(found)


def check_pull_request_mini_agent_review_source_is_main(
    runner: Runner,
    nn_dir: Path,
    ref: str,
    working_folder: Path | None = None,
    command: str = f"{PULL_REQUEST_MINI_AGENT_REVIEW_COMMAND} NUMBER --gdocs-account ACCOUNT",
) -> None:
    """Raise unless nn_dir's src/nn (tracked files as they are on disk, and no untracked ones) matches ref, and no module
    was imported from the working folder instead. command is what the error tells the caller to run."""
    source = PULL_REQUEST_MINI_AGENT_REVIEW_SOURCE_PATH
    # This tool's own src folder is where its NN code must come from; anything else under the working folder shadows it.
    shadowing = find_modules_loaded_outside((Path(__file__).resolve().parents[4]), (working_folder or Path.cwd()).resolve())
    if shadowing:
        raise PullRequestMiniAgentReviewError(
            f"Python loaded {', '.join(shadowing[:3])} from the working folder instead of NN's main code, and this tool's verdict gates "
            f"merging; nothing was run or posted. Run {command} instead, keeping "
            "your other options: -P keeps the working folder off the import path"
        )
    try:
        proc = runner(["git", "-C", str(nn_dir), "diff", "--quiet", ref, "--", source], capture_output=True, text=True, check=False, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PullRequestMiniAgentReviewError(f"could not compare {nn_dir}/{source} with {ref}: {exc}; nothing was run or posted") from exc
    untracked = run_command(runner, ["git", "-C", str(nn_dir), "ls-files", "--others", "--exclude-standard", "--", source]).stdout.strip()
    if proc.returncode not in (0, 1):
        raise PullRequestMiniAgentReviewError(f"could not compare {nn_dir}/{source} with {ref}: {proc.stderr.strip()[:300]}; nothing was run or posted")
    if proc.returncode == 1 or untracked:
        raise PullRequestMiniAgentReviewError(
            f"the NN code this tool runs from ({nn_dir}/{source}) differs from {ref}, and its verdict gates merging; nothing was run or "
            f"posted. Run main's copy from your worktree: git -C ~/NN pull --ff-only, then {command}, "
            "keeping your other options"
        )


def find_pull_request_author_agent(branch: str) -> str:
    """The named agent that owns a branch AGENT/TASK; nn-leader when the branch has no agent prefix."""
    prefix = branch.split("/", 1)[0]
    return prefix if "/" in branch and HANDLE_PATTERN.fullmatch(prefix) else "nn-leader"


def is_pull_request_branch_checked_out(runner: Runner, repo_dir: Path, branch: str) -> bool:
    """True when repo_dir has branch checked out, so the caller is the PR's author; False when detached or on another branch."""
    return run_command(runner, ["git", "-C", str(repo_dir), "branch", "--show-current"]).stdout.strip() == branch


def extract_git_tree(runner: Runner, repo_dir: Path, ref: str, dest: Path, paths: list[str] | None = None) -> None:
    """Write ref's files (or just paths) into dest, through git archive, refusing links and absolute paths."""
    proc = run_command(runner, ["git", "-C", str(repo_dir), "archive", "--format=tar", ref, *(["--", *paths] if paths else [])], binary=True)
    with tarfile.open(fileobj=io.BytesIO(proc.stdout)) as tar:
        tar.extractall(dest, filter="data")


def append_pull_request_mini_agent_review_log(log_path: Path, entry: dict) -> str | None:
    """Append one JSON line to the cost log; return a warning instead of failing the review if it can't."""
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except OSError as exc:
        return f"the review is done, but its cost line wasn't logged to {log_path}: {exc}; make that folder writable"
    return None


def read_pull_request_mini_agent_review_scratchpad_id(config_path: Path) -> str:
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PullRequestMiniAgentReviewError(f"can't read config {config_path}: {exc}; pass --config with the nn-agents config file") from exc
    scratchpad_id = raw.get("scratchpad_id") if isinstance(raw, dict) else None
    if not isinstance(scratchpad_id, str) or not scratchpad_id.strip():
        raise PullRequestMiniAgentReviewError(f"config {config_path} has no scratchpad_id; add the scratchpad's doc ID under that key")
    return scratchpad_id


def build_empty_home_runner(runner: Runner, empty_home: Path) -> Runner:
    """A runner that starts claude with HOME=empty_home. claude's deny rules written with ~ then name the real home, so
    the reviewer still can't read the keys there."""

    def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
        # "//" starts an absolute path in claude's rules.
        cmd = [part.replace("(~/", f"(/{Path.home()}/") for part in cmd]
        return runner(cmd, **kwargs | {"env": kwargs["env"] | {"HOME": str(empty_home)}})

    return run


def read_pull_request_mini_agent_review_prompt(path: Path, **fields: object) -> str:
    try:
        return read_prompt_file(path, **fields)
    except PromptFileError as exc:
        raise PullRequestMiniAgentReviewError(str(exc)) from exc


def build_find_brief_template(template: str) -> str:
    """The brief's template for the first pass: the find prompt in place of the reporting rules."""
    start = template.find(BRIEF_RULES_START)
    end = template.find(BRIEF_RULES_END, start)
    if start < 0 or end < 0:
        raise PullRequestMiniAgentReviewError(
            f"{PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_PATH} no longer has {BRIEF_RULES_START!r} followed by {BRIEF_RULES_END!r}, "
            f"so the first pass can't replace the rules between them; update BRIEF_RULES_START and BRIEF_RULES_END in {Path(__file__).name}"
        )
    find = read_pull_request_mini_agent_review_prompt(PULL_REQUEST_MINI_AGENT_REVIEW_FIND_PROMPT_PATH).replace("{", "{{").replace("}", "}}")
    return f"{template[:start]}{find}\n\n{template[end:]}"


def build_check_brief(brief: str, findings: list[dict], role: str) -> str:
    """The second pass's brief: the whole brief, then the first pass's findings to check, and role, what this reviewer does beyond that."""
    candidates = json.dumps([{key: finding.get(key) for key in ("file", "line", "summary")} for finding in findings], indent=1)
    check = read_pull_request_mini_agent_review_prompt(PULL_REQUEST_MINI_AGENT_REVIEW_CHECK_PROMPT_PATH, candidates=candidates, role=role)
    return f"{brief}\n\n{check}"


def run_two_pass_review(run_job: Callable[[MiniAgentContextPack, str], dict], pack: MiniAgentContextPack, find_brief: str, brief: str) -> dict:
    """Run the find pass, then the check pass on what it found; return the record of the last pass, with both passes' costs.

    A pass that fails ends the review with its record, so unchecked findings are never returned as an answer."""
    opening = read_pull_request_mini_agent_review_prompt(PULL_REQUEST_MINI_AGENT_REVIEW_OPENING_PROMPT_PATH)
    first = run_job(MiniAgentContextPack(text=opening, sha256=hashlib.sha256(opening.encode("utf-8")).hexdigest()), find_brief)
    if first["output_state"] != "answered":
        return first
    problems = validate_pull_request_mini_agent_review_answer(first["answer"])
    if problems:
        return {**{k: v for k, v in first.items() if k != "answer"}, "output_state": "error", "reasons": [f"first pass: {p}" for p in problems]}
    candidates = first["answer"]["findings"]
    role = read_pull_request_mini_agent_review_prompt(PULL_REQUEST_MINI_AGENT_REVIEW_CHECK_ROLE_PROMPT_PATH)
    second = run_job(pack, build_check_brief(brief, candidates, role))
    totals = {k: (first.get(k) or 0) + (second.get(k) or 0) for k in PASS_TOTAL_KEYS if first.get(k) is not None or second.get(k) is not None}
    return {**second, **totals, "candidates": len(candidates)}


def review_pull_request_with_mini_agent(
    repo: str,
    number: int,
    *,
    repo_dir: Path,
    gdocs_account: str | None,
    scratchpad_id: str | None,
    dry_run: bool = False,
    runner: Runner = subprocess.run,
    pack_dir: Path = MINI_AGENT_PACK_DIR,
    log_path: Path = PULL_REQUEST_MINI_AGENT_REVIEW_LOG_PATH,
    nn_gdocs_bin: Path = NN_GDOCS_DEFAULT_BIN,
    nn_dir: Path = PULL_REQUEST_MINI_AGENT_REVIEW_NN_DIR,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    result: PullRequestMiniAgentReviewResult | None = None,
    github_env: dict[str, str] | None = None,
    replay_head: str | None = None,
    replay_effort: str | None = None,
    replay_empty_home: bool = False,
    replay_capture_requests: bool = False,
) -> PullRequestMiniAgentReviewResult:
    """Review the PR, filling result as it goes, so a caller that catches an error still reports what was done.

    With replay_head, review that commit instead and return before anything is posted or logged."""
    result = result or PullRequestMiniAgentReviewResult(repo=repo, number=number, dry_run=dry_run)
    pr = json.loads(run_command(runner, ["gh", "api", f"repos/{repo}/pulls/{number}"], env=github_env).stdout)
    head_sha, branch, base_ref = pr["head"]["sha"], pr["head"]["ref"], pr["base"]["ref"]
    if replay_head:
        head_sha = replay_head
    result.head_sha = head_sha
    if pr["state"] != "open" and not replay_head:
        result.output_state = "not_open"
        result.reasons.append(f"PR {number} in {repo} is {pr['state']}, so it was not reviewed; nothing to do")
        return result
    pages = json.loads(run_command(runner, ["gh", "api", "--paginate", "--slurp", f"repos/{repo}/pulls/{number}/reviews"], env=github_env).stdout)
    prior = find_pull_request_mini_agent_review_verdict([r for page in pages for r in page], head_sha, base_ref)
    if prior and not replay_head:
        result.output_state = prior
        result.reasons.append(f"head {head_sha[:7]} on {base_ref} already has this tool's review ({prior}); push a new commit to review again")
        return result

    base = f"origin/{base_ref}"
    run_command(runner, ["git", "-C", str(repo_dir), "fetch", "--quiet", "origin", f"+refs/heads/{base_ref}:refs/remotes/{base}", f"refs/pull/{number}/head"])
    try:
        run_command(runner, ["git", "-C", str(repo_dir), "cat-file", "-e", f"{head_sha}^{{commit}}"])
    except PullRequestMiniAgentReviewError as exc:
        raise PullRequestMiniAgentReviewError(
            f"PR {number}'s head {head_sha[:7]} is not in {repo_dir} after fetching; it was force-pushed while this ran, so run this again"
        ) from exc
    # Read as bytes, since a file in the PR may not be UTF-8.
    diff = run_command(runner, ["git", "-C", str(repo_dir), "diff", f"{base}...{head_sha}"], binary=True).stdout.decode("utf-8", "replace")
    diff_stat = run_command(runner, ["git", "-C", str(repo_dir), "diff", "--stat=150", f"{base}...{head_sha}"]).stdout
    if len(diff.encode("utf-8")) > PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES:
        result.output_state = "too_large"
        result.reasons.append(
            f"PR {number}'s diff is {len(diff.encode('utf-8'))} bytes, over the {PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES}-byte cap for a single "
            "mini-agent pass; nothing was posted, and pull_request_merge needs this tool's approval. Split the PR into smaller ones"
        )
        return result

    with tempfile.TemporaryDirectory(prefix="nn-pr-review-") as tmp:
        head_dir, base_dir = Path(tmp) / "head", Path(tmp) / "base"
        head_dir.mkdir()
        base_dir.mkdir()
        extract_git_tree(runner, repo_dir, head_sha, head_dir)
        pack_ref = PULL_REQUEST_MINI_AGENT_REVIEW_PACK_REF
        try:
            run_command(runner, ["git", "-C", str(nn_dir), "fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main"])
        except PullRequestMiniAgentReviewError as exc:
            raise PullRequestMiniAgentReviewError(
                f"could not fetch NN's main into {nn_dir}, where the reviewer's rules come from ({exc}); nothing was run or posted. "
                "Check the network and that git -C NN-CHECKOUT remote get-url origin works, then run this again"
            ) from exc
        check_pull_request_mini_agent_review_source_is_main(runner, nn_dir, pack_ref)
        extract_git_tree(runner, nn_dir, pack_ref, base_dir, [PULL_REQUEST_MINI_AGENT_REVIEW_SETUP_PATH])
        try:
            setup = read_mini_agent_setup(base_dir / PULL_REQUEST_MINI_AGENT_REVIEW_SETUP_PATH)
            extract_git_tree(runner, nn_dir, pack_ref, base_dir, list(setup.files))
            pack = build_mini_agent_context_pack(setup, base_dir)
        except MiniAgentStartError as exc:
            raise PullRequestMiniAgentReviewError(f"the code_review setup on {pack_ref} in {nn_dir} is unusable: {exc}") from exc
        description = (pr.get("body") or "").strip() or "(none)"
        template = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_PATH.read_text(encoding="utf-8")
        brief_fields = {
            "number": number,
            "repo": repo,
            "title": pr["title"],
            "description": description,
            "description_fence": build_code_fence(description),
            "branch": branch,
            "head_sha": head_sha,
            "base_ref": base,
            "files_changed": pr.get("changed_files"),
            "additions": pr.get("additions"),
            "deletions": pr.get("deletions"),
            "diff_stat": diff_stat.rstrip(),
            "diff": diff.rstrip(),
            "diff_fence": build_code_fence(diff),
        }
        find_brief, brief = build_find_brief_template(template).format(**brief_fields), template.format(**brief_fields)
        if replay_head:
            setup = replace(setup, effort=replay_effort)

        def run_pass(pass_pack: MiniAgentContextPack, pass_brief: str, runner: Runner = runner) -> dict:
            return run_mini_agent_job(setup, pass_pack, pass_brief, cwd=head_dir, pack_dir=pack_dir, runner=runner)

        if replay_head:
            empty_home = Path(tmp) / "home"
            empty_home.mkdir()

            def run_replay(claude_runner: Runner) -> dict:
                job_runner = build_empty_home_runner(claude_runner, empty_home) if replay_empty_home else claude_runner
                return run_two_pass_review(partial(run_pass, runner=job_runner), pack, find_brief, brief)

            if replay_capture_requests:
                try:
                    with ClaudeRequestCapture() as capture:
                        record = run_replay(capture.build_runner(runner))
                    record["capture"] = capture.build_report()
                except ClaudeRequestCaptureError as exc:
                    raise PullRequestMiniAgentReviewError(f"--capture-requests failed: {exc}") from exc
            else:
                record = run_replay(runner)
            result.replay = {**record, "effort": setup.effort, "empty_home": replay_empty_home, "claude_version": read_claude_version(runner)}
            answered = record["output_state"] == "answered"
            problems = validate_pull_request_mini_agent_review_answer(record["answer"]) if answered else record.get("reasons", [])
            result.output_state = "replayed" if answered and not problems else "error"
            result.reasons += problems
            return result
        author_agent = find_pull_request_author_agent(branch)
        author_is_caller = is_pull_request_branch_checked_out(runner, repo_dir, branch)
        if dry_run:
            result.output_state = "planned"
            result.changed = True
            result.planned_actions = [
                f"run the code_review mini-agent ({setup.model}) twice on {head_sha[:7]}, to find problems and then to check them with a {len(brief)}-character brief and pack {pack.sha256[:12]}",
                f"post its verdict (APPROVE or REQUEST_CHANGES) as {PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP} on PR {number} in {repo} at {head_sha[:7]}",
                f"if it requests changes, post no scratchpad entry: {repo_dir} has {branch} checked out, so you are its author"
                if author_is_caller
                else "if it requests changes, post no scratchpad entry (--no-scratchpad-entry): tell its author yourself"
                if gdocs_account is None
                else f"if it requests changes, post a scratchpad entry to {author_agent} as {gdocs_account}",
                f"append a cost line to {log_path}",
            ]
            return result
        record = run_two_pass_review(run_pass, pack, find_brief, brief)
        result.cost_usd, result.wall_s = record.get("cost_usd"), record.get("wall_s")
        log_entry = {
            "time": now().isoformat(timespec="seconds"),
            "repo": repo,
            "number": number,
            "head_sha": head_sha,
            "additions": pr.get("additions"),
            "deletions": pr.get("deletions"),
            "diff_bytes": len(diff.encode("utf-8")),
            "model": record.get("model"),
            "effort": setup.effort,
            "claude_version": read_claude_version(runner),
            "mini_agent_output_state": record["output_state"],
            **{k: record.get(k) for k in (*PASS_TOTAL_KEYS, "candidates")},
        }
        answer = record.get("answer")
        problems = validate_pull_request_mini_agent_review_answer(answer) if record["output_state"] == "answered" else record.get("reasons", [])
        if problems:
            log_entry["verdict"] = None
            warning = append_pull_request_mini_agent_review_log(log_path, log_entry)
            result.warnings += [warning] if warning else []
            raise PullRequestMiniAgentReviewError(
                f"the mini-agent's answer ({record['output_state']}) can't be used, so nothing was posted: {'; '.join(problems)[:500]}. "
                f"Run this again once; if it fails the same way, tell code_review_system_manager on the scratchpad"
            )
        if any(f["severity"] in ("blocking", "important") for f in answer["findings"]):
            answer["output_state"] = "request_changes"  # the prompt's rule; the findings, not the label, decide
        log_entry["verdict"] = answer["output_state"]
        log_entry["findings"] = {s: sum(f["severity"] == s for f in answer["findings"]) for s in PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES}
        warning = append_pull_request_mini_agent_review_log(log_path, log_entry)
        result.warnings += [warning] if warning else []
        body = build_pull_request_mini_agent_review_body(
            answer, head_sha, base_ref, model=setup.model, scrub=[str(head_dir), str(head_dir.resolve()), tmp, str(Path(tmp).resolve())]
        )

    result.changed = None  # from here a failure may come after GitHub saved the review
    try:
        posted = json.loads(
            run_command(
                runner,
                [
                    "gh",
                    "api",
                    "-X",
                    "POST",
                    f"repos/{repo}/pulls/{number}/reviews",
                    "-f",
                    f"commit_id={head_sha}",
                    "-f",
                    f"event={PULL_REQUEST_MINI_AGENT_REVIEW_EVENTS[answer['output_state']]}",
                    "-f",
                    f"body={body}",
                ],
                env=github_env,
            ).stdout
        )
    except (PullRequestMiniAgentReviewError, json.JSONDecodeError) as exc:
        raise PullRequestMiniAgentReviewError(
            f"posting the review failed ({exc}), but GitHub may have saved it. Run this again: it does nothing if the review for {head_sha[:7]} is there, "
            "and posts it if not"
        ) from exc
    result.changed = True
    result.output_state = answer["output_state"]
    result.summary = answer["summary"]
    result.findings = answer["findings"]
    result.review_url = posted.get("html_url")
    if result.output_state == "request_changes" and author_is_caller:
        result.scratchpad_entry = f"skipped: {repo_dir} has {branch} checked out, so you are its author"
    elif result.output_state == "request_changes" and (gdocs_account is None or scratchpad_id is None):
        result.scratchpad_entry = f"skipped (--no-scratchpad-entry): tell {author_agent} yourself"
    elif result.output_state == "request_changes":
        text = (
            f"The code_review mini-agent requests changes on NN PR {number} ({pr['title']}) at {head_sha[:7]}: {result.review_url}. "
            "Fix them in a new commit, then rerun pull_request_mini_agent_review; its approval is the one pull_request_merge counts."
        )
        cmd = [
            str(nn_gdocs_bin),
            "--account",
            gdocs_account,
            "entry-post",
            scratchpad_id,
            "--from",
            PULL_REQUEST_MINI_AGENT_REVIEW_SENDER,
            "--to",
            author_agent,
            text,
        ]
        try:
            run_command(runner, cmd, timeout=120)
            result.scratchpad_entry = f"posted to {author_agent}"
        except PullRequestMiniAgentReviewError as exc:
            result.scratchpad_entry = "failed"
            result.warnings.append(f"the review is posted, but the scratchpad entry to {author_agent} failed ({exc}); tell {author_agent} yourself")
    return result


class PullRequestMiniAgentReviewArgumentParser(argparse.ArgumentParser):
    """argparse, with its error line starting with the tool's name."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"{PULL_REQUEST_MINI_AGENT_REVIEW_TOOL_NAME}: error: {message}\n")


def print_pull_request_mini_agent_review_stderr(message: str) -> None:
    print(f"{PULL_REQUEST_MINI_AGENT_REVIEW_TOOL_NAME}: {' '.join(message.split())}", file=sys.stderr)


def parse_commit_sha(text: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}", text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a full 40-character commit SHA")
    return text


def run_pull_request_mini_agent_review_cli(
    argv: list[str] | None = None,
    *,
    runner: Runner = subprocess.run,
    mint_token: Callable[..., GitHubToken] = mint_github_token,
    **kwargs,
) -> int:
    parser = PullRequestMiniAgentReviewArgumentParser(
        prog=PULL_REQUEST_MINI_AGENT_REVIEW_COMMAND,
        description=(
            "Exit 0 if the mini-agent approves the head commit (with --dry-run: if it would run), 1 if it requests changes or the PR was not reviewed (closed or too large), 2 on error. "
            f"Runs the code_review mini-agent on a PR and posts its verdict as the GitHub App {PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP}: "
            "an approval (the only one pull_request_merge counts) or a change request."
        ),
        allow_abbrev=False,
    )
    parser.add_argument("number", type=int, help="PR number")
    parser.add_argument("--repo", default=PULL_REQUEST_MINI_AGENT_REVIEW_DEFAULT_REPO, help="owner/repo (default nedsnodes/NN)")
    parser.add_argument(
        "--repo-dir", type=Path, default=Path.cwd(), help="a clone of the repo to fetch into (default: current folder); its checkout is not changed"
    )
    entry = parser.add_mutually_exclusive_group(required=True)
    entry.add_argument("--gdocs-account", help="your own nn-gdocs account (agy, claude or codex), for the scratchpad entry")
    entry.add_argument(
        "--no-scratchpad-entry",
        action="store_true",
        help="post no scratchpad entry when it requests changes (the merge gate's launcher, which has no Google login)",
    )
    parser.add_argument("--config", type=Path, default=PULL_REQUEST_MINI_AGENT_REVIEW_CONFIG_PATH, help="nn-agents config holding scratchpad_id")
    parser.add_argument("--dry-run", action="store_true", help="read the PR and build the brief; run no mini-agent and post nothing")
    parser.add_argument("--replay-head", type=parse_commit_sha, metavar="SHA", help="review this commit of the PR, post and log nothing, and print the run")
    parser.add_argument("--effort", choices=MINI_AGENT_EFFORTS, help="with --replay-head: claude's effort (default: claude's own default)")
    parser.add_argument("--empty-home", action="store_true", help="with --replay-head: run claude with an empty HOME")
    parser.add_argument(
        "--capture-requests", action="store_true", help="with --replay-head: add claude's API requests and answers to the output, credentials removed"
    )
    args = parser.parse_args(argv)
    if args.capture_requests and not args.replay_head:
        parser.error("--capture-requests needs --replay-head")
    if args.empty_home and not args.replay_head:
        parser.error("--empty-home needs --replay-head")
    if args.effort and not args.replay_head:
        parser.error("--effort needs --replay-head: a real review uses the setup's effort")
    if args.replay_head and args.dry_run:
        parser.error("--replay-head posts nothing, so it takes no --dry-run")
    result = PullRequestMiniAgentReviewResult(repo=args.repo, number=args.number, dry_run=args.dry_run)
    try:
        scratchpad_id = None if args.no_scratchpad_entry else read_pull_request_mini_agent_review_scratchpad_id(args.config)
        permissions = PULL_REQUEST_MINI_AGENT_REVIEW_TOKEN_PERMISSIONS
        if args.replay_head:
            permissions = dict.fromkeys(permissions, "read")
        token = mint_token(PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP, [args.repo.rpartition("/")[2]], permissions)
        review_pull_request_with_mini_agent(
            args.repo,
            args.number,
            repo_dir=args.repo_dir,
            gdocs_account=args.gdocs_account,
            scratchpad_id=scratchpad_id,
            dry_run=args.dry_run,
            runner=runner,
            result=result,
            github_env=build_github_token_environment(token, dict(os.environ)),
            replay_head=args.replay_head,
            replay_effort=args.effort,
            replay_empty_home=args.empty_home,
            replay_capture_requests=args.capture_requests,
            **kwargs,
        )
    except (PullRequestMiniAgentReviewError, GitHubTokenMintError, json.JSONDecodeError, KeyError) as exc:
        result.output_state = "error"
        result.reasons.append(str(exc))
    except Exception as exc:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        result.output_state = "error"
        result.changed = None
        result.reasons.append(
            f"unexpected {type(exc).__name__}: {exc}. A review may already be posted; check before running this again: "
            f"gh pr view {args.number} --repo {args.repo} --comments"
        )
    if result.output_state == "error":
        print_pull_request_mini_agent_review_stderr(f"error: {result.reasons[0] if result.reasons else 'unknown'}")
    for warning in result.warnings:
        print_pull_request_mini_agent_review_stderr(f"warning: {warning}")
    json.dump(result.to_json(), sys.stdout, indent=2)
    sys.stdout.write("\n")
    return PULL_REQUEST_MINI_AGENT_REVIEW_EXIT_CODES[result.output_state]


if __name__ == "__main__":
    print_pull_request_mini_agent_review_stderr(f"run it as: {PULL_REQUEST_MINI_AGENT_REVIEW_COMMAND}")
    sys.exit(2)
