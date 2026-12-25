Parent: [meta\_tools\_\_AA](../meta_tools__AA.md) · Exports To: src/nn/tools/meta\_tools/docs/meta\_tools\_\_HLD.md · Owner: meta\_tools\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T09:33Z · #last\_fast\_review: 2026-12-25T07:10Z · #last\_full\_review: pending

Related: [tools\_\_list](../../tools__list.md) · [NN\_glossary](../../../PIA/glossaries/docs/NN_glossary.md) · [tool\_and\_meta\_tool\_writing\_\_AA](../../tool_and_meta_tool_writing__AA.md) · [mini\_agents\_\_HLD](../../../agent_systems/mini_agents/docs/mini_agents__HLD.md) · [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md) · [agent\_tasks\_\_HLD](../../../agent_systems/agent_tasks/docs/agent_tasks__HLD.md) · [efficiency\_\_AA](../../../operations/efficiency/efficiency__AA.md) · [meta\_tools\_\_AA](../meta_tools__AA.md)

---

Why (user, 2026-12-08): "The more focused the agent is, the smaller its context. Not only is it faster and cheaper, but it also does a better job because it seems like the extraneous factors or the interruptions is what kind of messes up judgment and makes mistakes more likely ... by moving things from prompts to stronger tools and simpler prompts or no prompts at all, it's just a improvement of everything: speed, efficiency, safety, testability, context size. It's a huge win."

Scope: what a meta-tool is, what it saves, what the one generic runner must do, which meta-tools to build, whether to adopt or build, and the pilot that measures and tunes the first one. Out of scope: how to write a tool (tool\_and\_meta\_tool\_writing\_\_AA) and how experiments run (benchmark\_systems\_\_AA). How an agent comes to use a meta-tool at the moment of need (plans, triggers, the pilot) is in the child doc [meta\_tool\_plans\_\_HLD](./meta_tool_plans__HLD.md).

## 1. What a Meta-Tool Is

A meta-tool runs a sequence of steps in one call, outside the calling agent's context, and returns one compact result: the answer, or a problem the calling agent must help with. Steps are plain code, other tools, CPC steps and mini-agents. The definition lives in [NN\_glossary](../../../PIA/glossaries/docs/NN_glossary.md) (meta-tool, meta-tool node). It replaces cpc-tool. CPC (code-prompt-code) remains as one kind of meta-tool step, described at the end of this section.

The user's design (2026-12-08): one generic meta-tool framework, plus project-specific meta-tools.

- The framework is a runner. It is fed a sequence of parts and runs them.
- Each project meta-tool is a list of steps, saved as data, that the runner runs.
- A simple chain is a pipe: each step's output feeds the next.
- A chain with branches or judgment is a small state machine.

Tools and meta-tools are peer pages. [tools\_\_list](../../tools__list.md) lists every tool, meta-tools included, with status and owner. This doc holds the meta-tool design. Each page links to the other.

Why a meta-tool saves money: every agent turn re-reads the agent's whole context. A real NN Opus tool turn re-reads 165K to 229K cached tokens and costs $0.127 to $0.158 (median and mean, NN transcripts 2026-12-03 to 12-09). A meta-tool removes the calling agent's turns between steps. Its own judgment steps run on a small model with a small context, at about $0.0005 each.

CPC steps. CPC (code-prompt-code) is one kind of meta-tool step. It blends deterministic code with one focused prompt, so natural-language rules scale like code. Code does the mechanical work: git, file I/O, counting, branching, grep and glob matches, schema checks, and calls to other tools. The model does only the judgment and returns a schema-checked $state. If a judgment takes several linear steps, put them in one prompt, not one node per step; that keeps the context small. Like Claude Code's Code Mode, CPC mixes code and model work. Unlike Code Mode, CPC steps are written in Python, tested, documented and available to every agent.

## 2. The Numbers

Three independent log-mining passes (claude, agy and codex, 2026-12-08) read the old fleet's transcripts (45,838 files, 32 days, about $1,282/day) and NN's own (61 files, 5 days, about $46/day). §4 compares the chains they found. The last row's dollars cover only claude's ten largest chains, so they come to less than the 5 to 7.5% share.

| **Basis** | **Savings from stable chains** |
| --- | --- |
| Share of spend | 5 to 7.5% |
| At NN's volume (about $46/day) | about $2 to $4/day |
| At the old fleet's volume (about $1,282/day) | about $46 to $58/day for claude's top ten chains alone (3.6 to 4.5%); 5 to 7.5% would be $64 to $96/day |

Savings scale with spend. If NN's daily spend grows, the dollar figure grows with it; the share does not.

These figures exclude two things that other tools already capture:

- Moving review subagents to cheaper models is mini-agent work ([mini\_agents\_\_HLD](../../../agent_systems/mini_agents/docs/mini_agents__HLD.md)), not meta-tool work.
- Old-fleet plumbing that NN replaced (idle sweeps, Yield polling) is gone already.

### 2.1 Evidence Against

- Exploration does not fit a chain. Open exploration was the largest pool (about $72 to $113/day on the old fleet). Its most common next step happened only 15% of the time, and 76% of its chains branch. An explore mini-agent fits it better.
- Errors change the next step. After a failed step, agents switched to a different tool 51% of the time and retried 46% of the time. They stopped only 3% of the time. sed followed a successful grep 25% of the time, but a failed one only 8%.
- Margins are thin. Each removed turn saves $0.127 to $0.158 at NN. A meta-tool whose failure forces the calling agent to redo the work by hand loses money on that run.
- Agents already chain shell commands. 84% of Bash calls were already compound commands. A meta-tool must cross tool boundaries, hide large outputs, or hold judgment or error handling to earn its keep.
- A blind calling agent re-reads anyway. If a meta-tool drops a detail, the calling agent re-reads the raw files, and the saving is lost. Every result must name what it ran and where the raw output is.
- A batch edit path has already failed once. In benchmark\_systems\_\_AA §4.1, editing through the Content Bridge cost more than plain nn-gdocs MCP calls and failed the 25% promotion bar. That test used mini-agents with small contexts, where a removed turn is cheap. A meta-tool must win where turns are expensive: in warm agents with large contexts.

## 3. What the Runner Must Do (#aspirational)

Most chains are not pure pipes. Of the candidate chains mined, 69 to 75% need a small state machine (old fleet 69%, NN 75%).

| **Feature** | **Share of NN chains** |
| --- | --- |
| Branch on a step's result | 63% |
| Pass values between steps | 18% or more |
| Loop over items | 19% |
| Parallel steps | 22% |
| Return an answer for the calling agent to judge | 8% |
| Return early on error | 8% |
| Retry after error | 2% |
| Pure pipe, none of the above | 25% |

So the one runner needs:

1. Typed steps: shell command, tool call, mini-agent.
2. Named values that later steps can read.
3. Guards that branch on a step's status or output.
4. A for-each loop and a bounded until loop.
5. Parallel steps (fan-out, then wait for all).
6. One retry policy, capped (for example 2 tries), for transient errors only. Never retry a write whose outcome is unknown, such as a send, push or edit that timed out: it may have landed. Return a problem that says so, and the calling agent checks the target first.
7. An error classifier: not found, exit code, denied, timeout, conflict, other.
8. Small judgment steps on a small model. The median judgment input is about 220 tokens, so each costs about $0.0005.
9. One return shape: ok with the answer, or problem with its kind, the failing step and its last output. Never report an empty or null value as success; a search that found nothing says so in its answer.
10. A trace of every step on disk, so the calling agent can drill in without re-running.

Meta-tools built on the runner live on disk as data, not as separate MCP tools. One runner adds one tool schema to every agent. Twenty bespoke tools would add their schemas to every turn of every agent.

## 4. Ranked Candidates

Working labels from the reports, not final names. Shares are of each corpus's spend (claude's pass, 400 to 800 output-token bounds).

| **Rank** | **Candidate** | **Steps** | **Share of NN spend** | **Share of old-fleet spend** | **Shape** |
| --- | --- | --- | --- | --- | --- |
| 1 | gdocs read-then-edit | read doc, locate anchor, edit or suggest, verify | 3 to 7% | 0.05 to 0.24% | state machine (loop) |
| 2 | locate-then-show | grep, then show each hit; judgment picks hits | 0.4% | 1.2 to 1.3% | 39% pipe |
| 3 | pr-review-head | fetch, diff, sync, test, lint; judgment triages failures | 0.2 to 0.4% | 0.06% | state machine |
| 4 | branch-read | git fetch, then show, diff or log over refs | 0.2% | 0.5 to 0.7% | state machine (loop) |
| 5 | pr-context | PR view and diff, git show; judgment summarizes | 0.2% | 0.4 to 0.6% | state machine |
| 6 | git-ship | add, commit, push, worktree | about 0 | 0.1% | state machine |
| — | agent-message | find agent, send, get reply | not seen | 0.6 to 0.8% | 60% pipe; nn-gdocs entry-post now covers much of it |
| — | wait-until | poll until a condition | about 0 | 0.6% | nn-gdocs watch already replaced it |

codex's pass found the same top families (search and excerpt, wait for notification, read and cross-check). agy's pass ranked a doc review and cold-read chain first. By agy's own reconciliation, most of that saving is model tiering, which belongs to mini-agents.

gdocs read-then-edit is NN's largest candidate by far. NN is a docs-heavy project, which the old fleet was not.

## 5. Prior Art

- [Optimizing Agentic Workflows using Meta-tools](https://arxiv.org/abs/2601.22037) (Abuzakuk et al., EPFL, 2026) uses the same name. It mines agent traces, merges frequent tool-call chains into deterministic meta-tools, and adds them to the agent's tools. It cut LLM calls by up to 11.9% and raised task success by up to 4.2 percentage points. Its meta-tools have no LLM judgment inside.
- [TraceCompiler](https://arxiv.org/abs/2608.02680) (El Yadouni and Li, 2026) compiles noisy traces into mostly deterministic workflows and marks the decisions an LLM must still make. One workflow went from 34 API calls to 11 and passed 15 of 21 leave-one-out folds. The failing fold escalated instead of acting, because its branch was never seen. It declined to compile a chain with an irreversible side effect. The authors make no net-efficiency claim, because they did not price compilation.

What NN adds: small mini-agent judgment steps inside the chain, and a fixed return shape that hands problems back to the calling agent.

## 6. Adopt or Build

Checked on the Mac on 2026-12-08 against the installed claude CLI, version 2.1.340.

Verified locally:

- claude --help lists --json-schema (structured output), --fork-session with --resume, --max-budget-usd and --output-format. mini\_agent\_start can use --json-schema to check a judgment step's answer.
- The help text names skills and workflows (under --safe-mode), and the binary contains the CLAUDE\_CODE\_EXPERIMENTAL\_CODE\_MODE setting.
- NN has skills today (the repo's .claude/skills folder). No saved workflows exist yet.

Verified from the Claude Code docs only ([Code Mode](https://code.claude.com/docs/en/code-mode), [Dynamic workflows](https://code.claude.com/docs/en/workflows)):

- Code Mode lets the agent write JavaScript that makes several tool calls in one step, and returns only what the agent needs. It needs v2.1.323 or later (we have 2.1.340). It is experimental and off by default.
- Code Mode runs only in an interactive terminal session. It does not run under claude -p or in background jobs.
- The agent writes Code Mode code anew for each task. It is not a saved, tested chain.
- A session started without Code Mode resumes without it. So a fork of an existing warm agent cannot test Code Mode.
- Code Mode changes how PreToolUse hooks fail; NN's block-and-correct hooks would need checking.
- A dynamic workflow script cannot run shell commands or touch files. Every step is a paid agent. It suits chains that are mostly judgment, not mechanical chains.

Not verified: that Code Mode starts on this account.

Result:

| **Option** | **Fits** | **Cost to NN** |
| --- | --- | --- |
| Code Mode | One-off batching inside an interactive named agent | No code; experimental; hooks and resume limits |
| Dynamic workflows | Chains that are mostly judgment | Every step is a paid agent |
| Skills | Instructions plus scripts | The agent still steps through turn by turn |
| Own runner plus meta-tools | Repeated, mostly mechanical chains with small judgment | The lines of the runner and its meta-tools to maintain |

Adopt Code Mode where it works, and build only what it cannot do: saved, tested meta-tools that headless and mini-agent callers can run. The pilot (§7) compares change-list-apply with Code Mode.

## 7. The gdocs Meta-Tool: change-list-apply

The first meta-tool is the gdocs change-list applier, built in nn-gdocs as the change-list-apply CLI subcommand and the gdocs\_change\_list\_apply MCP tool (nn-gdocs PR 30). It is NN's largest candidate. It is plain code on top of nn-gdocs, not on a general runner, and it has no mini-agent step yet. Build the runner only when a second meta-tool needs one. The user, 2026-12-08: "agents would produce together a change list ... edit decision list or just change list, and it would have a list of comments and where they go, suggestions and where they go, edits and where they go ... and then the tool would just insert the changes in bulk, and then you'd probably have to check it".

Its A/B is the queued "Meta tool vs. single calls" row in benchmark\_systems\_\_AA §4.

The change list is a JSON list. Each change is one of: {"op": "replace", "find": T, "text": NEW, "occurrence": N} (NEW "" deletes; occurrence is optional); {"op": "insert\_after", "find": T, "text": NEW, "occurrence": N}; {"op": "append", "text": NEW}; {"op": "comment", "find": T, "text": COMMENT, "occurrence": N}; {"op": "reply", "comment\_id" or "suggestion\_id": ID, "text": REPLY, "resolve": true}; {"op": "table\_row\_insert", "find": TEXT\_IN\_A\_ROW, "cells": \[CELL, ...\], "occurrence": N} (a new row below that row); {"op": "table\_cell\_set", "row\_key": FIRST\_CELL, "column": HEADER, "text": NEW, "expect": OLD} (one cell, by row and column; with expect, it writes only if the cell still holds OLD). A change may name its own "doc" (ID or URL); one that doesn't uses the call's doc, and if the call names none, the whole list is an error. Changes are grouped into one write per doc, or two when a #suggest doc gets both suggestions and direct header edits. For each doc, in one call:

1. It runs as the CLI's --account or the MCP server's account, like every nn-gdocs call.
2. It reads the doc once, with its revision, and takes the write mode from the header block before the first horizontal rule: Suggested Edits if it carries #suggest, else direct edits. The header lines count too: a Parent:, Index: or Owner: line near the top and the field lines directly below it, if any of them carries a #tag. #suggest on any of them wins over #edit. tools\_\_contract, section 3, has the exact rules. If the call names a later tab whose header has no #suggest, the first tab's header decides, even if the later tab says #edit. With no #suggest in the header, the default #edit applies and the edits are direct. Pending suggestions are ignored when looking for the tag. On a #suggest doc, a change wholly inside one header line is still a direct edit, unless it touches the #edit or #suggest tag.
3. It locates every change against that one read. It refuses and lists each change it can't place safely, rather than guessing: an anchor that is missing; one that occurs several times when no occurrence is given (it shows up to 3 matches); one that touches a pending suggestion; or one that overlaps another change in the batch. Add a mini-agent to pick among matches only if the A/B shows ambiguity refusals are common.
4. It sends every other change in one documents.batchUpdate pinned to the read's revision, highest index first. Comments and replies go in the same batch. In edit mode the #last\_edit stamp goes in too. If another writer got in first, it re-reads and re-plans once; if that write conflicts too, nothing from that write lands and it reports a conflict. If Google gives no clear answer (a timeout or server error), it doesn't retry: it reports an error saying the write may have landed, and the caller reads the doc before sending anything again.
5. It re-reads the doc and compares it with the text the plan predicts. Each confirmed text change comes back with its edited paragraph, so the calling agent needs no read to check it. If the re-read fails or doesn't match at a change, that change is marked unverified: the write went through, so read the doc there before retrying. Comments and replies are not re-checked.
6. It returns output\_state applied, partly\_applied, refused, conflict, not\_found or error, with each change's status and reason. A list that spans docs returns one result per doc, and one doc's failure doesn't stop the others; there, changed is null where a write may or may not have landed. A write with an unverified change is partly\_applied. When a doc's whole write fails, its result has reasons in place of the per-change list: if the doc is missing or the write conflicts twice, nothing was written; if Google gives no clear answer, read the doc before resending. A missing doc gives output\_state not\_found in a one-doc call, but error in a list that spans docs. In a one-doc MCP call, an error arrives as a tool error. Exit code 0 means all applied, 2 means an error (in a list that spans docs, an error in any doc), and 1 means anything else, such as a refused or unverified change, a conflict, or not\_found. Resend only the changes that did not land.

Arms, all on disposable copies of real docs:

- A: today's nn-gdocs MCP calls (control).
- B: change-list-apply (MCP gdocs\_change\_list\_apply).
- C: Code Mode, if it starts on this account.

Realistic conditions (benchmark\_systems\_\_AA §3): run arms A and B on forks of a warm agent that already carries a large, real context. Arm C cannot fork a warm session, so it starts fresh with the same context loaded.

Measure, with the A/B harness (src/nn/operations/efficiency/ab\_benchmark\_run.py): cost in dollars, wall time, failures (rubric accuracy, misplaced or stacked edits, problems returned), calling-agent turns and cache-read tokens. Reuse the three tasks from benchmark\_systems\_\_AA §4.1. Cap the run at about $10 and 30 minutes.

Promotion bar: at least 25% lower cost than arm A with no loss of accuracy (the same bar as §4.1), and a measured cost-benefit ratio of at least 3.

When a live tool misses the bar: the bar decides whether to build or promote something. Withdrawing a tool that is already in daily use takes a stronger reason. This holds for every live tool, change-list-apply included:

- It costs no more than what it replaced (here, single calls) and is as accurate: keep it. An A/B can miss a benefit: change-list-apply pins each write to one known version of the doc, which protects the user's edits.
- It costs more or is less accurate: fix the cause and rerun the A/B once. If it still loses, tell tools\_manager and nn-leader, who decide whether to withdraw it or limit it to the cases where it wins (here, large change lists). Don't keep rerunning it.
- It ever damages a doc or other work: don't wait for an A/B. Tell tools\_manager straight away.

Run the A/B on a version that has the known fixes (for change-list-apply, PR 334 and tools\_manager's next fix after it), so that it doesn't measure faults already fixed.

### 7.1 Pilot Cost-Benefit

In the agent\_tasks\_\_HLD format, averaged over the project's 1,000 days, at projected volume (user, 2026-12-08: "we've got thousands of PRs coming up in the next 1,000 days. Probably maybe even 20,000 PRs. And so many edits. It seems like we're constantly hammering GDocs, so we really want to make that efficient."). agy projects $650 to $800/day of NN spend, about 14 to 17 times today's $46/day.

Benefit: about $12 to $34/day (60% capture of a $20 to $56/day ceiling: 3 to 7% of projected spend) · Cost: about $2.5 to $11/day (about 150 lines of code and tests at about $0.005 per line per day, about $0.75/day; plus redo after failures, about 210 to 260 uses/day at about $0.4 per manual redo, which is $1.7 to $10/day at a 2 to 10% failure rate; plus mini-agent calls and the A/B run at under $0.05/day) · Ratio: about 5 to 12 at 2% failures, 2.3 to 5.6 at 5%, 1.3 to 3 at 10%.

So build it (nn-leader, 2026-12-08, on the user's ruling). The dollar figures leave out two benefits that also count: the calling agent's context grows less, because a batch returns one compact result in place of N reads and N write results, and fewer hand-made steps mean fewer chances for a misplaced or stacked edit. Measured on the Mac's NN transcripts (75 files, 2,948 tool turns): 60% of tool calls and 57% of turns touch Docs, and collapsing each Docs-only run into one call would save 1,121 turns (38%), at about 250K cached tokens per Docs turn. The old NedsNodes fleet (2026-11-08 to 12-02, $1,343/day of tool-turn spend) is the volume check. There, turns made only of Read, Edit and Write calls on .md files cost about $147/day. Collapsing each run of them into one call would have saved 10,901 turns, about $37/day or 2.7% of tool-turn spend. The commonest run was read then write. About half of those writes went to review answer files rather than docs. The user's ×2 to 3 for Google Docs puts this at 5 to 7% of spend, inside the 3 to 7% band above. Line upkeep stays fixed as volume grows, but redo after failures grows with it, so the failure rate decides the ratio. Two design rules follow:

- Keep failures that force a manual redo under about 5%, and nearer 2%: at 5% the ratio is 2.3 to 5.6, which can still miss the bar of 3.
- Make each failure cheap to redo: apply the changes that can land, and return each one that can't, with its kind and the text found near its anchor, so the calling agent fixes it in one turn without re-reading the doc.

The A/B (about $10 once, about $0.01/day) no longer decides whether to build. It measures the share of the saving the tool captures and its failure rate, and tunes the tool. If arm C (Code Mode) matches arm B, use Code Mode for interactive agents and keep change-list-apply for headless and mini-agent callers. Refusals happen before anything is written, so a refused change costs the calling agent one more turn, not a manual redo.

## 8. What Exists Today

- #live: nn-gdocs and its MCP tools; mini\_agent\_start (src/nn/agent\_systems/mini\_agents/mini\_agent\_start); the A/B harness (src/nn/operations/efficiency/); pull\_request\_merge (plain code, no model).
- #live on main: bare\_citation\_rewrite, a meta-tool node (src/nn/PIA/prose\_info/bare\_citation\_rewrite/).
- #live: change-list-apply and gdocs\_change\_list\_apply (nn-gdocs PR 30, merged 2026-12-08). #aspirational: the generic runner, the meta-tools built on it, and the A/B.
