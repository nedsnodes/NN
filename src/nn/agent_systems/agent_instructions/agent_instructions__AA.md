Parent: [agent\_systems\_\_AA](../agent_systems__AA.md) · Exports To: src/nn/agent\_systems/agent\_instructions/agent\_instructions\_\_AA.md · Owner: agent\_instructions\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T05:51Z · #last\_fast\_review: pending · #last\_full\_review: pending

Related: [NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md) · [file\_subtypes\_\_glossary](../../PIA/naming/docs/file_subtypes__glossary.md) · [agents\_roster](../named_agents/agents_roster.md) · [coordination\_\_AA](../coordination/coordination__AA.md)

---

## 1. What Agent Instructions Are

Agent-instructions are the prompts and Markdown files that instruct agents: AGENTS.md, CLAUDE.md, skills, \_\_instructions.md and \_\_prompt.md files, initial-agent-instructions, mini-agent prompts, and one-off prompts. Choose where an instruction lives by how long it must last and who must see it.

## 2. Where Each Instruction Belongs

| **Kind** | **Where it lives** | **Use it when** |
| --- | --- | --- |
| **mini-agent prompt** | **A \_\_prompt.md file read by a meta-tool at runtime (see file\_subtypes\_\_glossary)** | **The instruction is one judgment step inside a code-driven workflow; the code does the mechanical steps** |
| Durable (long-term) | The agent's local AGENTS.md or CLAUDE.md | The rule applies to every session in that checkout |
| Initial-agent-instructions | The prompt that starts an agent or subagent | You want the instruction forgotten once it no longer applies |
| One-off prompt | A single-use prompt, such as a brief to a subagent or another agent; never committed to Git | A one-time task; opening briefs get a fast cold-read first |
| Per-launch (headless) | Claude: --append-system-prompt, or -p with a prompt, from the CLI | Scripted or headless runs that launch the same agent with varying instructions; store them in \_\_instructions.md files, or build them from \_\_instructions.md or \_\_prompt.md files |
| Skill | A named, reusable procedure an agent invokes as /\<skill-name\> (see skills\_\_list) | The same multi-step procedure is needed again and again, by any agent |
| Task file | A task Markdown file the agent is pointed at (for Claude, @\<task-name\>.md) | The instructions are long, the work spans several sessions or a restart, or the agent should update the file as it goes (checking off steps, noting decisions) |

A task file survives context compaction because the agent can re-read it, and edit it mid-task if it has the right tools. It is a good choice for long, complex tasks. Archive the task file when the task is done.

## 3. Rules That Apply to All Kinds

- Write for a fresh reader: an instruction must not depend on context the agent will not have (see [NN\_principles](../../common/docs/NN_principles.md) › NN\_principles).
- Prefer enforcement over prose: if an instruction is a do-or-don't rule that keeps being broken, enforce it in code instead (structure or a default beats a block, a block beats a reminder, and any of those beats a line of prose).
- Opening briefs to another agent get a fast cold-read (see [coordination\_\_AA](../coordination/coordination__AA.md)).

## 4. Keep AGENTS.md Lean

- Everything in AGENTS.md (and CLAUDE.md) is loaded on every turn, so every line has a permanent token cost. Keep only the bare minimum of always-on invariants, plus a short router table of the form "Before you do X, read Y". Rules leave AGENTS.md as they are mechanized, one step at a time: a router row becomes a skill, and a skill becomes a meta-tool node or a DIC hook. [NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md) and [naming\_\_AA](../../PIA/naming/naming__AA.md) are fundamental enough to be always-on, as a one-line pointer rather than copied content. An instruction file drafted in Google Docs gets an extra scrub when it is exported to Git: no header, no #aspirational parts, no designer-only text (see [documentation\_\_AA](../../PIA/prose_info/documentation__AA.md) › Exporting Instruction Files).
- \## 5. Every Instruction Has a Google Doc Master
- The user, 2026-12-08: "if there are local Claudes or per named agent instructions or prompts or whatever, those should all be GDocs that I can review. I think they can all be editable. I will, if I need to check them, I can check them at my leisure, and if I decide I want to change them from edit to suggest, I will do that, but they can all start off as editable."
- The user, 2026-12-09: "All agent initial instruction files should be gdocs in the gdoc graph that we all can read." So each master is linked from this section, not only named.
- So every instruction file an agent loads has a Drive master, #edit by default, and the local file is an export of it. Edit the doc, then re-export; never edit the local copy. Masters today:
- Each named agent: NN NAME\_\_instructions, exported to \~/.config/nn-agents/NAME\_\_instructions.md on the agent's machine. Today: NN nn-leader\_\_instructions (Drive only) (Mac); NN agent-ops-manager\_\_instructions (Drive only), NN code-review-manager\_\_instructions (Drive only), NN prose\_info\_manager\_\_instructions (Drive only), NN efficiency-manager\_\_instructions (Drive only), NN maintenance-manager\_\_instructions (Drive only), NN prose-review-manager\_\_instructions (Drive only), NN test-systems-manager\_\_instructions (Drive only) and NN tools-manager\_\_instructions (Drive only) (ned-box).
- The Mac's \~/.claude/CLAUDE.md: NN Mac Claude CLAUDE.md\_\_instructions (Drive only).
- ned-box's \~/.claude/CLAUDE.md: NN ned-box Claude CLAUDE.md\_\_instructions (Drive only).
- agy's \~/.gemini/config/GEMINI.md, which Antigravity loads at start together with \~/.gemini/config/AGENTS.md (a symlink to the Mac's \~/NN/AGENTS.md, so its master is the AGENTS.md line below; agy checked both on 2026-12-09): NN agy GEMINI.md\_\_instructions (Drive only).
- The Mac's \~/.codex/AGENTS.md (codex): NN Mac Codex AGENTS.md\_\_instructions (Drive only).
- AGENTS.md: [NN AGENTS.md](../../../../AGENTS.md) (#suggest, exported to Git).
- The mini-agent prompts and skills have plain-text masters: below the doc's header rule is the file's exact source, not formatted text, because Markdown import and export would break a skill's YAML front matter and code fences. plain\_text\_masters\_export writes them into the repo (accepted text only), and the change reaches main through a reviewed PR; a merge skill change also needs a second model family's approval, because the skill is a gate file (merge\_\_HLD). Masters: NN merge SKILL.md\_\_instructions (Drive only), NN cold-read SKILL.md\_\_instructions (Drive only), NN call-agent SKILL.md\_\_instructions (Drive only), NN root-cause SKILL.md\_\_instructions (Drive only), NN pull\_request\_mini\_agent\_review\_\_prompt (Drive only), NN public\_name\_vetting\_\_prompt (Drive only), NN cold\_read\_\_answer\_format\_\_prompt (Drive only), NN cold\_read\_\_defect\_hunt\_\_prompt (Drive only), NN cold\_read\_\_fast\_clarify\_\_prompt (Drive only) and NN failed\_calls\_digest\_\_prompt (Drive only), plus the instruction text that tools build into their prompts for named agents, documentation-expert and mini-agents: NN named\_agent\_start\_\_opening\_\_prompt (Drive only), NN named\_agent\_start\_\_provenance\_\_prompt (Drive only), NN named\_agent\_start\_context\_\_preloaded\_\_prompt (Drive only), NN named\_agent\_start\_context\_\_skip\_hello\_\_prompt (Drive only), NN named\_agent\_start\_context\_\_entries\_\_prompt (Drive only), NN named\_agent\_context\_handoff\_hook\_\_prompt (Drive only), NN browser\_use\_runbook\_hook\_\_prompt (Drive only), NN documentation\_expert\_\_system\_\_prompt (Drive only), NN documentation\_expert\_\_warm\_\_prompt (Drive only), NN documentation\_expert\_\_refresh\_\_prompt (Drive only), NN documentation\_expert\_\_refresh\_deleted\_\_prompt (Drive only), NN mini\_agent\_start\_\_prompt (Drive only), NN cold\_read\_\_fast\_clarify\_\_zero\_context\_\_prompt (Drive only), NN cold\_read\_\_defect\_hunt\_\_zero\_context\_\_prompt (Drive only), NN cold\_read\_\_zero\_context\_pack\_\_prompt (Drive only) and NN pull\_request\_review\_\_agy\_brief\_\_prompt (Drive only), and NN pull\_request\_review\_\_codex\_opening\_\_prompt (Drive only). One more plain-text master: NN nn-gdocs MCP\_\_instructions (Drive only), the server instructions the nn-gdocs MCP server sends to every agent that loads it. Only the experiments/cold\_read\_prompt\_ab arm prompts stay in Git, as a finished experiment's fixed inputs.
