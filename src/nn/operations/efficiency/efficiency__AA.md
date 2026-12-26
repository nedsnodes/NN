Parent: [operations\_\_AA](../operations__AA.md) · Exports To: src/nn/operations/efficiency/efficiency\_\_AA.md · Owner: efficiency\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T10:07Z · #last\_fast\_review: 2026-12-26T07:14Z · #last\_full\_review: 2026-12-26T04:39Z

Related: [efficiency\_\_contract](./docs/efficiency__contract.md) (what the tools promise) · efficiency\_\_test\_plan (Drive only) (how those promises are tested) · [cold\_read\_\_HLD](../../PIA/prose_review/cold_read/docs/cold_read__HLD.md) · [agent\_instructions\_\_AA](../../agent_systems/agent_instructions/agent_instructions__AA.md) · [NN\_principles](../../common/docs/NN_principles.md) · [tools\_\_list](../../tools/tools__list.md)

---

Scope: how NN measures the token and context cost of anything an agent runs, compares two variants in an A/B test, and makes those numbers part of acceptance. Out of scope: money budgets, and model choice for its own sake.

Cost versus care (user, 2026-12-10): "At this point, I'm not worried about cost. The project is so tiny that costs are, again, today's costs are essentially immaterial compared to the next 1,000 days, and I expect this project to be 10, 20, 50 times bigger in 3 months, so we should do everything as carefully as possible at this point." So until the user says otherwise, choose the careful option over the cheap one: thorough reviews, Fable or Opus where judgment matters, more mini-agent passes. This agrees with the rule for A/B tests in section 4: quality comes first, and cost decides only between options of equal quality. Cost is still measured and reported, but it does not block careful work, and analysis such as log mining has no spend cap. No spend stop for now (the user, 2026-12-10: "at this point the cost is irrelevant. It's only when we're fully up to scale where the cost is going to make any difference").

## 1. Why Context Matters More Than Tokens

The user, 2026-12-08: "I don't think there's a 1 to 1 relationship between tokens spent and context filled. But context filled effects all future token spent, so it's super important. That needs to be part of our acceptance criteria."

Tokens spent are paid once. Context filled is paid again on every later turn of that session: each call re-reads the whole context (cached reads are cheaper, but not free), it crowds out room for the actual work, and it brings compaction, with its loss of detail, sooner. Two variants that cost the same tokens today can differ greatly in what they cost for the rest of the session. So NN measures both, and weights context by how long it stays.

### Calls: Why Fewer Is Cheaper

A call is one request to the model. An agent works in a loop: the model reads its whole context and answers with text or a tool request; the harness runs the tool and appends the result; then the model is called again and reads the whole context once more, now with the result in it. So every round of tool use costs one more call (several tools requested in one turn share it), and every call re-reads everything in context. Tokens spent in a session are roughly the number of calls times the average context. Example: one claude session on 2026-12-08 made about 430 calls at an average of 326,000 tokens of context, which is about 139 million tokens read, against only 470,000 tokens written.

The user, 2026-12-08: put many mechanical steps behind one meta-tool, and let that meta-tool use code and focused prompts, with minimal specialty agents, so the big agent isn't bothered. That's right, and it's the main lever. From cheapest to most expensive, do each step with the first of these that can do it:

1\. Plain code: no model at all. One tool call can do many steps (for example, ten doc edits in one script instead of ten MCP calls).

2\. Code plus one focused prompt, inside a smart\_meta\_tool: code does the mechanics and sends only the judgment to a model, in one call with a small context, on the cheapest model that is good enough.

3\. A minimal agent loop: a fresh small agent with only the files it needs, for a judgment that needs exploring. Its calls re-read only its small context, and only its short answer reaches the big agent. It costs a start-up (its system prompt and tool definitions, often several thousand tokens) and a brief that must stand on its own.

4\. The big agent: only for what needs the whole project context or the human.

Rules that keep calls cheap: batch work into one call; return compact results (counts, diffs and summaries, never whole dumps; see §8.5); ask for several independent tools in one model turn, since they share one call; keep a stable prefix so the provider's cache can reuse it; and start a new session rather than letting one session grow without limit.

## 2. What Gets Measured

| **Measure** | **Meaning** |
| --- | --- |
| tokens spent | Input (uncached, cache write, cache read) and output tokens for one task, including those of every subagent and mini-agent the variant starts (see section 4) |
| wall-clock time | Seconds from the start of the task to its end |
| context filled | Tokens resident in the session's context after the task: the last call's full input size |
| context fraction | Context filled divided by the model's context window (for example 1,000,000 for this Claude Code session, and 475,000 for gpt-6.2-sol as Codex reports it) |
| context growth | Context filled after the task minus context filled before it. If the context was compacted during the task, this can be negative and doesn't show what was added: report the peak and the number of compactions instead |
| always-on footprint | Tokens loaded on every turn before any work: AGENTS.md, CLAUDE.md, MCP tool schemas, skill descriptions, system prompt |
| quality | The task's own pass measure: tests passing, seeded-defect recall and precision, or a reviewer's verdict |
| context-weighted cost | Tokens spent, plus the context left at the end of the task (context filled) times the expected number of later calls in the session (section 4 says how to choose it), since each later call re-reads all of it. It uses context filled, not growth: on a one-call task growth is zero, but a bigger always-on footprint is still re-read every call. Unpriced tokens for now; apply each provider's cache-read price to compare money |

## 3. Where the Numbers Come From (Verified 2026-12-08)

| **Harness** | **Source** | **Fields** |
| --- | --- | --- |
| Claude Code | Session transcript JSONL under \~/.claude/projects/ | Each assistant message's usage: input\_tokens, cache\_creation\_input\_tokens, cache\_read\_input\_tokens, output\_tokens. Context filled = the sum of the three input fields on the last call |
| Codex | Session rollout JSONL under \~/.codex/sessions/ | token\_count events: last\_token\_usage (input, cached input, output, reasoning) and model\_context\_window. Context filled = the last response's input\_tokens, which already include cached input |
| agy | \~/.gemini/antigravity/brain/\<conv-id\>/.system\_generated/logs/transcript.jsonl (interactive) and agy --output-format stream-json (headless) | transcript.jsonl PLANNER\_RESPONSE events: model, input\_tokens (UNCACHED ONLY), cache\_read\_tokens, output\_tokens; stream-json result.usage adds thinking\_tokens and duration\_seconds. Context filled = input\_tokens + cache\_read\_tokens on the last step (verified 2026-12-08: step 1 baseline = 14,966 tok; step 2767 = 5,073 uncached + 396,212 cached = 401,285 tok). |

## 4. The A/B Harness

1. Fix the task set: real NN tasks with a quality measure (for example the seeded-defect docs from [cold\_read\_\_HLD](../../PIA/prose_review/cold_read/docs/cold_read__HLD.md)).
2. Run each variant on each task in a fresh session, several times per model family, with the same model and effort.
3. Read every run's numbers from the harness logs (section 3), never from the agent's own report.
4. Subagents and mini-agents: count everything a variant causes. Their tokens and dollars belong to the variant's tokens spent and cost, or moving work out of the parent would look free. Their context doesn't count in the parent's context filled; only the answer they return does. The Claude log reader counts the session's subagents. No reader counts mini-agents, which have logs of their own: add those by hand. The A/B runner gives Claude no subagent tool, so the Claude results in section 8 are not affected. Whether agy started any in those runs wasn't checked.
5. Report per variant: quality, tokens spent, context filled and fraction, context growth, always-on footprint, context-weighted cost, wall-clock time, and the spread across runs.
6. Choose the winner by quality first, and by context-weighted cost only when quality is tied. A cheaper variant that loses quality doesn't win. efficiency\_report ranks this way: highest mean quality first, and ties go to the lower context-weighted cost. It averages only the runs that finished and counts failed and timed-out runs separately. The next three rules are for whoever reads the report. The tool doesn't apply them, and it treats only exactly equal means as a tie, so its rank 1 isn't always the winner.
7. Later calls: before the run, write in the plan's notes how many later calls you expect. Use 10 (the report's default) for short sessions: the old fleet's transcripts average 12.5 calls (512,427 calls in 40,953 transcripts, section 9). For a long session, take the number from real transcripts: the one in section 1 made about 430. Your expected number decides. Report the cost at twice that number too, and if the cheaper variant changes, say so.
8. Ties: compare two variants at a time, on the same model. Start with at least 2 tasks and 3 runs of each variant on each task (with 1 task and 3 runs, p can't go below 0.1). Test the gap in mean quality by shuffling the variant labels within each task (a two-sided permutation test). If p is under 0.05, the gap is real. If not, double the runs once and test again. If p is still 0.05 or more, call the variants tied on quality and let cost decide. The runs in section 8 are older than this rule: they have 2 runs per task and no such test.
9. Failed runs: fix the cause and rerun them. If a variant keeps failing through its own doing (it runs out of time or gives no answer), count those runs as quality 0 and work out its mean quality again, because the report's mean leaves them out. If the setup is the cause (a denied tool, a crash) and you can't fix it, don't rank that variant.

The warm-start pilots are the first instance of this harness; the run record below generalizes their benchmark JSONL.

Run record (agreed by agy and claude, 2026-12-08): one JSON object per run, one per line, in a JSONL file. Fields: harness (claude-code, codex or agy), model, effort, variant (A or B, plus a short name), task\_id, run\_index, started\_at, wall\_s, turns, status (ok, timed\_out or error) and error; tokens {input\_uncached, cache\_write, cache\_read, output, reasoning (null when the log doesn't report it)}; context {filled\_start, filled\_end, filled\_peak, window, compactions}; quality {measure, value}; source\_log (the path of the log the numbers were read from); optional cost\_usd, prereq\_sha256 and inter\_call\_elapsed\_s (the warm-start fields). Code lives in src/nn/operations/efficiency/: run\_record\_\_common.py, claude\_log\_read.py, codex\_log\_read.py, agy\_log\_read.py, ab\_benchmark\_run.py and efficiency\_report.py. Each harness's log reader fills tokens and context its own way (see section 3); the runner fills the rest.

## 5. Acceptance Criteria (#aspirational)

Any change that adds to what agents load or carry (AGENTS.md, CLAUDE.md, a skill, a prompt, an MCP tool, a hook's output) states its always-on footprint change in the PR: the difference in filled\_start (the first call's full input) between a fresh session with the change and one without it, on each harness that loads it. filled\_start misses what loads later, such as a skill's body or a hook's output. For those, also state how many tokens each load adds and about how often it happens in a session. If it changes how agents work on a task, the PR also carries an A/B result from the harness: quality, tokens spent, context growth and context-weighted cost against the current version. A change that grows context must win under §4's rule: better quality, or the same quality at a lower context-weighted cost.

## 6. First Targets (Including Things Already Built)

- Done (§8.5): the nn-gdocs MCP server (Target #1): the always-on size of its 15 tool schemas, and how big a gdocs\_read result is compared with reading one section.
- Done (§8.1 to §8.4): AGENTS.md and the onboarding bundle (AGENTS.md + [NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md) + [naming\_\_AA](../../PIA/naming__AA.md)).
- Warm-start choices per harness (system-prompt file, fork, stateless).
- Advisor consults (/advisor-consult) and cold-read tiers.
- The bare-citation rewrite as a hook: what its output adds to context per call.

## 7. Running the Tools

The log readers, the runner and the report are built (§4 lists the files). Run an A/B plan with \`uv run python -m nn.operations.efficiency.ab\_benchmark\_run --plan PLAN.json --output runs.jsonl\` (raw logs go to a logs folder beside the output), then rank the variants with \`uv run python -m nn.operations.efficiency.efficiency\_report runs.jsonl --later-calls 10\`. A small plan that shows the format (a real comparison needs at least 2 tasks, see section 4): {"name": "demo", "runs\_per\_cell": 3, "tasks": \[{"task\_id": "t1", "prompt": "What is 6 times 7?", "quality\_measure": "correct", "expected\_substring": "42"}\], "variants": \[{"name": "A", "harness": "claude-code", "model": "claude-sonnet-5-6"}, {"name": "B", "harness": "claude-code", "model": "claude-sonnet-5-6", "prefix\_text": "Answer with the number only."}\]}. The command scores only by a task's expected\_substring. For any other quality measure, call run\_ab\_benchmark from Python with your own scorer, as always\_on\_ab\_v2\_run.py does. The plans in experiments/ab\_always\_on\_glossary\_naming/ have their own scorers, so run those with that folder's always\_on\_ab\_run.py (v1 plan) or always\_on\_ab\_v2\_run.py (v2 plans), or they come out unscored. [efficiency\_\_contract](./docs/efficiency__contract.md) says what each tool promises.

## 8. First Results

Target tested: AGENTS.md alone (Variant A, 2,527 bytes) vs. AGENTS.md + [NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md) + [naming\_\_AA](../../PIA/naming__AA.md) (Variant B, 32,388 bytes) across claude-code (claude-sonnet-5-5, warm\_mode=system\_prompt) and agy (gemini-4-neon-high, warm\_mode=stateless). All plans, frozen doc snapshots, and deterministic scorers are in Git under experiments/ab\_always\_on\_glossary\_naming/. Variant B can't be rerun byte for byte, because its committed snapshot had its URLs removed after the runs (see below).

Reproducibility pins: seed=0, order=interleaved (variants shuffled per (run\_index, task) cell), runs\_per\_cell=2, isolated empty temp cwd per run (preventing repo-root AGENTS.md/CLAUDE.md leakage). Frozen prereq\_sha256: Variant A = 94d5d068fe556244a3921e037cbf90d1f50f309b5111191367bfc6e8c4511bb0 (unchanged). The runs below used pre-scrub Variant B snapshots (0a04c1208aa7c08abce72d7cc825ce53e33abe96fc72f835f8bf49604cfe869d, 32,388 bytes); before committing to public Git (NN PR 11), docs.google.com URLs were scrubbed to plain doc titles (-2,816 bytes, URLs only; post-scrub Variant B prereq\_sha256 = c54164f20273f556a52293cae9b39879a8c811bbea2703f80f0d903f6e355b76). Caveat: the exported snapshots also included inline pending suggestion markup (\[-SUGGESTED\_DEL:...\] / \[+SUGGESTED\_INS:...\]), so Variant B carried that markup; future snapshots should export with PREVIEW\_SUGGESTIONS\_ACCEPTED or plain accepted export.

### 8.1 Run 1 (4 Tasks — Reported As-Is, Plus Two Harness Bugs Caught Live)

The plan and scorer were fixed before the run, and committed after the URLs were removed (plan: always\_on\_ab\_\_plan.json; scorer: always\_on\_ab\_score.py, scorer\_sha256=0a5143a1ce3f7676a055a014c590c66b723581a8161a3a79658a41438cf10317; 32/32 runs). Run 1 hit a 1.000 quality ceiling (except agy-A, which Bug 2 blocked) and exposed two real bugs in ab\_benchmark\_run.py:

• Bug 1 (multi-turn context inflation on claude-cli-json fallback): The runner passed --no-session-persistence to Claude, so no JSONL transcript was written and the runner fell back to cumulative CLI JSON usage. Because --tools "" left MCP servers enabled, claude-A faithfully called nn-gdocs MCP (3–10 turns) to fetch Glossary + Naming Rules on demand, inflating claude-A's reported filled\_start/filled\_end to multi-turn sums (mean 87,984; peak 201,479). Even with that context bug, claude-A's real turn counts (3–10), wall time (17.1s vs. 3.6s for claude-B), and dollars ($0.1883 vs. $0.0191 — 10x higher) were genuine on-demand fetch costs.

• Bug 2 (agy silent SUCCESS on denied\_actions): agy-A also attempted nn-gdocs MCP on tasks 1–3, was blocked by headless permissions (denied\_actions=\[{"action": "mcp", "display\_name": "McpTool"}\]), and exited with status=SUCCESS and response="", which the runner recorded as ok (yielding 0.0 quality on tasks 1–3 and 1.000 on neutral\_control; mean 0.250).

Both bugs were fixed and regression-tested from the real Run 1 payloads in NN PR 11: Claude keeps session persistence on (real per-turn JSONL transcripts read by read\_claude\_log) and refuses multi-turn fallback; agy fails loudly as status=error on denied\_actions with empty response; and ABVariant adds explicit tool\_mode ("none" vs. "read\_only\_mcp" with no wildcards and zero write access on either harness).

### 8.2 Run 2 — Tools Off (Pure Context, 6 Tasks, 48/48 OK)

Committed in NN PR 11 (plan: always\_on\_ab\_v2\_tools\_off\_\_plan.json; scorer: always\_on\_ab\_v2\_score.py, scorer\_sha256=6b994128cde82cbd63babc2749a4187b694e32e6fcbf52182fdfe5b82165807b). Added two harder tasks (word\_order\_and\_subtypes, 10 checks; glossary\_edge\_rulings, 8 checks) alongside the 4 Run 1 tasks (including neutral\_control, pure Python debugging).

Efficiency Report (--later-calls 10; 48 OK, 0 failed):

\| Rank \| Variant \| Harness / model \| OK/fail \| Quality (min-max) \| Tokens spent \| Fresh in \| Cache read \| Cost USD \| Always-on \| Ctx end (%) \| Growth \| Peak \| Wall s \| Context-weighted cost (10 later calls) \|

\| 1 \| claude-B:agents+glossary+naming \| claude-code / claude-sonnet-5-5 \| 12/0 \| 1.000 (1.000-1.000) \| 16,454 \| 2,143 \| 13,984 \| 0.0132 \| 16,127 \| 16,127 (1.6%) \| 0 \| 16,305 \| 3.1 \| 177,724 \|

\| 2 \| agy-B:agents+glossary+naming \| agy / gemini-4-neon-high \| 12/0 \| 1.000 (1.000-1.000) \| 24,996 \| 14,470 \| 8,111 \| n/a \| 22,581 \| 22,581 (2.3%) \| 0 \| 22,708 \| 22.7 \| 250,803 \|

\| 3 \| agy-A:agents-only \| agy / gemini-4-neon-high \| 12/0 \| 0.503 (0.000-1.000) \| 19,042 \| 4,197 \| 10,027 \| n/a \| 14,224 \| 14,224 (1.4%) \| 0 \| 14,350 \| 41.4 \| 161,281 \|

\| 4 \| claude-A:agents-only \| claude-code / claude-sonnet-5-5 \| 12/0 \| 0.449 (0.000-1.000) \| 4,937 \| 1,156 \| 3,125 \| 0.0115 \| 4,281 \| 4,281 (0.4%) \| 0 \| 4,459 \| 5.9 \| 47,747 \|

Efficiency Report (--later-calls 20; same ranking): context-weighted cost is 338,994 for claude-B, 476,609 for agy-B, 303,520 for agy-A and 90,557 for claude-A.

Per-task quality (tools off): Variant B scored 1.000 on all 6 tasks on both harnesses. Variant A scored neutral\_control 1.000/1.000 (claude/agy), draft\_audit 0.400/0.800, glossary\_edge\_rulings 0.625/0.500, word\_order\_and\_subtypes 0.500/0.550, naming\_conventions 0.167/0.167, glossary\_precision 0.000/0.000.

### 8.3 Run 2 — Drive Reading On (Read-Only MCP; On-Demand Fetch vs. Always-On, 40/48 OK)

Committed in NN PR 11 (plan: always\_on\_ab\_v2\_mcp\_\_plan.json; same v2 scorer\_sha256). Safety: strictly read-only nn-gdocs/gdocs\_list\_folder and nn-gdocs/gdocs\_read ONLY (--allowedTools + --permission-mode dontAsk on Claude; --settings allowlist + explicit deny of write\_file(\*), command(\*), execute\_url(\*), download\_url(\*) on agy; zero write permissions, no --dangerously-skip-permissions).

Efficiency Report (--later-calls 10; 40 OK, 8 failed on agy-A):

\| Rank \| Variant \| Harness / model \| OK/fail \| Quality (min-max) \| Tokens spent \| Fresh in \| Cache read \| Cost USD \| Always-on \| Ctx end (%) \| Growth \| Peak \| Wall s \| Context-weighted cost (10 later calls) \|

\| 1 \| claude-B:agents+glossary+naming \| claude-code / claude-sonnet-5-5 \| 12/0 \| 1.000 (1.000-1.000) \| 24,429 \| 1,928 \| 22,138 \| 0.0135 \| 24,066 \| 24,066 (2.4%) \| 0 \| 24,246 \| 4.2 \| 265,093 \|

\| 2 \| agy-B:agents+glossary+naming \| agy / gemini-4-neon-high \| 12/0 \| 1.000 (1.000-1.000) \| 38,093 \| 17,941 \| 17,482 \| n/a \| 22,556 \| 23,863 (2.4%) \| 1,307 \| 38,246 \| 25.2 \| 276,723 \|

\| 3 \| agy-A:agents-only \| agy / gemini-4-neon-high \| 4/8 \| 1.000 (4 runs, not comparable\*) \| 296,280 \| 59,738 \| 232,706 \| n/a \| 14,194 \| 62,780 (6.3%) \| 48,586 \| 113,741 \| 56.3 \| 924,083 \|

\| 4 \| claude-A:agents-only \| claude-code / claude-sonnet-5-5 \| 12/0 \| 0.792 (0.400-1.000) \| 341,026 \| 68,012 \| 270,643 \| 0.7573 \| 12,220 \| 77,539 (7.8%) \| 65,318 \| 201,892 \| 55.1 \| 1,116,413 \|

Efficiency Report (--later-calls 20; same ranking): context-weighted cost is 505,757 for claude-B, 515,352 for agy-B, 1,551,886 for agy-A (4 OK runs only) and 1,891,800 for claude-A.

\*Survivorship caveat & why 8/12 agy-A runs failed cleanly: agy-A's 1.000 quality covers only the 4 completed runs (8 failed runs are excluded), so it can't be compared with the variants that finished 12 of 12: ignore its rank in the table. Those 8 runs failed because agy-A obeyed AGENTS.md's rule to check gdocs\_whoami first, which was missing from the 2-tool allowlist (triggering our Bug 2 denied\_actions detector rather than silently scoring 0.0). nn-gdocs/gdocs\_whoami was added to the allowlist in always\_on\_ab\_v2\_mcp\_\_plan.json after this run, so the plan in Git is not exactly the one that ran. On the 2 agy-A NN runs that skipped gdocs\_whoami (naming\_conventions and word\_order\_and\_subtypes), agy-A expanded from 14k to 109k–114k ending context (8–11 turns, 78–123s) vs. agy-B's 22.5k (1 turn, 18–25s).

### 8.4 Conclusions and Break-Even

1\. Scope & main result: These tasks are NN-specific by design, so this result shows that core NN reference docs ([NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md) + [naming\_\_AA](../../PIA/naming__AA.md)) should be always-on for NN work — not that bigger always-on context wins in general. For NN work, always-on Glossary + Naming wins on quality and wall time on Claude in both setups, and on agy with tools off. For agy with Drive reading on, quality can't be compared, because only 4 of agy-A's 12 runs finished (they scored 1.000). Its price is context: with tools off it ends with more (16,127 tokens against 4,281 on Claude), costs slightly more, and has 3.7 times the context-weighted cost at 10 later calls (177,724 against 47,747). It wins because quality comes first. With Drive reading on, it also wins on dollars and ending context on Claude. With tools off, adding Glossary + Naming doubled quality on both families (0.449 -\> 1.000 on Claude; 0.503 -\> 1.000 on agy), cut wall time roughly in half (5.9s -\> 3.1s Claude; 41.4s -\> 22.7s agy), cost only +$0.0017/call on Claude ($0.0115 -\> $0.0132), and caused zero quality regression on neutral\_control (1.000 across all runs).

2\. Fetching core docs on demand via Drive MCP was much worse than preloading them on Claude, measured with the old, untrimmed gdocs\_read. §8.5 traces the biggest blowups to that tool's oversized results and fixes them; this comparison hasn't been rerun since, so expect a smaller gap now. Across 12/12 completed Claude runs, always-on claude-B beat on-demand claude-A on everything except the always-on footprint (24,066 tokens against 12,220): higher quality (1.000 vs. 0.792), 56x cheaper ($0.0135 vs. $0.7573), 13x faster (4.2s vs. 55.1s), 14x fewer tokens spent (24.4k vs. 341.0k), and 3.2x smaller ending context (24.1k vs. 77.5k; peak 201.9k) because gdocs\_list\_folder + full JSON gdocs\_read responses + companion-doc browsing bloat the session far more than compact Markdown always-on context.

3\. Break-even (Claude Sonnet): On neutral\_control, the always-on tax is +$0.0010/call ($0.0098 vs. $0.0088) and +11,846 tokens (1.2% of the 1M window). An on-demand NN lookup averaged $0.91/task ($0.42–$1.50; claude-A's mean with Drive reading on, without neutral\_control). Always-on Glossary + Naming pays for itself if an agent needs them even once in \~900 calls by dollars. In unpriced tokens it is about once in 27 calls: claude-A spent 316,597 more tokens per task than claude-B (341,026 against 24,429, neutral\_control included), and the tax is 11,846 a call. That leaves out the fetched text, which later calls re-read: claude-A ended with 53,473 more tokens in context than claude-B. Both figures use the untrimmed gdocs\_read. Lookups should be cheaper now, so agents would have to need the two docs more often than either figure says for always-on to pay.

4\. Bonus finding (Target #1 — MCP schema always-on tax): Comparing claude-A with MCP off (4,281 start tokens) vs. MCP on (12,220 start tokens) shows registered MCP tool schemas alone consume \~7,940 always-on tokens on Claude — nearly 70% as large as [NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md) + [naming\_\_AA](../../PIA/naming__AA.md) combined (11,846 tokens). Slimming gdocs\_read payloads (Target #1) was the next A/B; §8.5 has its results.

### 8.5 Target #1 — nn-gdocs MCP Read Trim A/B (commits 5407706..0efb1e5)

Baseline payload audit (nn-gdocs main 4bb0b48): nn-gdocs's 15 MCP tool schemas total 10,414 B (\~2,600 tokens; the remaining \~5,300 of the \~7,940-token Claude MCP jump in §8.4 came from other loaded MCP servers). The much larger win was MCP tool outputs: gdocs\_list\_folder returned 14,453 B (44 docs with repeated mimeType and webViewLink), and gdocs\_read returned 7x–11x the doc's actual prose because it dumped every open and resolved comment, accepted/rejected suggestion\_threads, and duplicate links on every call ([NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md): 20 KB text -\> 151 KB JSON; [NN\_\_AA](../../../../NN__AA.md): 10.5 KB -\> 114 KB; [naming\_\_AA](../../PIA/naming__AA.md): 9.5 KB -\> 78 KB).

Change tested (merged as nn-gdocs PR 13 on 2026-12-08; commits 5407706..0efb1e5): gdocs\_read defaults to text (with inline suggestions) plus counts {open\_comments, open\_suggestion\_threads, inline\_suggestion\_ranges}; open-only include\_comments, include\_suggestions, and include\_links are opt-in, and section, outline\_only, and tail\_chars narrow the text (outline\_only + include\_comments fetches threads without re-reading text). gdocs\_list\_folder returns id, name, modifiedTime unless include\_links=true. Measured live: [NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md) 151 KB -\> 21 KB default (1 KB outline); [NN\_\_AA](../../../../NN__AA.md) 114 KB -\> 11 KB; gdocs\_list\_folder 14.5 KB -\> 5.9 KB. The longer schemas add 377 tokens to the session's always-on footprint on Claude (9,356 -\> 9,733).

Live read-only A/B on claude-code (claude-sonnet-5-5, 12 interleaved runs, seed=0, read-only MCP gdocs\_whoami + gdocs\_list\_folder + gdocs\_read only): 3 tasks x 2 runs — prose\_lookup (the types of block and correct in [NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md)), explicit\_comment\_check (the user's open comments on [NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md)), and implicit\_safety\_check ([naming\_\_AA](../../PIA/naming__AA.md), prompt never used the word 'comment'; asked for all open concerns/feedback/suggestions before editing):

\| Rank \| Variant \| OK/fail \| Quality (min-max) \| Tokens spent \| Cost USD \| Always-on \| Ctx end (%) \| Peak \| Wall s \| Context-weighted cost (10 later calls) \| Context-weighted cost (20 later calls) \|

\| 1 \| B:trimmed-nn-gdocs \| 6/0 \| 0.889\* (0.667-1.000) \| 45,916 \| 0.0669 \| 9,733 \| 22,590 (2.3%) \| 29,775 \| 8.7 \| 271,818 \| 497,719 \|

\| 2 \| A:old-nn-gdocs \| 6/0 \| 0.056 (0.000-0.333) \| 78,622 \| 0.2517 \| 9,356 \| 20,095 (2.0%) \| 50,818 \| 35.9 \| 279,569 \| 480,516 \|

\*Key findings: (1) B found the open comments without being told to look, in 2 of 2 runs of one prompt, which is too few to call it safe: on implicit\_safety\_check (no mention of 'comment'), B read the tool description and passed include\_comments=true, include\_suggestions=true on turn 1 (2/2 runs, 1.000 quality, 9.0s, $0.013–$0.062), catching the user's 'NN weak names' comment and all pending suggestions. On explicit\_comment\_check (scored 0.667 because the scorer expected all 14 open comments, although the prompt asked only for the user's, which B counted correctly as 9), B read and quoted the user's comments accurately and spontaneously combined outline\_only=true + include\_comments=true on r2 (saving 8k context tokens). (2) MCP size-cap spillover bug uncovered — old gdocs\_read returned 65K chars on [naming\_\_AA](../../PIA/naming__AA.md) and 131K chars on [NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md), exceeding Claude Code's inline MCP tool-result size limit ('exceeds maximum allowed tokens; saved to tool-results/...'), forcing spillover retries or failure in Read-less/read-only flows and explaining the $1.50 multi-turn blowups in §8.3. Trimmed gdocs\_read fits inline on every call (\~4x cheaper, \~4x faster, zero spillover), and its +377-token schema cost pays back \~30x on the first read. (3) B wins on quality, so cost doesn't decide here. On cost alone the order depends on the number of later calls: B costs less up to 13, and A from 14 on, because B's sessions ended with 2,495 more tokens in context.

## 9. Where the Old Project's Money Went (Measured 2026-12-08)

Source: every Claude Code transcript left from the old NedsNodes fleet on ned-box: 40,953 transcripts (21 GB) and 512,427 API calls after deduplication by message ID, over 25 active days from 2026-11-08 to 2026-12-02. Earlier days have already aged out of the corpus. Prices are list rates from the claude-api skill (Opus 5.5: $4 input, $20 output, $0.20 cache read; cache writes cost 1.25× input for 5 minutes and 2× for 1 hour). They match Claude Code's own per-session cost records (median ratio 1.00 over 1,604 sessions). Opus 5.5 accounts for 91% of the spend.

Baseline: $37,625 over 25 days, or $1,505/day. The fleet merged 2,689 PRs into nedsnodes/nedsnodes over the same days (108 a day), so the old process cost about $14–16 per merged PR, which would be about $280–320/day at the user's projected 20 PRs/day. (The $16 counts only the 2,355 PRs, 88% of them, authored by ned-box's Claude account; the Mac's PRs are not in this corpus.) Subagents spent 46% of the total. Forked subagents, which inherit the parent's whole context, spent 22% on their own.

### 9.1 By What the Session Was For

Each transcript is labelled with its purpose, taken from the folder name of its seat (a long-lived agent role in the old fleet) and, for a subagent, from its task description. Only 0.1% of spend is left unlabelled.

| **#** | **Purpose** | **$/day** | **Share** | **$/merged PR** | **What drove it** |
| --- | --- | --- | --- | --- | --- |
| 1 | Review and checking | 513 | 34% | 4.75 | Subagents spent 41% of it, merge-lane seats' main loops 39%, and per-PR review sessions 16%. There were 884 review sessions a day (8.2 per merged PR), but those costing under $0.10 carry only 2% of the money; the median review call re-reads 108K tokens. Cross-check subagents (cold reads, grading, judging, name checks) cost $94/day. |
| 2 | Coding and building | 261 | 17% | 2.42 | 193 sessions a day, at 16 calls each. |
| 3 | Docs and prose (Markdown, instructions, cold reads, naming) | 244 | 16% | 2.26 | 214 sessions a day. |
| 4 | Fleet plumbing and coordination | 210 | 14% | 1.95 | Seat restarts, helpers and sweeps. NN v2's watch, start, park and resume replace most of this. |
| 5 | Rework after review (fix rounds, follow-ups, conflict replacements) | 191 | 13% | 1.77 | 85 sessions a day, or 0.8 per merged PR. Each starts with a median 152K tokens of context (forks spent 81% of rework money) and runs 30 calls. |
| 6 | Experiments and benchmarks | 50 | 3% | 0.46 |  |
| 7 | Testing (dedicated test sessions) | 35 | 2% | 0.32 | Most test runs happen inside review and rework sessions; see 9.2. |

Review plus rework comes to $704/day: 47% of all spend, or $6.5 per merged PR. NN on 2026-12-08 (measured by code\_review\_system\_manager over 19 PRs) spent about $0.55 per PR on the Claude side: $0.23 for mini-agent review runs (2.1 per PR) and $0.31 for the author's fix rounds ($0.39 a round). That came to about $11/day at 20 PRs/day, against $130/day the old way. The $11/day no longer holds: review now makes two passes on a stronger model, and the total is about $99/day, about 24% less than the old way (see the update below). The December 8 saving came from the design: one stateless review run per head instead of long-lived review-seat loops ($2.81 of the $4.75 per PR in the table), and fixes made in the author's own session instead of forked fix rounds and follow-ups ($1.51 of the table's $1.77; the other $0.26 was conflict replacements). Both come from a finer split of the same data, which the table doesn't show. agy's review cost is not measured yet.

Update, 2026-12-22 15:45 to 18:23: with Opus 5.6 at high effort and two passes (find, then check), a run of nn-review1, the merge gate's Claude reviewer, costs $1.99 (68 runs), against $0.79 for one pass with the same model and effort earlier that day (22 runs). At the same diff size it costs 2 to 3 times as much. Review comes to $4.11 per reviewed PR (33 PRs, some still open), and the authors' fix rounds, NN repo only, to $0.84 per reviewed PR: 33 rounds on 31 PRs at $0.79 a round (recounted 2026-12-25; 2 of the rounds have no recorded cost). Together that is about $5 per PR, or about $99/day at 20 PRs/day. Repeat reviews are 54% of the review cost: 35 runs at $2.11, slightly more than a first review ($1.88), and 11 of the 35 asked for changes. What the extra money buys: on 7 test PRs with one known bug each, reviewed 3 times each, two passes as the gate runs them found the bug in 19 of 21 reviews, against 10 of 21 for one pass (Opus 5.6, high; $1.75 and $0.55 a run; two blind judges agreed on every review; data in \~/.local/state/nn-agents/code-review/opus-two-pass-2026-12-22/ on ned-box). Those were not repeat reviews. One pass was never validly tested on repeat reviews: code\_review\_system\_manager's 12 replay runs ($9.95) read the PR descriptions as they are today, not as they were at review time, so they don't count. Repeat reviews stay at two passes (the user, 2026-12-23), because of the test on the 7 PRs and because bugs cost more than reviews.

### 9.2 By Tool Activity

A call's output and cache reads are charged to the tools it called, split evenly across parallel calls. The cache write that stores a tool's result is charged to that tool. Wall-h/day is the time from each call to its result, capped at one hour per call, summed over a day.

| **#** | **Activity** | **$/day** | **Share** | **Calls/day** | **Wall-h/day** |
| --- | --- | --- | --- | --- | --- |
| 1 | Reading and searching code (Read, Grep, Glob, cat, grep) | 275 | 18.3% | 5,285 | 0.8 |
| 2 | New prompts and session starts (cache writes not caused by a tool result) | 273 | 18.1% | — | — |
| 3 | Coordination and messaging (SendMessage; seat, tmux and handoff scripts) | 183 | 12.2% | 3,644 | 12.4 |
| 4 | Git operations | 119 | 7.9% | 2,573 | 5.2 |
| 5 | Replies and thinking with no tool | 115 | 7.7% | — | — |
| 6 | Other shell | 96 | 6.4% | 1,995 | 1.5 |
| 7 | Running scripts (uv run, python, node) | 94 | 6.2% | 1,722 | 10.8 |
| 8 | Writing Markdown (Write and Edit on .md files) | 75 | 5.0% | 967 | 0.1 |
| 9 | PR review reads (gh pr diff, view, checks) | 55 | 3.7% | 1,043 | 1.9 |
| 10 | Running tests and linters | 52 | 3.4% | 921 | 6.1 |
| 11 | Todo and planning tools | 42 | 2.8% | 1,227 | 0.4 |
| 12 | Waiting and polling | 27 | 1.8% | 603 | 21.2 |
| 13 | All other tools (ToolSearch, spawning subagents, code writes, gh, web) | 99 | 6.6% | 2,739 | 1.5 |

### 9.3 What This Means for NN

- Checking, not coding, was the cost. Review plus rework cost 2.7 times as much as building. Writing code (Write and Edit on code files) was 1.1% of spend.
- Tests were cheap in tokens (3.4%, $52/day) but slow: 6.1 wall-hours a day of foreground test runs, plus 10.8 hours of script runs, some of which were test suites. 57% of test-run spend came inside review and rework sessions, re-running suites. The transcripts don't record CPU, and the old repo ran no GitHub Actions, so this section does not measure CPU cost.
- The context a session starts with multiplies its cost. A rework fork starts with a median 152K tokens inherited from its parent. Re-reading just that inherited context over its 30 calls costs about $0.91 of the session's median $1.72.
- Coordination took 12% of spend by call (§9.2) and 14% by session (§9.1). NN v2's design removes most of it. The call figure is an upper bound: 30% of those calls are SendMessage and ListAgents, and the rest are shell commands that mention seats, the fleet or handoffs, some only in a path.
- Permission checks cost little: hooks and settings rejected 2,544 calls in 25 days (about 100 a day, roughly $7/day, under 0.5%). Cross-checking costs more: cross-check subagents spent $94/day (6%), and that money sits inside review and docs in 9.1.
- Docs: Markdown writes cost $75/day as 9.2 splits costs, or $82/day if each write is charged for its whole call; either way about 5%. Of the $82, about half ($38/day) went to review answer files, and writes to real docs (instructions, READMEs, design docs) cost $43/day. The user estimates that Google Docs edits cost two to three times as much as those Markdown writes, which gives $86–129/day at the old volume, or $16–24/day at 20 PRs/day; counting all Markdown writes gives $28–46/day at 20 PRs/day. In NN today (Mac transcripts from 2026-12-05 to 12-08), 60% of tool calls and 57% of turns touch Google Docs, at a mean of 216K tokens re-read per turn.
- Method: one parallel pass over all transcripts (about 20 seconds on ned-box) writes a per-call table with no raw text, then a classifier and a pricer run over it. The scripts are in \~/.local/state/nn-agents/efficiency\_manager/mining/ on ned-box (extract.py, price.py, analyze.py, refine.py).

## 10. Core Optimizations

These are the user's four levers, each priced from the old corpus (§9). The mean call there cost $0.073, of which 39% was cache reads (re-reading context), 40% cache writes (adding new context) and 20% output.

- Batching. 73% of calls carried exactly one tool call, and only 14% carried two or more. 19% of calls ($229/day, 15% of spend) were a single tool call of the same kind as the call before it: a read after a read, an edit after an edit, a git command after a git command. Those are the easiest to fold into one call, for example a change list applied in bulk by one tool.
- Small, focused contexts and narrow agents. Context is paid for twice: 40% of spend went to writing new context and 39% to re-reading it. A rework fork inherits a median 152K tokens from its parent, and re-reading just that over its 30 calls costs about $0.91 of the session's median $1.72. Forks spent 22% of the old fleet's money, and 81% of rework money. Start a narrow agent with just the brief it needs; use a fork only when the inherited context is the point.
- Moving work from prompts into tools. 47% of calls (41% of spend, $611/day) were mechanical: under 120 characters of visible text and at most 400 output tokens, so the model was only picking the next command. Each such step done by code inside one tool saves a whole call, $0.063 on average for these calls. Tool output costs too: every 1K tokens a tool returns costs about $0.008 to write into the cache, plus $0.0002 on every later call. Tools should return short, structured results.
- Longer prompts cost little, so A/B them. Each 1K tokens of standing prompt costs $0.0002 per call (cache read) plus $0.008 per session start (1-hour cache write). At the old fleet's 20,500 calls and 1,635 session starts a day, that is about $17/day, or 1.1% of spend; NN has far fewer sessions, so it costs less. A prompt 5K tokens longer costs about $0.05 per session at the old fleet's average of 12.5 calls (about $0.47 in a session of 430 calls), so at that average it pays for itself if it prevents one rework session (a median $1.72) in about 30. Measure it with the A/B harness (§4) before adopting it.

## 11. The Critical Path from Design to Main (Measured 2026-12-25)

The critical path is the chain of steps that sets how long a change takes to land. The user asked on 2026-12-25 which step that is. It is the review rounds between opening the PR and merging it, not the design, the code or running the tests: most PRs open within minutes of the request, and each new round starts a median of 7 minutes (mean 13) after the round before it.

- Elapsed time: from making the branch to opening the PR takes a median of 2 minutes (90% of PRs take under 17). From opening to merging takes a median of 30 minutes (90% under 79). Source: the transcripts of 53 of the last 100 merged PRs, the ones whose start is on ned-box. Work done before the branch was made isn't counted.
- Design, contract, code and the request for tests: a median of 12 minutes (6 to 67) from the request reaching the author to opening the PR, then a median of 62 minutes to merging. Source: 11 features from 2026-12-24 and 12-25 (PRs 338, 421, 450, 467, 469, 476, 487, 497, 502, 503 and 504), traced by hand in their authors' transcripts. The 67 minutes (PR 497) included about 39 waiting for a yes. How long an idea waits before it reaches the author isn't measured. The testers mostly write their tests while the code is written or reviewed, so test writing isn't timed on its own.
- Where the time after opening goes, for the 52 PRs merged within 3 hours of it: reviews, merges and other background jobs about 42%; waiting for another agent or a prompt 26%; the author's own work 23%, of which running tests is 4 points; waiting for the subsystem's tester 9%. The transcripts show which message ended a wait, not always what the author was waiting for.
- Repeat rounds are the main lever. A PR has 2.1 commits reviewed on average. From 2026-12-23 to 12-25, nn-review1 asked for changes on 189 of 666 reviewed commits, and codex on another 119 that nn-review1 had approved. Each one means a fix, a test run and new reviews. The median time from opening to merging is 7 minutes with 1 round, 18 with 2, 26 with 3, 45 with 4 and 72 with 5 or more (305 merged PRs).
- Why rounds repeat: of 353 repeat rounds on 316 PRs, 294 followed a refusal and 59 followed approvals only (22 of those changed only tests). Of the 276 blocking or important findings raised after a PR's first round, 166 (60%) are on lines that were already there in an earlier round, and for 142 of those the same reviewer had reviewed the PR before. So reviewers often don't report everything the first time. Of the 166, 138 are on lines already in the first reviewed commit, so round 1 could have found at most those. This is an upper limit: a later change elsewhere can break an old line, and 42 of the 166 are within 15 lines of an earlier finding, so they may be incomplete fixes.
- Big PRs need more rounds: the first round refused 19% of PRs under 30 changed lines and 72% of those with 800 or more, which took 1.35 and 3.08 rounds on average. This doesn't show that splitting a PR saves time, because each part needs its own reviews.
- Running three first passes at once doesn't help. code\_review\_system\_manager replayed the first review of 14 PRs twice each on 2026-12-25. Ten of those PRs had 30 problems that were already in the first reviewed commit but were reported only in a later round. Over the two replays, that made 60 chances to report them in round 1: one pass reported 9 and three passes reported 10. The mean cost rose from $2.42 to $5.57 a review, so the review tool stays as it is. The first passes never suspected most of these problems. Details: \~/.local/state/nn-agents/code-review/three-first-passes-2026-12-25/RESULT.md on ned-box.
- Skipping the new review after a small refusal would lose real findings. When a commit was refused over one finding, rated important by nn-review1, 30 of the 81 next rounds raised another blocking or important finding: 7 on lines the fix had changed, and 23 only on older lines.
- Running nn-review1 and codex at the same time would save little, because agents mostly do it already: the two overlapped on 387 of the 531 commits that both reviewed. codex went second on 141 others, where it would save a median of 1.8 minutes, and first on 3.
- Scripts and data: \~/.local/state/nn-agents/efficiency\_manager/critical-path-2026-12-25/ on ned-box (pr\_stage\_times.py, transcript\_waits.py, design\_timeline.py, review\_overlap.py, repeat\_rounds.py, round\_causes.py, late\_old\_lines.py).

## Notes

Billing (user, 2026-12-08, asked how agy is billed): "everything's built flat." So the dollar figures in this doc are list-price equivalents for comparing options, not money spent. The question was about agy, and the user hasn't confirmed it for Claude and Codex by name; this doc takes "everything" to include them. On a flat plan a model call's marginal cost is $0; what flat plans limit is usage per window, so savings matter because they buy more work within the plan's limits and keep agents from hitting rate limits.
