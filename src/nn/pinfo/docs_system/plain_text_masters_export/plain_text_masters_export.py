"""Export the plain-text masters of NN's mini-agent prompts, skills and tool instructions from Google Docs into a repo.

Each file in PLAIN_TEXT_MASTERS has a Google Doc master in the NN folder (agent_instructions__AA, section 5). Below the
doc's header line and horizontal rule, the doc holds the file's exact source as plain paragraphs, not formatted
text: Markdown import and export would turn a skill's YAML front matter into a heading and collapse code fences.
So the file is the doc's text below the rule plus a final newline, byte for byte.

A master is exported as if its pending suggestions were accepted, because agents follow them (docs_system__AA, section 4).
But someone outside NN could have made the suggestions of a master that anyone with its link can open, so such a master is
refused while it has any. So is a master with a Docs hyperlink in its body: a read renders it as [text](url), which isn't in the source.

Run it as uv run --project ~/NN python -m nn.pinfo.docs_system.plain_text_masters_export from the root of an NN worktree (or pass
--repo-root). Modes:
  - default: rewrite each file that differs from its master (atomically, keeping its mode); review and merge the
    change as a normal PR. --dry-run reports the same without writing.
  - --check: write nothing; exit 1 if any file differs (the drift gate).
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.nn_agents_config__common import NnAgentsConfigError, nn_agents_config_path, read_nn_agents_config
from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs

_TOOL_NAME = "plain_text_masters_export"
_EXIT_CODES = {"exported": 0, "clean": 0, "differs": 1}

# master title -> file path relative to the repo root
PLAIN_TEXT_MASTERS: dict[str, str] = {
    "merge_skill__instructions": ".agents/skills/merge/SKILL.md",
    "cold_read_skill__instructions": ".agents/skills/cold-read/SKILL.md",
    "call_agent_skill__instructions": ".agents/skills/call-agent/SKILL.md",
    "root_cause_skill__instructions": ".agents/skills/root-cause/SKILL.md",
    "ask_docs_skill__instructions": ".agents/skills/ask-docs/SKILL.md",
    "git_and_github_skill__instructions": ".agents/skills/git-and-github/SKILL.md",
    "rename_or_move_everywhere_skill__instructions": ".agents/skills/rename-or-move-everywhere/SKILL.md",
    "pull_request_mini_agent_review__prompt": "src/nn/design_to_main/code_review/pull_request_mini_agent_review/pull_request_mini_agent_review__prompt.md",
    "cold_read_answer_format__prompt": "src/nn/pinfo/prose_review/cold_read/cold_read_answer_format__prompt.md",
    "cold_read_defect_hunt__prompt": "src/nn/pinfo/prose_review/cold_read/cold_read_defect_hunt__prompt.md",
    "cold_read_fast_clarify__prompt": "src/nn/pinfo/prose_review/cold_read/cold_read_fast_clarify__prompt.md",
    "failed_calls_digest__prompt": "src/nn/operations/maintenance/failed_calls_digest/failed_calls_digest__prompt.md",
    "named_agent_start_opening__prompt": "src/nn/agent_systems/named_agents/named_agent_start_opening__prompt.md",
    "named_agent_start_provenance__prompt": "src/nn/agent_systems/named_agents/named_agent_start_provenance__prompt.md",
    "named_agent_start_context_resumed__prompt": "src/nn/agent_systems/named_agents/named_agent_start_context_resumed__prompt.md",
    "named_agent_start_context_crashed_again__prompt": "src/nn/agent_systems/named_agents/named_agent_start_context_crashed_again__prompt.md",
    "named_agent_session_handoff_note__prompt": "src/nn/agent_systems/named_agents/named_agent_session_handoff_note__prompt.md",
    "named_agent_session_handoff_note_reopened__prompt": "src/nn/agent_systems/named_agents/named_agent_session_handoff_note_reopened__prompt.md",
    "named_agent_session_handoff_note_previous_dialog__prompt": "src/nn/agent_systems/named_agents/named_agent_session_handoff_note_previous_dialog__prompt.md",
    "send_named_agent_message_sender__prompt": "src/nn/agent_systems/named_agents/send_named_agent_message_sender__prompt.md",
    "send_named_agent_message_recipient__prompt": "src/nn/agent_systems/named_agents/send_named_agent_message_recipient__prompt.md",
    "named_agent_context_handoff_hook__prompt": "src/nn/agent_systems/named_agents/named_agent_context_handoff_hook__prompt.md",
    "named_agent_park_next__prompt": "src/nn/agent_systems/named_agents/named_agent_park_next__prompt.md",
    "named_agent_park_next_hand_off__prompt": "src/nn/agent_systems/named_agents/named_agent_park_next_hand_off__prompt.md",
    "named_agent_context_handoff_hook_automatic_park_waits__prompt": "src/nn/agent_systems/named_agents/named_agent_context_handoff_hook_automatic_park_waits__prompt.md",
    "named_agent_context_handoff_hook_park_waits__prompt": "src/nn/agent_systems/named_agents/named_agent_context_handoff_hook_park_waits__prompt.md",
    "user_decision_check__prompt": "src/nn/agent_systems/agent_memory/user_decision_check/user_decision_check__prompt.md",
    "user_decision_check_role__prompt": "src/nn/agent_systems/agent_memory/user_decision_check/user_decision_check_role__prompt.md",
    "user_decision_check_message__prompt": "src/nn/agent_systems/agent_memory/user_decision_check/user_decision_check_message__prompt.md",
    "documentation_expert_system__prompt": "src/nn/pinfo/docs_system/documentation_expert/documentation_expert_system__prompt.md",
    "documentation_expert_warm__prompt": "src/nn/pinfo/docs_system/documentation_expert/documentation_expert_warm__prompt.md",
    "documentation_expert_refresh__prompt": "src/nn/pinfo/docs_system/documentation_expert/documentation_expert_refresh__prompt.md",
    "documentation_expert_refresh_deleted__prompt": "src/nn/pinfo/docs_system/documentation_expert/documentation_expert_refresh_deleted__prompt.md",
    "mini_agent_start__prompt": "src/nn/agent_systems/mini_agents/mini_agent_start/mini_agent_start__prompt.md",
    "cold_read_fast_clarify_zero_context__prompt": "src/nn/pinfo/prose_review/cold_read/cold_read_fast_clarify_zero_context__prompt.md",
    "cold_read_defect_hunt_zero_context__prompt": "src/nn/pinfo/prose_review/cold_read/cold_read_defect_hunt_zero_context__prompt.md",
    "cold_read_zero_context_reader__prompt": "src/nn/pinfo/prose_review/cold_read/cold_read_zero_context_reader__prompt.md",
    "cold_read_about_document__prompt": "src/nn/pinfo/prose_review/cold_read/cold_read_about_document__prompt.md",
    "cold_read_writing_guide__prompt": "src/nn/pinfo/prose_review/cold_read/cold_read_writing_guide__prompt.md",
    "cold_read_linked_docs_hook__prompt": "src/nn/pinfo/prose_review/cold_read/cold_read_linked_docs_hook__prompt.md",
    "cold_read_linked_docs_hook_missing_link__prompt": "src/nn/pinfo/prose_review/cold_read/cold_read_linked_docs_hook_missing_link__prompt.md",
    "changed_paragraphs_cold_read__prompt": "src/nn/pinfo/prose_review/changed_paragraphs_cold_read/changed_paragraphs_cold_read__prompt.md",
    "tool_message_list__prompt": "src/nn/pinfo/prose_review/tool_message_cold_read/tool_message_list__prompt.md",
    "tool_message_read__prompt": "src/nn/pinfo/prose_review/tool_message_cold_read/tool_message_read__prompt.md",
    "tool_message_compare__prompt": "src/nn/pinfo/prose_review/tool_message_cold_read/tool_message_compare__prompt.md",
    "tool_message_notice__prompt": "src/nn/pinfo/prose_review/tool_message_cold_read/tool_message_notice__prompt.md",
    "changed_docs_notice__prompt": "src/nn/pinfo/prose_review/changed_docs_cold_read/changed_docs_notice__prompt.md",
    "glossary_definition_check__prompt": "src/nn/pinfo/prose_review/glossary_definition_check/glossary_definition_check__prompt.md",
    "glossary_definition_check_reader__prompt": "src/nn/pinfo/prose_review/glossary_definition_check/glossary_definition_check_reader__prompt.md",
    "pull_request_review_agy_brief__prompt": "src/nn/design_to_main/code_review/pull_request_review/pull_request_review_agy_brief__prompt.md",
    "pull_request_mini_agent_review_opening__prompt": "src/nn/design_to_main/code_review/pull_request_mini_agent_review/pull_request_mini_agent_review_opening__prompt.md",
    "pull_request_mini_agent_review_find__prompt": "src/nn/design_to_main/code_review/pull_request_mini_agent_review/pull_request_mini_agent_review_find__prompt.md",
    "pull_request_mini_agent_review_check__prompt": "src/nn/design_to_main/code_review/pull_request_mini_agent_review/pull_request_mini_agent_review_check__prompt.md",
    "pull_request_mini_agent_review_check_role__prompt": "src/nn/design_to_main/code_review/pull_request_mini_agent_review/pull_request_mini_agent_review_check_role__prompt.md",
    "pull_request_review_check_role__prompt": "src/nn/design_to_main/code_review/pull_request_review/pull_request_review_check_role__prompt.md",
    "agent_eval_run_judge__prompt": "src/nn/test_systems/agent_eval_run/agent_eval_run_judge__prompt.md",
    "browser_use_runbook_hook__prompt": "src/nn/tools/browser_use/browser_use_runbook_hook__prompt.md",
    "named_agent_standing_text__prompt": "src/nn/agent_systems/agent_instructions/named_agent_standing_text__prompt.md",
    "test_manager_standing_text__prompt": "src/nn/agent_systems/agent_instructions/test_manager_standing_text__prompt.md",
    "coder_standing_text__prompt": "src/nn/agent_systems/agent_instructions/coder_standing_text__prompt.md",
    "test_coder_standing_text__prompt": "src/nn/agent_systems/agent_instructions/test_coder_standing_text__prompt.md",
    "named_agent_standing_text_after_compaction__prompt": "src/nn/agent_systems/named_agents/named_agent_standing_text_after_compaction__prompt.md",
    "nn_gdocs_MCP__instructions": "src/nn/tools/gdocs_tools/nn_gdocs/src/nn_gdocs/nn_gdocs_mcp__instructions.md",
    "HLD_writing_rules__prompt": "src/nn/tools/gdocs_tools/nn_gdocs/src/nn_gdocs/writing_guides/HLD_writing_rules__prompt.md",
    "AA_writing_rules__prompt": "src/nn/tools/gdocs_tools/nn_gdocs/src/nn_gdocs/writing_guides/AA_writing_rules__prompt.md",
    "runbook_writing_rules__prompt": "src/nn/tools/gdocs_tools/nn_gdocs/src/nn_gdocs/writing_guides/runbook_writing_rules__prompt.md",
    "path_rules__prompt": "src/nn/pinfo/directory_structure/path_rules/path_rules__prompt.md",
    "program_file_length__prompt": "src/nn/tools/program_file_length/program_file_length__prompt.md",
    "design_code_differences_find__prompt": "src/nn/code_to_design/design_code_differences_find/design_code_differences_find__prompt.md",
    "design_code_differences_find_role__prompt": "src/nn/code_to_design/design_code_differences_find/design_code_differences_find_role__prompt.md",
}

Runner = Callable[..., subprocess.CompletedProcess]


class PlainTextMastersError(RuntimeError):
    pass


@dataclass
class MastersPaths:
    home: Path = field(default_factory=Path.home)

    @property
    def config(self) -> Path:
        return nn_agents_config_path(self.home)

    @property
    def nn_gdocs(self) -> Path:
        return self.home / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"


def run_masters_nn_gdocs(paths: MastersPaths, docs_account: str, arguments: list[str], run: Runner) -> dict[str, Any]:
    try:
        return run_nn_gdocs(arguments, account=docs_account, nn_gdocs=paths.nn_gdocs, run=run)
    except NnGdocsError as error:
        raise PlainTextMastersError(str(error)) from error


def master_file_text(title: str, doc: dict[str, Any]) -> str:
    """The file's text from a master's read: its text below the header rule, plus a final newline."""
    if doc.get("suggestions"):  # a read with the suggestions applied lists none
        raise PlainTextMastersError(
            f"{title} has pending suggestions, and anyone with its link may be able to open it, so someone outside NN could have made them. "
            "Only the user may accept them or stop sharing the doc by link; an agent can reject its own. Then export again"
        )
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
    ids: dict[str, list[str]] = {}
    for file in files:
        if file.get("name") in masters:
            ids.setdefault(file["name"], []).append(file["id"])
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
        folder_id = read_nn_agents_config(paths.config)["folder_id"]
    except (NnAgentsConfigError, KeyError) as error:
        raise PlainTextMastersError(f"can't read folder_id from {paths.config}: {type(error).__name__}: {error}") from error
    files = run_masters_nn_gdocs(paths, docs_account, ["list-folder", folder_id, "--open_to_anyone"], run)["files"]
    ids = find_master_ids(files)
    closed_ids = {file["id"] for file in files if file.get("open_to_anyone") is False}  # null: Drive doesn't say
    staged: dict[str, str] = {}
    for title, relative in sorted(PLAIN_TEXT_MASTERS.items(), key=lambda item: item[1]):
        target = repo_root / relative
        if not target.is_file():
            raise PlainTextMastersError(f"{relative} isn't in {repo_root}; run this from the repo root of an NN checkout, or pass --repo-root")
        suggestions = ["--pending_suggestions", "apply"] if ids[title] in closed_ids else []
        try:
            read = run_masters_nn_gdocs(paths, docs_account, ["read", ids[title], "--link_addresses", *suggestions], run)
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
    verb = "differs from" if check else "would be rewritten from" if dry_run else "was rewritten from"
    reasons = [f"{relative} {verb} its master" for relative in differing]
    return {
        "output_state": ("differs" if differing else "clean") if check else "exported",
        "dry_run": check or dry_run,
        "changed": bool(differing) and not check,
        "files": differing,
        # A digest of each differing file's master text, so a caller can tell a new master edit from drift it already reported.
        "master_digests": {relative: hashlib.sha256(staged[relative].encode()).hexdigest()[:12] for relative in differing},
        "reasons": reasons,
    }


def run_plain_text_masters_export_cli(argv: list[str] | None = None, paths: MastersPaths | None = None, run: Runner = subprocess.run) -> int:
    parser = ToolArgumentParser(
        tool_name=_TOOL_NAME,
        prog="uv run python -m nn.pinfo.docs_system.plain_text_masters_export",
        description=(
            "Write each mini-agent prompt, skill and tool-instructions file from its plain-text Google Doc master, as if the master's pending suggestions were accepted. "
            "Exit 0 if every file matches or was rewritten (or would be, with --dry-run), 1 with --check if any differs, "
            "2 if it could not run."
        ),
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
        result = {"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}
    return print_tool_output(_TOOL_NAME, result, _EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.pinfo.docs_system.plain_text_masters_export\n")
    sys.exit(2)
