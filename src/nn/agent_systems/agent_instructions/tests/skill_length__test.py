"""Each skill must come back whole after a compaction."""

from pathlib import Path

SKILLS = Path(__file__).resolve().parents[5] / ".agents/skills"
# After a compaction, Claude Code cuts each skill that was used at 20,000 characters, with a line on the skill's folder in front.
MAX_CHARACTERS = 19_800


def test_no_skill_is_so_long_that_a_compaction_cuts_it() -> None:
    lengths = {path.parent.name: len(path.read_text(encoding="utf-8")) for path in SKILLS.glob("*/SKILL.md")}
    assert lengths, f"no skill in {SKILLS}"
    too_long = {name: length for name, length in lengths.items() if length > MAX_CHARACTERS}
    assert not too_long, f"shorten these skills to {MAX_CHARACTERS} characters, or agents lose their ends after a compaction: {too_long}"
