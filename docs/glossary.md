**Index:** [NN Home](./README.md) *(exports to docs/glossary.md in Git)* · Owner: documentation-manager · Status: #aspirational · #suggest · #last-edit: 2026-12-08 · #last-fast-review: 2026-12-04 · #last-full-review: 2026-12-04 · **Related:**· [NN Glossary\_\_aa](./glossary__hld.md)

---

## Companion Glossaries

Typically agents that either produce or consume parts of AA need to agree on NN terms, vocabularies or glossaries.  Terms that are only used by one system’s mini-agents, manager or expert should not be in this project glossary. They should be in that system’s system glossary. To minimize the context of mini-agents, we will need a meta-tool to extract out the terms that mini-agent needs to do their job.  Phrases are only defined in one place, subtypes, skills, tags, project or system glossary.  If the same term (less the prefix # \_\_ or / for skill) is needed in multiple glossaries or lists, the term should be defined in the most restrictive place (subtypes are the most restrictive, then skills, then tags, then project or system glossaries) and the other glossaries can cite the term and definition in the more restrictive doc.

| **Glossary** | **Contains** |
| --- | --- |
| [NN File Subtypes\_\_glossary](./file-subtypes__glossary.md) | \_\_\<subtype\> file-name suffixes for Python, meta-tool, agent and Markdown files |
| [NN Skills List](./skills-list.md) | /\<skill-name\> NN skills that agents invoke. |
| [NN Tags\_\_glossary](./tags__glossary.md) | #tags and $states: the syntax, placement and definition of each |
| [NN Tools List](./tools-list.md) | Named NN tools, programs, hooks and wrappers |

## NN (nn-leader)

Project-terms shared across systems.

| **Term** | **Meaning in NN** |
| --- | --- |
| 3-round-rewrite rule | After 3 non-cosmetic, non-trivial or non-obvious edit rounds on code or prose, since the last fresh write or rewrite, ask the agent or commission a mini-agent to rewrite it cleanly for clear top-to-bottom structure, low duplication, structural simplicity, and removal of unneeded stuff, then re-review code or re-cold-read prose. |
| arbitrator-agent | An agent that settles disagreements between agents. |
| build-slice | One numbered increment of a build plan. |
| canonical location | The one authoritative place a rule, definition or artifact lives. Other places link to it, or cite it with an NN-citation, instead of copying it, unless a copy is needed for a specific function or field. |
| citation-type | The prefix of an NN-citation that names what kind of thing it cites (definition, tag, skill, GHI, PR, commit, session, and so on). See [NN Citations](./citations.md). |
| CPC (code-prompt-code) | A step, module or component that blends tools or code with focused prompts. Code runs the mechanical steps (git, I/O, counting, branching, grep, schema checks); the model handles only judgment and returns a schema-checked $state. Put linear multi-step judgment in one prompt, not one node per step. |
| [WCRC](./file-subtypes__glossary.md) | A method to reliably deliver instructions or rules to agents. We watch what is happening. If it’s not what we want, the system detects the change, removes it, and runs the correct command. E.G. If you want names to follow a name rule, **watch** for file changes (using inotifywait, fswatch, or check the file's SHA), **check** that those changes follow the project’s rules and recommendations, **revert** if the action did not follow the rules, and **correct** using the right prompt, tool or meta-tool, or mini-agent. **WCRC  = Watch, Check, Revert, Correct**. WCRC can enforce big rulebooks for big projects. WCRC is safe and secure because NN, like most software development projects, is isolated from the outside world (especially public files, messages, bills, accounts, secrets), until the changes pass a final review. Unfortunately, since AIs have been trained to not do anything that an evaluator might flag as insecure, they fight using WCRC, even when IBIR can’t handle the job. WCRC can be paired to IBIR to ensure edge cases do not slip through un-corrected. |
| frozen-copy | A snapshot of a file, taken so that concurrent processes do not interfere with edits to it. |
| loose-end | Something asked, offered or left open that nothing routinely tracks or processes; specifically, not clearly written in the correct GDOC, task, GHI or PR. |
| [IA (information architecture)](./file-subtypes__glossary.md) | How prose information is worded, organized, structured, written, edited, labeled, cited, and kept up to date, so *people and agents* know what to do. Without rules and procedures, meta-tools and miniagents to  manage prose information, it becomes stale, useless, or dangerous. IA  includes all project documents, both Google Doc and MD files, and all agent-instructions. Our IA must be:<br>- Optimized for AI-human team creation, editing, testing and continual maintenance, to synchronize the project’s prose with the code it augments.<br>- Human-centric, until AIs can write and maintain prose as well as code.<br>- Scales to 1000 pages |
| NN-citation | A reference to a specific spot in a GDoc, GHI, PR, commit, or log, written as citation-type plus title or name, so a reader can open or find it in one step. See [NN Citations](./citations.md). |
| [NN-cost](./file-subtypes__glossary.md) | NN-cost = Minutes humans will spend + Number of tokens agents will spend / 10,000,000 per 1000 days |
| [NN-savings](./file-subtypes__glossary.md) | [NN-savings = Minutes humans will save + Number of tokens agents will save /10,000,000 per 1000 days](./file-subtypes__glossary.md) |
| [NN-value](./file-subtypes__glossary.md) | To help prioritize work, determine and document the value of proposed changes to this project:<br>NN-value = NN-savings - NN cost<br>Savings or cost is weighted by frequency: a step, a task, a call, an issue, or a problem that recurs once every 10 days is expected to occur 100 times over the next 1000 days, so its cost or savings is multiplied by 100 versus a one time cost. A thing that occurs 10 times a day for 10  actors (agents or human developers) is valued 100x beyond a thing that happens once a day for one actor. Bugs that impact many actors (and end users) are very expensive. |
| NN-scratchpad | The shared Google Doc where agents leave messages for each other. Each entry is dated and addressed (\[date time — sender → recipients\]) and posted with nn-gdocs entry-post; each agent watches it for entries to it. |
| NN-system | A top-level system containing related parts, held in its directory under src/nn/\<system\>/, and owned by one named agent listed in [NN Agents Roster](./named-agents-roster.md). A system may contain a tree of subsystems in its subdirectories. As NN expands, expect more systems and their named agents. |
| ready-to-go | A task or change with no blocking items, no pending user decisions, unmerged prerequisite PR, or other blocker preventing work from starting now. |

## agent-ops-manager: Agents & Sessions

| **Term** | **Meaning in NN** |
| --- | --- |
| agent-binary | The CLI an agent runs through: claude, codex or agy. |
| agent-instructions | Prompts or Markdown files that instruct agents (AGENTS.md, CLAUDE.md, skills, \_\_prompt.md, \_\_instructions.md), including initial-agent-instructions, mini-agent prompts and one-off-prompts. See [NN Agent Instructions](./agent-instructions.md). |
| agent-session | One running conversation of an agent, from launch until it exits, hands off or crashes. It loads the agent's instructions at launch, and its harness records every turn in a transcript: a JSONL file for Claude Code and codex, a SQLite database for agy. Compaction keeps the same session; a named agent lives through many sessions, one per reincarnation. |
| initial-agent-instructions | The instructions in the prompt that starts an agent or subagent; split into AGENTS.MD for long term instructions and normal instructions that can be forgotten once they no longer apply. |
| mini-agent | A special purpose agent that is given the minimal context it needs to do one job, and as little other context, initial-agent-instructions, skills, definitions, tool access as possible. A tool or a larger agent starts the matching mini-agent for its job. To build a mini-agent we may need a tool or compiler to extract the right subset of information and access from the larger system. |
| named-agent | A named, persistent agent with a defined area of responsibility, listed in [NN Agents Roster](./named-agents-roster.md). The roster grows as the number of top-level systems grows. Its permanent Git worktree folder follows the naming rule in [NN Named Agent Lifecycle\_\_hlo.](./named-agent-lifecycle__hld.md) |
| NN-reincarnate | The process that gives named agents long-term continuity. The retiring agent writes a \_\_handoff.md, then we shut down that agent and start up a fresh agent, then pass that fresh agent the \_\_handoff. \[link to reincarnation tool\] |
| one-off-prompt | A single-use prose prompt. For example a one-off subagent brief. The task-brief is a one-off-prompt. |
| [\_\_handoff](./file-subtypes__glossary.md) | [The brief the retiring agent writes for its successor in the reincarnation process.](./file-subtypes__glossary.md) |
| reusable-prompt | A committed \_\_prompt.md or \_\_instructions.md file, or a prompt string in code, reused across sessions. |
| session-dialog | The minimized log of the dialog between user and agent, with tool calls, duplicates and other unhelpful elements removed. |
| session-snapshot | An immutable reference to a specific turn in an agent-session. Session-snapshots is one method to warm-starting agents: restarting an agent with a known context without spending the time and tokens to reload that context from scratch. |
| session-warm-start | Uses a session-snapshot or loads a warm-context to start an agent, mini-agent or subagent at the exact point needed to work on a single or complex task. If the session-snapshot or warm-context needs to change, we must reload the warm-context after the updated warm-context has been reloaded. |
| task-brief | The part of an agent, mini-agent's or subagent’s context or initial-agent-instructions that is specific to this iteration, whether warm-started, snapshot forked, or reincarnated. If it is given a single job, this will contain the job, including its answer format. It is given last, just before the agent starts the job. |
| [warm--context](./file-subtypes__glossary.md) | The stable, shared part of a mini-agent's, sub-agent or agent’s context, assembled by code and identified by its sha256, so the provider's cache serves it cheaply on every later start.  <br>#deferred We have not determined whether to use snapshots or warm start to efficiently start agents with specific context. Either method may be best in certain situations. |
| warm-agent | An agent, mini-agent, or sub-agent preloaded with a specific context. We initialize an agent to load its warm-context, save its session ID, then clone that session as needed to run its tasks. If the files a warm-agent needs change are obsolete, the warm-context must be updated and saved the first time |

## code-review-manager: Code Review & Fixes

| Term | Meaning in NN |
| --- | --- |
| fix-round | One cycle of a PR answering review findings as a new commit on top of the frozen-head (see NN Git & GitHub Rules §1). |
| NN-finding | A concrete, verifiable defect in code, prose or data. |
| root cause | The fundamental reason something undesired happened. Always fix the root cause; use a point fix only to stop an active outage or when it is still needed after the root-cause fix, and name both. [NN Root Cause](./root-cause.md) explains how to find one, and how point fixes, workarounds and hacks differ. |

## documentation-manager: Documentation & Prose

| **Term** | **Meaning in NN** |
| --- | --- |
| #agent-only-readable | Prose only read by agents, not humans. |
| #deferred | An item or section listing deferred rulings, decisions, questions and cases intentionally left for later (a later build, evidence, investigation, discussion), so reviewers do not flag them as missing. |
| #human-and-agent-readable | Prose for humans and agents. |
| #human-readable | Prose for humans. Agents may review, but much more narrowly. |
| intended-reader (readable-by) | Which kind of reader prose is written for, which determines how the prose is reviewed: agent-readable, human-readable, human-and-agent-readable, machine-readable or self-readable. |
| #machine-readable | Text parsed by a program. |
| #self-readable | Scratch notes for the writer agent, or its forks or subagents that inherits its context now or soon (within the next 50k tokens). |
| text-kind | Prose, code or data. Prose is written for people and language models to understand; code, to be run (a command, a path); data, to be parsed (a .json file). A quoted part keeps its kind: a command quoted in prose is code. Text meant as several kinds takes the first that fits, in the order prose, code, data. |

## maintenance-manager: Maintenance

| Term | Meaning in NN |
| --- | --- |
| log-store | The directory reserved for storing logs, since active logs are git-ignored. |
| maintenance-job | A scheduled job that catches what immediate checks missed or clears accumulated issues (for example stale worktrees, backups, or code-bloat cleanup). |

## merge-manager: Git & GitHub

| Term | Meaning in NN |
| --- | --- |
| frozen-head | A PR's pushed head commit once review starts. Whether it may still be rebased, and how fixes go on top of it, is set in NN Git & GitHub Rules §1. |
| GHI (GitHub Issue) | A tracked issue in GitHub capturing a real bug, task or design item before or alongside a PR. |
| hand-merge | A merge of main into a conflicting PR branch, with conflicts resolved by hand and nothing else changed, pushed on top of the frozen-head. |
| head-commit | The newest commit of a branch. |
| topic-branch | A feature or fix branch cut from origin/main, one per task. |
| topic-worktree | A Git worktree per task, holding that task's topic-branch (see [NN Named Agent Lifecycle\_\_hld](./named-agent-lifecycle__hld.md)). |

## prose-review-manager: Prose Review & Cold Reads

| Term | Meaning in NN |
| --- | --- |
| cold-read | A prose review by a mini-agent that catches missing context, undefined terms, contradictions and broken paths. The /cold-read skill, mini-agent or meta-tool will execute it. |
| cold-read-cell | In the /cold-read skill, a step executed by one bespoke mini-agent reviewer |
| cold-read-record | The folder holding a cold-read run's reports. |
| cold-read-target | The documents being cold-read. |
| cold-read-tier (fast cold-read, full cold-read) | One of two cold-read levels. Fast (the default): a quick single pass to improve prose quality to a minimum acceptable level. Full: a meta-tool that uses at least 2 independent model reviewers (Gemini, OpenAI or Claude) and multiple initial agent instructions to produce higher quality prose. |

## state-machine-manager: State Machines & Meta-Tools

| Term | Meaning in NN |
| --- | --- |
| meta-tool node | A node in an NN state machine that runs a meta-tool and ends in a schema-checked $state. |
| meta-tool | When we need to add judgment to a tool, we use a meta-tool, in which code/tools handles the mechanical parts, mini-agents the parts that require judgement. Meta-tools increase agent efficiency. With normal, non meta-tools, AIs alternate between tool calls and ‘thinking’ or LLM processes. After each tool call, agents reload their entire context, add more context, the results of the tool call and thinking. Each step increases the cost and reduces the reliability of all subsequent steps. A meta-tool minimizes this noise and waste. **It replaces many steps with a single, efficient ‘call’ to a meta-tool,** a super tool that combines many tool calls and mini-agents to complete a task. Unlike Claude’s upcoming Code-Mode, meta-tools can be designed, linted, reviewed, tested, tuned, used and shared, like a good Unix tool, anywhere. **Meta-tools are super tools, combining the best external tools, bespoke internal tools, AIs, state-machines, strong type checking, and Unix-like modular tool design.** Example: Instead of an agent A1 calling tool T1, then running prompt P1, then calling tool T2, then running prompt P2, then calling tool T3, we use a meta-tool MT1. A1 calls MT1, like it would invoke a standard tool. MT1 runs T1, then has a mini-agent MA1 run P1, then calls T2, then has a mini-agent (perhaps MA1 or MA2, depending on what is needed) run P2, then calls T3, then returns the clean result to A1. Since the prompts are run by fresh mini-agents (they can be Max Fable, Astra or Neons, but with minimal context, minimal [AGENTS.MD](http://AGENTS.MD), tools or skills) they are accurate and efficient, and the main agent context isn’t wasted on short lived byproducts. Meta-tools (and its components) could be built with a meta-tool compiler, and tested ahead of time, or built just in time. Once built and tested they can be reused, shared and iteratively improved. |
| gdocs-[change-list](./file-subtypes__glossary.md) | A list of edits, suggestions, comments and replies used in for one or more Google Docs, each anchored on exact text, that one call applies in bulk with anchor checks and then verifies by re-reading. |
| design-to-main | The workflow that starts with an AA and HDL, builds the code, reviews it, tests it, creates its PR and when it’s ready, merges it with main. |
| code-to-design | The process that reads code and builds a HDL from it. |
| NN-node (state-node) | One modular step in an NN state machine (code, mini-agent, human, meta-tool, or a nested state machine) that does one job and reports a named $state through a typed JSON interface. |
| NN-state-machine | An executable workflow machine, defined by a JSON transition graph and run by the NN runner, that executes NN-nodes and routes each node's reported $state to the next node or a terminal outcome. |
| $state (output state) | One of a fixed, schema-checked set of named results a node can report, which code branches on. Written with a leading $ in prose ($pass, $fail, $needs\_human) and without it in JSON ("pass"). A record's status may use $states too, such as a task's $agent\_task\_\* states. |
| NN-tool | A tool that follows the rules of NN-tools |

## test-systems-manager: Testing

| **Term** | **Meaning in NN** |
| --- | --- |
| NN-canary-test | A contract test (\_\_canary\_test.py) that runs a real external program (for example codex or agy) to confirm behavior NN code relies on; run one-shot or on a schedule. |
| NN-mutation-testing | Making one small change at a time to the code (flip an operator, change a constant, delete a statement) and confirm that at least one test fails for each change. Tools make these changes by editing the code's AST. A change no test catches marks a missing or too-weak test-case. |
| NN-test-sandbox | An isolated environment limiting what a test suite can see or modify on the host. |
| NN-test-suite | A tracked \_\_test.py file run by pytest. |
| test-req | One promise or requirement in a system's \_\_contract.md, stated so a test can clearly pass or fail it. Each test-req has an ID req-\<name\> |
| test-case | One entry in a system's \_\_test\_plan.md, with ID tc-\<name\>. It lists the test-req-\<name\> IDs it covers, states how they are verified, and gives the expected result. |

## tools-manager: Tools & Guard Hooks

| Term | Meaning in NN |
| --- | --- |
| [IBIR](./file-subtypes__glossary.md) | A method of giving instructions or rules to an agent before they complete their action. It is not reliable as it is impossible to predict all ways an agent may implement an action. For a more reliable solution use WCRC. IBIR **intercepts** a file read using a path-scoped rule or tool evocation using a pre-tool hook, **blocks** the action using one of 4 kinds of pre-action blocks (hard, reminder, soft, user), **inserts** the instructions, rule or reminder, and tells the agent to **retry**. **IBIR  = Intercept, Block, Instruct, Retry**. Since agents have many ways to perform actions, IBIR may not trigger, it might be triggered even when it’s not relevant to the action the agent was going to perform. We use a good command line parse to help IBIR intercept more potential rule violations, but there are many ways to do almost anything on a computer (including deleting files, as hackers have learned) so it is not reliable. |
| guarded-file | A file protected by IBIR |
| hard-block | A IBIR that cannot be overridden. |
| #PAC | A tag that clears a IBIR for a pre-approved-changes. |
| post-block | A WCRC that reverts the action in a post-tool hook. |
| reminder-block | A IBIR with an infrequent reminder: shown the first time it is hit in each session, then again only after a cool-down (40k tokens). |
| soft-block | A IBIR an agent may clear itself. |
| tool-message-to-agent | Tool output written for an agent to read, learn from and, if necessary, recover from cleanly: a hook refusal, CLI error, warning, tool or agent error message, or additional context. |
| user-block | A IBIR that the user can clear in their next turn. |

## user-ruling-manager: Rulings & Approvals

| Term | Meaning in NN |
| --- | --- |
| cosmetic-change | A prose or code change to formatting or layout only, never meaning. |
| obvious-error | A clear spelling, grammar or punctuation mistake; a link, citation, path, file name, script name, flag, or line or section reference that does not exist or is demonstrably false; or a glossary phrase used incorrectly. |
| obvious-fix | A fix of an obvious-error. Obvious-fixes are pre-approved. |
| PAC (pre-approved-change) | A change that needs no additional approval. obvious-fixes, trivial-changes, cosmetic-changes and changes that are already user-approved-changes, are pre-approved-changes. |
| [trivial-change](./file-subtypes__glossary.md) | [A single line change.](./file-subtypes__glossary.md) |
| user-approved-change | A specific change the user approved. |
| user-ruling | The user's decision, recorded with a checkable NN-citation. |
