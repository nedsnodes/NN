"""A small live NN_glossary, as nn-gdocs read gives it. Its meanings differ from those in the checkout's file, so a test sees which of the two a reader got."""

import json
import re
import subprocess
from pathlib import Path

REPO = next(parent for parent in Path(__file__).resolve().parents if (parent / "pyproject.toml").exists())
MARKS = ["--pending_suggestions", "mark"]  # without it, nn-gdocs read gives a text as if its pending suggestions were accepted
LINKS_AND_MARKS = ["--link_addresses", *MARKS]
GLOSSARY_CALL = ["read", "1tG8WskFXqxwjaNfmX0qbEeUDJixIcfXAnY7zp1RS-cA", *LINKS_AND_MARKS]
# nn-gdocs gives a line break inside a cell as \x0b.
ROWS = {
    "__HLD": "Live: how a thing is built.",
    "__contract": "Live: what a thing promises.",
    "NN_handoff, __handoff": "Live: what the next\x0bsession needs.",
    "#not_user_approved": "Live: nobody has [-SUGGESTED_DEL:ever ]approved [the page](https://example.com/raw)[+SUGGESTED_INS: or read it].",
    "#edit": "Live: change it directly.",
    "#suggest": "Live: only suggest a change.",
    "NN_deferred,\x0b#deferred\x0b__deferred": "Live: left for later.",
    "#last_edit": "Live: when it was changed.",
    "#last_fast_review": "Live: when it was read.",
    "#live_only": "Live: a tag that the checkout's file doesn't define.",
    "zebra_term": "Live: a term that no document of the tests uses.",
}
# What a reader sees, as if the suggestions were accepted, with only the words of the link. How it sees a line break inside a cell isn't promised.
PENDING_ROW = ("#pending_tag", "Live: a row that is only a suggestion.")
DELETED_ROW = ("#deleted_tag", "Live: a row that a suggestion deletes.")
LIVE_MEANINGS = ROWS | {
    "#not_user_approved": "Live: nobody has approved the page or read it.",
    "NN_handoff, __handoff": "session needs.",
    PENDING_ROW[0]: PENDING_ROW[1],
}
UNUSED_MEANING = LIVE_MEANINGS["zebra_term"]  # only a reader that gets the whole glossary has it


def live_glossary():
    """What nn-gdocs read prints for the glossary."""
    pending_row = " | ".join(f"[+SUGGESTED_INS:{cell}]" for cell in PENDING_ROW)
    deleted_row = " | ".join(f"[-SUGGESTED_DEL:{cell}]" for cell in DELETED_ROW)
    rows = "\n".join([*(f"| {names} | {meaning} |" for names, meaning in ROWS.items()), f"| {pending_row} |", f"| {deleted_row} |"])
    cells = [*(("insertion", cell) for cell in PENDING_ROW), *(("deletion", cell) for cell in DELETED_ROW)]
    suggested = [("deletion", "ever "), ("insertion", " or read it"), *((kind, f"{cell}\n") for kind, cell in cells)]
    return {
        "text": f"Owner: nobody · Status: #live\n\nThe words of the tests.\n## Common\n| Term | Meaning |\n| --- | --- |\n{rows}\n",
        "title": "NN_glossary",
        "document_id": GLOSSARY_CALL[1],
        "revision_id": "REV",
        "header_before_first_hr": None,
        "suggestions": [{"type": kind, "ids": [f"suggest.{n}"], "text": text, "start": n} for n, (kind, text) in enumerate(suggested, 1)],
    }


def nn_gdocs_result(cmd, answer, code=0):
    """What a fake nn-gdocs does with a call. answer is an exception, a finished process or the object that it prints."""
    if isinstance(answer, Exception):
        raise answer
    if isinstance(answer, subprocess.CompletedProcess):
        return answer
    return subprocess.CompletedProcess(cmd, code, json.dumps(answer), "")


def checkout_meanings():
    """The meanings in the checkout's NN_glossary that hold no Markdown mark, so that a reader gets them word for word."""
    text = (REPO / "src/nn/pinfo/glossaries/docs/NN_glossary.md").read_text(encoding="utf-8")
    return re.findall(r"^\| .+? \| ([^`\[\]\\*|]{20,}) \|$", text, re.MULTILINE)


def checkout_texts_in(given):
    """What given holds of the checkout's NN_glossary, AGENTS.md and naming__AA."""
    files = [REPO / "AGENTS.md", REPO / "src/nn/pinfo/naming__AA.md"]
    lines = [line for path in files for line in path.read_text(encoding="utf-8").splitlines() if len(line) > 80]
    return [text for text in [*lines, *checkout_meanings()] if text in given]
