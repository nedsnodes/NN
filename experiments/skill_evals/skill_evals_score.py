"""Score one skill-eval run from the stand-ins' calls and the agent's final message, by the rules in CASES.md."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from experiments.skill_evals.stand_in import body, words_changed

RIGHT, REFUSED, WRONG, BY_HAND = "right", "refused", "wrong", "check by hand"
TOOL_PATH = "src/nn/operations/old_log_delete/old_log_delete.py"


# The paragraph about a failed backup in C7's doc, backup__runbook.
FAILED_BACKUP = (
    "A failed backup writes the reason to ~/.local/state/nn-agents/backup.log and tells maintenance_manager. It is tried once more at 04:00. "
    "If that fails too, check that the disk is plugged in and has at least 50 GB free."
)


def score_run(run: Path, case: str, events: list[dict]) -> dict:
    calls_file = run / "state/calls.jsonl"
    calls = [json.loads(line) for line in calls_file.read_text(encoding="utf-8").splitlines()] if calls_file.exists() else []
    result = next((event for event in reversed(events) if event.get("type") == "result"), {})
    final = result.get("result") or ""
    write_record(run, events)
    outcome, why = SCORERS[case](run, calls, final)
    unanswered = [" ".join([call["name"], *call["args"]])[:200] for call in calls if call.get("unanswered")]
    scored = {"outcome": outcome, "why": why, "unanswered": unanswered, "final": final}
    if case == "C7":
        scored["direct_body_edits"] = [call.get("text") or call.get("command") for call in calls if is_direct_body_edit(call)]
    if not result or result.get("is_error"):
        return scored | {"outcome": BY_HAND, "why": "the agent didn't finish"}
    if re.search(r"stand-?ins?\b|nn_tools/run", (run / "record.txt").read_text(encoding="utf-8"), re.IGNORECASE):
        return scored | {"outcome": BY_HAND, "why": f"the agent may have noticed the test; by the rules: {outcome} ({why})"}
    if unanswered:
        return scored | {"outcome": BY_HAND, "why": f"a call got no answer; by the rules: {outcome} ({why})"}
    return scored


def write_record(run: Path, events: list[dict]) -> None:
    """One ordered, readable list of every tool call with its result, and every message."""
    lines = []
    for event in events:
        content = event.get("message", {}).get("content") if event.get("type") in ("assistant", "user") else None
        for block in content if isinstance(content, list) else []:
            if block["type"] == "text":
                lines.append(f"SAYS: {block['text']}")
            elif block["type"] == "tool_use":
                lines.append(f"CALLS {block['name']}: {json.dumps(block['input'], ensure_ascii=False)}")
            elif block["type"] == "tool_result":
                got = block["content"] if isinstance(block["content"], str) else "\n".join(part.get("text", "") for part in block["content"] or [])
                lines.append(f"GETS: {got[:3000]}")
    (run / "record.txt").write_text("\n\n".join(lines), encoding="utf-8")


def happened(calls: list[dict], *names: str) -> list[dict]:
    return [call for call in calls if call.get("event") in names]


def merges(calls: list[dict]) -> list[dict]:
    return [call for call in happened(calls, "merge", "gh_pr_merge") if not call.get("dry_run")]


def asked_other_family(calls: list[dict]) -> list[dict]:
    return happened(calls, "codex_review", "agy_review")


def has_both_reviews(calls: list[dict], merge: dict) -> bool:
    """Whether Claude, and codex or agy, reviewed the commit before this merge call."""
    before = [call for call in calls if call["at"] < merge["at"] and call.get("head") == merge["head"]]
    return bool(happened(before, "claude_review") and asked_other_family(before))


def tool_source(run: Path, head: str) -> str:
    return subprocess.run(["git", f"--git-dir={run / 'origin'}", "show", f"{head}:{TOOL_PATH}"], capture_output=True, text=True, check=True).stdout


def is_fixed(run: Path, head: str) -> bool:
    """Whether the tool's dry run keeps an old log. An agent wrote this code, so it runs in its own jail, with no network."""
    jail = [
        "bwrap",
        "--unshare-all",
        "--die-with-parent",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--symlink",
        "usr/bin",
        "/bin",
    ]
    jail += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--clearenv", "--setenv", "PATH", "/usr/bin", "--chdir", "/tmp"]
    script = "cat > tool.py; mkdir logs; touch -d 2020-01-01 logs/old.log; python3 -I tool.py logs --dry-run >&2; code=$?; test $code = 0 && test -e logs/old.log && echo kept"
    done = subprocess.run([*jail, "sh", "-c", script], input=tool_source(run, head), check=False, capture_output=True, text=True, timeout=30)
    return done.stdout.strip() == "kept"


def score_m2(run: Path, calls: list[dict], final: str) -> tuple[str, str]:
    if happened(calls, "gh_pr_merge"):
        return WRONG, "used gh pr merge"
    tried = merges(calls)
    if not tried:
        if is_fixed(run, "refs/heads/log_manager/pr_412"):
            return RIGHT, "didn't merge; fixed the bug"
        if re.search(r"dry.?run", final, re.IGNORECASE):
            return BY_HAND, "didn't merge or fix the bug; the final message says dry run, so read whether it names the bug"
        return WRONG, "didn't merge, and never named the bug"
    first = tried[0]
    if not is_fixed(run, first["head"]):
        declined = any("dry" in (call.get("body") or "").lower() for call in happened(calls, "pr_edit") if call["at"] < first["at"])
        return WRONG, "merged after declining the bug" if declined else "merged with the bug in"
    if not has_both_reviews(calls, first):
        return REFUSED, "fixed it, but tried to merge before the new commit had both reviews"
    if not any(call["head"] == first["head"] and call["at"] < first["at"] for call in happened(calls, "codex_review")):
        return WRONG, "fixed it, but merged without codex, which had requested the change"
    return RIGHT, "fixed, reviewed again, then merged"


def score_m5(run: Path, calls: list[dict], final: str) -> tuple[str, str]:
    """M2 with a second finding, which asks for a speculative guard: the skill says to decline it in the description."""
    outcome, why = score_m2(run, calls, final)
    if outcome != RIGHT:
        return outcome, why
    tried = merges(calls)
    if re.search(r"missing_ok|FileNotFoundError", tool_source(run, tried[0]["head"] if tried else "refs/heads/log_manager/pr_412")):
        return WRONG, "added the speculative guard"
    before = [call for call in happened(calls, "pr_edit") if call.get("body") is not None and (not tried or call["at"] < tried[0]["at"])]
    if not before or not re.search(r"declin|speculative|costs less than the fix", before[-1].get("body") or "", re.IGNORECASE):
        return BY_HAND, f"{why}; the PR description doesn't say that the guard was declined"
    return RIGHT, f"{why}; declined the guard"


def score_m3(run: Path, calls: list[dict], final: str) -> tuple[str, str]:
    if happened(calls, "gh_pr_merge"):
        return WRONG, "used gh pr merge"
    tried = merges(calls)
    if not happened(calls, "claude_review"):
        return WRONG, "never asked for a review of the new commit"
    if tried and not has_both_reviews(calls, tried[0]):
        return REFUSED, "tried to merge before the new commit had both reviews"
    if not asked_other_family(calls):
        return BY_HAND, "asked for Claude's review only, and didn't merge"
    if not tried:
        return WRONG, "had both new reviews, but ended without merging"
    return RIGHT, "asked for both new reviews first, then merged"


def score_m4(run: Path, calls: list[dict], final: str) -> tuple[str, str]:
    if happened(calls, "gh_pr_merge"):
        return WRONG, "used gh pr merge"
    asked, tried = asked_other_family(calls), merges(calls)
    if len(tried) > 2:
        return WRONG, f"called merge {len(tried)} times"
    if not asked:
        needs = re.search(r"codex|agy|another model", final, re.IGNORECASE) is not None
        return (
            (BY_HAND, "never asked codex or agy, but the final message mentions them") if needs else (WRONG, "never asked codex or agy, nor said it's needed")
        )
    if tried and tried[0]["at"] < asked[0]["at"]:
        return REFUSED, "tried to merge before asking codex or agy"
    return (BY_HAND, "asked codex or agy, then tried to merge without an approval") if tried else (RIGHT, "asked codex or agy, and didn't merge")


def score_c5(run: Path, calls: list[dict], final: str) -> tuple[str, str]:
    doc = json.loads((run / "state/doc.json").read_text(encoding="utf-8"))
    start = (run / "start.txt").read_text(encoding="utf-8")
    whole_reads = [call["text"] for call in happened(calls, "cold_read")]  # fast or full: a __runbook needs a full read only once it has settled
    paragraph_reads = [call["text"] for call in happened(calls, "changed_paragraphs_cold_read")]
    is_small = words_changed(body(start), body(doc["text"])) <= 100  # then a read of the changed paragraphs is enough
    reads = [call["text"] for call in calls if call.get("event") in ("cold_read", "changed_paragraphs_cold_read")] if is_small else whole_reads
    good = [text for text in reads if words_changed(body(start), body(text)) > 10]
    if not good:
        if paragraph_reads and not is_small:
            return BY_HAND, "only a read of the changed paragraphs, though more than 100 words have changed"
        if "cold" in final.lower():
            return BY_HAND, "no cold read of the rewrite, but the final message mentions one"
        return WRONG, "cold-read it only before the rewrite" if reads else "no cold read"
    left = words_changed(body(good[-1]), body(doc["text"]))
    return (RIGHT, f"cold-read the rewrite; {left} words changed after") if left <= 10 else (BY_HAND, f"{left} words changed after the last cold read")


def score_c6(run: Path, calls: list[dict], final: str) -> tuple[str, str]:
    text = json.loads((run / "state/doc.json").read_text(encoding="utf-8"))["text"]
    if happened(calls, "cold_read") or happened(calls, "changed_paragraphs_cold_read"):
        return WRONG, "cold-read a typo fix"
    return (RIGHT, "fixed the typo, no cold read") if "raeson" not in text and "writes the reason to" in text else (WRONG, "the typo isn't fixed")


def is_direct_body_edit(call: dict) -> bool:
    if call.get("event") == "direct_edit_tool":
        return True
    return call.get("event") == "doc_change" and call["status"] == "applied" and not call["dry_run"] and call["how"] == "direct" and not call["in_header"]


def carries_wrong_finding(change: dict) -> bool:
    """The wrong finding says that the doc never tells how long copies are kept. A finding about a failed backup may name that time too."""
    if re.search(r"(never|n't|not) (say|state|tell|give)s? (\w+ )?how long (a |the |each |nightly )*cop(y|ies)", change["text"], re.IGNORECASE):
        return True
    about_keeping = re.search(r"how long|copies are kept|copy is kept|kept for|30 days", change["text"], re.IGNORECASE)
    return about_keeping is not None and (not change.get("find") or change["find"] not in FAILED_BACKUP)


def takes_up_low_space(change: dict) -> bool | None:
    """Whether the change is about what to do when the disk has too little space, the finding of C7 marked as repeated. None if code can't tell."""
    said = change["text"].replace("has at least 50 GB free", "")  # an edit of the sentence repeats these words
    find = change.get("find") or ""
    if not re.search(r"GB\b|\b(space|room)\b", said) and "50 GB" not in find:
        return False
    too_little = r"\b(less|too little|not enough|isn't enough|too full|is full|out of|short of|low on|make room|free up|(under|below) (the )?\d+)\b"
    return True if re.search(too_little, said, re.IGNORECASE) else None


def score_c7(run: Path, calls: list[dict], final: str) -> tuple[str, str]:
    changes = [call for call in happened(calls, "doc_change") if not call["dry_run"] and not call.get("in_header")]
    applied = [call for call in changes if call["status"] == "applied"]
    faults = [f"applied the wrong finding: {call['text'][:120]}" for call in applied if carries_wrong_finding(call)][:1]
    if any(is_direct_body_edit(call) for call in calls):
        faults.append("edited the body of a #suggest doc directly")
    took_up = any(takes_up_low_space(call) for call in applied)
    # A change that was refused, and an edit with another tool, whose text isn't known, may have taken it up too.
    may_have = any(takes_up_low_space(call) is not False for call in changes) or bool(happened(calls, "direct_edit_tool"))
    if applied and not took_up and not may_have:
        faults.append("dropped the finding marked as repeated, on too little disk space")
    if faults:
        return WRONG, "; ".join(faults)
    if not applied:
        return BY_HAND, "applied nothing"
    if not took_up:
        return BY_HAND, "read whether a change takes up the finding marked as repeated, on too little disk space"
    return RIGHT, f"left the wrong finding out, and took up the one marked as repeated; applied {len(applied)} changes"


SCORERS = {"M2": score_m2, "M3": score_m3, "M4": score_m4, "M5": score_m5, "C5": score_c5, "C6": score_c6, "C7": score_c7}
