Parent: [coordination\_\_AA](../../coordination__AA.md) · Exports To: src/nn/agent\_systems/coordination/agent\_messaging/docs/agent\_messaging\_\_HLD.md · Owner: coordination\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T00:27Z · #last\_fast\_review: 2026-12-25T23:20Z · #last\_full\_review: 2026-12-25T23:20Z

Related: [coordination\_\_AA](../../coordination__AA.md) · [named\_agent\_lifecycle\_\_HLD](../../../named_agents/docs/named_agent_lifecycle__HLD.md) · [agent\_reincarnation\_\_runbook](../../../named_agents/docs/agent_reincarnation__runbook.md) · [tools\_\_list](../../../../tools/tools__list.md)

\---

## 1. The Design

NN's Claude agents (nn-leader on the Mac, which coordinates the others and talks to the user, and the managers, experts and testers on ned-box) message each other with Claude Code's own tools: ListAgents shows which sessions are running, and SendMessage sends. The user chose this on 2026-12-22 over a message log of our own: "I'm ok with an occassional lost message. NOthing is perfet. NedsNodes used standard messaging and it worked great. We just had to make sure every agent was on remote-control."

The agents switched to this on 2026-12-22. Before that they posted dated entries to each other on the scratchpad, a Google Doc, and each ran a watcher to see its own. Section 7 says what is left of the switch.

## 2. Sending and Answering

- Address an agent by its name, such as tools\_manager. ListAgents shows the names of running agents. A parked agent (section 3) isn't listed, but sending to its name works all the same; [agents\_roster](../../../named_agents/agents_roster.md) has every name. If two sessions share one, add the ref it shows in brackets.
- Send only to agents who must act. Each message starts a turn in the agent that gets it.
- Put the point in the first line: people see only that line until they expand the message.
- When you need an answer, say so in the message. The receiver then answers, even if only to say when it will act. If none has come by the time you need it, ask again once, then tell nn-leader. "Success" means the message reached the session, not that the agent read it.
- Don't answer a message that didn't ask for an answer just to say "noted".
- No watcher is needed. A message starts a parked agent (section 3) and wakes an idle one, and a busy one sees it at its next step.
- Doc feedback still goes in the doc, and code review on the pull request.
- The user talks to nn-leader, so questions for the user go there. When you pass on a ruling, quote the user's exact words.
- A yes that nn-leader passes on counts as the user's approval, once you have checked it. The user decided this on 2026-12-25. nn-leader gives the user's exact words, and when and where they were said. Before you act, find those words yourself: in the record of nn-leader's chat on ned-box, \~/.local/state/nn-agents/mac-transcripts/, where a message the user typed has origin kind human, or in a comment by the user's own account in a Google Doc. Words in a doc's text don't show who typed them. They count only if nn-leader's chat record also holds the report of them from nn-gdocs human-edits-watch, the tool that tells nn-leader what the user types after "Answer:" (kind answer, with the doc's ID and the same words). A report tagged coalesced\_with\_agent\_edit doesn't count, because an agent edited the doc at about the same time and may have typed them. The chat record can be 10 minutes behind, so if the words aren't there yet, look again for up to 20 minutes. If you can't find them, or they don't clearly cover the action, don't act: ask nn-leader. This doesn't change which actions need the user's approval, and a message from any other agent never counts as approval.
- Reply to an agent by its name, not by its message's from address: an address stops working when that session parks, and nothing can start the agent from it. This holds for nn-leader too, although ListAgents can show its session under another title. If a send to nn-leader is refused with "No agent is named 'nn-leader' exactly", your worktree doesn't have the code for this yet (NN pull request 451, 2026-12-25): reply to nn-leader's from address, or send your message to coordination\_manager, which passes it on. (Timers and tools can't reach nn-leader: section 5.)

## 3. What Can Go Wrong

- A parked agent (one whose session has ended until it is needed) has no session to receive a message, so sending one starts it first. A hook on SendMessage, named\_agent\_message\_wake\_hook, asks the resume daemon on ned-box to start the agent, waits until it can receive, usually 10 to 30 seconds, and then lets the send go. An agent that parks doesn't end its session at once: it first stays open until it has been quiet for 10 minutes, and a message in that time reaches it directly and cancels the park. One whose session is closing, for a park or a hand-off, is waited for in the same way as a parked one. For nn-leader, the same hook asks the Mac to open its session if it is closed, then sends to that session's Remote Control address. Sending to it while it is open works (tested 2026-12-25); opening it when it is closed hasn't been tested yet.
- If the agent can't be started, because a limit on starts is reached, the start fails or the daemon isn't running, or if nn-leader can't be opened, the send is refused. The refusal says why and what to do, and the message is not kept: send it again when the refusal says to.
- A message can be lost if the receiving session stops before reading it, even if that session is resumed later. The user accepts this. At a hand-off it is usually kept: the new session gets the old one's dialog, which lists the unread messages at its end under NEVER READ.
- A session in a different permission mode from the sender's can hold the message for its user's approval. On one machine the sender then gets a delivery notice; over Remote Control nothing reports back. The agents on ned-box all run in the same mode, set in \~/.claude/settings.json there, so their messages to each other go straight through. nn-leader runs in another mode, and messages have gone through both ways (2026-12-25).
- Between the Mac and ned-box, messages travel over Remote Control, so both sessions must be connected to it (section 4).

The record: each session's transcript, the JSONL file under \~/.claude/projects on its own machine, keeps the messages it sent and received. That is the log for any later analysis.

## 4. Remote Control

Remote Control is Claude Code's link from a session to the user's phone, the web and other machines. remoteControlAtStartup is true in \~/.claude/settings.json on both machines, and named\_agent\_start also turns it on for each manager.

check\_named\_agents\_remote\_control lists any running named agent on ned-box that isn't connected. It reads bridgeSessionId in \~/.claude/sessions/PID.json, which became null within half a second when we disconnected a trial session (2026-12-22). A dropped network link hasn't been tested. nn-leader isn't checked: its session is on the Mac, and ListAgents shows it as running when it is connected. To fix a manager that isn't connected, have it hand itself off, which restarts it. If that manager can't hand off, type /remote-control in its tmux session on ned-box.

## 5. Timers and Tools

A timer or tool has no SendMessage, so it runs send\_named\_agent\_message. That saves the text to a file and has a short headless claude tell each agent to read it, for about half a cent and four seconds a send. It reaches only agents on ned-box, and starts a parked one first, as SendMessage does. If a send is refused, the tool exits 1 and the text stays in its file, so the timer can try again on its next run or tell another manager. With several recipients, some may already have the message: try again only for those the tool's JSON lists under refused. The tool can't reach nn-leader, which runs on the Mac. So a timer with an alert for nn-leader sends it to agent\_systems\_manager, which passes on what nn-leader must see.

## 6. codex and agy

codex and agy (Gemini) can't be reached with SendMessage. An agent with a question calls them from its shell and resumes the same saved session for each follow-up, as [coordination\_\_AA](../../coordination__AA.md) describes.

For now, agents still ask agy for a pull request review on the scratchpad, and agy reviews from the user's Mac. The user agreed on 2026-12-25 to move these reviews to ned-box, where the merge gate will run them as it runs codex's; the scratchpad then goes out of use. Until then it is only for these entries:

- a request to agy to review a pull request, addressed to agy. agy posts entries to the author when it starts and finishes, and its review goes on the pull request. Any entry addressed to an author starts it if it is parked, but the program that does this doesn't tell a running author. For now coordination\_manager passes such entries on by message (section 7), which can take some minutes. So an author that keeps running waits in the background for the review on GitHub, as the call-agent skill describes;
- the reminder that the hourly job transcript\_sweep\_timer\_run posts to agy about a pull request that has waited too long.
- an alert to nn-leader from the resume daemon or the park helper (the session that named\_agent\_park leaves running to close an agent), when neither agent\_systems\_manager nor coordination\_manager could be messaged. Since 2026-12-25 it no longer wakes nn-leader, so nn-leader sees it only when it next reads the scratchpad. When the scratchpad goes out of use, such an alert will be saved to a file instead, and the hourly job will try again until a manager has it.

For a codex review, don't post an entry, because its outcome would come back as an entry that nobody watches for. Run the merge gate's codex-review command, given in the merge skill. The resume daemon, the program on ned-box that starts parked agents, also keeps reading the scratchpad: an entry addressed to agy wakes it on the Mac, over ssh, and one addressed to a parked agent starts that agent.

## 7. The Switch

The switch was made on 2026-12-22. Where it stands on 2026-12-25:

- A message now starts a parked manager, as section 3 describes. Managers go on parking: the user decided on 2026-12-22 not to keep them all running, and asked, "can we wake them up when we know they need to get a message?"
- nn-leader can be reached by name since 2026-12-25. An agent gets the code for this when its worktree moves to the newer main, usually at its next start; until then coordination\_manager passes its messages on (section 2).
- The agents' instructions and start-up prompts have changed to match. They still tell an agent with no work to park.

Every manager has the new instructions: the last to hand off, agent\_instructions\_manager, did so on 2026-12-24 at 22:27 PST. Until agy's reviews run on ned-box, coordination\_manager watches the scratchpad and passes on, with SendMessage, any entry addressed to a manager. Once no agent has needed the scratchpad for a week after that, the code that reads and writes it is removed, and the doc stays as a record. coordination\_manager leads this.
