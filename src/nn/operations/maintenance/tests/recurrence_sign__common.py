"""A made-up sign, a made-up cut and a fake model that judges its hits, for the tests of recurrence_patterns and of the digest that runs its search."""

import json
from collections.abc import Callable
from pathlib import Path


def make_sign(sign_id="boom_sign", **fields):
    sign = {
        "id": sign_id,
        "problem": "the boiler bursts",
        "report": "PR 98765",
        "owner": "boiler_manager",
        "fixed": "2026-12-01T00:00:00Z",
        "kinds": ["FAIL"],
        "pattern": "boom",
        "but_not": "",
        "known_case": "2026-11-20T12:00:00Z",
    }
    return {**sign, **fields}


def make_cut(**fields):
    """An option that was cut from nn-gdocs. Its ID is cut:nn-gdocs:--min-col."""
    cut = {
        "kind": "option",
        "name": "--min-col",
        "program": "nn-gdocs",
        "cut": "2026-12-01T00:00:00Z",
        "report": "PR 87654",
        "owner": "valve_manager",
    }
    return {**cut, **fields}


def write_signs(path: Path, *signs) -> Path:
    """Write a file of signs, or of cuts."""
    path.write_text(json.dumps(signs))
    return path


def read_counts(home: Path) -> dict:
    path = home / ".local/state/nn-agents/maintenance_manager/recurrence_patterns_counts.json"
    return json.loads(path.read_text()) if path.exists() else {}


def read_brief_items(brief: str) -> list[dict]:
    """The JSON list that a brief ends with."""
    for start in (i for i, character in enumerate(brief) if character == "["):
        try:
            items = json.loads(brief[start:])
        except json.JSONDecodeError:
            continue
        if items and all(isinstance(item, dict) for item in items):
            return items
    raise AssertionError("the brief doesn't end with a JSON list")


class Judge:
    """A fake of the model that judges hits. It answers each hit with what say returns for it, and leaves the hit out if that is None."""

    def __init__(self, say: Callable[[dict], object] = lambda hit: "yes", failed_calls: tuple[int, ...] = ()) -> None:
        self.say = say
        self.failed_calls = failed_calls  # the numbers of the calls that give no answer, from 0
        self.calls: list[list[dict]] = []

    def __call__(self, setup, pack, brief, *, cwd, pack_dir):
        assert setup.kind == "recurrence-judge"
        hits = read_brief_items(brief)
        self.calls.append(hits)
        job = {"model": setup.model, "cost_usd": 0.01, "wall_s": 1.0}
        if len(self.calls) - 1 in self.failed_calls:
            return {**job, "output_state": "error", "reasons": ["claude exited 1"]}
        answers = [{"number": hit["number"], "answer": self.say(hit), "why": "the judge's reason"} for hit in hits if self.say(hit) is not None]
        return {**job, "output_state": "answered", "answer": {"output_state": "answered", "answers": answers}}
