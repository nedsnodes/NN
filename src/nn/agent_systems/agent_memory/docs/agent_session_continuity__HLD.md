Parent: [agent\_systems\_\_AA](../../agent_systems__AA.md) · Exports To: src/nn/agent\_systems/agent\_memory/docs/agent\_session\_continuity\_\_HLD.md · Owner: agent\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T10:18Z · #last\_fast\_review: 2026-12-27T02:53Z · #last\_full\_review: 2026-12-26T06:44Z

Related: [named\_agent\_lifecycle\_\_HLD](../../named_agents/docs/named_agent_lifecycle__HLD.md) · [efficiency\_\_AA](../../../operations/efficiency/efficiency__AA.md) · [skills\_\_list](../../../tools/skills__list.md) · [docs\_system\_\_AA](../../../pinfo/docs_system/docs_system__AA.md)

---

Scope: what project state and agent state are, and how an agent saves its state so that its next session can pick up its work. Out of scope: Claude, Codex and agy session internals, except as sources.

## 1. Two Kinds of State

Project state is what NN keeps for everyone: the design docs in Drive, the code on main, and GitHub issues and PRs. It is durable and shared, and most of NN's design work so far has gone into it.

Agent state is what a running agent knows that isn't in project state yet: discussions still in progress, decisions made but not yet written down, who is waiting on whom, where its work lives (branches, worktrees, PRs, background watchers), tool quirks it has learned, and its read of what the human wants right now.

## 2. The Goal: Stateless Agents

A new agent, given a tool or a few files, should know all the useful things that the stopped agent knew. It doesn't have to be perfect; it has to be efficient. Losing detail is fine when the detail can be recovered from a log. So the session handoff note is a cheap solution with its limits stated: it leaves out what a log can give back, and it costs far less than keeping one session open for ever.

## 3. The Session Handoff Note

Each named agent that named\_agent\_start starts writes a session handoff note ([NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md), `session_handoff_note`): a file of about ten lines, which named\_agent\_park tells it to write, on what it is in the middle of, who waits for whom, and what it deliberately isn't doing yet. named\_agent\_start gives it word for word to the next new session, after a park as well as a hand-off, with the old session's dialog (section 3.2), the state of the worktree, the agent's open pull requests and its open rows in agent\_tasks\_\_list (Drive only). So the agent keeps no doc of its own state, and nothing in one can go stale. It hands off if it still has work when its context passes 33% of the window (30% for a coder or test\_coder, 50% for an expert), which named\_agent\_context\_handoff\_hook reminds it of, once the task in hand is finished. With no work left, it parks. After a crash there is no note, and the next start usually resumes the session; section 3.1 lists the exceptions. In the Claude desktop app, where no named\_agent\_start runs, nn-leader gets the same first prompt by running named\_agent\_start nn-leader nn-claude --first\_prompt\_only and reading the file that its output names in first\_prompt\_file. codex and agy keep no note. What the old handoff doc held now goes here:

1. What it was in the middle of, and what to do first: the note.
2. What the human wants now: the dialog has their own words; the note names what is still open.
3. A job that waits for someone, a merge or a date: a row in agent\_tasks\_\_list (Drive only), added when the wait starts.
4. Decisions made: the page they belong on.
5. Open questions for the human: user\_tasks\_\_list (Drive only), with a row in agent\_tasks\_\_list (Drive only) if a job waits for the answer.
6. Branches, worktrees and pull requests: Git and GitHub. named\_agent\_start puts the state of the agent's own worktree and its open pull requests in the first prompt. Work in another worktree, or on a branch without a pull request, needs a line in the note or a row in agent\_tasks\_\_list (Drive only). Background watchers and scheduled reminders: the note, with what starts each again.
7. Lessons learned: the project doc they belong in.
8. The old session's transcript: the first prompt names it.

Promotion rule: anything durable moves into project state (a doc or code) as soon as it's settled, not at the end of the session. A rule or fact that stays true never goes in the note, because it would be copied from note to note.

The note is a file on the agent's machine, \~/.local/state/nn-agents/NAME/session\_handoff\_notes/SESSION-ID.md, so Drive can't refuse it and it doesn't fill the chat, where the user has no use for it. No tool checks what it says. If a session leaves no file, the next one gets its last message instead.

### The Switch from Handoff Docs

Decided on 2026-12-26, after 8 starts of two agents in which nothing was lost, and on since that day for all named agents on ned-box. Every old handoff doc is marked Status: emptied, because its open jobs were done or moved to agent\_tasks\_\_list (Drive only) (all 37 read on 2026-12-27). The code for handoff docs is gone; a "session\_note" key left in nn-agents.json changes nothing. agent\_systems\_\_contract (Drive only) says what the start promises.

### 3.1 Resuming a Crashed Agent

named\_agent\_start gives each session its own ID and records it in \~/.local/state/nn-agents/NAME-session.json. named\_agent\_park deletes that record just before it ends the session, for a park or a hand-off. The one exception is a coder or test\_coder that parks with its context under 30%, or in the middle of a job (with a pull request open): its record stays, marked "parked": true, and the next start reopens that session (coders\_and\_test\_managers\_\_HLD (Drive only), section 2). So a record without that mark and with no running tmux session means that the session crashed or was killed. The next start then runs claude --resume with that ID, and the agent has its whole conversation back. Claude Code asks no question, and keeps the session ID, name and Remote Control link (checked 2026-12-23, Claude Code 2.1.357; on 2026-12-26, 2.1.358 also asked nothing when it opened a forked copy of a session of 380,000 tokens that was ten hours old, with no first prompt on the command line). Nothing watches for crashes: a crashed agent stays down until someone starts it by hand, or named\_agent\_resume\_daemon starts it because a message arrived for it. A session that hangs while its tmux session lives on isn't noticed either; kill it, and the next start resumes it. This covers only agents that named\_agent\_start runs in Claude Code, not codex or agy.

- The first prompt of a resumed session says that it crashed, and that a command it was running may have finished, stopped partway or still be running.
- A resume leaves the worktree where it was, because the session remembers its files as they were. It does load the agent's instructions as they are now (--system-prompt-snapshot=off); by default Claude Code would keep the old text.
- No loops: if the transcript's last write came less than 10 minutes after the last resume, the next start is a fresh session, and its first prompt tells the agent to read the end of the crashed transcript. A resumed agent that did a few minutes' work, sat idle and was then killed also gets a fresh session.
- named\_agent\_start --fresh ignores the record, for a session that someone killed on purpose.
- Price: a resume whose prompt cache has lapsed rereads the whole context at full price, once per crash.

### 3.2 Reading the Previous Dialog

The retiring agent writes its note from memory, so it can leave out or change what the user said. So when a new session follows an old one, after a hand-off or a park, named\_agent\_start writes the old session's dialog ([NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md), `session_dialog`) to \~/.local/state/nn-agents/NAME\_previous\_dialog.md on the machine where NAME starts (for nn-leader, the Mac). The first prompt tells the new session to read it, take what is useful and carry on with the work.

- The dialog holds, word for word, what the user typed, what the agent wrote, and the messages between agents. Queued messages that the old session never read come last. It leaves out tool calls and results, thinking, subagents, and text that programs wrote. So the user's answers to the question tool, and their reasons for refusing a tool call, are only in the transcript.
- A program writes it, so the retiring agent doesn't choose what its successor sees. It isn't summarized. The longest of 107 sessions' dialogs was about 32,000 tokens, a tenth of the managers' hand-off limit of 330,000. But a session that stays open for days has a far longer one: nn-leader's, open since December 22, had about 2.6 million characters on December 26. So the file holds at most the newest 200,000 characters and says how many were left out. The newest message, and those that the old session never read, always stay whole.
- Price: reading it, about 8,000 to 18,000 tokens for most long sessions, once per new session; it then stays in that session's context.
- If the dialog can't be written, the first prompt names the transcript to search instead, and the hand-off goes on.
- The new session doesn't compare the note with the dialog, because that would fill its context with the mechanics of the hand-off. Where the note misstates what was said, the dialog wins.
- Open question (#open-question): is a second, clean restart worth it once the new session has read the dialog? Its note would then hold what matters, and the next session would start smaller. Another idea is to save a session that started correctly and start the agent warm from it. Nothing is decided or built.
- A start by hand, such as after a hand-off failed, gives the new session the note and the dialog too, with named\_agent\_start NAME ACCOUNT --previous\_transcript PATH, which always starts a new session.
- Only the last session's dialog is given. What an older session said is in its transcript, to search when a detail is missing.

### 3.3 Our Restart Compared with Claude Code's Compaction

Our restart (a hand-off, or a park and the next start) is the normal way to get a small context. This section doesn't hold for a coder or test\_coder that parked with its context under 30%, or with one of its pull requests open, because its old session is opened again. A compaction, in which Claude Code replaces the conversation with a summary, comes by itself in two cases: when a task has filled the context to about 500,000 tokens (set by --autocompact=645000, which named\_agent\_start passes), and when a session with more than 200,000 tokens has been idle for almost an hour. The agent then goes on with its task. The table shows what the agent has afterwards. The third way is to let the session compact, end its process and open the session again with claude --resume; nothing does that today.

| **What an agent has** | **Our restart** | **Compaction** | **Compact, end, resume** | **How checked** |
| --- | --- | --- | --- | --- |
| Its instructions | new, exported from Drive; if the export fails or takes over 10 seconds, the last exported text, with a warning from named\_agent\_start | new: a hook prints them if they changed since the session's start; the old ones stay in the system prompt | new, if resumed with --system-prompt-snapshot=off, as named\_agent\_start does | restart: code; others: test |
| AGENTS.md | new; the worktree first moves to main if that loses nothing | read again from the worktree, which a hook first moves to main if no branch is checked out and that loses nothing | as after a compaction | restart: code; others: test |
| Pages read at the start | read again | only what the summary keeps, so old | as after a compaction | test |
| Descriptions of the skills | new | new | new | test |
| Text of a skill already used | gone; new when it is used again | kept in its old version, cut if long | as after a compaction | test; the cut: docs |
| Hooks, and variables in the settings | new | new | new | test |
| Claude Code's version, with its own tools | new | old | new | docs |
| MCP servers | connected anew | stay connected as they were | connected anew | not tested |
| Open jobs | the note, task rows, pull requests and git status, as written down | in the summary | as after a compaction | restart: code; others: test with questions |
| The dialog | word for word, but only of the last session | in the summary; the rest in the transcript | as after a compaction | restart: code; others: test |
| Files read, and results of commands | gone; in the transcript | what the summary keeps, and the names of up to 5 files changed last | as after a compaction | docs |
| Background commands and watchers | ended; the note has to name them | go on, and the agent knows of them | ended, and the agent is told | commands: test; watchers: docs |
| Scheduled reminders | gone | kept | kept | restart: docs; others: test |

How it was checked, all on 2026-12-26 with Claude Code 2.1.358: "test" is a session in which each file was changed on disk between two questions, run in tmux and without a terminal, with manual and automatic compactions, on claude-sonnet-5-6 (scripts and results: \~/.local/state/nn-agents/agent\_systems\_manager/compaction\_compared\_2026-12-26 on ned-box); "docs" is Anthropic's documentation as it was that day; "code" is named\_agent\_start. The hook in the Compaction column was built after that, and tested the same day with a trial agent on claude-opus-5-6: after real compactions with /compact, the agent followed a rule that had been reversed, after a second compaction too, and its worktree had moved to main (hook\_after\_compaction\_2026-12-26, beside the folder above).

What follows from it:

- Without a hook, a compaction would leave an agent with old instructions and an old AGENTS.md. named\_agent\_standing\_text\_hook renews both (agent\_systems\_\_contract (Drive only), section 12), in sessions whose worktree has the .claude/settings.json of 2026-12-26 or later. What stays old after a compaction are the pages that the agent read at its start and the text of skills it has used, so our restart is still the normal way.
- An agent's instructions must not go into a file in .claude/rules/ or into CLAUDE.local.md: Claude Code loads both in subagents too, which would then take themselves for the named agent and park it. The system prompt and a SessionStart hook's output don't reach a fresh subagent. A fork does have both, because it starts from its parent's whole conversation, so tell it not to park.
- A compaction is better in one thing: background commands and watchers go on.

What agents forgot: a compaction's summary silently drops single facts, such as a doc's ID, while a restart can bring back an old line of a note that is no longer true. In our transcripts of December 9 to 26, 3 clear mistakes followed the 44 compactions (2 of the 3 came after one and the same compaction), and 1 followed the 204 restarts. Those are too few to compare as rates, and a loss that nobody noticed isn't counted. On questions about their open work, copies of 8 sessions scored 96.3 of 100 after our hand-off and 95.6 after a compaction. Several compactions in one session: nn-leader made 5 mistakes with a lost fact after 16 compactions, too few to say whether it gets worse with each. But 14 times a ruling of the user or a rule that one summary held was missing from the next. So a ruling belongs on its page or in the agent's instructions, not only in the conversation. Reports: losses\_after\_restart\_and\_compaction\_2026-12-26, repeated\_compactions\_2026-12-26 and compaction\_vs\_handoff\_2026-12-26, in \~/.local/state/nn-benchmark-systems on ned-box.

### 3.4 A Check That the User's Decisions Stand in the Docs

user\_decision\_check is a job that runs once a day on ned-box. A session's knowledge ends with it, so a decision that the user made in a chat lasts only if it stands in a doc. The job takes what the user typed to an agent, a mini-agent looks for each lasting decision in the live docs, and the agent gets a message with those that it didn't find. It then writes them on their pages. nn-leader's go to pinfo\_manager, because a program can't message nn-leader.

- Why a timer and not a hook at a park, a hand-off or a compaction: it holds up no session, it covers nn-leader, whose session runs on the Mac, and one path does for all three cases.
- Why once a day, and only for messages at least 4 hours old: most decisions get written down soon after they are made, the user may still change their mind, and an agent then gets one list a day at most for each chat (pinfo\_manager asked for that; it can get two, its own and nn-leader's). In the week to 2026-12-26 it would have made about 30 checks, from 1 to 131 messages each.
- What the test showed: on nn-leader's session of December 21 to 26, the mini-agent, then on Opus, listed 6 and 5 of 8 known rulings in two runs, and 7 of its 74 alarms were false. A check cost $0.86 on average and took under 2 minutes. Of the 68 alarms about lasting decisions, 54 stood on a page by the end, so the gain is mostly in the few that nobody would have written. Report: \~/.local/state/nn-agents/agent\_systems\_manager/decision\_check\_2026-12-26/RESULT.md on ned-box.
- The model is Sonnet: in the test it listed 6 of the 8 known rulings in both runs, for half of Opus's price, though 11 of its 86 alarms weren't lasting decisions (Opus: 6 of 74). `NN_cost`: about 500. About 250 of that is the checks: the week to 2026-12-26 would have had 29 checks, most of them small, for about $9 with Sonnet and $18 with Opus (scripts/week\_price.py beside the report). The rest, about 250, is a guess for the agents' reading and acting on the lists. `NN_savings`: about 800, if 5 decisions a week would otherwise be lost, and each costs the user a minute to repeat and an agent a million tokens of wrong work. Both are estimates. It went live on 2026-12-27. Two weeks later, count how many of the items that were sent led to a change in a doc: in checks.jsonl, those are the items whose status isn't on\_a\_page, in lines whose problem is null. If a line's dropped\_items is above 0, some of its items may not have been sent, because their quote wasn't found in the chat, and the line doesn't say which: count only those that are in the message in the recipient's transcript. The file doesn't say what came of them, so look for each decision in the docs as they are then, and in the recipient's transcript. Then turn the job off if it is fewer than one a week, or if more than one item in four is false or already written.
- It doesn't see decisions made by clicks, such as an accepted suggestion or an answer to the question tool.

## 4. Restoring an Agent

A new session loads AGENTS.md and its instructions, then its first prompt with the note and the lists that section 3 names, then the previous session's dialog (section 3.2), and follows pointers only when it needs the detail. Before acting on anything that was in flight, it checks what's true now, read-only (gh pr list, git worktree list), because another agent may have merged or changed that work while it was stopped. Each harness's own compaction summary is an agent-state snapshot too, but it is private to one harness and outside our control.

## 5. How We'll Know It Works

A restore test in the A/B harness: a new session with the note and the dialog answers questions about the in-flight work (scored against the original agent's answers), and the report compares its context cost with continuing the original long session.

### 5.1 What Has Been Tested

With handoff docs, the restore test covered only recall and pointers: questions about work in flight, and where to look something up. With session handoff notes, copies of 8 sessions scored 96.3 of 100 on their open work (section 3.3). Not tested yet: a restored agent that goes on with its own half-done work of several steps.

## 6. Harness Memories

Almost all memories are useful to every agent, but nobody vets them and they go out of date fast, so they belong in project state, not agent state.

Rule: a harness memory (Claude Code's memory files; agy's Knowledge Items under \~/.gemini/antigravity/knowledge/ and its global GEMINI.md and rules under \~/.gemini/; or any harness's equivalent) never holds project knowledge. When an agent learns something worth keeping, it writes it in the project doc where a naive agent would look; if that doc is `#suggest`, it makes a suggestion, and the user decides. The memory doesn't hold even a pointer to that doc: [agent\_memory\_to\_docs\_\_HLD](./agent_memory_to_docs__HLD.md) says how each harness's memory is turned off for NN, and what is left. A rule about how the human likes to work belongs in AGENTS.md, where every agent sees it, not in one agent's memory.

## 7. Harness Task Lists

A harness's task list helps the agent plan complicated work, but it isn't set up for handoffs, isn't vetted or tested, and doesn't follow the citation rules.

Rule: a harness task list is scratch work for one session. Before the agent parks or hands off, each open item of its own that waits, and every task for another agent or for whichever agent is free, goes into agent\_tasks\_\_list (Drive only), which holds every such task and its $task\_progress, with each bare citation, such as "PR 12", turned into the item's title with a link; bare\_citation\_rewrite ([tools\_\_list](../../../tools/tools__list.md)) does that. A GitHub issue is opened only when the work needs one (code tracked against a PR, or something outside NN to track), and the task record links it. A new session never starts from another session's task list.

Mechanism (`#aspirational`): a meta-tool that reads the harness task list when the agent ends its session, and offers its open items as rows for agent\_tasks\_\_list (Drive only).

## 8. Open Questions

None besides the one in section 3.2. Settled: notes and dialogs stay in transcripts and state files on ned-box (nn-leader's on the Mac), because they hold Drive IDs, local paths and in-flight talk with the user, which must never reach the public repo.
