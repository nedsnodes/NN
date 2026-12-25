Parent: [NN\_\_AA](../../../NN__AA.md) · Exports To: src/nn/benchmark\_systems/benchmark\_systems\_\_AA.md · Owner: benchmark\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T06:46Z · #last\_fast\_review: 2026-12-25T06:46Z · #last\_full\_review: pending

Related: [NN\_principles](../common/docs/NN_principles.md) · [efficiency\_\_AA](../operations/efficiency/efficiency__AA.md) · [peer\_agents\_\_HLD](../agent_systems/coordination/peer_agents/docs/peer_agents__HLD.md) · [mini\_agents\_\_HLD](../agent_systems/mini_agents/docs/mini_agents__HLD.md)

---

Scope: how NN runs experiments on its own methods, including unattended, and the list of experiments to try. Out of scope: how tokens and context are measured (efficiency\_\_AA).

## 1. Why an Autonomous Mode

The user, 2026-12-08: "I'm starting to see some strong reasons to make this have a fully autonomous mode so that we can easily experiment and A/B test various changes to various components." Today an agent runs each experiment in its own session. In autonomous mode, which isn't built yet, NN would run queued experiments by itself and bring the human only the conclusions.

## 2. Ground Rules for Unattended Runs

1. Never touch live state: experiments run on copies (Google Doc copies made from any past revision, git worktrees, temp repos) with read-only tool modes wherever possible. No run writes to a live doc or to main; afterwards, the agent in charge reports the results as below.
2. Pre-register: every experiment's plan, scorer and seed are committed before it runs (as experiments/ab\_always\_on\_glossary\_naming/ was).
3. Budget: every experiment has a cap on tokens, dollars and wall time, and stops cleanly when it hits one.
4. Report, don't act: results go into the HLD the experiment is about, or a subsection of section 4 here if there is none, plus a one-line entry in user\_tasks\_\_list. Adopting a result is a normal PR or doc suggestion, approved as usual.
5. The user accepted autonomous experiment mode and these ground rules on 2026-12-08: "yes to the comment sweep and experiment mode".

## 3. Running Unattended

Not built yet (#aspirational): a scheduler (a cron job on ned-box or the Mac) that takes the next experiment from the list in section 4, checks its budget, runs it with the A/B harness (src/nn/operations/efficiency/ab\_benchmark\_run.py) under the ranked agent choices (peer\_agents\_\_HLD §5), writes runs.jsonl and the report, and posts the summary. Until then nothing in the list starts by itself: an agent picks an experiment, runs it and updates its row. The harness exists, but it only limits the time of each run; the agent keeps to the token and dollar caps. Ground truth comes from things NN already has: past doc revisions and what the user later accepted, existing test suites, and seeded defects.

Realistic conditions: a test proves something only if it runs where the change will live. The user, 2026-12-08: "typically the proof isn't in these little tiny test cases. They're in messy things with, 200,000 tokens already in the context and stuff." So test on a fork of a warm agent that already carries a large, real context (claude --resume ID --fork-session, or codex exec fork ID), not on a toy case in a fresh session; the fork is a sandbox, so it may do anything that stays off main and out of the master Google Docs. Where these tests sit in a task's cost-benefit gate: [agent\_tasks\_\_HLD](../agent_systems/agent_tasks/docs/agent_tasks__HLD.md).

How to fork (Claude, owner agent-ops-manager): uv run --project \~/NN python -m nn.agent\_systems.agent\_session\_fork --agent NAME --prompt TEXT \[--allow-docs\] \[-- CLAUDE-ARGS\]. It forks NAME's newest session, or the one in --transcript PATH. The fork runs in a throwaway worktree of \~/NN at the source worktree's HEAD, so the source agent's worktree is never touched. Claude Code finds sessions by working folder, so the tool copies the transcript into that folder's \~/.claude/projects dir and runs claude -p --resume ID --fork-session there. The fork has no GitHub login, so it can't push or merge. Unless --allow-docs, it has no Google Docs login either. With --allow-docs, only the prompt keeps the fork off live docs (checked 2026-12-24). It has the claude account's full login, and nothing in the fork tool, nn-gdocs or our hooks limits which docs it can edit. nn-gdocs gives partial cover: on a #suggest doc a change to the body becomes a suggestion unless the call asks for a direct edit, and it refuses to trash a doc in the NN folder that isn't titled as a test copy, unless the call says the user approved. So use --allow-docs only when the test must edit docs, and give the prompt the IDs of the copies and no others. It prints the fork's session ID, result, cost and usage, plus the source's context size. Measured 2026-12-08 on ned-box: a fork of a 57K-token session cost $0.001 to $0.012 a turn, because its prefix hits the source's prompt cache, and it kept the source's identity and context.

## 4. Experiments to Try

| **Experiment** | **Compares** | **Status** |
| --- | --- | --- |
| Always-on core docs | AGENTS.md alone vs. with NN\_glossary + naming\_\_AA | Done 2026-12-08 (efficiency\_\_AA §8) |
| Agent-state restore | New agent session with vs. without its checkpoint doc | Done 2026-12-08, recall only (project\_and\_agent\_state\_\_HLD §5.1) |
| Trimmed gdocs\_read | Full vs. trimmed MCP reads | Done 2026-12-08 (efficiency\_\_AA §8.5) |
| Live handoff | A new agent session finishing a real multi-step task from the checkpoint doc alone | Done 2026-12-08, on nn-leader: the new session started cleanly and answered a message in about 32 s |
| Meta tool vs. single calls | One tool call doing N doc edits vs. N MCP calls | Queued |
| Codex as peer vs. subagent | Replay past review rounds both ways, scored by what the user accepted | Queued (peer\_agents\_\_HLD §4) |
| Mini-agent cold read | The big agent cold-reading vs. a mini-agent with a context pack | Queued |
| Content bridge vs. MCP tools | Editing a doc through the bridge vs. today's tools | Done 2026-12-08 (fails promotion bar overall; see §4.1) |
| Advisor consult | Sol alone vs. Sol consulting Astra (and Gemini neon vs. carbon) | Queued |
| Escalating tier | hydrogen alone vs. hydrogen escalating to carbon on mechanical meta-tool nodes; carbon alone vs. carbon consulting neon on review and planning (agy's refinement of the advisor consult) | Queued |
| Gemini model ladder for fast cold reads | hydrogen vs. carbon vs. neon on the same cold-read tasks: quality, cost and latency (agy's proposal) | Queued |
| Gemini prefix-cache layout | agy calls with the static prefix first vs. a dynamic header first, measuring Gemini's implicit cache hits (36–92% seen so far) and their threshold on neon, carbon and hydrogen (agy's proposal) | Queued |
| Rebuild from an HLD | Building nn-gdocs from its HLD several ways, scored by its tests | Queued, after code\_to\_design\_\_AA's method works |
| Codex reviewer model: Sol 6.2 vs Astra 6.3 on the same PRs | gpt-6.2-sol at high effort (the reviewer pinned on 2026-12-11) vs. gpt-6.3-astra at medium, high and xhigh, same prompt and PRs | Done 2026-12-11 (code-review-manager): switched to gpt-6.3-astra at high; see §4.2 |

### 4.1 Pre-Registered: Content Bridge vs. MCP Tools A/B (2026-12-08)

Hypothesis: Editing a Google Doc through the Content Bridge (gdocs\_bridge\_read -\> local Markdown/actions edit -\> gdocs\_bridge\_write) achieves equal or higher edit accuracy with fewer misplaced/stacked edits, fewer turns, and lower token/context cost than editing via direct nn-gdocs MCP tools.

Arms (claude-sonnet, claude Docs account, seed=0, interleaved, 2 runs/cell = 12 runs total): Arm A (Control) uses direct nn-gdocs MCP tools (gdocs\_read, gdocs\_suggest\_\*, gdocs\_edit\_\*, gdocs\_comment, gdocs\_reply). Arm B (Treatment) uses gdocs\_bridge\_read, local Read/Edit/Write on \<slug\>.md and \<slug\>.actions.json, and gdocs\_bridge\_write --account claude.

Tasks (3 realistic multi-edit tasks): (1) multi\_edit\_suggest (#suggest doc with 1 pre-existing pending suggestion, 1 open comment, repeated phrase, and mid-paragraph link: 4 prose edits + 1 reply + 1 new comment without stacking); (2) batch\_terminology\_edit (#edit doc: 5 scattered edits across 5 paragraphs + appended paragraph, preserving mid-paragraph links and #last-edit); (3) protected\_span\_conflict (#suggest doc: 2 clean edits + 1 requested edit colliding with an existing pending suggestion that must be refused/flagged without stacking).

Metrics: deterministic post-run rubric accuracy (0.0-1.0 scored directly against the live Google Doc copy), misplaced/stacked edit count, total & uncached tokens, USD cost, turns/tool calls, and wall-clock seconds.

Budget cap: the experiment ends at 600,000 total tokens, $3.00 or 15 minutes of wall time, whichever comes first (150s per-run timeout).

Safety invariant: touches ONLY fresh disposable Google Doc copies created per run (\[EXP COPY\] ...) and trashed immediately after scoring; zero live NN docs are modified.

Results (2026-12-08, 12 clean interleaved runs, 6 per arm, $2.13 total clean-run spend, all \[EXP COPY\] docs trashed): Overall Arm A (direct nn-gdocs MCP) scored 1.000 (36/36 checks, 0 failed, avg 7.7 turns, 13.8s, $0.0753/run, 14,731 uncached tokens) vs. Arm B (Content Bridge) scoring 0.976 (the mean of the task scores; 35/36 checks, 1 failed, avg 7.8 turns, 46.1s, $0.2794/run, 25,406 uncached tokens). Per-task breakdown: (1) multi\_edit\_suggest (#suggest, 4 prose edits + reply + comment): both arms 1.000 (14/14); Bridge cut turns 70% (3.0 vs. 10.0), uncached tokens 8% (19,688 vs. 21,422), and cost 11% ($0.0944 vs. $0.1065), wall 21.0s vs. 17.8s — below the promotion bar (at least 25% lower cost with no loss of accuracy) on a 5-section doc. (2) batch\_terminology\_edit (#edit, 4 edits + append '## 6. Verification'): MCP 1.000 (14/14, 8.0 turns, 13.3s, $0.0647) vs. Bridge 0.929 (13/14, 16.5 turns, 101.5s, $0.6526 — 10x cost!) because gdocs\_bridge\_write returns needs\_human when a diff appends a new Markdown heading, causing Sonnet to burn 15–18 turns searching for workarounds. (3) protected\_span\_conflict (#suggest, 2 clean + 1 overlap): both arms 1.000 (8/8); MCP was 40% cheaper ($0.0548 vs. $0.0913) and 34% faster (10.3s vs. 15.6s; 5.0 vs. 4.0 turns). Verdict: fails the \>= 25% promotion threshold today. Keep nn-gdocs MCP as the default; keep Content Bridge opt-in for prose-only batches with no new headings or tables (it may pay off more on larger batches, but none of 6 or more edits was tested), and re-test only after gdocs\_bridge\_write supports appended headings/sections cleanly.

\### 4.2 Codex Reviewer Model: Sol 6.2 vs. Astra 6.3 (2026-12-11)

Setup: NN PRs 102, 106, 108, 109 and 149 at their merged heads, 3 fresh runs per PR and arm (60 runs, none failed), the real codex reviewer in its jail, the shared review prompt from NN PR 156, nothing posted to GitHub. Each distinct claim was graded once against the code. The xhigh arm was added after the other three were scored, to settle the effort, as the plan allowed.

Counts below are findings summed over 15 runs, so one claim raised in 3 runs counts 3 times. Tokens and time are means per review.

\| Arm \| Request changes / approve \| Likely failure \| Over-engineering flag \| Unlikely \| Uncached input / output tokens \| Wall time \|

\| --- \| --- \| --- \| --- \| --- \| --- \| --- \|

\| Sol 6.2 high \| 15 / 0 \| 6 \| 5 \| 20 \| 81,904 / 3,820 \| 90 s \|

\| Astra 6.3 medium \| 9 / 6 \| 4 \| 3 \| 4 \| 43,924 / 414 \| 20 s \|

\| Astra 6.3 high \| 12 / 3 \| 7 \| 5 \| 8 \| 68,179 / 1,383 \| 56 s \|

\| Astra 6.3 xhigh \| 15 / 0 \| 8 \| 7 \| 16 \| 92,248 / 3,702 \| 127 s \|

What the unlikely findings are: every arm raised the one the prompt forces on PR 106 (3 each). The rest are unlikely edge cases (Sol 10, Astra medium 1, high 2, xhigh 4) and rule or privacy findings where nothing would go wrong, such as a function name (Sol 7, medium 0, high 3, xhigh 9).

Result: Astra at high finds about as much of use as Sol at high, with 2 edge cases instead of 10, 64% fewer output tokens and 37% less wall time. Medium is fastest but found nothing in PR 149, where later work (NN PR 155) deleted two things the other arms had flagged. xhigh finds slightly more of use than high, but takes more than twice as long and never approved.

Verdicts: Astra at high was the only arm whose verdict changed between runs of the same PR (108 and 149). Change requests that rested only on unlikely findings: Sol 7 of 15, medium 3 of 9, high 6 of 12, xhigh 6 of 15.

Limits: five PRs and one grader. The first three arms were graded with the arm hidden, xhigh was not. Every likely failure was in PR 109, a docs export, so this says little about finding code bugs. No arm, Sol included, found PR 108's real bug (an answer taken from a compacted fork, fixed in NN PR 112) in 12 runs. The cause is the review prompt NN PR 156 shipped, not the model. Rerun on PR 108 the same night, 6 runs per cell: with the prompt from before PR 156, Sol and Astra each reported the bug in 12 of 12 runs, whichever version of the runbook was in their context pack. With PR 156's prompt and runbook, neither did in 6. One sentence added to the prompt brought it back in 6 of 6 for each: 'When the PR fixes a failure that has happened, that failure counts as likely on every path the fix leaves open, so report any remaining path to the same wrong result.' nn-leader approved the sentence on 2026-12-11, and it is in the review prompt. xhigh ran as a separate batch, so its wall time is only roughly comparable. One grade is borderline: Sol's PR 108 finding (3 runs) that a compacted rebuild replaces the usable session. Graded likely, it would make Sol 9 likely and 17 unlikely.

Decision: the codex reviewer was switched to gpt-6.3-astra, still at high effort, on 2026-12-11 (NN PR 157). The reason is fewer edge cases and less time, not better bug finding. On PR 106, Sol with the older prompt found a real bug (a fenced block in a PR description closes the prompt's own fence, fixed in NN PR 121) in 3 of 3 runs, and Astra in none; with PR 156's prompt neither finds it, with or without the added sentence. This is a known miss of the new prompt: no rule was added for it (nn-leader, 2026-12-11), and it is raised again if a later review misses the same kind of bug.

## 5. Open Questions

Open question (#open-question): where the scheduler runs (ned-box is always on), and the default budget per experiment.
