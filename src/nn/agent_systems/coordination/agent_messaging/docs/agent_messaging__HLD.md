Parent: [coordination\_\_AA](../../coordination__AA.md) · Exports To: src/nn/agent\_systems/coordination/agent\_messaging/docs/agent\_messaging\_\_HLD.md · Owner: coordination\_manager · Status: `#raw` · `#edit` · `#last_edit`: 2026-12-27T10:02Z · #last\_fast\_review: 2026-12-27T08:49Z · #last\_full\_review: 2026-12-26T23:41Z

Related: [coordination\_\_AA](../../coordination__AA.md) · [named\_agent\_lifecycle\_\_HLD](../../../named_agents/docs/named_agent_lifecycle__HLD.md) · [agent\_reincarnation\_\_runbook](../../../named_agents/docs/agent_reincarnation__runbook.md) · [tools\_\_list](../../../../tools/tools__list.md)

\---

# How NN's agents message each other: the design

## 1. The Design

NN's Claude agents (nn-leader on the Mac, which coordinates the others and talks to the user, and the managers, experts and testers on ned-box) message each other with Claude Code's own tools: ListAgents shows which sessions are running, and SendMessage sends. NN has no message log of its own, and an occasional lost message is fine. Every agent must be connected to Remote Control (section 4).

Agents used to post messages on a shared Google Doc, the scratchpad. Section 7 says what is left of it.

## 2. Sending and Answering

- Address an agent by its name, such as tools\_manager. ListAgents shows the names of running agents. A parked agent (section 3) isn't listed, but sending to its name works all the same; [agents\_roster](../../../named_agents/agents_roster.md) has every name. If two sessions share a name, add the ref that ListAgents shows in brackets after it.
- Send only to agents who must act. Each message starts a turn in the agent that gets it.
- Put the point in the first line: people see only that line until they expand the message.
- When you need an answer, say so in the message. The receiver then answers, even if only to say when it will act. If none has come by the time you need it, ask again once, then tell nn-leader. "Success" means the message reached the session, not that the agent read it.
- Don't answer a message that didn't ask for an answer just to say "noted".
- No watcher is needed. A message starts a parked agent (section 3) and wakes an idle one, and a busy one sees it at its next step.
- Doc feedback still goes in the doc, and code review on the pull request.
- The user talks to nn-leader, so questions for the user go there. When you pass on what the user decided, quote their exact words.
- The user's yes can reach you through any agent, but the message itself proves nothing: only the user's own words count. Whoever passes a yes on quotes those words exactly and says where and when the user said them. Before you act on it, check the quote. If the user said it in a chat, write the words to a file, so that the shell can't change them or run a command in them, and run uv run --project \~/NN python -m nn.pinfo.docs\_system.citation\_check AGENT --only\_user --since DATE --quote - \< FILE. AGENT is the agent whose chat it was, usually nn-leader, or that session's ID. DATE is the Pacific day on which the user said it, such as 2026-12-26. Exit 0 means the words were found, and the output lists the first ten places under spots and the number of further ones under more\_spots. Exit 1 means they weren't: nn-leader's chat record is usually about a minute behind, so look again for up to 5 minutes. Exit 2 means the check failed: do what its reasons say. A spot marked pasted doesn't count: the user pasted those words from somewhere else. If the user said it in a Google Doc's comment, give the doc's link in place of AGENT, leave out --only\_user and --since, and check that the spot has a comment\_id and that its author is the user's own account. Words in a doc's text don't show who typed them, and citation\_check can't tell you. They count only if nn-leader's chat record on ned-box, in \~/.local/state/nn-agents/mac-transcripts/, also holds the report of them from nn-gdocs human-edits-watch, the tool that tells nn-leader what the user types after "Answer:" (kind answer, with the doc's ID and the same words). A report tagged coalesced\_with\_agent\_edit doesn't count, because an agent edited the doc at about the same time and may have typed them. The 5 minutes hold for this report too. If you can't find the words, or they don't clearly cover the action, you have no approval: ask the agent that passed the yes on for a better quote, and if it has none, ask nn-leader. This doesn't change which actions need the user's approval.
- Reply to an agent by its name, not by its message's from address: an address stops working when that session parks, and nothing can start the agent from it. This holds for nn-leader too, although ListAgents can show its session under another title. (Timers and tools can't reach nn-leader: section 5.)

## 3. What Can Go Wrong

- A parked agent (one whose session has ended until it is needed) has no session to receive a message, so sending one starts it first. A hook on SendMessage, named\_agent\_message\_wake\_hook, asks the resume daemon on ned-box to start the agent, waits until it can receive, usually 10 to 30 seconds, and then lets the send go. An agent that parks doesn't end its session at once: it first stays open until it has been quiet for 10 minutes (an hour if the user has just been writing to it), and a message in that time reaches it directly. One whose session is closing, for a park or a hand-off, is waited for in the same way as a parked one. For nn-leader, the same hook asks the Mac to open its session if it is closed, then sends to that session's Remote Control address. Sending to it while it is open works (checked 2026-12-25). Opening it when it is closed hasn't been tested yet. SendMessage always says that delivery to nn-leader isn't confirmed, so the hook tells the sender that this is normal and not to send the message again.
- If the agent can't be started, because the start fails or the daemon isn't running, or if nn-leader can't be opened, the send is refused. The refusal says why and what to do, and the message is not kept: send it again when the refusal says to.
- A message can be lost if the receiving session stops before reading it, even if that session is resumed later. The user accepts this. At a hand-off it is usually kept: the new session gets the old one's dialog, which lists the unread messages at its end under NEVER READ.
- A session in a different permission mode from the sender's can hold the message for its user's approval. If both sessions are on the same machine, the sender then gets a delivery notice; over Remote Control nothing reports back. The agents on ned-box all run in the same mode, set in \~/.claude/settings.json there, so their messages to each other go straight through. nn-leader runs in another mode, and messages have gone through both ways (checked 2026-12-25).
- Between the Mac and ned-box, messages travel over Remote Control, so both sessions must be connected to it (section 4).

The record: each session's transcript, the JSONL file under \~/.claude/projects on its own machine, keeps the messages it sent and received. That is the log for any later analysis.

## 4. Remote Control

Remote Control is Claude Code's link from a session to the user's phone, the web and other machines. remoteControlAtStartup is true in \~/.claude/settings.json on both machines, and named\_agent\_start also turns it on for each named agent.

check\_named\_agents\_remote\_control lists any running named agent on ned-box that isn't connected. It reads bridgeSessionId in \~/.claude/sessions/PID.json, which becomes null within half a second when a session is disconnected (checked 2026-12-22). A dropped network link hasn't been tested. nn-leader isn't checked: its session is on the Mac, and ListAgents shows it as running when it is connected. To fix an agent that isn't connected, have it hand itself off, which restarts it. If it can't hand off, type /remote-control in its tmux session on ned-box. If nn-leader is off Remote Control and its chat waits for an approval on the Mac, no agent can reconnect it: the user opens a new chat in its folder, which takes over.

## 5. Timers and Tools

A timer or tool has no SendMessage, so it runs send\_named\_agent\_message. That saves the text to a file and has a short headless claude tell each agent to read it, for about half a cent and four seconds a send. Run it on ned-box: a headless claude on the Mac can start an agent but not message it. It reaches only agents on ned-box, and starts a parked one first, as SendMessage does. If a send is refused, the tool exits 1 and the text stays in its file, so the timer can try again on its next run or tell another manager. With several recipients, some may already have the message: try again only for those the tool's JSON lists under refused. The tool can't reach nn-leader, which runs on the Mac. So a timer with an alert for nn-leader sends it to agent\_systems\_manager, which passes on what nn-leader must see.

To wake an agent on ned-box once at a set time, even a parked one, set a one-time timer on ned-box that sends it a message: \`systemd-run --user --unit=nn-AGENT-reminder-DATE --expand-environment=no --on-calendar='YYYY-MM-DD HH:MM' "$HOME/.local/bin/uv" run --project "$HOME/NN" python -m nn.agent\_systems.named\_agents.send\_named\_agent\_message --from NAME --to AGENT 'TEXT'\`. AGENT is the agent to wake, and NAME is the agent that sets the timer. The name after --unit= must be new, so add a word to it if AGENT already has a reminder for that date. The time is in ned-box's own time zone. The timer runs once. If the send is refused, it doesn't try again and tells nobody, and a restart of ned-box deletes a timer that hasn't run yet. So keep the job in agent\_tasks\_\_list (Drive only) too.

## 6. codex and agy

codex and agy (Gemini) can't be reached with SendMessage. An agent with a question calls them from its shell and resumes the same saved session for each follow-up, as [coordination\_\_AA](../../coordination__AA.md) describes.

Both review every pull request, at the same time as Claude: the author starts all three reviews on ned-box with the merge gate's commands ([code\_review\_\_runbook](../../../../design_to_main/code_review/docs/code_review__runbook.md), step 2). Each command posts its review on the pull request, and its exit code tells the author the result. The hourly job transcript\_sweep\_timer\_run messages the author of a pull request that has waited 30 minutes or more for a review.

- Nothing wakes the agy session on the user's Mac: only the user starts work there. To message a named agent on ned-box, codex or agy runs send\_named\_agent\_message there (section 5). The agent can't reply to them with SendMessage, so a message that needs an answer names a file for it, as the call-agent skill describes. A message for nn-leader goes to coordination\_manager, which passes it on.

## 7. The Scratchpad

Don't post on the scratchpad: no agent or program watches it, so nobody would see the entry. The doc stays as a record.
