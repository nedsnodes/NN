Parent: [agent\_systems\_\_AA](../../agent_systems__AA.md) · Exports To: src/nn/agent\_systems/named\_agents/docs/agent\_reincarnation\_\_runbook.md · Owner: agent\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T11:41Z · #last\_fast\_review: 2026-12-27T11:41Z · #last\_full\_review: 2026-12-25T22:51Z

Read to use: [agent\_systems\_\_AA](../../agent_systems__AA.md) · [agent\_systems\_\_runbook](../../docs/agent_systems__runbook.md)

Read to change: [named\_agent\_lifecycle\_\_HLD](./named_agent_lifecycle__HLD.md)

---

How to hand off to a fresh session of yourself: what the messages don't say yet

When to read this: before you run the hand-off command, and again in your new session, if one of the cases below holds. Otherwise the messages are enough: the reminder of a hook, the answer of named\_agent\_park --hand-off, and the first prompt of your new session. When an agent hands off and when it parks is on [agent\_systems\_\_AA](../../agent_systems__AA.md).

Who does it: any Claude named agent, for itself. nn-leader, in the Claude desktop app, follows its own instructions and [agent\_systems\_\_runbook](../../docs/agent_systems__runbook.md) instead.

Done when: your new session goes on with the work. If it doesn't start, agent\_systems\_manager gets an alert and starts it.

"Your note" is your `session_handoff_note`, the file that the command names.

## Before You End

- A subagent or a background command that will end by itself still runs: wait for it. If the user or nn-leader wants the hand-off at once, write in your note what it was doing and the path of its output file instead. Its report reaches only the session that started it.
- You know of a job that waits, perhaps only from the dialog that you read when you started, and it has no row in agent\_tasks\_\_list (Drive only): add the row.
- A watcher, loop or scheduled reminder has to go on: write in your note its exact command, and how often or when it runs, because it ends with your session.
- You have drafts or scripts in your scratch folder: save what your next session needs in \~/.local/state/nn-agents/NAME/, where NAME is your name, and name it in your note. Delete the others: the cleanup job skips the folder while a session of yours runs, so after a hand-off they would stay.
- The user has been writing in this chat: say so in your note. Tell them in one line that you are handing off, that they shouldn't write until your new session reports, and that they can ask nn-leader if it hasn't after 5 minutes.
- Other agents work with you: don't tell them. A message sent while you are down reaches your new session, or its sender is told to send it again.
- named\_agent\_park exits 1 or 2 and you can't fix what it says: tell nn-leader, and go on with your work, because you haven't handed off.

## In Your New Session

- Your note names watchers, loops or reminders: start them again.
- Your note names subagents or background commands: read their output files. If one didn't finish, check whether it still runs, and if so, wait for its file. If not, check what it already did before you start it again.
- Your note says that the user was writing in the old chat: tell them that the new session runs, and what it starts on.
