# NN Named Agent Lifecycle\_\_hld

**Index:** [NN Home](./README.md) *(this doc exports to `docs/named-agent-lifecycle__hld.md`)* · **Owner:** `agent-ops-manager` · **Status:** `#placeholder · #suggest` **Related:** [NN Agents Roster](./named-agents-roster.md) · [NN Directory Structure](./directory-structure.md) · [NN Machine Setup (Mac & ned-box)](./machine-setup.md) · [NN GitHub Identities & Permissions](./github-identities-and-permissions.md)

---

## Scope of This Document

This page owns the operational lifecycle of long-lived named agents: creation, permanent worktree setup, per-task topic branches, Remote Control naming, startup/restart, handoff/compaction, and retirement.

## Lifecycle Design

A roster name marks an area of responsibility, not a session that runs all day. A named agent's session runs while its area has queued work; when the queue is empty, the agent is parked, and what it needs to pick up again lives in its agent-state doc, its worktree and the scratchpad. Each session then starts with a small context aimed at one task, and the number of live sessions (and the memory they hold) follows the work in flight, not the size of the roster.

Why: NN counts cost over days 1 to 999, not today's work. A fresh start is cheap (nn-trial started in 18 seconds for $0.12), while a session kept running re-reads its whole context on every call. Handing off to a fresh session from the agent-state doc beats compacting: in the first restore test, a fresh session reading a 4,509-byte state doc answered in-flight questions as well as the original 530,000-token session ([NN Project and Agent State\_\_hld](./project-and-agent-state__hld.md) §5.1; one-turn recall only). The limit on throughput is serialization, meaning review and testing, so more running agents help only while reviews keep up. Google Docs is Ned's interface to all of it: the roster, each agent-state doc and the scratchpad.

The stages: create runs once; start, hand off, park and resume repeat; retire ends the agent. Terms used below: the state doc is "NN Agent State — NAME" (sections in [NN Project and Agent State\_\_hld](./project-and-agent-state__hld.md) §3); the worktree is \~/NN-worktrees/NAME; the watcher is NN-GDOCS watch SCRATCHPAD-ID --to NAME, running inside the agent's session; the hello is the agent's first scratchpad entry after it starts. Agent-state docs and the scratchpad are Drive-only working docs, so they are named here but not linked.

Other kinds of agent: a mini-agent ([NN Mini-Agent\_\_hld](./mini-agent__hld.md)) lives for one job and has none of these stages. An independent peer ([NN Peer Agents\_\_hld](./peer-agents__hld.md)) needs the same pieces as a named agent (an agent-state doc, a watcher and a way to start its session), so it follows these stages once its harness has a start command.

### Create

What: register the area, check identities, and make the worktree, state doc and instructions file (How to Create a Named Agent, steps 1–5). Why: done once per area; every later stage reuses these. Who: nn-leader or agent-ops-manager, after Ned approves the agent's row in [NN Agents Roster](./named-agents-roster.md). Before: a roster row. After: worktree on detached main with its .venv; state doc and instructions doc in Drive; instructions exported to \~/.config/nn-agents/NAME\_\_instructions.md; no session, watcher or hello yet. Link: How to Create a Named Agent (this page). Status: today, by hand.

### Start

What: launch a session in the worktree with the instructions file; the session checks its identities, reads its state doc, runs the read-only reality check, starts its watcher and posts its hello. Why: every session begins this way; hand off and resume both end in a start. Who: Ned, nn-leader or another agent, with named\_agent\_start. Before: worktree, instructions file and GitHub token file exist, and no tmux session named NAME is running (otherwise the tool reports already\_running and changes nothing). After: tmux session NAME running claude under Remote Control name NAME; watcher running; hello posted. Link: Harness-Specific Steps (this page); src/nn/named\_agents/named\_agent\_start.py. Status: today for claude; agy and codex are open questions.

### Hand Off (Reincarnate)

What: the session rewrites its state doc, and a helper tmux session ends it and starts a fresh one that resumes from the doc. Why: keeps context small without compaction, whose summary is private to one harness and outside NN's control. Who: the agent itself, when its context passes half the window, before a compaction, or when Ned asks. Before: running work finished or recorded; work committed and pushed; state doc rewritten and read back; the launcher's dry run reports already\_running. After: same name, new session; the old watcher stopped and a new one running; a new hello; item 1 of the state doc's First Actions on Waking started. Link: [NN Agent Reincarnation\_\_runbook](./agent-reincarnation__runbook.md). Status: today, by hand; the agent-reincarnator tool in [NN Tools List](./tools-list.md) is #aspirational.

### Park

What: a hand off without the relaunch. The agent rewrites its state doc, posts a park notice, and ends its session; its watcher ends with it. The worktree stays. Why: an idle session holds memory and adds nothing; parking when the queue is empty is the normal end of a burst of work. Who: the agent itself, when its queue is empty and nothing it started is still running; nn-leader may park an idle agent to free memory. Before: no workers still running (their reports reach only the session that started them); work committed and pushed; state doc rewritten and read back, saying what should wake the agent. After: no tmux session NAME and no watcher; a park notice on the scratchpad; worktree kept. Link: none yet; it would reuse steps 1, 2 and 4 of [NN Agent Reincarnation\_\_runbook](./agent-reincarnation__runbook.md), and the named-agent manager row in [NN Tools List](./tools-list.md) lists exit as needed. Status: #aspirational.

### Resume

What: start a parked agent because work arrived for it. It is a start: the start-up steps already read the state doc and the scratchpad tail, so the agent sees the work that woke it. Why: work, not the clock, starts an agent. Who: today, whoever has work for the agent runs named\_agent\_start by hand. Target: a process that notices work addressed to a parked agent and starts it; a parked agent has no watcher of its own to notice. Before: the agent is parked and some queued work names it. After: as for Start. Link: named\_agent\_start today; the named-agent manager row in [NN Tools List](./tools-list.md) lists resume as needed. Status: start by hand works today; automatic resume is #aspirational.

### Retire

What: end the agent: stop its session, remove its worktree and instructions file, trash its docs, and suggest removing its roster row. Why: only when its area of responsibility goes away or merges into another; an agent with no work is parked, not retired. Who: nn-leader or agent-ops-manager, after Ned agrees. Before: no uncommitted changes, unpushed commits or open NAME/\* branches. After: no session or watcher; no worktree or instructions file; docs in the Drive trash; a retirement notice on the scratchpad. Link: How to Retire a Named Agent (this page). Status: today, by hand.

### What Exists Today vs. Target

| Stage | Today | Target |
| --- | --- | --- |
| Create | Steps by hand (this page) | A command that runs the setup steps, including the instructions export (name TBD) #aspirational |
| Start | named\_agent\_start, claude only | The same for agy and codex #aspirational |
| Hand off | Steps by hand ([NN Agent Reincarnation\_\_runbook](./agent-reincarnation__runbook.md)) | agent-reincarnator, plus the session-dialog extractor for searching the previous transcript #aspirational |
| Park | Nothing | Part of the named-agent manager (name TBD) #aspirational |
| Resume | named\_agent\_start by hand | Started automatically when work is addressed to a parked agent #aspirational |
| Retire | Steps by hand (this page) | Part of the named-agent manager #aspirational |

### Open Questions

Open question (#open-question): what is an agent's queue? Scratchpad entries addressed to it, GitHub issues assigned to it, rows in NN User Tasks, or one queue per agent? Park and resume both depend on the answer.

Open question (#open-question): who wakes a parked agent? One process watching the scratchpad for every roster name (the Roster gives ux-manager a dispatcher process), or a per-harness mechanism? [NN Peer Agents\_\_hld](./peer-agents__hld.md) §6 asks the same for Codex.

Open question (#open-question): where is "parked" recorded: a line in the state doc, the roster, or only the absence of a tmux session? A restart after a reboot needs it to start only agents that had work.

Open question (#open-question): how many sessions may run at once on each machine, given memory and the review and testing queue?

Open question (#open-question): should park and hand off be one tool (hand off = park, then resume at once), and is it the agent-reincarnator or the named-agent manager?

Open question (#open-question): how start, park and resume work on agy and codex.

## Worktree & Branching Rules

- **Worktree folder derivation:** Every named agent's permanent worktree folder at `~/NN-worktrees/<agent-name>`
- **Helper agent numbering:** When additional helper agents share an area of responsibility, add a dash and a number after the name (for example code-review-manager-2).
- **Per-task topic branch inside permanent worktree:** Each task starts a new topic branch from `origin/main` inside the agent's permanent worktree (never commit directly on `main`, and no need to create a throwaway worktree per task).
- **Isolation:** Each permanent worktree keeps its own local-disk `.venv/` and its own injected `GH_TOKEN` identity (see [NN Machine Setup (Mac & ned-box)](./machine-setup.md) and [NN GitHub Identities & Permissions](./github-identities-and-permissions.md)).

## How to Create a Named Agent

Tested 2026-12-08 by agy with a throwaway agent (nn-trial on claude): it started in 18 seconds for $0.12 and posted its hello. The fixes from that run are folded in below.

Inputs: AGENT-NAME (its row in NN Agents Roster); HARNESS (claude, agy or codex); GITHUB-ACCOUNT for that harness (NN GitHub Identities & Permissions §4: mac-claude for claude, ubuntu-claude for agy, mac-codex for codex); FOLDER-ID (the shared NN Drive folder) and SCRATCHPAD-ID (NN AGY-Claude Scratchpad), both listed on NN Working Docs. The Google Docs account is the harness name. Below, NN-GDOCS means \~/.local/share/nn-gdocs-venv/bin/nn-gdocs, since nn-gdocs isn't on PATH.

1\. Roster: check that AGENT-NAME has a row in NN Agents Roster. If not, suggest one and wait for Ned.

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

Claude: run uv run --project \~/NN python -m nn.named\_agents.named\_agent\_start AGENT-NAME GITHUB-ACCOUNT (both required; the module is src/nn/named\_agents/named\_agent\_start.py in NN, and \~/NN must be current with git -C \~/NN pull --ff-only). Nobody types anything: the launcher starts a detached tmux session named AGENT-NAME in \~/NN-worktrees/AGENT-NAME, reads GH\_TOKEN from the account's token file, marks the folder trusted in \~/.claude.json and sets IS\_DEMO=1 so no trust or onboarding screen blocks the start, and runs claude --remote-control=AGENT-NAME --name=AGENT-NAME --remote-control-session-name-prefix=AGENT-NAME --append-system-prompt-file \~/.config/nn-agents/AGENT-NAME\_\_instructions.md "Start up as AGENT-NAME." The first prompt is claude's last positional argument, followed by a line saying Ned did not type it (the method old nedsnodes used). Watch with tmux attach -t AGENT-NAME (detach with Ctrl-b d), or open AGENT-NAME in claude.ai Remote Control. Tested 2026-12-08 with nn-trial: started with no screens, logged in as mac-claude, answered its first prompt in 4 seconds. The instructions file becomes a stable, cached prefix. Inside the session, the watcher runs as a background monitor.

agy: to be written with agy (#open-question): how to name the session, load the instructions file, set GH\_TOKEN, and run the watcher (watch --once in a loop).

Codex: to be written (#open-question), together with NN Peer Agents\_\_hld.

This page pulls together: NN Agents Roster (who exists), NN Agent Instructions (where instructions belong), NN Project and Agent State\_\_hld (the agent-state doc and restoring an agent), NN GitHub Identities & Permissions §4 (which account each harness uses), and NN Peer Agents\_\_hld and NN Mini-Agent\_\_hld (how agents work together).

## Planned Lifecycle Topics (To Flesh Out `When Promoted to #aspirational or #live`)

- **Creation checklist:** Register in [NN Agents Roster](./named-agents-roster.md), create `~/NN-worktrees/<worktree-name>` via `git worktree add`, create `<agent>__instructions.md`, bind its GitHub identity (`GH_TOKEN`), and sync its local `.venv/`. Finally, capture a warm-start base: load the agent's always-on prerequisites (its \_\_instructions.md, AGENTS.md, NN Glossary, NN Naming Rules) into a clean session with no task, and record that session's ID as a session-snapshot keyed by a hash of those prerequisite files. Later sessions fork from that snapshot (session-warm-start) instead of reloading from scratch, and any change to a prerequisite changes the hash, so the base is rebuilt. Mechanism and measurements: [NN Warm-Start Cold Readers](./warm-start-cold-readers.md).
- **Startup & Remote Control:** Launching the agent in its permanent worktree, setting initial Remote Control name, and verifying `gh api user --jq .login` + `gdocs_whoami`.
- Restart after a machine reboot: A reboot ends every long-lived agent session on that machine, and nothing brings them back (ned-box reboots for automatic Ubuntu updates). Plan: one small script that, for each agent the roster places on this machine, starts its session in \~/NN-worktrees/\<worktree-name\> under its Remote Control name. Because it reads the roster, it needs no record of which sessions were running at shutdown; that tracking is what made the v1 restart-live-seats-at-login helper complex. Run it by hand after a reboot at first. Make it run automatically at login (a systemd user service on ned-box, a launchd agent on the Mac) only if reboots prove frequent enough to be worth it. Build it once NN has long-lived agents running (Ned, 2026-12-04).
- **Context health & compaction:** When to compact, hand off, or restart a long-lived session without losing durable state.
- **Retirement / renaming:** Archiving instructions, cleaning up `git worktree remove`, and updating [NN Agents Roster](./named-agents-roster.md).
