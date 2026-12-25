# NN Agents Roster

Index: [NN Home](../../../../NN__AA.md) · #suggest

Owner: agent-ops-manager · Status: #aspirational · Parent Doc: [NN Directory Structure](../../PIA/directory_structure/directory_structure__AA.md) · Lifecycle: [NN Named Agent Lifecycle\_\_hld](./docs/named_agent_lifecycle__HLD.md) · GitHub Identities: [github\_accounts\_and\_tokens\_\_hld](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)

**Reference (Obsolete):** [nedsnodes-agent-seat-model.md](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-agent-seat-model.md)

---

## Named Agents (Clearer focus = Better results)

We use many named agents, so that problems can be solved by agents with focused context, bespoke skills, and specific persistent ([agents.md](http://agents.md)) and short term instructions.

- Where possible, agents use their name as their display and messaging name. Claude agents use their name as their **remote control name**.
- Currently we have four types of named agents, indicated by a suffix: one -leader, \<name\>-manager, \<name\>-expert and \<name\>-tester. managers interact with users, and are responsible for writing and maintaining the code, prose and data in their areas of responsibility, and designing and maintaining their companion -experts. experts are reporters, tasked with knowing everything in their system, to answer other agents’ questions about them. Testers own each system’s test system.
- Each named agent has its own Worktree. It’s Folder Name = Agent Name as in \~/NN-worktrees/\<agent-name\>. As worktrees are tied to their computers, agents are normally also tied to their computers, at least for now.
- Each named agent also has a checkpoint doc in the NN Drive folder, titled NN NAME\_\_checkpoint (for example NN agent-ops-manager\_\_checkpoint): its saved state, which it rewrites to save a checkpoint and reads first on every start. named\_agent\_create makes it.
- When multiple agents are needed to load balance, in a single area of responsibility, the additional agents will be given a -N suffix. (e.g., code-review-manager-2).
- As NN expands we will add more systems each with their own named agents.
- The obsolete NedsNodes used a database and code to manage agents. NN will need this too. Agents will need to able create named agents, exit them when they are not needed (to free up memory), resume them when they are needed again.

---

## 2. Named Agent Roster

| **Agent Name** | **Area of responsibility (matches name)** | **Live?** |
| --- | --- | --- |
| `agent-ops-manager` | agent setup, transcripts, pty-capture, warm starts, continuity, crash recovery, rewinds, idle nudges, cleanups, and the agent roster Instructions: NN agent-ops-manager\_\_instructions. | yes |
| `agy-manager` | Gemini and Antigravity specific tools and systems | not yet |
| `claude-manager` | Claude specific tools and systems | not yet |
| `merge-manager` | How we setup and use git, github and NN’s merge system.. Owns the merge system: the merge tool, its rules, the GitHub rulesets and the scheduled merge job, which is plain code with no model; runs only when that system changes. | not yet |
| `code-review-manager` | NN code review system. Own the code-reviewer agents Instructions: NN code-review-manager\_\_instructions. | yes |
| `codex-manager` | Codex specific tools and systems | not yet |
| `documentation-manager` | NN gdoc based documentation system. Instructions: NN documentation-manager\_\_instructions. | yes |
| `efficiency-manager` | Looks and advises on efficiency improvements, excluding user efficiency, CPU, tokens, speed, etc. Instructions: NN efficiency-manager\_\_instructions. | yes |
| `ghi-expert` | Answers questions, make suggestions, re NN GitHub issues.  `(queried via scripts/ghi-expert-ask.py)` | not yet |
| `mac-manager` | Systems and work specific to Mac, including synching to Ned-Box. This agent must reside on the mac | not yet |
| `maintenance-manager` | NN regular maintenance systems, from both scheduled (hourly-monthly) and rate limited. Includes backups and restores. Instructions: NN maintenance-manager\_\_instructions. | yes |
| `misc-manager` | Systems and tasks not covered by other named agents | not yet |
| `nn-leader` | Overall manager of NN Instructions: NN nn-leader\_\_instructions. | yes |
| `nn-setup-manager` | NN system initialization,set up, upgrades, teardown and removal | not yet |
| `prose-review-manager` | NN prose review system including cold-read. Owns the prose-reviewer agents. Instructions: NN prose-review-manager\_\_instructions. | yes |
| `security-manager` | security systems, audits and maintenance | not yet |
| `state-machine-manager` | NN state machine system | not yet |
| `test-systems-manager` | NN test systems used by all system tests and test agents Instructions: NN test-systems-manager\_\_instructions. | yes |
| `tools-manager` | NN tool system, internal NN tools and wrappers/MCP for external tools. Instructions: NN tools-manager\_\_instructions. | yes |
| `ubuntu-manager` | Systems and work specific the the ubuntu based Ned-Box | not yet |
| `user-ruling-manager` | System to turn user statements into actionable guidance and rulings. | not yet |
| `ux-manager` | UI systems, including the dispatcher process, which dispatches tasks from the user. | not yet |
