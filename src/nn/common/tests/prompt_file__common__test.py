import re
from pathlib import Path

import pytest

from nn.agent_systems.mini_agents.mini_agent_start import mini_agent_start
from nn.agent_systems.named_agents import (
    named_agent_context_handoff_hook,
    named_agent_park,
    named_agent_session_handoff_note,
    named_agent_standing_text,
    named_agent_start_inputs,
)
from nn.common.prompt_file__common import PromptFileError, read_prompt_file
from nn.design_to_main.code_review.pull_request_mini_agent_review import review_focus__common, review_job__common
from nn.design_to_main.code_review.pull_request_review import pull_request_review
from nn.pinfo.docs_system.documentation_expert import documentation_expert_shared as expert
from nn.pinfo.docs_system.plain_text_masters_export.plain_text_masters_export import PLAIN_TEXT_MASTERS
from nn.pinfo.prose_review.cold_read.run_cold_read import cold_readers
from nn.tools.browser_use import browser_use_runbook_hook

REPO_ROOT = Path(__file__).resolve().parents[4]
# Each prompt file a tool loads with read_prompt_file, and the fields that tool fills in.
REAL_PROMPT_FILES = {
    named_agent_start_inputs.NAMED_AGENT_FIRST_PROMPT_OPENING_FILE: {"name": "trial-manager"},
    named_agent_start_inputs.NAMED_AGENT_FIRST_PROMPT_PROVENANCE_FILE: {},
    named_agent_session_handoff_note.SESSION_HANDOFF_NOTE_PROMPT_FILE: {"snapshot": "2026-12-10 15:54 PST", "name": "trial-manager"},
    named_agent_session_handoff_note.SESSION_HANDOFF_NOTE_REOPENED_PROMPT_FILE: {
        "snapshot": "2026-12-10 15:54 PST",
        "name": "trial-manager",
        "when_no_work": "run named_agent_park.",
    },
    named_agent_session_handoff_note.SESSION_HANDOFF_NOTE_PREVIOUS_DIALOG_PROMPT_FILE: {
        "dialog_step": "Read the previous dialog.",
        "transcript": "/t/old.jsonl",
    },
    named_agent_session_handoff_note.RESUMED_PROMPT_FILE: {"snapshot": "2026-12-10 15:54 PST", "name": "trial-manager"},
    named_agent_session_handoff_note.CRASHED_AGAIN_PROMPT_FILE: {"transcript": "/t/old.jsonl"},
    **{
        REPO_ROOT / f"src/nn/agent_systems/agent_instructions/{kind}_standing_text__prompt.md": {"name": "trial-manager"}
        for kind in ("named_agent", "test_manager", "coder", "test_coder")
    },
    named_agent_standing_text.AFTER_COMPACTION_PROMPT_FILE: {"instructions": "/x/trial-manager__instructions.md"},
    named_agent_context_handoff_hook.REMINDER_FILE: {"percent": 40, "threshold": 33, "name": "trial-manager", "note": "/x/note.md"},
    named_agent_context_handoff_hook.PARK_WAITS_FILE: {"helper": "trial-manager-quiet-park", "note": "/x/note.md"},
    named_agent_context_handoff_hook.PARK_WAITS_FILE.with_name("named_agent_context_handoff_hook_automatic_park_waits__prompt.md"): {
        "helper": "trial-coder-automatic-park"
    },
    named_agent_park.NEXT_PROMPT_FILE: {
        "note_step": "write your note.",
        "park_or_hand_off": "park",
        "helper": "trial-manager-quiet-park",
        "later_turn": " A later turn does not cancel the park.",
    },
    named_agent_park.NEXT_PROMPT_FILE.with_name("named_agent_park_next_hand_off__prompt.md"): {"name": "trial-manager"},
    **{
        REPO_ROOT / "src/nn/agent_systems/agent_memory/user_decision_check" / name: fields
        for name, fields in {
            "user_decision_check__prompt.md": {},
            "user_decision_check_role__prompt.md": {},
            "user_decision_check_message__prompt.md": {"chat": "nn-leader"},
        }.items()
    },
    expert.DOCUMENTATION_EXPERT_SYSTEM_PROMPT_FILE: {},
    expert.DOCUMENTATION_EXPERT_WARM_PROMPT_FILE: {"corpus": "every doc", "commit": "0123456789ab"},
    expert.DOCUMENTATION_EXPERT_REFRESH_PROMPT_FILE: {"commit": "0123456789ab", "deleted": ""},
    expert.DOCUMENTATION_EXPERT_REFRESH_DELETED_PROMPT_FILE: {"paths": "a.md"},
    mini_agent_start.MINI_AGENT_START_PROMPT_FILE: {"kind": "code-review"},
    cold_readers.COLD_READ_ZERO_CONTEXT_READER_FILE: {},
    cold_readers.COLD_READ_ABOUT_DOCUMENT_FILE: {"title": "x__AA", "kind": "__AA: top page", "header": "Owner: x", "tags": "- it has no tags"},
    pull_request_review.AGY_BRIEF_PROMPT_FILE: {},
    review_job__common.PULL_REQUEST_MINI_AGENT_REVIEW_OPENING_PROMPT_PATH: {},
    **{
        REPO_ROOT / "src/nn/design_to_main/code_review/pull_request_mini_agent_review" / name: fields
        for focus in (review_focus__common.CODE_FOCUS, review_focus__common.AGENT_TEXT_FOCUS, review_focus__common.PRIVATE_DATA_FOCUS)
        for name, fields in {
            focus.find_prompt: {},
            focus.check_prompt: {"candidates": "[]", "role": "Check."},
            focus.check_role_prompt: {},
            focus.rules_prompt: {},
        }.items()
        if name
    },
    pull_request_review.CHECK_ROLE_PROMPT_FILE: {},
    browser_use_runbook_hook.REMINDER_FILE: {"chrome_device_id": "chrome-1"},
    REPO_ROOT / "src/nn/pinfo/prose_review/glossary_definition_check/glossary_definition_check_reader__prompt.md": {},
    REPO_ROOT / "src/nn/pinfo/prose_review/tool_message_cold_read/tool_message_notice__prompt.md": {
        "count": 2,
        "findings": "## 12ab: src/nn/tools/a.py, line 2",
        "command": "uv run python -m nn.tools.a",
        "ids": "12ab 34cd",
    },
    REPO_ROOT / "src/nn/pinfo/prose_review/changed_docs_cold_read/changed_docs_notice__prompt.md": {
        "docs": "- a__HLD: 2 finding(s) in /a.json",
        "commands": "- a__HLD: uv run a",
    },
    REPO_ROOT / "src/nn/pinfo/prose_review/cold_read/cold_read_writing_guide__prompt.md": {},
}


# Prompt files whose text shows an answer as JSON. REAL_PROMPT_FILES doesn't have their fields, so only their masters are checked here.
PROMPT_FILES_WITH_JSON = [
    REPO_ROOT / "src/nn/pinfo/prose_review/changed_paragraphs_cold_read/changed_paragraphs_cold_read__prompt.md",
    REPO_ROOT / "src/nn/pinfo/prose_review/glossary_definition_check/glossary_definition_check__prompt.md",
    REPO_ROOT / "src/nn/pinfo/prose_review/tool_message_cold_read/tool_message_list__prompt.md",
    REPO_ROOT / "src/nn/pinfo/prose_review/tool_message_cold_read/tool_message_read__prompt.md",
    REPO_ROOT / "src/nn/pinfo/prose_review/tool_message_cold_read/tool_message_compare__prompt.md",
]


@pytest.mark.parametrize("path", [*cold_readers.COLD_READ_ZERO_CONTEXT_READERS.values(), *PROMPT_FILES_WITH_JSON], ids=lambda path: path.name)
def test_each_of_these_prompt_files_has_a_master(path):
    assert path.is_file()
    assert path.relative_to(REPO_ROOT).as_posix() in PLAIN_TEXT_MASTERS.values()


@pytest.mark.parametrize(("path", "fields"), REAL_PROMPT_FILES.items(), ids=lambda value: getattr(value, "name", ""))
def test_each_real_prompt_file_fills_with_its_tools_fields_and_has_a_master(path, fields):
    text = read_prompt_file(path, **fields)
    assert text.strip() and not text.endswith("\n")
    assert re.search(r"\{\w+\}", text) is None  # a field that wasn't filled in; any other brace is part of the text
    assert path.relative_to(REPO_ROOT).as_posix() in PLAIN_TEXT_MASTERS.values()


def test_only_the_final_newline_is_dropped_and_doubled_braces_are_literal(tmp_path):
    path = tmp_path / "x__prompt.md"
    path.write_text("Hi {name}, write {{braces}}.\n\n", encoding="utf-8")
    assert read_prompt_file(path, name="trial") == "Hi trial, write {braces}.\n"


@pytest.mark.parametrize(
    ("content", "fields", "needle"),
    [
        (None, {}, "can't read prompt file"),
        (b"\xff\xfe", {}, "can't read prompt file"),
        (b" \n", {}, "is empty"),
        (b"Hi {nmae}.\n", {"name": "x"}, r"doesn't fit its fields .*\['name'\]"),
        (b"Hi {0}.\n", {}, "may use only no fields"),
        (b"A stray { brace.\n", {}, "literal brace"),
    ],
)
def test_an_unusable_file_raises_one_error_naming_it(tmp_path, content, fields, needle):
    path = tmp_path / "x__prompt.md"
    if content is not None:
        path.write_bytes(content)
    with pytest.raises(PromptFileError, match=needle) as caught:
        read_prompt_file(path, **fields)
    assert str(path) in str(caught.value) and "\n" not in str(caught.value)
