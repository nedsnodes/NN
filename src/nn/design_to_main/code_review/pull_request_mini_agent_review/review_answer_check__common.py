"""Check a reviewer's answer: its shape, and whether the evidence that a finding quotes is there."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from nn.design_to_main.code_review.pull_request_mini_agent_review.posted_review__common import (
    PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES,
    build_code_fence,
)

REVIEW_FINDING_KINDS = ("failure", "broken_rule", "missing_test", "over_engineering", "committed_private_data", "git_doc")
REVIEW_KINDS_WITH_EVIDENCE = ("failure", "broken_rule")
REVIEW_FINDING_KEYS = ("severity", "kind", "file", "line", "summary", "evidence_file", "evidence_quote")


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


def drop_findings_without_evidence(answer: dict, *, head_dir: Path, pack_text: str, description: str | None, failure_label: str = "Real case") -> list[dict]:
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
            label, ticks = failure_label if finding["kind"] == "failure" else "Rule", build_code_fence(quote)
            finding = {**finding, "summary": f"{finding['summary'].rstrip()} {label} ({place}): {ticks} {quote} {ticks}"}
        kept.append(finding)
    answer["findings"] = kept
    answer["output_state"] = "request_changes" if any(f["severity"] in ("blocking", "important") for f in kept) else "approve"
    return dropped


if __name__ == "__main__":
    sys.stderr.write(
        "pull_request_mini_agent_review: run the package instead: uv run --project ~/NN python -P -m nn.design_to_main.code_review.pull_request_mini_agent_review --help\n"
    )
    sys.exit(2)
