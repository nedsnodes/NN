Owner: agent_systems_manager

Parent: [agent\_systems\_\_AA](../agent_systems__AA.md)

Read to use: [agents\_roster](../named_agents/agents_roster.md) · [agent\_systems\_\_AA](../agent_systems__AA.md)

Read to change: [named\_agent\_lifecycle\_\_HLD](../named_agents/docs/named_agent_lifecycle__HLD.md)

---

How to create, retire and rescue a named agent, and how nn-leader hands off: the steps

When to read this: when the user has approved a new agent's row, when an agent's area goes away, when an agent hangs, crashed or doesn't answer, when an agent's tab on the user's Mac is closed or doesn't open, or, if you are nn-leader, when you hand off.

Who does it: nn-leader or agent\_systems\_manager. The user may do a rescue too. To add or change a kind of mini-agent, see [mini\_agent\_kind\_change\_\_runbook](../mini_agents/docs/mini_agent_kind_change__runbook.md). Any other agent tells agent\_systems\_manager, or coordination\_manager if it is about agent\_systems\_manager.

Done when: you have done the last step of the job, and any check that it names has worked.

Run the commands on ned-box, where new agents run, and those of a rescue on the agent's own machine, which is ned-box for almost all agents. AGENT-NAME stands for the agent's name, and GITHUB-ACCOUNT for its account, which is in [agents\_roster](../named_agents/agents_roster.md) (nn-claude for Claude agents).

## Start an Agent by Hand

uv run --project \~/NN python -m nn.agent\_systems.named\_agents.named\_agent\_start AGENT-NAME GITHUB-ACCOUNT

It uses the code in \~/NN, so bring that up to date first with git -C \~/NN pull --ff-only. It worked if it prints output\_state "started". Watch the agent with tmux attach -t "=AGENT-NAME" (leave with Ctrl-b d), or open AGENT-NAME in claude.ai Remote Control. After a crash it resumes the old session. --fresh starts a new one instead.

## Create an Agent

1. Roster: check that AGENT-NAME has a row in [agents\_roster](../named_agents/agents_roster.md). An agent is named for its subsystem, such as tools\_manager. If it has no row, send nn-leader the row that you propose, so that it can ask the `user` for approval of the new agent with it. Once the `user` has approved, add the row and go on with step 2. Until then, create nothing.
2. Instructions: write them in a Markdown file, at most one page, because they are loaded on every call: the agent's role and what it owns, how it coordinates, and pointers to where the rules live, never copies. Its first line is Parent: [agents\_roster](../named_agents/agents_roster.md), typed as a Markdown link, with a blank line below it. What it needs through the whole session goes under the heading "Durable", and what it needs only once under "At the Start", such as start-up steps that only this agent needs, or, for an expert (an agent that answers questions about one subsystem), to read its body of docs or code before anything else. Leave out the texts that all agents and all agents of its kind share, and the common start-up steps: the start adds them.
3. Create (for a coder, test\_manager or test\_coder, read this whole step first): run uv run --project \~/NN python -m nn.agent\_systems.named\_agents.named\_agent\_create AGENT-NAME GITHUB-ACCOUNT --instructions-md FILE. Add --dry-run to see its plan first. If it stops partway, fix what it reports and run it again: it skips what is already done. For a coder, test\_manager or test\_coder, add --no-start to that command. Then, before the agent's first start, its new worktree needs a .claude/settings.local.json that keeps a coder from reading tests, and a test\_manager or test\_coder from reading code. Write it with uv run --project \~/NN python \~/.local/state/nn-agents/test\_systems\_manager\_work/test\_coders/read\_block\_write.py ROLE SUBSYSTEM\_FOLDER \> \~/NN-worktrees/AGENT-NAME/.claude/settings.local.json, where ROLE is coder, test\_manager or test\_coder, and SUBSYSTEM\_FOLDER is a path such as src/nn/pinfo/docs\_system. The file also covers folders that are added to the subsystem later. Check that python3 -m json.tool \~/NN-worktrees/AGENT-NAME/.claude/settings.local.json prints it. Then do step 4; the first message starts the agent.
4. Waking: add AGENT-NAME to "agents" in \~/.config/nn-agents/nn-agents.json on ned-box, in the form of the entries there. The wake daemon reads the changed file by itself. Also link its new instructions doc in [agent\_instruction\_masters\_\_list](../agent_instructions/agent_instruction_masters__list.md), or the daily check reports it as not linked.
5. Check: once tmux ls no longer lists the agent, about 10 minutes after it parks (up to 55 minutes for a manager or test\_manager while the trial long\_park\_wait runs), send it a message with SendMessage that asks for an answer. (An agent created with --no-start has no session yet, so send it at once.) It must start and answer within about two minutes. If it doesn't, read journalctl --user -u nn-named-agent-wake-daemon.

To change its instructions later: edit the Drive doc that named\_agent\_create made, AGENT-NAME\_\_instructions, then run named\_agent\_create again with --no-start and without --instructions-md, which exports the doc. A change under "Durable" reaches the agent at its next start, or after its next compaction. A change under "At the Start" reaches only its next new session, so if the running session needs it, send it a message.

## Retire an Agent

Do this only after the user agrees, and only when the agent's area goes away or merges into another.

1. If its session is running, send it a message that asks it to park, and wait until tmux ls lists neither AGENT-NAME nor a session named AGENT-NAME-park, AGENT-NAME-quiet-park or AGENT-NAME-automatic-park. In every case, also if it had parked before, run git -C \~/NN fetch --prune origin, and then finish, give to another agent, or close all unfinished work: uncommitted files (git -C \~/NN-worktrees/AGENT-NAME status --short); files in \~/NN-worktrees/AGENT-NAME/temp that are still needed, which git status doesn't show; unpushed commits (git -C \~/NN-worktrees/AGENT-NAME log --branches='AGENT-NAME/\*' HEAD --not --remotes --format='%S %h %s'; ignore a branch if its newest commit, git -C \~/NN rev-parse BRANCH, is the last commit of a merged pull request, which gh pr list -R nedsnodes/NN --head BRANCH --state merged --json headRefOid prints); branches on GitHub, with or without an open pull request (git -C \~/NN branch -r --list 'origin/AGENT-NAME/\*'); and its rows in agent\_tasks\_\_list (Drive only).
2. Tell the agents who work with it.
3. Take AGENT-NAME out of \~/.config/nn-agents/nn-agents.json, so that nothing wakes it. The wake daemon reads the changed file by itself. Check with tmux ls that it stays down. Never remove a worktree that a live session is using.
4. Run git -C \~/NN worktree remove \~/NN-worktrees/AGENT-NAME. If Git refuses because the worktree has changed files, go back to step 1. Then delete \~/.config/nn-agents/AGENT-NAME\_\_instructions.md and, if they exist, session\_record.json and session\_list.jsonl in \~/.local/state/nn-agents/AGENT-NAME/.
5. Take the link to its instructions doc out of [agent\_instruction\_masters\_\_list](../agent_instructions/agent_instruction_masters__list.md). Then move that doc, and its old handoff doc if there is one, to the Drive trash, where they can be restored for 30 days. Remove its row from [agents\_roster](../named_agents/agents_roster.md).

To rename an agent instead, use the rename-or-move-everywhere skill. Also add a line to \~/.local/state/NN\_logs/agent\_systems/named\_agents/agent\_renames.txt on ned-box: the date, such as 2026-12-30, the old name and the new name, with a space between them.

## Rescue an Agent

For nn-leader, don't use these steps, because a second one could start. It runs on the Mac, in the tmux session nn-leader or in the desktop app, and ned-box can't see its screen. Run uv run --project \~/NN python -m nn.identity\_and\_security.mac\_requests.open\_nn\_leader\_on\_mac on ned-box, which starts it only if it isn't open already. If bridge\_session\_id in its answer is empty, nn-leader isn't known to be on Remote Control, so messages may not reach it: [agent\_messaging\_\_HLD](../coordination/agent_messaging/docs/agent_messaging__HLD.md), section 4, says how the user can help.

If nn-leader is open and connected but doesn't answer, read the end of its transcript, which is copied to ned-box: the newest .jsonl file in the folder below \~/.local/state/nn-agents/mac-transcripts whose name ends in NN-worktrees-nn-leader. If its last turn has ended and since then there are only queue-operation lines with enqueue, and none with dequeue or remove, a menu such as /plugins is probably open in its terminal: it holds up every message until it is closed. named\_agents\_reconnect\_and\_continue presses Esc there by itself, once the menu has been open, and a message has waited, for 10 minutes. If that doesn't help, or the transcript shows something else, such as a turn that never ended, only the `user` can help: ask them, with an important item on user\_tasks\_\_list (Drive only), to look at nn-leader's window on the Mac and press Esc there if a menu is open or a turn hangs. Ask them at once if nn-leader runs in the desktop app, where no program can press a key: its transcript then lacks "entrypoint":"cli", which stands for a terminal.

For any other agent, run tmux ls on its machine, and take the first of these that fits. Below, TRANSCRIPT is the transcript file of a session, \~/.claude/projects/TRANSCRIPT-FOLDER/SESSION-ID.jsonl, where TRANSCRIPT-FOLDER is the full path of the agent's worktree, with - for every character that isn't a letter or digit.

- AGENT-NAME-park is listed: a park or hand-off is ending the session, so wait. It gives up after about 30 minutes and logs why.
- AGENT-NAME-quiet-park (the agent has parked, but its session is still open for messages) or AGENT-NAME-automatic-park (it may still be working) is listed beside AGENT-NAME: a helper, which closes the agent's session once it has been quiet for a while. Send the agent a message. If it doesn't answer and its screen (tmux capture-pane -p -t "=AGENT-NAME:") changes, it is working, so wait. If the screen doesn't change for some minutes either, end the helper first, with tmux kill-session -t "=AGENT-NAME-quiet-park" (or -automatic-park). If tmux ls then lists AGENT-NAME-park, wait; otherwise go on with the cases below.
- AGENT-NAME is listed, and its screen says "This session belongs to another account": the agent's machine was signed in to another Claude account after the session started. Choose nothing there, because accounts are the `user`'s choice, and don't resume the session: follow "Rescue an Agent After a Change of Account" below.
- AGENT-NAME is listed, but it hangs: it doesn't answer a message, and its screen doesn't change for some minutes. Run tmux kill-session -t "=AGENT-NAME", then start it by hand, which resumes the same conversation. If it hangs again, end it again and start it with --fresh. The new session doesn't know the old conversation, so send it a message that says what was left unfinished.
- AGENT-NAME isn't listed, and it was working or doesn't start when a message comes: start it by hand.

An alert says that a park or hand-off failed, or an agent doesn't answer after one: read the end of \~/.local/state/nn-agents/AGENT-NAME/park.log. Each attempt begins there with a line that has "helper for AGENT-NAME", so read from the last such line on. A hand-off that worked ends with "launcher exit 0", and a park that worked ends with "AGENT-NAME parked".

- The agent runs, and the last attempt ends with "launcher exit 0": the new session is running. Send it a message.
- The agent runs, and the last attempt has a FAILED line: the old session is still running, unless somebody has started the agent by hand since then. Do what the log says, then ask the agent to park or hand off again. End its session with tmux kill-session only if the log says that ending it failed, because named\_agent\_park leaves a session open on purpose if it is still busy after 30 minutes or the agent cancelled the park.
- It doesn't run, and the last attempt is a park that worked: that is as it should be. If it doesn't start when a message comes, start it by hand.
- It doesn't run, after a hand-off: fix what the log says, then start it by hand with --previous\_transcript TRANSCRIPT added, where TRANSCRIPT is the old session's transcript, so that the new session gets the old note and dialog. The alert gives the whole command (\~/.local/state/nn-agents/named-agent-alerts.log). Without an alert, take as SESSION-ID the session\_id of the last line in \~/.local/state/nn-agents/AGENT-NAME/session\_list.jsonl whose event is end: a start line after it is the new session that failed. Don't take the newest .jsonl file in the agent's folder, which may be from that failed session. If you can't tell which file it is, leave the option out: the new session then gets the note and dialog of the session that session\_record.json names or, without that file, of the one in the last line of session\_list.jsonl, which may be the failed one.

A machine restarted ([ned\_box\_restart\_\_runbook](../../operations/docs/ned_box_restart__runbook.md) has all the steps for ned-box): an agent that was running stays down until a message arrives for it or somebody starts it. So start by hand each one that has \~/.local/state/nn-agents/AGENT-NAME/session\_record.json but no tmux session, unless the file says "parked": true, which is no crash.

It worked when the agent answers a message.

### Rescue an Agent After a Change of Account

Which account goes on with a conversation is the `user`'s choice, so first ask the `user`, through nn-leader, whether they want to choose "Continue" on these screens themselves, which keeps the conversations. Do step 5 while you wait. A parked agent needs nothing: named\_agent\_start sees that its session belongs to another account, and starts a new one with the old one's dialog and note. If there is no answer within an hour, replace the sessions with steps 1 to 4: the old conversations stay on disk.

1. Find the agent's transcript, called TRANSCRIPT above. Its SESSION-ID is the sessionId in the file that grep -l '"name":"AGENT-NAME"' \~/.claude/sessions/\*.json finds. If it finds none, take the session\_id in \~/.local/state/nn-agents/AGENT-NAME/session\_record.json, which can be out of date after a /clear.
2. Read the end of that transcript (see Gotchas) for what the agent was doing and which background commands it had started.
3. End the session with tmux kill-session -t "=AGENT-NAME", and start the agent by hand. named\_agent\_start then starts a new session, which gets the old one's dialog and note, and a warning in its output says why.
4. Send it a message that says what was left unfinished, and which background commands ended with the old session.
5. Find the other running sessions that will hang in the same way at their next message. A session belongs to the account whose accountUuid stands in the last line with "type":"session-owner" of its transcript, and the account signed in now has the accountUuid under oauthAccount in \~/.claude.json. A session goes on without the question if the two are the same, as after a switch back, or if the `user` approved the change with "don't ask again": approvedAccountMoves in \~/.claude.json then has an entry from the old account to the new one. Leave such sessions alone. Send none of those that belong to the old account a message before step 6.
6. Once the `user` has answered, or the hour is over without an answer, do steps 1 to 4 for each of them when its turn and its background commands have ended, except those that the `user` said they will continue themselves.
7. Where the `user` chose "Copy to ... and continue", Claude Code goes on in a copy of the conversation with a new session ID and another name, and approves nothing for other sessions. For nn-leader in the desktop app, the `user` must then type two commands (see the next section). For an agent in tmux, you need to do nothing: within a few minutes, also while it works, named\_agents\_reconnect\_and\_continue writes the new ID into the agent's session\_record.json, without which the agent's hooks would ignore the copy, and gives the session its name and Remote Control back. If one of these is still missing after 10 minutes, run on ned-box uv run --project \~/NN python -m nn.agent\_systems.named\_agents.named\_agents\_reconnect\_and\_continue --dry-run: waiting says what holds it up, such as text in the agent's prompt.

## nn-leader Hands Off in the Desktop App

nn-leader\_\_instructions (Drive only) has the steps, because the app can't run the park command. What to know when something doesn't go as planned:

- The app refuses to start a session from one that another session started, while the user works over Remote Control. That is the usual case from the second hand-off on. nn-leader then asks the user for nothing: it goes on with its work, keeps its note up to date, and tries again at a later message that the user typed, at most once in a turn.
- Never turn off Remote Control before the new session runs: if you do, start\_session shows a prompt that the `user` can answer only at the Mac, and until they do, Remote Control can't be turned on again, and messages to nn-leader are refused.
- Messages from ned-box go to the session that started last among those connected to Remote Control, so turn off the old one's Remote Control only once the new one is connected.
- If the user opens a new chat in the nn-leader folder themselves, from any device, that chat takes over as the new session once it is connected to Remote Control.
- After a switch of the Claude account, the chat can go on as a copy with another name and without Remote Control, and no program can type into it. The \`user\` then types /rename nn-leader and after that /remote-control in it (worked on 2026-12-31).
- Never archive the old chat while the new session shares its worktree: by the app's description, that also archives the sessions beside it and cleans up the worktree.

## The Agent Tabs on the User's Mac

Run these on the Mac. To check the job that opens an iTerm2 tab for each agent: launchctl print gui/$(id -u)/com.nedsnodes.nn-follow-agent-tabs. It runs agent\_tabs\_open. That program's errors, timeouts and warnings go to \~/.local/state/nn-agents/nn-follow-agent-tabs.log, and what keeps it from starting goes to nn-follow-agent-tabs-errors.log in the same folder. To restart it: launchctl kickstart -k gui/$(id -u)/com.nedsnodes.nn-follow-agent-tabs. To open a closed tab again: open iTerm2 and run ssh -t ned-box 'tmux attach -t "=AGENT-NAME"', or tmux attach -t "=AGENT-NAME" for an agent on the Mac.

## Gotchas

- Never start an agent, or yourself, with a nohup background command from an agent's shell: it can start a new tmux server that passes your old environment (session IDs, GH\_TOKEN) to every later session. To replace your own session, use named\_agent\_park --hand-off (nn-leader in the desktop app: see the section on its hand-off above).
- Quote an exact session name, as in tmux attach -t "=AGENT-NAME": zsh, the Mac's shell, tries to expand an unquoted =AGENT-NAME and fails.
- An agent's previous transcripts are large .jsonl files. Search them with grep or jq, and cut both the lines and their number, as in \| tail -20 \| cut -c1-500, because one line can be very long. Never read one whole: it would fill your context.
