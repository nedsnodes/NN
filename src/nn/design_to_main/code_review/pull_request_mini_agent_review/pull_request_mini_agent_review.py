"""Review one NN pull request with the code_review mini-agent and post its review on GitHub as a comment.

Usage:
    uv run --project ~/NN python -P -m nn.design_to_main.code_review.pull_request_mini_agent_review NUMBER
        [--repo OWNER/REPO] [--repo-dir DIR] [--dry-run] [--review_past_commit SHA [--effort LEVEL]]

Its verdict gates merging: pull_request_merge needs this tool's approval, posted as the
GitHub App nn-review1, besides codex's or agy's (the user, 2026-12-10; NN GitHub Accounts and Tokens__hld). Steps, all code
except the review itself:
  1. Read the PR from GitHub (gh, as the GitHub App nn-review1, with a token minted for this run). A PR that is closed, or whose head commit already
     carries this tool's review of the description as it is now, ends here: nothing is run or posted.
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
     or REQUEST_CHANGES. pull_request_merge merges no PR without nn-review1[bot]'s approval of the head commit (the user,
     2026-12-10). Its body's last line is a marker naming the
     commit, the base branch it was diffed against and the verdict, which step 1 and pull_request_merge read: a
     retargeted PR has a new diff, so it needs a new review.
  6. Append one line per review to PULL_REQUEST_MINI_AGENT_REVIEW_LOG_PATH: PR, commit, context pack, verdict, the
     findings kept and dropped, cost, time and tokens.

--review_past_commit SHA instead reviews that commit of the PR, open or merged, to measure the reviewer: same steps 2 to 4, with
--effort in place of the setup's (default: claude's own default), but its GitHub token can only read, nothing is posted
or logged, and the answer, turns, tokens and refused tool calls go to stdout (output_state replayed, exit 0; error, exit 2,
if there is no usable answer).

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
import signal
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    MINI_AGENT_EFFORTS,
    MINI_AGENT_PACK_DIR,
    MiniAgentContextPack,
    MiniAgentSetup,
    MiniAgentStartError,
    build_mini_agent_context_pack,
    read_mini_agent_setup,
    run_mini_agent_job,
)
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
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
# The review tool reads PRs and posts its verdict as this GitHub App; pull_request_merge merges no PR without its approval.
PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP = "nn-review1"
# The GitHub review event for each verdict.
PULL_REQUEST_MINI_AGENT_REVIEW_EVENTS = {"approve": "APPROVE", "request_changes": "REQUEST_CHANGES"}
# About 50K tokens of diff: past that a cheap single pass misses too much, and the PR needs the full review.
PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES = 200_000
PULL_REQUEST_MINI_AGENT_REVIEW_LOG_PATH = Path.home() / ".local" / "state" / "nn-agents" / "code-review" / "pull_request_mini_agent_review.jsonl"
PULL_REQUEST_MINI_AGENT_REVIEW_SETUP_PATH = "src/nn/design_to_main/code_review/code_review__mini_agent_setup.json"
# A one-week trial: the real reviews of pull requests with an even number get only these files in place of the setup's.
SMALL_PACK_FILES = ("src/nn/test_systems/docs/tests_worth_writing_rules.md", "src/nn/tools/tool_rules_4_to_6__prompt.md")
PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER = Path(__file__).parent
PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_PATH = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER / "pull_request_mini_agent_review__prompt.md"
# The first pass's standing context, and what it and the second pass are told to do. codex's review uses these three too.
PULL_REQUEST_MINI_AGENT_REVIEW_OPENING_PROMPT_PATH = Path(__file__).with_name("pull_request_mini_agent_review_opening__prompt.md")
PULL_REQUEST_MINI_AGENT_REVIEW_FIND_PROMPT_PATH = Path(__file__).with_name("pull_request_mini_agent_review_find__prompt.md")
PULL_REQUEST_MINI_AGENT_REVIEW_CHECK_PROMPT_PATH = Path(__file__).with_name("pull_request_mini_agent_review_check__prompt.md")
# What this tool's second pass does beyond checking; codex's and agy's have their own.
PULL_REQUEST_MINI_AGENT_REVIEW_CHECK_ROLE_PROMPT_PATH = Path(__file__).with_name("pull_request_mini_agent_review_check_role__prompt.md")
# The brief's reporting rules run from the first of these to the second. The first pass gets the find prompt in their place.
BRIEF_RULES_START = "What to look for, per your standing context"
BRIEF_RULES_END = "Answer with exactly one JSON object"
# The NN checkout this file is in: src/nn/design_to_main/code_review/pull_request_mini_agent_review/ is five folders below it.
PULL_REQUEST_MINI_AGENT_REVIEW_NN_DIR = Path(__file__).resolve().parents[5]
PULL_REQUEST_MINI_AGENT_REVIEW_RULES_COMMIT = "origin/main"
# This tool's verdict gates merging, so it runs only when the NN code it runs from (this file, its brief and everything
# it imports, all under src/nn) is main's: a PR can't review itself with an edited reviewer. The setup's
# standing docs always come from origin/main too, so a PR can't change the rules of its own review, and a PR that changes them is reviewed under the old ones.
PULL_REQUEST_MINI_AGENT_REVIEW_SOURCE_PATH = "src/nn"
PULL_REQUEST_MINI_AGENT_REVIEW_MARKER_PREFIX = "<!-- pull_request_mini_agent_review sha="
PULL_REQUEST_MINI_AGENT_REVIEW_MARKER_PATTERN = re.compile(
    re.escape(PULL_REQUEST_MINI_AGENT_REVIEW_MARKER_PREFIX) + r"([0-9a-f]{40}) base=(\S+) verdict=(approve|request_changes) -->"
)
# nn-review1's token is narrowed to the PR's repository and what reviewing needs: read the PR, post the review.
PULL_REQUEST_MINI_AGENT_REVIEW_TOKEN_PERMISSIONS = {"contents": "read", "pull_requests": "write"}
PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES = ("blocking", "important", "minor")
REVIEW_FINDING_KINDS = ("failure", "broken_rule", "missing_test", "over_engineering", "exposed_data", "git_doc")
REVIEW_KINDS_WITH_EVIDENCE = ("failure", "broken_rule")
REVIEW_FINDING_KEYS = ("severity", "kind", "file", "line", "summary", "evidence_file", "evidence_quote")
# What claude says when its sign-in is missing, expired or revoked. No field of its JSON output marks all of these.
CLAUDE_SIGN_IN_FAILURE_PATTERN = re.compile(r"Please run /login|Failed to authenticate")
# What claude says when its account has used up its share, such as "You've hit your weekly limit · resets Jan 2, 2027, 3am (America/Los_Angeles)".
# It doesn't always name a time. The other wordings stand in claude's program.
CLAUDE_USAGE_LIMIT_PATTERN = re.compile(
    r"(?i)(?:You've hit your [^\n]*?limit|You're out of (?:extra usage|usage credits)|(?:Claude (?:AI )?)?usage limit reached)[^\n]*"
)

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


def hash_description(description: str | None) -> str:
    """What a review's description line holds, to tell whether the PR's description has changed since."""
    return hashlib.sha256("\n".join((description or "").split()).encode()).hexdigest()[:16]


def build_description_line(description: str | None) -> str:
    """The line above the marker of every posted review: which description its reviewer read."""
    return f"<!-- reviewed_description {hash_description(description)} -->"


def parse_description_line(body: str | None) -> str | None:
    """The hash on the line above the marker of a review's body, or None if there is none, as in older reviews."""
    lines = (body or "").rstrip().splitlines()
    match = re.fullmatch(r"<!-- reviewed_description ([0-9a-f]{16}) -->", lines[-2].strip()) if len(lines) > 1 else None
    return match[1] if match else None


def find_pull_request_mini_agent_review_verdict(reviews: list[dict], head_sha: str, base_ref: str, description: str | None) -> str | None:
    """The verdict of this tool's latest standing review of head_sha against base_ref, or None if there is none, or if the
    description has changed since that review.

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
            verdict = marker[2] if parse_description_line(review.get("body")) == hash_description(description) else None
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
        if finding.get("kind") not in REVIEW_FINDING_KINDS:
            problems.append(f"findings[{i}].kind must be one of {list(REVIEW_FINDING_KINDS)}")
        for key in ("evidence_file", "evidence_quote"):
            if not isinstance(finding.get(key), str | None):
                problems.append(f"findings[{i}].{key} must be a string or null")
    return problems


def simplify_quoted_text(text: str) -> str:
    """text without what a copied quote may lack: line breaks, indents, and Markdown's backslashes, stars and backticks."""
    return " ".join(re.sub(r"[\\*`]", "", text).split())


def find_quoted_text(quote: str, file: str, *, head_dir: Path, pack_text: str, description: str | None) -> str | None:
    """Where the quote stands: in the file of the head that is named, in the PR's description or in the reviewer's rules. None: in none of them."""
    path, wanted = head_dir / file, simplify_quoted_text(quote)
    in_head = file and ".." not in Path(file).parts and path.resolve().is_relative_to(head_dir.resolve()) and path.is_file()
    rules = file if not in_head and f"= FILE: {file} =" in pack_text else "NN's rules"  # a page of the rules, when the PR is in another repo
    places = [(file, path.read_text(encoding="utf-8", errors="replace") if in_head else ""), ("the description", description or ""), (rules, pack_text)]
    return next((place for place, text in places if wanted and wanted in simplify_quoted_text(text)), None)


def drop_findings_without_evidence(answer: dict, *, head_dir: Path, pack_text: str, description: str | None) -> list[dict]:
    """Keep in answer only the findings whose evidence is there, set its verdict from those, and return the dropped ones.

    A failure must quote the real case that triggers it, and a broken rule the rule's words (REVIEW_KINDS_WITH_EVIDENCE). The
    summary of a kept finding then also gives the quote, so every place that shows the finding shows its case."""
    kept, dropped = [], []
    for finding in answer["findings"]:
        if finding["kind"] in REVIEW_KINDS_WITH_EVIDENCE:
            quote = (finding.get("evidence_quote") or "").strip()
            place = find_quoted_text(quote, finding.get("evidence_file") or "", head_dir=head_dir, pack_text=pack_text, description=description)
            if place is None:
                dropped.append(finding)
                continue
            label, ticks = "Real case" if finding["kind"] == "failure" else "Rule", build_code_fence(quote)
            finding = {**finding, "summary": f"{finding['summary'].rstrip()} {label} ({place}): {ticks} {quote} {ticks}"}
        kept.append(finding)
    answer["findings"] = kept
    answer["output_state"] = "request_changes" if any(f["severity"] in ("blocking", "important") for f in kept) else "approve"
    return dropped


EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def remove_email_addresses(text: str) -> str:
    """text without email addresses: a reviewer's context can hold the signed-in account's address, and reviews are public."""
    return EMAIL_PATTERN.sub("(email removed)", text)


def build_pull_request_mini_agent_review_body(answer: dict, head_sha: str, base_ref: str, description: str | None, *, model: str, scrub: list[str]) -> str:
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
        f"Posted as {PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP}, whose approval of the head commit every merge needs, besides nn-codex's or nn-agy's._"
    )
    lines.append(build_description_line(description))
    lines.append(f"{PULL_REQUEST_MINI_AGENT_REVIEW_MARKER_PREFIX}{head_sha} base={base_ref} verdict={answer['output_state']} -->")
    return "\n".join(lines)


def check_pull_request_mini_agent_review_source_is_main(
    runner: Runner,
    nn_dir: Path,
    ref: str,
) -> None:
    """Raise unless nn_dir's src/nn (tracked files as they are on disk, and no untracked ones) matches ref."""
    source = PULL_REQUEST_MINI_AGENT_REVIEW_SOURCE_PATH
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
            f"posted. Run main's copy from your worktree: git -C ~/NN pull --ff-only, then {PULL_REQUEST_MINI_AGENT_REVIEW_COMMAND} NUMBER, "
            "keeping your other options"
        )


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


def read_pull_request_mini_agent_review_prompt(path: Path, **fields: object) -> str:
    try:
        return read_prompt_file(path, **fields)
    except PromptFileError as exc:
        raise PullRequestMiniAgentReviewError(str(exc)) from exc


def build_find_brief_template(template: str, prompts: Path = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER) -> str:
    """The brief's template for the first pass: the find prompt in place of the reporting rules. prompts is the folder to read it from."""
    start = template.find(BRIEF_RULES_START)
    end = template.find(BRIEF_RULES_END, start)
    if start < 0 or end < 0:
        raise PullRequestMiniAgentReviewError(
            f"{prompts / PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_PATH.name} doesn't have {BRIEF_RULES_START!r} followed by {BRIEF_RULES_END!r}, "
            "so the first pass can't replace the rules between them. Put both phrases back into that file. To change them for good, change "
            f"BRIEF_RULES_START and BRIEF_RULES_END in {Path(__file__).name} in the same pull request"
        )
    find = read_pull_request_mini_agent_review_prompt(prompts / PULL_REQUEST_MINI_AGENT_REVIEW_FIND_PROMPT_PATH.name).replace("{", "{{").replace("}", "}}")
    return f"{template[:start]}{find}\n\n{template[end:]}"


def build_check_brief(brief: str, findings: list[dict], role: str, prompts: Path = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER) -> str:
    """The second pass's brief: the whole brief, then the first pass's findings to check, and role, what this reviewer does beyond that."""
    candidates = json.dumps([{key: finding.get(key) for key in REVIEW_FINDING_KEYS if key != "severity"} for finding in findings], indent=1)
    check = read_pull_request_mini_agent_review_prompt(prompts / PULL_REQUEST_MINI_AGENT_REVIEW_CHECK_PROMPT_PATH.name, candidates=candidates, role=role)
    return f"{brief}\n\n{check}"


@dataclass(frozen=True)
class ReviewJob:
    """All that the two passes need: the setup, the rules, both briefs, and the folder with the PR's files."""

    setup: MiniAgentSetup
    pack: MiniAgentContextPack
    find_brief: str
    brief: str
    head_dir: Path


def read_pull_request_diff(runner: Runner, repo_dir: Path, base: str, head_sha: str) -> tuple[str, str]:
    """The diff and its --stat, from repo_dir's own commits."""
    # Read as bytes, since a file in the PR may not be UTF-8.
    diff = run_command(runner, ["git", "-C", str(repo_dir), "diff", f"{base}...{head_sha}"], binary=True).stdout.decode("utf-8", "replace")
    return diff, run_command(runner, ["git", "-C", str(repo_dir), "diff", "--stat=150", f"{base}...{head_sha}"]).stdout


def build_review_briefs(
    repo: str, pr: dict, head_sha: str, diff: str, diff_stat: str, prompts: Path = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER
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
    return build_find_brief_template(prompt_path.read_text(encoding="utf-8"), prompts).format(**fields), brief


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
    find_brief, brief = build_review_briefs(repo, pr, head_sha, diff, diff_stat, prompts)
    return ReviewJob(setup, pack, find_brief, brief, head_dir)


def run_find_pass(run_job: Callable[[MiniAgentContextPack, str], dict], find_brief: str, prompts: Path = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER) -> dict:
    """Run the first pass and return its record, as an error if its answer has the wrong shape."""
    opening = read_pull_request_mini_agent_review_prompt(prompts / PULL_REQUEST_MINI_AGENT_REVIEW_OPENING_PROMPT_PATH.name)
    first = run_job(MiniAgentContextPack(text=opening, sha256=hashlib.sha256(opening.encode("utf-8")).hexdigest()), find_brief)
    if first["output_state"] == "answered" and (problems := validate_pull_request_mini_agent_review_answer(first["answer"])):
        return {
            **{k: v for k, v in first.items() if k != "answer"},
            "output_state": "error",
            "state": "no_answer",
            "reasons": [f"first pass: {p}" for p in problems],
        }
    return first


def run_check_pass(
    run_job: Callable[[MiniAgentContextPack, str], dict],
    pack: MiniAgentContextPack,
    brief: str,
    candidates: list[dict],
    prompts: Path = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER,
) -> dict:
    """Run the second pass on the first one's findings and return its record."""
    role = read_pull_request_mini_agent_review_prompt(prompts / PULL_REQUEST_MINI_AGENT_REVIEW_CHECK_ROLE_PROMPT_PATH.name)
    return run_job(pack, build_check_brief(brief, candidates, role, prompts))


def run_two_pass_review(run_job: Callable[[MiniAgentContextPack, str], dict], pack: MiniAgentContextPack, find_brief: str, brief: str) -> dict:
    """Run the find pass, then the check pass on what it found; return the record of the last pass, with both passes' costs.

    A pass that fails ends the review with its record, so unchecked findings are never returned as an answer."""
    first = run_find_pass(run_job, find_brief)
    if first["output_state"] != "answered":
        return first
    candidates = first["answer"]["findings"]
    second = run_check_pass(run_job, pack, brief, candidates)
    totals = {k: (first.get(k) or 0) + (second.get(k) or 0) for k in PASS_TOTAL_KEYS if first.get(k) is not None or second.get(k) is not None}
    return {**second, **totals, "candidates": len(candidates)}


def review_pull_request_with_mini_agent(
    repo: str,
    number: int,
    *,
    repo_dir: Path,
    dry_run: bool = False,
    runner: Runner = subprocess.run,
    pack_dir: Path = MINI_AGENT_PACK_DIR,
    log_path: Path = PULL_REQUEST_MINI_AGENT_REVIEW_LOG_PATH,
    nn_dir: Path = PULL_REQUEST_MINI_AGENT_REVIEW_NN_DIR,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    result: PullRequestMiniAgentReviewResult | None = None,
    github_env: dict[str, str] | None = None,
    past_commit: str | None = None,
    replay_effort: str | None = None,
) -> PullRequestMiniAgentReviewResult:
    """Review the PR, filling result as it goes, so a caller that catches an error still reports what was done.

    With past_commit, review that commit instead and return before anything is posted or logged."""
    result = result or PullRequestMiniAgentReviewResult(repo=repo, number=number, dry_run=dry_run)
    pr = json.loads(run_command(runner, ["gh", "api", f"repos/{repo}/pulls/{number}"], env=github_env).stdout)
    head_sha, base_ref = pr["head"]["sha"], pr["base"]["ref"]
    if past_commit:
        head_sha = past_commit
    result.head_sha = head_sha
    if pr["state"] != "open" and not past_commit:
        result.output_state = "not_open"
        result.reasons.append(f"PR {number} in {repo} is {pr['state']}, so it was not reviewed; nothing to do")
        return result
    pages = json.loads(run_command(runner, ["gh", "api", "--paginate", "--slurp", f"repos/{repo}/pulls/{number}/reviews"], env=github_env).stdout)
    prior = find_pull_request_mini_agent_review_verdict([r for page in pages for r in page], head_sha, base_ref, pr.get("body"))
    if prior and not past_commit:
        result.output_state = prior
        result.reasons.append(
            f"head {head_sha[:7]} on {base_ref} already has this tool's review ({prior}) of the same description; change the description or push a new commit to review again"
        )
        return result

    base = f"origin/{base_ref}"
    run_command(runner, ["git", "-C", str(repo_dir), "fetch", "--quiet", "origin", f"+refs/heads/{base_ref}:refs/remotes/{base}", f"refs/pull/{number}/head"])
    try:
        run_command(runner, ["git", "-C", str(repo_dir), "cat-file", "-e", f"{head_sha}^{{commit}}"])
    except PullRequestMiniAgentReviewError as exc:
        raise PullRequestMiniAgentReviewError(
            f"PR {number}'s head {head_sha[:7]} is not in {repo_dir} after fetching; it was force-pushed while this ran, so run this again"
        ) from exc
    diff, diff_stat = read_pull_request_diff(runner, repo_dir, base, head_sha)
    if len(diff.encode("utf-8")) > PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES:
        result.output_state = "too_large"
        result.reasons.append(
            f"PR {number}'s diff is {len(diff.encode('utf-8'))} bytes, over the {PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES}-byte cap for a single "
            "mini-agent pass; nothing was posted, and pull_request_merge needs this tool's approval. Split the PR into smaller ones"
        )
        return result

    try:
        run_command(runner, ["git", "-C", str(nn_dir), "fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main"])
    except PullRequestMiniAgentReviewError as exc:
        raise PullRequestMiniAgentReviewError(
            f"could not fetch NN's main into {nn_dir}, where the reviewer's rules come from ({exc}); nothing was run or posted. "
            "Check the network and that git -C NN-CHECKOUT remote get-url origin works, then run this again"
        ) from exc
    check_pull_request_mini_agent_review_source_is_main(runner, nn_dir, PULL_REQUEST_MINI_AGENT_REVIEW_RULES_COMMIT)

    small_pack = number % 2 == 0 and not past_commit
    with tempfile.TemporaryDirectory(prefix="nn-pr-review-") as tmp:
        job = build_review_job(runner, repo, pr, head_sha, diff, diff_stat, folder=Path(tmp), repo_dir=repo_dir, nn_dir=nn_dir, small_pack=small_pack)
        setup, pack, find_brief, brief, head_dir = job.setup, job.pack, job.find_brief, job.brief, job.head_dir
        if past_commit:
            setup = replace(setup, effort=replay_effort)

        def run_pass(pass_pack: MiniAgentContextPack, pass_brief: str) -> dict:
            return run_mini_agent_job(setup, pass_pack, pass_brief, cwd=head_dir, pack_dir=pack_dir, runner=runner)

        if past_commit:
            record = run_two_pass_review(run_pass, pack, find_brief, brief)
            result.replay = {**record, "effort": setup.effort, "claude_version": read_claude_version(runner)}
            answered = record["output_state"] == "answered"
            problems = validate_pull_request_mini_agent_review_answer(record["answer"]) if answered else record.get("reasons", [])
            result.output_state = "replayed" if answered and not problems else "error"
            if result.output_state == "replayed":
                dropped = drop_findings_without_evidence(record["answer"], head_dir=head_dir, pack_text=pack.text, description=pr.get("body"))
                result.replay["dropped"] = dropped
            result.reasons += problems
            return result
        if dry_run:
            result.output_state = "planned"
            result.changed = True
            result.planned_actions = [
                f"run the code_review mini-agent ({setup.model}) twice on {head_sha[:7]}, to find problems and then to check them with a {len(brief)}-character brief and pack {pack.sha256[:12]}",
                f"post its verdict (APPROVE or REQUEST_CHANGES) as {PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP} on PR {number} in {repo} at {head_sha[:7]}",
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
            "pack": "small" if small_pack else "full",
            "claude_version": read_claude_version(runner),
            "mini_agent_output_state": record["output_state"],
            **{k: record.get(k) for k in (*PASS_TOTAL_KEYS, "candidates")},
        }
        answer = record.get("answer")
        problems = validate_pull_request_mini_agent_review_answer(answer) if record["output_state"] == "answered" else record.get("reasons", [])
        if problems:
            log_entry["verdict"] = None
            what_failed = "; ".join(problems)[:500]
            limit = CLAUDE_USAGE_LIMIT_PATTERN.search(what_failed) if record["output_state"] == "error" else None
            if limit:
                log_entry["usage_limit"] = limit[0]  # claude_limit_alert reads it
            warning = append_pull_request_mini_agent_review_log(log_path, log_entry)
            result.warnings += [warning] if warning else []
            if limit:
                raise PullRequestMiniAgentReviewError(
                    "the merge gate's Claude account has hit its usage limit, so nn-review1 can't review any PR, and nothing was posted. "
                    "Claude's words, at the end here, say when the limit resets: don't run it again before. If they name no time, run it again once an hour. "
                    f"claude_limit_alert tells nn-leader, so nobody needs to be told. Claude says: {limit[0]}"  # last, because needed-reviews passes these words on
                )
            if record["output_state"] == "error" and CLAUDE_SIGN_IN_FAILURE_PATTERN.search(what_failed):
                raise PullRequestMiniAgentReviewError(
                    "the merge gate isn't signed in to Claude, so nn-review1 can't review any PR until the user signs it in again: tell nn-leader now. "
                    "This is the gate's own sign-in, so signing in as yourself doesn't help; merge_gate_install.py says how it is made. "
                    f"Nothing was posted: {what_failed}"
                )
            raise PullRequestMiniAgentReviewError(
                f"the mini-agent's answer ({record['output_state']}) can't be used, so nothing was posted: {what_failed}. "
                "Run this again once; if it fails the same way, tell code_review_system_manager"
            )
        log_entry["dropped"] = drop_findings_without_evidence(answer, head_dir=head_dir, pack_text=pack.text, description=pr.get("body"))
        log_entry["verdict"] = answer["output_state"]
        log_entry["findings"] = {s: sum(f["severity"] == s for f in answer["findings"]) for s in PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES}
        log_entry["kept"] = [{key: finding.get(key) for key in REVIEW_FINDING_KEYS} for finding in answer["findings"]]
        warning = append_pull_request_mini_agent_review_log(log_path, log_entry)
        result.warnings += [warning] if warning else []
        body = build_pull_request_mini_agent_review_body(
            answer, head_sha, base_ref, pr.get("body"), model=setup.model, scrub=[str(head_dir), str(head_dir.resolve()), tmp, str(Path(tmp).resolve())]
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
            f"posting the review failed ({exc}), but GitHub may have saved it. Run this again: if the review for {head_sha[:7]} is there, it does nothing, "
            "unless the PR's description has changed since"
        ) from exc
    result.changed = True
    result.output_state = answer["output_state"]
    result.summary = answer["summary"]
    result.findings = answer["findings"]
    result.review_url = posted.get("html_url")
    return result


def print_pull_request_mini_agent_review_stderr(message: str) -> None:
    print(f"{PULL_REQUEST_MINI_AGENT_REVIEW_TOOL_NAME}: {' '.join(message.split())}", file=sys.stderr)


def raise_on_sigterm(*_: object) -> NoReturn:
    """The command's SIGTERM handler. By default SIGTERM ends Python at once, which would leave the temporary folder and claude behind."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # uv passes on its own SIGTERM, so a second one can come during the cleanup
    raise RuntimeError("SIGTERM stopped the review")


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
    parser = ToolArgumentParser(
        tool_name=PULL_REQUEST_MINI_AGENT_REVIEW_TOOL_NAME,
        prog=PULL_REQUEST_MINI_AGENT_REVIEW_COMMAND,
        description=(
            "Exit 0 if the mini-agent approves the head commit (with --dry-run: if it would run), 1 if it requests changes or the PR was not reviewed (closed or too large), 2 on error. "
            f"Runs the code_review mini-agent on a PR and posts its verdict as the GitHub App {PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP}: "
            "an approval, which every merge needs besides codex's or agy's, or a change request."
        ),
    )
    parser.add_argument("number", type=int, help="PR number")
    parser.add_argument("--repo", default=PULL_REQUEST_MINI_AGENT_REVIEW_DEFAULT_REPO, help="owner/repo (default nedsnodes/NN)")
    parser.add_argument(
        "--repo-dir", type=Path, default=Path.cwd(), help="a clone of the repo to fetch into (default: current folder); its checkout is not changed"
    )
    parser.add_argument("--dry-run", action="store_true", help="read the PR and build the brief; run no mini-agent and post nothing")
    parser.add_argument(
        "--review_past_commit",
        "--replay-head",  # the old name, which the merge gate's launcher still passes: remove it once the launcher passes the new one
        type=parse_commit_sha,
        metavar="SHA",
        help="review this commit of the PR, post nothing, add nothing to the review log, and print the run; exit 0 if it gave a usable answer, 1 if the diff is too large, 2 on error",
    )
    parser.add_argument("--effort", choices=MINI_AGENT_EFFORTS, help="with --review_past_commit: claude's effort (default: claude's own default)")
    args = parser.parse_args(argv)
    if args.effort and not args.review_past_commit:
        parser.error("--effort needs --review_past_commit: a real review uses the setup's effort")
    if args.review_past_commit and args.dry_run:
        parser.error("--review_past_commit posts nothing, so it takes no --dry-run")
    result = PullRequestMiniAgentReviewResult(repo=args.repo, number=args.number, dry_run=args.dry_run)
    try:
        permissions = PULL_REQUEST_MINI_AGENT_REVIEW_TOKEN_PERMISSIONS
        if args.review_past_commit:
            permissions = dict.fromkeys(permissions, "read")
        token = mint_token(PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP, [args.repo.rpartition("/")[2]], permissions)
        review_pull_request_with_mini_agent(
            args.repo,
            args.number,
            repo_dir=args.repo_dir,
            dry_run=args.dry_run,
            runner=runner,
            result=result,
            github_env=build_github_token_environment(token, dict(os.environ)),
            past_commit=args.review_past_commit,
            replay_effort=args.effort,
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
    for warning in result.warnings:
        print_pull_request_mini_agent_review_stderr(f"warning: {warning}")
    return print_tool_output(PULL_REQUEST_MINI_AGENT_REVIEW_TOOL_NAME, result.to_json(), PULL_REQUEST_MINI_AGENT_REVIEW_EXIT_CODES)


if __name__ == "__main__":
    print_pull_request_mini_agent_review_stderr(f"run it as: {PULL_REQUEST_MINI_AGENT_REVIEW_COMMAND}")
    sys.exit(2)
