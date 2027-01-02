Owner: agent_systems_manager

Parent: [named\_agent\_lifecycle\_\_HLD](./named_agent_lifecycle__HLD.md)

To use or change named\_agents\_reconnect\_and\_continue, read: [agent\_systems\_manager\_\_runbook](../../docs/agent_systems_manager__runbook.md)

To change how named\_agents\_reconnect\_and\_continue itself works (its rules, code or tests), also read: [named\_agent\_lifecycle\_\_HLD](./named_agent_lifecycle__HLD.md) · agent\_systems\_\_contract (Drive only) · [agent\_messaging\_\_HLD](../../coordination/agent_messaging/docs/agent_messaging__HLD.md)

---

# How sessions come back after a switch of the Claude account or a usage limit

For whoever changes named\_agents\_reconnect\_and\_continue. It is built. Where agent\_systems\_\_contract (Drive only), section 18, says more exactly what happens in a case, it holds.

## Its job

Two events stop many agents at once (a third, which stops one agent, is under "Closing a forgotten menu"), and Claude Code doesn't mend them by itself:

- **The `user` signs a machine in to another Claude account.** Every running session there loses Remote Control until somebody types /remote-control in it. Claude Code reconnects by itself only after a network failure, and has no setting for this (its docs, 2026-12-29).
- **The account's usage limit is reached.** The running turns end, and most agents do nothing more until a message comes. Claude Code says that it goes on after a reset if that is at most 24 hours away and nobody signs in to another account. In our transcripts of December 2026 it never did, but that proves little: at two resets on 2026-12-30, this program typed its own line within 2 to 3 minutes, so the program may simply have been faster than Claude Code.

named\_agents\_reconnect\_and\_continue, the program in this page, runs every minute, by a timer on ned-box and by a launchd job on the Mac, for named agents' sessions in tmux. It types into a session what it lacks: /remote-control if it isn't connected, /rename if it has another name, and a line to go on if the limit stopped it and is over. It types text only into an empty prompt. It doesn't resend messages that were refused meanwhile: the refusal tells the sender to send them again.

If nn-leader runs in the Claude desktop app, no program can type into it. After a switch, its chat can go on there as a copy with another name and without Remote Control. Then only the `user` can bring it back ([agent\_systems\_manager\_\_runbook](../../docs/agent_systems_manager__runbook.md), "nn-leader Hands Off in the Desktop App", has the two commands).

## Reconnecting

- **It looks at the state of each session, not for the switch.** Claude Code's session file shows whether a session is connected, and under which name. So it also helps when a connection was lost for another reason. To compare the account's ID with an earlier one would find only a switch.
- **It types into the tmux session,** because there is no other way to run /remote-control in a running session.
- **It types /remote-control and /rename into a busy session too.** On 2026-12-31, external\_projects\_manager was busy without a pause for two and a half hours after a switch, and nobody on the Mac could reach it. Typed by hand, both worked at once and didn't disturb the work.
- **The title can stay wrong.** After a reconnect, claude.ai can show an agent under another title, such as "Chat on docs-manager", until its next new session, and a send from the Mac by name fails. Three things don't cure it: /remote-control with a name, /rename, and closing and resuming the session (2026-12-29 and 30, Claude Code 2.1.358). So named\_agent\_message\_wake\_hook gives the sender the session's address to use, and the program asks an agent that is idle right after the reconnect, once, to park, because its next session has the right title. Starting it fresh at once would cost a start for nothing if it has no work. Who isn't asked, then or later: a coder, nn-leader, an agent that was busy, one to which the `user` wrote in the last hour, and a session that belongs to another account. So after a switch of the account, most sessions from before it aren't asked, and keep the wrong title until they next park by themselves. Coders keep their session and the wrong title, because they stay open for what they know.
- While an agent is disconnected, a message to it from the Mac is refused 180 seconds after it was sent.

## The account question

A session belongs to the account under which it started. After a switch, it stops at its next prompt with the question "This session belongs to another account". /remote-control and /rename aren't prompts, so they still work, but the line to go on brings the question up. The answer is the `user`'s: with "Continue", the conversation can be uploaded to the new account, whose organization's admins may be able to read it. So while the question stands, the program types nothing into that session. It alerts a manager, and leaves nn-leader the same text for its next prompt. Here it does compare accounts: to alert once for each switch, to alert a manager who can still read it, and to ask no session of another account to park. named\_agent\_start avoids the question for a closed session ([named\_agent\_start\_\_HLD](./named_agent_start__HLD.md)).

## Going on after a usage limit

- **How it sees a stopped session:** the last answer in the transcript is the error rate\_limit.
- **How it learns that the limit is over:** it asks a small model for one word, only while a stopped session waits. That costs nothing while the limit holds. To read the time of the reset out of the error text would break when the wording changes, and would miss a switch of the account or bought credits.
- **It types the line to go on,** although a message would do for most agents. A program's message reaches nn-leader only at its next prompt, and one way for all is simpler. The line ends with the words that tell our programs that the `user` didn't type it.
- A program's message arrives while the limit holds, because no model sends it. The turn that it starts stops at the limit, and the agent handles the message once it is told to go on.

## Closing a forgotten menu

While a menu such as /plugins is open in a session's terminal, Claude Code takes no message out of its queue, and nothing tells the senders (tried on 2027-01-01, Claude Code 2.1.358). On that day, nn-leader took up no message for about three hours, very likely for this reason, and for part of that time the \`user\` was away from the Mac. So the program presses Esc once a menu has held up a message for 10 minutes. The \`user\` loses at most the place in a menu that they left open. It knows a menu by what Claude Code writes in the session's file and by the words at the bottom of the screen, such as "esc to close". It presses nothing at a permission prompt or another question, because Esc would answer it for the \`user\`. To alert somebody instead would not help: nobody but the program can type on the Mac while the \`user\` is away.

## Ways not taken

- A folder of Claude Code's own for each account (2026-12-30): agents would still have to start fresh in the other folder.
- A script that signs the `user` in to another account (2026-12-30): Anthropic might object.

## Open

Does Claude Code go on by itself after a limit by now? A trial on ned-box waits for the next limit to see, with a session of its own that isn't a named agent's, so this program never types into it. If it does, the half of the program that makes agents go on is deleted, except for the cases in which Claude Code says that it doesn't go on by itself: a reset more than 24 hours away, and another account.
