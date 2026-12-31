Owner: coordination_manager

Parent: [coordination\_\_AA](../../coordination__AA.md)

Read to use: [coordination\_\_AA](../../coordination__AA.md)

Read to change: agent\_systems\_\_contract (Drive only) · [named\_agent\_lifecycle\_\_HLD](../../../named_agents/docs/named_agent_lifecycle__HLD.md)

\---

# How NN's agents message each other, and why: the design

For whoever changes how messages travel or how a message starts an agent, or reviews or tests that code.

## 1. The Job

- The job: a message from one of NN's Claude agents reaches the agent that it is for, even if that agent is parked (it has no work, and its session has ended or soon will) or runs on the other machine. nn-leader, which coordinates the others and talks to the user, runs on the Mac. The managers, experts and testers run on ned-box. An occasional lost message is fine: the user accepts this.
- What makes it happen: Claude Code's own tools. ListAgents shows which sessions are running, and SendMessage sends. A hook on SendMessage first starts a parked agent. Nobody has to watch for messages: one that arrives wakes an idle agent, and a busy agent sees it at its next step.
- What an agent still has to remember, because no code checks it: to say when it needs an answer, to ask again if none comes, and to check a yes of the user that another agent passes on (section 7).
- Who reads what: whoever sends reads the call-agent skill, and the refusal when a send is refused. Whoever writes a timer or tool that sends messages, or wants to be woken at a set time, reads [coordination\_\_AA](../../coordination__AA.md).

## 2. Parts

The code is in src/nn/agent\_systems/named\_agents/, except where a point names another place.

- named\_agent\_message\_wake\_hook runs before each SendMessage, on both machines. It makes sure that the receiver can receive, or refuses the send. A send to anything else than a named agent, such as a subagent or a session's address, goes ahead unchanged.
- named\_agent\_wake\_daemon, on ned-box, starts a parked agent when the hook asks. [named\_agent\_lifecycle\_\_HLD](../../../named_agents/docs/named_agent_lifecycle__HLD.md) describes it, and how an agent parks.
- open\_nn\_leader\_on\_mac, in src/nn/identity\_and\_security/mac\_requests/, asks the Mac to open nn-leader's session if it is closed, and returns that session's Remote Control address.
- send\_named\_agent\_message sends for timers, tools, codex and agy, which have no SendMessage (section 5).
- check\_named\_agents\_remote\_control lists the running agents on ned-box that aren't connected to Remote Control (section 4).

## 3. How a Message Starts a Parked Agent

- On ned-box, the hook writes a request file for the wake daemon, and waits until the agent can receive: usually 10 to 30 seconds, and 3 minutes at most. It can receive once a session with its name accepts connections on its messaging socket and no tmux session NAME-park exists, which would mean that its session is being closed. Then it lets the send go, to the session's socket and not to its name, because Claude Code shows a newly started session in two rows and refuses its name as ambiguous. If the sender gave a ref after the name (the code in brackets that ListAgents shows for one session), the hook ignores it, since it is out of date once the agent has restarted. The hook changes the address only for a sender in bypassPermissions mode, because auto mode can deny a call that a hook changed. For a sender in another mode, a send to an agent on ned-box still goes to the name, and a send to nn-leader is refused, with the address to send to instead.
- An agent that has parked keeps its session open for a while, as [named\_agent\_lifecycle\_\_HLD](../../../named_agents/docs/named_agent_lifecycle__HLD.md) says, and a message in that time reaches it directly. Once the session is closing, for a park or a hand-off, a message sent to it would be lost. So the hook waits for that agent as it does for a parked one.
- To nn-leader, the hook runs open\_nn\_leader\_on\_mac and sends to the address that it returns, because the desktop app can show nn-leader's session under another title. SendMessage always says that a delivery to another machine isn't confirmed. Some senders took that for a failure and sent their message again, so the hook tells them that it is normal and not to send it again.
- From the Mac, the hook runs its own file on ned-box over ssh, and also waits until the agent's session has joined Remote Control. The send then goes to the name, unchanged, because nn-leader doesn't run in bypassPermissions mode. The hook also tells the sender the session's address, in case SendMessage refuses the name because an ended session still has it. If ssh fails or takes too long, the send goes ahead, and SendMessage itself says whether the agent can be reached.
- If the agent can't be started, because the start fails, takes too long or the daemon isn't running, or if nn-leader can't be opened, the hook refuses the send. The message isn't kept: the sender sends it again when the refusal says to.
- The hook must decide within 200 seconds, because Claude Code lets a send go when its hook times out. That limit stands in the repo's .claude/settings.json and, for send\_named\_agent\_message, whose claude runs outside the repo and so doesn't load that file, as HOOK\_TIMEOUT\_S in the hook's file. The waits are constants in the hook's file, and each must stay below the limit: 180 seconds until an agent on ned-box can receive (from the Mac, this includes joining Remote Control), 190 for the ssh call, which contains that wait and so must be longer, and 150 to open nn-leader. If a longer wait doesn't fit, raise the limit in both places.

## 4. Remote Control

Remote Control is Claude Code's link from a session to other machines, the web and the user's phone. Messages between the Mac and ned-box travel over it, so every agent must be connected. remoteControlAtStartup is true in \~/.claude/settings.json on both machines, and named\_agent\_start also turns it on for each named agent.

- check\_named\_agents\_remote\_control reads bridgeSessionId in \~/.claude/sessions/PID.json, which becomes null within half a second when a session is disconnected (checked 2026-12-22). Claude Code doesn't document that field, so an update may change it. The check's output says how to connect the agent again by hand, which is needed only when the program in the next item fails.
- When the `user` signs a machine in to another Claude account, every running session there loses Remote Control, and Claude Code doesn't connect it again by itself. named\_agents\_reconnect\_and\_continue does, by typing /remote-control in the session's tmux window. It runs every minute ([named\_agent\_lifecycle\_\_HLD](../../../named_agents/docs/named_agent_lifecycle__HLD.md), section 5). After such a reconnect, the Mac can show the agent under another title until its next start, and a send from there by name then fails. The sender then uses the bridge: address that named\_agent\_message\_wake\_hook gives in its note.
- The check leaves out nn-leader, whose session is on the Mac. ListAgents shows it as running when it is connected. If it is off Remote Control and its chat waits for an approval on the Mac, neither an agent nor the program can connect it again: the user opens a new chat in its folder, which takes over.
- Both machines must be signed in to the same Claude account, because Remote Control finds only sessions of its own account. If they aren't, a message to nn-leader fails with HTTP 404, "Session ... not found", although open\_nn\_leader\_on\_mac answers already\_open (seen 2026-12-27). To check, compare organizationUuid under oauthAccount in \~/.claude.json on ned-box with ownerOrganizationUuid in the last bridge-session line of nn-leader's transcript, on the Mac. Only the user can sign a machine in.

## 5. Timers, Tools, codex and agy

- send\_named\_agent\_message saves the text to a file and has a short headless claude tell each agent to read it. So the model never copies the text and can't garble it. A send takes about four seconds and costs about half a cent. The hook runs in that claude too, so a parked agent is started first.
- It reaches only agents on ned-box, and must run there: a headless claude on the Mac can start an agent but not message it. So no program messages nn-leader directly today (section 8), except with --can\_wait (section 9). A timer's or tool's alert for nn-leader that can't wait goes to agent\_systems\_manager, and what codex or agy want to tell nn-leader goes to coordination\_manager. They pass it on.
- If a send is refused, the tool exits 1 and doesn't try again. The text stays in its file, so that the caller can. The tool's JSON lists under refused who didn't get it. Exit 2 means that it can't tell for at least one agent, listed under unknown, even if others were refused, so sending again may repeat the message.
- Nothing wakes codex or agy. An agent with a question runs them from its shell and resumes the same saved session for each follow-up. Only the user starts work in the agy session on the Mac. No agent can reply to codex or agy with SendMessage. When one of them needs an answer, its message names a file, in which the agent writes its answer.

## 6. What Can Go Wrong

- A message can be lost if the receiving session stops before reading it, even if that session is resumed later. At a hand-off it is usually kept: the new session gets the old one's dialog, which lists the unread messages at its end under NEVER READ.
- SendMessage reports success when the message has reached the session, not when the agent has read it.
- A session in another permission mode than the sender's can hold the message for its user's approval. If both sessions are on the same machine, the sender then gets a delivery notice; over Remote Control nothing reports back. The agents on ned-box all run in bypassPermissions mode, set in \~/.claude/settings.json there, so their messages to each other go straight through. nn-leader doesn't run in that mode, and messages have gone through both ways (checked 2026-12-25). The headless claude of send\_named\_agent\_message gets its mode from the same file. Whoever changes the mode of some agents must test this again: to an agent that is running, to one that has just started, and to and from nn-leader.
- The from address of a message stops working when that session parks, and nothing can start the agent from it. So agents send their answer to the sender's name.

## 7. Decisions

- No message log of our own: for any later analysis, each session's transcript, the JSONL file under \~/.claude/projects on its own machine, keeps the messages that it sent and received.
- No shared doc for messages, because every agent would have to watch it. A message goes only to the agent that must act, or, if it can wait (section 9), to an agent that needs to know.
- No Slack: it mostly helps people to read along, which the `user` doesn't want, and Anthropic's own app for Slack can't reach agents on our machines. No Fakechat, a plugin of Claude Code: it is a tool for developers, works only for Claude, and keeps no history (looked at on 2026-12-22).
- No queue that holds messages back for a daily batch. send\_named\_agent\_message sends at once, or with --can\_wait at the receiver's next prompt. If an agent should get one message a day instead of many, the job that finds the items runs once a day and puts them in one message. [maintenance\_manager\_\_runbook](../../../../operations/maintenance/docs/maintenance_manager__runbook.md), sections 9 to 11, lists the scheduled jobs and their times.
- Messages don't replace feedback in a doc or a code review on the pull request, which stay with the text that they are about.
- A message is no proof of what the user said: any agent can write one. Only the user's own words count, so the agent that passes them on quotes them, and the receiver looks them up with citation\_check. Its --help says how, and which words count. This doesn't change which actions need the user's approval.

## 8. Not Built or Not Tested

- Opening a closed nn-leader for a message is built, but hasn't been tested yet.
- Giving a sender on the Mac the session's address when its name is refused was only simulated.
- Whether send\_named\_agent\_message could reach nn-leader, now that the hook can open it, isn't recorded. Until somebody tests that, the detour through a manager stays (section 5).
- What a dropped network link does to bridgeSessionId hasn't been tested.
- No one-time systemd timer set with the command on [coordination\_\_AA](../../coordination__AA.md) has been seen to start a parked agent yet. For a wait that has a row in agent\_tasks\_\_list (Drive only), due\_agent\_messages\_send does that instead (agent\_waits\_\_HLD (Drive only)).

## 9. Messages That Can Wait

agent\_systems\_\_contract (Drive only), section 17, has every promise.

- The job: a message that nobody is held up by shouldn't start a turn of its own, or start a parked agent. In three days in December 2026, about half of the messages that did so could have waited. Turns and starts that a delay would avoid cost up to about $145 a day at list prices.
- Sending: the sender runs send\_named\_agent\_message with --can\_wait. That only saves the text on ned-box, in a folder for the receiver.
- Delivery: named\_agent\_context\_handoff\_hook, which runs at every prompt, adds the waiting messages to the prompt, oldest first. The first prompt of a session counts too, so a parked agent gets them when something else starts it. A message that reaches an agent in the middle of its turn isn't a prompt, so the waiting ones then stay for the next turn.
- nn-leader: its hook on the Mac fetches them from ned-box over ssh, so ned-box gets no new access to the Mac. A call of this kind takes about 0.3 seconds. So these messages reach nn-leader even while it is off Remote Control, and the hook's refusal then gives the sender this command. Messages that nn-leader sends go out at once: --can\_wait works only on ned-box. If ned-box doesn't answer in time, the prompt goes on without them. Only its newest session fetches them: in the desktop app, an old chat stays open after a hand-off, and the app still prompts it.
- After a day: due\_agent\_messages\_send, which runs every five minutes, sends an agent on ned-box what has waited for 24 hours, as one ordinary message. It takes the texts out of waiting before it sends, because the send itself causes a prompt, at which the hook would add them again. nn-leader has no such limit, because no program can send it an ordinary message (section 5), but it gets prompts all day.
- When claude fails: a message from a program needs a short headless claude to send it. At Claude's usage limit, that claude ends with an error before it sends anything, and about 35 messages were lost so in two days. So send\_named\_agent\_message then keeps the text here, except for nn-leader, and due\_agent\_messages\_send sends it, unless the agent's next prompt collects it first. Each agent gets at most one message in a run, and none for an hour after one to it failed. To the sender it counts as sent, so that it doesn't try again itself. For the waiting texts, due\_agent\_messages\_send itself uses --never\_keep, because it puts them back by itself.
- Why an option of a command, and not a mark in SendMessage: a hook can hold a SendMessage only by refusing it, and senders have taken such notices for failures and sent again.
- Why all that the hook adds has at most 9,000 characters: once it is longer than 10,000, Claude Code cuts it to a preview of about 2,000 (tested with 2.1.358: 9,000 arrived whole, 11,000 didn't). The hook's reminders come whole, and the waiting messages get the rest. A message that doesn't fit is named with the path of its file; for nn-leader, the hook saves that file on the Mac first.
- Why the sender decides, and no program: "No answer needed" doesn't show it. Of 191 messages that couldn't wait, 13 said so too, for example because they released the next step.
- A lost message is acceptable here too: a message counts as delivered once the hook has handed it over, even if the session ends before the agent reads it. Its file stays.
