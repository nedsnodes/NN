Owner: agent_systems_manager

Parent: [named\_agent\_lifecycle\_\_HLD](./named_agent_lifecycle__HLD.md)

To use or change named\_agent\_compaction, read: [agent\_systems\_\_AA](../../agent_systems__AA.md)

To change how named\_agent\_compaction itself works (its rules, code or tests), also read: [named\_agent\_lifecycle\_\_HLD](./named_agent_lifecycle__HLD.md) · [named\_agent\_park\_\_HLD](./named_agent_park__HLD.md) · [agent\_instructions\_\_HLD](../../agent_instructions/docs/agent_instructions__HLD.md) · agent\_systems\_\_contract (Drive only)

---

# What a compaction does to a named agent, and why we prefer a fresh session

For whoever changes when our sessions compact, or what named\_agent\_standing\_text\_hook gives them afterwards. All of it is built. Where agent\_systems\_\_contract (Drive only), section 12, says more exactly what happens in a case, it holds.

## Its job

In a compaction, Claude Code replaces the conversation with a summary, and the agent goes on with its task. For a named agent it is the safety net, for a task so long that the agent doesn't reach its hand-off ([named\_agent\_park\_\_HLD](./named_agent_park__HLD.md)). Two things are ours: when it happens, and what the agent gets back afterwards.

## When a session compacts

- **At about 650,000 tokens:** 80% of 812,500, which is 832,500 less 20,000 that Claude Code itself takes off. The 832,500 is --autocompact=832500, which named\_agent\_start passes, and the 80% is CLAUDE\_AUTOCOMPACT\_PCT\_OVERRIDE=80 in \~/.claude/settings.json. If --autocompact is given, autoCompactWindow in a settings file has no effect (tried on 2027-01-01). A running session keeps the --autocompact with which it was started, so a changed value holds only from the agent's next session on. This point lies far enough above the hand-off limit, 450,000 tokens for most agents, that few sessions reach it ([named\_agent\_park\_\_HLD](./named_agent_park__HLD.md)).
- **Never because a session is idle.** By default, Claude Code compacts a session of more than 200,000 tokens that has been idle for almost an hour. named\_agent\_start turns that off (idleCompaction), because of what a compaction loses (see "What is lost" below). The price: an agent that comes back after more than an hour, when its prompt cache has lapsed, pays the full price for its whole context once.
- **nn-leader in the Claude desktop app** isn't started by named\_agent\_start. So four settings stand in a settings file on the Mac, which nn-leader sets itself: autoCompactWindow 832500, which does the same as --autocompact, CLAUDE\_AUTOCOMPACT\_PCT\_OVERRIDE 80, idleCompaction false, and showThinkingSummaries true, of which nobody has tried whether it works in the app. After a compaction there, named\_agent\_standing\_text\_hook gives nn-leader only its last talk with the `user` back. Its instructions stay as old as its session, and nothing reminds it to read them again.

## What named\_agent\_standing\_text\_hook does

Just before a compaction, the hook moves the worktree to main if no branch is checked out and nothing is lost, so that Claude Code then reads the newest AGENTS.md. After it, it prints the agent's instructions if they have changed since the session's start, or else says that they are unchanged. The old ones stay in the system prompt, so the text says that the new ones replace them. The pages that the agent read at its start, and the text of skills that it has used, stay old. That is one reason why a fresh session is the normal way.

If the `user` typed something in the session, the hook also writes the newest part of that talk after a compaction, at most 50,000 characters, to \~/.local/state/nn-agents/NAME/talk\_with\_user.md, and tells the agent to read it. The file also shows where the `user` interrupted the agent, so that it doesn't go on with work that the `user` stopped. The `user` noticed on 2027-01-01 that nn-leader lost details in compactions, and nn-leader found details in the talk that the summary lacked. 50,000 characters fit in one Read call, and were the last 1 to 3.5 hours of talk in three sessions of nn-leader. Of 36 sessions that were compacted in the five days before, only those three, all of nn-leader, had any talk with the `user`.

## The two compared

The third way, to compact, end the process and open the session again, isn't used: it brings a new version of Claude Code, but it has the losses of a compaction. For a coder's session that is opened again after a park, no column holds, because it goes on with its whole old conversation.

| **What an agent has** | **Fresh session** | **Compaction** | **Compact, end, resume** | **How checked** |
| --- | --- | --- | --- | --- |
| Its instructions | new, exported from Drive. If that fails, the last export | new, from the hook | new, if resumed with --system-prompt-snapshot=off | fresh: code. Others: test |
| AGENTS.md | new, after the worktree has moved to main, if that loses nothing | read again from the worktree, which the hook has moved to main, if no branch is checked out and nothing is lost | as after a compaction | fresh: code. Others: test |
| Pages read at the start | read again | only what the summary keeps, so old | as after a compaction | test |
| Descriptions of the skills | new | new | new | test |
| Text of a skill already used | gone, and new when it is used again | the old version, cut if long | as after a compaction | test. The cut: docs |
| Hooks, and variables in the settings | new | new | new | test |
| Claude Code's version, with its tools | new | old | new | docs |
| MCP servers | connected anew | stay as they were | connected anew | not tested |
| Open jobs | as written down: note, task rows, pull requests, git status | in the summary | as after a compaction | fresh: code. Others: test with questions |
| The dialog | the talk with the `user`, word for word, of the last session only. The rest is in the transcript | in the summary, and the newest 50,000 characters of the talk with the `user` word for word, from the hook. The rest is in the transcript | as after a compaction | fresh: code. Others: test |
| Files read, and results of commands | gone, but in the transcript | what the summary keeps, and the names of up to 5 files changed last | as after a compaction | docs |
| Background commands and watchers | ended, or no longer report to the agent. The note has to name them | go on, and the agent knows of them | ended, and the agent is told | commands: test. Watchers: docs |
| Scheduled reminders | gone | kept | kept | fresh: docs. Others: test |

Checked on 2026-12-26 with Claude Code 2.1.358. "Test" is a trial session by hand in which each file was changed on disk between two questions, on claude-sonnet-5-6. "Docs" is Anthropic's documentation of that day, and "code" is named\_agent\_start. The hook was built afterwards and tested with claude-opus-5-6: after two real compactions, the agent followed a rule that had been reversed meanwhile. The records are in \~/.local/state/nn-agents/agent\_systems\_manager/compaction\_compared\_2026-12-26 and hook\_after\_compaction\_2026-12-26 on ned-box.

## What is lost

A compaction keeps less of what was learned earlier than a fresh session with our files: 46% against 58% of 36 facts from earlier work (2026-12-30, [named\_agent\_park\_\_HLD](./named_agent_park__HLD.md)). On the open work itself, the two are about equal:

- On questions about their open work, copies of 8 sessions scored 96.3 of 100 after a hand-off and 95.6 after a compaction.

A compaction silently drops single facts, such as a doc's ID. A fresh session can bring back an old line of a note that is no longer true.

- In our transcripts of December 9 to 26, 3 clear mistakes followed the 44 compactions, 2 of them after the same one, and 1 followed the 204 fresh sessions. That is too few to compare as rates, and a loss that nobody noticed isn't counted.
- In one session with 16 compactions, a ruling of the `user` or a rule that one summary held was missing from the next one 14 times. So a ruling belongs on its page, not only in the conversation. If the agent must follow it all the time, it also belongs in its instructions, which the hook renews, except for nn-leader in the desktop app.

The reports are in \~/.local/state/nn-benchmark-systems on ned-box: losses\_after\_restart\_and\_compaction\_2026-12-26, repeated\_compactions\_2026-12-26 and compaction\_vs\_handoff\_2026-12-26.

## A limit that a change must respect

An agent's instructions must not go into .claude/rules/ or CLAUDE.local.md. Claude Code loads both in subagents too, and a subagent would take itself for the named agent and end that agent's session with the park command. The system prompt and the output of a SessionStart hook don't reach a fresh subagent. They do reach a fork, because it starts from its parent's conversation, so whoever starts a fork tells it not to park.
