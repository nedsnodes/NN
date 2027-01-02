Owner: agent_systems_manager

**Parent:** [**agent\_systems\_\_AA**](../../agent_systems__AA.md)

To use or change named\_agent\_lifecycle, read: [agent\_systems\_\_AA](../../agent_systems__AA.md) · [agent\_systems\_manager\_\_runbook](../../docs/agent_systems_manager__runbook.md)

To change how named\_agent\_lifecycle itself works (its rules, code or tests), also read: agent\_systems\_\_contract (Drive only) · coders\_and\_test\_managers\_\_HLD (Drive only) · [agent\_messaging\_\_HLD](../../coordination/agent_messaging/docs/agent_messaging__HLD.md) · agent\_start\_docs\_\_HLD (Drive only) · [agent\_tasks\_\_HLD](../../agent_tasks/docs/agent_tasks__HLD.md) · [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)

---

# The life of a named agent, from creation to retirement

For whoever reviews or changes how named agents are created, started, parked, handed off, woken, resumed after a crash and retired. All of it is built and in use, except what section 8 and the end of some parts list. If you only work with named agents, [agent\_systems\_\_AA](../../agent_systems__AA.md) is enough. Where the contract says more exactly what happens in a case, it holds.

## 1. The job

A named agent's name stands for an area of responsibility, not for a session that runs all day. A session runs while the area has work. When there is none, the agent parks: its session ends, and the next message starts a new one. When there is work but the context has grown large, the agent hands off to a fresh session of itself.

What this must be good at, the most important first:

1. No work is lost when a session ends. That means commits, open jobs, promises to other agents, and what the \`user\` said.
2. A message for an agent that isn't running starts it, or its sender is told that it didn't.
3. An agent never runs twice at the same time. What holds this is tmux, which allows only one session of a name. For nn-leader in the desktop app, which has none, nn\_leader\_start\_on\_message first looks whether it is open. named\_agent\_start doesn't, so nobody may run that for nn-leader while the app has it open.
4. A new session soon knows what it needs to go on. Losing a detail is fine if a log can give it back.

5\. Sessions, and the memory and tokens that they use, follow the work in flight, not the number of agents. A fresh start costs little (for a test\_coder $1.26 at the median, up to its first edit, 2026-12-27) beside a long session, which rereads its whole context at every call.

What it deliberately doesn't do: it doesn't end a turn that is at work, and it doesn't limit how many agents run. It covers only agents that run in Claude Code, not codex or agy ([peer\_agents\_\_HLD](../../coordination/peer_agents/docs/peer_agents__HLD.md)), and no mini-agents, which live for one job ([mini\_agents\_\_HLD](../../mini_agents/docs/mini_agents__HLD.md)).

What makes it happen without anyone remembering: a hook reminds an agent when its context passes the limit, and again if it passes the limit once more after a compaction, and the wake daemon starts an agent when a message comes. But an agent has to remember to park: only its instructions tell it to. Only a coder's old session, opened again after a park, parks by itself. And nothing notices before the next start that an agent crashed, or that one hangs (section 8).

## 2. The main ideas

- **A fresh session is the normal way to a small context,** not Claude Code's compaction. A fresh start brings new instructions and pages, and we decide what the next session gets. A compaction's summary is out of our hands. It remains as the safety net for one very long task.
- **What lasts is written down when it is settled, not when the session ends.** It goes into the pages, the code, GitHub and agent\_tasks\_\_list (Drive only). So only about ten lines are left for the \`session\_handoff\_note\`.
- **The agent writes the note, and code adds what was said.** An agent writes from memory and can get the \`user\`'s words wrong. So the next session also gets the talk with the \`user\` word for word, and where the two differ, the talk wins.
- **A program outside the session ends it and starts the next one.** A session can't restart itself. The helper that named\_agent\_park starts outlives the session, ends it, and after a hand-off starts the next.

## 3. The parts

| **Part** | **Its job** | **Works with** | **Text** | **agent\_systems\_\_contract** (Drive only)**, section** |
| --- | --- | --- | --- | --- |
| named\_agent\_create | Makes the worktree and the instructions of a new agent, and starts it | named\_agent\_start | below | 8 |
| named\_agent\_start | Starts a session, or resumes one. Only it decides which of the two | Claude Code in tmux | [named\_agent\_start\_\_HLD](./named_agent_start__HLD.md) | 2 |
| named\_agent\_park, its helper and its hooks | Ends a session, and after a hand-off has the next one started. Its page has the limits of the context | named\_agent\_start | [named\_agent\_park\_\_HLD](./named_agent_park__HLD.md) | 3, 11, 21, 23 to 25 |
| What a session leaves | The note, the dialog and the last messages with other agents | named\_agent\_park writes the note, named\_agent\_start the rest | [session\_handoff\_\_HLD](./session_handoff__HLD.md) | 1, 2 |
| named\_agent\_wake\_daemon | Starts an agent that isn't running when a message for it comes | The hook at SendMessage and send\_named\_agent\_message ([agent\_messaging\_\_HLD](../../coordination/agent_messaging/docs/agent_messaging__HLD.md)), named\_agent\_start | below | 4 |
| named\_agents\_reconnect\_and\_continue | Connects sessions to Remote Control again, has them go on after a usage limit, and closes a forgotten menu that holds up messages | The tmux sessions | [named\_agents\_reconnect\_and\_continue\_\_HLD](./named_agents_reconnect_and_continue__HLD.md) | 18 |
| named\_agent\_standing\_text\_hook | After a compaction, renews the instructions and gives the agent the running session's last talk with the `user` back | Claude Code | [named\_agent\_compaction\_\_HLD](./named_agent_compaction__HLD.md) | 12 |
| agent\_tabs\_open | Shows the sessions to the user as tabs on the Mac | iTerm2 | below | 20 |

The code is in src/nn/agent\_systems/named\_agents/. All parts are built. What an agent reads at its start is in agent\_start\_docs\_\_HLD (Drive only), and what is different for coders, test\_managers and test\_coders in coders\_and\_test\_managers\_\_HLD (Drive only).

Almost all named agents run on ned-box, and nn-leader runs on the Mac. Each agent has one machine, one permanent worktree, \~/NN-worktrees/NAME, and, while it runs, one tmux session called NAME. Only nn-leader can also run in the Claude desktop app, without tmux. There, the programs that start, end or type into a tmux session can't help it.

## 4. Data

NAME/ stands for \~/.local/state/nn-agents/NAME/ on the agent's machine. Git has none of these files, because they hold Drive IDs, local paths and talk with the \`user\`, which must not reach the public repo.

| **What** | **Where** | **If it is lost** |
| --- | --- | --- |
| The agent's instructions | Master: a doc in Drive. Its export: \~/.config/nn-agents/NAME\_\_instructions.md | If the export is lost, no start works until somebody exports the doc again by hand: a start renews it, but refuses to begin without one |
| Which agents can be woken, and the settings | \~/.config/nn-agents/nn-agents.json | No agent can be woken, park or hand off |
| The note of each session | NAME/session\_handoff\_notes/SESSION-ID.md | The next session gets the old one's last text instead |
| The session record: which session runs, or is parked and will be opened again | NAME/session\_record.json | The next start is fresh, also after a crash or for a parked coder. As long as it is missing, hooks that act only in the agent's own session do nothing |
| The list of sessions | NAME/session\_list.jsonl | The next session doesn't know which one came before it |
| The transcript of each session | \~/.claude/projects/ | The dialog and a resume are impossible |
| The dialog and the last messages | NAME/previous\_dialog.md, last\_agent\_messages.md | Each new session gets them anew from the transcripts. After a compaction, NAME/talk\_with\_user.md holds the running session's own talk with the `user` |

What a crash leaves: a session record, and no tmux session. Just before it ends a session, named\_agent\_park deletes the record, or marks it as parked if a coder's session is to be opened again. So a record without that mark shows the next start that the session wasn't ended on purpose, and it resumes that session.

## 5. Walks

**A hand-off.** A hook tells docs\_manager that its context is past its limit. It finishes the task in hand, and runs named\_agent\_park --hand-off with its note. The command saves the note, checks that everything is committed and pushed, starts the helper and returns. When the turn is over, the helper deletes the session record, ends the tmux session, and runs named\_agent\_start with the old transcript. That start writes the dialog and the last messages, and puts the note, the open pull requests and the open task rows into the first prompt. The new session checks what is true now, and goes on. Nobody else is told.

**A park, and a message.** tools\_manager has nothing left to do, and runs the command without --hand-off. The note and the checks are the same. Its session stays open until it has been quiet for 10 minutes, or longer in some cases, and then ends. Hours later, docs\_manager sends it a message. The hook at SendMessage sees that it isn't running and asks the wake daemon, which runs named\_agent\_start. The hook lets the message through once the new session can take it.

**A crash.** ned-box runs out of memory, and the session of test\_systems\_manager is killed. Nothing notices. At the next message for it, named\_agent\_start finds a session record without a tmux session. It resumes the old session with its whole conversation, and says that it probably crashed and that a command may have stopped partway. If a resumed session wrote its last line within 10 minutes of the resume, the next start makes a fresh one, so that no session crashes forever.

## 6. Rules for several parts

- **Nothing ends unless the work was saved and the files for the next start were there when the agent asked.** If a check fails, or a turn takes too long, the session goes on, and the agent or a manager is told. If the start after a hand-off fails all the same, the agent is down, and a manager gets the command that starts it.
- **Alerts go to agent\_systems\_manager,** or to coordination\_manager if that one can't be reached or is itself the agent in trouble.
- **A prompt that a program types says that the \`user\` did not type it,** and a message that a program sends names the program. Claude Code records typed text as the \`user\`'s, and agents and programs would take it for the \`user\`'s wish.
- **A long-running program runs changing code as a fresh process.** It would otherwise go on with the code that it started with. The daemon therefore calls named\_agent\_start as a command, and loads its own new code with daemon\_loop\_\_common (maintenance\_\_contract (Drive only), section 23).

## 7. Decisions

- **Interactive sessions in tmux, not claude -p.** Messages between the Mac and ned-box go over Remote Control, which Anthropic documents only for interactive sessions (not tried with claude -p), and the \`user\` can watch an agent and type to it. Between turns, claude -p gets messages only while a program keeps its input open, and it stops background jobs 10 minutes after its last turn. Both count toward the same limits of the subscription (Anthropic's docs, 2026-12-28). For one job with a clear end, claude -p is right, and mini\_agent\_start uses it.
- **ned-box for nearly all agents, not the Mac or Claude's cloud.** ned-box has 59 GB of memory and the Mac 16, and a session used 350 to 550 MB (2026-12-08). The cloud counts toward the same usage limits and can't reach ned-box, its logs or the \`merge gate\`. It would save little, because most of the load on ned-box comes from tests and browsers. It could help while ned-box is down, or for a one-off job that needs only the code on GitHub.
- **No cap on running agents.** But more of them help only while reviews and tests keep up.

## 8. Not built yet, and open

- **A watch for agents that crashed or hang.** Nothing is planned. Whoever waits for an overdue answer has to look.
- **A restart of all agents that had work in hand after a reboot of ned-box.** Today the wake daemon comes back by itself, but an agent that gets no message stays down. ned-box never reboots by itself for updates. \`#aspirational\`
- **A reminder for an idle agent that forgot to park.** Nothing is planned.
- A check in named\_agent\_start whether nn-leader is open in the desktop app. Nothing is planned. Today only the runbook warns of the second session that such a start would make.
- **Start, park and wake for codex and agy.** Open: how would that work there? Recommendation: wait until an agent of the roster runs on them.
- **Background commands that outlive their session.** Each would be a systemd `user` unit that writes its output to a file in the agent's state folder and, if the session is gone at its end, messages the agent, which also starts it. It isn't being built, because two thirds of these commands are reviews and merges that end within 2 to 4 minutes (median).
- **An idea of the \`user\`'s, neither decided nor assigned:** hooks, path-scoped rules and other ways to interrupt an agent may belong in one HLD.

# Single parts

## named\_agent\_create, and retiring

**Its job:** make a new agent in one command, which nn-leader or agent\_systems\_manager runs after the \`user\` has approved the agent's row in [agents\_roster](../agents_roster.md). It checks the name, the row and the sign-ins to GitHub and Google Docs, makes the worktree, puts the instructions that somebody wrote into a doc in Drive, exports them, and starts the agent. It skips what is already done, so it can be run again after it stopped partway.

- The export is outside the repo, so that its Drive IDs never reach Git.
- The instructions have two parts. "Durable" is in the context at every call, so it is at most one page. "At the Start" goes only into the first prompt of a new session.
- If several agents share an area, each has its own row and worktree, and each after the first gets a number: code\_review\_system\_manager\_2.
- An agent that named\_agent\_create starts at once acts in its first session as its GitHub account, not as its own GitHub App, because it isn't in nn-agents.json yet ([github\_accounts\_and\_tokens\_\_runbook](../../../identity_and_security/docs/github_accounts_and_tokens__runbook.md)).

**Retiring** is done by hand, by nn-leader or agent\_systems\_manager, after the \`user\` agrees, and only when the area goes away or joins another ([agent\_systems\_manager\_\_runbook](../../docs/agent_systems_manager__runbook.md), "Retire an Agent"). An agent without work parks instead.

**Not built:** the entry in nn-agents.json, without which nothing can wake the agent, is a step by hand ([agent\_systems\_manager\_\_runbook](../../docs/agent_systems_manager__runbook.md)). There is no command for retiring. \`#aspirational\`

## named\_agent\_wake\_daemon

**Its job:** it always runs on ned-box, and starts an agent of ned-box when a message needs it. Two things ask it to: the hook at SendMessage, and send\_named\_agent\_message, which programs use. nn-leader, on the Mac, is started by nn\_leader\_start\_on\_message instead. How a request looks and how the sender waits is in [agent\_messaging\_\_HLD](../../coordination/agent_messaging/docs/agent_messaging__HLD.md), section 3.

- **What wakes nobody by itself:** a GitHub issue, a review, the end of CI, or a new task row. Whoever sees such work for a parked agent messages it. Programs message an agent when the \`user\` writes or decides something on a page that it owns, or on which it asked or suggested something, when a review by agy comes late and asks for changes, and when everything that a task row of the agent's names in \`#blocked\_by\` is over (agent\_waits\_\_HLD (Drive only)).
- **If a start fails,** the message is refused, and the sender is told why, and to tell agent\_systems\_manager.
- **If its config breaks while it runs,** it goes on with the agents that it knows, and alerts a manager. That helps if, say, one entry is wrong. If the file is gone or isn't JSON, no agent can be woken, because nobody asks the daemon any more. If the config is broken when it starts, it stops, stays stopped and alerts nobody.
- **New code** it loads only while no request waits, because the restart makes it forget which requests it has served.
- **If it hangs,** systemd replaces it. It gives a sign of life at each turn of its loop, and before and after each command. If none comes for 5 minutes, systemd starts it again. That limit has to stay longer than the longest start, which is cut off after 3 minutes.

## agent\_tabs\_open

**Its job:** the \`user\` sees each agent at work on the Mac without opening anything. A launchd job runs it every 10 seconds, and it opens one iTerm2 tab for each new session of an agent, over ssh for ned-box. test\_managers, test\_coders and experts get none, because the \`user\` wants none for them. Trial agents and mini-agents get none either.

- Each start of an agent opens a tab only once. So a tab that the \`user\` closes stays closed until the agent starts again.
- It notes a start before it asks iTerm2 for the tab, and doesn't ask again after a timeout. While the screen is locked, iTerm2 answers nothing and carries out all requests later, so asking again would open several tabs for one agent. The price: if iTerm2 quits before it answers, that tab never opens.
- It skips a pass when iTerm2 isn't running or the screen is locked.
