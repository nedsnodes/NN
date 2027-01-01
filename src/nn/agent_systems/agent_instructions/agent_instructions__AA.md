Owner: agent_instructions_manager

Parent: [agent\_systems\_\_AA](../agent_systems__AA.md)

To use or change agent\_instructions, read: [agent\_instruction\_masters\_\_list](./agent_instruction_masters__list.md) · [agent\_context\_loading\_\_best\_practices](./docs/agent_context_loading__best_practices.md) · [rule\_enforcement\_\_best\_practices](./docs/rule_enforcement__best_practices.md)

To change how agent\_instructions itself works (its rules, code or tests), also read: [agent\_instructions\_\_HLD](./docs/agent_instructions__HLD.md) · agent\_start\_docs\_\_HLD (Drive only)

---

# Where an agent instruction belongs, and how to add or change one

## 1. What Agent Instructions Are

How and when each kind of agent instruction reaches the agent, and which channel to pick: [agent\_context\_loading\_\_best\_practices](./docs/agent_context_loading__best_practices.md).

## 2. Where Each Instruction Belongs

If you don't know yet whether something should be an instruction at all, and not a tool or a check in code, go through the decision tree in [technique\_choice\_\_runbook](../../tools/docs/technique_choice__runbook.md) first.

| **Kind** | **Where it lives** | **Use it when** |
| --- | --- | --- |
| **mini-agent prompt** | **A \_\_prompt.md file that a program reads at runtime** | **It is one judgment step inside a code-driven workflow; the code does the mechanical steps** |
| Rule for every session | AGENTS.md or CLAUDE.md, for agy GEMINI.md (section 4) | It applies to every session in that checkout, or, for \~/.claude/CLAUDE.md, \~/.codex/AGENTS.md and \~/.gemini/config/GEMINI.md, to every session of that tool on that machine |
| Named agent's instructions | NAME\_\_instructions (section 6) | It applies to every session of one named agent. A rule for all named agents, or for all of one kind, goes in the texts that they share (section 6) |
| Start prompt | The prompt that starts an agent or subagent | It matters to one session only, so later sessions shouldn't load it |
| One-off prompt | A single-use prompt, such as a brief to a subagent or another agent; never committed to Git | A short one-time task that one session can finish |
| Per-launch (headless) | Claude: -p with the task's prompt, and --append-system-prompt for standing instructions | Scripted or headless runs that launch the same agent with varying instructions; store them in \_\_instructions.md files, or build them from \_\_instructions.md or \_\_prompt.md files |
| Skill | A named, reusable procedure an agent invokes as /\<skill-name\> (see [skills\_\_list](../../tools/skills__list.md)) | The same multi-step procedure is needed again and again, by any agent |
| Path-scoped rule | .claude/rules/ or .agents/rules/. NN has none | Don't use it. Claude Code doesn't load it for most shell commands, so an agent can change a file without seeing the file's rule. Use a hook or a tool's output instead |
| Task file | A task Markdown file the agent is pointed at (for Claude, @\<task-name\>.md) | The instructions are long, the work may outlast one session or a restart, or the agent should update the file as it goes (checking off steps, noting decisions). The agent can read it again after a compaction. When the task is done, move what is still needed to its page, and remove the file |

A text that a hook or a tool sends stays in its code if it is a sentence or two. A longer one goes in a \_\_prompt.md file. The exception is a subsystem with a \_\_messages.md file, such as git\_and\_github\_\_messages.md: there, the messages that its hooks and commands show agents, such as refusals and reminders, short and long, are in that one file, with a section for each. Only short errors without a next step stay in the code. Move a subsystem's messages to such a file only when its programs are being rewritten anyway and many of its messages say what to do next.

## 3. Rules That Apply to All Kinds

- Write for a fresh reader: an instruction must not depend on context the agent will not have (see [NN\_\_AA](../../../../NN__AA.md)).
- Before you enforce or repeat a rule that agents break, ask whether it is worth keeping. If most of the agents that it applies to break it, and you looked for harm and found none, narrow it or drop it: a rule that everyone ignores teaches agents to ignore the others.
- Prefer enforcement over prose: if an instruction is a do-or-don't rule that keeps being broken, enforce it in code instead (structure or a default beats a block, a block beats a message that doesn't block, and any of those beats a line of prose).
- Opening briefs to another agent get a fast cold-read (see [coordination\_\_AA](../coordination/coordination__AA.md)).
- Each sentence of a prompt must be needed by the agent that reads it, for its own job. Our own purposes, such as what we want to learn from the prompt or how we compare its versions, stay in the design.
- Before you repeat or strengthen an instruction that agents don't follow, look for a text that contradicts or blurs it: in the same file, in the shared texts, in AGENTS, in a skill or in a tool's output.

## 4. Keep AGENTS.md Lean

- AGENTS.md and CLAUDE.md are in the context at every turn of each session that loads them, so every line costs tokens at every turn. Keep each of them under 100 lines: agents follow a longer one less well. Keep only very important instructions that can't reach the agent in a simpler or more timely way. Put every other rule for all agents in a tool, a hook (`block_and_retry` or `undo_and_fix`, defined in [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md)) or a skill, or, if it only guides judgment, in the doc on its subject. Leave out what an agent's training or its permissions already keep it from doing. Point to [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md) and [naming\_\_AA](../../pinfo/naming__AA.md) in one line, without copying them.

## 5. Every Instruction Has a Google Doc Master

Every instruction or prompt that agents load again and again has a Google Doc master, which the user can review: [agent\_instruction\_masters\_\_list](./agent_instruction_masters__list.md) links them all. These need none: \_\_messages.md files, which are written in Git (section 2), one-off prompts, task files, and messages of a sentence or two in a tool's or hook's code.

- To change one, edit the doc, never the exported file, because an export can overwrite it. If someone has already edited a file of yours and the edit is right, move it into the doc before you export. In a `#suggest` doc, suggest the change, unless it is `PAC` ([NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md)). Agents get it from the next export on (for a file in the repo, once that export is merged), also before the `user` has accepted it. If the `user` rejects it, whoever exported it exports the doc again. For a skill, prompt or shared text, add --master\_is\_right FILE: the doc then holds an earlier text of the file, so a plain export would leave the file as it is.
- A skill, prompt, shared text (section 6) or the nn-gdocs server's instructions: below the horizontal line under the doc's header stands the file's exact source, so write it there as plain text, not formatted. To export it, from the root of your worktree, run uv run --project \~/NN python -m nn.pinfo.docs\_system.plain\_text\_masters\_export. It doesn't rewrite a file that was changed only in Git, but names it in changed\_only\_in\_git. Nor does it rewrite a file whose master has text that no cold read has covered: it names it in needs\_cold\_read and gives the command for the read. If you own the master or changed it, make that read, deal with its findings, and export again. If file and master have both changed, and the master has been read, it writes the master's text over the file. If the file is yours, move its change into the doc, or, if the doc is right, run the export again with --master\_is\_right FILE. If it is another agent's, tell that agent. Leave files that the export rewrites because of other agents' changes out of your commit, and open a PR.
- An agent's own doc, NAME\_\_instructions, is exported at each start of that agent and after each of its compactions. The other files outside the repo that have a master, such as \~/.claude/CLAUDE.md, and the Mac's copy of nn-leader\_\_instructions (Drive only) are exported once a day. To export those now, run uv run --project \~/NN python -m nn.operations.maintenance.instructions\_export\_drift\_check --apply on the machine that holds the copy.
- The repo's AGENTS.md: suggest the change in its master, [AGENTS](../../../../AGENTS.md). Then tell agent\_instructions\_manager, who exports it, with its pending suggestions, through a reviewed PR that doesn't need the user's yes ([docs\_system\_\_AA](../../pinfo/docs_system/docs_system__AA.md), section 10).
- To add a master: create the doc with nn-gdocs create TITLE --beside DOC --from-md FILE, where DOC is a doc in the folder that the new one belongs in, from a file with just these lines: "Parent: " and a link to the page above it, a blank line, ---, a blank line and BODY\_GOES\_HERE. Then replace BODY\_GOES\_HERE by the file's exact source with one nn-gdocs doc\_change\_list\_apply (its --help gives the format), whose find is "\\nBODY\_GOES\_HERE", line break included: without it, the exported file starts with an extra blank line. Don't import the source itself as Markdown, because that drops text in angle brackets and pairs of asterisks. Link it in [agent\_instruction\_masters\_\_list](./agent_instruction_masters__list.md). For one with a file in the repo, also add it to plain\_text\_masters\_export\_manifest.json, beside the code of plain\_text\_masters\_export, make the file, empty, if there is none yet, and export it the first time with your worktree's own code, which has the new entry: the plain\_text\_masters\_export command above without --project \~/NN. For a file outside the repo that isn't a NAME\_\_instructions.md, ask maintenance\_manager to add it to the lists in instructions\_export\_drift\_check: MACHINE\_FILE\_COPIES, and for a file on the Mac also MAC\_MACHINE\_FILE\_COPIES. Once that is live, and if the file isn't on its machine yet, create it there, empty, and fill it at once with the --apply command above: the daily check keeps it up to date, but skips a file that is missing.

## 6. A Named Agent's Instructions

- The doc has two parts, each under a heading with exactly that name. Durable goes into the system prompt, so keep it short: who the agent is, what it owns, whom it works with and what it must never do. At the Start goes into the first prompt of a new session: what the agent needs only once, such as what to read first. Nothing else in the doc reaches the agent.
- Leave out a rule that reaches every agent in time anyway, through AGENTS.md, a skill, a tool's output or the shared texts, such as what waits for the user or how to message another agent.
- If you aren't sure where a line goes, ask: would the agent do something wrong late in a long session if this line were gone? If so, it is Durable, such as "never open the tests" for a coder. If it needs the line only in its first steps, it goes At the Start; if only at one moment, such as opening a pull request, in a skill or in what a tool prints then.
- The shared texts are added after Durable: named\_agent\_standing\_text\_\_prompt (Drive only) for all, and test\_manager\_standing\_text\_\_prompt (Drive only), coder\_standing\_text\_\_prompt (Drive only) or test\_coder\_standing\_text\_\_prompt (Drive only) for one kind. In them, {name} stands for the agent's name. In named\_agent\_standing\_text\_after\_compaction\_\_prompt (Drive only), which is added last and says what to do after a compaction, {instructions} is the path of the agent's instructions file. In all of these texts, write any brace that isn't part of {name} or {instructions} twice.
- When a change takes effect: At the Start, in the agent's next new session. Durable and the shared texts, at its next start (also one that reopens an old session) or after its next compaction, whichever comes first. Durable must first be exported (section 5), and a shared text exported, merged and in \~/NN.
- Once a day, make all the waiting changes to the system prompts of coders and test\_coders in one go. These are changes to Durable in their instructions, or to a shared text that either kind gets (all of the above except test\_manager\_standing\_text\_\_prompt (Drive only)). A parked coder or test\_coder is reopened in its old session with the newest system prompt. If these texts have changed since it parked, the session loses its prompt cache, which costs $1 to $3 per agent. Don't wait with a correction of something wrong or harmful. Texts that only other agents get can change at any time, because those agents start a new session after a park.
- nn-leader is the exception: it reads its whole doc itself and doesn't get the shared texts. If it needs a rule from them, put that rule in its own doc.

## Child Pages

Open only the page that your job needs.

- [agent\_context\_loading\_\_best\_practices](./docs/agent_context_loading__best_practices.md): how and when each kind of instruction reaches an agent, and which way to pick
- [rule\_enforcement\_\_best\_practices](./docs/rule_enforcement__best_practices.md): how to design a check that gets agents to follow a rule
- [agent\_instruction\_masters\_\_list](./agent_instruction_masters__list.md): the Google Doc of every instruction and prompt
