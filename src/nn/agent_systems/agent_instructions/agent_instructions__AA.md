Owner: agent_instructions_manager

Parent: [agent\_systems\_\_AA](../agent_systems__AA.md)

To use or change agent\_instructions, read: [agent\_instruction\_masters\_\_list](./agent_instruction_masters__list.md) · [agent\_context\_loading\_\_best\_practices](./docs/agent_context_loading__best_practices.md) · [rule\_enforcement\_\_best\_practices](./docs/rule_enforcement__best_practices.md)

To change how agent\_instructions itself works (its rules, code or tests), also read: [agent\_instructions\_\_HLD](./docs/agent_instructions__HLD.md) · agent\_start\_docs\_\_HLD (Drive only)

---

# Where an agent instruction belongs, and how to add or change one

## 1. What Agent Instructions Are

Agent instructions are any text that tells agents what to do: AGENTS.md, CLAUDE.md, skills, \_\_instructions.md and \_\_prompt.md files, prompts, task files, and the text that hooks and MCP servers send. How and when each reaches the agent, and which channel to pick: [agent\_context\_loading\_\_best\_practices](./docs/agent_context_loading__best_practices.md).

## 2. Where Each Instruction Belongs

Choose by how long the instruction must last and who must see it.

| **Kind** | **Where it lives** | **Use it when** |
| --- | --- | --- |
| **mini-agent prompt** | **A \_\_prompt.md file that a program reads at runtime** | **It is one judgment step inside a code-driven workflow; the code does the mechanical steps** |
| Rule for every session | AGENTS.md or CLAUDE.md (section 4) | It applies to every session in that checkout, or, for \~/.claude/CLAUDE.md, \~/.codex/AGENTS.md and \~/.gemini/config/GEMINI.md, to every session of that tool on that machine |
| Named agent's instructions | NAME\_\_instructions (section 6) | It applies to every session of one named agent. A rule for all named agents, or for all of one kind, goes in the texts that they share (section 6) |
| Start prompt | The prompt that starts an agent or subagent | It matters to one session only, so later sessions shouldn't load it |
| One-off prompt | A single-use prompt, such as a brief to a subagent or another agent; never committed to Git | A short one-time task that one session can finish |
| Per-launch (headless) | Claude: -p with the task's prompt, and --append-system-prompt for standing instructions | Scripted or headless runs that launch the same agent with varying instructions; store them in \_\_instructions.md files, or build them from \_\_instructions.md or \_\_prompt.md files |
| Skill | A named, reusable procedure an agent invokes as /\<skill-name\> (see [skills\_\_list](../../tools/skills__list.md)) | The same multi-step procedure is needed again and again, by any agent |
| Path-scoped rule | .claude/rules/ or .agents/rules/. NN has none | Don't use it. Claude Code doesn't load it for most shell commands, so an agent can change a file without seeing the file's rule. Use a hook or a tool's output instead |
| Task file | A task Markdown file the agent is pointed at (for Claude, @\<task-name\>.md) | The instructions are long, the work may outlast one session or a restart, or the agent should update the file as it goes (checking off steps, noting decisions). The agent can read it again after a compaction. Remove it when the task is done |

A text that a hook or a tool sends stays in its code if it is a sentence or two. A longer one goes in a \_\_prompt.md file. The exception is a subsystem with a \_\_messages.md file, such as git\_and\_github\_\_messages.md: there, the messages that its hooks and commands show agents, such as refusals and reminders, short and long, are in that one file, with a section for each. Only short errors without a next step stay in the code. Prompts for mini-agents stay in \_\_prompt.md files. Move a subsystem's messages to such a file only when its programs are being rewritten anyway and many of its messages say what to do next.

## 3. Rules That Apply to All Kinds

- Write for a fresh reader: an instruction must not depend on context the agent will not have (see [NN\_\_AA](../../../../NN__AA.md)).
- Prefer enforcement over prose: if an instruction is a do-or-don't rule that keeps being broken, enforce it in code instead (structure or a default beats a block, a block beats a reminder, and any of those beats a line of prose). How to choose and build one is in [rule\_enforcement\_\_best\_practices](./docs/rule_enforcement__best_practices.md).
- Opening briefs to another agent get a fast cold-read (see [coordination\_\_AA](../coordination/coordination__AA.md)).

## 4. Keep AGENTS.md Lean

- AGENTS.md and CLAUDE.md are in the context at every turn of each session that loads them, so every line has a permanent token cost. Keep each of them under 100 lines: agents follow a longer one less well. Keep only very important instructions that can't reach the agent in a simpler or more timely way. Put every other rule for all agents in a tool, a hook (`block_and_retry` or `undo_and_fix`, defined in [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md)) or a skill, or, if it only guides judgment, in the doc on its subject. Point to [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md) and [naming\_\_AA](../../pinfo/naming__AA.md) in one line, without copying them.

## 5. Every Instruction Has a Google Doc Master

Every instruction or prompt that agents load again and again has a Google Doc master, which the user can review: [agent\_instruction\_masters\_\_list](./agent_instruction_masters__list.md) links them all. These need none: \_\_messages.md files, which are written in Git (section 2), one-off prompts, task files, and messages of a sentence or two in a tool's or hook's code.

- To change one, edit the doc, never the exported file, because an export can overwrite it. If someone has already edited a file of yours, move that change into the doc before you export. In a `#suggest` doc, suggest the change. Agents get it from the next export on (for a file in the repo, once that export is merged), also before the `user` has accepted it.
- A skill, prompt, shared text (section 6) or the nn-gdocs server's instructions: below the horizontal line under the doc's header stands the file's exact source, so write it there as plain text, not formatted. To export it, from the root of your worktree, run uv run --project \~/NN python -m nn.pinfo.docs\_system.plain\_text\_masters\_export. It includes the masters' pending suggestions. It doesn't rewrite a file that was changed only in Git, but names it in changed\_only\_in\_git. If the file is yours, move its change into the doc, or, if the doc is right, run the export again with --master\_is\_right FILE. If it is another agent's, tell that agent. Leave files that the export rewrites because of other agents' changes out of your commit, and open a PR.
- A file outside the repo, such as a CLAUDE.md or NAME\_\_instructions.md, is exported once a day, and an agent's own doc also at each start of that agent. To do it now, run uv run --project \~/NN python -m nn.operations.maintenance.instructions\_export\_drift\_check --apply on the machine that holds the copy.
- The repo's AGENTS.md: suggest the change in its master, [AGENTS](../../../../AGENTS.md). Never edit it directly. Then tell agent\_instructions\_manager, who exports it, with its pending suggestions, through a reviewed PR that doesn't need the user's yes ([docs\_system\_\_AA](../../pinfo/docs_system/docs_system__AA.md), section 10).
- To add a master: create the doc with nn-gdocs create TITLE --beside DOC --from-md FILE, where DOC is a doc in the folder that the new one belongs in, from a file with just these lines: "Parent: " and a link to the page above it, a blank line, ---, a blank line and BODY\_GOES\_HERE. Then replace BODY\_GOES\_HERE by the file's exact source with one nn-gdocs doc\_change\_list\_apply (its --help gives the format), whose find is "\\nBODY\_GOES\_HERE", line break included: without it, the exported file starts with an extra blank line. Don't import the source itself as Markdown, because that drops text in angle brackets and pairs of asterisks. Link it in [agent\_instruction\_masters\_\_list](./agent_instruction_masters__list.md). For one with a file in the repo, also add it to PLAIN\_TEXT\_MASTERS in the code of plain\_text\_masters\_export, make the file, empty, if there is none yet, and export it the first time with your worktree's own code, which has the new entry: the same command without --project \~/NN. For a file outside the repo that isn't a NAME\_\_instructions.md, ask maintenance\_manager to add it to the lists in instructions\_export\_drift\_check: MACHINE\_FILE\_COPIES, and for a file on the Mac also MAC\_MACHINE\_FILE\_COPIES. Then create the file on its machine, empty: the daily check fills and updates it, but skips a file that is missing.

## 6. A Named Agent's Instructions

- The doc has two parts, each under a heading with exactly that name. Durable goes into the system prompt, so keep it short: who the agent is, what it owns, whom it works with and what it must never do. At the Start goes into the first prompt of a new session: what the agent needs only once, such as what to read first. Nothing else in the doc reaches the agent.
- Leave out a rule that reaches every agent in time anyway, through AGENTS.md, a skill, a tool's output or the shared texts, such as what waits for the user or how to message another agent. The copies go out of date.
- The shared texts are added after Durable: named\_agent\_standing\_text\_\_prompt (Drive only) for all, and test\_manager\_standing\_text\_\_prompt (Drive only), coder\_standing\_text\_\_prompt (Drive only) or test\_coder\_standing\_text\_\_prompt (Drive only) for one kind. In them, {name} stands for the agent's name. In named\_agent\_standing\_text\_after\_compaction\_\_prompt (Drive only), which is added last and says what to do after a compaction, {instructions} is the path of the agent's instructions file. In all of these texts, write every other brace twice.
- When a change takes effect: At the Start, in the agent's next new session. Durable and the shared texts, at its next start (also one that reopens an old session) or after its next compaction, whichever comes first. Durable must first be exported (section 5), and a shared text exported, merged and in \~/NN.
- Once a day, make all the waiting changes to the system prompts of coders and test\_coders in one go. These are changes to Durable in their instructions, or to a shared text that either kind gets (all of the above except test\_manager\_standing\_text\_\_prompt (Drive only)). A parked coder or test\_coder is reopened in its old session with the newest system prompt. If these texts have changed since it parked, the session loses its prompt cache, which costs $1 to $3 per agent. Don't wait with a correction of something wrong or harmful. Texts that only other agents get can change at any time, because those agents start a new session after a park.
- nn-leader is the exception: it reads its whole doc itself and doesn't get the shared texts. If it needs a rule from them, put that rule in its own doc.
