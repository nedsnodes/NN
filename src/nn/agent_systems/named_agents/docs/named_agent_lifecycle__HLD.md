Owner: agent_systems_manager

**Parent:** [**agent\_systems\_\_AA**](../../agent_systems__AA.md)

Read to use: [agent\_systems\_\_AA](../../agent_systems__AA.md) · [agent\_systems\_manager\_\_runbook](../../docs/agent_systems_manager__runbook.md)

Read to change: agent\_systems\_\_contract (Drive only) · coders\_and\_test\_managers\_\_HLD (Drive only) · [agent\_messaging\_\_HLD](../../coordination/agent_messaging/docs/agent_messaging__HLD.md) · [agent\_tasks\_\_HLD](../../agent_tasks/docs/agent_tasks__HLD.md) · [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)

---

# The life of a named agent, from start to retirement: the design

For whoever changes, reviews or tests how named agents are created, started, handed off, parked, woken, resumed after a crash and retired, and what one session leaves to the next. If you only use this, [agent\_systems\_\_AA](../../agent_systems__AA.md) is enough; the steps for creating, retiring and rescuing an agent are in [agent\_systems\_manager\_\_runbook](../../docs/agent_systems_manager__runbook.md). All of it is built and in use, except what section 11 lists. Coders, test\_managers and test\_coders have a design of their own, coders\_and\_test\_managers\_\_HLD (Drive only).

## 1. The Idea

What it is for: a named agent's name marks an area of responsibility, not an all-day session. A session runs while the area has work. When it has none, the agent parks: its session ends, and what it needs next time stays in its `session_handoff_note`, in the task list, in its worktree and in the old session's dialog. When the agent still has work but its context is large, it hands off to a fresh session of itself. So the number of live sessions, and the memory they use, follow the work in flight, not the size of the roster.

Why: a fresh start costs little beside a long session (for a test\_coder $1.26 in the median, up to its first edit, measured on 2026-12-27), and a running session rereads its whole context on every call. More running agents help only while reviews and tests keep up.

What makes it happen without anyone remembering it: named\_agent\_context\_handoff\_hook reminds an agent whose context passes its limit. Its instructions tell it to park when it has no work. The answer of named\_agent\_park says how to end the turn. The first prompt gives the next session everything that was left for it. And the wake daemon starts a parked agent when a message comes. Two things nobody is reminded of: a session that crashed or hangs (section 5), and an agent that had work in hand when the machine restarted (section 11).

Who reads about it: an agent that hands off or parks needs only those messages. Whoever creates, retires or rescues an agent reads [agent\_systems\_manager\_\_runbook](../../docs/agent_systems_manager__runbook.md).

What a session doesn't load: the plugins and skills that the `user`'s claude.ai account syncs to Claude Code, such as those for Figma, Slack, Word files and PDFs. named\_agent\_start turns them off with --settings, for its own sessions only, because they add about 6,000 tokens to every start and `NN`'s agents on ned-box didn't use their skills. `NN`'s own skills stay. An agent that needs what is turned off is named in claude\_ai\_plugins\_agents in nn-agents.json, and gets it from its next start. For every agent but nn-leader, named\_agent\_start also turns off what comes with Claude Code or the account and `NN`'s agents don't use: the tools for claude.ai artifacts, the claude.ai connectors, workflows, Claude Code's own skills, and the tools ReportFindings and ScheduleWakeup, and the subagents Plan and statusline-setup. That saves about 16,900 tokens at every start. nn-leader keeps this second group, because the `user` types in its session and may use Claude Code's own commands there. An agent that needs the artifact tools is named in claude\_ai\_artifacts\_agents in nn-agents.json. A session that began with tools that its agent no longer gets reopens without them, and writes its whole context to the cache again, once. A fork that is started without these settings still reads its source's cache, if that hasn't lapsed, and only adds what the settings had left out (tried on 2026-12-29). A fork of a coder's or test\_coder's session, or of one that was resumed after a crash, can't read that cache, because that session runs with --system-prompt-snapshot=off.

The goal is a stateless agent: a new session, given a few files, should know all the useful things that the ended one knew. It doesn't have to be perfect, but efficient. Losing a detail is fine when a log can give it back.

## 2. When an Agent Hands Off

This table is the one place that explains the limits. Other pages link here and give no number, except agent\_systems\_\_contract (Drive only), which promises the numbers, so that they can be tested. The code is in named\_agent\_context\_handoff\_hook, which tells each agent its own limit. named\_agent\_park uses the same number to decide whether a coder's session is kept. The percentages are of a window of 1,000,000 tokens. efficiency\_manager chooses the limits, for quality first and cost second. On 2026-12-29 it compared stretches of 60 requests by managers, coders and test agents: right after a hand-off, a session lost about twice as many details as one that went on (0.31 against 0.13 details per stretch), and sessions that went on to 384,000 to 472,000 tokens showed no harm. Ending later costs about the same. Report: \~/.local/state/nn-agents/efficiency\_manager/handoff-quality-2026-12-29/NOTES.md on ned-box.

| **Kind of agent** | **Limit** | **What it does then** | **Why** |
| --- | --- | --- | --- |
| Manager, test\_manager and every other agent not named below | 36% | Finishes the task in hand, then hands off | Each hand-off loses some details, and ending anywhere between 300,000 and 450,000 tokens costs a manager about the same |
| Coder, test\_coder | 36% | Finishes its job, and starts the next one in a fresh session. If no job waits, it parks, and the next message starts the fresh session. If it parks below the limit, or in the middle of a job (with a pull request of its own open), it gets its old session back | The limit is as for a manager. A finished job is a good moment for a fresh session, because a coder needs little from one job to the next |
| Expert (NAME\_expert, which knows a body of docs or code) | 50% | Finishes the task in hand, then hands off. The new session first reads the whole body again | Each restart costs it that reading, so it restarts less often |
| nn-leader | 33% | Finishes the task in hand, then hands off, also when it has no work left, because it never parks. In the Claude desktop app it can't run the park command, so it writes its note and starts the next session itself. If the app refuses, it goes on with its work and tries again at a later message that the `user` typed | For nn-leader, the difference in lost details was within chance, so nothing speaks for more hand-offs. A limit of 23% would save some cost, but the `user` wants no saving on session length that may lose details |

- The limit never interrupts a job. The agent finishes the task in hand first, and waits for subagents and background tasks that would have to start again. If Claude Code compacts its session in the middle of a task, it goes on with the task. The hook only reminds, once per session, and never starts a hand-off.
- The user or nn-leader may ask for a hand-off at any time. The agent needs nobody's permission for one of its own.
- An agent with no work left parks instead, whatever its context. Only nn-leader never parks.
- Before the next expert is created, the user is asked whether its limit should be 45%: Claude Code compacts a session at about 500,000 tokens, so at 50% the reminder may never come. No expert runs today.

## 3. The Stages

Create is done once. Start, hand off, park and wake repeat. Retire ends the agent. The wake daemon is named\_agent\_wake\_daemon, a program that always runs on ned-box. What the tools promise in detail is in agent\_systems\_\_contract (Drive only).

### Create

named\_agent\_create checks the name, the roster row and both sign-ins (GitHub and Google Docs), makes the agent's worktree, on detached main, puts the instructions that someone wrote in a Drive doc, exports them to \~/.config/nn-agents/AGENT-NAME\_\_instructions.md, and starts the agent. They are exported outside the repo so that their Drive IDs never reach Git. It skips what is already done, so it can be run again after it stopped partway. nn-leader or agent\_systems\_manager runs it, after the user approves the agent's row in [agents\_roster](../agents_roster.md). Adding the agent to nn-agents.json, without which nothing can wake it, is a step by hand.

Instructions have two parts. "Durable" is loaded on every call, so it is at most one page. "At the Start" goes only into the first prompt of a new session. named\_agent\_start adds the texts that all agents, and all agents of a kind, share. A change under "Durable" reaches the agent at its next start, or from a hook after its next compaction.

### Start

named\_agent\_start launches a session in the agent's worktree with its instructions. Anyone may run it; usually the wake daemon does.

- It first runs the start-up reads itself: the identity checks, the state of the worktree, the agent's open pull requests and its open rows in agent\_tasks\_\_list (Drive only). It puts the results in the first prompt, with the old session's note and the path of its dialog (section 4). If it can't, the prompt tells the agent to do them itself.
- It moves the worktree to origin/main if nothing would be lost ([git\_and\_github\_rules](../../../design_to_main/git_and_github/git_and_github_rules.md), section 1, "How Worktrees Stay Current with Main"), and answers Claude Code's trust and onboarding screens in advance, so nobody types anything.
- It runs claude in a detached tmux session named for the agent, with Remote Control on, the instructions added to the system prompt, and a first prompt that says that the user did not type it.
- Why an interactive session in tmux, and not claude -p: messages between the Mac and ned-box travel over Remote Control, which Claude Code documents only for interactive sessions, and the `user` can watch an agent and type to it. A claude -p session can receive messages from its own machine, but between turns only while a program keeps its input open, and it stops background jobs 10 minutes after its last turn unless a setting changes that. Both are billed the same way: they count toward the subscription's limits. (From Anthropic's documentation on 2026-12-28; whether Remote Control works with claude -p wasn't tested.) Use claude -p for one job with a clear end, as mini\_agent\_start does.
- It needs the worktree, the instructions file and the account's token file. If one is missing, it starts nothing and says which. If the agent already runs, it changes nothing and reports already\_running.
- While the advisor trial runs, about half of the sessions of every agent but nn-leader get a paragraph in their standing text on when to call Claude Code's advisor tool, to see whether that lowers the cost without more faults. The last character of the session ID, a random hex digit, decides the half (even: with the paragraph), so that a start, a reopening and the compaction hook agree without a record to look up. efficiency\_manager runs the trial and compares the halves. When it ends, the code of the trial goes; if the paragraph stays, it moves into the text for all named agents.
- In the trial of reader reports, half of the sessions get a paragraph after the text on parking. It asks whether an `NN` page or `NN` code misled the agent, and to report it with reader\_report in the same shell call as the park command, so that a report costs no extra step. That is why named\_agent\_park has no option for it, and why the question isn't in its output, which many agents read only after their last step. A coder's reopened session, which parks by itself, runs the report alone before it ends its turn. pinfo\_manager runs this trial. When it ends, its code goes too.
- The agent then starts work. It posts no hello and runs no watcher, unless its instructions say so.
- A coder or test\_coder may get its old session back instead, without these reads (coders\_and\_test\_managers\_\_HLD (Drive only), section 2).

### Hand off

The agent runs named\_agent\_park --hand-off with its note on standard input (--note -) and ends its turn. Without --note, the command asks for the note, and the agent writes it in a further step, which costs a read of its whole context. A helper in its own tmux session, NAME-park, then ends the old session and starts a fresh one, which gets the note and reads the old session's talk with the user, if there was any.

- Why not let Claude Code compact instead: its summary is private to one `agent_binary` and outside NN's control. Section 6 compares the two.
- Before anything ends, named\_agent\_park checks that nothing is uncommitted or unpushed, and that the session can be started again. If a check fails, the session goes on, and the command says what to fix.
- The helper waits at least 20 seconds, and up to 30 minutes for the agent's turn to end. After that it leaves the session running and alerts a manager. It outlives the session, starts the new one from tmux's clean environment, and is the lock against two hand-offs at once.
- The agent tells no other agent. A message sent while it is down waits up to 3 minutes for the new session, or is refused, and the sender is told to send it again.
- If the new session doesn't start, a manager gets an alert: agent\_systems\_manager, or coordination\_manager if that one can't be reached or is the agent itself. On the Mac, a notification shows too.
- At nn-leader's hand-off from a tmux session, the Mac plays one chime shortly before the old chat closes, because the `user` may otherwise go on writing to a chat that has ended. The helper plays it, not the agent, because only the helper knows the moment. It then waits 20 seconds more, so that a message that the `user` is just finishing still gets its answer. There is no second sound for the new session, because the `user` couldn't tell the two apart, and the new session reports in its chat anyway. The volume is raised for the chime, because the volume may be low, but not in headphones, and never when the Mac is muted. On the phone the sound doesn't help, so the agent's last message also says that the chat closes, and goes out as a push notification too. Text that stands unsent in the input box can't be saved: the `user` writes in the Claude app, whose box the helper can't see.
- In-process subagents and background commands report only to the session that started them, so a hand-off loses their reports. That is why the agent finishes or records them first.

### Park

The agent runs named\_agent\_park with its note on standard input, as for a hand-off, and ends its turn, when nothing is left that it can do now. Its session stays open until it has been quiet for 10 minutes, or for an hour if the user has just been writing to it, because the next message often comes within minutes and would cost a new start. Then the session ends. The worktree stays. A coder or test\_coder whose parked session is opened again doesn't have to do this a second time: its start also starts the waiting park, without the command and without a note, because the same session comes back. Only if the next start would open a new session, because the context is past its limit and no pull request is open, must the agent run the command and write a note. In three test\_coders, parking again and again took 13% of what their turns cost.

- The checks are those of a hand-off, and a manager gets an alert here too if the session can't be ended. The 10 minutes are park\_quiet\_wait\_s, in seconds, in nn-agents.json.
- If all that is left is waiting for another agent, it pushes its branch, if it has one, has a row for the wait in agent\_tasks\_\_list (Drive only), and parks. That agent's message wakes it.
- A review, CI and the user's answer wake nobody. So the agent doesn't park while it waits for a review or CI: it waits with a command in the background, whose end continues its session, and parks afterwards. If it waits for the user's answer, it asks nn-leader to message it with the answer.
- A message during the wait goes to the open session, and the park goes on by itself: the wait starts again when that turn has ended. If the turn changes what the next session must know, the agent corrects the note's file. It cancels the park only if the message brings work that goes on after the turn. A waiting park that the start of a coder or test\_coder made waits for background commands and subagents, so the agent cancels it only if a timer that it set must still go off. A message sent in the last seconds, while the session is closing, waits until it has ended and then starts the agent.
- named\_agent\_park leaves a session open on purpose if it is still busy after 30 minutes, or if its work was no longer saved at the end of the wait.

### Wake

The wake daemon starts a parked agent with named\_agent\_start when a message for it arrives, from another agent's SendMessage or from a program through send\_named\_agent\_message ([agent\_messaging\_\_HLD](../../coordination/agent_messaging/docs/agent_messaging__HLD.md), section 3). GitHub issues, reviews and new tasks wake nobody, so whoever sees such work for a parked agent messages it. A program messages the owner of a task row when everything that it waits for in `#blocked_by` is over, such as a date, a pull request or another task, when a date later than tomorrow in it has no written reason ("Date because:"), and when such a date was moved later for the second time or more, even with a reason.

- Once awake with nothing assigned, an agent whose instructions say so takes its next task from the task list ([agent\_tasks\_\_runbook](../../agent_tasks/docs/agent_tasks__runbook.md), Picking a Task).
- The daemon has no limit on starts or running agents.
- If an error stops the start, the message is refused. The sender is told why, and tells agent\_systems\_manager, who starts the agent by hand (coordination\_manager does, if the agent is agent\_systems\_manager). Then the sender sends it again.
- A program that keeps running keeps the code it started with. So the daemon runs named\_agent\_start as a fresh process for every wake. Its own code and its config, nn-agents.json, it watches itself. When its code changed, it replaces itself with a fresh copy in the same process, but only while no wake request waits, because the memory of which requests it has served is lost. When the config changed, it reads it again. If the config is broken, it goes on with the agents it knows and alerts a manager: stopping would silently end all waking. The rule for any long-running `NN` program: run code that changes as a fresh process, and use daemon\_loop\_\_common (maintenance\_\_contract (Drive only), section 23) to load the program's own new code.
- systemd replaces the daemon if it hangs. The daemon gives a sign of life each time around its loop, and before and after each command it runs. If none comes for 5 minutes, which is longer than the longest start, systemd stops it and starts it again.

### Retire

nn-leader or agent\_systems\_manager ends the agent for good, by hand, after the user agrees. Only when its area goes away or merges into another; an agent with no work parks instead.

## 4. What One Session Leaves to the Next

Project state is what NN keeps for everyone: the design docs in Drive, the code on main, and GitHub's issues and pull requests. Agent state is what a running agent knows that isn't there yet: discussions in progress, decisions not yet written down, who waits for whom, where its work lives, tool quirks it has learned, and what the user wants right now. Anything durable moves into project state as soon as it is settled, not at the end of the session.

### The Session Handoff Note

A file of at most about ten lines, \~/.local/state/nn-agents/NAME/session\_handoff\_notes/SESSION-ID.md, which named\_agent\_park writes from its standard input, or tells the agent to write ([NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md), `session_handoff_note`). It is a file and not a chat message, so it doesn't fill the chat, where the user has no use for it, and it isn't a Google Doc, so Drive can't refuse it. named\_agent\_start gives it word for word to the next new session, after a park as well as a hand-off. So the agent has no doc of its own state to keep up to date. No tool checks what the note says. If a session leaves no file, the next one gets its last message instead. codex and agy keep no note.

| **What the next session needs** | **Where it is** |
| --- | --- |
| What the agent was in the middle of, what to do first, who waits for whom, and what it deliberately isn't doing yet | The note |
| What the user wants now | The dialog has their own words; the note names what is still open |
| A job that waits for someone, a merge or a date | A row in agent\_tasks\_\_list (Drive only), added when the wait starts |
| A decision that was made, or a lesson learned | The page it belongs on |
| An open question for the user | user\_tasks\_\_list (Drive only), with a row in agent\_tasks\_\_list (Drive only) if a job waits for the answer |
| Branches, worktrees and pull requests | Git and GitHub: the first prompt has the state of the agent's own worktree and its open pull requests. Work in another worktree, or on a branch without a pull request, needs a line in the note or a task row |
| Background watchers and scheduled reminders | The note, with what starts each again |
| Anything else that was said or done | The old session's transcript, which the first prompt names |

A rule or fact that stays true never goes in the note, because it would be copied from note to note.

### The Old Session's Dialog

An agent writes its note from memory, so it can leave out or change what the user said. So named\_agent\_start also writes the old session's talk with the user, from its dialog ([agent\_systems\_\_glossary](../../docs/agent_systems__glossary.md), `session_dialog`) to \~/.local/state/nn-agents/NAME/previous\_dialog.md, on the machine where NAME starts, and the first prompt tells the new session to read it. Where the note misstates what was said, the dialog wins. The new session isn't asked to compare the two, because that would fill its context with the mechanics of the hand-off.

- It holds, word for word, what the user typed, the agent's answer to it, and the agent's last report before the `user`'s message reached it, because a "yes" means nothing without the question. If that report asks nothing, the newest earlier one that does is there too: reports that other agents' messages set off often come between the question and the user's answer. Queued messages that the old session never read come last, because they are open work.
- It leaves out the messages between agents that the old session read, and what the agent wrote while it worked, because they distract the new session from what the user wants. In nn-leader's session of 2026-12-27 they were about three quarters of 558,000 characters. What is still open with other agents must stand in the note. But notes leave some of it out: of 17 details that notes left out and sessions then lost, 7 were a promise, an answer or a date that had passed between agents (efficiency\_manager's count of 2026-12-29). So the new session also gets last\_agent\_messages.md, with the beginnings of the newest 40 messages, also from earlier sessions of the last 24 hours: 800 characters each for the newest 20, 300 for the others. By that count, it would have shown 6 of the 7, one of them only in part. The sizes were chosen to fit these few cases. Only the beginnings, because the whole texts would distract the new session; the file names the transcripts that hold them. It is a file of its own, and not a part of the first prompt, because it can have over 20,000 characters and the prompt must stay under 48,000 bytes. If the user typed nothing and the old session left a note, there is no previous\_dialog.md, unless a message was never read.
- If the old session left no note, the file holds the messages between agents and all that the agent wrote, too.
- The rest is only in the transcript, whose path the new session gets: tool calls, thinking, the user's answers to the question tool, and their reasons for refusing a tool call.
- A program writes it, so the ending agent doesn't choose what its successor sees. It isn't summarized.
- It holds at most the newest 200,000 characters, and says how many were left out. The newest message, and those that the old session never read, always stay whole, even if the file then gets longer.
- If it can't be written, the first prompt names the transcript to search instead, and the hand-off goes on.
- Only the last session's dialog is given. What an older session said is in its transcript.

### Before Acting on It

The new session loads AGENTS.md, its instructions and the first prompt, reads the dialog and last\_agent\_messages.md if they are there, and follows pointers only when it needs the detail. Before it acts on anything that was in flight, it checks what is true now, read-only (gh pr list, git worktree list), because another agent may have merged or changed that work meanwhile. Notes and dialogs stay in state files on the agent's machine, because they hold Drive IDs, local paths and in-flight talk with the user, which must never reach the public repo.

## 5. Crashes and Hangs

named\_agent\_start gives each session its own ID and records it in \~/.local/state/nn-agents/NAME/session\_record.json. named\_agent\_park deletes that record just before it ends the session, or, for a coder's or test\_coder's session that will be opened again, marks it "parked": true. So a record without that mark and without a running tmux session means a crash, an out-of-memory kill, a reboot, or a session that someone killed. The next start then runs claude --resume with that ID, and the agent has its whole conversation back, with the same name and Remote Control link. Claude Code asks no question (checked on 2026-12-23 and 26, with 2.1.357 and 2.1.358, the second on a session of 380,000 tokens that was ten hours old).

- Nothing watches for crashes: a crashed agent stays down until a message arrives for it, or someone starts it. A session that hangs while its tmux session lives on isn't noticed either.
- The first prompt of a resumed session says that it probably crashed, and that a command it was running may have finished, stopped partway or still be running.
- A resume leaves the worktree where it was, because the session remembers its files as they were. It does load the instructions as they are now (--system-prompt-snapshot=off); by default Claude Code would keep the old text.
- No loops: if the transcript's last write came less than 10 minutes after the last resume, the next start is a fresh session, told to read the end of the crashed transcript. So a resumed agent that did a few minutes' work, sat idle and was then killed gets a fresh session too.
- \--fresh ignores the record, for a session that someone killed on purpose or that hangs again. --previous\_transcript always starts a new session, with the note and dialog of the session named, such as after a hand-off that failed.
- A resume whose prompt cache has lapsed rereads the whole context at full price, once per crash.
- named\_agent\_start --resume\_without\_prompt resumes a session and starts no turn, for a program that ends idle sessions on purpose, such as an automatic restart of ned-box. An idle agent has no work to check, so the turn after a crash would only cost a read of its whole context. The other way, to leave such agents closed until a message comes, costs nothing either, but the `user` would then find no chat to write in.
- This covers only agents that named\_agent\_start runs in Claude Code.

### After a Switch of the Claude Account, or a Usage Limit

When the `user` signs a machine in to another Claude account, every running session there loses Remote Control, and stays without it until somebody types /remote-control in it. Claude Code reconnects by itself only after a network failure, and has no setting for this case (its docs, read on 2026-12-29). When the account's usage limit is reached, the running turns end, and most of these agents then do nothing until a message comes. Claude Code says that it goes on by itself after a reset, but only if the reset is at most 24 hours away and nobody signs in to another account, and in our transcripts of December 2026 it never did.

named\_agents\_reconnect\_and\_continue handles both, for sessions in tmux. It runs every minute, by a timer on ned-box and by a launchd job on the Mac, where nn-leader is. If nn-leader runs in the Claude desktop app, no program can type into it, and the `user` reconnects it. agent\_systems\_\_contract (Drive only), section 18, says exactly what it does.

- It looks at the state of each session, not for the switch itself: at bridgeSessionId in Claude Code's session file, and at whether the last answer in the transcript is the error rate\_limit. So it also helps when a connection was lost for another reason. To compare the account's ID in \~/.claude.json with an earlier one would find only a switch.
- To learn whether the limit is over, it asks a small model for one word, only while a stopped session waits. That costs nothing while the limit holds. Reading the time of the reset out of the error text would break when the wording changes, and would miss a switch and bought credits.
- It types into the tmux session, because Claude Code has no other way to run /remote-control in a running session. After the reconnect, claude.ai can show the agent under another title, such as "Chat on docs-manager", until its next start, and a send from the Mac by name then fails. Neither /rename nor a name with the command cures that (tried on 2026-12-29), so named\_agent\_message\_wake\_hook gives the sender the session's address to use instead. It types the line to go on too, although a message would also work: programs can't message nn-leader, and one way for both is simpler. Claude Code records typed text as the `user`'s, so the line ends with the words by which `NN`'s programs recognize a text that the `user` didn't type.
- The program sends no message again. While an agent is disconnected, a message to it from the Mac is refused after 180 seconds, and the sender is told to send it again later, when the agent is connected again. A program's message fails while the account is empty, because a small model sends it. Many programs on a timer then send it again at their next run, but not all. A reminder that is sent only once is lost, so use a row with a date in agent\_tasks\_\_list (Drive only) instead.

## 6. Our Restart Compared with Claude Code's Compaction

Our restart, a hand-off or a park and the next start, is the normal way to get a small context. A compaction, in which Claude Code replaces the conversation with a summary, comes by itself in two cases: when a task has filled the context to about 500,000 tokens (80% of what is left of 645,000 after 20,000, by --autocompact=645000, which named\_agent\_start passes), and when a session with more than 200,000 tokens has been idle for almost an hour. The agent then goes on with its task. The third way, to let the session compact, end its process and open it again with claude --resume, isn't used today. This section doesn't hold for a coder's or test\_coder's session that is opened again.

| **What an agent has** | **Our restart** | **Compaction** | **Compact, end, resume** | **How checked** |
| --- | --- | --- | --- | --- |
| Its instructions | new, exported from Drive; if the export fails or takes over 10 seconds, the last exported text, with a warning from named\_agent\_start | new: if they changed since the session's start, a hook prints them, and they replace the old ones, which stay in the system prompt | new, if resumed with --system-prompt-snapshot=off, as named\_agent\_start does | restart: code; others: test |
| AGENTS.md | new; the worktree first moves to main if that loses nothing | read again from the worktree, which a hook first moves to main if no branch is checked out and that loses nothing | as after a compaction | restart: code; others: test |
| Pages read at the start | read again | only what the summary keeps, so old | as after a compaction | test |
| Descriptions of the skills | new | new | new | test |
| Text of a skill already used | gone; new when it is used again | kept in its old version, cut if long | as after a compaction | test; the cut: docs |
| Hooks, and variables in the settings | new | new | new | test |
| Claude Code's version, with its own tools | new | old | new | docs |
| MCP servers | connected anew | stay connected as they were | connected anew | not tested |
| Open jobs | the note, task rows, pull requests and git status, as written down | in the summary | as after a compaction | restart: code; others: test with questions |
| The dialog | of the last session only: its talk with the user, word for word (section 4); the rest in the transcript | in the summary; the rest in the transcript | as after a compaction | restart: code; others: test |
| Files read, and results of commands | gone; in the transcript | what the summary keeps, and the names of up to 5 files changed last | as after a compaction | docs |
| Background commands and watchers | ended; the note has to name them | go on, and the agent knows of them | ended, and the agent is told | commands: test; watchers: docs |
| Scheduled reminders | gone | kept | kept | restart: docs; others: test |

How it was checked, all on 2026-12-26 with Claude Code 2.1.358: "test" is a session in which each file was changed on disk between two questions, both in tmux and without a terminal, with manual and automatic compactions, on claude-sonnet-5-6 (\~/.local/state/nn-agents/agent\_systems\_manager/compaction\_compared\_2026-12-26 on ned-box). "Docs" is Anthropic's documentation of that day, and "code" is named\_agent\_start. The hook in the Compaction column was built after that, and tested the same day with a trial agent on claude-opus-5-6: after two real compactions it followed a rule that had been reversed, and its worktree had moved to main (hook\_after\_compaction\_2026-12-26, beside that folder).

What follows from it:

- named\_agent\_standing\_text\_hook renews an agent's instructions and AGENTS.md after a compaction (agent\_systems\_\_contract (Drive only), section 12), in sessions whose worktree has the .claude/settings.json of 2026-12-26 or later. The pages that the agent read at its start, and the text of skills it has used, stay old. So our restart is still the normal way.
- An agent's instructions must not go into a file in .claude/rules/ or into CLAUDE.local.md: Claude Code loads both in subagents too, which would then take themselves for the named agent and park it. The system prompt and a SessionStart hook's output don't reach a fresh subagent. A fork has both, because it starts from its parent's whole conversation, so tell a fork not to park.
- A compaction is better in two things: background commands and watchers go on, and scheduled reminders stay.
- A ruling belongs on its page or in the agent's instructions, not only in the conversation. nn-leader made 5 mistakes with a lost fact after 16 compactions in one session, too few to say whether it gets worse with each. But 14 times, a ruling of the user or a rule that one summary held was missing from the next.

What agents forgot: a compaction's summary silently drops single facts, such as a doc's ID, while a restart can bring back an old line of a note that is no longer true. In our transcripts of December 9 to 26, 3 clear mistakes followed the 44 compactions (2 of them after the same one), and 1 followed the 204 restarts. Those are too few to compare as rates, and a loss that nobody noticed isn't counted. On questions about their open work, copies of 8 sessions scored 96.3 of 100 after our hand-off and 95.6 after a compaction. Reports: losses\_after\_restart\_and\_compaction\_2026-12-26, repeated\_compactions\_2026-12-26 and compaction\_vs\_handoff\_2026-12-26, in \~/.local/state/nn-benchmark-systems on ned-box.

## 7. A Check That the User's Decisions Stand in the Docs

user\_decision\_check runs once a day on ned-box. A session's knowledge ends with it, so a decision that the user made in a chat lasts only if it stands in a doc. The job takes what the user typed to an agent, a mini-agent looks for each lasting decision in the live docs, and the agent gets a message with those that it didn't find. It checks each, and puts those that are right and lasting on their pages. nn-leader's go to pinfo\_manager, because send\_named\_agent\_message can't reach nn-leader. Each run first brings its copy of the docs, \~/.local/state/user\_decision\_check/docs, up to date, also when there is nothing to check, because that folder is also the backup of the docs that exist only in Drive, and the Mac fetches it every night. The copy leaves out some docs, such as those in archived/ and temp/ (agent\_systems\_\_contract (Drive only), section 14, lists them), and it loses a doc at the next run after the doc has left the `NN` folder. So don't remove or move the folder, or turn the job off, without putting another backup in its place.

- Why a timer, and not a hook at a park, a hand-off or a compaction: it holds up no session, it covers nn-leader, whose session runs on the Mac, and one path does for all three cases.
- Why once a day, and only for messages at least 4 hours old: most decisions get written down soon after they are made, the user may still change their mind, and an agent then gets at most one list a day for each chat (pinfo\_manager can get two, its own and nn-leader's). In the week to 2026-12-26 it would have made about 30 checks, of 1 to 131 messages each.
- What the test showed: on nn-leader's session of December 21 to 26, the mini-agent, then on Opus, listed 6 and 5 of 8 known rulings in two runs, and of its 74 alarms, 7 were false and 6 weren't about lasting decisions. A check cost $0.86 on average and took under 2 minutes. Of the 68 alarms about lasting decisions, 54 stood on a page by the end, so the gain is mostly in the few that nobody would have written. Report: \~/.local/state/nn-agents/agent\_systems\_manager/decision\_check\_2026-12-26/RESULT.md on ned-box.
- The model is Sonnet: it listed 6 of the 8 known rulings in both runs, for half of Opus's price, though 11 of its 86 alarms weren't lasting decisions.
- `NN_cost`: about 500. About 250 of that is the checks: the week to 2026-12-26 would have had 29, for about $9 with Sonnet and $18 with Opus (scripts/week\_price.py beside the report). The rest is a guess for the agents' reading and acting on the lists. `NN_savings`: about 800, if 5 decisions a week would otherwise be lost, and each costs the user a minute to repeat and an agent a million tokens of wrong work. Both are estimates.
- When to turn it off: it went live on 2026-12-27. Two weeks later, agent\_systems\_manager counts how many of the items that were sent led to a change in a doc. Turn it off if that is fewer than one a week, or if more than one item in four is false or already written. In \~/.local/state/user\_decision\_check/checks.jsonl on ned-box, the items sent are those whose status isn't on\_a\_page, in lines whose problem is null. If a line's dropped\_items is above 0, some of its items may not have been sent, because their quote wasn't found in the chat, and the line doesn't say which: count only those that are in the message in the recipient's transcript. The file doesn't say what came of them, so look for each decision in the docs as they are then, and in the recipient's transcript.
- It doesn't see decisions made by clicks, such as an accepted suggestion or an answer to the question tool.

## 8. No Private Memory and No Private Task List

An `agent_binary`'s memory is what the program that an agent runs in saves by itself between sessions: Claude Code's auto-memory, Codex's memories, Antigravity's Knowledge Items (\~/.gemini/antigravity/knowledge/) with its global GEMINI.md and rules under \~/.gemini/, or any other program's equivalent. NN uses none of it, not even for a one-line pointer to a doc. Almost all memories are useful to every agent, but nobody vets them, they go out of date fast, and the user can't see and change them. So a lasting rule goes on the page where a reader would look for it, and a rule on how the user likes to work goes in AGENTS.md. If prose isn't enough, [agent\_instructions\_\_AA](../../agent_instructions/agent_instructions__AA.md), section 3, and [agent\_context\_loading\_\_best\_practices](../../agent_instructions/docs/agent_context_loading__best_practices.md) say what is stronger. A skill doesn't always load, because Claude decides from its description whether it fits. A rule that must come up every time needs a hook, and one that must also reach Codex or Antigravity needs AGENTS.md or a check in the tool itself.

- Claude Code: off for NN by "autoMemoryEnabled": false in the repo's .claude/settings.json (checked on both machines on 2026-12-25; on the Mac, only \~/NN was checked, not the worktrees). A worktree that hasn't been updated since 2026-12-08 lacks the setting until it moves to main. AGENTS.md, CLAUDE.md and skills still load. The user's other projects still use auto-memory; turning it off there is the user's choice.
- Codex: off for everything the user does in Codex. The command codex features list shows memories, false (checked on both machines on 2026-12-25).
- Antigravity: none are saved now (checked on both machines on 2026-12-25). No setting that turns them off is documented (Google's settings pages and CLI reference, read on 2026-12-26), so only NN's rule forbids them.

An `agent_binary`'s task list helps an agent plan complicated work, but it isn't set up for hand-offs, isn't vetted or tested, and doesn't follow the citation rules. So it is scratch work for one session, and a new session never starts from another session's list. Before the agent parks or hands off, each open job of its own except the one in hand, and every task for another agent or for whichever agent is free, goes into agent\_tasks\_\_list (Drive only), with each bare citation, such as "PR 12", turned into the item's title with a link. A GitHub issue is opened only when the work needs one: code tracked against a pull request, or something outside NN to track. The task record links it.

## 9. Machines, Worktrees and Accounts

- Each agent runs on one machine, where its worktree and its tmux session are. Almost all named agents, and all the managers, run on ned-box, which has 16 cores and 59 GB of memory; the Mac has 16 GB. A Claude Code session used about 350 to 550 MB (measured on 2026-12-08).
- nn-leader runs on the Mac, in a tmux session or in the Claude desktop app, where named\_agent\_start can't start it. In the app it starts its next session itself, and gets the same first prompt with named\_agent\_start nn-leader nn-claude --first\_prompt\_only. When a message for it arrives while it is closed, nn\_leader\_open\_job on the Mac starts it with named\_agent\_start. So a change to the start concerns nn-leader too. Its steps are in [agent\_systems\_manager\_\_runbook](../../docs/agent_systems_manager__runbook.md).
- Each agent has one permanent worktree, \~/NN-worktrees/AGENT-NAME, with its own .venv/. Each pull request gets a new topic branch inside it, normally from origin/main, and can join several tasks, as the git-and-github skill says: never commit directly on main. A task needs no throwaway worktree.
- When more than one agent shares an area, each has its own roster row and worktree, and each after the first gets an underscore and a number: code\_review\_system\_manager\_2.
- named\_agent\_start gives the session its GitHub sign-in, and sets the worktree's git author to match. An agent with "github\_app": true in nn-agents.json acts as its own GitHub App; the others act as their GitHub account ([github\_accounts\_and\_tokens\_\_runbook](../../../identity_and_security/docs/github_accounts_and_tokens__runbook.md)). A new agent's first session also acts as its GitHub account if named\_agent\_create starts it at once, because the agent isn't in that file yet. All Claude agents share one Google Docs account.
- Watching agents on the Mac: every named agent except nn-leader runs in a tmux session named for it. The launchd job com.nedsnodes.nn-follow-agent-tabs runs \~/.local/bin/nn-follow-agent-tabs every 10 seconds, and opens one iTerm2 tab for each agent session as it starts (over ssh for ned-box). When the session ends, iTerm2 closes the tab. Each start opens a tab only once (\~/.local/state/nn-agents/agent-tabs-opened.txt), so a tab that the user closes stays closed until that agent starts again. The tabs are live terminals: typing in one types to that agent. The job skips a pass when iTerm2 isn't running. Mini-agents and documentation-expert's answers run without tmux, so they have no tab.

## 10. Other Kinds of Agent

A mini-agent ([mini\_agents\_\_HLD](../../mini_agents/docs/mini_agents__HLD.md)) lives for one job and has none of these stages. agy and codex ([peer\_agents\_\_HLD](../../coordination/peer_agents/docs/peer_agents__HLD.md)) don't have them either, because named\_agent\_start runs only Claude Code. agy runs in Antigravity on the Mac, codex has no session on ned-box, and nothing wakes either. The merge skill has them review pull requests, and [coordination\_\_AA](../../coordination/coordination__AA.md) says how to ask them something.

## 11. Not Built Yet

- Start, park and wake for agy and codex. Open question (#open-question): how would they work there? Recommendation: wait until a roster agent runs on them. `#aspirational`
- A background command that outlives its session. Design: run it as a systemd user unit of its own, which writes its output to a file in \~/.local/state/nn-agents/AGENT-NAME/ and, if the session is gone when it ends, messages the agent with send\_named\_agent\_message, which also starts a parked agent. A prototype worked on 2026-12-26. It isn't being built, because two thirds of the background commands are reviews and merges that end within 2 to 4 minutes (median). `#aspirational`
- A watch for agents that crashed or hang. Today someone has to notice it (section 5). Nothing is planned.
- The entry in nn-agents.json by named\_agent\_create. Today it is a step by hand, and a new agent without it can't be woken.
- A command that runs the steps of retiring an agent. `#aspirational`
- A restart of all agents that had work in hand after a reboot. The wake daemon starts again by itself, and an agent that was running resumes when a message arrives for it, but nothing restarts one that gets no message. ned-box installs Ubuntu updates by itself but never reboots for them, so a reboot is always started by someone or caused by a fault. A script, run by hand after a reboot, was planned for when NN has long-lived agents running. `#aspirational`
- Warm start: load an agent's always-on prerequisites (its instructions, AGENTS.md, [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md), [naming\_\_AA](../../../pinfo/naming__AA.md)) into a clean session with no task, and record that session's ID with a hash of those files. Later sessions fork from it instead of loading everything again, and it is rebuilt when a file changes. Measurements: [cold\_read\_\_HLD](../../../pinfo/prose_review/cold_read/docs/cold_read__HLD.md), section 4. `#aspirational`
- Open question (#open-question): is a second, clean restart worth it once the new session has read the dialog? Its note would then hold what matters, and the next session would start smaller.
- A meta-tool that reads the `agent_binary`'s task list when a session ends, and offers its open items as rows for agent\_tasks\_\_list (Drive only). `#aspirational`
- An idea from the user, not yet decided or assigned: hooks, path-scoped rules and other ways of interrupting an agent may belong together in one design, such as an Interrupting Agents HLD.

## 12. What Has Been Tested

- In the first restore test, a fresh session that read 4,509 bytes about the work in flight answered questions on it as well as the original of 530,000 tokens. That covered only recall and pointers, in one turn, with the handoff docs of that time, and not compacting.
- With session handoff notes, copies of 8 sessions scored 96.3 of 100 on their open work (section 6). In 8 starts of two agents with them, nothing was lost.
- Not tested yet: a restored agent that goes on with its own half-done work of several steps.
- To test a change to what one session leaves to the next: in the A/B benchmark program (ab\_benchmark\_run), a new session with the note and the dialog answers questions about the work in flight, scored against the original agent's answers, and the report compares its context cost with going on in the original session.
