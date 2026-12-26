Parent: [NN\_\_AA](../../../NN__AA.md) · Exports To: src/nn/benchmark\_systems/benchmark\_systems\_\_AA.md · Owner: benchmark\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T11:21Z · #last\_fast\_review: 2026-12-26T10:22Z · #last\_full\_review: 2026-12-26T10:22Z

Related: [NN\_principles](../common/docs/NN_principles.md) · [efficiency\_\_AA](../operations/efficiency/efficiency__AA.md) · [peer\_agents\_\_HLD](../agent_systems/coordination/peer_agents/docs/peer_agents__HLD.md) · [mini\_agents\_\_HLD](../agent_systems/mini_agents/docs/mini_agents__HLD.md)

---

Scope: how NN runs experiments on its own methods, including unattended, and the list of experiments to try. Out of scope: how tokens and context are measured ([efficiency\_\_AA](../operations/efficiency/efficiency__AA.md)).

## 1. Why Experiments Should Run Unattended

The user, 2026-12-08: "I'm starting to see some strong reasons to make this have a fully autonomous mode so that we can easily experiment and A/B test various changes to various components." Today an agent has to start each experiment and see it through. In autonomous mode, which isn't built yet, NN would run queued experiments by itself and bring the human only the conclusions.

## 2. Ground Rules for Unattended Runs

1. Never touch live state: experiments run on copies (Google Doc copies made from any past revision, git worktrees, temp repos) with read-only tool modes wherever possible. No run writes to a live doc or to main; afterwards, the agent in charge reports the results as below.
2. Pre-register: every experiment's plan, scorer and seed are fixed in writing before it runs: committed to Git (as experiments/ab\_always\_on\_glossary\_naming/ was) or, if they must stay private, saved in the experiment's folder in \~/.local/state/nn-benchmark-systems on ned-box. A later change is added to the plan with its date.
3. Budget: every experiment has a cap on tokens, dollars and wall time. After each run, the agent in charge adds up what all the runs so far have used, thrown-out runs included, and starts no run that would probably pass the cap. At the cap it scores the finished runs, trashes the test copies, and reports the result as partial.
4. Report, don't act: the report goes into the HLD the experiment is about, or a subsection of section 4 here if there is none. The experiment's row in section 4 holds only its status, a one-line result and a link to the report. If a result needs the user's decision, send nn-leader the question. Adopting a result is a normal PR or doc suggestion, approved as usual.
5. The user accepted autonomous experiment mode and these ground rules on 2026-12-08: "yes to the comment sweep and experiment mode".

## 3. Running Unattended

Not built yet (`#aspirational`): a scheduler (a cron job on ned-box or the Mac) that takes the next experiment from the list in section 4, checks its budget, runs it with the A/B harness (src/nn/operations/efficiency/ab\_benchmark\_run.py) under the ranked agent choices ([peer\_agents\_\_HLD](../agent_systems/coordination/peer_agents/docs/peer_agents__HLD.md) §5), writes runs.jsonl and the report, and posts the summary. Until then nothing in the list starts by itself. Any agent may take a queued experiment: it sets the row's status to "Running (NAME, date)", which tells others that it is taken, and changes the status when the run ends or is given up. If a row seems to have been left at Running, ask the agent it names. The harness exists: run uv run python -m nn.operations.efficiency.ab\_benchmark\_run --plan PLAN.json --output runs.jsonl. The plan's format is in [efficiency\_\_contract](../operations/efficiency/docs/efficiency__contract.md), section 4. It limits only the time of each run, so the agent keeps to the caps by hand. Ground truth comes from things NN already has: past doc revisions and what the user later accepted, existing test suites, and seeded defects.

Realistic conditions: a test proves most when it runs where the change will live. The user, 2026-12-08: "typically the proof isn't in these little tiny test cases. They're in messy things with, 200,000 tokens already in the context and stuff." So test on a fork of a warm agent that already carries a large, real context (claude --resume ID --fork-session, through the tool below), not on a toy case in a fresh session. Codex can fork too (codex exec fork ID), but we have no tool that gives a Codex fork its own worktree or takes away its logins, so don't use one for a test that edits files or runs commands. A test in fresh sessions proves less; those in sections 4.1 to 4.3 were run that way. Within the ground rules of section 2 a fork may do anything, such as edit files and run commands. It isn't a jail: only the prompt keeps it from changing files outside its worktree, so the prompt must forbid that. For the same reason, don't run a fork unattended yet: the agent that starts it stays in charge and checks afterwards what it changed. Where these tests sit in a task's cost-benefit gate: [agent\_tasks\_\_HLD](../agent_systems/agent_tasks/docs/agent_tasks__HLD.md).

How to fork (Claude, owner agent\_systems\_manager): uv run --project \~/NN python -m nn.agent\_systems.agent\_session\_fork (--agent NAME \| --transcript PATH) --prompt TEXT \[--allow-docs\] \[--keep\] \[-- CLAUDE-ARGS\]. It forks NAME's newest session, or the one in --transcript PATH. The fork runs in a throwaway worktree of \~/NN at the source worktree's HEAD, not in the source agent's own worktree. Claude Code finds sessions by working folder, so the tool copies the transcript into the throwaway worktree's folder in \~/.claude/projects and runs claude -p --resume ID --fork-session in the worktree. Afterwards it removes the worktree, unless you pass --keep; the fork's transcript stays. The fork has no GitHub login, so it can't push or merge. Unless --allow-docs, it has no Google Docs login either. With --allow-docs, only the prompt keeps the fork off live docs (checked 2026-12-24). It has the full login of the Google account that our agents use (nn-gdocs --account claude), and nothing in the fork tool, nn-gdocs or our hooks limits which docs it can edit. nn-gdocs gives partial cover: on a `#suggest` doc a change to the body becomes a suggestion unless the call asks for a direct edit, and it refuses to trash a doc in the NN folder unless its title starts with "trial\_" or "\[EXP COPY\]", the call marks it as junk, or the call says the user approved. So use --allow-docs only when the test must edit docs. Give the prompt the IDs of the copies, and forbid it to change any other doc, because the fork's context may already hold the IDs of live docs. It prints the fork's session ID, result, cost and usage, plus the source's context size. Measured 2026-12-08 on ned-box: a fork of a 57K-token session cost $0.001 to $0.012 a turn, because its prefix hits the source's prompt cache, and it kept the source's identity and context.

## 4. Experiments to Try

| **Experiment** | **Compares** | **Status** |
| --- | --- | --- |
| Always-on core docs | AGENTS.md alone vs. with [NN\_glossary](../PIA/glossaries/docs/NN_glossary.md) + [naming\_\_AA](../PIA/naming__AA.md) | Done 2026-12-08 ([efficiency\_\_AA](../operations/efficiency/efficiency__AA.md) §8) |
| Agent-state restore | New agent session with vs. without its checkpoint doc | Done 2026-12-08, recall only ([agent\_session\_continuity\_\_HLD](../agent_systems/agent_memory/docs/agent_session_continuity__HLD.md) §5.1) |
| Trimmed gdocs\_read | Full vs. trimmed MCP reads | Done 2026-12-08 ([efficiency\_\_AA](../operations/efficiency/efficiency__AA.md) §8.5) |
| Live handoff | A new agent session finishing a real multi-step task from the checkpoint doc alone | Done 2026-12-08, start-up only, on nn-leader: the new session started cleanly and answered a message in about 32 s. Whether it finished a multi-step task wasn't scored |
| Meta tool vs. single calls | One tool call doing N doc edits vs. N MCP calls | Queued |
| Instruction to join read-only steps | Ordinary tool calls vs. the same with one added instruction to put known read-only steps in one shell command | Done 2026-12-26: no saving ([meta\_tool\_adoption\_\_HLD](../tools/meta_tools/docs/meta_tool_adoption__HLD.md) §9) |
| Codex as peer vs. subagent | Replay past review rounds both ways, scored by what the user accepted | Queued ([peer\_agents\_\_HLD](../agent_systems/coordination/peer_agents/docs/peer_agents__HLD.md) §4) |
| Mini-agent cold read | The big agent cold-reading vs. a mini-agent with a context pack | Dropped 2026-12-26: cold reads are now done by mini-agents ([prose\_review\_\_AA](../PIA/prose_review/prose_review__AA.md)) |
| Content bridge vs. MCP tools | Editing a doc through the bridge vs. today's tools | Done 2026-12-08 (fails promotion bar overall; see §4.1) |
| Content bridge vs. MCP tools, retest | The same, on batches of 10 or more edits | Queued, after gdocs\_bridge\_write can append headings (§4.1) |
| Advisor consult | GPT Sol alone vs. Sol asking GPT Astra, a stronger model, for advice (for Gemini's models, see the next row) | Queued |
| Escalating to a stronger model | hydrogen alone vs. hydrogen escalating to carbon on mechanical meta-tool nodes (Gemini's models, weakest first: hydrogen, carbon, neon); carbon alone vs. carbon consulting neon on review and planning (agy's refinement of the advisor consult) | Queued |
| Gemini model ladder for fast cold reads | hydrogen vs. carbon vs. neon on the same cold-read tasks: quality, cost and latency (agy's proposal) | Queued |
| Gemini prefix-cache layout | agy calls with the static prefix first vs. a dynamic header first, on neon, carbon and hydrogen: the share of input that Gemini's implicit cache serves (36–92% seen so far), and the shortest prompt that gets any cache hit (agy's proposal) | Queued |
| Rebuild from an HLD | Building nn-gdocs from its HLD several ways, scored by its tests | Queued, after [code\_to\_design\_\_AA](../code_to_design/code_to_design__AA.md)'s method works |
| Codex reviewer model: Sol 6.2 vs Astra 6.3 on the same PRs | gpt-6.2-sol at high effort (the reviewer until 2026-12-11) vs. gpt-6.3-astra at medium, high and xhigh, same prompt and PRs | Done 2026-12-11 (code-review-manager): switched to gpt-6.3-astra at high; see §4.2 |
| Long-lived coder vs. manager | A coder with its whole subsystem loaded vs. a manager writing the code, replayed on NN PRs 322 and 357 | Done 2026-12-25: no difference in quality or cost large enough for two changes to show; see §4.3 |
| Planning tool calls ahead | Asking an agent for its next steps, bare vs. with standard patterns, scored against what the old agent did | Done 2026-12-25 (meta\_tools\_manager, $9.26): failed. At 38 points in old sessions, each just before one or more tool calls, agents foresaw 32% of the later steps (right kind of call and right target); the bar set beforehand was 48%. Over half of the steps they planned never happened. Naming four common sequences of steps (the standard patterns) didn't help. All 38 points came from PR-review sessions. Plan and results, on ned-box: \~/.local/state/nn-agents/meta\_tools\_manager/plan\_ahead\_test/plan.md |

### 4.1 Pre-Registered: Content Bridge vs. MCP Tools A/B (2026-12-08)

Hypothesis: Editing a Google Doc through the Content Bridge (gdocs\_bridge\_read -\> local Markdown/actions edit -\> gdocs\_bridge\_write) achieves equal or higher edit accuracy with fewer misplaced/stacked edits, fewer turns, and lower token/context cost than editing via direct nn-gdocs MCP tools.

Arms (claude-sonnet, claude Docs account, seed=0, interleaved, 2 runs/cell = 12 runs total): Arm A (Control) uses direct nn-gdocs MCP tools (gdocs\_read, gdocs\_suggest\_\*, gdocs\_edit\_\*, gdocs\_comment, gdocs\_reply). Arm B (Treatment) uses gdocs\_bridge\_read, local Read/Edit/Write on \<slug\>.md and \<slug\>.actions.json, and gdocs\_bridge\_write --account claude.

Tasks (3 realistic multi-edit tasks): (1) multi\_edit\_suggest (`#suggest` doc with 1 pre-existing pending suggestion, 1 open comment, repeated phrase, and mid-paragraph link: 4 prose edits + 1 reply + 1 new comment without stacking); (2) batch\_terminology\_edit (`#edit` doc: 5 scattered edits across 5 paragraphs + appended paragraph, preserving mid-paragraph links and #last-edit, as the tag was spelled then); (3) protected\_span\_conflict (`#suggest` doc: 2 clean edits + 1 requested edit colliding with an existing pending suggestion that must be refused/flagged without stacking).

Metrics: deterministic post-run rubric accuracy (0.0-1.0 scored directly against the edited Google Doc copy), misplaced/stacked edit count, total & uncached tokens, USD cost, turns/tool calls, and wall-clock seconds.

Budget cap: the experiment ends at 600,000 total tokens, $3.00 or 15 minutes of wall time, whichever comes first (150s per-run timeout). Changed on 2026-12-08, after the pilot: the token cap counts uncached tokens only.

Safety invariant: touches ONLY fresh disposable Google Doc copies created per run (\[EXP COPY\] ...) and trashed immediately after scoring; zero live NN docs are modified.

Pilot (2026-12-08): 4 runs, $0.997, stopped by the budget cap. They aren't in the results, because the scorer had a bug: it took the "60" in "600" for a match. With them the experiment cost about $3.13, over the $3.00 cap; no record says whether the pilot was meant to count toward it.

Gaps in the record: the plan's misplaced or stacked edit count and total tokens weren't reported, so the results don't test that part of the hypothesis. For task 2 the plan says 5 edits and an appended paragraph, but the results say 4 edits and an appended heading, and the heading caused the Bridge's only failed check. The run script and raw records aren't on ned-box or in Git, so neither gap can be settled there.

Results (2026-12-08, 12 interleaved runs after the pilot, 6 per arm, $2.13, all \[EXP COPY\] docs trashed): Overall Arm A (direct nn-gdocs MCP) scored 1.000 (36/36 checks, 0 failed, avg 7.7 turns, 13.8s, $0.0753/run, 14,731 uncached tokens) vs. Arm B (Content Bridge) scoring 0.976 (the mean of the task scores; 35/36 checks, 1 failed, avg 7.8 turns, 46.1s, $0.2794/run, 25,406 uncached tokens). Per-task breakdown: (1) multi\_edit\_suggest (`#suggest`, 4 prose edits + reply + comment): both arms 1.000 (14/14); Bridge cut turns 70% (3.0 vs. 10.0), uncached tokens 8% (19,688 vs. 21,422), and cost 11% ($0.0944 vs. $0.1065), wall 21.0s vs. 17.8s — below the promotion bar (at least 25% lower cost with no loss of accuracy; the plan set no bar, and this one was first written down with the results) on a 5-section doc. (2) batch\_terminology\_edit (`#edit`, 4 edits + append '## 6. Verification'): MCP 1.000 (14/14, 8.0 turns, 13.3s, $0.0647) vs. Bridge 0.929 (13/14, 16.5 turns, 101.5s, $0.6526 — 10x cost!) because gdocs\_bridge\_write returns needs\_human when a diff appends a new Markdown heading, causing Sonnet to burn 15–18 turns searching for workarounds. (3) protected\_span\_conflict (`#suggest`, 2 clean + 1 overlap): both arms 1.000 (8/8); MCP cost 40% less than the Bridge ($0.0548 vs. $0.0913) and took 34% less time (10.3s vs. 15.6s), but more turns (5.0 vs. 4.0). Verdict: fails the \>= 25% promotion threshold today. Keep nn-gdocs MCP as the default; keep Content Bridge opt-in for prose-only batches with no new headings or tables (it may pay off more on larger batches, but the largest tasks here had about 6 changes, counting replies, comments and appended text), and re-test only after gdocs\_bridge\_write supports appended headings/sections cleanly.

### 4.2 Codex Reviewer Model: Sol 6.2 vs. Astra 6.3 (2026-12-11)

Setup: NN PRs 102, 106, 108, 109 and 149 at their merged heads, 3 fresh runs per PR and arm (60 runs, none failed), the real codex reviewer in its jail, the shared review prompt from NN PR 156, nothing posted to GitHub. Each distinct claim was graded once against the code. The xhigh arm was added after the other three were scored, to settle the effort, as the plan allowed.

Scripts, runs and grades are on ned-box, in \~/.local/state/nn-agents/code-review/codex-model-ab-2026-12-11 (the rerun on PR 108 is in pr108-prompt-pack-2026-12-11 beside it).

The grades: a likely failure is one that NN's ordinary use would trigger. An over-engineering flag names code that guards against an unlikely failure and could be deleted. Unlikely is every other finding: the failure needs rare conditions, or nothing would go wrong.

Counts below are findings summed over 15 runs, so one claim raised in 3 runs counts 3 times. Tokens and time are means per review. xhigh ran as a separate batch, so its wall time is only roughly comparable.

\| Arm \| Request changes / approve \| Likely failure \| Over-engineering flag \| Unlikely \| Uncached input / output tokens \| Wall time \|

\| --- \| --- \| --- \| --- \| --- \| --- \| --- \|

\| Sol 6.2 high \| 15 / 0 \| 6 \| 5 \| 20 \| 81,904 / 3,820 \| 90 s \|

\| Astra 6.3 medium \| 9 / 6 \| 4 \| 3 \| 4 \| 43,924 / 414 \| 20 s \|

\| Astra 6.3 high \| 12 / 3 \| 7 \| 5 \| 8 \| 68,179 / 1,383 \| 56 s \|

\| Astra 6.3 xhigh \| 15 / 0 \| 8 \| 7 \| 16 \| 92,248 / 3,702 \| 127 s \|

What the unlikely findings are: every arm raised the one the prompt forces on PR 106 (3 each). The rest are unlikely edge cases (Sol 10, Astra medium 1, high 2, xhigh 4) and rule or privacy findings where nothing would go wrong, such as a function name (Sol 7, medium 0, high 3, xhigh 9).

Result: Astra at high finds about as much of use (likely failures plus over-engineering flags) as Sol at high, 12 against 11, with 2 edge cases instead of 10, 64% fewer output tokens and 37% less wall time. Medium is fastest but found nothing in PR 149, where later work (NN PR 155) deleted two things the other arms had flagged. xhigh finds slightly more of use than high, but takes more than twice as long and never approved.

Verdicts: Astra at high was the only arm whose verdict changed between runs of the same PR (108 and 149). Change requests that rested only on unlikely findings: Sol 7 of 15, medium 3 of 9, high 6 of 12, xhigh 6 of 15.

Limits: five PRs and one grader. The first three arms were graded with the arm hidden, xhigh was not. Every likely failure was in PR 109, a docs export, so this says little about finding code bugs. No arm, Sol included, found PR 108's real bug (an answer taken from a compacted fork, fixed in NN PR 112) in 12 runs. On PR 108 the cause is the review prompt NN PR 156 shipped, not the model or the runbook. Rerun on PR 108 the same night, both models at high effort, 6 runs per cell, graded with the arm known: with the prompt from before PR 156, Sol and Astra each reported the bug in 12 of 12 runs, 6 with each version of the code review runbook (before and after PR 156) in their context pack. With PR 156's prompt and the old runbook, Sol reported it in 1 of 6 and Astra in none (Astra mentioned it in all 6, but only as a minor, unlikely case). With PR 156's prompt and runbook, neither did in 6. One sentence added to the prompt brought it back in 6 of 6 for each: 'When the PR fixes a failure that has happened, that failure counts as likely on every path the fix leaves open, so report any remaining path to the same wrong result.' nn-leader approved the sentence on 2026-12-11, and it is in the review prompt. One grade is borderline: Sol's PR 108 finding (3 runs) that a compacted rebuild replaces the usable session. Graded likely, it would make Sol 9 likely and 17 unlikely.

Decision: the codex reviewer was switched to gpt-6.3-astra, still at high effort, on 2026-12-11 (NN PR 157). The reason is fewer edge cases and less time, not better bug finding. On PR 106, Sol with the older prompt found a real bug (a fenced block in a PR description closes the prompt's own fence, fixed in NN PR 121) in 3 of 3 runs, and Astra in none; with PR 156's prompt neither finds it, with or without the added sentence. This is a known miss of the new prompt: no rule was added for it (nn-leader, 2026-12-11), and the question of a rule comes up again if a later review misses the same kind of bug.

### 4.3 Long-Lived Coder vs. Manager, Replayed on Past Changes (2026-12-25)

Question: does a long-lived coder that has loaded all of its subsystem's code and docs write better or cheaper code than a manager that loads what it needs? The idea is in coders\_and\_test\_managers\_\_HLD (Drive only).

Setup: NN PR 322 (the 10-minute quiet wait before a parked session closes), then NN PR 357 (four small fixes), each from its true starting commit. Three ways were compared: a long-lived coder, which loads its subsystem's code and docs at the start and does both changes in one session; a manager as today, in a new session for each change; and a fresh coder, which loads the same files as the long-lived coder but does only PR 357. The first two ran twice and the fresh coder once, to stay under the cost cap. All used Opus 5.6 at xhigh effort, in a jail without GitHub, Google Docs, later code or tests. Tasks and plan were fixed before the runs; later changes are listed at the end of the plan. Plan, checks, runs and results are on ned-box, in \~/.local/state/nn-benchmark-systems/coder\_replay\_round8\_2026-12-25. test\_systems\_manager wrote the checks from the task texts; each requested check fails on the old code and passes on the real merge. They run the changed tools on a simulated ned-box, with its own clock, tmux and Google Docs.

\| Way \| PR 322, requested checks \| PR 357, requested checks \| Cost of both changes \|

\| --- \| --- \| --- \| --- \|

\| Long-lived coder \| 10 and 11 of 11 \| 8 and 8 of 8 \| $7.26 and $6.67 \|

\| Manager as today, a new session for each change \| 10 and 11 of 11 \| 8 and 8 of 8 \| $7.31 and $7.32 \|

\| Fresh coder, PR 357 only, one run \| not run \| 8 of 8 \| $3.85 for PR 357 alone \|

Result: no difference in quality or cost large enough for this test to show. On PR 357 the coder that had already done PR 322 cost $2.24 both times, and the manager $2.83 and $2.24. The coder takes about half the steps, but each step rereads a much larger context.

Context: the coder held about 363,000 tokens after one job and 452,000 after two. Its window holds 1,000,000, and coders\_and\_test\_managers\_\_HLD (Drive only) has it start afresh at 40% of that, so it lasts about two such jobs. The files it loads at its start came to 260,000 tokens at the old commits replayed here. In the repo as it was on December 25 they came to about 309,000, which leaves room for about one such job.

Limits: two changes in one subsystem can show only a large difference, and PR 357 was too easy to tell the ways apart. Jobs came back to back; after an hour's gap, reopening the coder would add about $3. Design work, tests, messages, and the review and fix rounds, where most of a real change's cost lies, weren't replayed. Nor was the possible gain of a manager whose own context stays small. The simulation behind the checks was corrected after the first sessions had been scored, because it differed from the real ned-box in two places (where the message hook keeps its folder, and tmux's options); all scores use the corrected version. In a blind review of PR 322 by a model of another company, all versions drew the same kinds of finding.

Decision: the plan was to replay ten changes, with these two as the pilot. After the pilot, nn-leader agreed on 2026-12-25 not to replay the other eight. A replay of the review and fix rounds would come next, only if the user asks for it.

## 5. Open Questions

Open question (#open-question): where the scheduler runs (ned-box is always on), the default budget per experiment, and what a row in section 4 must hold before a scheduler can run it (such as its plan, budget, place in the order, and whether it is running or has failed).
