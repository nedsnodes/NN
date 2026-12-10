**Index:** [NN Home](./README.md) *(exports to docs/glossary.md in Git)* · Owner: documentation-manager · Status: #aspirational · #suggest · #last-edit: 2026-12-08 · #last-fast-review: 2026-12-04 · #last-full-review: 2026-12-04 · **Related:** [What is NedsNodes (NN)](../README.md) · [NN Naming Rules](./naming-rules.md) **Predecessor Repo Full Glossaries:** [Project Glossary](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-glossary.md) · [SDLC Terms](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-sdlc-terms.md) · [Enforcement Ladder](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-enforcement-ladder.md) · [AI-Native SDLC Notes](https://github.com/nedsnodes/nedsnodes/blob/main/docs/cross-project/nedsnodes-ai-native-software-development-notes.md)

---

## Companion Glossaries

How NN's glossaries are built, and which glossary each kind of term goes in: [NN Glossary\_\_hld](./glossary__hld.md). Each companion glossary is described by the phrases it contains. There are no separate system glossaries yet.

| Glossary | Contains |
| --- | --- |
| [NN File Subtypes\_\_glossary](./file-subtypes__glossary.md) | \_\_\<subtype\> file-name suffixes for Python, meta-tool, agent and Markdown files |
| [NN Skills List](./skills-list.md) | /\<skill-name\> skills that agents invoke |
| [NN Tags\_\_glossary](./tags__glossary.md) | #tags and $states: the syntax, placement and definition of each |
| [NN Tools List](./tools-list.md) | Named NN programs, hooks and wrappers |

## NN (nn-leader)

Project-terms shared across systems.

| Term | Meaning in NN |
| --- | --- |
| 3-round-rewrite rule | After 3 non-trivial or non-obvious review or edit rounds on code or prose, since the last fresh write or rewrite, commission a mini-agent to rewrite it cleanly for clear top-to-bottom structure, low duplication, structural simplicity, and removal of unneeded stuff, then re-review or re-cold-read. |
| arbitrator-agent | An agent that settles disagreements between agents. |
| build-slice | One numbered increment of a build plan. |
| canonical location | The one authoritative place a rule, definition or artifact lives. Other places link to it, or cite it with an NN-citation, instead of copying it, unless a copy is needed for a specific function or field. |
| citation-type | The prefix of an NN-citation that names what kind of thing it cites (definition, tag, skill, GHI, PR, commit, session, and so on). See [NN Citations](./citations.md). |
| CPC (code-prompt-code) | A component of a meta-tool that blends deterministic code with a focused prompt, so natural-language rules scale like code. Code runs the mechanical steps (git, I/O, counting, branching, grep, schema checks); the model handles only judgment and returns a schema-checked $state. Put linear multi-step judgment in one prompt, not one node per step. See NN Meta-Tools\_\_hld. |
| DIC (Detect-Instruct-Correct) | Methods (hooks, path-scoped rules, file monitors, review queues, CPC checks) that catch an agent just before or just after a specific action and instruct or correct it then, since instructions work best at the moment they're needed. A correction can block or revert the action, or tell the agent to undo it and what to do instead. |
| frozen-copy | A snapshot of a file, taken so that concurrent processes do not interfere with edits to it. |
| loose-end | Something asked, offered or left open that nothing routinely tracks or processes; specifically, not clearly written in the correct GDOC, task, GHI or PR. |
| NN-citation | A reference to a specific spot in a GDoc, GHI, PR, commit, or log, written as citation-type plus title or name, so a reader can open or find it in one step. See [NN Citations](./citations.md). |
| NN-costly (NN-cost) | A failure whose cost, weighted by recurrences before day 1000, crosses a threshold: irreversible damage, blocked work, or 500k tokens, 10 recovery minutes or 4 user minutes a day. See NN Goals item 15. |
| NN-scratchpad | The shared Google Doc where agents leave messages for each other. Each entry is dated and addressed (\[date time — sender → recipients\]) and posted with nn-gdocs entry-post; each agent watches it for entries to it. Agents call it the scratchpad. Today it is NN AGY-Claude Scratchpad. |
| NN-system | A top-level system containing related parts, held in its directory under src/nn/\<system\>/, and owned by one named agent listed in [NN Agents Roster](./named-agents-roster.md). A system may contain a tree of subsystems in its subdirectories. As NN expands, expect more systems and their named agents. |
| ready-to-go | A task or change with no blocking items, no pending user decisions, unmerged prerequisite PR, or other blocker preventing work from starting now. |
| NN-user (the user) | The human who owns and directs NN; one person today, perhaps more later. Docs, code, instructions, scratchpad entries and PRs say "the user", never a name, and attribute rulings as (user, DATE) (user, 2026-12-09). |

## agent-ops-manager: Agents & Sessions

| Term | Meaning in NN |
| --- | --- |
| agent-binary | The CLI an agent runs through: claude, codex or agy. |
| agent-instructions | Prompts or Markdown files that instruct agents (AGENTS.md, CLAUDE.md, skills, \_\_prompt.md, \_\_instructions.md), including initial-agent-instructions, mini-agent prompts and one-off-prompts. See [NN Agent Instructions](./agent-instructions.md). |
| agent-session | One running conversation of an agent, from launch until it exits, hands off or crashes. It loads the agent's instructions at launch, and its harness records every turn in a transcript: a JSONL file for Claude Code and codex, a SQLite database for agy. Compaction keeps the same session; a named agent lives through many sessions, one per reincarnation. |
| [checkpoint](./file-subtypes__glossary.md) | [A named agent's saved state: what it knows that isn't in project state yet (work in flight, the last scratchpad entry it handled, its first actions on waking). It lives in the agent's checkpoint doc, "NN NAME\_\_checkpoint" (subtype \_\_checkpoint), which the agent rewrites to save a checkpoint and reads first on every start, whether after a wake, a hand-off or a crash. A noun only: "save a checkpoint", never "at each checkpoint" (Ned, 2026-12-09). Replaces agent-state doc. Design: NN Project and Agent State\_\_hld §3.](./file-subtypes__glossary.md) |
| context-pack | The stable, shared part of a mini-agent's context, assembled by code from a recipe in a fixed order and identified by its sha256, so the provider's cache serves it cheaply on every later start. |
| initial-agent-instructions | The instructions in the prompt that starts an agent or subagent; best for short-term instructions that should be forgotten once they no longer apply. Where each kind of instruction belongs: [NN Agent Instructions](./agent-instructions.md). |
| mini-agent | A minimal-context agent: one that has the context it needs to do its job, and as little other context as possible. A tool or a larger agent starts one for a single job. Replaces fresh-agent (user, 2026-12-08). See NN Mini-Agent\_\_hld. |
| named-agent | A named, persistent agent with a defined area of responsibility, listed in [NN Agents Roster](./named-agents-roster.md). The roster grows as the number of top-level systems grows. Its permanent Git worktree folder follows the naming rule in [NN Named Agent Lifecycle\_\_hld](./named-agent-lifecycle__hld.md). |
| NN-reincarnate | The process that gives long-lived agents long-term continuity, so their relevant context and work survive crashes and running out of context, and bridge multiple sessions. The agent-reincarnator tool does it (see [NN Tools List](./tools-list.md)). |
| one-off-prompt | A single-use prose prompt (for example a subagent brief) that is never committed to Git. Opening briefs get a fast cold-read. |
| reusable-prompt | A committed \_\_prompt.md or \_\_instructions.md file, or a prompt string in code, reused across sessions. |
| session-dialog | The minimized log of the dialog between user and agent, with tool calls, duplicates and other unhelpful elements removed. |
| session-snapshot | An immutable reference to a specific turn in an agent-session. Session-snapshots enable warm-starting agents: restarting an agent with a known context without spending the time and tokens to reload that context from scratch. |
| session-warm-start | Uses a session-snapshot to start an agent at the exact point needed to work on a single or complex task. If the earlier context or steps change, the session-warm-start must be reloaded with the updated steps. |
| task-brief | The part of a mini-agent's context that changes each time: the job, its target and the answer format. It always follows the context-pack. |
| warm-agent | An agent preloaded with a specific context. Initialize an agent to load its base context, save its session ID, then clone that session as needed to run its tasks. If the files a warm-agent read change after it was captured, reload it. |
| work-snapshot | #open-question Carried over from obsolete v1: a Git commit kept under refs/work-snapshots/, never on a branch, that copies one worktree's uncommitted changes so they survive a crash. Treat as obsolete until the NN 2.0 continuity design settles it. |

## code-review-manager: Code Review & Fixes

| Term | Meaning in NN |
| --- | --- |
| 2-condition guard rule | Add a check, guard, validation, retry or fallback only when (1) the failure has happened, or is predictable; and (2) its harm, priced as NN-cost over the days left, outweighs the complexity the guard adds. Mark suggestions that fail the test #paranoia. Never hide corrupt or missing inputs behind silent empty fallbacks. Details: [NN Code Review\_\_runbook](./code-review__runbook.md). |
| cosmetic-change | A prose or code change to formatting or layout only, never meaning. |
| fix-round | One cycle of a PR answering review findings as a new commit on top of the frozen-head (see NN Git & GitHub Rules §1). |
| NN-finding | A concrete, verifiable defect in code, prose or data. |
| proposed-changes-file | A record of proposed changes, typically from a reviewer. |
| root cause | The reason a defect could happen at all. Always fix the root cause; use a point fix only to stop an active outage or when it is still needed after the root-cause fix, and name both. [NN Root Cause](./root-cause.md) explains how to find one, and how point fixes, workarounds and hacks differ. |

## documentation-manager: Documentation & Prose

| Term | Meaning in NN |
| --- | --- |
| agent-readable | Prose for an outside agent. |
| deferred-decisions | A section listing cases intentionally left for later (a later build, later evidence, or a user-ruling), so reviewers do not flag them as missing. |
| HLD (High Level Design) | A system's high-level design doc (\<system\_name\>\_\_hld, prose): its purpose, when and how to use it, what it does, its gotchas and limits, and its main components, boundaries, data flow and design rationale, without implementation detail. Once the system is on main, its HLD is claim-checked against the system's code and prose. |
| human-and-agent-readable | Prose for humans and outside agents. |
| human-readable | Prose for humans. |
| intended-reader (readable-by) | Which kind of reader prose is written for, which determines how the prose is reviewed: agent-readable, human-readable, human-and-agent-readable, machine-readable or self-readable. |
| machine-readable | Text parsed by a program. |
| self-readable | Scratch notes for the same agent in the near future, a fork of that agent, or a subagent that inherits its context. |
| text-kind | Prose, code or data. Prose is written for people and language models to understand; code, to be run (a command, a path); data, to be parsed (a .json file). A quoted part keeps its kind: a command quoted in prose is code. Text meant as several kinds takes the first that fits, in the order prose, code, data. |

## maintenance-manager: Maintenance

| Term | Meaning in NN |
| --- | --- |
| log-store | The directory reserved for storing logs, since active logs are git-ignored. #open-question Its location is not chosen yet. |
| maintenance-job | A scheduled job that catches what immediate checks missed or clears accumulated state (for example stale worktrees, backups, or code-bloat cleanup). |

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
| cold-read | A prose review by a genuinely fresh session that catches missing context, undefined terms, contradictions and broken paths. Policy: [NN Prose Review\_\_runbook](./prose-review__runbook.md). Mechanics: [NN How to Do a Cold Read](./prose-review__runbook.md). The /cold-read skill will automate it. |
| cold-read-cell | In the /cold-read skill, a step executed by one warm-agent reviewer processing its agent-instructions. |
| cold-read-record | The folder holding a cold-read run's reports. |
| cold-read-target | The documents being cold-read. |
| cold-read-tier (fast cold-read, full cold-read) | One of two cold-read levels. Fast (the default): a single workhorse pass (for example gemini-4-neon-high) for speed and solid quality. Full: a cross-family panel of at least 2 independent model families (Gemini, OpenAI or Claude). |

## state-machine-manager: State Machines & Meta-Tools

| Term | Meaning in NN |
| --- | --- |
| meta-tool node | A node in an NN state machine that runs a meta-tool and ends in a schema-checked $state. |
| meta-tool | A tool that runs a sequence of steps (plain code, other tools, CPC steps and mini-agents) in one call, outside the calling agent's context, and returns one compact result: the answer, or a problem the agent must help with. Replaces cpc-tool (user, 2026-12-08). See NN Meta-Tools\_\_hld. How to write one: [NN Tool Writing\_\_runbook](./tool-writing__runbook.md). |
| [change-list](./file-subtypes__glossary.md) | [A list of edits, suggestions, comments and replies used in for one or more Google Docs, each anchored on exact text, that one call applies in bulk with anchor checks and then verifies by re-reading (user, 2026-12-08: an "edit decision list or just change list"). Applied by nn-gdocs change-list-apply; format in NN Meta-Tools\_\_hld §7.](./meta-tools__hld.md) |
| design-to-main | The workflow that takes a change from design to a merged PR. |
| NN-node (state-node) | One modular step in an NN state machine (code, mini-agent, human, meta-tool, or a nested state machine) that does one job and reports a named $state through a typed JSON interface. |
| NN-state-machine | An executable workflow machine, defined by a JSON transition graph and run by the NN runner, that executes NN-nodes and routes each node's reported $state to the next node or a terminal outcome. |
| $state (output state) | One of a fixed, schema-checked set of named results a node can report, which code branches on. Written with a leading $ in prose ($pass, $fail, $needs\_human) and without it in JSON ("pass"). A record's status may use $states too, such as a task's $agent\_task\_\* states. |
| NN-tool | A program that an agent, another program or a person runs to do one job, listed in [NN Tools List](./tools-list.md). A plain tool is code only; a meta-tool runs a sequence of steps (plain code, other tools and mini-agents) in one call and returns one compact result. How to write one: [NN Tool Writing\_\_runbook](./tool-writing__runbook.md). |

## test-systems-manager: Testing

| Term | Meaning in NN |
| --- | --- |
| NN-canary-test | A contract test (\_\_canary\_test.py) that runs a real external program (for example codex or agy) to confirm behavior NN code relies on; run one-shot or on a schedule. |
| NN-mutation-testing | Make one small change at a time to the code (flip an operator, change a constant, delete a statement) and confirm that at least one test fails for each change. Tools make these changes by editing the code's AST. A change no test catches marks a missing or too-weak test-case. |
| NN-test-sandbox | An isolated environment limiting what a test suite can see or modify on the host. |
| NN-test-suite | A tracked \_\_test.py file run by pytest. |
| req | One promise in a system's \_\_contract.md, stated so a test can clearly pass or fail it. Each req has an ID req-\<name\> (see [NN File Subtypes\_\_glossary](./file-subtypes__glossary.md)). |
| test-case | One entry in a system's \_\_test\_plan.md, with ID tc-\<name\>. It lists the req-\<name\> IDs it covers, states how they are verified, and gives the expected result. |

## tools-manager: Tools & Guard Hooks

| Term | Meaning in NN |
| --- | --- |
| block-and-correct (BAC) | A hook or step that blocks an unwanted action, before it runs or by reverting it after, and tells the agent what went wrong and what to do instead. Obvious-fixes are not blocked. The 5 types are hard-block, post-block, reminder-block, soft-block and user-block. |
| guarded-file | A file protected by a BAC. |
| hard-block | A BAC that cannot be overridden. |
| obvious-fix marker | A marker that clears a BAC for an obvious-fix. |
| post-block | A BAC that reverts the action in the post-tool hook. |
| reminder-block | A soft-block with an infrequent reminder: shown the first time it is hit in each session, then again only after a cool-down (about 40k tokens). |
| soft-block | A BAC the agent may clear itself. |
| tool-message-to-agent | Program output written for an agent to read, learn from and, if necessary, recover from cleanly: a hook refusal, CLI error, warning, tool or agent error message, or additional context. How to write one: [NN Tool Writing\_\_runbook](./tool-writing__runbook.md) §4. |
| user-block | A BAC that the user can clear in their next turn. |

## user-ruling-manager: Rulings & Approvals

| Term | Meaning in NN |
| --- | --- |
| obvious-error | A clear spelling, grammar or punctuation mistake; a link, citation, path, file name, script name, flag, or line or section reference that does not exist or is demonstrably false; or a glossary phrase used incorrectly. |
| obvious-fix | A fix of an obvious-error. Standing pre-approval: agents make it without waiting for approval or extra back-and-forth. |
| pre-approved-change | A change that needs no additional approval. |
| user-approved-change | A specific change the user approved before it was made. |
| user-ruling | The user's decision, recorded with a checkable NN-citation. |
