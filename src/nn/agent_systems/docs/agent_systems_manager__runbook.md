Owner: agent_systems_manager

Parent: [agent\_systems\_\_AA](../agent_systems__AA.md)

Read to use: [agents\_roster](../named_agents/agents_roster.md) · [agent\_systems\_\_AA](../agent_systems__AA.md)

Read to change: [named\_agent\_lifecycle\_\_HLD](../named_agents/docs/named_agent_lifecycle__HLD.md)

---

How to create, retire and rescue a named agent, how nn-leader hands off, and how to add a kind of mini-agent: the steps

When to read this: when the user has approved a new agent's row, when an agent's area goes away, when an agent hangs, crashed or doesn't answer, when you add or change a kind of mini-agent, when an agent's tab on the user's Mac is closed or doesn't open, or, if you are nn-leader, when you hand off.

Who does it: nn-leader or agent\_systems\_manager. The user may do a rescue too, and the manager whose subsystem uses a kind of mini-agent does the job for that kind. Any other agent tells agent\_systems\_manager, or coordination\_manager if it is about agent\_systems\_manager.

Done when: you have done the last step of the job, and any check that it names has worked.

Run the commands on ned-box, where new agents run, and those of a rescue on the agent's own machine, which is ned-box for almost all agents. For nn-leader, which runs on the Mac, run the rescue command on ned-box too. AGENT-NAME stands for the agent's name, and GITHUB-ACCOUNT for its account, which is in [agents\_roster](../named_agents/agents_roster.md) (nn-claude for Claude agents).

## Start an Agent by Hand

uv run --project \~/NN python -m nn.agent\_systems.named\_agents.named\_agent\_start AGENT-NAME GITHUB-ACCOUNT

It uses the code in \~/NN, so bring that up to date first with git -C \~/NN pull --ff-only. It worked if it prints output\_state "started". Watch the agent with tmux attach -t "=AGENT-NAME" (leave with Ctrl-b d), or open AGENT-NAME in claude.ai Remote Control. After a crash it resumes the old session. --fresh starts a new one instead.

## Create an Agent

1. Roster: check that AGENT-NAME has a row in [agents\_roster](../named_agents/agents_roster.md). An agent is named for its subsystem, such as tools\_manager. If it has no row, suggest one (the page is `#suggest`), and get the user's approval through nn-leader.
2. Instructions: write them in a Markdown file, at most one page, because they are loaded on every call: the agent's role and what it owns, how it coordinates, and pointers to where the rules live, never copies. What it needs through the whole session goes under the heading "Durable". What it needs only once goes under "At the Start", such as the start-up steps that only this agent needs, or, for an expert (an agent that answers questions about one subsystem), to read its body of docs or code before anything else. The start adds the texts that all agents and all agents of its kind share, and the common start-up steps, so leave those out.
3. Create (for a coder, test\_manager or test\_coder, read this whole step first): run uv run --project \~/NN python -m nn.agent\_systems.named\_agents.named\_agent\_create AGENT-NAME GITHUB-ACCOUNT --instructions-md FILE. Add --dry-run to see its plan first. If it stops partway, fix what it reports and run it again: it skips what is already done. For a coder, test\_manager or test\_coder, add --no-start to that command. Then, before the agent's first start, its new worktree needs a .claude/settings.local.json that keeps a coder from reading tests, and a test\_manager or test\_coder from reading code. Write it with uv run --project \~/NN python \~/.local/state/nn-agents/test\_systems\_manager\_work/test\_coders/read\_block\_write.py ROLE SUBSYSTEM\_FOLDER \> \~/NN-worktrees/AGENT-NAME/.claude/settings.local.json, where ROLE is coder, test\_manager or test\_coder, and SUBSYSTEM\_FOLDER is a path such as src/nn/pinfo/docs\_system. The file also covers folders that are added to the subsystem later. Check that python3 -m json.tool \~/NN-worktrees/AGENT-NAME/.claude/settings.local.json prints it. Then do step 4; the first message starts the agent.
4. Waking: add AGENT-NAME to "agents" in \~/.config/nn-agents/nn-agents.json on ned-box, in the form of the entries there, and restart the wake daemon with XDG\_RUNTIME\_DIR=/run/user/1000 systemctl --user restart nn-named-agent-wake-daemon. Until then, nothing can wake the agent once it parks. Also link its new instructions doc in [agent\_instruction\_masters\_\_list](../agent_instructions/agent_instruction_masters__list.md), or the daily check reports it as not linked.
5. Check: once tmux ls no longer lists the agent, about 10 minutes after it parks, send it a message with SendMessage that asks for an answer. (An agent created with --no-start has no session yet, so send it at once.) It must start and answer within about two minutes. If it doesn't, read journalctl --user -u nn-named-agent-wake-daemon.

To change its instructions later: edit the Drive doc that named\_agent\_create made, AGENT-NAME\_\_instructions, then run named\_agent\_create again with --no-start and without --instructions-md, which exports the doc. A change under "Durable" reaches the agent at its next start, or after its next compaction. A change under "At the Start" reaches only its next new session, so if the running session needs it, send it a message.

## Retire an Agent

Do this only after the user agrees, and only when the agent's area goes away or merges into another. An agent with no work just parks.

1. If its session is running, send it a message that asks it to park, and wait until tmux ls lists neither AGENT-NAME nor a session named AGENT-NAME-park, AGENT-NAME-quiet-park or AGENT-NAME-automatic-park. In every case, also if it had parked before, then look for unfinished work: uncommitted files (git -C \~/NN-worktrees/AGENT-NAME status --short), unpushed commits (git -C \~/NN log --oneline --branches='AGENT-NAME/\*' --not --remotes) and open pull requests (gh pr list -R nedsnodes/NN --limit 1000 --json number,title,headRefName --jq '.\[\] \| select(.headRefName \| startswith("AGENT-NAME/"))'). Finish it, give it to another agent, or close it. Do the same with its rows in agent\_tasks\_\_list (Drive only).
2. Tell the agents who work with it.
3. Take AGENT-NAME out of \~/.config/nn-agents/nn-agents.json and restart the wake daemon (Create an Agent, step 4), so that nothing wakes it. Check with tmux ls that it stays down. Never remove a worktree that a live session is using.
4. Run git -C \~/NN worktree remove \~/NN-worktrees/AGENT-NAME. If Git refuses because the worktree has changed files, go back to step 1. Then delete \~/.config/nn-agents/AGENT-NAME\_\_instructions.md and, if they exist, session\_record.json and session\_list.jsonl in \~/.local/state/nn-agents/AGENT-NAME/.
5. Take the link to its instructions doc out of [agent\_instruction\_masters\_\_list](../agent_instructions/agent_instruction_masters__list.md). Then move that doc, and its old handoff doc if there is one, to the Drive trash, where they can be restored for 30 days. Suggest removing its row in [agents\_roster](../named_agents/agents_roster.md).

To rename an agent instead, use the rename-or-move-everywhere skill. Also add a line to \~/.local/state/NN\_logs/agent\_systems/named\_agents/agent\_renames.txt on ned-box: the date, the old name and the new name, with a space between them. Records of old sessions carry the agent's name of that day.

## Rescue an Agent

For nn-leader, don't use these steps, because in the desktop app it has no tmux session, and a second one could start. Run uv run --project \~/NN python -m nn.identity\_and\_security.mac\_requests.open\_nn\_leader\_on\_mac on ned-box, which starts it only if it isn't open already. If bridge\_session\_id in its answer is empty, nn-leader isn't known to be on Remote Control, so messages may not reach it: [agent\_messaging\_\_HLD](../coordination/agent_messaging/docs/agent_messaging__HLD.md), section 4, says how the user can help.

For any other agent, run tmux ls on its machine, and take the first of these that fits. Below, PATH is the transcript of a session, \~/.claude/projects/FOLDER/SESSION-ID.jsonl, where FOLDER is the full path of the agent's worktree, with - for every character that isn't a letter or digit.

- AGENT-NAME-park is listed: a park or hand-off is ending the session, so wait. It gives up after about 30 minutes and logs why.
- AGENT-NAME-quiet-park or AGENT-NAME-automatic-park is listed beside AGENT-NAME: the agent has parked, but its session is still open for messages. The second session is only a helper, which closes the agent's session once it has been quiet for a while. Send the agent a message. If it doesn't answer, end the helper first, with tmux kill-session -t "=AGENT-NAME-quiet-park" (or -automatic-park). If tmux ls then lists AGENT-NAME-park, the helper is already closing the session, so wait. Otherwise go on with the next two cases.
- AGENT-NAME is listed, and its screen (tmux capture-pane -p -t "=AGENT-NAME:") says "This session belongs to another account": ned-box was signed in to another Claude account after the session started. Choose nothing there, because accounts are the user's choice, and don't resume the session, because the same question would come back. Follow "Rescue an Agent After a Change of Account" below.
- AGENT-NAME is listed, but it hangs: it doesn't answer a message, and its screen doesn't change for some minutes. Run tmux kill-session -t "=AGENT-NAME", then start it by hand, which resumes the same conversation. If it hangs again, end it again and start it with --fresh. The new session doesn't know the old conversation, so send it a message that says what was left unfinished.
- AGENT-NAME isn't listed, and it was working or doesn't start when a message comes: start it by hand. It resumes its crashed session. If it had parked, it starts as usual.

An alert says that a park or hand-off failed, or an agent doesn't answer after one: read the end of \~/.local/state/nn-agents/AGENT-NAME/park.log. Each attempt begins there with a line that has "helper for AGENT-NAME", so read from the last such line on. A hand-off that worked ends with "launcher exit 0", and a park that worked ends with "AGENT-NAME parked".

- The agent runs, and the last attempt ends with "launcher exit 0": the new session is running. Send it a message.
- The agent runs, and the last attempt has a FAILED line: the old session is still running, unless somebody has started the agent by hand since then. Do what the log says, then ask the agent to park or hand off again. End its session with tmux kill-session only if the log says that ending it failed, because named\_agent\_park leaves a session open on purpose if it is still busy after 30 minutes or the agent cancelled the park.
- It doesn't run, and the last attempt is a park that worked: that is as it should be. If it doesn't start when a message comes, start it by hand.
- It doesn't run, after a hand-off: fix what the log says, then start it by hand with --previous\_transcript PATH added, where PATH is the old session's transcript, so that the new session gets the old note and dialog. The alert gives the whole command (\~/.local/state/nn-agents/named-agent-alerts.log). Without an alert, take as SESSION-ID the session\_id of the last line in \~/.local/state/nn-agents/AGENT-NAME/session\_list.jsonl whose event is end: a start line after it is the new session that failed. Don't take the newest .jsonl file in the agent's folder, which may be from that failed session. If you can't tell which file it is, leave the option out: the new session then gets the note and dialog of the session in the last line of session\_list.jsonl, which may be the failed one. The log still ends with the failure afterwards; that is expected.

A machine restarted ([ned\_box\_restart\_\_runbook](../../operations/docs/ned_box_restart__runbook.md) has all the steps for ned-box): an agent that was running stays down until a message arrives for it or somebody starts it. So start by hand each one that has \~/.local/state/nn-agents/AGENT-NAME/session\_record.json but no tmux session, unless the file says "parked": true, which is no crash.

It worked when the agent answers a message.

### Rescue an Agent After a Change of Account

1. Look up the session\_id in \~/.local/state/nn-agents/AGENT-NAME/session\_record.json: it is the SESSION-ID in PATH. Ending the session comes later, in step 3.
2. Read the end of that transcript (see Gotchas) for what the agent was doing and which background commands it had started.
3. End the session with tmux kill-session -t "=AGENT-NAME", and start the agent by hand with --previous\_transcript PATH added. The new session uses the account that ned-box is signed in to.
4. Its handoff note may be old or missing, so send it a message that says what was left unfinished.
5. Every other Claude session on ned-box from before the change hangs in the same way at its next message, so send each of them one and look at its screen. First deal with each coder or test\_coder that parked before the change, because it hangs too when a message reopens its session: if its session\_record.json has "parked": true and its transcript begins before the change, delete that record, and its next message starts a new session. Ask the user when they signed in; the time of \~/.claude/.credentials.json can be later, because Claude also rewrites that file when it refreshes the sign-in.

## nn-leader Hands Off in the Desktop App

nn-leader\_\_instructions (Drive only) has the steps, because the app can't run the park command. What to know when something doesn't go as planned:

- The app refuses to start a session from one that another session started, while the user works over Remote Control. That is the usual case from the second hand-off on. nn-leader then asks the user for nothing: it goes on with its work, keeps its note up to date, and tries again at a later message that the user typed, at most once in a turn.
- Never turn off Remote Control before the new session runs. It doesn't help: at start\_session, the tool that starts a session, the app then shows a prompt that the user can answer only at the Mac, and until they do, Remote Control can't be turned on again, and messages to nn-leader are refused.
- Messages from ned-box go to the session that started last among those connected to Remote Control, so the old one gets them until the new one is connected. Turn off the old one's Remote Control only then. An old chat that is reopened would probably get the messages.
- If the user opens a new chat in the nn-leader folder themselves, from any device, that chat takes over as the new session.
- Never archive the old chat while the new session shares its worktree: by the app's description, that also archives the sessions beside it and cleans up the worktree.

## Add or Change a Kind of Mini-Agent

This job is for the manager of the subsystem that uses the kind. To start a mini-agent for one job, the call-agent skill is enough.

Write its setup, NAME\_\_mini\_agent\_setup.json (git ls-files '\*\_\_mini\_agent\_setup.json' lists the ones we have, to copy the form from), in the folder of the subsystem that uses it: the kind, a default model and effort, the files of its context pack in a fixed order, the claude tools allowed, and a timeout. Take the cheapest model that is good enough. The setup is code, so it needs a pull request and its review.

Put in the pack only what the job needs. Leave AGENTS.md out of a new kind's pack (a few packs hold it on purpose: [mini\_agents\_\_HLD](../mini_agents/docs/mini_agents__HLD.md), section 2, says why): its rules are for agents that use Git, Drive and Python. A kind that needs some of them, such as the writing rules, gets those from a prompt file listed in its setup. Every file in a pack has a master in Google Docs. Fix the master, never the pack or the exported file.

Whenever the pack changes, join the new pack and a sample task brief in one file, and run run\_cold\_read, the tool of the cold-read skill, on it with --zero\_context. Settle the findings. For a change to the setup, do that before the merge. A doc in the pack that somebody else changes is in use as soon as its export is merged, and nobody tells you.

If you changed what the pack of an existing kind holds, compare the new pack with the current one, in each check below that fits the kind. A kind that none of them fits has no check yet.

- Run each task of the check at least twice with each of the two packs. The new pack passes if, on every task, its average is at least as high as the current pack's. If the result would change without one of the runs of a task, run that task twice more with both packs, and go by the averages of all its runs.
- If the new pack fails, don't merge the change to the setup; if the cause is the text of a doc, take it up with the doc's owner, because other setups and readers may use that text. Tell agent\_systems\_manager, who records the failure. If the current pack does badly too, that is a fault of its own to fix, and not a reason to pass the new one. A smaller pack that passes every check may be used, but fewer tokens never make up for a failed check.
- A kind whose pack holds AGENTS.md, the glossary or the naming rules, or held one of them before the change: the six-task A/B with tools off, which asks whether the agent knows and applies NN's terms and naming rules. [efficiency\_\_AA](../../operations/efficiency/efficiency__AA.md), section 8.2, describes the tasks and the scorer; the plan is in experiments/ab\_always\_on\_glossary\_naming/.
- cold-read: the planted-defect A/B of the cold read (ask prose\_review\_system\_manager) finds as many planted defects as with the current pack, with no more wrong findings.
- code-review: a replay of past PRs with known bugs finds as many of them, with no more wrong findings. code\_review\_system\_manager picks the PRs, and uses the same ones for both packs. Run both arms on the same machine with the same CASE.json, so that only the pack differs: uv run python -m nn.design\_to\_main.code\_review.pull\_request\_review\_replay case NUMBER --head SHA \> CASE.json makes that file for a commit of a pull request. Then the same command with run CASE.json tests the pack on main, and with run CASE.json --review\_rules\_commit COMMIT the new one, after you commit the changed setup locally. It takes the setup and its files from that commit, also the model, effort, tools and time limit, so leave those as they are on main. Don't use the merge gate's review-replay for either arm: its account, effort and PR description can differ, and a later description may name the bugs.

## The Agent Tabs on the User's Mac

Run these on the Mac. To check the job that opens an iTerm2 tab for each agent: launchctl print gui/$(id -u)/com.nedsnodes.nn-follow-agent-tabs. Its errors go to \~/.local/state/nn-agents/nn-follow-agent-tabs.log. To restart it: launchctl kickstart -k gui/$(id -u)/com.nedsnodes.nn-follow-agent-tabs. To open a closed tab again: open iTerm2 and run ssh -t ned-box 'tmux attach -t "=AGENT-NAME"', or tmux attach -t "=AGENT-NAME" for an agent on the Mac.

## Gotchas

- Never start an agent, or yourself, with a nohup background command from an agent's shell. If the last tmux session has ended, tmux's server has stopped, and the command starts a new one that passes your old environment (session IDs, GH\_TOKEN) to every later session. To replace your own session, use named\_agent\_park --hand-off (nn-leader: see the section on its hand-off above).
- Quote an exact session name, as in tmux attach -t "=AGENT-NAME": zsh, the Mac's shell, tries to expand an unquoted =AGENT-NAME and fails.
- An agent's previous transcripts are large .jsonl files. Search them with grep or jq, and cut both the lines and their number, as in \| tail -20 \| cut -c1-500, because one line can be very long. Never read one whole: it would fill your context.
