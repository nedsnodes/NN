"""Export the plain-text masters of NN's mini-agent prompts, skills and tool instructions from Google Docs into a repo.

Each file in PLAIN_TEXT_MASTERS has a Google Doc master in the NN folder (NN Agent Instructions §5). Below the
doc's header line and horizontal rule, the doc holds the file's exact source as plain paragraphs, not formatted
text: Markdown import and export would turn a skill's YAML front matter into a heading and collapse code fences.
So the file is the doc's text below the rule plus a final newline, byte for byte.

Only accepted text is exported. A master with pending suggestions, or with a Docs hyperlink in its body (a read
renders it as [text](url), which isn't in the source), is refused, so nothing unreviewed reaches a prompt.

Run it as uv run --project ~/NN python -m nn.PIA.prose_info.plain_text_masters_export from the root of an NN worktree (or pass
--repo-root). Modes:
  - default: rewrite each file that differs from its master (atomically, keeping its mode); review and merge the
    change as a normal PR. --dry-run reports the same without writing.
  - --check: write nothing; exit 1 if any file differs (the drift gate).
The merge skill is a merge-gate file, so its PR also needs an approval from another model family than nn-review1's
(pull_request_merge's GATE_FILE_OTHER_FAMILY_APPROVERS); the output says so when that file differs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nn.design_to_main.merge.pull_request_merge.pull_request_merge import GATE_FILE_PREFIXES

_TOOL_NAME = "plain_text_masters_export"
NN_GDOCS_TIMEOUT_S = 120

# master title -> file path relative to the repo root
PLAIN_TEXT_MASTERS: dict[str, str] = {
    "merge_skill__instructions": ".agents/skills/merge/SKILL.md",
    "cold_read_skill__instructions": ".agents/skills/cold-read/SKILL.md",
    "call_agent_skill__instructions": ".agents/skills/call-agent/SKILL.md",
    "root_cause_skill__instructions": ".agents/skills/root-cause/SKILL.md",
    "git_and_github_skill__instructions": ".agents/skills/git-and-github/SKILL.md",
    "pull_request_mini_agent_review__prompt": "src/nn/design_to_main/code_review/pull_request_mini_agent_review/pull_request_mini_agent_review__prompt.md",
    "cold_read__answer_format__prompt": "src/nn/PIA/prose_review/cold_read/cold_read__answer_format__prompt.md",
    "cold_read__defect_hunt__prompt": "src/nn/PIA/prose_review/cold_read/cold_read__defect_hunt__prompt.md",
    "cold_read__fast_clarify__prompt": "src/nn/PIA/prose_review/cold_read/cold_read__fast_clarify__prompt.md",
    "failed_calls_digest__prompt": "src/nn/operations/maintenance/failed_calls_digest/failed_calls_digest__prompt.md",
    "named_agent_start__opening__prompt": "src/nn/agent_systems/named_agents/named_agent_start__opening__prompt.md",
    "named_agent_start__provenance__prompt": "src/nn/agent_systems/named_agents/named_agent_start__provenance__prompt.md",
    "named_agent_start__without_preload__prompt": "src/nn/agent_systems/named_agents/named_agent_start__without_preload__prompt.md",
    "named_agent_start_context__preloaded__prompt": "src/nn/agent_systems/named_agents/named_agent_start_context__preloaded__prompt.md",
    "named_agent_start_context__skip_hello__prompt": "src/nn/agent_systems/named_agents/named_agent_start_context__skip_hello__prompt.md",
    "named_agent_start_context__entries__prompt": "src/nn/agent_systems/named_agents/named_agent_start_context__entries__prompt.md",
    "named_agent_start_context__resumed__prompt": "src/nn/agent_systems/named_agents/named_agent_start_context__resumed__prompt.md",
    "named_agent_start_context__crashed_again__prompt": "src/nn/agent_systems/named_agents/named_agent_start_context__crashed_again__prompt.md",
    "named_agent_start_context__previous_dialog__prompt": "src/nn/agent_systems/named_agents/named_agent_start_context__previous_dialog__prompt.md",
    "send_named_agent_message__sender__prompt": "src/nn/agent_systems/named_agents/send_named_agent_message__sender__prompt.md",
    "send_named_agent_message__recipient__prompt": "src/nn/agent_systems/named_agents/send_named_agent_message__recipient__prompt.md",
    "named_agent_context_handoff_hook__prompt": "src/nn/agent_systems/named_agents/named_agent_context_handoff_hook__prompt.md",
    "documentation_expert__system__prompt": "src/nn/PIA/prose_info/documentation_expert/documentation_expert__system__prompt.md",
    "code_review_system_expert__system__prompt": "src/nn/PIA/prose_info/documentation_expert/code_review_system_expert__system__prompt.md",
    "documentation_expert__warm__prompt": "src/nn/PIA/prose_info/documentation_expert/documentation_expert__warm__prompt.md",
    "documentation_expert__refresh__prompt": "src/nn/PIA/prose_info/documentation_expert/documentation_expert__refresh__prompt.md",
    "documentation_expert__refresh_deleted__prompt": "src/nn/PIA/prose_info/documentation_expert/documentation_expert__refresh_deleted__prompt.md",
    "documentation_expert__check__prompt": "src/nn/PIA/prose_info/documentation_expert/documentation_expert__check__prompt.md",
    "mini_agent_start__prompt": "src/nn/agent_systems/mini_agents/mini_agent_start/mini_agent_start__prompt.md",
    "cold_read__fast_clarify__zero_context__prompt": "src/nn/PIA/prose_review/cold_read/cold_read__fast_clarify__zero_context__prompt.md",
    "cold_read__defect_hunt__zero_context__prompt": "src/nn/PIA/prose_review/cold_read/cold_read__defect_hunt__zero_context__prompt.md",
    "cold_read__zero_context_pack__prompt": "src/nn/PIA/prose_review/cold_read/cold_read__zero_context_pack__prompt.md",
    "cold_read_about_document__prompt": "src/nn/PIA/prose_review/cold_read/cold_read_about_document__prompt.md",
    "cold_read_linked_docs_hook__prompt": "src/nn/PIA/prose_review/cold_read/cold_read_linked_docs_hook__prompt.md",
    "pull_request_review__agy_brief__prompt": "src/nn/design_to_main/code_review/pull_request_review/pull_request_review__agy_brief__prompt.md",
    "pull_request_mini_agent_review__opening__prompt": "src/nn/design_to_main/code_review/pull_request_mini_agent_review/pull_request_mini_agent_review__opening__prompt.md",
    "pull_request_mini_agent_review__find__prompt": "src/nn/design_to_main/code_review/pull_request_mini_agent_review/pull_request_mini_agent_review__find__prompt.md",
    "pull_request_mini_agent_review__check__prompt": "src/nn/design_to_main/code_review/pull_request_mini_agent_review/pull_request_mini_agent_review__check__prompt.md",
    "pull_request_mini_agent_review__check_role__prompt": "src/nn/design_to_main/code_review/pull_request_mini_agent_review/pull_request_mini_agent_review__check_role__prompt.md",
    "pull_request_review__codex_check_role__prompt": "src/nn/design_to_main/code_review/pull_request_review/pull_request_review__codex_check_role__prompt.md",
    "agent_eval_run__judge__prompt": "src/nn/test_systems/agent_eval_run/agent_eval_run__judge__prompt.md",
    "browser_use_runbook_hook__prompt": "src/nn/tools/browser_use/browser_use_runbook_hook__prompt.md",
    "nn_gdocs_MCP__instructions": "src/nn/tools/gdocs_tools/nn_gdocs/src/nn_gdocs/nn_gdocs_mcp__instructions.md",
}
# new master title -> the title it had before; still accepted, until every doc has its new title
OLD_MASTER_TITLES: dict[str, str] = {title: f"NN {title}" for title in PLAIN_TEXT_MASTERS} | {
    "merge_skill__instructions": "NN merge SKILL.md__instructions",
    "cold_read_skill__instructions": "NN cold-read SKILL.md__instructions",
    "call_agent_skill__instructions": "NN call-agent SKILL.md__instructions",
    "root_cause_skill__instructions": "NN root-cause SKILL.md__instructions",
    "git_and_github_skill__instructions": "NN git-and-github SKILL.md__instructions",
    "nn_gdocs_MCP__instructions": "NN nn-gdocs MCP__instructions",
}

Runner = Callable[..., subprocess.CompletedProcess]


class PlainTextMastersError(RuntimeError):
    pass


@dataclass
class MastersPaths:
    home: Path = field(default_factory=Path.home)

    @property
    def config(self) -> Path:
        return self.home / ".config" / "nn-agents" / "nn-agents.json"

    @property
    def nn_gdocs(self) -> Path:
        return self.home / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"


def run_nn_gdocs(paths: MastersPaths, docs_account: str, arguments: list[str], run: Runner) -> dict[str, Any]:
    command = [str(paths.nn_gdocs), "--account", docs_account, *arguments]
    try:
        done = run(command, capture_output=True, text=True, timeout=NN_GDOCS_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PlainTextMastersError(f"nn-gdocs {arguments[0]} failed: {type(error).__name__}: {error}") from error
    if done.returncode != 0:
        raise PlainTextMastersError(f"nn-gdocs {arguments[0]} exited {done.returncode}: {done.stderr.strip()[-300:]}")
    try:
        return json.loads(done.stdout)
    except ValueError as error:
        raise PlainTextMastersError(f"nn-gdocs {arguments[0]} printed no JSON: {done.stdout.strip()[:200]!r}") from error


def master_file_text(title: str, doc: dict[str, Any]) -> str:
    """The file's text from a master's read: its accepted text below the header rule, plus a final newline."""
    if doc.get("suggestions"):
        raise PlainTextMastersError(f"{title} has pending suggestions; accept or reject them, then export again")
    header, text = doc.get("header_before_first_hr") or "", doc.get("text") or ""
    if not header or not text.startswith(header):
        raise PlainTextMastersError(f"{title} has no horizontal rule under its header line, so its body can't be found; add the rule")
    body = text[len(header) :]
    for link in doc.get("links") or []:
        if f"[{link.get('text')}]({link.get('url')})" in body:
            raise PlainTextMastersError(f"{title} has a hyperlink in its body ({link.get('text')!r}); remove it, since the file is plain text")
    if not body.strip():
        raise PlainTextMastersError(f"{title} has an empty body, so its file was left as it was")
    return body if body.endswith("\n") else body + "\n"


def find_master_ids(files: list[dict[str, Any]], masters: dict[str, str] = PLAIN_TEXT_MASTERS) -> dict[str, str]:
    new_titles = {OLD_MASTER_TITLES[title]: title for title in masters if title in OLD_MASTER_TITLES} | {title: title for title in masters}
    ids: dict[str, list[str]] = {}
    for file in files:
        if file.get("name") in new_titles:
            ids.setdefault(new_titles[file["name"]], []).append(file["id"])
    missing = sorted(set(masters) - set(ids))
    duplicated = sorted(title for title, found in ids.items() if len(found) > 1)
    if missing or duplicated:
        problems = [f"no doc titled {title!r}" for title in missing] + [f"{len(ids[t])} docs titled {t!r}" for t in duplicated]
        raise PlainTextMastersError(f"in the NN folder: {'; '.join(problems)}")
    return {title: found[0] for title, found in ids.items()}


def write_atomically(path: Path, text: str) -> None:
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as tmp:
        tmp.write(text)
    try:
        os.chmod(tmp.name, path.stat().st_mode & 0o777)
        os.replace(tmp.name, path)
    except OSError:
        Path(tmp.name).unlink(missing_ok=True)
        raise


def export_plain_text_masters(repo_root: Path, paths: MastersPaths, docs_account: str, run: Runner, check: bool, dry_run: bool = False) -> dict[str, Any]:
    try:
        folder_id = json.loads(paths.config.read_text(encoding="utf-8"))["folder_id"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise PlainTextMastersError(f"can't read folder_id from {paths.config}: {type(error).__name__}: {error}") from error
    ids = find_master_ids(run_nn_gdocs(paths, docs_account, ["list-folder", folder_id], run)["files"])
    staged: dict[str, str] = {}
    for title, relative in sorted(PLAIN_TEXT_MASTERS.items(), key=lambda item: item[1]):
        target = repo_root / relative
        if not target.is_file():
            raise PlainTextMastersError(f"{relative} isn't in {repo_root}; run this from the repo root of an NN checkout, or pass --repo-root")
        try:
            read = run_nn_gdocs(paths, docs_account, ["read", ids[title], "--link_addresses"], run)
        except PlainTextMastersError as error:
            raise PlainTextMastersError(f"reading the master {title} ({ids[title]}) for {relative}: {error}") from error
        expected = master_file_text(title, read)
        if target.read_text(encoding="utf-8") != expected:
            staged[relative] = expected
    differing = sorted(staged)
    if not (check or dry_run):  # every master was read and checked before any file is written
        written: list[str] = []
        for relative in differing:
            try:
                write_atomically(repo_root / relative, staged[relative])
            except OSError as error:
                unwritten = [r for r in differing if r not in written]
                raise PlainTextMastersError(
                    f"writing {relative} failed ({type(error).__name__}: {error}); already rewritten: {written or 'none'}; "
                    f"not rewritten: {unwritten}. Rerun once fixed; rewriting is safe to repeat."
                ) from error
            written.append(relative)
    needs_gate = [relative for relative in differing if relative.startswith(GATE_FILE_PREFIXES)]
    verb = "differs from" if check else "would be rewritten from" if dry_run else "was rewritten from"
    reasons = [f"{relative} {verb} its master" for relative in differing]
    if needs_gate:
        reasons.append(f"{', '.join(needs_gate)} is a merge-gate file: its PR also needs an approval from another model family (nn-agy or nn-codex)")
    return {
        "output_state": ("differs" if differing else "clean") if check else "exported",
        "dry_run": check or dry_run,
        "changed": bool(differing) and not check,
        "files": differing,
        # A digest of each differing file's master text, so a caller can tell a new master edit from drift it already reported.
        "master_digests": {relative: hashlib.sha256(staged[relative].encode()).hexdigest()[:12] for relative in differing},
        "gate_approval_required": bool(needs_gate),
        "reasons": reasons,
    }


def run_plain_text_masters_export_cli(argv: list[str] | None = None, paths: MastersPaths | None = None, run: Runner = subprocess.run) -> int:
    parser = argparse.ArgumentParser(
        prog="uv run python -m nn.PIA.prose_info.plain_text_masters_export",
        description=(
            "Write each mini-agent prompt, skill and tool-instructions file from its plain-text Google Doc master (accepted text only). "
            "Exit 0 if every file matches or was rewritten (or would be, with --dry-run), 1 with --check if any differs, "
            "2 if it could not run."
        ),
        allow_abbrev=False,
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="write nothing; exit 1 if any file differs from its master")
    modes.add_argument("--dry-run", action="store_true", help="report what a real run would rewrite, without writing")
    parser.add_argument("--repo-root", type=Path, default=Path.cwd(), help="the NN checkout to write into (default: the current folder)")
    parser.add_argument("--docs-account", default="claude", help="the Google Docs account that reads (default claude)")
    args = parser.parse_args(argv)
    try:
        result = export_plain_text_masters(args.repo_root, paths or MastersPaths(), args.docs_account, run, args.check, args.dry_run)
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"{_TOOL_NAME}: {exc}\n")
        print(json.dumps({"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}))
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 1 if args.check and result["files"] else 0


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.PIA.prose_info.plain_text_masters_export\n")
    sys.exit(2)
