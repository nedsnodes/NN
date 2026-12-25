"""Score the cold-read prompt A/B: blind real/noise judging, then seed mapping, then per-arm metrics.

Usage:
    uv run python -m experiments.cold_read_prompt_ab.cold_read_ab_score --out-dir DIR [--judge-model MODEL] [--seed N]

Reads DIR/answers/*.json and DIR/targets/*.md (written by cold_read_ab_run). For each doc it pools every run's
findings, shuffles them with a fixed seed and strips the arm and run labels, then runs two separate judge
mini-agents: pass 1 (blind, no seed key, on Opus and on codex) rates each finding fix, minor or wrong;
pass 2 (given the seed key) maps each finding to the seed it names, if any. Judge records land in DIR/judge/ and
are reused if present. Writes DIR/score.json and prints a Markdown table.

A finding is a hit on a seed when pass 2 maps it there; a run's seed recall is its distinct seeds hit over the
doc's seeds. Every finding mapped to a seed counts as real. An anchor is valid when it, with [sN] ids and
surrounding whitespace removed, occurs exactly once in the seeded target.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    MINI_AGENT_PACK_DIR,
    MiniAgentSetup,
    build_mini_agent_context_pack,
    parse_mini_agent_answer,
    run_mini_agent_job,
)

EXPERIMENT_DIR = Path(__file__).resolve().parent
REPO_ROOT = EXPERIMENT_DIR.parents[1]
SEEDS_FILE = EXPERIMENT_DIR / "cold_read_ab__seeds.json"
METRICS = ("seed_recall", "fix", "minor", "wrong", "wrong_rate", "anchor_valid_rate", "cost_usd", "wall_s", "output_tokens")
SENTENCE_ID = re.compile(r"\[s\d+\]\s?")

JUDGE_VALUE_BRIEF = """You are judging cold-read findings about the target document below. The findings come from several anonymous reviewers, shuffled. A reader of this document has the standing context (AGENTS.md, NN Glossary, NN Naming Rules) and the document itself, and must act on it without guessing. For each finding give one verdict:
- "wrong": the problem it names is not actually in the document (it misreads the text, or the document or standing context already answers it), or it only complains that a link or path could not be opened.
- "minor": the problem is real, but fixing it would not change what a reader understands or does.
- "fix": the problem is real and a reader could be misled, blocked or left guessing; the author should fix it.
Judge each finding on its own merits; several findings may name the same problem.

End with one fenced ```json block and nothing after it:
{"output_state": "answered", "judgments": [{"id": "F001", "verdict": "fix"}]}
Every finding id below must appear exactly once.
"""

JUDGE_SEED_BRIEF = """The target document below had known defects planted in it (the seed key below). Several anonymous reviewers' findings follow, shuffled. For each finding, say which seed it identifies, or null. A finding identifies a seed when it names that seed's problem (anchoring on either side of a contradiction counts); merely quoting nearby text, or naming a different problem in the same sentence, does not.

End with one fenced ```json block and nothing after it:
{"output_state": "answered", "mappings": [{"id": "F001", "seed": "SC1"}]}
Every finding id below must appear exactly once; seed is a seed id or null.
"""


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", SENTENCE_ID.sub("", text)).strip()


def anchor_is_valid(anchor: object, target: str) -> bool:
    """True when the anchor, minus [sN] ids and with whitespace collapsed, occurs exactly once in the target."""
    if not isinstance(anchor, str):
        return False
    a = normalize(anchor).strip("\"'“”…. ")
    return bool(a) and normalize(target).count(a) == 1


def load_runs(out_dir: Path) -> list[dict]:
    runs = []
    for path in sorted((out_dir / "answers").glob("*.json")):
        rec = json.loads(path.read_text(encoding="utf-8"))
        answer = rec.get("answer") if rec.get("output_state") == "answered" else None
        findings = answer.get("findings") if isinstance(answer, dict) else None
        rec["findings"] = [f for f in findings if isinstance(f, dict)] if isinstance(findings, list) else None
        runs.append(rec)
    return runs


def pool_findings(runs: list[dict], doc: str, seed: int) -> list[dict]:
    """Every finding of the doc's runs, shuffled with a fixed seed and given labels F001..; keeps (rep, arm, index) privately."""
    pooled = []
    for run in runs:
        if run["doc"] != doc or run["findings"] is None:
            continue
        for i, f in enumerate(run["findings"]):
            pooled.append({"rep": run["rep"], "arm": run["arm"], "index": i, "anchor": f.get("anchor"), "problem": f.get("problem")})
    random.Random(f"{seed}:{doc}").shuffle(pooled)
    for n, f in enumerate(pooled, 1):
        f["id"] = f"F{n:03d}"
    return pooled


def findings_block(pooled: list[dict]) -> str:
    return "\n".join(json.dumps({"id": f["id"], "anchor": f["anchor"], "problem": f["problem"]}, ensure_ascii=False) for f in pooled)


def run_judge(setup: MiniAgentSetup, brief: str, path: Path) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    pack = build_mini_agent_context_pack(setup, REPO_ROOT)
    with tempfile.TemporaryDirectory(prefix="nn_cold_read_ab_judge_") as empty:
        record = run_mini_agent_job(setup, pack, brief, cwd=Path(empty), pack_dir=MINI_AGENT_PACK_DIR)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=1), encoding="utf-8")
    return record


def run_codex_judge(model: str, brief: str, path: Path, timeout_s: int = 1500) -> dict:
    """Same job as run_judge on codex (cross-family): pack + brief in one prompt, in an empty temp git repo, sandbox read-only."""
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    pack_files = ("AGENTS.md", "src/nn/PIA/glossaries/docs/NN_glossary.md", "src/nn/PIA/naming/naming__AA.md")
    pack = "\n".join(f"===== FILE: {n} =====\n{(REPO_ROOT / n).read_text(encoding='utf-8').rstrip()}\n" for n in pack_files)
    record: dict = {"kind": "cold-read-judge", "model": model}
    with tempfile.TemporaryDirectory(prefix="nn_cold_read_ab_codex_") as empty:
        subprocess.run(["git", "init", "-q", empty], check=True)
        last = Path(empty) / "last_message.txt"
        cmd = ["codex", "exec", "-s", "read-only", "-m", model, "-C", empty, "-o", str(last), "-"]
        try:
            proc = subprocess.run(cmd, input=f"Your standing context:\n{pack}\n{brief}", capture_output=True, text=True, timeout=timeout_s, check=False)
        except subprocess.TimeoutExpired:
            record.update({"output_state": "error", "reasons": [f"codex timed out after {timeout_s}s"]})
        else:
            text = last.read_text(encoding="utf-8") if last.exists() else ""
            answer = parse_mini_agent_answer(text) if proc.returncode == 0 else None
            if answer is None:
                record.update({"output_state": "error", "reasons": [f"codex exit {proc.returncode}; answer unparsed: {(text or proc.stderr)[-300:]}"]})
            else:
                record.update({"output_state": "answered", "answer": answer})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=1), encoding="utf-8")
    return record


def judged_items(record: dict, key: str) -> dict[str, dict]:
    answer = record.get("answer") if record.get("output_state") == "answered" else None
    items = answer.get(key) if isinstance(answer, dict) else None
    if not isinstance(items, list):
        raise TypeError(f"judge record has no {key} list: {record.get('output_state')} {record.get('reasons')}")
    return {i["id"]: i for i in items if isinstance(i, dict) and "id" in i}


def score_run(run: dict, pooled: list[dict], value: dict[str, dict], seeds: dict[str, dict], target: str, n_seeds: int) -> dict:
    """One run's metrics. A seed-mapped finding counts as fix whatever the value judge said; value_judged_seed_wrong
    counts those the value judge had called wrong (its calibration on known-true findings)."""
    mine = [f for f in pooled if f["rep"] == run["rep"] and f["arm"] == run["arm"]]
    hit_seeds, counts, seed_wrong = set(), {"fix": 0, "minor": 0, "wrong": 0, "unjudged": 0}, 0
    for f in mine:
        s = seeds.get(f["id"], {}).get("seed")
        verdict = value.get(f["id"], {}).get("verdict")
        if s:
            hit_seeds.add(s)
            counts["fix"] += 1
            seed_wrong += verdict == "wrong"
        elif verdict in ("fix", "minor", "wrong"):
            counts[verdict] += 1
        else:
            counts["unjudged"] += 1
    valid = sum(anchor_is_valid(f["anchor"], target) for f in mine)
    judged = counts["fix"] + counts["minor"] + counts["wrong"]
    return {
        "rep": run["rep"],
        "doc": run["doc"],
        "arm": run["arm"],
        "findings": len(mine),
        "seed_recall": len(hit_seeds) / n_seeds,
        "seeds_hit": sorted(hit_seeds),
        **counts,
        "value_judged_seed_wrong": seed_wrong,
        "wrong_rate": counts["wrong"] / judged if judged else None,
        "anchor_valid_rate": valid / len(mine) if mine else None,
        "cost_usd": run.get("cost_usd"),
        "wall_s": run.get("wall_s"),
        "output_tokens": run.get("output_tokens"),
    }


def summarize(rows: list[dict]) -> dict[str, dict]:
    out = {}
    for arm in sorted({r["arm"] for r in rows}):
        rs = [r for r in rows if r["arm"] == arm]
        summary = {"runs": len(rs)}
        for k in METRICS:
            vals = [r[k] for r in rs if r[k] is not None]
            summary[k] = {"mean": statistics.mean(vals), "min": min(vals), "max": max(vals)} if vals else None
        out[arm] = summary
    return out


def render(summary: dict[str, dict]) -> str:
    cols = METRICS
    lines = ["| arm | runs | " + " | ".join(cols) + " |", "|" + " --- |" * (len(cols) + 2)]
    for arm, s in summary.items():
        cells = []
        for c in cols:
            v = s[c]
            cells.append("n/a" if v is None else f"{v['mean']:.2f} ({v['min']:.2f}–{v['max']:.2f})")
        lines.append(f"| {arm} | {s['runs']} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def agreement(a: dict[str, dict], b: dict[str, dict]) -> dict:
    """Share of findings both judges rated, on which they give the same verdict, and the same wrong-or-not call."""
    both = [k for k in a if k in b]
    if not both:
        return {"findings": 0, "same_verdict": None, "same_wrong_call": None}
    same = sum(a[k].get("verdict") == b[k].get("verdict") for k in both)
    same_wrong = sum((a[k].get("verdict") == "wrong") == (b[k].get("verdict") == "wrong") for k in both)
    return {"findings": len(both), "same_verdict": same / len(both), "same_wrong_call": same_wrong / len(both)}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--judge-model", default="claude-opus-5-6")
    p.add_argument("--codex-judge-model", default="gpt-6.2-sol", help="cross-family value judge; pass '' to skip")
    p.add_argument("--seed", type=int, default=20261208)
    p.add_argument("--warm-up-run", default="", help="REP__DOC__ARM whose cost and time are left out (it paid the pack cache write)")
    args = p.parse_args(argv)
    seeds_spec = json.loads(SEEDS_FILE.read_text(encoding="utf-8"))["docs"]
    setup = MiniAgentSetup(
        kind="cold-read-judge",
        model=args.judge_model,
        files=("AGENTS.md", "src/nn/PIA/glossaries/docs/NN_glossary.md", "src/nn/PIA/naming/naming__AA.md"),
        tools=(),
        timeout_s=1500,
    )
    runs = load_runs(args.out_dir)
    failed = [f"{r['rep']}__{r['doc']}__{r['arm']}: {r.get('output_state')}" for r in runs if r["findings"] is None]
    judges = ["opus"] + (["codex"] if args.codex_judge_model else [])
    rows: dict[str, list[dict]] = {j: [] for j in judges}
    agree = {}
    for doc, spec in seeds_spec.items():
        target = (args.out_dir / "targets" / f"{doc}.md").read_text(encoding="utf-8")
        pooled = pool_findings(runs, doc, args.seed)
        block = findings_block(pooled)
        doc_text = f"===== TARGET DOCUMENT: {doc} =====\n{target}\n===== END TARGET DOCUMENT =====\n"
        value_brief = f"{JUDGE_VALUE_BRIEF}\n{doc_text}\nFINDINGS (one JSON object per line):\n{block}\n"
        value = {"opus": judged_items(run_judge(setup, value_brief, args.out_dir / "judge" / f"{doc}__value__opus.json"), "judgments")}
        if args.codex_judge_model:
            codex_record = run_codex_judge(args.codex_judge_model, value_brief, args.out_dir / "judge" / f"{doc}__value__codex.json")
            value["codex"] = judged_items(codex_record, "judgments")
            agree[doc] = agreement(value["opus"], value["codex"])
        key = "\n".join(f"{s['id']}: {s['key']}" for s in spec["seeds"])
        seeds = judged_items(
            run_judge(
                setup,
                f"{JUDGE_SEED_BRIEF}\n{doc_text}\nSEED KEY:\n{key}\n\nFINDINGS (one JSON object per line):\n{block}\n",
                args.out_dir / "judge" / f"{doc}__seeds.json",
            ),
            "mappings",
        )
        for run in runs:
            if run["doc"] == doc and run["findings"] is not None:
                if f"{run['rep']}__{run['doc']}__{run['arm']}" == args.warm_up_run:
                    run = {**run, "cost_usd": None, "wall_s": None}
                for judge in judges:
                    rows[judge].append(score_run(run, pooled, value[judge], seeds, target, len(spec["seeds"])))
    summary = {j: summarize(rows[j]) for j in judges}
    report = {"failed_runs": failed, "judge_agreement": agree, "summary": summary, "rows": rows}
    (args.out_dir / "score.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    for judge in judges:
        print(f"\nValue judge: {judge}\n{render(summary[judge])}")
    print(f"\njudge agreement: {json.dumps(agree)}")
    if failed:
        print("failed runs: " + "; ".join(failed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
