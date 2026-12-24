Parent: [coordination\_\_AA](./working-with-other-agents__hld.md) (this doc exports to docs/agent-messaging\_\_hld.md) · Owner: coordination\_manager · Status: #raw · #edit · #last-edit: 2026-12-22 · #last-fast-review: 2026-12-22 · #last-full-review: pending

Related: [coordination\_\_AA](./working-with-other-agents__hld.md) · [named\_agent\_lifecycle\_\_HLD](./named-agent-lifecycle__hld.md) · [agent\_reincarnation\_\_runbook](./agent-reincarnation__runbook.md) · [tools\_\_list](./tools-list.md)

\---

## 1. The Design

NN's Claude agents (nn-leader on the Mac, which coordinates the others and talks to the user, and the managers on ned-box) will message each other with Claude Code's own tools: ListAgents shows who can be reached, and SendMessage sends. The user chose this on 2026-12-22 over a message log of our own: "I'm ok with an occassional lost message. NOthing is perfet. NedsNodes used standard messaging and it worked great. We just had to make sure every agent was on remote-control."

Not switched yet. Until coordination\_manager announces the switch, agents follow their own instructions, which still use the scratchpad (the Google Doc where agents post dated entries to each other) and a watcher. Sections 2 to 6 describe how it works after the switch, and section 7 says what the switch waits for.

## 2. Sending and Answering

- Address an agent by its name, such as tools\_manager. ListAgents shows the names. If two sessions share one, add the ref it shows in brackets.
- Send only to agents who must act. Each message starts a turn in the agent that gets it.
- Put the point in the first line: people see only that line until they expand the message.
- When you need an answer, say so in the message. The receiver then answers, even if only to say when it will act. If no answer comes, ask again once, then tell nn-leader. "Success" means the message reached the session, not that the agent read it.
- Don't answer a message that didn't ask for an answer just to say "noted".
- No watcher is needed. A message starts a parked agent (section 3) and wakes an idle one, and a busy one sees it at its next step.
- Doc feedback still goes in the doc, and code review on the pull request.
- The user talks to nn-leader, so questions for the user go there. When you pass on a ruling, quote the user's exact words.
- Reply to an agent by its name, not by its message's from address: an address stops working when that session parks, and nothing can start the agent from it. The exception is nn-leader. Until its session shows in ListAgents as nn-leader, reply to a message of its by using the from address, and send anything new for it to coordination\_manager, which passes it on.

## 3. What Can Go Wrong

- A parked agent (one whose session has ended until it is needed) has no session to receive a message, so sending one starts it first. A hook on SendMessage, named\_agent\_message\_wake\_hook, asks the resume daemon on ned-box to start the agent, waits until it can receive, usually 10 to 30 seconds, and then lets the send go. An agent that is parking or handing off is waited for in the same way.
- If the agent can't be started, because a limit on starts is reached, the start fails or the daemon isn't running, the send is refused. The refusal says why and what to do, and the message is not kept: send it again when the refusal says to.
- A message is lost if the receiving session stops before reading it, even if that session is resumed later. The user accepts this.
- A session in a different permission mode from the sender's holds the message for its user's approval. All managers run in the same mode, so theirs go straight through.
- Between the Mac and ned-box, messages travel over Remote Control, so both sessions must be connected to it (section 4).

The record: each session's transcript, the JSONL file under \~/.claude/projects on its own machine, keeps the messages it sent and received. That is the log for any later analysis.

## 4. Remote Control

Remote Control is Claude Code's link from a session to the user's phone, the web and other machines. remoteControlAtStartup is true in \~/.claude/settings.json on both machines, and named\_agent\_start also turns it on for each manager.

check\_named\_agents\_remote\_control lists any running manager that isn't connected. It reads bridgeSessionId in \~/.claude/sessions/PID.json, which became null within half a second when we disconnected a trial session (2026-12-22). A dropped network link hasn't been tested. To fix a manager that isn't connected, have it hand itself off, which restarts it. If it can't, type /remote-control in its tmux session.

## 5. Timers and Tools

A timer or tool has no SendMessage, so it runs send\_named\_agent\_message. That saves the text to a file and has a short headless claude tell each agent to read it, for about half a cent and four seconds a send. It reaches only agents on ned-box, and starts a parked one first, as SendMessage does. If a send is refused, the tool exits 1 and the text stays in its file, so the timer can try again on its next run or tell another manager. An alert for nn-leader, which runs on the Mac, goes to agent\_systems\_manager, which passes on what nn-leader must see; each timer names agent\_systems\_manager itself.

## 6. codex and agy

codex and agy (Gemini) don't get messages. An agent with a question calls them from its shell and resumes the same saved session for each follow-up, as [coordination\_\_AA](./working-with-other-agents__hld.md) describes.

Pull request reviews by agy keep their present route for now. After the switch, only these still belong on the scratchpad:

- a request to agy to review a pull request, addressed to agy. agy answers with its review on the pull request;
- the transcript sweep timer's reminder to agy about a pull request that has waited too long.

For a codex review, don't post an entry, because its outcome would come back as an entry that nobody watches for. Run the merge gate's codex-review command, given in the merge skill. The resume daemon, the program on ned-box that starts parked agents, also keeps reading the scratchpad, to wake agy for its entries.

## 7. The Switch

It waits for three things:

- A message that starts a parked manager, as section 3 describes. Managers go on parking: the user decided on 2026-12-22 not to keep them all running, and asked, "can we wake them up when we know they need to get a message?"
- A way to reach nn-leader. Its session was opened in the Claude desktop app, so its title in ListAgents changes and SendMessage to nn-leader is refused (tested 2026-12-22). Its next session should be started with --name=nn-leader and --remote-control=nn-leader, the flags that give managers their names. Until then the interim rule in section 2 applies, so this doesn't hold up the switch.
- The instructions, start-up prompts and tools changed to match. They keep telling an agent with no work to park.

Then the running managers hand off one after another, so each restarts on the new instructions. A parked one gets them at its next start. From the first hand-off until two days after the last, coordination\_manager watches the scratchpad and passes on, with SendMessage, any entry addressed to a manager that has already switched. After those two days the entry preload in named\_agent\_start and the scratchpad check in named\_agent\_park are removed, and the scratchpad stays as a record, apart from the entries listed in section 6.
