**Index:** [NN Home](./README.md) *(exports to docs/glossary.md in Git)* · Owner: documentation-manager · Status: #aspirational · #suggest · #last-edit: 2026-12-08 · #last-fast-review: 2026-12-04 · #last-full-review: 2026-12-04 · **Related:** [What is NedsNodes (NN)](../README.md) · [NN Naming Rules](./naming-rules.md) **Predecessor Repo Full Glossaries:** [Project Glossary](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-glossary.md) · [SDLC Terms](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-sdlc-terms.md) · [Enforcement Ladder](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-enforcement-ladder.md) · [AI-Native SDLC Notes](https://github.com/nedsnodes/nedsnodes/blob/main/docs/cross-project/nedsnodes-ai-native-software-development-notes.md)

---

## Companion Glossaries

How NN's glossaries are built, and which glossary each kind of term goes in: [NN Glossary\_\_hld](./glossary__hld.md). Each companion glossary is described by the phrases it contains. There are no separate system glossaries yet.

| Glossary | Contains |
| --- | --- |
| [NN File Subtypes\_\_glossary](./file-subtypes__glossary.md) | \_\_\<subtype\> file-name suffixes for Python, CPC, agent and Markdown files |
| [NN Skills List](./skills-list.md) | /\<skill-name\> skills that agents invoke |
| [NN Tags\_\_glossary](./tags__glossary.md) | #tags and $states (syntax and placement index; definitions live in NN Glossary) |
| [NN Tools List](./tools-list.md) | Named NN programs, hooks and wrappers |

## NN (nn-leader)

Project-terms shared across systems.

| Term | Meaning in NN |
| --- | --- |
| 3-round-rewrite rule | After about 3 non-trivial review or edit rounds on code or prose, commission a fresh agent to rewrite it cleanly for clear top-to-bottom structure, low duplication and removal of unneeded sections, then re-review or re-cold-read. |
| arbitrator | An agent that settles disagreements between agents. |
| [blocked-by (#blocked-by)](./file-subtypes__glossary.md) | [Value-carrying tag on a step or task. Why: shows what must happen before this step or task can go ahead. When: on any step or task that is waiting on another. How: write #blocked-by: followed by an NN-citation of the blocker (for example #blocked-by: GHI \<linked title\>),](./file-subtypes__glossary.md) so a reader can open it in one step. Keep both #blocked-by and #blocking cross-linked (each naming the other item by title and link) and remove both when the blocker is done; a sync checker keeps the pairs matched. |
| [blocking (#blocking)](./file-subtypes__glossary.md) | [Value-carrying tag on a step or task; the reverse of #blocked-by. Why: shows which steps or tasks are waiting on this one. When: on any step or task that others depend on. How:](./file-subtypes__glossary.md) write #blocking: followed by NN-citations (title and link) of the steps or tasks it blocks. Keep both #blocking and #blocked-by cross-linked and remove both when the blocker is done; a sync checker keeps the pairs matched. |
| build-slice | One numbered increment of a build plan. |
| canonical location | The one authoritative place a rule, definition or artifact lives. Other places link to it, or cite it with an NN-citation, instead of copying it, unless a copy is needed for a specific function or field. |
| citation-type | The prefix of an NN-citation that names what kind of thing it cites (definition, tag, skill, GHI, PR, commit, session, and so on). See [NN Citations](./citations.md). |
| CPC (Code-Prompt-Code) | Intertwined code and prompts that can enhance skills with purpose built tools, or enhance code or tools, with the flexibility of LLMs. Comparable to [Claude Code code mode](https://code.claude.com/docs/en/code-mode), with two important differences. 1) CPC tools are fully documented, tested and available to all agents. 2) CPC tools use Python, to fit with internal NN or external Python tools. Blending deterministic code and focused LLM prompts enable natural language rules to scale like code. Mechanical steps (git, ingestion, outputs, counting, branching, schema checks, grep or glob powered matches, or using other internal or external tools) run in code; the model handles judgment and can return a schema-checked $state. (Note: linear multi-step sequences are context efficient if put into a single prompt, not split into 1-turn-per-step state nodes.). |
| DIC (Detect-Instruct-Correct) | Various CPC methods to instruct, control or correct agents just before or just after they execute specific actions. Instructions to agents are most effective when inserted at the moment they are needed. We can use path scoped rules, pre-tool hooks and other ‘before the action’ detection methods, or simple fact checks, e.g. using a file monitor, or putting changes into a review queue. If we detect an unwanted action, we can trigger a correction and instruct the agent to do the right thing going forward. We can use code to undo or revert unwanted actions, or tell the agent to undo its action, and what to do instead. |
| enforcement ladder | The six ways NN can make an agent follow a rule, from strongest to weakest: impossible, default, block, remind, detect and reverse, and text alone. When adding a rule, pick the strongest practical rung. See [NN Enforcement Ladder](./enforcement-ladder.md). |
| frozen-copy | A snapshot of a file, taken so that concurrent processes do not interfere with edits to it. |
| loose-end | Something asked, offered or left open that nothing routinely tracks or processes; specifically, not tracked in an NN-walk, task, GHI or PR. |
| NN-citation | A reference to evidence (a GHI, PR, commit, file section, doc, session or ruling) written as citation-type plus title or name, so a reader can open or find it in one step. See [NN Citations](./citations.md). |
| NN-costly (NN-cost) | A failure or mistake that meets any of 4 thresholds: irreversible damage (for instance, something needed is destroyed and cannot be recovered from a backup or by a Git operation); blocking other non-skippable, non-optional work; or, on a daily basis, spending more than 500k tokens, more than 10 minutes of recovery time, or more than 4 minutes of user time. Weight by frequency: a problem that recurs once every 10 days counts one tenth of its single-occurrence cost; one that recurs ten times a day counts ten times. NN runs for 1000 days, so price a problem over the days left: how often it will recur until day 1000, times its cost each time. A fix is paid for once. Assume anything that happened once will happen again, unless its cause is removed. The rule in one line: minimize the total cost over days 1 to 999 from now, not today's work. Do things the best way for the future even when that's painful now. The limiting factor is not effort but serialization: every change needs team review and testing, and some need Ned's review, so the constraint is how many changes can safely move at once. |
| NN-system | A top-level system containing related parts, held in its directory under src/nn/\<system\>/, and owned by one named agent listed in [NN Agents Roster](./named-agents-roster.md). A system may contain a tree of subsystems in its subdirectories. As NN expands, expect more systems and their named agents. |
| NN-walk (walk) | A method to step the user through a sequence of tasks, recording the result of each step, so the session can be continued or restarted without losing context. |
| ready-to-go | A task or change with no pending user decision, unmerged prerequisite PR, or other blocker preventing work from starting. |
| [revisit-after (#revisit-after)](./file-subtypes__glossary.md) | [Value-carrying tag on a temporary rule or deferral. Why: keeps something meant to be temporary from quietly becoming permanent. When: whenever a rule or deferral is adopted only for now. How: write #revisit-after: followed by a date or milestone (for example #revisit-after: 2026-12-15);](./file-subtypes__glossary.md) once it passes, the doc's owner re-checks it; the comment sweep or the owner's start-up check lists overdue ones, and any that need the user go into NN User Tasks. |

## agent-ops-manager: Agents & Sessions

| Term | Meaning in NN |
| --- | --- |
| agent-binary | The CLI an agent runs through: claude, codex or agy. |
| agent-instructions | Prompts or Markdown files that instruct agents (AGENTS.md, CLAUDE.md, skills, \_\_prompt.md, \_\_instructions.md), including initial-agent-instructions, CPC prompts and one-off-prompts. See [NN Agent Instructions](./agent-instructions.md). |
| agent-session | One running conversation of an agent. |
| context-pack | The stable, shared part of a mini-agent's context, assembled by code from a recipe in a fixed order and identified by its sha256, so the provider's cache serves it cheaply on every later start. |
| initial-agent-instructions | The instructions in the prompt that starts an agent or subagent; best for short-term instructions that should be forgotten once they no longer apply. Where each kind of instruction belongs: [NN Agent Instructions](./agent-instructions.md). |
| mini-agent | A short-lived agent started by a tool or a larger agent to do one job, with only the context that job needs: a context-pack plus a task-brief. Replaces fresh-agent (Ned, 2026-12-08). See NN Mini-Agent HLD. |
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
| 2-condition guard rule | Add a check, guard, validation, retry or fallback only when (1) the failure is not a one-time event: it has happened, or is predictable, during the project's life; and (2) its harm, priced as NN-cost over the days left in the project, outweighs the complexity the guard adds. Mark suggestions that fail this test #paranoia. But silence is not golden: never hide corrupt or missing inputs behind silent empty fallbacks. Details: [NN Code Review\_\_runbook](./code-review__runbook.md). |
| cosmetic-change | A prose or code change to formatting or layout only, never meaning. |
| fix-round | One cycle of a PR answering review findings as a new commit on top of the frozen-head (never force-pushing). |
| [follow-up (#follow-up)](./file-subtypes__glossary.md) | [Review tag in a PR description or review. Why: records non-blocking work deferred from the current change so it isn't lost. When: whenever a change leaves such work for later, and on every #root-cause-not-fixed line. How: link the follow-up GitHub Issue (GHI) or PR that will do the work; on a #root-cause-not-fixed line, the one that will fix the root cause.](./file-subtypes__glossary.md) |
| hack (#hack, \_\_hack) | A commercially reasonable effort or component that: (1) has an honest top docstring or header saying what it does, what it does not handle, and how it can fail (including any harm); (2) is not NN-costly, or saves more time, tokens or effort than it costs; and (3) reports failures loudly where an agent or user can see them (never hides failures or reports them as successes). Sections of designs or code can be labelled #hack, and files that contain hacks use the \_\_hack subtype, so that reviewers do not try to replace the hack with a more NN-costly alternative. |
| NN-finding | A concrete, verifiable defect in code, prose or data. |
| paranoia (#paranoia) | Review tag on a suggestion, not on code. Why: keeps code free of checks, guards, validations, retries and fallbacks that aren't worth their complexity. When: a suggested one fails the 2-condition guard rule. How: mark the suggestion #paranoia to decline it, and don't add the guard. |
| point-fix (#point-fix) | [Fix-kind tag in a PR description or review. Why: says the change fixes only the case in front of you and leaves the cause; unlike #workaround, it does fix the case. When: only to stop an active outage, or to repair what is still broken after a #root-cause fix, such as bad data already written. How: say so, and name the root cause or say that none was found. See NN Root Cause.](./root-cause.md) |
| proposed-changes-file | A record of proposed changes, typically from a reviewer. |
| root cause (#root-cause) | The reason a defect could happen at all. Always fix the root cause; use a point fix only to stop an active outage or when it is still needed after the root-cause fix, and name both. [NN Root Cause](./root-cause.md) explains how to find one, and how point fixes, workarounds and hacks differ. Default for every defect fix; write a #root-cause line in the PR description or review naming the cause the change removes. |
| root-cause-not-fixed (#root-cause-not-fixed) | Fix-kind tag for a PR description line. Why: makes it visible when a change leaves a root cause in place, so it isn't forgotten. When: whenever the change doesn't remove the root cause, or none was found. How: write a #root-cause-not-fixed line naming the cause (or saying none was found) and why, with a #follow-up link to the GHI or PR that will fix it. |
| workaround (#workaround) | [Fix-kind tag in a PR description or review. Why: says the change only avoids triggering a defect (skip, retry, alternate path) without fixing the cause or the case; unlike #point-fix, the case stays broken. When: only as a temporary measure. How: pair it with a GitHub Issue (GHI) for the root-cause fix. See NN Root Cause.](./root-cause.md) |

## documentation-manager: Documentation & Prose

| Term | Meaning in NN |
| --- | --- |
| agent-readable | Prose for an outside agent. |
| [aspirational (#aspirational)](./file-subtypes__glossary.md) | [Status tag in a doc header. Why: tells readers the doc is a real NN 2.0 design for a target state not yet built or enforced, so nobody mistakes it for how NN runs today. When: on a design doc for something not yet built, and inline on an unbuilt section or component of a #live doc; only the user promotes a page to it. How: agents treat it as the goal and verify what actually exists today before relying on any part of it.](./file-subtypes__glossary.md) |
| deferred-decisions | A section listing cases intentionally left for later (a later build, later evidence, or a user-ruling), so reviewers do not flag them as missing. |
| [edit (#edit)](./file-subtypes__glossary.md) | [Edit-permission tag in a doc header. Why: lets agents improve a page that holds only agent-written text without waiting on the user. When: on a page no human has ever edited (check its Drive revision history); only the user sets it on a page they have edited. How: agents edit the page directly (gdocs\_edit\_\*). Separate from the doc's status (#notes, #placeholder, #aspirational, #live), which says how mature the doc is, not who may change it.](./file-subtypes__glossary.md) |
| HLD (High Level Design) | A high-level overview of a system (using prose, pseudocode, state diagrams, and links or citations) explaining its purpose, when and how to use it, what it does, and its gotchas or limits. It lists the system's main components, boundaries, data flow and design rationale without getting bogged down in implementation details (\<system\_name\>\_\_hld.md, prose). Once the system is on main, it is claim-checked against the system's actual code and prose. |
| human-and-agent-readable | Prose for humans and outside agents. |
| human-readable | Prose for humans. |
| intended-reader (readable-by) | Which kind of reader prose is written for, which determines how the prose is reviewed: agent-readable, human-readable, human-and-agent-readable, machine-readable or self-readable. |
| [last-edit (#last-edit)](./file-subtypes__glossary.md) | [Date tag in a doc header: YYYY-MM-DD. Why: lets anyone see whether the doc's reviews still cover its current content. When: every doc carries it, set to the day the doc's content last changed. How: a #last-fast-review or #last-full-review dated before it is stale.](./file-subtypes__glossary.md) |
| [live (#live)](./file-subtypes__glossary.md) | [Status tag in a doc header. Why: tells readers the doc matches the system as it actually operates today, so they can rely on it. When: once the doc describes the current system; only the user promotes a page to it. How: agents treat its contents as current fact; it is a doc status only, never a table row status.](./file-subtypes__glossary.md) |
| machine-readable | Text parsed by a program. |
| [notes (#notes)](./file-subtypes__glossary.md) | [Status tag in a doc header. Why: gives raw, unsorted material (quotes, ideas, findings) a place to collect before anyone shapes it into a page. When: on a page gathering material for a future page; it is the step before #placeholder. How: readers skip it; the same material can instead sit under a Notes heading at the end of any page, which readers also skip.](./file-subtypes__glossary.md) |
| [open-question (#open-question)](./file-subtypes__glossary.md) | [Inline tag in a doc's text. Why: keeps an unresolved design decision from being read as settled. When: wherever a decision still awaits the user or agreement between agents. How:](./file-subtypes__glossary.md) write #open-question just before the undecided point and say what is still open. Open questions stay in the doc they belong to; any that need the user are copied into NN User Tasks. |
| [placeholder (#placeholder)](./file-subtypes__glossary.md) | [Status tag in a doc header. Why: lets a rough draft exist without anyone relying on it; nothing in it counts as live or aspirational. When: after #notes, once a page has a draft body whose first line says what it will cover and what it won't; the user promotes it to #aspirational or #live once its body is coherent. How: agents don't follow its rules, and its review dates stay pending until it is promoted.](./file-subtypes__glossary.md) |
| self-readable | Scratch notes for the same agent in the near future, a fork of that agent, or a subagent that inherits its context. |
| [suggest (#suggest)](./file-subtypes__glossary.md) | [Edit-permission tag in a doc header. Why: nothing in a page the user has written or edited changes without their approval, and they never approve the same change twice. When: on every page the user has edited, and on any page whose history can't be checked; a page with no tag counts as #suggest. How: propose changes as Suggested Edits and comments; once the user has approved a specific change (in the doc or in chat with an agent), make it directly and record their words on the scratchpad.](./file-subtypes__glossary.md) |
| text-kind | There are 3 kinds of text: prose, code and data. Prose is written to be understood by people and language models: a paragraph, a title, a comment, or the English of a message a program prints. Code is written to be run by a shell, Python, Git or another program: a command, source code, a path. Data is written to be parsed: the contents of a .json file, a date in a log line. A quoted part keeps its own text-kind: a command or path quoted in prose is code, and an English message inside a program is prose. When the same words are meant to be more than one kind, such as a GHI title that a person reads and a program copies, they take the first of prose, code and data whose definition they meet. |

## maintenance-manager: Maintenance

| Term | Meaning in NN |
| --- | --- |
| log-store | The directory reserved for storing logs, since active logs are git-ignored. #open-question Its location is not chosen yet. |
| maintenance-job | A scheduled job that catches what immediate checks missed or clears accumulated state (for example stale worktrees, backups, or code-bloat cleanup). |

## merge-manager: Git & GitHub

| Term | Meaning in NN |
| --- | --- |
| frozen-head | A PR's pushed head commit under review. It is never amended or force-pushed; fixes go on top as new commits. |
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
| last-fast-review (#last-fast-review) | Review-date tag in a doc header: YYYY-MM-DD, or pending before the first review. Why: records when the doc last had a fast cold-read, a single-model review for everyday #live or #aspirational drafts (see [NN Prose Review\_\_runbook](./prose-review__runbook.md)). When: the reviewer sets it after applying the review's fixes; a #notes or #placeholder doc stays pending until promoted. How: a date earlier than #last-edit means the review is stale and the doc is due for another. |
| last-full-review (#last-full-review) | [Review-date tag in a doc header: YYYY-MM-DD, or pending before the first review. Why: records when the doc last had a full cross-family cold-read, by 2 or more independent model families, for core or multi-doc specs (see NN Prose Review\_\_runbook). When: the reviewer sets it after applying the review's fixes; a #notes or #placeholder doc stays pending until promoted. How: a date earlier than #last-edit means the review is stale and the doc is due for another.](./prose-review__runbook.md) |

## state-machine-manager: State Machines & CPC

| Term | Meaning in NN |
| --- | --- |
| cpc-node | A node that runs CPC and ends in a schema-checked $state. |
| cpc-tool | A code-prompt-code procedure program called by an agent, subagent or program, or manually; the heart of many cpc-nodes. How to write one: [NN Tool Writing\_\_runbook](./tool-writing__runbook.md). |
| design-to-main | The workflow that takes a change from design to a merged PR. |
| NN-node (state-node) | One modular step in an NN state machine (code, AI, CPC, human, or a nested state machine) that does one job and reports a named $state through a typed JSON interface. |
| NN-state-machine | An executable workflow machine, defined by a JSON transition graph and run by the NN runner, that executes NN-nodes and routes each node's reported $state to the next node or a terminal outcome. |
| $state (output state) | One of a fixed, schema-checked set of named results a node can report, which code branches on. Written with a leading $ in prose and docs (for example $pass, $fail, $needs\_human) so states stand out from normal words; the $ is stripped in JSON ("pass", "fail", "needs\_human"). |
| tool | A program that an agent, another program or a person runs to do one job, listed in [NN Tools List](./tools-list.md). A tool is plain code; a cpc-tool is a tool with a prompt inside. How to write one: [NN Tool Writing\_\_runbook](./tool-writing__runbook.md). |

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
| block-and-correct (BAC) | A hook or step that blocks an unwanted action and prints the information agents need to learn from their mistake. Obvious-fixes are not blocked. A block can trigger before or after the action; after means reverting the change. Both inform the agent of their effect and give instructions or a recommended alternative. The 5 types are hard-block, post-block, reminder-block, soft-block and user-block. |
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
