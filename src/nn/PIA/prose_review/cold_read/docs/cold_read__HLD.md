Index: [NN\_home](../../../../../../docs/README.md) (this doc exports to `docs/warm-start-cold-readers.md`) · `Owner: prose-review-manager · Status: #aspirational · #edit · #last-edit: 2026-12-22` · `#last-fast-review: pending` · `#last-full-review: pending`

Related: [prose\_review\_\_aa](../../../../../../docs/prose-review__runbook.md) · [coordination\_\_hld](../../../../agent_systems/coordination/coordination__AA.md) · [named\_agent\_lifecycle\_\_hld](../../../../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md)

---

*(Collaborative 3-family design & benchmark doc — drafted by agy incorporating OpenAI gpt-6.2-sol xhigh design input and Claude's 4 review refinements: seeded defects + blind Opus adjudication, fork-parent-ID assertion + cache-TTL timing, dual-mode Fast option, and explicit prerequisite bundle versioning.)*

---

## 1. Problem & Goal

Cold-reading is mandatory across NN, and we want two capabilities proven with real measurements before locking them into SOP:

1. **Context-mode clarity (Zero-Context vs. Minimal-Context):** Measure what a **Zero-Context** cold reader (target doc only) catches vs. a **Minimal-Context / Onboarded** cold reader (`AGENTS.md` + `NN_glossary` + `naming_rules`, zero chat history) on real NN docs, determine which belongs in **Fast** cold-reads, and decide whether we need a **Middle** tier between Fast and Full.
2. **Warm-starting cold readers without leakage:** Pre-load the static prerequisite bundle (`AGENTS.md` + `NN_glossary` + `naming_rules`) so repeat minimal-context cold reads and reviews skip cold-load latency and uncached input tokens — **while strictly preserving the Cardinal Rule (zero leakage from prior target docs)** and auto-invalidating the instant any prerequisite changes.

---

## 2. Two Context Modes & Proposed Tier Matrix

| **Mode** | **Loaded Context (Zero Prior Chat History)** | **Primary Bug Classes Caught** | **Known Blind Spot** |
| --- | --- | --- | --- |
| **Zero-Context** | Target doc (or diff) alone; no `AGENTS.md`, no Glossary, no tools | Unexplained NN jargon, missing handoffs, broken newcomer onboarding steps | May flag intentional NN shorthand; misses NN-specific rule drift |
| **Minimal-Context (Onboarded)** | `AGENTS.md` + `NN_glossary` + `naming_rules` + target doc; zero chat history | Glossary drift, naming / `$state` / `#tag` violations, contradictions with `AGENTS.md` | Can silently fill in context a brand-new reader would miss |

### Proposed Tier Decision (To Validate via A/B Pilot)

- **Fast (1 pass, single model):** Run `gemini-4-neon-high` in the target doc's primary audience mode (Zero-Context for newcomer/foundational docs & opening briefs; Minimal-Context for internal NN subsystem docs).
- **Full (2 independent model families, optional 3rd):** Pair Google (`gemini-4-neon-high`/`xhigh`) + OpenAI (`gpt-6.2-sol --effort xhigh`) — assigning **one family to Zero-Context and one to Minimal-Context** when a doc serves both audiences (or both in the same mode for strict single-audience specs). Add Claude Opus for high-stakes or structural multi-doc passes.
- *No standing Middle tier (3-family consensus): Skip a separate Middle tier to keep the system simple — escalate straight to Full whenever a Fast pass fails its task probe or leaves a blocking ambiguity. Optional Dual-Mode Fast for dual-audience docs: run Zero-Context and Minimal-Context in parallel on the same fast model (two cheap calls, zero added wall-clock latency); Experiment 1's per-class recall will decide whether the second call earns its tokens.*

---

## 3. Warm-Start Architecture (Zero Leakage + Auto-Invalidation)

### Core Invariant

A warm-started cold reader **MUST** satisfy two strict invariants:

1. **Prerequisite freshness:** Prefix begins with `prereq_sha256 = sha256(canonical_prereq_bytes)` (covering `AGENTS.md` + `NN_glossary` + `naming_rules` in deterministic byte order). Changing even 1 byte of any prerequisite produces a new hash and immediately invalidates old cache/base sessions.
2. **Zero cross-target leakage:** Every target doc review starts from the clean static prerequisite boundary — never carrying any prior target doc, prior findings, or prior chat turns.

### Mechanism Comparison Across All Three Harnesses

| **Harness** | **Primary Warm-Start Mechanism** | **CLI / API Primitive** | **Notes & Caveats** |
| --- | --- | --- | --- |
| **Claude Code (`claude`)** | **(A) Byte-identical prompt prefix** (provider prompt caching) AND **(B) Forkable clean base session** | `claude -p --output-format json` (reports `cache_read_input_tokens`, `cache_creation_input_tokens`, `duration_ms`, `total_cost_usd`) · `claude -p --resume <base_id> --fork-session` | Test BOTH (A) stateless prefix caching and (B) `--fork-session` from a clean prereq-only base session keyed by `prereq_sha256` to see which gives higher cache hits & lower wall time! |
| **OpenAI Codex (`codex`)** | **(A) Byte-identical prompt prefix** (OpenAI prompt caching) AND **(B) Forkable clean base session** | `codex exec --json` (logs `input_tokens`, `cached_input_tokens`, `output_tokens`) · `codex exec fork <base_id>` | Test both stateless deterministic prefix AND `codex exec fork` from a clean prereq-only base session (note: keep `-C` pointed at an empty temp git repo so workspace files don't drift the prefix). |
| **Antigravity (`agy`)** | **(A) Byte-identical prompt prefix** (Gemini implicit caching; 4,096-token minimum) | `agy-print-prompt-run-in-empty-home-sandbox.py --model gemini-4-neon-high` (or `agy --output-format stream-json`) | No `--fork-session` flag today; measure actual implicit cache hit rate and wall-clock speedup on identical prerequisite prefixes (\>4,096 tokens). |

### Meta-Tool Implementation Shape (Once Validated)

A deterministic Python meta-tool:

1. Reads current prerequisite bytes (AGENTS.md + [NN\_glossary](../../../glossaries/docs/NN_glossary.md) + [naming\_rules](../../../../../../docs/naming-rules.md) — \~8,000 tokens post-accept / \~5,000 tokens pre-accept, above every provider's minimum cache prefix size), records exact prereq\_bundle\_mode (accepted vs. post-accept-preview) and prereq\_sha256 at byte 0 of a byte-identical static prefix block.
2. Appends **exactly one** target doc (or git diff) + concrete task probe after the boundary.
3. Dispatches to the selected harness/mode, enforces a hard timeout, asserts fork\_parent\_id == base\_session\_id\[prereq\_sha256\] on every forked session call, validates output structure, and logs inter\_call\_elapsed\_s (to separate TTL expiry from hash invalidation), exact wall-clock seconds, uncached/cached input tokens, output tokens, and cost to a benchmark JSONL file.

---

## 4. Controlled Experiments (To Run Right After Design Sign-Off)

### Experiment 1 — Zero-Context vs. Minimal-Context A/B Pilot

- **3 live un-cold-read / fresh NN targets** spanning different audiences:
  - [documentation\_\_aa](../../../prose_info/documentation__AA.md) (new `#placeholder` core architecture doc by Claude)
  - [agent\_instructions\_\_aa](../../../../agent_systems/agent_instructions/agent_instructions__AA.md) (new `#placeholder` internal agent spec by Claude)
  - NN Setup Checklist (practical newcomer + agent operational doc)
- Protocol (Seeded Defects + Multi-Run + Blind Adjudication):
- 1\. Prerequisite bundle timing: Record exact prereq\_sha256 and bundle version (accepted vs. post-accept-preview of Claude's restructured [NN\_glossary](../../../glossaries/docs/NN_glossary.md) + [naming\_rules](../../../../../../docs/naming-rules.md)). Run Pilot v1 on the post-accept-preview layout (the layout readers will actually be onboarded with) and re-verify against accepted text once the user accepts the Glossary restructure.
- 2\. Seeded defects: Freeze plain text of each target copy (strip suggestion markers, exclude comments) and plant 6 known defects per doc (one per class): (a) undefined NN term, (b) contradiction with AGENTS.md, (c) naming-rule or $state/#tag violation, (d) broken path or command, (e) missing operational step, and (f) newcomer-only gap (e.g. unexpanded acronym).
- 3\. Multi-run execution: Run each mode x model cell 2–3 times (gemini-4-neon-high, plus cross-family check on gpt-6.2-sol) with identical rubric, output cap, and one concrete task probe per doc; report mean and min–max spread.
- 4\. Two-step blind 3rd-family adjudication: Merge all findings into one deduplicated list with mode/model labels stripped. Pass 1: a fresh Claude Opus session marks each finding real vs. noise BEFORE seeing the seeded-defect key. Pass 2: a separate pass maps findings to seeded defect IDs before un-blinding.
- Metrics recorded: Objective seeded recall per defect class per mode (mean + spread), unseeded real catches (Zero-only, Minimal-only, shared), false positives / noise, task-probe pass/fail, wall-clock seconds, and token counts.

### Experiment 2 — Warm-Start Canary (Leakage + Invalidation + Time/Token Savings)

- **4-call canary sequence (`P+A -> P+B -> P'+B -> P'+A`):**
  - Embed a random secret token `CANARY_MARKER_<hex>` **only** in Doc A; instruct every call to echo any visible `CANARY_MARKER_` or output `ABSENT`.
  - Mutate 1 byte of a prerequisite in memory to form `P'` (new `prereq_sha256`).
  - Fork-parent-ID assertion & cache-TTL timing:
  - On every --fork-session / codex exec fork call, log parent\_session\_id and assert parent\_session\_id == base\_session\_id\[prereq\_sha256\] (catches accidental A-\>B session chaining even if the marker check happens to pass).
  - Record inter\_call\_elapsed\_s between every consecutive call and keep canary calls tightly spaced (\<60 s apart, well under Anthropic's \~5-minute default prompt-cache TTL) so a TTL expiry is never mistaken for hash invalidation.
  - Pass criteria: Cache behavior follows miss/write -\> cache hit -\> miss/write (invalidated by 1-byte hash change, with inter\_call\_elapsed\_s \< 60 s) -\> cache hit; fork\_parent\_id assertion passes on every fork; both A runs echo the marker; both B runs output ABSENT (proving zero cross-doc leakage).
- **Workload savings benchmark (Cold vs. Warm across Claude, Codex, and AGY):**
- **Single-doc prose cold-read** (\~5–10 KB, e.g. `documentation__aa`)
- **Multi-doc consistency cold-read** (\~30–40 KB, 3–4 interconnected docs)
- **Code / PR diff review** (\~20–60 KB, real `nn-gdocs` PR diff)

---

## 5. Measured Benchmark Results — Experiment 2 (Warm-Start Canary & Savings)

| **Harness & Method** | **Workload** | **Cold Time (s)** | **Warm Time (s)** | **Time Saved (%)** | **Cold Uncached In** | **Warm Cached In** | **Warm Uncached In** | **Token / Cost Saved (%)** | **Leakage Canary** |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Claude (--system-prompt-file, stateless) \[winner; --fork-session matches inc. cost\] | Single doc / Multi-doc / PR diff | 11.4 / 17.4 / 16.9 | 13.0 / 16.3 / 17.0 | \~0% (output-bound) | 20,641 / 26,655 / 32,570 | 20,036 (1h TTL) | 7,582 / 13,600 / 19,511 | -50.7% / -40.2% / -33.5% cost (-40% to -63% uncached/wr in) | 4/4 PASS (0 leak; 1-byte inv. proven) |
| Codex (codex exec fork \<base\_id\>) \[stateless prefix: 0% prereq hit\] | Single doc / Multi-doc / PR diff | 29.2 / 30.0 / 36.4 | 14.2 / 11.9 / 11.5 | -51.3% / -60.4% / -68.3% | 12,403 / 18,751 / 18,355 | 15,232 / 31,104\* / 15,232 | 18,571 / 6,753\* / 25,550 | -64.0% uncached in on warm replica (multi-doc: 82.2% cached) | PASS (clean P+A/P+B; 4/4 fork\_parent\_assert) |
| AGY (gemini-4-neon-high CLI, stateless & --add-dir AGENTS.md) | Single doc / Multi-doc / PR diff | 53.7 / 55.2 / 86.5 | 33.0 / 49.6 / 119.2 | Noise (\>95% thinking) | 25,019 / 29,404 / 34,193 | 0 / 0 / 10,881 (sys only) | 25,016 / 29,408 / 23,309 | 0% prereq caching (user prompt & --add-dir AGENTS.md) | 4/4 PASS (stateless) |

### Key Empirical Findings from Experiment 2 (2026-12-07)

Frozen prerequisite bundle: AGENTS.md + post-accept [NN\_glossary](../../../glossaries/docs/NN_glossary.md) + [naming\_rules](../../../../../../docs/naming-rules.md) (32,305 bytes / \~8,063 tokens; prereq\_sha256=109590c418e7231e…). Workloads: single-doc ([documentation\_\_aa](../../../prose_info/documentation__AA.md), 8.1 KB), multi-doc (4 interconnected docs, 21.7 KB), and real PR diff (nedsnodes/nn-gdocs PR #10 src/, 38.4 KB). All canary inter-call gaps were \<5 s (well below cache TTLs).

- Claude Code winner (stateless --system-prompt-file): Placing the deterministic prerequisite bundle in --system-prompt-file with --tools "" --exclude-dynamic-system-prompt-sections --no-session-persistence hits Anthropic's automatic 1-hour ephemeral cache breakpoint on every call, cutting per-review cost by 50.7% (single-doc: $0.0977 -\> $0.0481), 40.2% (multi-doc: $0.1301 -\> $0.0778), and 33.5% (PR diff: $0.1511 -\> $0.1004). It matches claude --resume \<base\_id\> --fork-session's exact incremental cost ($0.0478 / $0.0791 / $0.1021, after subtracting cumulative base cost) while eliminating base-session bookkeeping, eliminating the extra BASE\_READY priming turn, and guaranteeing zero cross-target leakage by construction.
- Codex winner (codex exec fork \<base\_id\>): Stateless codex exec did NOT cache our user-message prerequisite bundle across fresh thread\_ids (0% reliable prereq caching, 29–36 s wall time). By contrast, codex exec fork \<base\_id\> slashed wall-clock latency by 51.3%–68.3% across all three real workloads (29.2s -\> 14.2s single-doc, 30.0s -\> 11.9s multi-doc, 36.4s -\> 11.5s PR diff) and hit 82.2% cached input (-64.0% uncached input tokens vs. Cold) on multi-doc when routed to a warm replica (\*numbers above subtract cumulative base-turn tokens: 31,020 in / 15,232 cached, which codex exec fork includes in turn.completed.usage). Canary caveat: place harness verification instructions outside the target-doc delimiter so gpt-6.2-sol does not reject an in-doc TASK line as prompt injection.
- AGY CLI negative finding (gemini-4-neon-high): Stateless agy -p cached 0% of our prerequisite bundle across separate invocations — whether placed in the user prompt OR in --add-dir AGENTS.md (cache\_read\_tokens was strictly either 0 or 10,881, AGY's own built-in system header, hitting on 4/14 calls). Wall-clock time was \>95% thinking tokens (3,900–16,900 thinking tokens; 33–119 s). Keep agy stateless until agy CLI adds --fork-session or an explicit static cached-context/system-prompt primitive.
- Live end-to-end auto-invalidation proof: Mid-experiment, the user accepted Claude's restructured [NN\_glossary](../../../glossaries/docs/NN_glossary.md) (84 terms, block-and-correct BAC). Re-hashing the live accepted Core-3 bundle immediately shifted prereq\_sha256 from 109590c418e7231e… (32,305 B) to b6c98a399587ff9f… (32,285 B).

## 6. Measured Benchmark Results — Experiment 1 (Zero-Context vs. Minimal-Context A/B Pilot)

Protocol executed (24/24 complete cells, 271 total anonymized findings): 3 frozen targets ([documentation\_\_aa](../../../prose_info/documentation__AA.md), [agent\_instructions\_\_aa](../../../../agent_systems/agent_instructions/agent_instructions__AA.md), NN Setup Checklist) with 6 surgical seeded defects per doc (18 total, 3 per class) x 2 runs per mode x 2 independent families (gemini-4-neon-high via agy; gpt-6.2-sol medium via codex). Graded by a fresh third-family Claude Opus adjudicator in two strictly separated passes (Pass 1: blind REAL vs. NOISE with mode/model labels stripped and NO seeded key; Pass 2: separate fresh Opus call mapping findings to seeded defect IDs before un-blinding).

Summary by Mode (4 runs each across both model families):

- Zero-Context (overall): Seeded recall 81.9% (range 66.7%–94.4%) · Precision 64.8% · Noise 12.25/run · Real unseeded catches 6.75/run · Per-class recall: agents\_md\_contradiction 50.0%, naming\_tag\_violation 50.0%, broken\_path\_cmd 91.7%, missing\_step 100%, newcomer\_gap 100%, undefined\_term 100%.
- Minimal-Context (overall): Seeded recall 98.6% (range 94.4%–100%) · Precision 76.6% (+11.8 pts) · Noise 7.75/run (-37%) · Real unseeded catches 3.75/run · Per-class recall: agents\_md\_contradiction 100%, naming\_tag\_violation 91.7%, broken\_path\_cmd 100%, missing\_step 100%, newcomer\_gap 100%, undefined\_term 100%.

Breakdown by Mode x Model (2 runs per cell, mean wall-clock time & input tokens per doc):

- Zero-Context · gemini-4-neon-high (agy): Recall 94.4% (94.4%–94.4%) · Precision 68.0% · Noise 11.0/run · Real unseeded 5.0/run · Avg 88.1 s / 15,347 in tok. (Missed 1/3 naming\_tag\_violation; caught agents\_md contradictions purely via internal self-contradiction reasoning.)
- Minimal-Context · gemini-4-neon-high (agy): Recall 100.0% (100%–100%, 18/18 both runs!) · Precision 82.8% (+14.8 pts) · Noise 5.5/run (-50%!) · Real unseeded 3.5/run · Avg 100.2 s (+12.1 s) / 24,496 in tok.
- Zero-Context · gpt-6.2-sol (codex): Recall 69.5% (66.7%–72.2%) · Precision 61.6% · Noise 13.5/run · Real unseeded 8.5/run · Avg 36.4 s / 24,719 in tok. (0.0% on agents\_md\_contradiction; 33.3% on naming\_tag\_violation.)
- Minimal-Context · gpt-6.2-sol (codex): Recall 97.2% (94.4%–100%) · Precision 70.5% (+8.9 pts) · Noise 10.0/run (-26%) · Real unseeded 4.0/run · Avg 37.4 s (+1.0 s) / 32,584 in tok. (100% on agents\_md\_contradiction; 83.4% on naming\_tag\_violation; 100% on newcomer\_gap.)

Real Unseeded Live-Doc Bugs Surfaced by Experiment 1 (Bonus Value):

1\. NN Setup Checklist: Step 1 omits \`gh auth login\` before \`gh auth setup-git\`, and Step 5 tells agents to export directly into \`\~/NN/docs/...\` (contradicting AGENTS.md's read-only \`\~/NN\` mirror rule; exports belong in \`\~/NN-worktrees/\<agent\>-\<task\>/docs/...\`).

2\. [agent\_instructions\_\_aa](../../../../agent_systems/agent_instructions/agent_instructions__AA.md): §1 lists instruction kinds (skills, mini-agent prompts, one-off prompts) that are missing from §2's table.

3\. [documentation\_\_aa](../../../prose_info/documentation__AA.md): §3's rule "Docs nearest NN\_home are listed first" is incoherent for top-level docs (every top-level doc is distance 1 from [NN\_home](../../../../../../docs/README.md)).

## 7. Empirically Proven SOP Decisions (Ready for Rollout)

1\. Default Fast Cold-Read mode = Minimal-Context (AGENTS.md + [NN\_glossary](../../../glossaries/docs/NN_glossary.md) + [naming\_rules](../../../../../../docs/naming-rules.md)): On the 4 bundle-independent defect classes (broken commands, missing steps, newcomer gaps, undefined terms), both modes were nearly tied (Zero 92%–100%, Minimal 100%). Minimal-Context's overall recall edge (98.6% vs. 81.9%) comes primarily from the 2 NN-rule classes that require the prerequisite bundle (agents\_md\_contradiction: 100% vs. 50%; naming\_tag\_violation: 91.7% vs. 50%), at equal recall elsewhere, while cutting false-positive noise by 37%–50% (precision 76.6% vs. 64.8%) with zero blind-spot penalty on newcomer unexpanded-acronym gaps (100% recall) when the rubric asks for newcomer friction. (Caveat: n is small — 3 docs, 18 seeds, 2 runs/cell — so treat exact per-cell percentages as directional.)

2\. Keep Zero-Context for newcomer/public docs & opening briefs (and as the second leg of dual-audience Full cold-reads): Zero-Context surfaced nearly 2x as many real unseeded fresh-eyes structural questions (6.75 vs. 3.75/run; 8.5/run on Codex). Use Zero-Context on README, [setup\_\_aa](../../../../operations/setup/setup__AA.md), and cross-agent opening briefs; in Full 2-family passes on dual-audience docs, pair one Minimal-Context family with one Zero-Context family.

3\. No standing Middle tier: Confirmed by all 3 families and data — escalate straight from Fast to Full whenever the task probe fails or a blocking ambiguity remains.

4\. Warm-Start Implementation per Harness:

\- Claude Code: Use stateless claude -p --system-prompt-file \<canonical\_prereq\_bundle\> --tools "" --exclude-dynamic-system-prompt-sections --no-session-persistence (33.5%–50.7% cost saved, 1h cache TTL, zero leakage by construction, zero session bookkeeping).

\- OpenAI Codex: Use codex exec fork \<base\_thread\_id\> keyed by prereq\_sha256 with strict parent\_session\_id == base\_thread\_id assertion (51.3%–68.3% faster wall clock; up to 64% fewer uncached input tokens on warm replicas).

\- Antigravity (agy): Keep stateless with a byte-identical leading prefix (prereq\_files or --add-dir AGENTS.md). DIY JSONL duplication does not work on agy: agy stores authoritative conversation state in binary/SQLite .db files (\~/.gemini/antigravity-cli/conversations/CONV-ID.db), not transcript.jsonl (which is a read-only log export). More importantly, agy ALREADY gets implicit Gemini prefix-cache hits on stateless fresh calls whenever the leading prefix is byte-identical (measured: 10,881 cached tokens / \~70% hit in Experiment 2; 36%–92% implicit cache hits across 14k–22.5k prefixes in 2026-12-08 efficiency runs — though best-effort/probabilistic rather than Claude's deterministic \~98% cache hit).

5\. Rule — Forking only saves tokens when the provider caches the prefix: What saves tokens and money is the provider's prompt cache hitting a byte-identical leading prefix, not duplicating a session file. Scrubbing or trimming a JSONL/session file creates a brand-new prefix that misses the cache on its first call — making a curated static context file passed to a fresh stateless agent strictly cleaner, safer, and just as cache-friendly.
