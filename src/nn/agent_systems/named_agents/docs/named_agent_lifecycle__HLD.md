# NN Named Agent Lifecycle\_\_hld

**Index:** [NN Home](../../../../../docs/README.md) *(this doc exports to `docs/named-agent-lifecycle__hld.md`)* · **Owner:** `agent-ops-manager` · `Status: #aspirational · #suggest` **Related:** [NN Agents Roster](../../../../../docs/named-agents-roster.md) · [NN Directory Structure](../../../../../docs/directory-structure.md) · [NN Machine Setup (Mac & ned-box)](../../../operations/setup/setup__AA.md) · [github\_accounts\_and\_tokens\_\_hld](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)

---

## Scope of This Document

This page owns the operational lifecycle of long-lived named agents: creation, permanent worktree setup, per-task topic branches, Remote Control naming, startup/restart, handoff/compaction, and retirement.

Priority and approach (Ned, 2026-12-08): build the lifecycle now, before he reviews this design, because it is the precursor to an agent task list that assigns tasks to named agents that come and go as needed: "the first thing is to make the team larger by getting the named agent lifecycle to work so you can really multitask", and "in the process of building them, you'll learn so much that the questions to me will be much better after that." Questions for Ned are collected here as building answers them.

## Lifecycle Design

A roster name marks an area of responsibility, not an all-day session. A named agent's session runs while its area has queued work; when the queue is empty it parks, leaving what it needs in its agent-state doc, its worktree and the scratchpad. Each session starts small, aimed at one task, and live sessions (and their memory) follow the work in flight, not the size of the roster.

Why: NN counts cost over days 1 to 999. A fresh start is cheap (nn-trial: 18 seconds, $0.12), while a running session re-reads its whole context on every call. Handing off from the state doc beats compacting: in the first restore test, a fresh session reading a 4,509-byte state doc answered in-flight questions as well as the 530,000-token original ([NN Project and Agent State\_\_hld](../../../../../docs/project-and-agent-state__hld.md) §5.1; one-turn recall only). Throughput is limited by review and testing, so more running agents help only while reviews keep up.

The stages: create runs once; start, hand off, park and resume repeat; retire ends the agent. Terms: the state doc is "NN Agent State — AGENT-NAME" (sections in [NN Project and Agent State\_\_hld](../../../../../docs/project-and-agent-state__hld.md) §3, which does not yet have the status line or First Actions on Waking); its freshness line records Status (active or parked), what should wake it, and its cursor: the header of the last scratchpad entry it handled. The worktree is \~/NN-worktrees/AGENT-NAME. The watcher is NN-GDOCS watch SCRATCHPAD-ID --to AGENT-NAME inside the session; agents on one harness share a Google Docs account, so --to AGENT-NAME tells them apart. The hello is its first entry after starting. The tmux session name blocks a second session only on one machine, so each agent runs on one machine. State docs and the scratchpad are Drive-only, so not linked.

Other kinds of agent: a mini-agent ([NN Mini-Agent\_\_hld](../../../../../docs/mini-agent__hld.md)) lives for one job and has none of these stages. An independent peer ([NN Peer Agents\_\_hld](../../../../../docs/peer-agents__hld.md)) follows them once its harness has a start command.

Where agents run (Ned, 2026-12-08): almost every named agent runs on ned-box, which has 16 cores and 59 GB of memory against the Mac's 16 GB. Only Mac-specific agents (mac-manager in NN Agents Roster) and test agents run on the Mac: "as soon as we start to use name agents, we should put almost all the name agents on \[ned-box\]". Measured 2026-12-08: a Claude Code agent session uses about 350-550 MB, so the Mac holds about 10 at once and ned-box about 80. The roster gets a machine column, and the resume daemon runs on each machine for the agents placed there.

### Create

What: register the area, check identities, and make the worktree, state doc and instructions file (How to Create a Named Agent, steps 1–5). Who: nn-leader or agent-ops-manager, after Ned approves the agent's row in [NN Agents Roster](../../../../../docs/named-agents-roster.md). After: worktree on detached main with its .venv; state doc (Status: parked) and instructions doc in Drive, each with a row in NN Working Docs; instructions exported to \~/.config/nn-agents/AGENT-NAME\_\_instructions.md; no session yet. Status: today, by hand.

### Start

What: launch a session in the worktree with the instructions file; it checks its identities, reads its state doc, sets Status: active, reads every entry for it since its cursor, runs the read-only reality check, starts its watcher and posts its hello. Who: anyone, with named\_agent\_start. Before: worktree, instructions file and token file exist; the agent's harness, GitHub account and machine are known; no tmux session AGENT-NAME (else it reports already\_running). Success test: the starter sees the hello within about 2 minutes and checks that the harness process, not just the tmux session, is alive; if not, tmux attach -t AGENT-NAME to look, or kill the session and start again. Link: Harness-Specific Steps (this page); src/nn/named\_agents/named\_agent\_start.py. Status: today for claude. Target: the launcher refreshes the instructions export from Drive, writes \~/.claude.json under a lock with an atomic rename, and sets the agent's git author name.

### Hand Off (Reincarnate)

What: the session rewrites its state doc, and a helper tmux session ends it and starts a fresh one that resumes from the doc. Why: keeps context small without compaction, whose summary is private to one harness and outside NN's control. Who: the agent, when its context passes half the window (or, if the harness does not show this, at a task boundary), before a compaction, or when Ned asks. Before: running work finished or recorded; work committed and pushed; state doc rewritten and read back; the launcher's dry run reports already\_running, proving its inputs work before the old session ends. After: a new session, watcher and hello; item 1 of First Actions on Waking started. If the relaunch fails, the helper posts an alert addressed to nn-leader (see Unplanned End). Link: [NN Agent Reincarnation\_\_runbook](./agent_reincarnation__runbook.md). Status: today, by hand.

Work in flight: in-process subagents (Claude Code's Agent tool) die with the session that started them; only their transcripts survive, so a hand-off loses their reports (old nedsnodes made background agents independent of the named agent for this reason). Design: a long job that must outlive the session runs as its own headless process (for example claude -p in a separate tmux session), writes its result to a file in the agent's durable state folder and posts an entry addressed to the agent, which the successor reads after its hello. Short reviews can stay in-process if they finish first. This is also the basis for automated hand-offs. Status: #aspirational, to be tested next on a small job.

### Park

What: a hand off without the relaunch: the agent rewrites its state doc (Status: parked, wake condition, cursor), posts a park notice and ends its session and watcher; the worktree stays. Why: an idle session holds memory and adds nothing. Waiting on review or CI counts: push the AGENT-NAME/TASK branch, record the open PR in the state doc, and park. Who: the agent itself, when its queue is empty and no work or standing monitor it started is still needed. nn-leader may ask an idle agent to park; the agent parks itself, and killing one that does not answer is an unplanned end. nn-leader itself never parks. Before, checked in plain code that fails closed: no in-process workers or child processes; nothing uncommitted or unpushed; state doc rewritten and read back. Late entries: after the session ends, the park step rereads the scratchpad and restarts the agent if an entry for it arrived past its cursor. Link: none yet; it would reuse steps 1, 2 and 4 of [NN Agent Reincarnation\_\_runbook](./agent_reincarnation__runbook.md). Status: #aspirational.

### Resume

What: start a parked agent because work arrived; it reads every entry since its cursor and continues any open branch its state doc records. Wake signal: only a scratchpad entry addressed to AGENT-NAME; whoever sees other work for it (a review, an issue, a request from Ned) posts one. Who: today, whoever posts the entry runs named\_agent\_start by hand. Status: by hand today; a waker (open question 2) is #aspirational, since a parked agent has no watcher.

### Retire

What: stop the session and watcher, then post a retirement notice (in that order, so the notice cannot wake it); remove the worktree, instructions file and NN Working Docs rows; trash the docs; suggest removing the roster row. Why: only when the area goes away or merges into another; an agent with no work parks instead. Renaming means retire and create anew. Who: nn-leader or agent-ops-manager, after Ned agrees. Before: no uncommitted changes, unpushed commits or open AGENT-NAME/\* branches. Link: How to Retire a Named Agent (this page). Status: today, by hand.

### Unplanned End

Not a stage: a session ends without parking, through a crash, an out-of-memory kill, a reboot, a hang (tmux alive, harness process dead or silent) or a failed hand-off. Sign: no live harness process while the state doc says active. Recovery: whoever notices (nn-leader, the waker or Ned) kills any hung session and runs Start; seeing Status: active, the new session treats its state doc as possibly stale and checks git status and its open branches first.

### What Exists Today vs. Target

| Stage | Today | Target |
| --- | --- | --- |
| Create | Steps by hand (this page) | A command that runs the setup steps, including the instructions export #aspirational |
| Start | named\_agent\_start, claude only | The same for agy and codex once a roster agent runs on them #aspirational |
| Hand off | Steps by hand ([NN Agent Reincarnation\_\_runbook](./agent_reincarnation__runbook.md)) | Automated hand-offs: park, then start, with long jobs in their own processes #aspirational |
| Park | By hand (runbook steps 1, 2 and 4; untested) | A park command with plain-code checks (open question 5) #aspirational |
| Resume | named\_agent\_start by hand | A waker starts the agent when an entry is addressed to it #aspirational |
| Retire | Steps by hand (this page) | Part of the same tool family (open question 5) #aspirational |

### Open Questions

Open question (#open-question): what is an agent's queue? Recommendation: entries addressed to it, read from its cursor, are its only wake queue; GitHub issues are its backlog; NN User Tasks stays Ned's; no per-agent queue.

Open question (#open-question): who wakes a parked agent? (The Roster gives ux-manager a dispatcher process; [NN Peer Agents\_\_hld](../../../../../docs/peer-agents__hld.md) §6 asks the same for Codex.) Recommendation: one plain-code waker per machine for every roster name there, later replacing the per-session watchers; nn-leader wakes agents by hand meanwhile.

Open question (#open-question): where is "parked" recorded? Recommendation, assumed above: the state doc's freshness line, not the roster.

Open question (#open-question): how many sessions may run at once on each machine? Recommendation: no cap yet; measure memory per session first.

Open question (#open-question): should park and hand off be one tool? Recommendation: yes: named\_agent\_park beside named\_agent\_start, with hand off as park then start; drop the separate agent-reincarnator.

Open question (#open-question): how do start, park and resume work on agy and codex? Recommendation: defer until a roster agent runs on them.

## Worktree & Branching Rules

- **Worktree folder derivation:** Every named agent's permanent worktree folder at `~/NN-worktrees/<agent-name>`
- **Helper agent numbering:** When additional helper agents share an area of responsibility, add a dash and a number after the name (for example code-review-manager-2).
- **Per-task topic branch inside permanent worktree:** Each task starts a new topic branch from `origin/main` inside the agent's permanent worktree (never commit directly on `main`, and no need to create a throwaway worktree per task).
- **Isolation:** Each permanent worktree keeps its own local-disk `.venv/` and its own injected `GH_TOKEN` identity (see [NN Machine Setup (Mac & ned-box)](../../../operations/setup/setup__AA.md) and [github\_accounts\_and\_tokens\_\_hld](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)).

## How to Create a Named Agent

Tested 2026-12-08 by agy with a throwaway agent (nn-trial on claude): it started in 18 seconds for $0.12 and posted its hello. The fixes from that run are folded in below.

Inputs: AGENT-NAME (its row in NN Agents Roster); HARNESS (claude, agy or codex); GITHUB-ACCOUNT for that harness (github\_accounts\_and\_tokens\_\_hld §3: nn-claude for claude, nn-agy for agy, nn-codex for codex); FOLDER-ID (the shared NN Drive folder) and SCRATCHPAD-ID (NN AGY-Claude Scratchpad), both listed on NN Working Docs. The Google Docs account is the harness name. Below, NN-GDOCS means \~/.local/share/nn-gdocs-venv/bin/nn-gdocs, since nn-gdocs isn't on PATH.

1\. Roster: check that AGENT-NAME has a row in NN Agents Roster. If not, add the row directly.

2\. Identities: check that GH\_TOKEN="$(head -c 400 \~/.config/nedsnodes/GITHUB-ACCOUNT.token)" gh api user --jq .login prints GITHUB-ACCOUNT, and that NN-GDOCS --account HARNESS list-folder FOLDER-ID works. Do this first: every later step needs both.

3\. Worktree: git -C \~/NN fetch origin; git -C \~/NN worktree add --detach \~/NN-worktrees/AGENT-NAME origin/main; then (cd \~/NN-worktrees/AGENT-NAME && uv sync). The permanent worktree sits on main, detached; each task creates its own branch, AGENT-NAME/TASK.

4\. Agent-state doc: write it as Markdown, with a freshness line and the seven sections of NN Project and Agent State\_\_hld §3, then run NN-GDOCS --account HARNESS create --title "NN Agent State — AGENT-NAME" --folder FOLDER-ID --from-md STATE-FILE. Without --folder, the doc lands in the account's private My Drive. Write placeholders in capitals, because Markdown import drops anything in angle brackets. Add its row to NN Working Docs.

5\. Instructions: create "NN AGENT-NAME\_\_instructions" (#placeholder) the same way, at most one page, because it is loaded on every call. It holds the agent's Role and What It Owns (from the Roster), its Start-Up Steps (step 6), how it coordinates, and pointers to where the rules live (AGENTS.md and the docs, never copies). It states the concrete IDs the agent needs: its agent-state doc, SCRATCHPAD-ID, and the repos nedsnodes/NN and nedsnodes/nn-gdocs. Export it outside the repo, so its Drive IDs never reach Git: NN-GDOCS --account HARNESS export DOC-ID -o \~/.config/nn-agents/AGENT-NAME\_\_instructions.md. Re-export after every edit to the doc. Google's Markdown export backslash-escapes characters in commands (\\--to, \\\~/), which an agent may copy literally, so strip those escapes after exporting. Found while creating nn-leader; the strip belongs in a small export option.

6\. Start: run the harness's start command (Harness-Specific Steps below), which sends "Start up as AGENT-NAME." as the first prompt. The agent then: checks its identities (gh api user --jq .login and gdocs\_whoami); reads its agent-state doc; runs the read-only reality check (gh pr list --repo nedsnodes/NN, the same for nedsnodes/nn-gdocs, git worktree list, and the tail of the scratchpad); starts its watcher in the background (NN-GDOCS --account HARNESS watch SCRATCHPAD-ID --to AGENT-NAME --interval 60); and posts a hello addressed to whoever created it, headed \[YYYY-MM-DD HH:MM PST — AGENT-NAME → CREATOR\].

7\. Verify: another agent posts an entry addressed to AGENT-NAME; the new agent must wake and answer within about two minutes.

Identity notes: GH\_TOKEN controls git push only because \~/.gitconfig routes github.com credentials through gh auth git-credential (HTTPS); it doesn't set git's author name or email. The Google Docs identity comes from the harness's MCP configuration, so it is shared by every named agent on that harness.

## How to Retire a Named Agent

1\. Check its worktree for uncommitted changes, unpushed commits and open AGENT-NAME/\* branches. Finish, hand off or close them first.

2\. Post a retirement notice on the scratchpad, then stop the agent's session and its watcher. Never remove a worktree a live session is using.

3\. git -C \~/NN worktree remove \~/NN-worktrees/AGENT-NAME, and delete \~/.config/nn-agents/AGENT-NAME\_\_instructions.md.

4\. Remove its row from NN Working Docs, move its instructions and agent-state docs to the Drive trash (they stay recoverable for 30 days), and suggest removing its Roster row.

### Harness-Specific Steps

Claude: run uv run --project \~/NN python -m nn.named\_agents.named\_agent\_start AGENT-NAME GITHUB-ACCOUNT (both required; the module is src/nn/named\_agents/named\_agent\_start.py in NN, and \~/NN must be current with git -C \~/NN pull --ff-only). Nobody types anything: the launcher starts a detached tmux session named AGENT-NAME in \~/NN-worktrees/AGENT-NAME, reads GH\_TOKEN from the account's token file, marks the folder trusted in \~/.claude.json and sets IS\_DEMO=1 so no trust or onboarding screen blocks the start, moves the worktree to origin/main if it is detached, clean and has no commit main lacks, and runs claude --remote-control=AGENT-NAME --name=AGENT-NAME --remote-control-session-name-prefix=AGENT-NAME --append-system-prompt-file \~/.config/nn-agents/AGENT-NAME\_\_instructions.md "Start up as AGENT-NAME." The first prompt is claude's last positional argument, followed by a line saying the user did not type it (the method old nedsnodes used). Watch with tmux attach -t AGENT-NAME (detach with Ctrl-b d), or open AGENT-NAME in claude.ai Remote Control. Tested 2026-12-08 with nn-trial: started with no screens, logged in as mac-claude, answered its first prompt in 4 seconds. The instructions file becomes a stable, cached prefix. Inside the session, the watcher runs as a background monitor.

agy: to be written with agy (#open-question): how to name the session, load the instructions file, set GH\_TOKEN, and run the watcher (watch --once in a loop).

Codex: codex has no session on ned-box to wake. Instead, with "codex\_review": true in \~/.config/nn-agents/nn-agents.json, the resume daemon treats a new entry addressed to codex that names a PR ("PR 152", "nn-gdocs PR 12", at most 3 per entry) as a review request. It runs nn-merge-gate codex-review on each PR, one at a time in the background, at most 20 a day, and posts the outcome to the sender from codex-review (NN PR 152). Name only the PRs you want reviewed, since every PR an entry names is reviewed. Interactive codex sessions are still to be written (#open-question), together with NN Peer Agents\_\_hld.

Watching agents in iTerm2 on the Mac: every interactive named agent runs in its own tmux session named for it (Mac agents in the Mac's tmux, ned-box agents in ned-box's). The launchd job com.nedsnodes.nn-follow-agent-tabs runs \~/.local/bin/nn-follow-agent-tabs every 10 seconds. It opens one iTerm2 tab per agent session as it starts, attached with tmux attach -t =AGENT-NAME (over ssh -t ned-box for ned-box agents). When an agent parks or hands off, its session ends, the attach exits, and iTerm2 closes the tab. Each start opens a tab only once (\~/.local/state/nn-agents/agent-tabs-opened.txt), so a tab you close stays closed until that agent starts again. The tabs are live terminals: typing in one types to that agent. Only interactive agents appear: parked agents have no session, and claude -p mini-agents and documentation-expert asks run without tmux. agy runs in Antigravity, not tmux. Check that it's running with launchctl print gui/$(id -u)/com.nedsnodes.nn-follow-agent-tabs; errors go to \~/.local/state/nn-agents/nn-follow-agent-tabs.log. To restart it: launchctl kickstart -k gui/$(id -u)/com.nedsnodes.nn-follow-agent-tabs. To reopen a tab you closed: open iTerm2 and run tmux attach -t =AGENT-NAME, or ssh -t ned-box 'tmux attach -t =AGENT-NAME'. iTerm2 must be running; the job skips a pass when it isn't.

This page pulls together: NN Agents Roster (who exists), NN Agent Instructions (where instructions belong), NN Project and Agent State\_\_hld (the agent-state doc and restoring an agent), github\_accounts\_and\_tokens\_\_hld §3 (which account each harness uses), and NN Peer Agents\_\_hld and NN Mini-Agent\_\_hld (how agents work together).

## Planned Lifecycle Topics (To Flesh Out `When Promoted to #aspirational or #live`)

- **Creation checklist:** Register in [NN Agents Roster](../../../../../docs/named-agents-roster.md), create `~/NN-worktrees/<worktree-name>` via `git worktree add`, create `<agent>__instructions.md`, bind its GitHub identity (`GH_TOKEN`), and sync its local `.venv/`. Finally, capture a warm-start base: load the agent's always-on prerequisites (its \_\_instructions.md, AGENTS.md, NN Glossary, NN Naming Rules) into a clean session with no task, and record that session's ID as a session-snapshot keyed by a hash of those prerequisite files. Later sessions fork from that snapshot (session-warm-start) instead of reloading from scratch, and any change to a prerequisite changes the hash, so the base is rebuilt. Mechanism and measurements: [NN Warm-Start Cold Readers](../../../PIA/prose_review/cold_read/docs/cold_read__HLD.md).
- **Startup & Remote Control:** Launching the agent in its permanent worktree, setting initial Remote Control name, and verifying `gh api user --jq .login` + `gdocs_whoami`.
- Restart after a machine reboot: A reboot ends every long-lived agent session on that machine, and nothing brings them back (ned-box reboots for automatic Ubuntu updates). Plan: one small script that, for each agent the roster places on this machine, starts its session in \~/NN-worktrees/\<worktree-name\> under its Remote Control name. Because it reads the roster, it needs no record of which sessions were running at shutdown; that tracking is what made the v1 restart-live-seats-at-login helper complex. Run it by hand after a reboot at first. Make it run automatically at login (a systemd user service on ned-box, a launchd agent on the Mac) only if reboots prove frequent enough to be worth it. Build it once NN has long-lived agents running (user, 2026-12-04).
- **Context health & compaction:** When to compact, hand off, or restart a long-lived session without losing durable state.
- **Retirement / renaming:** Archiving instructions, cleaning up `git worktree remove`, and updating [NN Agents Roster](../../../../../docs/named-agents-roster.md).
- Resume daemon and fresh code: named\_agent\_resume\_daemon (one long-running systemd user service per machine) wakes a parked agent when a scratchpad entry is addressed to it. A long-running process keeps the code it started with. Until 2026-12-10 the daemon imported named\_agent\_start, so after NN PR 102 merged it kept starting agents with the code from before that PR: it skipped the GitHub App preparation, and code-review-manager came up on the shared token with no error. The daemon now runs named\_agent\_start as a fresh process for every wake, so each start uses the code on disk. The rule for any long-running NN process: run code that changes as a fresh process, or restart the process after each merge that touches code it imports.
