Parent: [operations\_\_AA](../operations__AA.md) · Exports To: src/nn/operations/efficiency/efficiency\_\_AA.md · Owner: efficiency\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T00:06Z · #last\_fast\_review: 2026-12-26T16:08Z · #last\_full\_review: 2026-12-26T04:39Z

Related: [efficiency\_\_contract](./docs/efficiency__contract.md) (what the tools promise) · efficiency\_\_test\_plan (Drive only) (how those promises are tested) · [cold\_read\_\_HLD](../../pinfo/prose_review/cold_read/docs/cold_read__HLD.md) · [agent\_instructions\_\_AA](../../agent_systems/agent_instructions/agent_instructions__AA.md) · [NN\_principles](../../common/docs/NN_principles.md) · [tools\_\_list](../../tools/tools__list.md)

---

Scope: how NN measures the token and context cost of anything an agent runs, compares two variants in an A/B test, and makes those numbers part of acceptance. It also covers what each kind of work costs (section 9), how to cut cost (section 10) and what slows a change on its way to main (section 11). Out of scope: money budgets, and model choice for its own sake.

Cost versus care: until the user says otherwise, choose the careful option over the cheap one: thorough reviews, Fable or Opus where judgment matters, more mini-agent passes. This agrees with the rule for A/B tests in section 4: quality comes first, and cost decides only between options of equal quality. Cost is still measured and reported, but it does not block careful work, and analysis such as log mining has no spend cap. No spend stop until NN is at full scale.

## 1. Why Context Matters More Than Tokens

Context filled affects every later token spent, so it is part of our acceptance criteria.

Tokens spent are paid once. Context filled is paid again on every later turn of that session: each call re-reads the whole context (cached reads are cheaper, but not free), it crowds out room for the actual work, and it brings compaction, with its loss of detail, sooner. Two variants that cost the same tokens today can differ greatly in what they cost for the rest of the session. So NN measures both, and weights context by how long it stays.

### Calls: Why Fewer Is Cheaper

A call is one request to the model. An agent works in a loop: the model reads its whole context and answers with text or a tool request; the harness runs the tool and appends the result; then the model is called again and reads the whole context once more, now with the result in it. So every round of tool use costs one more call (several tools requested in one turn share it), and every call re-reads everything in context. Tokens spent in a session are roughly the number of calls times the average context. Example: one claude session on 2026-12-08 made about 430 calls at an average of 326,000 tokens of context, which is about 139 million tokens read, against only 470,000 tokens written.

The main lever is to put many mechanical steps behind one meta-tool that uses code, focused prompts and minimal specialty agents, so that the big agent isn't bothered. From cheapest to most expensive, do each step with the first of these that can do it:

1\. Plain code: no model at all. One tool call can do many steps (for example, ten doc edits in one script instead of ten MCP calls).

2\. Code plus one focused prompt, inside a `smart_meta_tool`: code does the mechanics and sends only the judgment to a model, in one call with a small context, on the cheapest model that is good enough.

3\. A minimal agent loop: a fresh small agent with only the files it needs, for a judgment that needs exploring. Its calls re-read only its small context, and only its short answer reaches the big agent. It costs a start-up (its system prompt and tool definitions, often several thousand tokens) and a brief that must stand on its own.

4\. The big agent: only for what needs the whole project context or the human.

Rules that keep calls cheap: batch work into one call; return compact results (counts, diffs and summaries, never whole dumps; see §8.5); ask for several independent tools in one model turn, since they share one call; keep a stable prefix so the provider's cache can reuse it; and start a new session rather than letting one session grow without limit.

## 2. What Gets Measured

| **Measure** | **Meaning** |
| --- | --- |
| tokens spent | Input (uncached, cache write, cache read) and output tokens for one task, including those of every subagent and mini-agent the variant starts (see section 4) |
| wall-clock time | Seconds from the start of the task to its end |
| context filled | Tokens resident in the session's context after the task: the last call's full input size |
| context fraction | Context filled divided by the model's context window (for example 1,000,000 for a Claude Code session with a 1M window, and 475,000 for gpt-6.2-sol as Codex reports it) |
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

1. Fix the task set: real NN tasks with a quality measure (for example the seeded-defect docs from [cold\_read\_\_HLD](../../pinfo/prose_review/cold_read/docs/cold_read__HLD.md)).
2. Run each variant on each task in a fresh session, several times per model family, with the same model and effort.
3. Read every run's numbers from the harness logs (section 3), never from the agent's own report.
4. Subagents and mini-agents: count everything a variant causes. Their tokens and dollars belong to the variant's tokens spent and cost, or moving work out of the parent would look free. Their context doesn't count in the parent's context filled; only the answer they return does. The Claude log reader counts the session's subagents. No reader counts mini-agents, which have logs of their own: add those by hand. The A/B runner gives Claude no subagent tool.
5. Report per variant: quality, tokens spent, context filled and fraction, context growth, always-on footprint, context-weighted cost, wall-clock time, and the spread across runs.
6. Choose the winner by quality first, and by context-weighted cost only when quality is tied. A cheaper variant that loses quality doesn't win. efficiency\_report ranks this way: highest mean quality first, and ties go to the lower context-weighted cost. It averages only the runs that finished and counts failed and timed-out runs separately. The next three rules are for whoever reads the report. The tool doesn't apply them, and it treats only exactly equal means as a tie, so its rank 1 isn't always the winner.
7. Later calls: before the run, write in the plan's notes how many later calls you expect. Use 10 (the report's default) for short sessions: the old project's transcripts average 12.5 calls (section 9). For a long session, take the number from real transcripts: the one in section 1 made about 430. Your expected number decides. Report the cost at twice that number too, and if the cheaper variant changes, say so.
8. Ties: compare two variants at a time, on the same model. Start with at least 2 tasks and 3 runs of each variant on each task (with 1 task and 3 runs, p can't go below 0.1). Test the gap in mean quality by shuffling the variant labels within each task (a two-sided permutation test). If p is under 0.025, treat the gap as real, and the variant with the higher mean quality wins, however small the gap. If not, double the runs once and test again at 0.025. The limit is 0.025 because testing twice at 0.05 would raise the chance of a false winner between equal variants from 5% to about 8%. If p is still 0.025 or more, no gap was shown, but that doesn't prove the variants equal. So before the run, write in the plan's notes the largest gap in mean quality that you would accept as a tie. If the measured gap is no larger, call the variants tied and let cost decide. If it is larger, the result is undecided: keep the current version, or plan a new test with more runs.
9. Failed runs: fix the cause and rerun them. If a variant keeps failing through its own doing (it runs out of time or gives no answer), count those runs as quality 0 and work out its mean quality again, because the report's mean leaves them out. If the setup is the cause (a denied tool, a crash) and you can't fix it, don't rank that variant.

Run record: one JSON object per run, one per line, in a JSONL file. Fields: harness (claude-code, codex or agy), model, effort, variant (A or B, plus a short name), task\_id, run\_index, started\_at, wall\_s, turns, status (ok, timed\_out or error) and error; tokens {input\_uncached, cache\_write, cache\_read, output, reasoning (null when the log doesn't report it)}; context {filled\_start, filled\_end, filled\_peak, window, compactions}; quality {measure, value}; source\_log (the path of the log the numbers were read from); optional cost\_usd, prereq\_sha256 and inter\_call\_elapsed\_s (the warm-start fields). Code lives in src/nn/operations/efficiency/: run\_record\_\_common.py, claude\_log\_read.py, codex\_log\_read.py, agy\_log\_read.py, ab\_benchmark\_run.py and efficiency\_report.py. Each harness's log reader fills tokens and context its own way (see section 3); the runner fills the rest.

## 5. Acceptance Criteria (#aspirational)

Any change that adds to what agents load or carry (AGENTS.md, CLAUDE.md, a skill, a prompt, an MCP tool, a hook's output) states its always-on footprint change in the PR: the difference in filled\_start (the first call's full input) between a fresh session with the change and one without it, on each harness that loads it. filled\_start misses what loads later, such as a skill's body or a hook's output. For those, also state how many tokens each load adds and about how often it happens in a session. If it changes how agents work on a task, the PR also carries an A/B result from the harness: quality, tokens spent, context growth and context-weighted cost against the current version. A change that grows context must win under §4's rule: better quality, or the same quality at a lower context-weighted cost.

## 6. Still to Measure

- Warm-start choices per harness (system-prompt file, fork, stateless).
- Advisor consults (/advisor-consult) and cold-read tiers.
- The bare-citation rewrite as a hook: what its output adds to context per call.
- How long an idea waits before its author starts on it, and how long test writing takes by itself.

## 7. Running the Tools

The log readers, the runner and the report are built (§4 lists the files). Run an A/B plan with \`uv run python -m nn.operations.efficiency.ab\_benchmark\_run --plan PLAN.json --output runs.jsonl\` (raw logs go to a logs folder beside the output), then rank the variants with \`uv run python -m nn.operations.efficiency.efficiency\_report runs.jsonl --later-calls 10\`. A small plan that shows the format (a real comparison needs at least 2 tasks, see section 4): {"name": "demo", "runs\_per\_cell": 3, "tasks": \[{"task\_id": "t1", "prompt": "What is 6 times 7?", "quality\_measure": "correct", "expected\_substring": "42"}\], "variants": \[{"name": "A", "harness": "claude-code", "model": "claude-sonnet-5-6"}, {"name": "B", "harness": "claude-code", "model": "claude-sonnet-5-6", "prefix\_text": "Answer with the number only."}\]}. The command scores only by a task's expected\_substring. For any other quality measure, call run\_ab\_benchmark from Python with your own scorer, as always\_on\_ab\_v2\_run.py does. The plans in experiments/ab\_always\_on\_glossary\_naming/ have their own scorers, so run those with that folder's always\_on\_ab\_run.py (v1 plan) or always\_on\_ab\_v2\_run.py (v2 plans), or they come out unscored. [efficiency\_\_contract](./docs/efficiency__contract.md) says what each tool promises.

## 8. What the A/B Tests Showed

These findings hold for the models and dates given. Each comes from 2 runs per task, fewer than section 4 asks for, so test again before you rely on a small difference.

### 8.1 Put the Glossary and Naming Rules in the Starting Context

An agent whose work uses NN terms or names should start with the text of [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md) and [naming\_\_AA](../../pinfo/naming__AA.md), not fetch it when needed. In the six-task test (section 8.2), adding the two docs to AGENTS.md raised mean quality from 0.449 to 1.000 on claude-sonnet-5-5 and from 0.503 to 1.000 on gemini-4-neon-high, and quality on the task that isn't about NN stayed at 1.000. The two docs added about 11,800 tokens to the context, and $0.0010 a call on claude-sonnet-5-5 (checked 2026-12-08). This doesn't show that other docs belong in the starting context: test each one.

MCP tools fill context even when no one calls them. The tool schemas of the MCP servers registered on ned-box took about 7,900 tokens of each Claude session in the test (checked 2026-12-08, claude-sonnet-5-5). Register only the servers that an agent uses.

### 8.2 The Six-Task Test

Use this test to check whether a set of starting docs makes an agent know and apply NN's terms and naming rules. Five tasks ask for NN names, glossary meanings and an audit of a draft. The sixth, neutral\_control, is plain Python debugging, and shows whether the added docs hurt other work. The scorer, always\_on\_ab\_v2\_score.py, is plain code: a task's quality is the share of its checks that pass. In experiments/ab\_always\_on\_glossary\_naming/, always\_on\_ab\_v2\_tools\_off\_\_plan.json runs the tasks with no tools, and always\_on\_ab\_v2\_mcp\_\_plan.json lets the agent read Google Docs. The plans use saved copies of the docs, so compare only runs that used the same copies. The copy of the two docs in Git isn't the one behind the numbers in section 8.1: its URLs were removed after those runs.

### 8.5 Keep Tool Results Small

A tool that reads something long should return the text and a count of what it left out, such as open comments, and give the rest only when the caller asks for it. gdocs\_read works this way. Against a version that returned everything, it cut the cost of a reading task from $0.25 to $0.07 and the time from 36 to 9 seconds, and agents still found the open comments when the prompt didn't mention them (2 of 2 runs; checked 2026-12-08, claude-sonnet-5-5).

Claude Code doesn't show the model an MCP result that is over its size limit. It saves the result to a file, and the agent spends more calls to read it. A result of 65,000 characters was over the limit (checked 2026-12-08).

## 9. What Each Kind of Work Costs

Use these numbers to price a change by the step it saves. They come from the old NedsNodes project: every Claude Code transcript on ned-box from 2026-11-08 to 2026-12-02, which is 40,953 transcripts and 512,427 calls. They are list prices, mostly for Opus 5.5: $4 per million input tokens, $20 output and $0.20 cache read; a cache write costs 1.25 times the input price for 5 minutes and 2 times for 1 hour (checked 2026-12-08).

The old project spent $1,505 a day and merged 108 PRs a day, so a merged PR cost about $14, or $16 if only the PRs written on ned-box are counted. Review and rework cost 2.7 times as much as building, so look for savings in checking before coding. Test runs, including those inside review and rework sessions, cost few tokens (3.4% of spend) but a lot of time, so price them in minutes.

### 9.1 By What the Session Was For

$/merged PR is the number to price with. Multiply it by 20 PRs a day, the volume NN plans for. Use a row only if NN still does that work the old way: NN has replaced most of row 4, and for rows 1 and 5 use NN's own review and rework costs, below the table.

| **#** | **Purpose** | **$/day** | **Share** | **$/merged PR** |
| --- | --- | --- | --- | --- |
| 1 | Review and checking | 513 | 34% | 4.75 |
| 2 | Coding and building | 261 | 17% | 2.42 |
| 3 | Docs and prose (Markdown, instructions, cold reads, naming) | 244 | 16% | 2.26 |
| 4 | Fleet plumbing and coordination | 210 | 14% | 1.95 |
| 5 | Rework after review (fix rounds, follow-ups, conflict replacements) | 191 | 13% | 1.77 |
| 6 | Experiments and benchmarks | 50 | 3% | 0.46 |
| 7 | Testing (dedicated test sessions) | 35 | 2% | 0.32 |

NN's own cost: a review by nn-review1 costs $1.99 (two passes, Opus 5.6, high effort) and an author's fix round $0.79. With about two reviews and one fix round per PR, that is about $5 a PR, or $99 a day at 20 PRs a day (checked 2026-12-22). Reviews by codex and agy aren't included. If a fix round comes to cost more than about $1, propose running fix rounds from a short brief instead of the author's full context.

Keep nn-review1 at two passes, one to find problems and one to check them, for repeat reviews too. On 7 PRs with one known bug each, reviewed 3 times each, two passes found the bug in 19 of 21 reviews and one pass in 10 of 21 (checked 2026-12-22, Opus 5.6, high effort; repeat reviews weren't tested). Scripts that price transcripts and reviews are in \~/.local/state/nn-agents/efficiency\_manager/mining/ on ned-box.

## 10. Core Optimizations

The shares and prices below come from the old project (section 9), where a call cost $0.073 on average: 40% for adding new context, 39% for re-reading context and 20% for output.

- Batch. Ask for independent tools in one turn, and fold repeated calls of one kind into one, such as a list of doc edits applied by one tool. In the old project, 15% of spend was single tool calls that repeated the kind of call before them.
- Keep contexts small and agents narrow. Start a narrow agent with just the brief it needs, and use a fork only when the inherited context is the point. A rework fork inherited a median of 152K tokens, and re-reading them over its 30 calls cost about $0.91 of the session's $1.72.
- Move mechanical steps from prompts into tools. In 41% of the old project's spend, the model was only picking the next command. Each agent turn that a tool removes saves about $0.09 in NN ([meta\_tools\_\_HLD](../../tools/meta_tools/docs/meta_tools__HLD.md), section 1). Return short, structured results: every 1K tokens a tool returns costs about $0.008 to write into the cache and $0.0002 on every later call. To price repeated failed calls, count two calls for each failure at the day's cost per call (mining/percall.py, in the folder that section 9.1 names), and leave out normal nonzero exits, such as a check that is still pending.
- Longer prompts cost little, so A/B them (section 4). Each 1K tokens of standing prompt costs about $0.008 per session start and $0.0002 per call. A prompt 5K tokens longer costs about $0.05 in a session of 12.5 calls, so it pays for itself if it prevents one $1.72 rework session in about 30.

## 11. The Critical Path from Design to Main

The critical path is the chain of steps that sets how long a change takes to land. In NN it is the review rounds between opening the PR and merging it: a PR opens a median of 2 minutes after its branch is made and merges a median of 30 minutes later. The median time from opening to merging is 7 minutes with 1 round, 18 with 2, 26 with 3, 45 with 4 and 72 with 5 or more. To land changes sooner, cut review rounds (all numbers in this section checked 2026-12-25).

- Report every problem in the first round. Of the blocking or important findings raised after a PR's first round, up to 60% were on lines that an earlier round had already covered.
- Expect more rounds on big PRs: 1.35 on average under 30 changed lines, and 3.08 at 800 or more. Whether splitting a PR saves time isn't known, because each part needs its own reviews.
- Run one finding pass in nn-review1's review, not three at once. In a replay of first reviews, with 60 chances to report a problem that had really been reported only in a later round, one finding pass reported 9 and three reported 10, and the cost of a review rose from $2.42 to $5.57.
- Review again each time a reviewer has asked for changes, even over a single finding. In 30 of 81 such cases, the next round raised another blocking or important finding.
- Don't spend effort on running nn-review1 and codex at the same time. On most commits that both review, they already do, and on the rest it would save a median of 1.8 minutes.
- Scripts that measure this: \~/.local/state/nn-agents/efficiency\_manager/critical-path-2026-12-25/ on ned-box.

## Notes

Billing: this doc takes all agents to run on flat-rate plans (known for agy, not confirmed for Claude and Codex), so the dollar figures in this doc are list-price equivalents for comparing options, not money spent. On a flat plan a model call's marginal cost is $0; what flat plans limit is usage per window, so savings matter because they buy more work within the plan's limits and keep agents from hitting rate limits.
