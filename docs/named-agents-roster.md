# NN Agents Roster

Index: [NN Home](./README.md) · #suggest

Owner: agent-ops-manager · Status: #aspirational · Parent Doc: [NN Directory Structure](./directory-structure.md) · Lifecycle: [NN Named Agent Lifecycle\_\_hld](./named-agent-lifecycle__hld.md) · GitHub Identities: [NN GitHub Identities & Permissions](./github-identities-and-permissions.md)

**Reference (Obsolete):** [nedsnodes-agent-seat-model.md](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-agent-seat-model.md)

---

## Named Agents (Clearer focus = Better results)

We use many named agents, so that problems can be solved by agents with focused context, bespoke skills, and specific persistent ([agents.md](http://agents.md)) and short term instructions.

- Where possible, agents use their name as their display and messaging name. Claude agents use their name as their **remote control name**.
- Currently we have four types of named agents, indicated by a suffix: one -leader, \<name\>-manager, \<name\>-expert and \<name\>-tester. managers interact with users, and are responsible for writing and maintaining the code, prose and data in their areas of responsibility, and designing and maintaining their companion -experts. experts are reporters, tasked with knowing everything in their system, to answer other agents’ questions about them. Testers own each system’s test system.
- Each named agent has its own Worktree. It’s Folder Name = Agent Name as in \~/NN-worktrees/\<agent-name\>. As worktrees are tied to their computers, agents are normally also tied to their computers, at least for now.
- When multiple agents are needed to load balance, in a single area of responsibility, the additional agents will be given a -N suffix. (e.g., code-review-manager-2).
- As NN expands we will add more systems each with their own named agents.
- The obsolete NedsNodes used a database and code to manage agents. NN will need this too. Agents will need to able create named agents, exit them when they are not needed (to free up memory), resume them when they are needed again.

---

## 2. Named Agent Roster

| **Agent Name** | **Area of responsibility (matches name)** |
| --- | --- |
| `agent-ops-manager` | agent setup, transcripts, pty-capture, warm starts, continuity, crash recovery, rewinds, idle nudges, cleanups, and the agent roster |
| `agy-manager` | Gemini and Antigravity specific tools and systems |
| `claude-manager` | Claude specific tools and systems |
| `merge-manager` | How we setup and use git, github and NN’s merge system.. Owns the merge system: the merge tool, its rules, the GitHub rulesets and the scheduled merge job, which is plain code with no model; runs only when that system changes. |
| `code-review-manager` | NN code review system. Own the code-reviewer agents |
| `codex-manager` | Codex specific tools and systems |
| `documentation-manager` | NN gdoc based documentation system. |
| `efficiency-manager` | Looks and advises on efficiency improvements, excluding user efficiency, CPU, tokens, speed, etc. |
| `ghi-expert` | Answers questions, make suggestions, re NN GitHub issues.  `(queried via scripts/ghi-expert-ask.py)` |
| `mac-manager` | Systems and work specific to Mac, including synching to Ned-Box. This agent must reside on the mac |
| `maintenance-manager` | NN regular maintenance systems, from both scheduled (hourly-monthly) and rate limited. Includes backups and restores. |
| `misc-manager` | Systems and tasks not covered by other named agents |
| `nn-leader` | Overall manager of NN |
| `nn-setup-manager` | NN system initialization,set up, upgrades, teardown and removal |
| `prose-review-manager` | NN prose review system including cold-read. Owns the prose-reviewer agents. |
| `security-manager` | security systems, audits and maintenance |
| `state-machine-manager` | NN state machine system |
| `test-systems-manager` | NN test systems used by all system tests and test agents |
| `tools-manager` | NN tool system, internal NN tools and wrappers/MCP for external tools. |
| `ubuntu-manager` | Systems and work specific the the ubuntu based Ned-Box |
| `user-ruling-manager` | System to turn user statements into actionable guidance and rulings. |
| `ux-manager` | UI systems, including the dispatcher process, which dispatches tasks from the user. |
