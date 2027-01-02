Owner: pinfo_manager

Parent: [glossaries\_\_AA](../glossaries__AA.md) · #live

Read to use: [naming\_\_AA](../../naming__AA.md) (how terms are written) · [glossaries\_\_AA](../glossaries__AA.md) · [tools\_\_list](../../../tools/tools__list.md) · [skills\_\_list](../../../tools/skills__list.md)

---

This is NN's vocabulary for new docs and new code, including terms we don't use yet. Use these terms rather than inventing new ones. [naming\_\_AA](../../naming__AA.md) explains how they are written, including the #, $, \_\_ and NN\_ in front of them.

Each term has one row, listing every way it is written. The rows are in alphabetical order, ignoring #, $ and \_\_. Read the Project-wide section and your own subsystem's section. Terms that mainly one subsystem uses are in [agent\_systems\_\_glossary](../../../agent_systems/docs/agent_systems__glossary.md), [pinfo\_\_glossary](../../docs/pinfo__glossary.md) and [tools\_\_glossary](../../../tools/docs/tools__glossary.md). When you meet a word that may be an `NN` term and isn't here, or before you coin a name, look it up in all glossaries at once: uv run --project \~/NN python -m nn.pinfo.glossaries.glossary\_term\_find TERM

## Project-wide

| **Term** | **Meaning** |
| --- | --- |
| `__AA` | All About: a subsystem's top page. Read it to use the subsystem: it says what the subsystem is for, how to use it and what its limits are. How it works, and why, is in its `__HLD`. |
| `any_of` | Any number of these can apply. Marks a group of terms and lists its members. In a member's own row, `any_of` GROUP names the group it belongs to. |
| `#archived` | No longer used, and kept only as a record. Don't follow it, whatever other tags it has. |
| `#aspirational` | The user approved it, but only some or none of what it describes is running. `one_of` `doc_readiness`. |
| `block_and_retry` | Before an agent's tool call runs, code parses it, such as a shell command. If it breaks a rule, the code blocks it, tells the agent the rule, and lets it try again. The block is one of the `block_type` kinds. It can miss cases. See [rule\_enforcement\_\_best\_practices](../../../agent_systems/agent_instructions/docs/rule_enforcement__best_practices.md). |
| `#blocked_by` | Can't proceed until the named item is done. |
| `build_slice` | One numbered step of a build plan, small enough to build, review and merge by itself. |
| `canonical_location` | The one place where a rule, definition or file is kept. Other places link to it. [pinfo\_\_runbook](../../docs/pinfo__runbook.md) says which place that is. If it still isn't clear, ask pinfo\_manager. |
| `citation_type` | The first part of an `NN_citation`, naming the kind of source it points to, such as a doc, issue, PR, commit or session. Other kinds are allowed. |
| `cold_read, __cold_read` | A review by a reader who sees the text for the first time, to find what is unclear, missing or contradictory. A `__cold_read` file holds the reader's report, and isn't cold-read itself. |
| `cold_read_frequency` | An optional line in a doc's header that exempts this one doc from cold reads, whatever [prose\_review\_\_AA](../../prose_review/prose_review__AA.md) says for its kind. Its only value is never: no cold read, not even after a rewrite. Without the line, [prose\_review\_\_AA](../../prose_review/prose_review__AA.md) says whether and how the doc is cold-read. |
| `context_pack`, `context pack` | The files that every `mini_agent` of one kind gets first, always the same ones in the same order. So the AI provider can reuse them from its cache, which costs less. The `task_brief` comes after them. |
| `__contract` | The list of everything that a subsystem, or an NN\_module with a contract of its own, promises to do. Read it to change that part, or to review or test its code. See [design\_to\_main\_\_HLD](../../../design_to_main/docs/design_to_main__HLD.md), "The Unit of a Design Is the NN\_module". |
| `cosmetic_change, #cosmetic_change` | A change to formatting or layout, never to meaning. `any_of` `PAC`. |
| `CPC, __CPC` | Code-prompt-code: a prompt or skill turned into code plus focused prompts. Code does the mechanical work, and the model only makes judgments. Its steps form a state machine, however simple. It replaces instructions an agent would follow; a `meta_tool` replaces tool calls. A `__CPC` file is its main Python file. |
| `CPC_node` | An `NN_node` of a `CPC` or a `smart_meta_tool`, in which code runs one focused prompt and checks the answer. |
| `dangerous` | Could realistically cause serious harm that can't be undone, even though useful files are backed up, such as letting an unauthorized outsider into the `user`'s computer or letting a working secret key get out. That is rare in `NN`, where almost everything can be undone. AI agents are trained to see danger almost everywhere, so when you call something dangerous, name the harm and say why it can't be undone. |
| `doc_change_list` | A list of changes to make to a doc: edits, suggestions and comments. A cold read writes one, and nn-gdocs can apply a whole list to Google Docs at once. What a code reviewer wants changed is called findings instead. |
| `doc_readiness` | How far along a doc or item is, most ready first. `ordered_one_of`: `#live`, `#aspirational`, #not\_user\_approved, `#placeholder`. Default: #not\_user\_approved. |
| `#edit` | Agents may edit this doc directly. This is the default, so a doc's header leaves it out. `one_of` `edit_permission`. |
| `edit_permission` | How agents may change a doc. `one_of`: `#edit`, `#suggest`. Default: `#edit`. |
| `frozen_head` | The commit that was a PR's latest when review started. Fixes go on top of it as new commits. |
| `general_prompt` | A prompt that gives the agent a broad goal and trusts it to work out the rest, such as "What is wrong with this change?" or "What will a reader do wrong because of this text?". Neither the prompt nor any instructions sent with it name particular kinds of problem, steps or rules. It may say what form the answer must have. How often it is used doesn't matter. The opposite is a specific\_prompt. |
| `__HLD` | High-level design: what a subsystem or NN\_module is made of and why it is built that way. Read it to change that part, or to review or test its code, but not to use it. Call it HLD or technical design, never design alone, which most people take for how something looks. A short one is a section in the `__HLD` of the subsystem above it. See [HLD\_writing\_\_runbook](../../docs_system/docs/HLD_writing__runbook.md). |
| `__instructions` | A file of instructions an agent loads when it starts. |
| `#kiss` | Acronym of Keep It Simple Stupid. Kept simple on purpose, with its gaps and limits listed, so reviewers don't report them. For which problems to guard against, see [NN\_\_AA](../../../../../NN__AA.md), section 2. |
| `#live` | The user approved it, and most of what it describes is running. `one_of` `doc_readiness`. |
| `loose_end` | Something asked, offered or left open that nobody is tracking: it is in no task, issue, PR or doc. |
| `merge_gate`, `merge gate` | The launcher on ned-box that agents use to run our review and merge tools. It runs them as a Unix user of its own, so that no agent holds the keys that approve or merge a pull request. The merge skill says what a pull request needs before it may merge. |
| \_\_messages | A file of messages to agents, one in each section. A program sends an agent only the section that it needs, never the whole file. |
| `meta_tool`, `__meta_tool` | One command that replaces several tool calls an agent would otherwise make itself. It returns one short result, or a clear problem. An AI step is optional. A `__meta_tool` file is its main Python file. |
| `mini_agent` | An agent given one job and only the context and tools that job needs. |
| `mutation_testing` | Making small deliberate errors in the code to see whether the tests catch them. |
| `NN` | NedsNodes, this project. NN\_ in front of a term marks it as ours. |
| `NN_citation` | Evidence that a reader can find and check in one step. It names the source, such as a file, doc, issue, PR, commit, session or log. When it is about what the source says, it also gives a short exact quote, which shows the spot and can be checked. |
| `NN_cost` | Minutes humans will spend, plus agent tokens divided by 10 million, over 1000 days. Time that nn-leader spends waiting counts as in `NN_savings`. Counts only the ongoing cost, not the one-time cost of building the change. |
| `NN_deferred, #deferred, __deferred` | A decision, question or case left for later on purpose, so reviewers don't report it as missing. |
| `NN_module` | A part of a subsystem, without a manager of its own, that can be tested, described in a contract and worked on by itself: everything else uses it only through a few named functions, commands or files. It may hold smaller NN\_modules, to any depth, but no subsystem. It has a directory of its own, unless it is a single Python file. A directory alone, such as docs/, tests/ or a folder of helpers, isn't one. Always write it with NN\_, because plain module means one Python file. See [design\_to\_main\_\_HLD](../../../design_to_main/docs/design_to_main__HLD.md), "The Unit of a Design Is the `NN_module`". |
| `nn-review1` | The GitHub App that the Claude reviewer posts its reviews as. No pull request merges into main without its approval. There is no second one: the 1 is there because the name nn-review was taken. |
| `NN_pinfo, Pinfo` | Short for prose information: `NN`'s own docs, prompts, instructions and handoffs. `NN`'s method for them is the `pinfo_system`. |
| `NN_savings` | Minutes humans will save, plus agent tokens saved divided by 10 million, over 1000 days. 10 minutes that nn-leader no longer spends waiting count as 2 human minutes. Other agents' waiting doesn't count. |
| `NN_state` | The named result a step reports, starting with $, which decides what happens next. JSON leaves out the $. `one_of`: `$pass`, `$fail`, `$blocked`, `$needs_human`, $step\_malfunctioned, `$timed_out`. A step may add its own. No default. |
| `NN_subsystem` | A part of `NN`, large or small, with a manager and a directory of its own. A part without a manager of its own is none, however large it is, but may be an `NN_module`. A subsystem may hold smaller subsystems and NN\_modules, and its `__HLD` names those directly below it. |
| `NN_subtype` | The ending after a double underscore in a file or doc name, saying what kind of file it is. It can also name a section of an `__AA` page. |
| `NN_tag` | A word starting with # that marks a doc, section or item so people and tools can find it. Some take a value: `#revisit_after`: 2027-01-15. |
| `NN_user, user` | The person whom `NN`'s agents work for. An agent that uses a tool, page or system isn't a user: call it an agent. |
| `NN_value` | `NN_savings` minus `NN_cost`. Something that happens every 10 days counts 100 times over 1000 days. |
| `#not_user_approved` | Written, but the `user` hasn't approved it. Agents follow it all the same, but it gives no permission that needs the `user`'s yes, and a tool or check that it describes may not be built yet, so look before you rely on one. A doc with neither a `doc_readiness` tag nor `#raw_notes` in its header counts as `#not_user_approved`, unless the first sentence below its title says that it is a `#placeholder`. The tag itself is written only on a part of a doc that is otherwise approved. For rough notes that nobody has checked, use `#raw_notes`. `one_of` `doc_readiness`. |
| `obvious_error` | A clear mistake anyone would agree on: a typo, a broken link, a wrong file name. |
| `obvious_fix, #obvious_fix` | A fix of an `obvious_error`. `any_of` `PAC`. |
| `one_of` | Exactly one of these applies. Marks a group of terms and lists its members, with the default if there is one. In a member's own row, `one_of` GROUP names the group it belongs to. |
| `ordered_one_of` | A `one_of` whose members are listed in order. Its row says what the order is, such as "most ready first". |
| `PAC, #PAC` | Pre-approved changes, which need no further approval. `any_of`: `user_approved_change`, `trivial_change`, `cosmetic_change`, `obvious_fix`, `trash_junk`. The tag marks a change as one of these. |
| `#placeholder` | Says what should go here, but it isn't written yet. `one_of` `doc_readiness`. |
| `prose_reviewer` | Something that looks for problems in prose, usually of one kind: code where the check is mechanical, otherwise a `mini_agent` with one prompt. A `cold_read_cell` is one. For code we have separate reviewers. |
| `#raw_notes` | Rough notes that nobody has checked or moved to where they belong. Don't rely on them. `#not_user_approved` is different: agents follow such text, though the `user` hasn't approved it. |
| `ready_to_go, #ready_to_go` | Nothing is blocking this: no open decision, unmerged PR or other obstacle. |
| `reusable_prompt, __prompt` | A prompt kept in a file or in code and used many times. |
| `#reviewed` | A reviewer other than the writer has read the current text, and the problems it found have been dealt with. The user may not have approved it. |
| `__runbook` | Steps to follow for a job, and when to use them. Read it to use a subsystem. The manager's various jobs in running a subsystem, such as handling its alerts, go in a `__runbook` of their own, named SUBSYSTEM\_manager\_\_runbook. A `__runbook` for one job is named after the job, whoever does it. |
| `smart_meta_tool, __smart_meta_tool` | A `meta_tool` in which at least one step asks an AI model for a judgment. A `mini_agent` alone isn't one, but is often a step in one. A `__smart_meta_tool` file is its main Python file. |
| `specific_prompt` | A prompt that names, itself or in instructions sent with it, particular kinds of problem to look for, steps to take or rules to follow, such as "Find sentences that contradict each other." Naming one is enough, so it can be short, but rules on the form of the answer don't count. How often it is used doesn't matter. The opposite is a general\_prompt, which gives only a broad goal, such as "What will a reader do wrong because of this text?". |
| `state_machine, __state_machine` | A workflow written as steps and the paths between them. Its `__state_machine` file, in JSON, defines it. |
| `subsystem_consumer` | An agent that uses a subsystem without changing it or checking how it works inside. It needs the subsystem's `__AA` and its other pages for use, not its `__HLD`. Whether an agent is a consumer or a subsystem\_producer depends on the subsystem and the task: the same agent can be a consumer of one subsystem and a producer of another. |
| `subsystem_producer` | An agent that changes a subsystem's code, prompts or rules, or reviews or tests how it works. It reads the subsystem's `__HLD` as well as its pages for use. The same agent is a subsystem\_consumer of every subsystem that it only uses. |
| `#suggest` | In a doc with this tag, agents edit the header and make `PAC` directly. They only suggest any other change, or raise it in a comment. A one-line change that alters a rule counts as `PAC` here only if the user approved it. Only the user changes the `#edit` or `#suggest` tag. `one_of` `edit_permission`. |
| `__test` | A Python file of tests that run by default. |
| `three_round_rewrite` | After 3 rounds of real edits, have the text or code rewritten cleanly, then review it again. |
| `trash_junk, #trash_junk` | Removing what nobody needs any more, once anything still useful in it is where it belongs and nothing unsaved is lost: temporary files, scripts, projects and docs that were made for finished work, and docs that are no longer used, except those tagged `#archived`. Move what is in Drive to the Drive trash, and never delete it for good yourself: it can be restored for 30 days, and then Drive deletes it. Leave what may be the `user`'s own. `any_of` `PAC`. |
| `trivial_change, #trivial_change` | A change to a single line that alters no rule. `any_of` `PAC`. |
| `undo_and_fix` | Detect a mistake after it happens, undo it, and fix it. Code detects it, or a `mini_agent` where that takes judgment. Code makes the fix if only one is right; otherwise the agent does. Inside `NN`, where almost every change can be undone, `undo_and_fix` is the first choice, with a `block_and_retry` added where a block is easy to build. It can't undo what has left `NN` or was deleted for good, so a costlier block can be worth it for that. See [rule\_enforcement\_\_best\_practices](../../../agent_systems/agent_instructions/docs/rule_enforcement__best_practices.md). |
| `unusual_event` | Code reached a place that it shouldn't, or dropped an error that isn't an ordinary case, and went on without telling its caller. The program logs it with log\_unusual\_event. See [tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md), section 6. |
| `user_approved_change, #user_approved_change` | A specific change the user approved. `any_of` `PAC`. |
| `user_task` | Something that needs the user: a question, a decision, a review, a concern, or a job only they can do. Not one of Claude Code's own tasks. |
| `user_tasks__list` | The user\_tasks, most important first, questions and reviews included. Each is cold-read when it changes, so that someone who knows nothing about it understands it. See [user\_tasks\_list\_updating\_\_runbook](../../../user_experience/docs/user_tasks_list_updating__runbook.md). |
| `#writers_own_notes` | Scratch notes that the writer keeps for its own use, so they need no cold read. A `session_handoff_note` isn't one: its reader is a new session that doesn't know what the writer knew. |
| `#zero_context` | The reader knows nothing about `NN`, like the public or an outside agent. `one_of` `reader_context`. |

## agent\_systems

| **Term** | **Meaning** |
| --- | --- |
| `agent_instructions` | Any text that tells agents what to do: AGENTS.md, skills, prompts and instruction files. |
| `agent_task` | A piece of work for an agent, listed in agent\_tasks\_\_list (Drive only). Not one of Claude Code's own tasks, which are a private to-do list for one session. |
| `arbitrator_agent` | An agent that knows both sides of a disagreement and rules with both in mind. It is never one of the two sides: a writer, for example, is biased in favor of its own writing. |
| `__mini_agent_setup` | A JSON file with a `mini_agent`'s model, effort, context files, tools and time limit. |
| `named_agent` | A lasting agent that owns an area of NN and is listed in the [agents roster](../../../agent_systems/named_agents/agents_roster.md). |
| `__path_scoped_rules` | Rules Claude Code loads when an agent opens or edits certain files. |
| `session_handoff_note` | A file of at most about ten lines that a `named_agent` writes when it parks or hands off, for its next session: what it is in the middle of and the next step, who is waiting for whom, and what it is deliberately not doing yet. Code gives it to the next session word for word, along with the old session's dialog. The agent's other open jobs go in agent\_tasks\_\_list (Drive only), and code gives the next session those rows too. |
| `__skills` | The master copy of a subsystem's skills. |

## code\_review

| **Term** | **Meaning** |
| --- | --- |
| `#blocking` | The named item is waiting for this one. |
| `defect_already_on_main` | A defect that was there before the change being reviewed, so the change didn't cause it. |
| `false_report_of_success` | Something failed but reported that it worked. |
| `fix_round` | One commit, or set of commits, answering a review's findings. |
| `#follow_up` | Work to do after this change, and when. |
| `GHI` | An issue on GitHub that records a bug, task or design item. |
| `#guard_not_worth_adding` | Turns down a suggested check, retry or fallback that isn't worth its cost. |
| `hand_merge` | Merging main into a PR branch and settling the conflicts by hand, changing nothing else. |
| `head_commit` | The newest commit on a branch. |
| `NN_finding` | A specific defect in code, prose or data that someone else can confirm. |
| `root_cause` | The underlying reason something went wrong. A pull request that removes one says in plain words what it was and where. See [root\_cause](../../../common/docs/root_cause.md). |
| `subagent_worktree` | A temporary working folder for a subagent that edits files while its parent works. A named agent's own worktree isn't one: it lasts, and gets a new branch for each pull request. |
| `topic_branch` | A branch made from main for one pull request, which can join several tasks. |

## Pinfo system

| **Term** | **Meaning** |
| --- | --- |
| `__best_practices` | How to use or do something well, and what to avoid. It can be about anything, such as a tool, skill, API, AI model, subsystem or kind of writing. It is for agents that use or do that thing. How one of our own systems works inside is in its `__HLD`. |
| `__candidate` | A proposed replacement waiting for approval. |
| `__glossary` | A list of terms and their meanings. |
| `#last_checked` | The date and time someone last checked a `#revisit_after` item. |
| `__list` | A list that agents or tools use exactly as written. Read it to use a subsystem. The one exception is a \_risky\_cases\_\_list, which is for whoever changes a subsystem or decides on its tests. |
| pinfo\_system, Pinfo system | `NN`'s system for its `Pinfo`: how it organizes, writes, reviews, tests and maintains it. |
| `__notes` | Notes kept for reference that fit no other subtype. Advice goes in `__best_practices`. What an agent leaves for its next session is a `session_handoff_note`, not `__notes`. |
| `#revisit_after` | Look at this again after the date or event given. |

## prose\_review (part of the Pinfo system)

| **Term** | **Meaning** |
| --- | --- |
| `#minimal_context` | The reader is a mini-agent and knows only what it was given for its job. `one_of` `reader_context`. |
| `#normal_context` | The reader knows NN, as the user and the named agents do. `one_of` `reader_context`. |

## operations

| **Term** | **Meaning** |
| --- | --- |
| `maintenance_job` | A scheduled job that cleans up, or catches what earlier checks missed. |

## test\_systems

| **Term** | **Meaning** |
| --- | --- |
| `agent_eval` | A test of whether agents do the right thing with a text written for them, such as a prompt, a skill, an agent instruction, a program's message, a --help or an `__AA`. A real model gets only what an agent using that text would see, and tries each case several times. The score is how often it does the right thing. Not run by default. |
| `__agent_eval` | A JSON file beside a prompt, holding the cases that agent\_eval\_run puts to it. |
| `end_to_end_test` | A test that runs a whole NN tool against the real programs, on test copies of docs and worktrees. Not run by default. |
| `outside_dependency_test, __outside_dependency_test` | A test that checks whether a real outside program or online service, such as git or Google Docs, still behaves as our code expects. It may call it through one of our tools. A test that checks whether our own tool does its job is an `end_to_end_test`, and one that checks how well a model follows our prompt is an `agent_eval`. Not run by default. |
| `test_case` | One entry in a test plan: what it tests, how, and the expected result. |
| `__test_plan` | A document that says how a subsystem, or an NN\_module with a test plan of its own, is tested, with all of its test cases. It is for whoever decides on the tests or writes them. [test\_systems\_\_runbook](../../../test_systems/docs/test_systems__runbook.md) says who may not read it. |
| `test_req` | One promise in a contract, written so a test can clearly pass or fail it. |
| `test_sandbox` | A closed-off environment that limits what tests can see or change. |
| `test_suite` | All the tests for one project or subsystem, run together. NN has its own, and so will each project NN builds. |

## tools

| **Term** | **Meaning** |
| --- | --- |
| `$blocked` | A rule or a condition stopped the step before it changed anything. If a person has to decide, use `$needs_human`. If it crashed, use $step\_malfunctioned. |
| `block_type` | Ways to block an agent's action before it happens, strictest first. `ordered_one_of`: `hard_block`, `only_user_can_unblock`, `block_until_agent_complies`, `reminder_block`. Default: `reminder_block`. |
| `block_until_agent_complies` | A block the agent clears itself, by first doing what the message asks, such as running a check. Trying again isn't enough. `one_of` `block_type`. |
| `__cli` | A Python file that runs as a command. |
| `code_to_design` | The workflow that reads code and writes the design it implies. |
| `__common` | A Python file of code that several files use, either in one subsystem or, in src/nn/common/, in several top-level subsystems. |
| `design_to_main` | The workflow that takes a design through code, review and tests to a merge into main. |
| `$fail` | The step ran and the answer was no. |
| `hard_block` | A block nobody can override. `one_of` `block_type`. |
| `$needs_human` | A person has to decide. |
| `only_user_can_unblock` | A block only the user can clear. The agent adds it to user\_tasks\_\_list (Drive only) as an important item that says who and what is blocked, and does other work until the user answers. `one_of` `block_type`. |
| `$pass` | The step succeeded. |
| `reminder_block` | A block that only reminds: it stops the first try and shows a reminder, then lets the agent try again and stays quiet for a while. `one_of` `block_type`. |
| `__schema` | A JSON file that defines what valid data looks like. |
| `$step_malfunctioned` | The step gave no usable result, because it crashed, an error kept it from starting, or its answer couldn't be used. If a rule or a condition stopped it, use `$blocked`. |
| `$timed_out` | The step ran out of time. |
