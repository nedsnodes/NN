Owner: agent_systems_manager

Parent: [named\_agent\_lifecycle\_\_HLD](./named_agent_lifecycle__HLD.md)

To use or change named\_agent\_start, read: [agent\_systems\_manager\_\_runbook](../../docs/agent_systems_manager__runbook.md)

To change how named\_agent\_start itself works (its rules, code or tests), also read: [named\_agent\_lifecycle\_\_HLD](./named_agent_lifecycle__HLD.md) · agent\_systems\_\_contract (Drive only) · agent\_start\_docs\_\_HLD (Drive only) · [agent\_instructions\_\_HLD](../../agent_instructions/docs/agent_instructions__HLD.md) · coders\_and\_test\_managers\_\_HLD (Drive only)

---

# How a named agent's session starts, or comes back

For whoever changes named\_agent\_start. All of it is built, except what the end of the page lists. Where agent\_systems\_\_contract (Drive only), section 2, says more exactly what happens in a case, it holds.

## Its job

named\_agent\_start NAME ACCOUNT starts a session of NAME in its worktree, without anybody typing anything. ACCOUNT is the agent's GitHub account. Usually the wake daemon runs it, or the helper of a hand-off. Anyone may run it by hand. If a tmux session NAME exists, whatever runs in it, it changes nothing and says so, and two starts at once can't both succeed, because tmux allows only one session called NAME. It doesn't watch the session afterwards.

Without the worktree, the instructions file or the account's token file, it starts nothing and says what is missing. The same holds if tmux, \~/.claude.json, nn-agents.json or the agent's sign-in to GitHub can't be used. So an agent with a GitHub App of its own may not start while GitHub is down. Other failures, such as of the export or a start-up read, don't stop the start: an agent that starts with a gap can mend it, and one that doesn't start can't.

## Which session: fresh, or the old one

| **What it finds** | **What it does** |
| --- | --- |
| No usable session record, or no transcript for it: the last session handed off, parked without leaving a record, or died before its first turn | A fresh session |
| A record marked as parked: a coder or test\_coder that parked with room in its context, or in the middle of a job | Opens the old session again (coders\_and\_test\_managers\_\_HLD (Drive only), section 2) |
| A record without that mark, and no tmux session: a crash, a kill or a reboot | Resumes the old session with claude --resume. Claude Code asks no question then (tried with its versions 2.1.357 and 2.1.358) |
| The same, but the session had been resumed before, and its last line was written less than 10 minutes after that | A fresh session, which is told to read the end of the old transcript |
| The old session belongs to another Claude account than the one signed in now: this goes before the rows above that open or resume it | A fresh session with the old one's dialog and note. But if the `user` told Claude Code not to ask again for this change of account, the old session all the same |

- The 10 minutes end a loop of crashes. Why 10, nobody has recorded. The price: an agent that was resumed, worked for a few minutes, sat idle and was then killed gets a fresh session too.
- After a crash, the worktree stays where it was, because the session remembers its files as they were. The instructions are the current ones all the same: --system-prompt-snapshot=off. By default, Claude Code would keep the old text.
- The first resume of a session reads the whole context again at full price, because that option changes the system prompt. Only the session of a coder or test\_coder, which has the option from its fresh start on, can still use its prompt cache, if that hasn't lapsed and its standing text is unchanged.
- A session isn't opened in another account, unless the `user` approved that change, because Claude Code would stop with a question that only the `user` may answer ([named\_agents\_reconnect\_and\_continue\_\_HLD](./named_agents_reconnect_and_continue__HLD.md)). Without this, a parked coder would wait for the `user`.
- \--fresh ignores the record, for a session that somebody killed on purpose or that hangs again. It doesn't end a running session: that has to be killed first. --previous\_transcript PATH starts a fresh session after the one with that transcript, as after a hand-off that failed.
- \--resume\_without\_prompt resumes a session and starts no turn. No program uses it yet. It is meant for one that ends idle sessions on purpose, such as an automatic restart of ned-box. An idle agent has nothing to check, so a turn would only cost a read of its context. To leave such agents closed would be cheaper still, but the `user` would find no chat to write in.

## A fresh start, step by step

This is a fresh start. Opening an old session again skips steps 6 and 7 and, if it ended by a crash, a kill or a reboot, also step 3. When it opens the session of a parked coder or test\_coder, the command also starts the helper that parks it again.

The command itself:

1. It answers Claude Code's questions on trust and onboarding in advance, in \~/.claude.json.
2. It exports the instructions from Drive. If that fails or takes more than 10 seconds, the last export serves.
3. It moves the worktree to origin/main, if that loses nothing ([git\_and\_github\_rules](../../../design_to_main/git_and_github/git_and_github_rules.md), section 1, "How Worktrees Stay Current with Main"). Otherwise it leaves it where it is.
4. It ends a helper of named\_agent\_park that still waits to close an earlier session of NAME, and starts the detached tmux session NAME.
5. It writes the session record and a line in the session list. Each session has an ID of its own, which named\_agent\_start chooses.

Inside tmux, maybe after the command has already returned "started":

6. It writes the files from the last session ([session\_handoff\_\_HLD](./session_handoff__HLD.md)) and the copies of the start docs (agent\_start\_docs\_\_HLD (Drive only)), which the first prompt names.
7. The start-up reads: identity checks, git status, open pull requests and open rows in agent\_tasks\_\_list (Drive only). Their results stand in the first prompt, beside the last session's note, so the agent doesn't spend steps on them. If a read fails, the prompt says so.
8. claude starts, with Remote Control on. The standing text goes into the system prompt: the agent's "Durable" part and the texts that all agents, or all of its kind, share ([agent\_instructions\_\_HLD](../../agent_instructions/docs/agent_instructions__HLD.md)). The first prompt says that the `user` did not type it.

So "started" means that tmux has started, not that claude runs. The command doesn't look whether it does. If a message caused the start, named\_agent\_message\_wake\_hook tells its sender when the agent can't receive it. After a hand-off or a start by hand, nobody looks.

The agent then begins to work. It sends no hello and runs no watcher, unless its instructions say so.

## What a session gets, and what not

- **Identity.** An agent with "github\_app": true in nn-agents.json acts as its own GitHub App, the others as their GitHub account. The git author matches: for an App through the session's environment, for an account in the worktree's config. All Claude agents share one Google Docs account.
- **Effort:** high for nn-leader, which decides for the others and whose cost is mostly rereading, not thinking, and high for coders and test\_coders. The others run at medium, Claude Code's default. It has to be passed with --effort, because Claude Code ignores effortLevel in our settings files for Opus 5.5 and later (2026-12-29).
- **Compaction** only at about 650,000 tokens, and never because a session is idle: [named\_agent\_compaction\_\_HLD](./named_agent_compaction__HLD.md).
- **Summaries of the thinking** (showThinkingSummaries), because nearly all thinking in the transcript would otherwise be empty.
- **Not the plugins and skills that the `user`'s claude.ai account syncs,** such as those for Figma, Slack or PDFs. They add about 6,000 tokens to every start, and our agents on ned-box didn't use them. `NN`'s own skills stay. An agent that needs the synced ones is named in claude\_ai\_plugins\_agents in nn-agents.json.
- **Not what comes with Claude Code or the account and our agents don't use:** the artifact tools, the claude.ai connectors, workflows, most of Claude Code's own skills, ReportFindings, ScheduleWakeup, and the subagents Plan and statusline-setup. That saves about 16,900 tokens at every start. nn-leader keeps the things in this point, because the `user` types in its session and may use Claude Code's own commands there. An agent that needs the artifact tools is named in claude\_ai\_artifacts\_agents in the same file.

Changing what one of the last two points leaves out costs tokens once for each session that is opened again: if it began with other tools, its whole context is written to the cache again. A fork, a copy of a session that goes its own way, can still read its source's cache if the fork is started without the settings of these two points, and adds only what they had left out (2026-12-29). But the cache of a session that runs with --system-prompt-snapshot=off, such as a coder's or a resumed one, is of no use to a fork.

## nn-leader on the Mac

nn-leader runs in a tmux session, or in the Claude desktop app, where named\_agent\_start can't start it. In the app, it opens its next session itself, and gets the same first prompt with --first\_prompt\_only, which writes the prompt to a file and starts nothing. When a message comes while nn-leader is closed, nn\_leader\_start\_on\_message on the Mac runs named\_agent\_start. The steps are in [agent\_systems\_manager\_\_runbook](../../docs/agent_systems_manager__runbook.md).

## Trials

No trial changes the standing text now. The trial page\_correction\_reminder works through a hook: about every 50,000 new tokens, nn-leader's sessions and half of all others are asked to correct wrong pages at once, because long sessions left that until their end. The text comes with the result of a Bash call, so it costs no turn. Coders and test\_coders are left out, because the check of `Pinfo` pages at a session's end, with which the trial is compared, leaves them out too. pinfo\_manager runs it (agent\_systems\_\_contract (Drive only), section 22).

## Not built yet

- **Warm start:** load what every start of an agent reads into a clean session, record its ID with a hash of the files, and let later sessions fork from it until one of the files changes. Measurements: [run\_cold\_read\_\_HLD](../../../pinfo/prose_review/cold_read/docs/run_cold_read__HLD.md), "Reusing the same opening text". `#aspirational`
