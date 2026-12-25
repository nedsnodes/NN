Index: [NN\_home](../../../NN__AA.md) (this doc exports to docs/skills-list.md) · Owner: tools-manager · Status: #live · #edit · #last-edit: 2026-12-21 · #last-fast-review: pending · #last-full-review: pending

Related: [tools\_\_list](./tools__list.md) · [NN\_glossary](../PIA/glossaries/docs/NN_glossary.md) · [agent\_instructions\_\_aa](../agent_systems/agent_instructions/agent_instructions__AA.md)

---

The skills NN needs. A skill is a named, reusable procedure an agent invokes as /\<skill-name\>; a meta-tool based skill puts its mechanical steps in code and leaves only judgment to CPC steps or mini-agents. None of these is built yet in NN 2.0.

| **Skill** | **What it does** | **Status** |
| --- | --- | --- |
| **/advisor-consult** | **Lets agy and codex do what Claude Code's advisor tool does: before committing to an approach and again before declaring done, send the task, plan and evidence to the strongest model in the agent's own family (for codex, gpt-6.2-astra; for agy, the top Gemini tier) and act on its advice. The skill builds the context bundle, because unlike Claude's advisor no transcript is forwarded automatically. Worth measuring like cold\_read\_\_hld: with and without the consult, scored on review findings and cost** | **#aspirational** |
| **/call-agent** | **Before an agent briefs another agent or a mini-agent, picks whom to address a scratchpad entry to, or starts a scratchpad watcher: picks the channel (scratchpad entry, mini\_agent\_start, cold-read, review launcher), and gives the cold-brief, recipient and watcher (--once) rules. Replaces AGENTS.md's 'Call another agent or watch a scratchpad' router row; on a replayed 160k-token context it fired on 9 of 9 should-trigger prompts and 0 of 6 controls, while the row led to 0 HLD reads. File: .agents/skills/call-agent/SKILL.md (master NN call-agent SKILL.md\_\_instructions; see coordination\_\_hld)** | **#live** |
| /cold-read | Cold-reads a doc with fresh reader mini-agents (cold\_read\_change\_list\_write), then triages their findings and applies them as one change list with nn-gdocs change-list-apply. File: .agents/skills/cold-read/SKILL.md (see [prose\_review\_\_aa](../PIA/prose_review/prose_review__AA.md)) | #live |
| /explain | Re-explains a message the reader couldn't follow | #aspirational |
| /find-info | Meta-tool based skill that finds a file or information in a backup, file, log, transcript or document | #aspirational |
| /find-missing-file | Meta-tool based skill an agent runs before it reports that it cannot find a file; searches Git, backups, and so on | #aspirational |
| /ghi-write | Runs before any write or edit to a GitHub issue, so the issue follows NN's GHI procedures | #aspirational |
| /handoff | Writes the session-handoff that a successor agent-session reads when it starts | #aspirational |
| /hld-from-code | Writes a high-level design (HLD) from existing code; the method will be written the first time we run it | #aspirational (Needed) |
| /hld-write | Meta-tool based skill that writes or updates a high-level design (HLD) | #aspirational |
| /pr-review-write | Meta-tool based skill that writes or updates a PR review | #aspirational |
| /sanity-check | Simplifies, cleans up or stress-tests a design | #aspirational |

Open question (#open-question): [naming\_rules](../PIA/naming/naming__AA.md) put the object before the action in names browsed in sorted lists (ghi-write, hld-write, pr-review-write). /find-info, /find-missing-file and /sanity-check put the action first. Rename them (for example /info-find, /missing-file-find), or exempt skill names?
