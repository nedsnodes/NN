"""The readers of a cold read: which ones read a doc, and what each is given in its brief.

run_cold_read runs them, and its text at the top says what each looks for.
"""

from __future__ import annotations

import hashlib
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentContextPack
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.prose_review.cold_read.run_cold_read.cold_read_target_read import RunColdReadError
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import GENERAL_READER, TERM_READERS, WRITING_GUIDE_READER, ColdReadTarget
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_header_find import LINK_TARGET, TAG, find_header
from nn.pinfo.prose_review.cold_read.run_cold_read.message_sections__common import ONE_MESSAGE_FILE
from nn.pinfo.prose_review.cold_read.run_cold_read.visible_text__common import add_sentence_ids, visible_text_from_gdocs_read
from nn.pinfo.prose_review.suggestions_accept__common import accept_suggestions

REPO_ROOT = Path(__file__).resolve().parents[6]
COLD_READ_DIR = Path(__file__).resolve().parents[1]
COLD_READ_ANSWER_FORMAT_FILE = COLD_READ_DIR / "cold_read_answer_format__prompt.md"
COLD_READ_WRITING_GUIDE_FILE = COLD_READ_DIR / "cold_read_writing_guide__prompt.md"
GENERAL_PROMPT_FILE = COLD_READ_DIR / "general_prompt_reader__prompt.md"
# Each is told only what its own prompt says, not what the others are told of the document or their answer. Its findings are an extra.
READERS_WITH_ONLY_THEIR_PROMPT = (GENERAL_READER, *TERM_READERS)
FAST_READER = "defect_hunt"
FAST_READER_STAND_IN = "sentence_restater"
SECOND_FAST_READER = "defect_hunt_2"  # a second run of FAST_READER, with the same prompt, model and brief
FULL_READERS = (FAST_READER, SECOND_FAST_READER, "sentence_restater")  # models of two companies, as prose_review__AA asks
CODEX_READERS = frozenset({FAST_READER, SECOND_FAST_READER})
COLD_READ_READERS = {
    "sentence_restater": COLD_READ_DIR / "cold_read_sentence_restater__prompt.md",
    "defect_hunt": COLD_READ_DIR / "cold_read_defect_hunt__prompt.md",
    WRITING_GUIDE_READER: COLD_READ_WRITING_GUIDE_FILE,
    GENERAL_READER: GENERAL_PROMPT_FILE,
}
# --zero_context readers: each reader's prompt rewritten to say it has no standing context. Each is its own master,
# so a change to a reader's prompt needs the same change to its zero-context prompt (prose_review_system_manager owns both).
COLD_READ_ZERO_CONTEXT_READERS = {
    "sentence_restater": COLD_READ_DIR / "cold_read_sentence_restater_zero_context__prompt.md",
    "defect_hunt": COLD_READ_DIR / "cold_read_defect_hunt_zero_context__prompt.md",
    WRITING_GUIDE_READER: COLD_READ_WRITING_GUIDE_FILE,  # it never has a context pack, so one prompt does for both
    GENERAL_READER: GENERAL_PROMPT_FILE,
}
COLD_READ_ZERO_CONTEXT_READER_FILE = COLD_READ_DIR / "cold_read_zero_context_reader__prompt.md"
COLD_READ_ABOUT_DOCUMENT_FILE = COLD_READ_DIR / "cold_read_about_document__prompt.md"
WRITING_GUIDES_DIR = REPO_ROOT / "src/nn/pinfo/docs_system/docs"
COLD_READ_SENTENCE_ID_READERS = frozenset({"sentence_restater"})
SUBTYPE = re.compile(r"__([A-Za-z][A-Za-z0-9_-]*)$")


@dataclass(frozen=True)
class ColdReadAbout:
    """What a reader is told about the target: its title, subtype, header line, and the glossary's meanings."""

    title: str
    subtype: str | None
    subtype_meaning: str | None
    header: str | None
    tag_meanings: dict[str, str | None]


def describe_cold_read_target(target: ColdReadTarget, meanings: dict[str, str]) -> ColdReadAbout:
    """The target's metadata, with each subtype and tag looked up in the glossary's meanings."""
    found = SUBTYPE.search(target.title)
    # Titles join a kind to a name with __, so try the last part only: cold_read_sentence_restater__prompt is a __prompt.
    subtype = "__" + found[1].rsplit("__", 1)[-1].replace("-", "_") if found else None
    header = find_header(
        visible_text_from_gdocs_read(target.text), None if target.before_rule is None else visible_text_from_gdocs_read(accept_suggestions(target.before_rule))
    )
    tags = list(dict.fromkeys(TAG.findall(LINK_TARGET.sub("]", header or ""))))
    return ColdReadAbout(
        title=target.title,
        subtype=subtype,
        subtype_meaning=meanings.get(subtype.lower()) if subtype else None,
        header=header,
        tag_meanings={f"#{tag}": meanings.get(f"#{tag.replace('-', '_').lower()}") for tag in tags},
    )


def build_about_document(about: ColdReadAbout) -> str:
    unknown = "the glossary doesn't define it"
    kind = f"{about.subtype}: {about.subtype_meaning or unknown}" if about.subtype else "its title names no subtype"
    tags = "\n".join(f"- {tag}: {meaning or unknown}" for tag, meaning in about.tag_meanings.items()) or "- it has no tags"
    return read_prompt_file(COLD_READ_ABOUT_DOCUMENT_FILE, title=about.title, kind=kind, header=about.header or "it has none", tags=tags)


def read_reader_prompt(path: Path) -> str:
    """A prompt's text as it stands, with no fields to fill (the answer format holds braces)."""
    return path.read_text(encoding="utf-8").rstrip()


def build_cold_read_zero_context_pack() -> MiniAgentContextPack:
    text = read_prompt_file(COLD_READ_ZERO_CONTEXT_READER_FILE) + "\n"
    return MiniAgentContextPack(text=text, sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())


def find_writing_guide(about: ColdReadAbout) -> Path | None:
    """Where the writing guide for this kind of doc is, or would be; None if the title names no kind."""
    return WRITING_GUIDES_DIR / f"{about.subtype.removeprefix('__')}_writing__runbook.md" if about.subtype else None


def choose_readers(
    asked: Sequence[str] | None, about: ColdReadAbout, *, zero_context: bool, full: bool = False, without_codex: bool = False, added: Sequence[str] = ()
) -> list[str]:
    """added: those of TERM_READERS that run beside the others."""
    guide = find_writing_guide(about)
    has_guide = guide is not None and guide.is_file()
    if not asked:
        main_readers = FULL_READERS if full else [FAST_READER_STAND_IN if without_codex else FAST_READER]
        return [*main_readers, *([WRITING_GUIDE_READER] if has_guide and not zero_context else []), GENERAL_READER, *added]
    if WRITING_GUIDE_READER in asked and not has_guide:
        why = f"{guide} doesn't exist" if guide else f"the title {about.title!r} doesn't end in a subtype, such as __HLD, which says what kind of doc it is"
        raise RunColdReadError(
            f"the {WRITING_GUIDE_READER} reader has no writing guide for this doc: {why}. Run the tool again without --reader {WRITING_GUIDE_READER}."
        )
    return list(dict.fromkeys(asked))


def list_prompt_files(reader: str, *, zero_context: bool, is_one_message: bool, contract_file: Path | None) -> list[Path]:
    """Every file of ours that tells the reader what to do and how to answer, for the version of its prompt: whatever build_cold_read_brief adds belongs here too.

    The writing guide isn't among them, because it differs with the kind of page.
    """
    if reader in TERM_READERS:
        return [find_own_prompt(reader)]
    prompt = (COLD_READ_ZERO_CONTEXT_READERS if zero_context else COLD_READ_READERS)[_prompt_name(reader)]
    no_context = [COLD_READ_ZERO_CONTEXT_READER_FILE] if zero_context or reader == WRITING_GUIDE_READER else []
    if reader == GENERAL_READER:
        return [*no_context, prompt, *([ONE_MESSAGE_FILE] if is_one_message else [])]
    about = [COLD_READ_ABOUT_DOCUMENT_FILE, *([ONE_MESSAGE_FILE] if is_one_message else []), *([contract_file] if contract_file else [])]
    return [*no_context, prompt, *about, COLD_READ_ANSWER_FORMAT_FILE]


def find_own_prompt(reader: str) -> Path:
    """The prompt of one of READERS_WITH_ONLY_THEIR_PROMPT."""
    return COLD_READ_DIR / f"{reader}__prompt.md"


def _prompt_name(reader: str) -> str:
    return FAST_READER if reader == SECOND_FAST_READER else reader


def build_cold_read_brief(
    reader: str, target: ColdReadTarget, about: ColdReadAbout, *, zero_context: bool = False, is_one_message: bool = False, contract: str | None = None
) -> str:
    """contract: what read_own_contract gave, for a reader that gets it."""
    if reader in READERS_WITH_ONLY_THEIR_PROMPT:
        # What a message leaves out is no question for the readers of terms.
        about_message = [read_prompt_file(ONE_MESSAGE_FILE)] if is_one_message and reader not in TERM_READERS else []
        parts = [read_reader_prompt(find_own_prompt(reader)), *about_message]
        return "\n\n".join([*parts, f"===== TEXT: {target.title} =====\n{target.text.rstrip()}\n===== END OF TEXT ====="]) + "\n"
    reader = _prompt_name(reader)
    if reader == WRITING_GUIDE_READER:
        guide = find_writing_guide(about)
        prompt = f"{read_prompt_file(COLD_READ_WRITING_GUIDE_FILE).rstrip()}\n\n===== WRITING GUIDE: {guide.stem} =====\n{guide.read_text(encoding='utf-8').rstrip()}\n===== END WRITING GUIDE ====="
    else:
        prompt = read_reader_prompt((COLD_READ_ZERO_CONTEXT_READERS if zero_context else COLD_READ_READERS)[reader])
    shown = add_sentence_ids(target.text) if reader in COLD_READ_SENTENCE_ID_READERS else target.text
    answer_format = read_reader_prompt(COLD_READ_ANSWER_FORMAT_FILE)
    facts = build_about_document(about) + (f"\n\n{read_prompt_file(ONE_MESSAGE_FILE)}" if is_one_message else "")
    document = f"===== TARGET DOCUMENT: {target.title} =====\n{shown.rstrip()}\n===== END TARGET DOCUMENT ====="
    return "\n\n".join(part for part in (prompt, facts, document, contract, answer_format) if part) + "\n"


if __name__ == "__main__":
    print("cold_readers: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
