"""How the tests read a text that tells an agent what to do at a park, and what at a hand-off."""

import re

NAMES_A_KIND = re.compile(r"\b(?:it|this|that|what (?:runs|waits|is running|is waiting)) is a (park|hand-off)\b|\b(?:at|for|during) a (park|hand-off)\b")


def advice_by_kind(text):
    """What the text says for a park, for a hand-off, and, under "both", before it names one of them.

    A clause that names a kind, such as "if it is a park", starts the advice for that kind. It ends where a clause names the other one."""
    advice, kind = {"park": "", "hand-off": "", "both": ""}, "both"
    for clause in re.split(r"(?<=[.,;:])\s+", text.lower()):
        if named := NAMES_A_KIND.search(clause):
            kind = named[1] or named[2]
        advice[kind] += clause + " "
    return advice
