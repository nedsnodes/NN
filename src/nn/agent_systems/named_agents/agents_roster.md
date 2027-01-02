# agents\_roster

Owner: agent_systems_manager

Parent: [NN\_\_AA](../../../../NN__AA.md)

Read to use: [directory\_structure\_\_AA](../../pinfo/directory_structure/directory_structure__AA.md) (who owns a file or folder)

Read to change: [named\_agent\_lifecycle\_\_HLD](./docs/named_agent_lifecycle__HLD.md)

---

## Subsystems and their managers

Each line names a subsystem's page and the manager who owns the subsystem. An indented subsystem is part of the nearest unindented one above it. The table on this page, "Named Agent Roster", says what each manager is responsible for, and names all other named agents. What belongs to no subsystem goes to maintenance\_manager.

- [pinfo\_\_AA](../../pinfo/pinfo__AA.md) · pinfo\_manager
  - [docs\_system\_\_AA](../../pinfo/docs_system/docs_system__AA.md) · docs\_manager
  - [prose\_review\_\_AA](../../pinfo/prose_review/prose_review__AA.md) · prose\_review\_system\_manager
  - [glossaries\_\_AA](../../pinfo/glossaries/glossaries__AA.md) · glossaries\_manager
  - [directory\_structure\_\_AA](../../pinfo/directory_structure/directory_structure__AA.md) · directory\_structure\_manager
- [agent\_systems\_\_AA](../agent_systems__AA.md) · agent\_systems\_manager
  - [coordination\_\_AA](../coordination/coordination__AA.md) · coordination\_manager
  - [agent\_instructions\_\_AA](../agent_instructions/agent_instructions__AA.md) · agent\_instructions\_manager
- [code\_to\_design\_\_AA](../../code_to_design/code_to_design__AA.md) · code\_to\_design\_manager
- [design\_to\_main\_\_AA](../../design_to_main/design_to_main__AA.md) · design\_to\_main\_manager
  - [code\_review\_\_AA](../../design_to_main/code_review/code_review__AA.md) · code\_review\_system\_manager
  - [git\_and\_github\_\_AA](../../design_to_main/git_and_github/git_and_github__AA.md) · git\_and\_github\_manager
- [test\_systems\_\_AA](../../test_systems/test_systems__AA.md) · test\_systems\_manager
- [benchmark\_systems\_\_AA](../../benchmark_systems/benchmark_systems__AA.md) · benchmark\_systems\_manager
- [tools\_\_AA](../../tools/tools__AA.md) · tools\_manager
  - [meta\_tools\_\_AA](../../tools/meta_tools/meta_tools__AA.md) · meta\_tools\_manager
- [operations\_\_AA](../../operations/operations__AA.md) · operations\_manager
  - [setup\_\_AA](../../operations/setup/setup__AA.md) · setup\_manager
  - [maintenance\_\_AA](../../operations/maintenance/maintenance__AA.md) · maintenance\_manager
  - [efficiency\_\_AA](../../operations/efficiency/efficiency__AA.md) · efficiency\_manager
- [identity\_and\_security\_\_AA](../../identity_and_security/identity_and_security__AA.md) · identity\_and\_security\_manager
- [user\_experience\_\_AA](../../user_experience/user_experience__AA.md) · user\_experience\_manager
- [marketing\_\_AA](../../marketing/marketing__AA.md) · marketing\_manager
- [external\_projects\_\_AA](../../external_projects/external_projects__AA.md) · external\_projects\_manager
- external\_benchmarks\_\_AA (Drive only) · external\_benchmarks\_manager

## Named Agents (Clearer focus = Better results)

We use many named agents, so that problems can be solved by agents with focused context, bespoke skills, and specific persistent (AGENTS.md) and short term instructions.

- Where possible, agents use their name as their display and messaging name. Claude agents use their name as their **remote control name**.
- Currently we have these types of named agents, indicated by a suffix: one -leader, \<name\>\_manager, \<name\>\_expert, \<name\>\_coder, \<name\>\_test\_manager and \<name\>\_test\_coder. managers interact with users, and are responsible for the code, prose and data in their areas of responsibility, writing the design and the contract, and also the code where there is no coder yet, and designing and maintaining their companion -experts. experts are reporters, tasked with knowing everything in their subsystem, to answer other agents’ questions about them. Coders write a subsystem’s code, test managers decide what to test, and test coders write the tests. Every named agent on ned-box closes when it has no work that it can do now, because an open agent takes about a gigabyte of memory. A message to it starts it again. nn-leader, on the Mac, stays open. In the table, "Live?" says whether an agent has been created, not whether it is open now.
- Each named agent has its own Worktree. It’s Folder Name = Agent Name as in \~/NN-worktrees/\<agent-name\>. As worktrees are tied to their computers, agents are normally also tied to their computers, at least for now.
- When a named agent parks or hands off, it writes a session handoff note, which its next session gets at the start.
- When multiple agents are needed to load balance, in a single area of responsibility, the additional agents will be given a \_N suffix. (e.g., code\_review\_system\_manager\_2).
- As `NN` expands we will add more subsystems each with their own named agents. When in doubt, choose more agents with narrow areas over fewer with broad ones, because a narrow agent can keep its whole subsystem in its context. A manager also keeps `NN` organized: whatever belongs to its subsystem has one clear place to go and one agent who knows it. So a quiet manager stays, and having little to do is no reason to retire it. Combine two areas only if they are tightly coupled.
- agent\_systems\_manager creates new named agents, once the `user` has approved their rows here.

---

## 2. Named Agent Roster

| **Agent Name** | **Area of responsibility (matches name)** | **Live?** |
| --- | --- | --- |
| `agent_systems_manager` | agent setup, transcripts, pty-capture, warm starts, continuity, crash recovery, rewinds, idle nudges, cleanups, and the agent roster Instructions: agent\_systems\_manager\_\_instructions (Drive only). | yes |
| `agy-manager` | Gemini and Antigravity specific tools and systems | not yet |
| `claude-manager` | Claude specific tools and systems | not yet |
| `code_review_system_manager` | NN code review subsystem. Own the code-reviewer agents Instructions: NN code\_review\_system\_manager\_\_instructions (Drive only). | yes |
| `codex-manager` | Codex specific tools and systems | not yet |
| `docs_manager` | NN's prose itself: keeps docs, prompts and instructions correct, current and in the right place, and exports docs to Git. Child of pinfo\_manager. Instructions: docs\_manager\_\_instructions (Drive only). | yes |
| `efficiency_manager` | What our agents cost in tokens, time and CPU, and how to lower it ([efficiency\_\_AA](../../operations/efficiency/efficiency__AA.md)). | yes |
| `ghi-expert` | Answers questions, make suggestions, re NN GitHub issues.  `(queried via scripts/ghi-expert-ask.py)` | not yet |
| `mac-manager` | Systems and work specific to Mac, including synching to Ned-Box. This agent must reside on the mac | not yet |
| `maintenance_manager` | NN regular maintenance systems, from both scheduled (hourly-monthly) and rate limited. Includes backups and restores. Also src/nn/common/, and files that belong to no subsystem, such as pyproject.toml. A task that belongs to no subsystem it does itself or gives to the manager whom it fits best. Instructions: maintenance\_manager\_\_instructions (Drive only). | yes |
| `nn-leader` | Overall manager of NN Instructions: nn-leader\_\_instructions (Drive only). | yes |
| `prose_review_system_manager` | NN prose review subsystem including cold-read. Owns the prose-reviewer agents. Instructions: NN prose\_review\_system\_manager\_\_instructions (Drive only). | yes |
| `identity_and_security_manager` | Which accounts, tokens and permissions people, agents and tools use, and how we keep them safe ([identity\_and\_security\_\_AA](../../identity_and_security/identity_and_security__AA.md)). | yes |
| `state-machine-manager` | NN state machine subsystem | not yet |
| `test_systems_manager` | NN test systems used by all system tests and test agents Instructions: test\_systems\_manager\_\_instructions (Drive only). | yes |
| `tools_manager` | NN tool subsystem, internal NN tools and wrappers/MCP for external tools. Instructions: tools\_manager\_\_instructions (Drive only). | yes |
| `ubuntu-manager` | Systems and work specific to ned-box, which runs Ubuntu | not yet |
| `user_experience_manager` | How the user and the agents work together, and the interfaces they use ([user\_experience\_\_AA](../../user_experience/user_experience__AA.md)). | yes |
| `pinfo_manager` | All our information that isn’t code or data: docs, prompts, instructions and handoffs, and how we name, organize, write and review it ([pinfo\_\_AA](../../pinfo/pinfo__AA.md)). Works on the docs with the user directly. | yes |
| `code_to_design_manager` | Turning existing code, ours or someone else’s, into a design ([code\_to\_design\_\_AA](../../code_to_design/code_to_design__AA.md)). | yes |
| `design_to_main_manager` | Taking a design to an implementation on main: branches, pull requests, checks and merging ([design\_to\_main\_\_AA](../../design_to_main/design_to_main__AA.md)). Replaces the planned merge-manager. | yes |
| `operations_manager` | Keeping NN running ([operations\_\_AA](../../operations/operations__AA.md)). Setup, maintenance and efficiency have their own managers. | yes |
| `marketing_manager` | The website and our other public writing ([marketing\_\_AA](../../marketing/marketing__AA.md)). | yes |
| `external_projects_manager` | Making `NN` a harness that develops and improves other projects, not only itself: the plan, the boundary between `NN` and a project, and the work on each project ([external\_projects\_\_AA](../../external_projects/external_projects__AA.md)). | yes |
| `external_benchmarks_manager` | Competing in public benchmarks with `NN` as the harness: which ones `NN` enters, what `NN` needs to run there, and the trials, entries and results (external\_benchmarks\_\_AA (Drive only)). | yes |
| `setup_manager` | Setting NN up on its machines, upgrades and removal ([setup\_\_AA](../../operations/setup/setup__AA.md)). | yes |
| `benchmark_systems_manager` | Measuring what works best: experiments and A/B tests of our own methods ([benchmark\_systems\_\_AA](../../benchmark_systems/benchmark_systems__AA.md)). | yes |
| `glossaries_manager` | The words NN uses and where they are defined ([glossaries\_\_AA](../../pinfo/glossaries/glossaries__AA.md)). | yes |
| `directory_structure_manager` | Where every file and folder goes, in Git and in Drive ([directory\_structure\_\_AA](../../pinfo/directory_structure/directory_structure__AA.md)). | yes |
| `coordination_manager` | How agents work together: messages, waking, and calling another agent or model ([coordination\_\_AA](../coordination/coordination__AA.md)). | yes |
| `agent_instructions_manager` | Where each kind of agent instruction belongs, and what each coding agent loads and when ([agent\_instructions\_\_AA](../agent_instructions/agent_instructions__AA.md)). | yes |
| `git_and_github_manager` | How we use Git and GitHub: branches, worktrees, commits and pull requests ([git\_and\_github\_\_AA](../../design_to_main/git_and_github/git_and_github__AA.md)). | yes |
| `meta_tools_manager` | Tools that blend code and prompts: how to design them and which to build ([meta\_tools\_\_AA](../../tools/meta_tools/meta_tools__AA.md)). | yes |
| `efficiency_test_manager` | Decides what to test in efficiency, from [efficiency\_\_contract](../../operations/efficiency/docs/efficiency__contract.md), and judges failures. Reads the design too, but never the code. | yes |
| `identity_and_security_test_manager` | Decides what to test in identity\_and\_security, from identity\_and\_security\_\_contract (Drive only), and judges failures. Reads the design too, but never the code. | yes |
| `agent_systems_test_manager` | Decides what to test in agent\_systems, from agent\_systems\_\_contract (Drive only), and judges failures. Reads the design too, but never the code. | yes |
| `code_review_system_test_manager` | Decides what to test in code\_review, from code\_review\_\_contract (Drive only), and judges failures. Reads the design too, but never the code. | yes |
| `git_and_github_test_manager` | Decides what to test in git\_and\_github, from git\_and\_github\_\_contract (Drive only), and judges failures. Reads the design too, but never the code. | yes |
| `maintenance_test_manager` | Decides what to test in maintenance, from maintenance\_\_contract (Drive only), and judges failures. Reads the design too, but never the code. | yes |
| `docs_test_manager` | Decides what to test in the docs\_system subsystem, from docs\_system\_\_contract (Drive only), and judges failures. Reads the design too, but never the code. | yes |
| `prose_review_system_test_manager` | Decides what to test in prose\_review, from prose\_review\_\_contract (Drive only), and judges failures. Reads the design too, but never the code. | yes |
| `test_systems_test_manager` | Decides what to test in test\_systems, from test\_systems\_\_contract (Drive only), and judges failures. Reads the design too, but never the code. | yes |
| `tools_test_manager` | Decides what to test in tools, from tools\_\_contract (Drive only), and judges failures. Reads the design too, but never the code. | yes |
| `design_to_main_test_manager` | Decides what to test in merging (design\_to\_main/merge), from design\_to\_main\_\_contract (Drive only), and judges failures. Reads the design too, but never the code. | yes |
| `agent_systems_coder` | Writes all the code of agent\_systems except the tests, from its design and contract, and brings it to main. Never reads the tests. Works for agent\_systems\_manager. | yes |
| `agent_systems_test_coder` | Writes the tests of agent\_systems that its test\_manager gives it, from the contract and the test plan. Reads the design too, but never the code. Works for agent\_systems\_test\_manager. | yes |
| `gdocs_tools_coder` | Writes all the code of gdocs\_tools except the tests, from its design and contract, and brings it to main. Never reads the tests. Works for tools\_manager. | yes |
| `jhawk_manager` | JHawk, the `user`'s web app for recorded routes, as `NN`'s first outside project: its plan, open work, code and tests. Works for external\_projects\_manager. | yes |
| `gdocs_tools_test_coder` | Writes the tests of gdocs\_tools that its test\_manager gives it, from tools\_\_contract (Drive only) and tools\_\_test\_plan (Drive only). Reads the design too, but never the code. Works for tools\_test\_manager. | yes |
| `prose_review_system_test_coder` | Writes the tests of prose\_review that its test\_manager gives it, from the contract and the test plan. Reads the design too, but never the code. Works for prose\_review\_system\_test\_manager. | yes |
| `prose_review_system_coder` | Writes all the code of prose\_review except the tests, from its design and contract, and brings it to main. Never reads the tests. Works for prose\_review\_system\_manager. | yes |
