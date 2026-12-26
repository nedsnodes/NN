Parent: [meta\_tools\_\_AA](../meta_tools__AA.md) · Exports To: src/nn/tools/meta\_tools/docs/meta\_tools\_\_HLD.md · Owner: meta\_tools\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T10:31Z · #last\_fast\_review: 2026-12-26T10:31Z · #last\_full\_review: 2026-12-26T04:39Z

Related: [tools\_\_list](../../tools__list.md) · [NN\_glossary](../../../PIA/glossaries/docs/NN_glossary.md) · [tool\_and\_meta\_tool\_writing\_\_AA](../../tool_and_meta_tool_writing__AA.md) · [mini\_agents\_\_HLD](../../../agent_systems/mini_agents/docs/mini_agents__HLD.md) · [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md) · [agent\_tasks\_\_HLD](../../../agent_systems/agent_tasks/docs/agent_tasks__HLD.md) · [efficiency\_\_AA](../../../operations/efficiency/efficiency__AA.md) · [meta\_tools\_\_AA](../meta_tools__AA.md)

---

Why (user, 2026-12-08): "The more focused the agent is, the smaller its context. Not only is it faster and cheaper, but it also does a better job because it seems like the extraneous factors or the interruptions is what kind of messes up judgment and makes mistakes more likely ... by moving things from prompts to stronger tools and simpler prompts or no prompts at all, it's just a improvement of everything: speed, efficiency, safety, testability, context size. It's a huge win."

Scope: what a meta-tool is, what it saves, what the one generic runner must do, which meta-tools to build, whether to adopt or build, and the A/B of the first one, change-list-apply (§7). Out of scope: how to write a tool ([tool\_and\_meta\_tool\_writing\_\_AA](../../tool_and_meta_tool_writing__AA.md)) and how experiments run ([benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md)). How an agent comes to use a meta-tool at the moment of need (plans and triggers) is in the child doc [meta\_tool\_adoption\_\_HLD](./meta_tool_adoption__HLD.md).

## 1. What a Meta-Tool Is

A meta-tool runs a sequence of steps in one call, outside the calling agent's context, and returns one compact result: the answer, or a problem the calling agent must help with. There are two kinds. A meta\_tool needs no AI step: its steps are plain code and other tools. A smart\_meta\_tool also has at least one step that asks a model for a judgment: a CPC step or a mini-agent. In this doc, "meta-tool" means either kind. The definitions are in [NN\_glossary](../../../PIA/glossaries/docs/NN_glossary.md) (meta\_tool, smart\_meta\_tool, meta\_tool\_node). A CPC (code-prompt-code) is a different thing, with its own subtype, \_\_CPC: it replaces instructions that an agent would follow, where a meta-tool replaces tool calls that an agent would make. The end of this section describes it.

The user's design (2026-12-08): one generic meta-tool framework, plus project-specific meta-tools.

- The framework is a runner. It is fed a sequence of parts and runs them.
- Each project meta-tool is a list of steps, saved as data, that the runner runs.
- The runner and its saved lists are `#aspirational`. Every meta-tool NN has today is its own Python program ([tools\_\_list](../../tools__list.md) names them), and it counts as a meta-tool because it fits the definition above. §3 binds only the runner and the meta-tools built on it; [tool\_and\_meta\_tool\_writing\_\_AA](../../tool_and_meta_tool_writing__AA.md) binds them all.
- A simple chain is a pipe: each step's output feeds the next.
- A chain with branches or judgment is a small state machine.

[tools\_\_list](../../tools__list.md) lists every tool, meta-tools included, with status and owner. This doc holds the meta-tool design.

Why a meta-tool saves money: every agent turn re-reads the agent's whole context. A real NN Opus tool turn re-reads about 189K tokens and costs $0.09. Removing it saves that much, or $0.07 if the agent has to write the same commands or text anyway, in its call to the meta-tool (efficiency\_manager, ned-box, 2026-12-22 to 12-26). What the turn leaves in the context costs about $0.02 more, because later turns re-read it. A meta-tool removes the calling agent's turns between steps. Its own judgment steps run on a small model with a small context, at about $0.0005 each.

CPC and CPC steps. A CPC is a prompt or skill turned into code plus focused prompts, and it is tested against the instructions it replaces, on the same cases. A smart meta-tool can use the same pattern for one step, called a CPC step: deterministic code around one focused prompt, so natural-language rules scale like code. Code does the mechanical work: git, file I/O, counting, branching, grep and glob matches, schema checks, and calls to other tools. The model does only the judgment and returns a schema-checked $state. If a judgment takes several linear steps, put them in one prompt, not one node per step; that keeps the context small. Like Claude Code's Code Mode, `CPC` mixes code and model work. Unlike Code Mode, `CPC` steps are written in Python, tested, documented and available to every agent.

## 2. The Numbers

Three independent log-mining passes (claude, agy and codex, 2026-12-08) read the old fleet's transcripts (45,838 files, 32 days, about $1,282/day) and NN's own (61 files, 5 days, about $46/day). In the table below, the last row's dollars cover only claude's ten largest chains, so they come to less than the 5 to 7.5% share. Other old-fleet figures on NN's pages cover other periods and costs: $1,343/day in §7.1 is tool turns only, 2026-11-08 to 12-02, and $1,505/day in [efficiency\_\_AA](../../../operations/efficiency/efficiency__AA.md) §9 is all spend over those 25 active days.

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
- Margins are thin. Each removed turn saves about $0.09 at NN (§1). A meta-tool whose failure forces the calling agent to redo the work by hand loses money on that run.
- Agents already chain shell commands. 84% of Bash calls were already compound commands. A meta-tool must cross tool boundaries, hide large outputs, or hold judgment or error handling to earn its keep.
- A blind calling agent re-reads anyway. If a meta-tool drops a detail, the calling agent re-reads the raw files, and the saving is lost. Every result must name what it ran and where the raw output is.
- A batch edit path has already failed once. In [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md) §4.1, editing through the Content Bridge cost more than plain nn-gdocs MCP calls and failed the 25% promotion bar. That test used mini-agents with small contexts, where a removed turn is cheap. A meta-tool must win where turns are expensive: in warm agents with large contexts.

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
| Straight sequence, none of the above | 25% |

So the one runner needs:

1. Typed steps: shell command, tool call, mini-agent. Plain code runs as a shell command. A `CPC` step becomes a mini-agent step with command steps around it. Every step has a time limit.
2. Named values that later steps can read.
3. Guards that branch on a step's status or output.
4. A for-each loop and a bounded until loop. An until loop that reaches its limit returns a problem.
5. Parallel steps (fan-out, then wait for all). If one fails or times out, the others finish, and then the run returns the problem with their outputs.
6. One retry policy, capped (for example 2 tries), for transient errors only: a timeout on a read, or a conflict that a fresh read can clear. Never retry a write whose outcome is unknown, such as a send, push or edit that timed out: it may have landed. Return a problem that says so, and the calling agent checks the target first.
7. An error classifier: not found, exit code, denied, timeout, conflict, guard (a guard stopped the run), other.
8. Small judgment steps on a small model. The median judgment input is about 220 tokens, so each costs about $0.0005.
9. One return shape: ok with the answer, or problem with its kind, the failing step, its last output, the trace's path and the writes already made, so that the calling agent doesn't repeat them. Never report an empty or null value as success; a search that found nothing says so in its answer. This is the runner's own shape. change-list-apply reports its result words in output\_state (§7), and a mini-agent or `CPC` step reports an `NN_state` ([NN\_glossary](../../../PIA/glossaries/docs/NN_glossary.md)); building the runner includes mapping these onto each other.
10. A trace of every step on disk, so the calling agent can drill in without re-running.

Meta-tools built on the runner live on disk as data, not as separate MCP tools. One runner adds one tool schema to every agent. Twenty bespoke tools would add their schemas to every turn of every agent.

## 4. Ranked Candidates

This is the sweep of 2026-12-26. It read NN's Claude sessions on ned-box from 2026-12-21 to 12-26 ($349 a day at list price) and the job records behind agent\_jobs\_\_list (Drive only) ($141 a day, 2026-12-09 to 12-25). The shares of ranks 1 to 4 and 6 are of the $141, the others of the $349. It replaces the ranking of 2026-12-08, whose top candidate, Google Docs read-then-edit, became change-list-apply (§7). The names are working labels. The ranking is provisional until the user has corrected agent\_jobs\_\_list (Drive only).

What the sweep found:

- Few purely mechanical chains are left. Turns that follow another tool turn with little new thinking (400 output tokens or fewer) cost $19 a day, about 5% of all spend, spread over many kinds of step. Agents already join most mechanical steps in one shell command.
- Most of the gain comes from code doing the mechanical steps. Suppose that every job that comes out cheaper that way is handed over, and no other. If a mini-agent on Opus did every step of those jobs, it would save at most 10% of NN's cost: a small context (40K tokens in place of 189K) makes the same turn about a third cheaper. If code did the mechanical steps and the mini-agent only the judgment, that would be at most 29%, or 40% with Sonnet, which costs half as much.
- Only long jobs gain. Each hand-over costs about $0.33: a turn to call the mini-agent, a turn to take in its result, and its brief. Jobs of 1 to 4 turns hold 44% of the cost but give only about a tenth of the saving.

So the best candidates are long jobs with many mechanical steps, built as a `smart_meta_tool`. This counts dollars only: whether a mini-agent with a small, focused context makes fewer mistakes isn't measured.

In the table, each saving is a ceiling, and the real one will be lower. It assumes that every run succeeds, that Sonnet needs no more turns than Opus, and that a mechanical step costs as much as a judgment one. The ratio is benefit divided by cost, as in §7.1, and a candidate should reach 3 before it is built. Ranks 1 and 2 get a ratio only from a trial, because nobody knows yet how much of the ceiling a real tool would save.

| **Rank** | **Candidate** | **Kind, and what it would extend** | **Most it could save, as a share of NN's cost** | **Verdict** |
| --- | --- | --- | --- | --- |
| 1 | get\_pull\_request\_approved: judge a review's findings and fix the real ones | smart\_meta\_tool; it would call the review tools NN has | 5% on Opus, 7% on Sonnet (the job is 11%) | Try it first, on old review rounds, with the pass mark set before the first run. 93% of these jobs used something that the agent handing over the job already knew, so the brief decides whether it works. |
| 2 | build\_code\_change: write or change a program with its tests | smart\_meta\_tool, or a mini\_agent with a brief | 8% on Opus, 12% on Sonnet (the job is 20%) | Try it second. It has the largest ceiling and the largest risk: weaker code brings more review rounds. |
| 3 | cold\_read\_and\_fix: sort the readers' findings and write the fixes | smart\_meta\_tool; extends cold\_read\_change\_list\_write | 1.4% on Opus, 2.1% on Sonnet (the job is 4%) | Later. If it saves half of that, the ratio is about 1 to 3, depending on how much NN spends. |
| 4 | rename\_or\_move\_everywhere | smart\_meta\_tool | 2.2% on Opus, 2.7% on Sonnet (the job is 5%) | Later. 38% of its cost comes from one session, and much of it was moving NN's files into new folders, which may not come again. |
| 5 | Clean up after a merge: update \~/NN, and delete the branches that the pull request has finished with | meta\_tool; a new command in task\_to\_pull\_request | 0.6 to 1.4% | Below the bar as a new command: ratio about 1.2 to 2.7 (300 lines with tests). Its owner, git\_and\_github\_manager, may find a cheaper way. |
| 6 | update\_doc\_to\_match: find the passages a decision makes wrong, and draft new text | smart\_meta\_tool; could start from documentation-expert | 0.8% on Opus, 1.1% on Sonnet (the job is 5%) | Not now. Most of these jobs take 2 turns, too few to gain. |
| 7 | Google Docs read-then-edit, beyond what change-list-apply covers | meta\_tool; extends change-list-apply | 1.0% | Not now. It was the top candidate on 2026-12-08, at 3 to 7%. |
| 8 | Review round: start the reviews, wait for them and for CI, and return every finding at once | meta\_tool | 0.6% | Not alone. Rank 1 would include it. |

Looked at and left out, because each would save too little:

- Setting the Status line when an agent starts or parks: agents nearly always do it in the same turn as something else.
- One command for lint, tests, commit and push: agents already join these in one shell command.
- A hook that names change-list-apply at the second single Docs edit: it would save $0.50 to $0.70 a day ([meta\_tool\_adoption\_\_HLD](./meta_tool_adoption__HLD.md) §6).
- The other candidates of 2026-12-08: locate-then-show, branch-read and pr-context are each 0.2 to 0.5% of NN's cost now, and most of their chains have only two steps.
- research\_question: Claude Code's Explore subagent already does its read-only part.
- Starting from a handoff doc, 8% of NN's cost: most of it is loading the agent's context in the first turn, which a meta-tool can't remove. Shorter instructions can.

Limits: the Mac, codex and agy aren't in the sample, and the jobs come from one model's reading of 32 stretches of NN sessions, up to 100 turns each. Scripts and results: \~/.local/state/nn-agents/meta\_tools\_manager/candidate\_sweep/results.md on ned-box.

## 5. Prior Art

- [Optimizing Agentic Workflows using Meta-tools](https://arxiv.org/abs/2601.22037) (Abuzakuk et al., EPFL, 2026) uses the same name. It mines agent traces, merges frequent tool-call chains into deterministic meta-tools, and adds them to the agent's tools. It cut LLM calls by up to 11.9% and raised task success by up to 4.2 percentage points. Its meta-tools have no LLM judgment inside.
- [TraceCompiler](https://arxiv.org/abs/2608.02680) (El Yadouni and Li, 2026) compiles noisy traces into mostly deterministic workflows and marks the decisions an LLM must still make. One workflow went from 34 API calls to 11 and passed 15 of 21 state tests in leave-one-out runs on three task instances: two instances passed every test. The third run escalated instead of acting, because its branch was never seen. It declined to compile a chain with an irreversible side effect. The authors make no net-efficiency claim, because they did not price compilation.

What NN adds: small mini-agent judgment steps inside the chain, and a fixed return shape that hands problems back to the calling agent.

## 6. Adopt or Build

Checked on the Mac on 2026-12-08 against the installed claude CLI, version 2.1.340.

Verified locally:

- claude --help lists --json-schema (structured output), --fork-session with --resume, --max-budget-usd and --output-format. mini\_agent\_start can use --json-schema to check a judgment step's answer.
- The help text names skills and workflows (under --safe-mode), and the binary contains the CLAUDE\_CODE\_EXPERIMENTAL\_CODE\_MODE setting.
- NN has skills today (the repo's .claude/skills folder). No saved workflows exist yet.

Verified from the Claude Code docs only ([Code Mode](https://code.claude.com/docs/en/code-mode), [Dynamic workflows](https://code.claude.com/docs/en/workflows)):

- Code Mode lets the agent write JavaScript that makes several tool calls in one step, and returns only what the agent needs. It needs v2.1.323 or later (we have 2.1.340). It is experimental and off by default.
- Code Mode runs only in an interactive terminal session. It does not run under claude -p or in background jobs, and a session with it on can't use Remote Control (read 2026-12-26). NN's named agents all use Remote Control, so they can't use Code Mode.
- The agent writes Code Mode code anew for each task. It is not a saved, tested chain.
- A session started without Code Mode resumes without it. So a fork of an existing warm agent cannot test Code Mode.
- Code Mode changes how PreToolUse hooks fail; NN's block-and-correct hooks would need checking.
- A dynamic workflow script cannot run shell commands or touch files. Every step is a paid agent. It suits chains that are mostly judgment, not mechanical chains.

Not verified: that Code Mode starts on this account.

Result:

| **Option** | **Fits** | **Cost to NN** |
| --- | --- | --- |
| Code Mode | One-off batching in an interactive session without Remote Control | No code; experimental; can't be used with Remote Control, so not by named agents |
| Dynamic workflows | Chains that are mostly judgment | Every step is a paid agent |
| Skills | Instructions plus scripts | The agent still steps through turn by turn |
| Own runner plus meta-tools | Repeated, mostly mechanical chains with small judgment | The lines of the runner and its meta-tools to maintain |

Don't adopt Code Mode while it can't be used with Remote Control. Build saved, tested meta-tools instead ([meta\_tool\_adoption\_\_HLD](./meta_tool_adoption__HLD.md) §9 has the comparison).

State machine language: Python (the user, 2026-12-25). What the user asked for (2026-12-25): machines that can be assembled, rearranged and changed component by component, with one canonical place for each function, mini-agent, meta-tool and `CPC`. The design: the machine is in its \_\_state\_machine JSON file and, once a second meta-tool needs a runner (§7), a small loop to run it. Parts fit together because every step reports one of the same standard states (NN\_state in [NN\_glossary](../../../PIA/glossaries/docs/NN_glossary.md)), not because they share a state machine library. Python's standard library has no state machine module; transitions, python-statemachine and pydantic-graph are outside packages to compare if the small loop isn't enough. Rust checks more before a program runs, but it would add a second language to NN, whose tools are in Python.

## 7. The gdocs Meta-Tool: change-list-apply

The first meta-tool is the gdocs change-list applier, built in nn-gdocs as the change-list-apply CLI subcommand and the gdocs\_change\_list\_apply MCP tool (nn-gdocs PR 30). It was NN's largest candidate in the ranking of 2026-12-08. It is plain code on top of nn-gdocs, not on a general runner, and it has no mini-agent step yet. Build the runner only when a second meta-tool needs one. The user, 2026-12-08: "agents would produce together a change list ... edit decision list or just change list, and it would have a list of comments and where they go, suggestions and where they go, edits and where they go ... and then the tool would just insert the changes in bulk, and then you'd probably have to check it".

Its A/B is the queued "Meta tool vs. single calls" row in [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md) §4.

The change list is a JSON list. Each change is one of: {"op": "replace", "find": T, "text": NEW, "occurrence": N} (NEW "" deletes; occurrence is optional and counts from 1); {"op": "insert\_after", "find": T, "text": NEW, "occurrence": N}; {"op": "append", "text": NEW}; {"op": "comment", "find": T, "text": COMMENT, "occurrence": N}; {"op": "reply", "comment\_id" or "suggestion\_id": ID, "text": REPLY, "resolve": true}; {"op": "table\_row\_insert", "find": TEXT\_IN\_A\_ROW, "cells": \[CELL, ...\], "occurrence": N} (a new row below that row); {"op": "table\_cell\_set", "row\_key": FIRST\_CELL, "column": HEADER, "text": NEW, "expect": OLD} (one cell, by row and column; with expect, it writes only if the cell still holds OLD). A change may name its own "doc" (ID or URL); one that doesn't uses the call's doc, and if a change has neither, the whole list is an error and nothing is written. Changes are grouped into one write per doc, or two when a `#suggest` doc gets both suggestions and direct header edits. For each doc, in one call:

1. It runs as the CLI's --account or the MCP server's account, like every nn-gdocs call.
2. It reads the doc once, with its revision, and takes the write mode from the doc's header: Suggested Edits on a `#suggest` doc, direct edits on any other. On a `#suggest` doc, a change wholly inside one header line is still direct, unless it touches the `#edit` or `#suggest` tag. tools\_\_contract (Drive only), section 3, has the exact rules.
3. It locates every change against that one read. It refuses and lists each change it can't place safely, rather than guessing: an anchor that is missing; one that occurs several times when no occurrence is given (it shows up to 3 matches); one that touches a pending suggestion; or one that overlaps an earlier change in the list (the earlier one is kept). A table\_cell\_set is refused if no row or several rows, counted over all the doc's tables, have that first cell; if the column's name isn't exactly one header of that table; or if the cell no longer holds OLD (the reason gives what it holds now). Add a mini-agent to pick among matches only if the A/B shows ambiguity refusals are common.
4. It sends every other change in one documents.batchUpdate pinned to the read's revision, highest index first. Comments and replies go in the same batch. In edit mode the `#last_edit` stamp goes in too. If another writer got in first, it re-reads and re-plans once; if that write conflicts too, nothing from that write lands and it reports a conflict. If Google gives no clear answer (a timeout or server error), it doesn't retry: it reports an error saying the write may have landed, and the caller reads the doc before sending anything again. When a `#suggest` doc needs two writes, the suggestions go first. The tool then reads the doc again, finds the header edits in that new read, and pins the second write to its revision. If the first write conflicts twice or gets no clear answer, the second isn't sent.
5. It re-reads the doc and compares it with the text the plan predicts. Each confirmed text change comes back with its edited paragraph, so the calling agent needs no read to check it. If the re-read fails or doesn't match at a change, that change is marked unverified: the write went through, so read the doc there before retrying. Comments and replies are not re-checked: applied means that Google accepted the write that held them.
6. It returns, for each doc, output\_state, changed (true if anything was written, false if nothing was, null if a write may have been made) and every change's status, with a reason for each refusal. The statuses: applied; unverified; not\_written (a header edit whose write failed after the suggestions went in); and, for a refused change, invalid, not\_found, ambiguous, expect\_mismatch, overlaps\_pending\_suggestion, overlaps\_other\_change, not\_in\_header (the doc became `#suggest` and the change isn't to its header alone: send it again) or refused (a rule forbids it, such as resolving a thread the user started; the reason says which). output\_state is applied if every change was applied, refused if every change was refused, and partly\_applied otherwise, so a doc whose only problem is an unverified change is partly\_applied. If the doc's whole write failed, output\_state is not\_found, conflict (both: nothing was written) or error, and reasons replaces the list of changes. In a one-doc MCP call an error arrives as a tool error, with one exception: if a `#suggest` doc's suggestions went in and its header write then failed, the call returns a result whose reasons say what to do.
7. For a list that spans docs, it returns one result per doc, and one doc's failure doesn't stop the others. The whole list's output\_state is error if any doc had an error, applied if every doc was applied, refused if no doc was applied or partly applied, and partly\_applied otherwise. So refused can also mean that every doc was missing or in conflict: read each doc's own output\_state for the cause. Exit code 0 means all applied, 2 means an error in any doc, and 1 means anything else.
8. What to resend: only the changes that were refused or not\_written, once fixed. After a conflict or not\_found for a whole doc, nothing was written: read the doc again (or correct its ID), then send all of that doc's changes. If a write may have been made, or a change is unverified, read the doc first, with its comments, and look for each text change, append, comment and reply: sending one again makes a second copy.

Arms, all on disposable copies of real docs:

- A: today's nn-gdocs MCP calls (control).
- B: change-list-apply (MCP gdocs\_change\_list\_apply).
- C: Code Mode. Left out while named agents can't use it (§6).

Realistic conditions ([benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md) §3): run arms A and B on forks of a warm agent that already carries a large, real context. Arm C cannot fork a warm session, so it starts fresh with the same context loaded.

Measure, with the A/B harness (src/nn/operations/efficiency/ab\_benchmark\_run.py): cost in dollars, wall time, failures (rubric accuracy, misplaced or stacked edits, problems returned), calling-agent turns and cache-read tokens. Reuse the three tasks from [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md) §4.1. Cap the run at about $10 and 30 minutes.

Promotion bar, which decides what happens to the tool next, not whether to build it (§7.1): at least 25% lower cost than arm A with no loss of accuracy (the same bar as §4.1), and a measured benefit at least 3 times the cost (the Ratio of §7.1, benefit divided by cost, worked out again with the A/B's saving and failure rate).

When a live tool misses the bar: the bar decides whether a tool is promoted. Withdrawing a tool that is already in daily use takes a stronger reason. This holds for every live tool, change-list-apply included:

- It costs no more than what it replaced (here, single calls) and is as accurate: keep it. An A/B can miss a benefit: change-list-apply pins each write to one known version of the doc, which protects the user's edits.
- It costs more or is less accurate: fix the cause and rerun the A/B once. If it still loses, tell tools\_manager and nn-leader, who decide whether to withdraw it or limit it to the cases where it wins (here, large change lists). Don't keep rerunning it.
- It ever damages a doc or other work: don't wait for an A/B. Tell tools\_manager straight away.

Run the A/B on a version that has the known fixes (for change-list-apply, nedsnodes/NN main at daa33463 or newer), so that it doesn't measure faults already fixed.

### 7.1 Pilot Cost-Benefit

In the [agent\_tasks\_\_HLD](../../../agent_systems/agent_tasks/docs/agent_tasks__HLD.md) format, averaged over the project's 1,000 days, at projected volume (user, 2026-12-08: "we've got thousands of PRs coming up in the next 1,000 days. Probably maybe even 20,000 PRs. And so many edits. It seems like we're constantly hammering GDocs, so we really want to make that efficient."). agy projects $650 to $800/day of NN spend, about 14 to 17 times the $46/day measured in 2026-12. That projection, the uses a day, the cost of a redo and the 60% capture below are estimates made on 2026-12-08 with no source recorded, so treat the ratio as rough until the A/B replaces them.

Benefit: about $12 to $34/day (60% capture of a $20 to $56/day ceiling: 3 to 7% of projected spend) · Cost: about $2.5 to $11/day (about 150 lines of code and tests at about $0.005 per line per day, about $0.75/day; plus redo after failures, about 210 to 260 uses/day at about $0.4 per manual redo, which is $1.7 to $10/day at a 2 to 10% failure rate; plus mini-agent calls and the A/B run at under $0.05/day) · Ratio: about 5 to 12 at 2% failures, 2.3 to 5.6 at 5%, 1.3 to 3 at 10%.

So it was built (nn-leader, 2026-12-08, on the user's ruling). The dollar figures leave out two benefits that also count: the calling agent's context grows less, because a batch returns one compact result in place of N reads and N write results, and fewer hand-made steps mean fewer chances for a misplaced or stacked edit. Measured on the Mac's NN transcripts (75 files, 2,948 tool turns): 60% of tool calls and 57% of turns touch Docs, and collapsing each Docs-only run into one call would save 1,121 turns (38%), at about 250K cached tokens per Docs turn. The old NedsNodes fleet (2026-11-08 to 12-02, $1,343/day of tool-turn spend) is the volume check. There, turns made only of Read, Edit and Write calls on .md files cost about $147/day. Collapsing each run of them into one call would have saved 10,901 turns, about $37/day or 2.7% of tool-turn spend. The commonest run was read then write. About half of those writes went to review answer files rather than docs. The user's ×2 to 3 for Google Docs puts this at about 5 to 8% of spend, at the top of the 3 to 7% band above or just over it. Line upkeep stays fixed as volume grows, but redo after failures grows with it, so the failure rate decides the ratio. Two design rules follow:

- Keep failures that force a manual redo under about 5%, and nearer 2%: at 5% the ratio is 2.3 to 5.6, which can still miss the bar of 3.
- Make each failure cheap to redo: apply the changes that can land, and return each one that can't, with its kind and the text found near its anchor, so the calling agent fixes it in one turn without re-reading the doc.

The A/B (about $10 once, about $0.01/day) doesn't decide whether to build. It measures the share of the saving the tool captures and its failure rate, and tunes the tool. Refusals happen before anything is written, so a refused change costs the calling agent one more turn, not a manual redo.

## 8. What Exists Today

- `#live`: nn-gdocs and its MCP tools; mini\_agent\_start (src/nn/agent\_systems/mini\_agents/mini\_agent\_start); the A/B harness (src/nn/operations/efficiency/); pull\_request\_merge (plain code, no model).
- The other meta-tools and their status: [tools\_\_list](../../tools__list.md).
- `#live`: change-list-apply and gdocs\_change\_list\_apply (nn-gdocs PR 30, merged 2026-12-08). `#aspirational`: the generic runner, the meta-tools built on it, and the A/B.
