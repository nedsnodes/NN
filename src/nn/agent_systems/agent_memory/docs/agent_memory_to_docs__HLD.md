Parent: [agent\_systems\_\_AA](../../agent_systems__AA.md) · Exports To: src/nn/agent\_systems/agent\_memory/docs/agent\_memory\_to\_docs\_\_HLD.md · Owner: agent\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T16:00Z · #last\_fast\_review: 2026-12-26T06:44Z · #last\_full\_review: 2026-12-26T06:44Z

Related: [agent\_session\_continuity\_\_HLD](./agent_session_continuity__HLD.md) · [agent\_instructions\_\_AA](../../agent_instructions/agent_instructions__AA.md) · [skills\_\_list](../../../tools/skills__list.md) · [merge\_\_HLD](../../../design_to_main/merge/docs/merge__HLD.md) · [AGENTS](../../../../../AGENTS.md)

---

# Moving agents' memories into docs: the design, and what is left

An agent's memory here means what the program it runs in saves by itself between sessions: Claude Code's auto-memory, Codex's memories and Antigravity's Knowledge Items. NN's rule is to use none of it; section 2 says where it is off. A rule that should last goes where the user can see and change it, so never save a memory, not even a one-line pointer to a doc. What an agent saves for its own next session is in [agent\_session\_continuity\_\_HLD](./agent_session_continuity__HLD.md).

## 1. Where a Rule Goes Instead

- When an agent learns something that should last, it writes it in the doc where a reader would look for it. [PIA\_\_runbook](../../../PIA/docs/PIA__runbook.md), "Put Something in Its Place", says how to find that doc. If the doc is `#suggest`, the agent makes a suggestion, and the rule waits for the user's yes. Until then it stays in the agent's handoff doc, under the lessons not yet in a doc. If the user says no, the agent deletes it there.
- If prose isn't enough, [agent\_instructions\_\_AA](../../agent_instructions/agent_instructions__AA.md) §3 and [agent\_context\_loading\_\_best\_practices](../../agent_instructions/docs/agent_context_loading__best_practices.md) say what is stronger, such as a check in a tool, a hook or a skill.
- A skill doesn't always load: Claude decides from the skill's description whether it fits the task. If a rule must come up every time, use a hook. Skills and hooks here mean Claude's. For a rule that must also reach Codex or Antigravity every time, use AGENTS.md or a check in the tool itself.

## 2. What Is Done

- Claude Code (checked on both machines on 2026-12-25): auto-memory is off for NN, by "autoMemoryEnabled": false in the repo's .claude/settings.json. On the Mac, only \~/NN was checked, not the worktrees. A worktree that hasn't been updated since 2026-12-08 lacks the setting until it is updated to main. AGENTS.md, CLAUDE.md and skills still load.
- Codex (checked on both machines on 2026-12-25): its memories feature is off for everything the user does in Codex, not only for NN. The command codex features list shows it as memories, false. Its store on ned-box is empty. The Mac's still has old files; section 3 says what is in them.
- Antigravity (checked on both machines on 2026-12-25): none are saved now. Whether a setting can turn them off is open (section 3).

## 3. What Is Left

- Two sets of old files are still on the Mac, and nn-leader asks the user whether to delete each. Nothing is deleted before the user's yes. (1) Claude's memories for NN, in \~/.local/state/nn-agents/retired-memory-2026-12-08/, where nn-leader moved them that day. Their rules are settled. (2) Codex's memories, in \~/.codex/memories/, about 90 KB. nn-leader read the summary, the headings and the user's preferences: all are about the user's older projects, and none mentions NN. It didn't read every line, so a rule that would suit NN could still be there. Deleting these also deletes what Codex remembered for those older projects.
- The user's other projects still use auto-memory, because the setting is only in NN's repo. Turning it off for them is the user's choice.
- agent\_systems\_manager finds out whether Antigravity has a setting that turns Knowledge Items off, and turns them off for NN if it has. Until then, only NN's rule forbids them.
