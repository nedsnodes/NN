# NN Named Agents Lifecycle

**Index:** [NN Home](./README.md) *(this doc exports to `docs/named-agents-lifecycle.md`)* · **Owner:** `agent-ops-expertagent-ops-manager` · **Status:** `#placeholder · #suggest` **Related:** [NN Agents Roster](./named-agents-roster.md) · [NN Directory Structure](./directory-structure.md) · [NN Machine Setup (Mac & ned-box)](./machine-setup.md) · [NN GitHub Identities & Permissions](./github-identities-and-permissions.md)

---

## Scope of This Document

This page owns the operational lifecycle of long-lived named agents: creation, permanent worktree setup, per-task topic branches, Remote Control naming, startup/restart, handoff/compaction, and retirement.

## Worktree & Branching Rules

- **Worktree folder derivation:** Every named agent's permanent worktree folder at `~/NN-worktrees/<agent-name>`   
- **Helper agent numbering:** When additional helper agents share an area of responsibility, add a dash and a number after the name (for example code-review-manager-2).  
- **Per-task topic branch inside permanent worktree:** Each task starts a new topic branch from `origin/main` inside the agent's permanent worktree (never commit directly on `main`, and no need to create a throwaway worktree per task).  
- **Isolation:** Each permanent worktree keeps its own local-disk `.venv/` and its own injected `GH_TOKEN` identity (see [NN Machine Setup (Mac & ned-box)](./machine-setup.md) and [NN GitHub Identities & Permissions](./github-identities-and-permissions.md)).

## How to Create a Named Agent

Tested 2026-12-08 by agy with a throwaway agent (nn-trial on claude): it started in 18 seconds for \$0.12 and posted its hello. The fixes from that run are folded in below.  
Inputs: AGENT-NAME (its row in NN Agents Roster); HARNESS (claude, agy or codex); GITHUB-ACCOUNT for that harness (NN GitHub Identities & Permissions §4: mac-claude for claude, ubuntu-claude for agy, mac-codex for codex); FOLDER-ID (the shared NN Drive folder) and SCRATCHPAD-ID (NN AGY-Claude Scratchpad), both listed on NN Working Docs. The Google Docs account is the harness name. Below, NN-GDOCS means ~/.local/share/nn-gdocs-venv/bin/nn-gdocs, since nn-gdocs isn't on PATH.  
1\. Roster: check that AGENT-NAME has a row in NN Agents Roster. If not, suggest one and wait for Ned.  
2\. Identities: check that GH_TOKEN="\$(head -c 400 ~/.config/nedsnodes/GITHUB-ACCOUNT.token)" gh api user --jq .login prints GITHUB-ACCOUNT, and that NN-GDOCS --account HARNESS list-folder FOLDER-ID works. Do this first: every later step needs both.  
3\. Worktree: git -C ~/NN fetch origin; git -C ~/NN worktree add --detach ~/NN-worktrees/AGENT-NAME origin/main; then (cd ~/NN-worktrees/AGENT-NAME && uv sync). The permanent worktree sits on main, detached; each task creates its own branch, AGENT-NAME/TASK.  
4\. Agent-state doc: write it as Markdown, with a freshness line and the seven sections of NN Project and Agent State HLD §3, then run NN-GDOCS --account HARNESS create --title "NN Agent State — AGENT-NAME" --folder FOLDER-ID --from-md STATE-FILE. Without --folder, the doc lands in the account's private My Drive. Write placeholders in capitals, because Markdown import drops anything in angle brackets. Add its row to NN Working Docs.  
5\. Instructions: create "NN AGENT-NAME Instructions" (#placeholder) the same way, at most one page, because it is loaded on every call. It holds the agent's Role and What It Owns (from the Roster), its Start-Up Steps (step 6), how it coordinates, and pointers to where the rules live (AGENTS.md and the docs, never copies). It states the concrete IDs the agent needs: its agent-state doc, SCRATCHPAD-ID, and the repos nedsnodes/NN and nedsnodes/nn-gdocs. Export it outside the repo, so its Drive IDs never reach Git: NN-GDOCS --account HARNESS export DOC-ID -o ~/.config/nn-agents/AGENT-NAME__instructions.md. Re-export after every edit to the doc. Google's Markdown export backslash-escapes characters in commands (\--to, \~/), which an agent may copy literally, so strip those escapes after exporting. Found while creating nn-leader; the strip belongs in a small export option.  
6\. Start: run the harness's start command (Harness-Specific Steps below), which sends "Start up as AGENT-NAME." as the first prompt. The agent then: checks its identities (gh api user --jq .login and gdocs_whoami); reads its agent-state doc; runs the read-only reality check (gh pr list --repo nedsnodes/NN, the same for nedsnodes/nn-gdocs, git worktree list, and the tail of the scratchpad); starts its watcher in the background (NN-GDOCS --account HARNESS watch SCRATCHPAD-ID --to AGENT-NAME --interval 60); and posts a hello addressed to whoever created it, headed [YYYY-MM-DD HH:MM PST — AGENT-NAME → CREATOR].  
7\. Verify: another agent posts an entry addressed to AGENT-NAME; the new agent must wake and answer within about two minutes.  
Identity notes: GH_TOKEN controls git push only because ~/.gitconfig routes github.com credentials through gh auth git-credential (HTTPS); it doesn't set git's author name or email. The Google Docs identity comes from the harness's MCP configuration, so it is shared by every named agent on that harness.

## How to Retire a Named Agent

1\. Check its worktree for uncommitted changes, unpushed commits and open AGENT-NAME/\* branches. Finish, hand off or close them first.  
2\. Post a retirement notice on the scratchpad, then stop the agent's session and its watcher. Never remove a worktree a live session is using.  
3\. git -C ~/NN worktree remove ~/NN-worktrees/AGENT-NAME, and delete ~/.config/nn-agents/AGENT-NAME__instructions.md.  
4\. Remove its row from NN Working Docs, move its instructions and agent-state docs to the Drive trash (they stay recoverable for 30 days), and suggest removing its Roster row.

### Harness-Specific Steps

Claude: run uv run --project ~/NN python -m nn.named_agents.named_agent_start AGENT-NAME GITHUB-ACCOUNT (both required; the module is src/nn/named_agents/named_agent_start.py in NN, and ~/NN must be current with git -C ~/NN pull --ff-only). Nobody types anything: the launcher starts a detached tmux session named AGENT-NAME in ~/NN-worktrees/AGENT-NAME, reads GH_TOKEN from the account's token file, marks the folder trusted in ~/.claude.json and sets IS_DEMO=1 so no trust or onboarding screen blocks the start, and runs claude --remote-control=AGENT-NAME --name=AGENT-NAME --remote-control-session-name-prefix=AGENT-NAME --append-system-prompt-file ~/.config/nn-agents/AGENT-NAME__instructions.md "Start up as AGENT-NAME." The first prompt is claude's last positional argument, followed by a line saying Ned did not type it (the method old nedsnodes used). Watch with tmux attach -t AGENT-NAME (detach with Ctrl-b d), or open AGENT-NAME in claude.ai Remote Control. Tested 2026-12-08 with nn-trial: started with no screens, logged in as mac-claude, answered its first prompt in 4 seconds. The instructions file becomes a stable, cached prefix. Inside the session, the watcher runs as a background monitor.  
agy: to be written with agy (#open-question): how to name the session, load the instructions file, set GH_TOKEN, and run the watcher (watch --once in a loop).  
Codex: to be written (#open-question), together with NN Peer Agents HLD.  
This page pulls together: NN Agents Roster (who exists), NN Agent Instructions (where instructions belong), NN Project and Agent State HLD (the agent-state doc and restoring an agent), NN GitHub Identities & Permissions §4 (which account each harness uses), and NN Peer Agents HLD and NN Mini-Agent HLD (how agents work together).

## Planned Lifecycle Topics (To Flesh Out `When Promoted to #aspirational or #live`)

- **Creation checklist:** Register in [NN Agents Roster](./named-agents-roster.md), create `~/NN-worktrees/<worktree-name>` via `git worktree add`, create `<agent>__instructions.md`, bind its GitHub identity (`GH_TOKEN`), and sync its local `.venv/`. [then do some more stuff so we can warm load it in the future, if its prerequisites have not changed.]Finally, capture a warm-start base: load the agent's always-on prerequisites (its __instructions.md, AGENTS.md, NN Glossary, NN Naming Rules) into a clean session with no task, and record that session's ID as a session-snapshot keyed by a hash of those prerequisite files. Later sessions fork from that snapshot (session-warm-start) instead of reloading from scratch, and any change to a prerequisite changes the hash, so the base is rebuilt. Mechanism and measurements: [NN Warm-Start Cold Readers](./warm-start-cold-readers.md).  
- **Startup & Remote Control:** Launching the agent in its permanent worktree, setting initial Remote Control name, and verifying `gh api user --jq .login` + `gdocs_whoami`.  
- Restart after a machine reboot: A reboot ends every long-lived agent session on that machine, and nothing brings them back (ned-box reboots for automatic Ubuntu updates). Plan: one small script that, for each agent the roster places on this machine, starts its session in ~/NN-worktrees/\<worktree-name\> under its Remote Control name. Because it reads the roster, it needs no record of which sessions were running at shutdown; that tracking is what made the v1 restart-live-seats-at-login helper complex. Run it by hand after a reboot at first. Make it run automatically at login (a systemd user service on ned-box, a launchd agent on the Mac) only if reboots prove frequent enough to be worth it. Build it once NN has long-lived agents running (Ned, 2026-12-04).  
- **Context health & compaction:** When to compact, hand off, or restart a long-lived session without losing durable state.  
- **Retirement / renaming:** Archiving instructions, cleaning up `git worktree remove`, and updating [NN Agents Roster](./named-agents-roster.md).
