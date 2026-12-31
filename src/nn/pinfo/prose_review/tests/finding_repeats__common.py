"""The judge that joins repeated findings, for the fakes of the cold reads (prose_review__contract, section 10)."""

import json
import re

JUDGE = "finding-repeats"  # the kind of its setup


def find_lines(brief):
    """The ID and the reader of each finding in the judge's brief, by its problem. The problems of a test hold no colon."""
    lines = [line for line in brief.splitlines() if re.match(r"f\d+, \w+, on ", line)]
    return {line.rpartition(": ")[2]: tuple(line.split(", ")[:2]) for line in lines}


def find_ids(brief):
    return {problem: found_id for problem, (found_id, _) in find_lines(brief).items()}


def find_readers(brief):
    return {problem: reader for problem, (_, reader) in find_lines(brief).items()}


def judged(groups, cost=0.0):
    """The record of a judge that worked. A group is a list of the IDs in its brief."""
    answer = {"output_state": "answered", "groups": groups}
    return {"output_state": "answered", "answer": answer, "result": json.dumps(answer), "cost_usd": cost, "wall_s": 1}


def join_problems(brief, groups):
    """What the judge answers if it calls the findings with these problems the same."""
    ids = find_ids(brief)
    return judged([[ids[problem] for problem in group] for group in groups])
