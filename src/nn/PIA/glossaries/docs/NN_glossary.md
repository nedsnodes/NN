Index: [NN\_\_AA](../../../../../docs/README.md) (this doc exports to docs/glossary.md) · Owner: information\_architecture\_manager · Status: #live · #suggest · #last-edit: 2026-12-22 · #last-fast-review: pending · #last-full-review: pending · #last\_user\_approval: 2026-12-22

Related: [naming\_rules](../../../../../docs/naming-rules.md) · [glossaries\_\_AA](../glossaries__AA.md) · [tools\_\_list](../../../../../docs/tools-list.md) · [skills\_\_list](../../../../../docs/skills-list.md)

---

This is NN's vocabulary for new docs and new code, including terms we don't use yet. Use these terms rather than inventing new ones. [naming\_rules](../../../../../docs/naming-rules.md) explains how they are written, including the #, $, \_\_ and NN\_ in front of them.

Each term has one row, listing every way it is written. Read the Shared section and your own system's section, and look up other words when you meet them.

## Shared

| **Term** | **Meaning** |
| --- | --- |
| `any_of` | Any number of these can apply. Marks a group of terms and lists its members. |
| `one_of` | Exactly one of these applies. Marks a group of terms and lists its members, with the default if there is one. |
| `NN_tag` | A word starting with # that marks a doc, section or item so people and tools can find it. Some take a value: `#last_edit`: 2026-12-22. |
| `NN_state` | The named result a step reports, starting with $, which decides what happens next. JSON leaves out the $. `one_of`: `$pass`, `$fail`, `$needs_human`, `$no_answer`, `$timed_out`. A step may add its own. No default. |
| `NN_subtype` | The ending after a double underscore in a file or doc name, saying what kind of file it is. It can also name a section of an `__AA` page. |
| `__AA` | All About: a system's top page. What it is, how to use it, its limits, its parts and why it is built that way. Cold read: full. |
| `canonical_location` | The one place where a rule, definition or file is kept. Other places link to it. |
| `CPC` | Code-prompt-code: a step that alternates code and focused prompts. Code does the mechanical work, and the model only makes judgments. |
| `build_slice` | One numbered step of a build plan, small enough to build, review and merge by itself. |
| `NN_citation` | A pointer to an exact spot in a doc, issue, PR, commit or log, precise enough to find in one step. |
| `citation_type` | The first part of an `NN_citation`, naming what it points to: a doc, issue, PR, commit, session and so on. |
| `frozen_copy` | A copy of a file taken so that changes to the original can't disturb work in progress. |
| `NN_cost` | Minutes humans will spend, plus agent tokens divided by 10 million, over 1000 days. |
| `NN_savings` | Minutes humans will save, plus agent tokens saved divided by 10 million, over 1000 days. |
| `NN_value` | `NN_savings` minus `NN_cost`. Something that happens every 10 days counts 100 times over 1000 days. |
| `NN_deferred`, `#deferred`, `__deferred` | A decision, question or case left for later on purpose, so reviewers don't report it as missing. Cold read for `__deferred` files: fast. |
| `loose_end` | Something asked, offered or left open that nobody is tracking: it is in no task, issue, PR or doc. |
| `NN_scratchpad` | The shared Google Doc where agents leave each other dated, addressed messages. |
| `NN_system` | A major part of NN, with its own directory, all-about page and owning agent. It may contain smaller systems. |
| `ready_to_go`, `#ready_to_go` | Nothing is blocking this: no open decision, unmerged PR or other obstacle. |
| `three_round_rewrite` | After 3 rounds of real edits, have the text or code rewritten cleanly, then review it again. |

## agent\_systems

| **Term** | **Meaning** |
| --- | --- |
| `agent_binary` | The program an agent runs in: claude, codex or agy. |
| `arbitrator_agent` | An agent that settles disagreements between other agents. |
| `agent_instructions` | Any text that tells agents what to do: AGENTS.md, skills, prompts and instruction files. |
| `agent_session` | One running conversation of an agent, from launch until it exits, hands off or crashes. Compaction doesn't end it. |
| `initial_agent_instructions` | The instructions an agent is started with. |
| `__instructions` | A file of instructions an agent loads when it starts. Cold read: full. |
| `mini_agent` | An agent given one job and only the context and tools that job needs. |
| `named_agent` | A lasting agent that owns an area of NN and is listed in the agents roster. |
| `NN_reincarnate` | Replace a named agent with a fresh one: the old one writes a handoff, stops, and the new one starts from it. |
| `NN_handoff`, `__handoff` | What a retiring agent writes so its successor can carry on its work. Cold read for `__handoff` files: fast. |
| `one_off_prompt` | A prompt used once. |
| `reusable_prompt`, `__prompt` | A prompt kept in a file or in code and used many times. Cold read for `__prompt` files: full. |
| `task_brief` | The part of an agent's instructions that describes this one job. It comes last. |
| `session_dialog` | The conversation between user and agent, with tool calls and repetition removed. |
| `warm_start` | Start an agent from a copy of a saved session that has already read everything the job needs. When any of those files changes, rebuild the saved session. |
| `__agent_setup` | A JSON file with an agent's model, effort, context files, tools and time limit. |
| `__path_scoped_rules` | Rules Claude Code loads when an agent opens or edits certain files. Cold read: full. |
| `__skills` | The master copy of a system's skills. Cold read: full. |

## code\_review

| **Term** | **Meaning** |
| --- | --- |
| `NN_finding` | A specific defect in code, prose or data that someone else can confirm. |
| `false_report_of_success` | Something failed but reported that it worked. |
| `defect_already_on_main` | A defect that was there before the change being reviewed, so the change didn't cause it. |
| `fix_round` | One commit, or set of commits, answering a review's findings. |
| `frozen_head` | A PR's latest commit once review has started. Fixes go on top of it. |
| `head_commit` | The newest commit on a branch. |
| `hand_merge` | Merging main into a PR branch and settling the conflicts by hand, changing nothing else. |
| `topic_branch` | A branch made from main for one task. |
| `subagent_worktree` | A temporary working folder for a subagent that edits files while its parent works. Named agents use one lasting worktree, with a new branch for each task. |
| `GHI` | An issue on GitHub that records a bug, task or design item. |
| `root_cause`, `#root_cause` | The underlying reason something went wrong. The tag names the cause a change removes. `any_of` `fix_kind`. |
| `#root_cause_not_fixed` | Names a cause this change leaves in place, and why. `any_of` `fix_kind`. |
| `#point_fix` | Fixes only the case at hand, not its cause. `any_of` `fix_kind`. |
| `#workaround` | Avoids the problem without fixing the case or its cause. Temporary. `any_of` `fix_kind`. |
| `fix_kind` | What a fix does about the cause. `any_of`: `#root_cause`, `#root_cause_not_fixed`, `#point_fix`, `#workaround`. |
| `#hack` | Kept simple on purpose, with its gaps and limits listed, so reviewers don't report them. |
| `#paranoia` | Turns down a suggested check, retry or fallback that isn't worth its cost. |
| `#follow_up` | Work to do after this change, and when. |
| `#blocked_by` | Can't proceed until the named item is done. |
| `#blocking` | The named item is waiting for this one. |

## information\_architecture

| **Term** | **Meaning** |
| --- | --- |
| `NN_IA` | Information architecture: how NN's written information is organized, worded, reviewed and kept up to date. |
| `text_kind` | What kind of text this is. `one_of`: prose (for people and models to understand), code (to run), data (to parse). No default. |
| `change_list` | A list of edits, suggestions and comments that one command applies to Google Docs together. |
| `#edit` | Agents may edit this doc directly. `one_of` `edit_permission`. |
| `#suggest` | Agents may only suggest changes or comment. `one_of` `edit_permission`. |
| `edit_permission` | How agents may change a doc. `one_of`: `#edit`, `#suggest`. Default: `#edit`. |
| `#live` | The user approved it, and most of what it describes is running. `one_of` `doc_readiness`. |
| `#aspirational` | The user approved it, but only some of what it describes is running. `one_of` `doc_readiness`. |
| `#raw` | Written, but the user hasn't approved it. Don't rely on it. `one_of` `doc_readiness`. |
| `#placeholder` | Says what should go here, but it isn't written yet. `one_of` `doc_readiness`. |
| `doc_readiness` | How far along a doc or item is, most ready first. `one_of`: `#live`, `#aspirational`, `#raw`, `#placeholder`. Default: `#raw`. |
| `#stable` | Changes slowly enough to deserve careful review. `one_of` `doc_stability`. |
| `#unstable` | Changes too often for careful review, like a task list. `one_of` `doc_stability`. |
| `#dynamic` | Changes constantly, like a log. Not reviewed or kept in Git. `one_of` `doc_stability`. |
| `#one_shot` | Used once, then thrown away. `one_of` `doc_stability`. |
| `doc_stability` | How often a doc changes, which decides how carefully it is reviewed. `one_of`: `#stable`, `#unstable`, `#dynamic`, `#one_shot`. Default: `#stable`. |
| `#last_edit` | The date of the last edit. |
| `#last_user_approval` | The date the user last approved it, or "pending". Set only when the user says "approved". Edits that are PAC don't count as changes since then. |
| `#revisit_after` | Look at this again after the date or event given. |
| `#last_checked` | The date someone last checked a `#revisit_after` item. |
| `__best_practices` | How to use a system well, and what to avoid. Cold read: full. |
| `__candidate` | A proposed replacement waiting for approval. Cold read: none. |
| `__glossary` | A list of terms and their meanings. Cold read: full. |
| `__HLD` | High-level design: what a system is made of and why it is built that way. Cold read: full. |
| `__list` | A list that agents or tools use exactly as written. Cold read: fast. |
| `__notes` | Notes kept for reference. Cold read: fast. |
| `__rulings` | The user's decisions about a system. Cold read: fast. |
| `__runbook` | Steps to follow for a job, and when to use them. Cold read: full. |

## Prose Review (part of information\_architecture)

| **Term** | **Meaning** |
| --- | --- |
| `cold_read`, `__cold_read` | A review by a reader who sees the text for the first time, to find what is unclear, missing or contradictory. The file holds the reader's report. Cold read for `__cold_read` files: none. |
| `cold_read_tier` | How thorough a cold read is. `one_of`: fast (one quick pass), full (at least two companies' models). Default: fast. |
| `cold_read_target` | The text being cold-read. |
| `cold_read_record` | The folder that keeps the reports from one cold read. |
| `cold_read_cell` | One reviewer in a cold read: one mini-agent with one prompt, looking for one kind of problem. |
| `#last_fast_review` | The date of the last fast cold read, or "pending". |
| `#last_full_review` | The date of the last full cold read, or "pending". |
| `intended_reader` | Who the text is written for. Writers and reviewers both work from it. `one_of`: `#human_readable`, `#agent_only_readable`, `#human_and_agent_readable`, `#machine_readable`, `#self_readable`. No default. |
| `#human_readable` | Written for people. `one_of` `intended_reader`. |
| `#agent_only_readable` | Written for agents, not people. `one_of` `intended_reader`. |
| `#human_and_agent_readable` | Written for both. `one_of` `intended_reader`. |
| `#machine_readable` | Read by a program. `one_of` `intended_reader`. |
| `#self_readable` | Scratch notes the writer keeps for its own use. `one_of` `intended_reader`. |
| `#zero_context` | The reader knows nothing about NN, like the public or an outside agent. `one_of` `reader_context`. |
| `#minimal_context` | The reader is a mini-agent and knows only what it was given for its job. `one_of` `reader_context`. |
| `#normal_context` | The reader is a named agent and knows NN. `one_of` `reader_context`. |
| `reader_context` | How much the reader already knows about NN. Writers and reviewers both work from it. `one_of`: `#normal_context`, `#minimal_context`, `#zero_context`. Default: `#normal_context`. |

## operations

| **Term** | **Meaning** |
| --- | --- |
| `log_store` | The directory where logs are kept, outside Git. |
| `maintenance_job` | A scheduled job that cleans up, or catches what earlier checks missed. |

## test\_systems

| **Term** | **Meaning** |
| --- | --- |
| `__test` | A Python file of tests that run by default. |
| `test_suite` | All the tests for one project or system, run together. NN has its own, and so will each project NN builds. |
| `canary_test`, `__canary_test` | A test that runs a real outside program, to confirm it still behaves as our code expects. Not run by default. |
| `mutation_testing` | Making small deliberate errors in the code to see whether the tests catch them. |
| `test_sandbox` | A closed-off environment that limits what tests can see or change. |
| `__contract` | The list of everything a system promises to do. Cold read: full. |
| `test_req` | One promise in a contract, written so a test can clearly pass or fail it. |
| `__test_plan` | How a system is tested, with all of its test cases. Cold read: full. |
| `test_case` | One entry in a test plan: what it tests, how, and the expected result. |

## tools

| **Term** | **Meaning** |
| --- | --- |
| `NN_tool` | A program built to NN's tool rules, for agents or people to run. |
| `meta_tool` | One tool that does a whole job by combining code for the mechanical steps with mini-agents for the judgment. |
| `state_machine`, `__state_machine` | A workflow written as steps and the paths between them. The JSON file defines it. |
| `NN_node` | One step in a state machine. It does one job and reports a state. |
| `meta_tool_node` | A step in a state machine that runs a `meta_tool`. |
| `$pass` | The step succeeded. |
| `$fail` | The step ran and the answer was no. |
| `$needs_human` | A person has to decide. |
| `$no_answer` | The step ran but gave no usable result. |
| `$timed_out` | The step ran out of time. |
| `design_to_main` | The workflow that takes a design through code, review and tests to a merge into main. |
| `code_to_design` | The workflow that reads code and writes the design it implies. |
| `IBIR`, `__IBIR` | Intercept, Block, Instruct, Retry: stop an agent's action before it happens, give it the rule, and let it try again. It can miss cases. Cold read for `__IBIR` files: full. |
| `WCRC`, `__WCRC` | Watch, Check, Revert, Correct: notice a change after it happens, undo it if it breaks a rule, and redo it properly. More reliable than `IBIR`. Cold read for `__WCRC` files: full. |
| `guarded_file` | A file protected by `IBIR`. |
| `hard_block` | A block nobody can override. `one_of` `pre_tool_block`. |
| `user_block` | A block only the user can clear. `one_of` `pre_tool_block`. |
| `soft_block` | A block the agent can clear itself. `one_of` `pre_tool_block`. |
| `reminder_block` | A block that only reminds: it shows once, then not again for a while. `one_of` `pre_tool_block`. |
| `pre_tool_block` | Ways to stop an agent's action before it happens. `one_of`: `hard_block`, `user_block`, `soft_block`, `reminder_block`. No default. |
| `post_block` | Undoes an action just after it happens. |
| `tool_message_to_agent` | Text a tool writes for an agent to act on, such as an error or a refusal. |
| `__cli` | A Python file that runs as a command. |
| `__shared` | A Python file of code that several files in a system use. |
| `__schema` | A JSON file that defines what valid data looks like. |

## user\_experience

| **Term** | **Meaning** |
| --- | --- |
| `user_ruling` | A decision the user made, recorded with a pointer to where they made it. |
| `user_approved_change` | A specific change the user approved. `any_of` `PAC`. |
| `PAC`, `#PAC` | Pre-approved changes, which need no further approval. `any_of`: `user_approved_change`, `trivial_change`, `cosmetic_change`, `obvious_fix`. The tag marks a change as one of these. |
| `trivial_change` | A change to a single line. `any_of` `PAC`. |
| `cosmetic_change` | A change to formatting or layout, never to meaning. `any_of` `PAC`. |
| `obvious_error` | A clear mistake anyone would agree on: a typo, a broken link, a wrong file name. |
| `obvious_fix` | A fix of an `obvious_error`. `any_of` `PAC`. |
