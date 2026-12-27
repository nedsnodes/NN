**Parent:** [**agent\_systems\_\_AA**](../../agent_systems__AA.md) *· `Exports To: src/nn/agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md`* **·** `Owner: agent_systems_manager` · Status: #raw · #edit · #last\_edit: 2026-12-27T04:25Z · #last\_fast\_review: 2026-12-27T02:53Z · #last\_full\_review: 2026-12-25T23:52Z

Related: [agents\_roster](../agents_roster.md) · [agent\_reincarnation\_\_runbook](./agent_reincarnation__runbook.md) · [agent\_session\_continuity\_\_HLD](../../agent_memory/docs/agent_session_continuity__HLD.md) · [directory\_structure\_\_AA](../../../PIA/directory_structure/directory_structure__AA.md) · [setup\_\_AA](../../../operations/setup/setup__AA.md) · [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)

---

# The life of a named agent, from start to retirement: the design

## Scope of This Document

This page says how long-lived named agents are created, started, handed off, parked, woken, recovered after a crash and retired, and what rules their worktrees and branches follow.

## Lifecycle Design

A roster name marks an area of responsibility, not an all-day session. A named agent's session runs while its area has work. When it has none, the agent (except nn-leader) parks: its session ends, and what it needs next time stays in its `session_handoff_note`, in the task list and in its worktree. So the number of live sessions, and the memory they use, follow the work in flight, not the size of the roster.

Why: a fresh start is cheap (18 seconds and $0.12 in the first test, 2026-12-08), while a running session rereads its whole context on every call. A short text keeps what matters: in the first restore test, a fresh session that read 4,509 bytes about the work in flight answered questions on it as well as the 530,000-token original ([agent\_session\_continuity\_\_HLD](../../agent_memory/docs/agent_session_continuity__HLD.md), section 5.1; it tested one-turn recall only, and didn't test compacting). Review and testing limit how much gets done, so more running agents help only while reviews keep up.

The stages: create runs once; start, hand off, park and wake repeat; retire ends the agent. Terms: the `session_handoff_note` is a short file that an agent writes when it parks or hands off, and its next session gets the text in its first prompt ([agent\_session\_continuity\_\_HLD](../../agent_memory/docs/agent_session_continuity__HLD.md), section 3). Only nn-leader still keeps a handoff doc instead. The worktree is \~/NN-worktrees/AGENT-NAME. The resume daemon is named\_agent\_resume\_daemon, a program that always runs on ned-box and starts a parked ned-box agent when work arrives for it. Each agent runs on one machine, where its worktree and its tmux session are.

Other kinds of agent: a mini-agent ([mini\_agents\_\_HLD](../../mini_agents/docs/mini_agents__HLD.md)) lives for one job and has none of these stages. agy and codex ([peer\_agents\_\_HLD](../../coordination/peer_agents/docs/peer_agents__HLD.md)) don't have them either, because named\_agent\_start runs only Claude Code. Harness-Specific Steps says how to reach them.

Where agents run: almost all named agents run on ned-box. ned-box has 16 cores and 59 GB of memory, and the Mac has 16 GB. A Claude Code agent session used about 350-550 MB (measured 2026-12-08). All the managers run on ned-box. nn-leader runs on the Mac, usually in the Claude desktop app, so the stages below don't cover it, with one exception: when a message for it arrives while it is closed, nn\_leader\_open\_job on the Mac starts it with named\_agent\_start. A change to the start therefore concerns nn-leader too.

### Create

What: named\_agent\_create makes the agent's worktree, puts the instructions you wrote in a Drive doc, and starts the agent. Who: nn-leader or agent\_systems\_manager, after the user approves the agent's row in [agents\_roster](../agents_roster.md). How: How to Create a Named Agent (this page). Status: `#live`.

### Start

What: named\_agent\_start launches a session in the agent's worktree with its instructions. (A coder or test\_coder that parked with its context under 30%, or with one of its pull requests open, gets its old session back instead, without the reads below.) It first runs the start-up reads itself (the identity checks, the state of the worktree, the agent's open pull requests and its open rows in agent\_tasks\_\_list (Drive only)) and puts the results in the session's first prompt, together with the old session's note and the path of its dialog; if it can't, the prompt tells the agent to do them itself. The agent then starts work; it posts no hello and runs no watcher. Who: anyone; usually the resume daemon. Before: the worktree, the instructions file and the account's token file exist, and no tmux session AGENT-NAME is running (else it changes nothing and reports already\_running). If one of the files is missing, it starts nothing and says which. Check: the command prints output\_state "started"; to see the agent working, run tmux attach -t AGENT-NAME or open AGENT-NAME in claude.ai Remote Control. Link: Harness-Specific Steps (this page). Status: `#live` for Claude Code.

### Hand Off (Reincarnate)

What: the agent runs named\_agent\_park --hand-off, writes its `session_handoff_note` and ends its turn. The command then ends the session and starts a fresh one, which gets the note and reads the old session's dialog, word for word ([agent\_session\_continuity\_\_HLD](../../agent_memory/docs/agent_session_continuity__HLD.md), section 3.2), and carries on. Why: it keeps context small without compaction, whose summary is private to one harness and outside NN's control. Who: the agent itself, at a stopping point after its context passes 33% of the window (30% for coders and test\_coders, 50% for experts), which named\_agent\_context\_handoff\_hook reminds it of; or when the user or nn-leader asks. Before, checked by named\_agent\_park: nothing uncommitted or unpushed. If the check fails, the session goes on and the command says what to fix. If the new session doesn't start, agent\_systems\_manager gets an alert (coordination\_manager if that one can't be reached), reads the log (\~/.local/state/nn-agents/AGENT-NAME-park.log) and starts the agent. Steps: [agent\_reincarnation\_\_runbook](./agent_reincarnation__runbook.md). Status: `#live`.

Work in flight: in-process subagents (Claude Code's Agent tool) and background commands report only to the session that started them, so a hand-off loses their reports. Finish or record them first. Design for a command that must outlive the session: run it as a systemd user unit of its own, which writes its output to a file in \~/.local/state/nn-agents/AGENT-NAME/ and, if the session is gone when it ends, messages the agent with send\_named\_agent\_message, which also starts a parked agent. A prototype worked on 2026-12-26. It isn't being built, because two thirds of the background commands are reviews and merges that end within 2 to 4 minutes (median). Status: `#aspirational`.

### Park

What: the agent runs named\_agent\_park, writes its `session_handoff_note` and ends its turn. Its session stays open until it has been quiet for 10 minutes, or for an hour if the user has just been writing to it, so that a message in that time costs no new start. Then the session ends, and no new one starts. The worktree stays. Why: an idle session holds memory and adds nothing. Who: the agent itself, when nothing is left that it can do now. If all that is left is waiting for another agent, it pushes its branch, has a row for the wait in agent\_tasks\_\_list (Drive only) and parks; that agent's message wakes it. A review, CI and the user's answer wake nobody. So before parking, it waits for a review or CI with a command in the background, whose end continues its session, and if it waits for the user's answer, it asks nn-leader to message it with the answer. nn-leader never parks. Before, checked by named\_agent\_park: nothing uncommitted or unpushed. If the check fails, the session goes on and the command says what to fix; the agent fixes it and parks again. A message that arrives during the wait goes to the open session. The park then goes on by itself: the wait starts again when that turn has ended. The agent cancels the park only if the message brings work that goes on after the turn. A message sent in the last seconds, while the session is closing, waits until it has ended and then starts the agent. To change the 10 minutes, set park\_quiet\_wait\_s (in seconds) in nn-agents.json. If ending the session fails, the log \~/.local/state/nn-agents/AGENT-NAME-park.log says why, and agent\_systems\_manager gets an alert (coordination\_manager, if the agent is agent\_systems\_manager). That manager does what the log says. It ends the session with tmux kill-session -t '=AGENT-NAME' only if the log says that ending it failed, because named\_agent\_park leaves a session open on purpose if it is still busy after 30 minutes or the agent cancelled the park. Status: `#live`.

### Wake

What: the resume daemon starts a parked agent with named\_agent\_start, because work arrived. The session is a fresh one, except that a coder or test\_coder that parked with its context under 30%, or with one of its pull requests open, goes on in its old session. What wakes an agent: a message to it, from another agent's SendMessage or from a program through send\_named\_agent\_message ([agent\_messaging\_\_HLD](../../coordination/agent_messaging/docs/agent_messaging__HLD.md), section 3). GitHub issues, reviews and tasks wake nobody, so whoever sees work for a parked agent messages it. Once awake with nothing assigned, an agent whose instructions say so takes its next task from the task list ([agent\_tasks\_\_HLD](../../agent_tasks/docs/agent_tasks__HLD.md)). The daemon has no limit on starts or running agents. If an error stops the start, a message is refused, and the sender is told why and tells agent\_systems\_manager, who starts the agent by hand (coordination\_manager does, if the agent is agent\_systems\_manager). Then the sender sends it again. Status: `#live` on ned-box.

### Retire

What: end the agent's session for good, make sure nothing wakes it, and remove its worktree, instructions and docs. Why: only when the area goes away or merges into another; an agent with no work parks instead. Who: nn-leader or agent\_systems\_manager, after the user agrees. How: How to Retire a Named Agent (this page), by hand. Status: `#live`.

### Unplanned End

Not a stage: a session ends without named\_agent\_park, through a crash, an out-of-memory kill or a reboot. The next start notices this by the session record that no park removed (a record with "parked": true isn't a crash: it is a coder's or test\_coder's parked session, which the next start reopens), and resumes the same session with its whole conversation, unless it crashed again within 10 minutes of the last resume; then it starts a fresh session, which is told to read the end of the crashed one's transcript ([agent\_session\_continuity\_\_HLD](../../agent_memory/docs/agent_session_continuity__HLD.md), section 3.1). Nothing watches for crashes: the agent stays down until a message arrives for it, or someone runs named\_agent\_start. A session that hangs while its tmux session lives on isn't noticed either: end it with tmux kill-session -t '=AGENT-NAME', then start the agent, which resumes the same conversation. If it hangs again, end it again and start it with --fresh.

### What Exists Today vs. Target

| **Stage** | **Today** | **Target** |
| --- | --- | --- |
| Create | named\_agent\_create, then adding the agent to nn-agents.json by hand | No change planned |
| Start | named\_agent\_start, Claude Code only | The same for agy and codex once a roster agent runs on them `#aspirational` |
| Hand off | named\_agent\_park --hand-off | Long jobs in their own processes `#aspirational` |
| Park | named\_agent\_park | No change planned |
| Wake | named\_agent\_resume\_daemon, on ned-box | No change planned |
| Retire | Steps by hand (this page) | A command that runs the steps `#aspirational` |

### Open Questions

Open question (#open-question): how do start, park and wake work on agy and codex? Recommendation: defer until a roster agent runs on them.

## Worktree & Branching Rules

- **Worktree folder derivation:** Every named agent's permanent worktree folder is `~/NN-worktrees/<agent-name>`
- Helper agent numbering: When more than one named agent shares an area of responsibility, each has its own roster row and worktree; add an underscore and a number to the name of each one after the first (for example code\_review\_system\_manager\_2).
- **Per-task topic branch inside permanent worktree:** Each task starts a new topic branch from `origin/main` inside the agent's permanent worktree (never commit directly on main, and no need to create a throwaway worktree per task). How the worktree is kept current with main between tasks: [git\_and\_github\_rules](../../../design_to_main/git_and_github/git_and_github_rules.md), section 1, "How Worktrees Stay Current with Main".
- Isolation: Each permanent worktree keeps its own local-disk .venv/, and each agent's session gets its GitHub sign-in from named\_agent\_start (see Identity notes below,  [setup\_\_AA](../../../operations/setup/setup__AA.md) and [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)).

## How to Create a Named Agent

named\_agent\_create does most of the work. These steps are for an agent on ned-box; run them there.

Inputs: AGENT-NAME, named for its subsystem, such as tools\_manager; and GITHUB-ACCOUNT, which is nn-claude for Claude agents ([github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md), section 3).

1\. Roster: check that AGENT-NAME has a row in [agents\_roster](../agents_roster.md). If it has none, suggest the row (the roster is `#suggest`) and get the user's approval through nn-leader.

2\. Instructions: write them in a Markdown file, at most one page, because they are loaded on every call: the agent's role and what it owns, the start-up steps that only this agent needs (the first prompt gives every agent the common ones), how it coordinates, and pointers to where the rules live (never copies). Put what it needs through the whole session under a heading "Durable", and what it needs only once under "At the Start", which goes into the first prompt. The start adds the texts that all agents and all agents of its kind share, so leave those out (agent\_systems\_\_contract (Drive only), section 2).

3\. Create: run uv run --project \~/NN python -m nn.agent\_systems.named\_agents.named\_agent\_create AGENT-NAME GITHUB-ACCOUNT --instructions-md FILE. Add --dry-run to see its plan first. For a coder, test\_manager or test\_coder, add --no-start: its worktree needs a .claude/settings.local.json that keeps a coder from reading tests, and a test\_manager or test\_coder from reading code. Write it with uv run --project \~/NN python \~/.local/state/nn-agents/test\_systems\_manager\_work/test\_coders/read\_block\_write.py ROLE SUBSYSTEM\_FOLDER \> \~/NN-worktrees/AGENT-NAME/.claude/settings.local.json, where ROLE is coder, test\_manager or test\_coder, and SUBSYSTEM\_FOLDER is a path such as src/nn/PIA/prose\_info. It covers folders added later too. Then do step 5; the first message starts the agent.

4\. What it does: checks the name, the roster row and both sign-ins (GitHub and Google Docs); adds the worktree, on detached main with its own .venv; creates the instructions doc in Drive; exports the instructions to \~/.config/nn-agents/AGENT-NAME\_\_instructions.md, outside the repo, so that their Drive IDs never reach Git; and starts the agent. It skips what is already done, so if it stops partway, fix what it reports and run it again.

5\. Waking: add AGENT-NAME to "agents" in \~/.config/nn-agents/nn-agents.json on ned-box, in the form of the entries there, and restart the resume daemon: run XDG\_RUNTIME\_DIR=/run/user/1000 systemctl --user restart nn-named-agent-resume-daemon. Until then, nothing can wake the agent once it parks.

6\. Verify: once tmux ls no longer lists the agent, about 10 minutes after it parks, send it a message that asks for an answer. It must start and answer within about two minutes. If it doesn't, read journalctl --user -u nn-named-agent-resume-daemon.

7\. Later changes to its instructions: edit the Drive doc, then run named\_agent\_create again with --no-start and without --instructions-md, which exports the doc. The agent gets a change under "Durable" at its next start, or from a hook after its next compaction. A change under "At the Start" reaches only its next new session, not one that is compacted or resumed, so if the running session needs it, send it a message.

Identity notes: named\_agent\_start gives the session its GitHub sign-in and sets the worktree's git author to match. An agent with "github\_app": true in nn-agents.json acts as its own GitHub App; the others act as GITHUB-ACCOUNT, and so does a new agent's first session if named\_agent\_create starts it at once, because the agent isn't in that file yet. All Claude agents share one Google Docs account.

## How to Retire a Named Agent

1\. Check its worktree for uncommitted changes, unpushed commits and open AGENT-NAME/\* branches. Finish them, give them to another agent or close them first. Do the same with its rows on agent\_tasks\_\_list (Drive only).

2\. Take AGENT-NAME out of \~/.config/nn-agents/nn-agents.json and restart the resume daemon (step 5 of How to Create a Named Agent), so that nothing wakes it. If its session is running, have the agent park first, and check with tmux ls that it stays down. Tell the agents who work with it first. Never remove a worktree that a live session is using.

3\. git -C \~/NN worktree remove \~/NN-worktrees/AGENT-NAME, and delete \~/.config/nn-agents/AGENT-NAME\_\_instructions.md and, if they exist, \~/.local/state/nn-agents/AGENT-NAME-session.json and AGENT-NAME\_sessions.jsonl in the same folder.

4\. Move its instructions doc, and its old handoff doc if there is one, to the Drive trash (they stay recoverable for 30 days), and suggest removing its roster row.

When you rename an agent instead, also add a line to \~/.local/state/NN\_logs/agent\_systems/named\_agents/agent\_renames.txt on ned-box: the date, the old name and the new name, with a space between them. Records of old sessions carry the agent's name of that day.

### Harness-Specific Steps

Claude: run uv run --project \~/NN python -m nn.agent\_systems.named\_agents.named\_agent\_start AGENT-NAME GITHUB-ACCOUNT (both required). It uses \~/NN's code, so keep \~/NN current with git -C \~/NN pull --ff-only. Nobody types anything: the launcher starts a detached tmux session named AGENT-NAME in \~/NN-worktrees/AGENT-NAME, answers Claude Code's trust and onboarding screens in advance, moves the worktree to origin/main if nothing would be lost ([git\_and\_github\_rules](../../../design_to_main/git_and_github/git_and_github_rules.md), section 1, "How Worktrees Stay Current with Main"), and runs claude under the agent's name with Remote Control on, its instructions added to its system prompt, and a first prompt that says the user did not type it. Add --fresh to start a new session where it would resume a crashed one. Watch with tmux attach -t AGENT-NAME (detach with Ctrl-b d), or open AGENT-NAME in claude.ai Remote Control.

agy: runs in Antigravity on the Mac. It has no start command, and nothing wakes it. To get a pull request reviewed by agy, follow the merge skill, whose needed-reviews command asks each reviewer whose review is missing. To ask it something, call it from your shell, as [coordination\_\_AA](../../coordination/coordination__AA.md) describes.

Codex: has no session on ned-box to wake. To get a pull request reviewed by codex, follow the merge skill, as for agy.

Watching agents in iTerm2 on the Mac: every named agent except nn-leader runs in its own tmux session named for it (Mac agents in the Mac's tmux, ned-box agents in ned-box's). The launchd job com.nedsnodes.nn-follow-agent-tabs runs \~/.local/bin/nn-follow-agent-tabs every 10 seconds. It opens one iTerm2 tab per agent session as it starts, attached with tmux attach -t =AGENT-NAME (over ssh -t ned-box for ned-box agents). When an agent parks or hands off, its session ends, the attach exits, and iTerm2 closes the tab. Each start opens a tab only once (\~/.local/state/nn-agents/agent-tabs-opened.txt), so a tab you close stays closed until that agent starts again. The tabs are live terminals: typing in one types to that agent. Only running agents appear: parked agents have no session, and claude -p mini-agents and documentation-expert asks run without tmux. agy runs in Antigravity, not tmux. Check that the job is running with launchctl print gui/$(id -u)/com.nedsnodes.nn-follow-agent-tabs; errors go to \~/.local/state/nn-agents/nn-follow-agent-tabs.log. To restart it: launchctl kickstart -k gui/$(id -u)/com.nedsnodes.nn-follow-agent-tabs. To reopen a tab you closed: open iTerm2 and run tmux attach -t =AGENT-NAME, or ssh -t ned-box 'tmux attach -t =AGENT-NAME'. iTerm2 must be running; the job skips a pass when it isn't.

## Other Lifecycle Topics

- Warm start: after creating an agent, load its always-on prerequisites (its instructions, AGENTS.md, [NN\_glossary](../../../PIA/glossaries/docs/NN_glossary.md), [naming\_\_AA](../../../PIA/naming__AA.md)) into a clean session with no task, and record that session's ID with a hash of those files. Later sessions fork from it instead of loading everything again, and it is rebuilt when a file changes. Measurements: [cold\_read\_\_HLD](../../../PIA/prose_review/cold_read/docs/cold_read__HLD.md), section 4. `#aspirational`
- Restart after a machine reboot: a reboot ends every agent session on that machine (ned-box installs Ubuntu updates by itself but never reboots for them, so a reboot is always started by someone or caused by a fault). The resume daemon starts again by itself, and an agent that was running resumes its session when a message arrives for it. Nothing restarts an agent that had work in hand but gets no message, so start it by hand: it is one that has a session record (\~/.local/state/nn-agents/AGENT-NAME-session.json, which parking deletes, or marks "parked": true for a coder or test\_coder that the next start reopens) and no tmux session. A record with "parked": true is not a crash, so leave that agent closed. A script that restarts them all, run by hand after a reboot, was planned for when NN has long-lived agents running. It isn't built. `#aspirational`
- Long-running programs and fresh code: a program that keeps running keeps the code it started with. So the resume daemon runs named\_agent\_start as a fresh process for every wake. The rule for any long-running NN program: run code that changes as a fresh process, or restart the program after each merge that touches code it imports.
