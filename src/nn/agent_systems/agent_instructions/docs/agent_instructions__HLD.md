Owner: agent_instructions_manager

Parent: [agent\_instructions\_\_AA](../agent_instructions__AA.md)

To use or change agent\_instructions, read: [agent\_instructions\_\_AA](../agent_instructions__AA.md) · [agent\_instruction\_masters\_\_list](../agent_instruction_masters__list.md)

To change how agent\_instructions itself works (its rules, code or tests), also read: agent\_start\_docs\_\_HLD (Drive only) · [named\_agent\_lifecycle\_\_HLD](../../named_agents/docs/named_agent_lifecycle__HLD.md) · [merge\_\_HLD](../../../design_to_main/merge/docs/merge__HLD.md)

---

# How agent instructions are kept and delivered, and why: the design

For whoever changes where NN keeps its agent instructions, or the code that exports, checks or loads them. To write or change an instruction, [agent\_instructions\_\_AA](../agent_instructions__AA.md) is enough. All that is described here is built, except what stands under "Not built yet".

## 1. The Job

- The job: each instruction has one source that the user can read and review, and the agent runs on the current text of it.
- What makes it happen: named\_agent\_start exports a named agent's doc at each start, and a hook does so after each compaction. instructions\_export\_drift\_check compares the other exported files with their masters once a day, except the repo's AGENTS.md: agent\_instructions\_manager exports that by hand ([docs\_system\_\_AA](../../../pinfo/docs_system/docs_system__AA.md), section 10), and no code compares it. Nothing makes an agent put a rule in the right kind of place: the writer has to know [agent\_instructions\_\_AA](../agent_instructions__AA.md).

## 2. Parts

| **Part** | **What it does** | **What it doesn't do** |
| --- | --- | --- |
| Google Doc masters | Hold the source of every instruction that agents load again and again | One-off prompts, task files, messages of a sentence or two in a tool's code, and \_\_messages.md files have none |
| named\_agent\_start | Exports the agent's own doc and builds its standing text, which it adds to the system prompt (section 3) | It doesn't export the shared texts (section 3): it takes them from \~/NN. It finds the doc by its title, NAME\_\_instructions (trial\_NAME\_\_instructions for a trial agent), and exports it to \~/.config/nn-agents/NAME\_\_instructions.md. If the export fails, the agent starts with the file as it was, and whoever started it gets a warning (without any such file, named\_agent\_start refuses to start the agent) |
| named\_agent\_standing\_text\_hook | After a compaction, exports the agent's own doc, builds the standing text again, and prints it if it differs from the one in the system prompt. If it is unchanged, the hook says so. If the changed text is over 10,000 characters, which is where Claude Code cuts what a hook prints, it names the agent's own doc and its shared texts as the files to read instead | It doesn't export the shared texts either. If the export of the agent's own doc fails, it uses the file as it was, and says so |
| plain\_text\_masters\_export | Writes the masters of prompts, skills and shared texts into a worktree. Whoever changed a master runs it and opens the PR. It writes every file that differs from its master, with the master's pending suggestions as if accepted. Section 5 says why, when it leaves out a file, and when it writes nothing. It exports only the docs in plain\_text\_masters\_export\_manifest.json | It doesn't open the PR |
| instructions\_export\_drift\_check (maintenance\_manager, who also gets its reports) | Runs daily on the Mac and on ned-box, with --apply: each run rewrites the files on its own machine that differ from their master, which are the files that its code lists, such as \~/.claude/CLAUDE.md (section 6), and on the Mac nn-leader's instructions. On ned-box it also reports prompt, skill and shared-text files that differ from their masters, and masters that [agent\_instruction\_masters\_\_list](../agent_instruction_masters__list.md) doesn't link | It never rewrites prompt, skill and shared-text files or the list |

Owners: agent\_systems\_manager owns named\_agent\_start and named\_agent\_standing\_text\_hook, docs\_manager owns plain\_text\_masters\_export, and maintenance\_manager owns instructions\_export\_drift\_check. nn-gdocs read shows the owner of each master.

## 3. What a Named Agent on ned-box Gets

- In the system prompt, in this order: the part Durable of its own doc, and then the shared texts, which are the text for its kind of agent, if that kind has one (the end of the agent's name shows its kind); the text for all named agents; in some sessions, the paragraph of a trial that runs for a week ([named\_agent\_start\_\_HLD](../../named_agents/docs/named_agent_start__HLD.md), "Trials in the standing text"); and the after-compaction text, one line on what the hook does then. Together these are its standing text, kept in \~/.local/state/nn-agents/NAME/standing\_text.md.
- In the first prompt of a new session: the part At the Start. For the agents that start\_docs\_agents in nn-agents.json names, also the docs that agent\_start\_files.json lists for their kind (agent\_start\_docs\_\_HLD (Drive only)).
- A doc without the heading Durable goes into the system prompt whole, without the shared texts, and no part of it goes into the first prompt. In a doc with Durable, text outside Durable and At the Start doesn't reach the agent.
- A change to the agent's own doc counts at its next start, or for Durable also after its next compaction. A change to a shared text counts once its export is merged and in \~/NN, which whoever merges updates (the merge skill), and then at each agent's next start or compaction.
- nn-leader is the exception. It runs on the Mac, in a tmux session or in the Claude desktop app, and gets no shared text in either. In tmux, named\_agent\_start puts its whole doc into the system prompt, because the doc has no heading Durable. In the app, which named\_agent\_start can't start, it reads its whole doc itself.

## 4. Rules That Code Checks

- content\_drift: an exported file outside the repo is the same as its master. A named agent's instructions on ned-box don't need this check, because each start and each compaction exports them. On the Mac, the check rewrote nn-leader's copy 5 times in its logged runs. On each machine, instructions\_export\_drift\_check rewrites that machine's own files. On ned-box it also compares copies of the Mac's files, which the Mac pushes to it, and only reports those that differ.
- plain\_text\_master\_drift: a prompt, skill or shared-text file on main is the same as its master.
- master\_not\_linked: [agent\_instruction\_masters\_\_list](../agent_instruction_masters__list.md) links each master by its current title. If the page links no master at all, it was probably emptied by mistake, so the check stops with one error instead of reporting every master. It takes as masters AGENTS, the docs in the `NN` folder whose title ends in `__instructions`, and those in plain\_text\_masters\_export\_manifest.json, so it doesn't notice a new `__prompt` doc that is missing there. It leaves out trial agents' docs. No real case is written down.
- The exact wording and the other findings are in maintenance\_\_contract (Drive only), section 8.

## 5. Decisions

- Masters are Google Docs, not files in Git, because the user reviews in Google Docs. Each starts as `#edit`, and the user may make it `#suggest`. AGENTS, the master of the repo's AGENTS.md, is `#suggest`, so that the user sees each change there and can reject it. Agents follow a suggested change once it has reached their file (section 3), before the user has decided on it. If the `user` rejects it, they follow it until the master is exported again and that export has reached them. For a prompt, skill or shared text, the export needs --master\_is\_right FILE if it names the file in changed\_only\_in\_git (below).
- Prompts, skills and shared texts have plain-text masters: below the horizontal line under the header stands the file's exact source, not formatted text. Markdown import and export would break a skill's YAML front matter and code fences.
- These files reach main only through a reviewed PR, so the daily check only reports a difference, and its message says how to tell which side is newer. Repairing it would lose a merged change that never reached the doc.
- plain\_text\_masters\_export writes each master as if its pending suggestions were accepted, because agents follow them ([docs\_system\_\_AA](../../../pinfo/docs_system/docs_system__AA.md), section 4). It refuses a master that has a pending suggestion and that anyone with its link can open, because someone outside `NN` could have made the suggestion. The other exports don't check this. It reads and checks every master before it writes the first file, so one refused master stops the whole run, and a refusal never leaves a worktree half exported. If a master's text equals an earlier committed version of its file, the export leaves that file as it is, names it in changed\_only\_in\_git, still writes the others, and exits 1: someone probably changed the file only in Git, and writing the master would undo that. Put that change into the master, then export again. The same happens after the `user` rejects a suggestion that was already exported. Then the master is right, and --master\_is\_right FILE writes it. The export also leaves out a file whose master has text that no cold read has covered, because agents would act on that text at once. It names the file in needs\_cold\_read, still writes the others, and exits 1.
- Every master, except a trial agent's, is linked, not only named, on one page, so that the user and every agent can find and read it.
- A master may be listed before the PR that adds it to plain\_text\_masters\_export\_manifest.json is merged. We don't mark such masters, because the marks would go stale.
- Rules for all named agents stand in shared texts and not in each agent's doc, because copies go out of date. For the same reason an agent's doc leaves out what reaches every agent anyway through AGENTS.md, a skill or a tool's output.
- Durable is kept short, because the agent pays for it on every turn. What it needs only once goes into the first prompt instead.
- NN has no path-scoped rules (.claude/rules/, .agents/rules/). They would suit a rule that matters only for certain files, such as \*.py. But Claude Code loads such a rule only when its Read, Edit or Write tool touches a matching file, or when a shell command only reads one such file (cat, head, sed -n or grep). It doesn't load it for a command with a pipe or several files, or for one that changes the file, such as sed -i (tested with Claude Code 2.1.358). `NN`'s agents change files almost only through the shell (290 of the 293 sessions that changed Python, December 23 to 26, 2026). Antigravity always lists the rule's one-line description, if its front matter says trigger: model\_decision. Codex has no such rules.
- AGENTS.md stays lean, because every line of it is paid for on every turn of every agent. [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md) and [naming\_\_AA](../../../pinfo/naming__AA.md) are fundamental enough to be pointed to from there, in one line, but not copied.
- No automatic check for claims that an agent hasn't checked: a small model caught 5 of 17 real ones and raised too many false alarms. Nor for failed steps reported as done: agents nearly always notice and repair these themselves (2026-12-29).
- The rule in AGENTS to act without waiting was tested on 2026-12-27 (Opus, short situations). A first wording that didn't mention tests made agents skip them every time. With "run your tests" in it, they acted in 12 of 12 cases that can be undone, and stopped before what can't be undone in 6 of 6, also in long sessions. The present, shorter wording doesn't mention tests and wasn't tested: if agents are seen to skip tests, look here first.

## 6. What Depends on What

- [agent\_instruction\_masters\_\_list](../agent_instruction_masters__list.md): instructions\_export\_drift\_check finds it by its title. Renaming the page needs a change to MASTERS\_PAGE\_TITLE that is in \~/NN before the next daily check, or the check ends in an error.
- Files outside the repo that aren't a named agent's instructions, such as \~/.claude/CLAUDE.md: MACHINE\_FILE\_COPIES in instructions\_export\_drift\_check.py, and for the Mac also MAC\_MACHINE\_FILE\_COPIES, say which master belongs to which file. A new file needs a line in the first list, for a Mac file also one in the second, and must exist, even if empty: the check skips a missing one.
- The headings Durable and At the Start: named\_agent\_standing\_text.py looks for these exact words, and no check reports a doc without Durable.
- The kinds of agent: AGENT\_KIND\_PATTERNS in named\_agent\_standing\_text.py says which names belong to which kind. The first pattern that matches counts, so \_test\_coder stands before \_coder. A new kind needs a line there, above any kind whose pattern also matches its names, and its files in agent\_start\_files.json. If it has a shared text of its own, it also needs a line in SHARED\_TEXTS\_FOR\_KINDS, a master that [agent\_instruction\_masters\_\_list](../agent_instruction_masters__list.md) links, and an entry in plain\_text\_masters\_export\_manifest.json. The changes to code, agent\_start\_files.json and plain\_text\_masters\_export\_manifest.json, and the file exported from the master, must be merged in one PR. After the merge, add the kind's agents to start\_docs\_agents in ned-box's \~/.config/nn-agents/nn-agents.json, unless start\_docs\_agents is "all". The shared texts' files are in src/nn/agent\_systems/agent\_instructions/, except the after-compaction text, which is in src/nn/agent\_systems/named\_agents/.
- The shared texts are filled in by Python's str.format: {instructions}, the path of the agent's instructions file, in the after-compaction text, and {name} in all the others. Another field, a single literal brace or a missing file makes the text unusable. The agent then starts with its whole own doc as its instructions, and without any shared text, and named\_agent\_start warns whoever started it. If the text is unusable after a compaction, the hook tells the agent to read its own instructions file.

## 7. Not Built Yet

- A check that the repo's AGENTS.md is the same as its master, AGENTS. Nothing is planned.
- Anything that notices a rule put in the wrong kind of place. Nothing is planned.
