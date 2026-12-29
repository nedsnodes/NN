Owner: meta_tools_manager

Parent: [meta\_tools\_\_AA](../meta_tools__AA.md)

To use or change meta\_tools, read: [meta\_tools\_\_AA](../meta_tools__AA.md) · [tools\_\_list](../../tools__list.md) · [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md) · [efficiency\_\_AA](../../../operations/efficiency/efficiency__AA.md)

To change how meta\_tools itself works (its rules, code or tests), also read: [meta\_tool\_adoption\_\_HLD](./meta_tool_adoption__HLD.md) · [tool\_and\_meta\_tool\_writing\_\_AA](../../tool_and_meta_tool_writing__AA.md) · [mini\_agents\_\_HLD](../../../agent_systems/mini_agents/docs/mini_agents__HLD.md) · [agent\_tasks\_\_runbook](../../../agent_systems/agent_tasks/docs/agent_tasks__runbook.md)

---

For agents that design or change meta-tools, or review or test them. An agent that uses one, or wonders whether `NN` should get one, starts at [meta\_tools\_\_AA](../meta_tools__AA.md).

Why: a focused agent has a smaller context, which makes it faster, cheaper and better at judgment. So move work from prompts into stronger tools and simpler prompts, or no prompts at all.

Scope: what a meta-tool is, when it pays, what the one generic runner must do, which meta-tools to build, the state machine language, Claude Code's own features, and doc\_change\_list\_apply (§7). Out of scope: how to write a tool ([tool\_and\_meta\_tool\_writing\_\_AA](../../tool_and_meta_tool_writing__AA.md)) and how experiments run ([benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md)). How an agent comes to use a meta-tool at the moment of need (plans and triggers) is in the child doc [meta\_tool\_adoption\_\_HLD](./meta_tool_adoption__HLD.md).

## 1. What a Meta-Tool Is

A meta-tool runs a sequence of steps in one call, outside the calling agent's context, and returns one compact result: the answer, or a problem the calling agent must help with. A `meta_tool` doesn't need an AI step: its steps can all be plain code and other tools. A `smart_meta_tool` is a `meta_tool` in which at least one step asks a model for a judgment: a `CPC` step or a mini-agent. In this doc, "meta-tool" means both. The definitions are in [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md) (`meta_tool`, `smart_meta_tool`, `meta_tool_node`). A `CPC` (code-prompt-code) is a different thing, with its own subtype, `__CPC`: it replaces instructions that an agent would follow, where a meta-tool replaces tool calls that an agent would make. The end of this section describes it.

The design: one generic meta-tool framework, plus project-specific meta-tools.

- The framework is a runner. It is given a list of steps and runs them, following the branches.
- Each project meta-tool is a list of steps, saved as data, that the runner runs.
- The runner and its saved lists are `#aspirational`. Every meta-tool NN has today is its own Python program ([tools\_\_list](../../tools__list.md) names them), and it counts as a meta-tool because it fits the definition above. §3 binds only the runner and the meta-tools built on it; [tool\_and\_meta\_tool\_writing\_\_AA](../../tool_and_meta_tool_writing__AA.md) binds them all.
- A simple chain is a pipe: each step's output feeds the next.
- A chain with branches or judgment is a small state machine.

[tools\_\_list](../../tools__list.md) lists every tool, meta-tools included, with status and owner. This doc holds the meta-tool design.

Why a meta-tool saves money: every agent turn re-reads the agent's whole context. An NN Opus tool turn re-reads about 189K tokens and costs $0.09. Removing it saves that much, or $0.07 if the agent has to write the same commands or text anyway, in its call to the meta-tool (ned-box, 2026-12-26; measure the Mac too when its share of the work grows). On top of either figure, what the turn leaves in the context costs about $0.02, because later turns re-read it. A meta-tool removes the calling agent's turns between steps. A `CPC` step on a small model with a small context costs about $0.0005; handing a whole job to a mini-agent costs far more (§2.1).

Why it also makes fewer mistakes: an agent that works with plain tools alternates between tool calls and thinking, and each result and its own thinking are added to its context. So each step makes all the later steps cost more and go wrong more often. With a meta-tool, the steps in between stay out of its context.

How a `smart_meta_tool` works inside: code and tools do the mechanical parts, and mini-agents or single prompts do the parts that need judgment. Suppose agent A1 would call tool T1, think through prompt P1, call T2, think through P2, then call T3. Instead it calls one `smart_meta_tool`, MT1, as it would any tool. MT1 runs T1, gives P1 to a mini-agent, runs T2, gives P2 to a new mini-agent (with P1's answer, if P2 needs it), runs T3, and returns the result to A1. If a step fails, A1 gets a problem instead: what failed, why, and which changes were already made, so that A1 doesn't make them twice. Each mini-agent starts fresh, with only the context, tools and skills that its job needs, so its work is accurate and efficient. It can use whichever model suits the job, even the strongest.

What makes meta-tools last: in Claude Code's Code Mode, an agent writes new code for each task. A meta-tool is saved, so it can be designed, linted, reviewed, tested, tuned and shared, like a good Unix tool. It can combine the best external tools, `NN`'s own tools, AI models and state machines, with strong type checking and small parts that fit together. A compiler that builds meta-tools from such parts, ahead of time or just when needed, is an idea for later; `NN` has none yet.

`CPC` and `CPC` steps. A `CPC` is a prompt or skill turned into code plus focused prompts, and it is tested against the instructions it replaces, on the same cases. A smart meta-tool can use the same pattern for one step, called a `CPC` step: deterministic code around one focused prompt, so natural-language rules scale like code. Code does the mechanical work: git, file I/O, counting, branching, grep and glob matches, schema checks, and calls to other tools. The model does only the judgment and returns a schema-checked $state. If a judgment takes several linear steps, put them in one prompt, not one node per step; that keeps the context small. Like Claude Code's Code Mode, `CPC` mixes code and model work. Unlike Code Mode, `CPC` steps are written in Python, tested, documented and available to every agent.

## 2. When a Meta-Tool Pays

Before you build one, work out its ratio, benefit divided by cost, and write it in the format of [agent\_tasks\_\_runbook](../../../agent_systems/agent_tasks/docs/agent_tasks__runbook.md), The Cost-Benefit Line. Build it only if the ratio passes the test given there.

- Benefit a day: the turns that each run removes, at the price in §1 with its $0.02 included, times the runs a day that agents will really make. Subtract what the meta-tool's own model calls cost. Leave out what a cheaper model alone would save: that is mini-agent work ([mini\_agents\_\_HLD](../../../agent_systems/mini_agents/docs/mini_agents__HLD.md)).
- Cost a day: about $0.005 for each line of code and tests, plus about $0.40 for each failed run that the calling agent has to redo by hand.

### 2.1 When It Doesn't Pay

- Open exploration. Its next step is hard to predict, and most of its chains branch. Use an explore mini-agent.
- Short jobs. Handing a job to a mini-agent costs about $0.33: a turn to call it, a turn to take in its result, and its brief. A job of 1 to 4 turns gains little.
- Failures that force a redo. Redo grows with use, while upkeep stays fixed, so the failure rate decides the ratio. Keep these failures under about 5%, and nearer 2%. Make each one cheap: do the parts that can be done, and return each part that can't, with the reason and what the calling agent needs to fix it in one turn.
- Chains that agents already join in one shell command. A meta-tool must cross tool boundaries, hide large outputs, or hold judgment or error handling to earn its keep.
- Results that drop a detail. The calling agent then re-reads the raw files, and the saving is lost. Every result must name what it ran and where the raw output is.
- Mini-agents with small contexts as the callers. A turn removed there saves little. A meta-tool must win where turns are expensive: in warm agents with large contexts.

## 3. What the Runner Must Do (#aspirational)

Build the runner only when a meta-tool worth building can't be written as a short Python program, as today's are, or when agents are to run plans that they write themselves. Version 1 leaves out parallel steps, until loops, retries and a plan approval step.

A plain pipe isn't enough, because most chains need a small state machine. The full runner needs:

1. Typed steps: shell command, tool call, mini-agent. Plain code runs as a shell command. A `CPC` step becomes a mini-agent step with command steps around it. Every step has a time limit.
2. Named values that later steps can read.
3. Guards that branch on a step's status or output. After an error the next step is usually a different one, so a chain must stop or branch there.
4. A for-each loop and a bounded until loop. An until loop that reaches its limit returns a problem.
5. Parallel steps (fan-out, then wait for all).
6. Small judgment steps on a small model.
7. One return shape: ok with the answer, or a problem with the failing step and its last output. Both name the trace's path.
8. A trace of every step on disk, so the calling agent can drill in without re-running.

Meta-tools built on the runner live on disk as data, not as separate MCP tools. One runner adds one tool schema to every agent. Twenty bespoke tools would add their schemas to every turn of every agent.

Ideas for the full runner, from Stripe's Blueprints (its workflows that mix code steps and agent steps; Minions are the agents that run them) and the recipes of Goose (task files for Goose, an open-source AI agent). They are ideas, not rules:

- Fetch before the first judgment step everything whose arguments are already known. Stripe runs MCP tools, by plain code, over the links in a request before its agent starts. `NN`'s named\_agent\_start does the same with an agent's start-up reads.
- Loop on a cheap local check before an expensive one, with a cap. Stripe loops an agent's fixes against a local lint step before it pushes, allows at most two CI rounds, and then hands the branch back to a person.
- Values from code beat values from a model. In Goose, a parent's fixed values for a subrecipe override anything that the model fills in.
- Check success after a run with shell commands, where exit 0 means success. On failure, Goose runs a cleanup command, resets and retries up to a cap; Stripe's loop keeps the work and fixes it.

Sources: [Stripe's Minions, part 1](https://stripe.dev/blog/minions-stripes-one-shot-end-to-end-coding-agents) · [part 2, on Blueprints](https://stripe.dev/blog/minions-stripes-one-shot-end-to-end-coding-agents-part-2) · [Goose recipes](https://goose-docs.ai/docs/guides/recipes/) · [Goose recipe reference](https://goose-docs.ai/docs/guides/recipes/recipe-reference) · [Goose subrecipes](https://goose-docs.ai/docs/guides/recipes/subrecipes)

## 4. Ranked Candidates

The names are working labels. The ranking is provisional until the user has corrected agent\_jobs\_\_list (Drive only). The shares are of what NN's Claude sessions on ned-box cost, measured over two periods. Ranks 1 to 4 and 6 come from a sample of jobs from 2026-12-09 to 12-25, when the cost was about $141 a day. Ranks 5, 7 and 8 come from all sessions from 2026-12-21 to 12-26, at about $350 a day. To turn a share into dollars, use its own period's cost.

No kind of job on agent\_jobs\_\_list (Drive only) is known to pay clearly when an agent hands the whole job to a mini-agent. If one is tried, choose a long job with many mechanical steps, and let code do those steps and a mini-agent only the judgment: a mini-agent that does every step saves much less.

In the table, Opus or Sonnet is the model that the mini-agent runs on. Each saving is a ceiling, and the real one will be lower. It assumes that every run succeeds, that Sonnet needs no more turns than Opus, and that a mechanical step costs as much as a judgment one. The ratio is worked out as in §2. Only ranks 3 and 5 have a ratio. Ranks 1 and 2 have none, because no trial has shown how much of the ceiling a real tool would save. Their verdicts rest on a later count, of 102 merged pull requests from 2026-12-25 to 12-27, so its shares differ from the ceilings, which also hold other work of the same kind.

| **Rank** | **Candidate** | **Kind, and what it would extend** | **Most it could save, as a share of NN's cost** | **Verdict** |
| --- | --- | --- | --- | --- |
| 1 | get\_pull\_request\_approved: judge a review's findings and fix the real ones | `smart_meta_tool`; it would call the review tools NN has | 5% on Opus, 7% on Sonnet (the job is 11%) | Not now. In 102 pull requests that merged code, the author's work from the first commit to the merge was about 12% of what `NN`'s Claude sessions cost, counting only the author's own session. That work holds more than the answers to reviews, so 12% is the most that handing over the answers could save by this count, before the mini-agent's own cost. The mini-agent would also have to know the design. Look again if a test on old review rounds shows that a mini-agent with a brief settles the findings as well as the author does. |
| 2 | build\_code\_change: write or change a program with its tests | `smart_meta_tool`, or a `mini_agent` with a brief | 8% on Opus, 12% on Sonnet (the job is 20%) | Not now. In the same 102 pull requests, the work up to the first commit took 3 turns and $0.40 in the middle case, and 2.6% of the cost in all; those with 5 or more turns made up 1.6%. Look again if first builds of 5 or more turns pass 5% of the cost, or if Sonnet is shown to build as well as Opus in as many turns. |
| 3 | cold\_read\_and\_fix: sort the readers' findings and write the fixes | `smart_meta_tool`; extends run\_cold\_read | 1.4% on Opus, 2.1% on Sonnet (the job is 4%) | Later. If it saves half of that, the ratio is between 1 and 3, depending on how much NN spends. |
| 4 | rename\_or\_move\_everywhere | `smart_meta_tool` | 2.2% on Opus, 2.7% on Sonnet (the job is 5%) | Built, as a tool with a skill and no mini-agent: see section 13 of tools\_\_contract (Drive only). |
| 5 | Clean up after a merge: update \~/NN, and delete the branches that the pull request has finished with | `meta_tool`; a new command in task\_to\_pull\_request | 0.6 to 1.4% | Below the bar as a new command: ratio about 1.2 to 2.7 (300 lines with tests). Its owner, git\_and\_github\_manager, may find a cheaper way. |
| 6 | update\_doc\_to\_match: find the passages a decision makes wrong, and draft new text | `smart_meta_tool`; could start from documentation-expert | 0.8% on Opus, 1.1% on Sonnet (the job is 5%) | Not now. Most of these jobs take 2 turns, too few to gain. |
| 7 | Google Docs read-then-edit, beyond what doc\_change\_list\_apply covers | `meta_tool`; extends doc\_change\_list\_apply | 1.0% | Not now. |
| 8 | Review round: start the reviews, wait for them and for CI, and return every finding at once | `meta_tool` | 0.6% | Not alone. Rank 1 would include it. |

Don't build these, because each would save too little:

- Setting the Status line when an agent starts or parks: agents nearly always do it in the same turn as something else.
- One command for lint, tests, commit and push: agents already join these in one shell command.
- A hook that names doc\_change\_list\_apply at the second single Docs edit: its ratio is about 1. Look again if single Docs edits become much more common.
- A command that replaces several texts in files, each checked to occur once: agents do this in about 1,560 turns a day, but a command would remove only the few lines around the texts, about $2 a day. Its ratio is below 3. Look again if the scripts that agents write for this begin to fail often; 1.4% do.
- locate-then-show, branch-read and pr-context: most of their chains have only two steps.
- research\_question: Claude Code's Explore subagent already does its read-only part.
- Starting from a handoff doc: most of its cost is loading the agent's context in the first turn, which a meta-tool can't remove. Shorter instructions can.
- A way for ned-box's agents to look at the Mac: they ask nn-leader for it about 5 times a day, mostly to run or install something, which a view wouldn't replace. Look again if they mostly ask to see something.
- Sending messages in the background, so that nn-leader doesn't wait: our own hook takes under a second when the other agent runs. The rest is Claude Code's permission check or Remote Control, which a tool of ours can't shorten.
- Stopping messages that lead to nothing: about 165 a day end without a tool call, and together they cost about $10 a day. Some were worth reading all the same, and code can't tell those apart. Look again if the cost passes $30 a day.

### 4.1 The Job, Its Skill and Its Meta-Tool

A job on agent\_jobs\_\_list (Drive only) that has a meta-tool also gets a skill, and the skill starts the meta-tool. Agents are then likelier to use the meta-tool, because the skill's description is loaded in every session and says when to use it. The exception is a meta-tool that code always starts: it needs no skill.

- The job, the skill and the meta-tool share one name, such as rename\_or\_move\_everywhere (with hyphens in the skill's name). The skill's body is little more than the command to run and what to do with the result.
- The job list will get a column that names the skill and the meta-tool that cover each job today, if any.
- A job gets a skill only when it has a meta-tool, or fixed steps that agents get wrong. Jobs such as think\_with\_user get none. Each description adds about 90 tokens to every session.
- When a candidate is built, its skill, if it needs one, is part of it. Its trial also counts how often agents use it without being told to.

### 4.2 Small Tools Proposed

This one would extend a program that `NN` has, and needs no model.

- Not now: transcript\_search prints a stretch of a session, between two times or around one tool call. Its ratio is below 3: agents write about 96 such scripts a day, but the command would replace only about half of them, and it would still need a turn of its own, so it saves little more than the script's text. Look again if agents write several times as many. Owner: maintenance\_manager.

## 5. State Machine Language

Write the code of state machines in Python. Machines must be easy to assemble, rearrange and change component by component, with one canonical place for each function, mini-agent, meta-tool and `CPC`. The design: the machine is in its `__state_machine` JSON file and, once the runner is needed (§3), a small loop runs it. Parts fit together because every step reports one of the same standard states (`NN_state` in [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md)), not because they share a state machine library. Python's standard library has no state machine module; transitions, python-statemachine and pydantic-graph are outside packages to compare if the small loop isn't enough.

## 6. Claude Code's Own Features

Don't adopt Code Mode while it can't be used with Remote Control. Build saved, tested meta-tools instead.

What the Claude Code docs say about [Code Mode](https://code.claude.com/docs/en/code-mode) and [Dynamic workflows](https://code.claude.com/docs/en/workflows) (checked 2026-12-26, Claude Code 2.1.358):

- Code Mode lets the agent write JavaScript that makes several tool calls in one step, and returns only what the agent needs. It needs v2.1.323 or later. It is experimental and off by default.
- Code Mode runs only in an interactive terminal session. It does not run under claude -p or in background jobs, and a session with it on can't use Remote Control. NN's named agents all use Remote Control, so they can't use Code Mode.
- The agent writes Code Mode code anew for each task. It is not a saved, tested chain.
- In Code Mode, a PreToolUse hook that times out blocks the call, but one that fails in another way lets it go on, unless the hook sets onFailure. Before any use, check that NN's hooks that must block a call set it so that any failure blocks the call.
- A dynamic workflow script cannot run shell commands or touch files. Every step is a paid agent. It suits chains that are mostly judgment, not mechanical chains.

| **Option** | **Fits** | **Cost to NN** |
| --- | --- | --- |
| Code Mode | One-off batching in an interactive session without Remote Control | No code; experimental; can't be used with Remote Control, so not by named agents |
| Dynamic workflows | Chains that are mostly judgment | Every step is a paid agent |
| Skills | Instructions plus scripts | The agent still steps through turn by turn |
| Own runner plus meta-tools | Repeated, mostly mechanical chains with small judgment | The lines of the runner and its meta-tools to maintain |

## 7. The gdocs Meta-Tool: doc\_change\_list\_apply

doc\_change\_list\_apply applies a list of changes to Google Docs in one call. It is the doc\_change\_list\_apply command of nn-gdocs and the gdocs\_doc\_change\_list\_apply MCP tool. It is plain Python, with no runner and no step that asks a model.

What it accepts, refuses and returns is in tools\_\_contract (Drive only), sections 3 and 4.

Each change is refused or applied on its own: a refused change is never written, and it doesn't stop the others. So fix the refused changes and resend only those; resending the whole list would repeat the ones already applied. If a change is reported as unverified, or the call ends without a result, read the doc before you resend anything, because it may have been written.
