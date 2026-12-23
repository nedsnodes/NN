"""Run the cold-read prompt A/B: short template vs the old long prompts, as mini-agent cold reads on seeded NN docs.

Usage:
    uv run python -m experiments.cold_read_prompt_ab.cold_read_ab_run --out-dir DIR [--reps 3] [--jobs 6] [--dry-run]

Builds each seeded target from cold_read_ab__seeds.json (every seed's find text must occur exactly once in its source
doc), writes one brief per arm and doc (arm prompt + target + shared answer tail), then runs every (rep, doc, arm) job
through mini_agent_start's library functions with the setup in this folder. One warm-up job runs alone first so
every later job meets a warm pack cache; jobs are interleaved by rep so no arm runs only cold or only warm. Each
answer record lands in DIR/answers/REP__DOC__ARM.json; a job whose answer file already exists is skipped, so a
stopped run resumes.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    MINI_AGENT_PACK_DIR,
    build_mini_agent_context_pack,
    read_mini_agent_setup,
    run_mini_agent_job,
)

EXPERIMENT_DIR = Path(__file__).resolve().parent
REPO_ROOT = EXPERIMENT_DIR.parents[1]
SEEDS_FILE = EXPERIMENT_DIR / "cold_read_ab__seeds.json"
SETUP_FILE = EXPERIMENT_DIR / "cold_read_ab__mini_agent_setup.json"
PROMPTS_DIR = EXPERIMENT_DIR / "prompts"
ARMS = {
    "a_short": "arm_a_short__prompt.md",
    "b_defect_hunt": "arm_b_defect_hunt__prompt.md",
    "c_fast_clarify": "arm_c_fast_clarify__prompt.md",
}
SENTENCE_ID_ARMS = frozenset({"c_fast_clarify"})
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z`*\[(\"])")


class ColdReadAbError(ValueError):
    """An input is unusable; the message says which."""


def apply_seeds(text: str, seeds: list[dict], doc: str) -> str:
    """Apply each seed's find -> replace once; refuse a find that is missing or occurs more than once."""
    for seed in seeds:
        count = text.count(seed["find"])
        if count != 1:
            raise ColdReadAbError(f"{doc} seed {seed['id']}: find text occurs {count} times, needs exactly 1")
        text = text.replace(seed["find"], seed["replace"])
    return text


def add_sentence_ids(text: str) -> str:
    """Prefix each sentence with [sN]: each non-blank line starts a sentence, and so does each split inside a line."""
    n = 0
    out = []
    for line in text.splitlines():
        if not line.strip() or line.strip() == "---":
            out.append(line)
            continue
        pieces = SENTENCE_SPLIT.split(line)
        tagged = []
        for piece in pieces:
            n += 1
            tagged.append(f"[s{n}] {piece}")
        out.append(" ".join(tagged))
    return "\n".join(out) + "\n"


def build_brief(arm_prompt: str, doc: str, target: str, tail: str) -> str:
    return f"{arm_prompt.rstrip()}\n\n===== TARGET DOCUMENT: {doc} =====\n{target.rstrip()}\n===== END TARGET DOCUMENT =====\n\n{tail.rstrip()}\n"


def prepare(out_dir: Path) -> dict[tuple[str, str], Path]:
    """Write the seeded targets and one brief per (doc, arm); return the brief paths."""
    seeds = json.loads(SEEDS_FILE.read_text(encoding="utf-8"))
    tail = (PROMPTS_DIR / "common_tail__prompt.md").read_text(encoding="utf-8")
    briefs: dict[tuple[str, str], Path] = {}
    for doc, spec in seeds["docs"].items():
        source = (REPO_ROOT / spec["source"]).read_text(encoding="utf-8")
        target = apply_seeds(source, spec["seeds"], doc)
        (out_dir / "targets").mkdir(parents=True, exist_ok=True)
        (out_dir / "targets" / f"{doc}.md").write_text(target, encoding="utf-8")
        for arm, prompt_file in ARMS.items():
            arm_prompt = (PROMPTS_DIR / prompt_file).read_text(encoding="utf-8")
            shown = add_sentence_ids(target) if arm in SENTENCE_ID_ARMS else target
            path = out_dir / "briefs" / f"{doc}__{arm}.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(build_brief(arm_prompt, doc, shown, tail), encoding="utf-8")
            briefs[(doc, arm)] = path
    return briefs


def job_order(docs: list[str], reps: int) -> list[tuple[int, str, str]]:
    """Interleave: every rep runs every doc, and the arm order rotates by rep and doc."""
    arms = list(ARMS)
    jobs = []
    for rep in range(1, reps + 1):
        for i, doc in enumerate(docs):
            k = (rep + i) % len(arms)
            for arm in arms[k:] + arms[:k]:
                jobs.append((rep, doc, arm))
    return jobs


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--reps", type=int, default=3)
    p.add_argument("--jobs", type=int, default=6)
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    briefs = prepare(args.out_dir)
    setup = read_mini_agent_setup(SETUP_FILE)
    pack = build_mini_agent_context_pack(setup, REPO_ROOT)
    docs = sorted({d for d, _ in briefs})
    jobs = job_order(docs, args.reps)
    answers = args.out_dir / "answers"
    answers.mkdir(parents=True, exist_ok=True)
    print(json.dumps({"pack_sha256": pack.sha256, "jobs": len(jobs), "briefs": len(briefs)}))
    if args.dry_run:
        return 0

    def run(job: tuple[int, str, str]) -> None:
        rep, doc, arm = job
        out = answers / f"{rep}__{doc}__{arm}.json"
        if out.exists():
            return
        with tempfile.TemporaryDirectory(prefix="nn_cold_read_ab_cwd_") as empty:
            record = run_mini_agent_job(setup, pack, briefs[(doc, arm)].read_text(encoding="utf-8"), cwd=Path(empty), pack_dir=MINI_AGENT_PACK_DIR)
        record.update({"rep": rep, "doc": doc, "arm": arm})
        out.write_text(json.dumps(record, indent=1), encoding="utf-8")
        print(json.dumps({k: record.get(k) for k in ("rep", "doc", "arm", "output_state", "cost_usd", "wall_s")}), flush=True)

    run(jobs[0])
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        list(pool.map(run, jobs[1:]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
