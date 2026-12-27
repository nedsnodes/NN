Parent: [glossaries\_\_AA](../glossaries__AA.md) · Exports To: src/nn/pinfo/glossaries/docs/NN\_glossary.md · Owner: pinfo\_manager · Status: #live · #suggest · #last\_edit: 2026-12-27T19:33Z · #last\_fast\_review: 2026-12-27T10:22Z · #last\_full\_review: 2026-12-24T19:29Z · #last\_user\_approval: 2026-12-24T23:42Z

Related: [naming\_\_AA](../../naming__AA.md) · [glossaries\_\_AA](../glossaries__AA.md) · [tools\_\_list](../../../tools/tools__list.md) · [skills\_\_list](../../../tools/skills__list.md)

---

This is NN's vocabulary for new docs and new code, including terms we don't use yet. Use these terms rather than inventing new ones. [naming\_\_AA](../../naming__AA.md) explains how they are written, including the #, $, \_\_ and NN\_ in front of them.

Each term has one row, listing every way it is written. The rows are in alphabetical order, ignoring #, $ and \_\_. Read the Common section and your own subsystem's section, and look up other words when you meet them.

## Common

| **Term** | **Meaning** |
| --- | --- |
| `__AA` | All About: a subsystem's top page. Read it to use the subsystem: it says what the subsystem is for, how to use it and what its limits are. How it works, and why, is in its `__HLD`. |
| `any_of` | Any number of these can apply. Marks a group of terms and lists its members. In a member's own row, `any_of` GROUP names the group it belongs to. |
| `#archived` | No longer used, and kept only as a record. Don't follow it, whatever other tags it has. |
| `#aspirational` | The user approved it, but only some or none of what it describes is running. `one_of` `doc_readiness`. |
| `build_slice` | One numbered step of a build plan, small enough to build, review and merge by itself. |
| `canonical_location` | The one place where a rule, definition or file is kept. Other places link to it. [pinfo\_\_runbook](../../docs/pinfo__runbook.md) says which place that is. If it still isn't clear, ask documentation\_expert, the agent that has read our docs. |
| `citation_type` | The first part of an `NN_citation`, naming the kind of source it points to, such as a doc, issue, PR, commit or session. Other kinds are allowed. |
| `cold_read, __cold_read` | A review by a reader who sees the text for the first time, to find what is unclear, missing or contradictory. A `__cold_read` file holds the reader's report, and isn't cold-read itself. |
| `cold_read_tier` | How thorough a cold read is, most thorough first. `ordered_one_of`: full (at least two companies' models), fast (one quick pass), none (this kind of file isn't cold-read). Default: fast. [prose\_review\_\_AA](../../prose_review/prose_review__AA.md), step 2, says which kinds get which. |
| `cosmetic_change, #cosmetic_change` | A change to formatting or layout, never to meaning. `any_of` `PAC`. |
| `CPC, __CPC` | Code-prompt-code: a prompt or skill turned into code plus focused prompts. Code does the mechanical work, and the model only makes judgments. Its steps form a state machine, however simple. It replaces instructions an agent would follow; a `meta_tool` replaces tool calls. A `__CPC` file is its main Python file. |
| `CPC_node` | An `NN_node` of a `CPC` or a `smart_meta_tool`, in which code runs one focused prompt and checks the answer. |
| `doc_readiness` | How far along a doc or item is, most ready first. `ordered_one_of`: `#live`, `#aspirational`, `#raw`, `#placeholder`. Default: `#raw`. |
| `#edit` | Agents may edit this doc directly. `one_of` `edit_permission`. |
| `edit_permission` | How agents may change a doc. `one_of`: `#edit`, `#suggest`. Default: `#edit`. |
| `#live` | The user approved it, and most of what it describes is running. `one_of` `doc_readiness`. |
| `loose_end` | Something asked, offered or left open that nobody is tracking: it is in no task, issue, PR or doc. |
| `NN` | NedsNodes, this project. NN\_ in front of a term marks it as ours. |
| `NN_citation` | Evidence that a reader can find and check in one step. It names the source, such as a file, doc, issue, PR, commit, session or log. When it is about what the source says, it also gives a short exact quote, which shows the spot and can be checked. |
| `NN_cost` | Minutes humans will spend, plus agent tokens divided by 10 million, over 1000 days. Counts only the ongoing cost, not the one-time cost of building the change. |
| `NN_deferred, #deferred, __deferred` | A decision, question or case left for later on purpose, so reviewers don't report it as missing. |
| `NN_savings` | Minutes humans will save, plus agent tokens saved divided by 10 million, over 1000 days. |
| `NN_scratchpad` | The shared Google Doc where agents used to leave each other messages. It stays as a record: nobody watches it, so don't post there. |
| `NN_state` | The named result a step reports, starting with $, which decides what happens next. JSON leaves out the $. `one_of`: `$pass`, `$fail`, `$blocked`, `$needs_human`, `$no_answer`, `$timed_out`. A step may add its own. No default. |
| `NN_subsystem` | A part of NN, large or small, with a manager. Most have their own directory and all-about page. It may contain smaller subsystems. |
| `NN_subtype` | The ending after a double underscore in a file or doc name, saying what kind of file it is. It can also name a section of an `__AA` page. |
| `NN_tag` | A word starting with # that marks a doc, section or item so people and tools can find it. Some take a value: `#last_edit`: 2026-12-24T15:36Z. |
| `NN_value` | `NN_savings` minus `NN_cost`. Something that happens every 10 days counts 100 times over 1000 days. |
| `obvious_error` | A clear mistake anyone would agree on: a typo, a broken link, a wrong file name. |
| `obvious_fix, #obvious_fix` | A fix of an `obvious_error`. `any_of` `PAC`. |
| `one_of` | Exactly one of these applies. Marks a group of terms and lists its members, with the default if there is one. In a member's own row, `one_of` GROUP names the group it belongs to. |
| `ordered_one_of` | A `one_of` whose members are listed in order. Its row says what the order is, such as "most ready first". |
| `PAC, #PAC` | Pre-approved changes, which need no further approval. `any_of`: `user_approved_change`, `trivial_change`, `cosmetic_change`, `obvious_fix`, `trash_junk`. The tag marks a change as one of these. |
| `#placeholder` | Says what should go here, but it isn't written yet. `one_of` `doc_readiness`. |
| `#raw` | Written, but the user hasn't approved it. For rough notes that nobody has checked, use `#raw_notes`. `one_of` `doc_readiness`. |
| `#raw_notes` | Rough notes that nobody has checked or moved to where they belong. Don't rely on them. `#raw` is different: it marks a doc that the user hasn't approved. |
| `ready_to_go, #ready_to_go` | Nothing is blocking this: no open decision, unmerged PR or other obstacle. |
| `#reviewed` | A reviewer other than the writer has read the current text, and the problems it found have been dealt with. The user may not have approved it. |
| `#suggest` | In a doc with this tag, agents edit the header and make `PAC` directly. They only suggest any other change, or raise it in a comment. A one-line change that alters a rule counts as `PAC` here only if the user approved it. Only the user changes the `#edit` or `#suggest` tag. `one_of` `edit_permission`. |
| `three_round_rewrite` | After 3 rounds of real edits, have the text or code rewritten cleanly, then review it again. |
| `trash_junk, #trash_junk` | Moving a doc that nobody needs any more to the Drive trash, once anything still useful in it is where it belongs. Drive can restore it for 30 days. `any_of` `PAC`. |
| `trivial_change, #trivial_change` | A change to a single line that alters no rule. `any_of` `PAC`. |
| `user_approved_change, #user_approved_change` | A specific change the user approved. `any_of` `PAC`. |
| `user_task` | Something that needs the user: a question, a decision, a review, a concern, or a job only they can do. Not one of Claude Code's own tasks. |
| `user_tasks__list` | The user\_tasks, most important first, questions and reviews included. Each is cold-read when it changes, so that someone who knows nothing about it understands it. See [user\_tasks\_list\_updating\_\_runbook](../../../user_experience/docs/user_tasks_list_updating__runbook.md). |

## agent\_systems

| **Term** | **Meaning** |
| --- | --- |
| `agent_binary` | The program an agent runs in: claude, codex or agy. |
| `agent_instructions` | Any text that tells agents what to do: AGENTS.md, skills, prompts and instruction files. |
| `agent_session` | One running conversation of an agent, from launch until it exits, hands off or crashes. Compaction doesn't end it. |
| `agent_task` | A piece of work for an agent, listed in agent\_tasks\_\_list. Not one of Claude Code's own tasks, which are a private to-do list for one session. |
| `arbitrator_agent` | An agent that knows both sides of a disagreement and rules with both in mind. It is never one of the two sides: a writer, for example, is biased in favor of its own writing. |
| context\_pack, context pack | The files that every `mini_agent` of one kind gets first, always the same ones in the same order. So the AI provider can reuse them from its cache, which costs less. The `task_brief` comes after them. |
| `initial_agent_instructions` | The instructions an agent is started with. |
| `__instructions` | A file of instructions an agent loads when it starts. |
| `mini_agent` | An agent given one job and only the context and tools that job needs. |
| `__mini_agent_setup` | A JSON file with a `mini_agent`'s model, effort, context files, tools and time limit. |
| `named_agent` | A lasting agent that owns an area of NN and is listed in the [agents roster](../../../agent_systems/named_agents/agents_roster.md). |
| `NN_handoff, __handoff` | What a named agent writes before it parks (stops until a message starts it again) or is replaced, so that its next session can carry on its work. It is a `session_handoff_note`. |
| `NN_reincarnate` | Replace a named agent with a fresh one: the old one writes a handoff, stops, and the new one starts from it. |
| `one_off_prompt` | A prompt used once. |
| `__path_scoped_rules` | Rules Claude Code loads when an agent opens or edits certain files. |
| `reusable_prompt`, `__prompt` | A prompt kept in a file or in code and used many times. |
| `session_dialog` | The conversation of one session, word for word: what the user, other agents and the agent itself said, without tool calls and their results. When a new session follows an old one, code writes the old one's dialog to a file for the new session to read. |
| `session_handoff_note` | A file of at most about ten lines that a `named_agent` writes when it parks or hands off, for its next session: what it is in the middle of and the next step, who is waiting for whom, and what it is deliberately not doing yet. Code gives it to the next session word for word, along with the old session's dialog. The agent's other open jobs go in agent\_tasks\_\_list (Drive only), and code gives the next session those rows too. |
| `__skills` | The master copy of a subsystem's skills. |
| `task_brief` | The part of an agent's instructions that describes this one job. It comes last. |
| `warm_start` | Start an agent from a copy of a saved session that has already read everything the job needs. When any file it read changes, rebuild the saved session. |

## code\_review

| **Term** | **Meaning** |
| --- | --- |
| `#blocked_by` | Can't proceed until the named item is done. |
| `#blocking` | The named item is waiting for this one. |
| `defect_already_on_main` | A defect that was there before the change being reviewed, so the change didn't cause it. |
| `false_report_of_success` | Something failed but reported that it worked. |
| `fix_round` | One commit, or set of commits, answering a review's findings. |
| `#follow_up` | Work to do after this change, and when. |
| `frozen_head` | The commit that was a PR's latest when review started. Fixes go on top of it as new commits. |
| `GHI` | An issue on GitHub that records a bug, task or design item. |
| `hand_merge` | Merging main into a PR branch and settling the conflicts by hand, changing nothing else. |
| `head_commit` | The newest commit on a branch. |
| `#kiss` | Acronym of Keep It Simple Stupid. Kept simple on purpose, with its gaps and limits listed, so reviewers don't report them. For which problems to guard against, see [NN\_principles](../../../common/docs/NN_principles.md), section 2. |
| merge\_gate, merge gate | The launcher on ned-box that agents use to run our review and merge tools. It runs them as a Unix user of its own, so that no agent holds the keys that approve or merge a pull request. The merge skill says what a pull request needs before it may merge. |
| `NN_finding` | A specific defect in code, prose or data that someone else can confirm. |
| `nn-review1` | The GitHub account that the Claude reviewer posts its reviews with. Every pull request needs its approval. There is no second one: the 1 is there because the name nn-review was taken. |
| `#not_worth_checking` | Turns down a suggested check, retry or fallback that isn't worth its cost. |
| `root_cause` | The underlying reason something went wrong. A pull request that removes one says in plain words what it was and where. See [root\_cause](../../../common/docs/root_cause.md). |
| `subagent_worktree` | A temporary working folder for a subagent that edits files while its parent works. A named agent's own worktree isn't one: it lasts, and gets a new branch for each task. |
| `topic_branch` | A branch made from main for one task. |

## Pinfo system

| **Term** | **Meaning** |
| --- | --- |
| `__best_practices` | How to use or do something well, and what to avoid. It can be about anything, such as a tool, skill, API, AI model, subsystem or kind of writing. |
| `__candidate` | A proposed replacement waiting for approval. |
| `doc_change_list` | A list of changes to make to a doc: edits, suggestions and comments. A cold read writes one, and nn-gdocs can apply a whole list to Google Docs at once. What a code reviewer wants changed is called findings instead. |
| `doc_stability` | How often a doc changes, which decides how carefully it is reviewed. `one_of`: `#stable`, `#unstable`, `#dynamic`, `#one_shot`. Default: `#stable`. |
| `#dynamic` | Changes constantly, like a log. Not reviewed or kept in Git. `one_of` `doc_stability`. |
| `__glossary` | A list of terms and their meanings. |
| `__HLD` | High-level design: what a subsystem is made of and why it is built that way. Read it to change the subsystem, or to review or test its code. You don't need it to use the subsystem. A small subsystem's design may be a section in the `__HLD` of the subsystem above it. |
| `#last_checked` | The date and time someone last checked a `#revisit_after` item. |
| `#last_edit` | The date and time of the last edit. |
| `#last_user_approval` | The date and time the user last approved it, or "pending". Set only when the user says "approved". Edits that are `PAC` don't count as changes since then. |
| `__list` | A list that agents or tools use exactly as written. |
| pinfo\_system, Pinfo system | The Pinfo system: NN's method for organizing, writing, testing, reviewing and maintaining its Pinfo. |
| NN\_pinfo, Pinfo | Short for prose information: NN's own docs, prompts, instructions and handoffs. NN's method for them is the pinfo\_system. |
| `__notes` | Notes kept for reference that fit no other subtype. Advice goes in `__best_practices`. What an agent leaves for its next session is a `session_handoff_note`, not `__notes`. |
| `#one_shot` | Used once, then thrown away. `one_of` `doc_stability`. |
| `#part_of` | The part or parts of NN that a file in the repo belongs to, by the names of their directories, as in `#part_of`: prose\_review. Several are separated by commas. [directory\_structure\_\_AA](../../directory_structure/directory_structure__AA.md) says where a file with several parts goes. Once new\_file\_check asks for this tag, every new file has it, except a test file, a `__tag` file, an export of a Google Doc, and a file whose format an outside tool sets, such as package.json. |
| `#revisit_after` | Look at this again after the date or event given. |
| `__runbook` | Steps to follow for a job, and when to use them. The steps for running a subsystem, such as handling its alerts, go in a `__runbook` for its manager. |
| `#stable` | Changes slowly enough to deserve careful review. `one_of` `doc_stability`. |
| `__tag` | A small Markdown file that holds the tags of a file that can't hold them itself, such as a JSON list. It sits beside that file and has the same name: routes\_\_tag.md for routes.json. The two are moved, renamed and deleted together. |
| `text_kind` | What kind of text this is. `one_of`: prose (for people and models to understand), code (to run), data (to parse). No default. |
| `#unstable` | Changes too often for careful review, like a task list. `one_of` `doc_stability`. |

## prose\_review (part of the Pinfo system)

| **Term** | **Meaning** |
| --- | --- |
| `cold_read_cell` | One reviewer in a cold read: one mini-agent with one prompt, looking for one kind of problem. |
| `cold_read_record` | The folder that keeps the reports from one cold read. |
| `cold_read_target` | The text being cold-read. |
| `#last_fast_review` | The date and time of the last `cold_read` of the fast tier, or "pending". `cold_read_tier` explains the tiers. |
| `#last_full_review` | The date and time of the last `cold_read` of the full tier, or "pending". `cold_read_tier` explains the tiers. |
| `#minimal_context` | The reader is a mini-agent and knows only what it was given for its job. `one_of` `reader_context`. |
| `#normal_context` | The reader knows NN, as the user and the named agents do. `one_of` `reader_context`. |
| `reader_context` | How much the reader already knows about NN, from most to least. Writers and reviewers both work from it. `ordered_one_of`: `#normal_context`, `#minimal_context`, `#zero_context`. Default: `#normal_context`. |
| `#writers_own_notes` | Scratch notes that the writer keeps for its own use, so they need no cold read. A `session_handoff_note` isn't one: its reader is a new session that doesn't know what the writer knew. |
| `#zero_context` | The reader knows nothing about NN, like the public or an outside agent. `one_of` `reader_context`. |

## operations

| **Term** | **Meaning** |
| --- | --- |
| `maintenance_job` | A scheduled job that cleans up, or catches what earlier checks missed. |

## test\_systems

| **Term** | **Meaning** |
| --- | --- |
| `agent_eval` | A test of whether agents do the right thing with a text written for them, such as a prompt, a skill, an agent instruction, a program's message, a --help or an `__AA`. A real model gets only what an agent using that text would see, and tries each case several times. The score is how often it does the right thing. Not run by default. |
| `__agent_eval` | A JSON file beside a prompt, holding the cases that agent\_eval\_run puts to it. |
| `__contract` | The list of everything a subsystem promises to do. |
| `end_to_end_test` | A test that runs a whole NN tool against the real programs, on test copies of docs and worktrees. Not run by default. |
| `mutation_testing` | Making small deliberate errors in the code to see whether the tests catch them. |
| `outside_dependency_test, __outside_dependency_test` | A test that checks whether a real outside program or online service, such as git or Google Docs, still behaves as our code expects. It may call it through one of our tools. A test that checks whether our own tool does its job is an `end_to_end_test`, and one that checks how well a model follows our prompt is an `agent_eval`. Not run by default. |
| `__test` | A Python file of tests that run by default. |
| `test_case` | One entry in a test plan: what it tests, how, and the expected result. |
| `__test_plan` | A document that says how a subsystem is tested, with all of its test cases. |
| `test_req` | One promise in a contract, written so a test can clearly pass or fail it. |
| `test_sandbox` | A closed-off environment that limits what tests can see or change. |
| `test_suite` | All the tests for one project or subsystem, run together. NN has its own, and so will each project NN builds. |
| `#tests` | What a test file tests: the names of code files or a contract, as in `#tests`: quote\_match.py. Once new\_file\_check asks for this tag, every new `__test` or `__outside_dependency_test` file has it, instead of `#part_of`. |

## tools

| **Term** | **Meaning** |
| --- | --- |
| `$blocked` | A rule or a condition stopped the step before it changed anything. If a person has to decide, use `$needs_human`. If it crashed, use `$no_answer`. |
| `__cli` | A Python file that runs as a command. |
| `code_to_design` | The workflow that reads code and writes the design it implies. |
| `__common` | A Python file of code that several files use, either in one subsystem or, in src/nn/common/, in several top-level subsystems. |
| `design_to_main` | The workflow that takes a design through code, review and tests to a merge into main. |
| `external_tool_wrapper` | An `NN_tool` that runs an outside program with our own settings and checks. |
| `$fail` | The step ran and the answer was no. |
| `hard_block` | A block nobody can override. `one_of` `block_type`. |
| `PBR`, `__PBR` | Parse, Block, Retry: before an agent's tool call runs, code parses it, such as a shell command. If it breaks a rule, the code blocks it, tells the agent the rule, and lets it try again. The block is one of the `block_type` kinds. It can miss cases. See [rule\_enforcement\_\_best\_practices](../../../agent_systems/agent_instructions/docs/rule_enforcement__best_practices.md). |
| `meta_tool, __meta_tool` | One command that replaces several tool calls an agent would otherwise make itself. It returns one short result, or a clear problem. An AI step is optional. A `__meta_tool` file is its main Python file. |
| `meta_tool_node` | A step in a state machine that runs a `meta_tool`. |
| `$needs_human` | A person has to decide. |
| `NN_node` | One step in a state machine. It does one job and reports a state. |
| `NN_tool` | A program built to the rules in [tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md), for agents or people to run. |
| `$no_answer` | The step gave no usable result, because it crashed, an error kept it from starting, or its answer couldn't be used. If a rule or a condition stopped it, use `$blocked`. |
| `only_user_can_unblock` | A block only the user can clear. The agent adds it to user\_tasks\_\_list (Drive only) as an important item that says who and what is blocked, and does other work until the user answers. `one_of` `block_type`. |
| `$pass` | The step succeeded. |
| `block_type` | Ways to block an agent's action before it happens, strictest first. `ordered_one_of`: `hard_block`, `only_user_can_unblock`, `soft_block`, `reminder_block`. Default: `reminder_block`. |
| `reminder_block` | A block that only reminds: it stops the first try and shows a reminder, then lets the agent try again and stays quiet for a while. `one_of` `block_type`. |
| `__schema` | A JSON file that defines what valid data looks like. |
| `smart_meta_tool, __smart_meta_tool` | A `meta_tool` in which at least one step asks an AI model for a judgment. A `mini_agent` alone isn't one, but is often a step in one. A `__smart_meta_tool` file is its main Python file. |
| `soft_block` | A block the agent clears itself, by first doing what the message asks, such as running a check. Trying again isn't enough. `one_of` `block_type`. |
| `state_machine, __state_machine` | A workflow written as steps and the paths between them. Its `__state_machine` file, in JSON, defines it. |
| `$timed_out` | The step ran out of time. |
| `tool_message_to_agent` | Text a tool writes for an agent to act on, such as an error or a refusal. |
| `NUR, __NUR` | Notice, Undo, Redo: notice a change after it happens, undo it if it breaks a rule, and redo it properly. Code does the noticing, or a `mini_agent` where it takes judgment. Inside NN, where almost every change can be undone, `NUR` is the first choice, with a `PBR` added where a block is easy to build. It can't undo what has left NN or was deleted for good, so a costlier block can be worth it for that. See [rule\_enforcement\_\_best\_practices](../../../agent_systems/agent_instructions/docs/rule_enforcement__best_practices.md). |
