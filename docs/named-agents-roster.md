# NN Long-Lived Agent Names (Roster)

Index: [NN Home](./README.md)  
**Status:** Draft roster for NN 2.0 (kept separate from overviews and lifecycle procedures so agent names can be added, renamed, or retired without touching standing procedures). **Parent Doc:** [NN directory structure](./directory-structure.md) **Reference (Old Seat Model):** [nedsnodes-agent-seat-model.md](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-agent-seat-model.md)

---

## How This Roster Works

- **Initial Remote Control Name \= Worktree Folder Name:** The name an agent is first created with sets its permanent worktree folder under `~/NN-worktrees/<initial-name>`.  
- **Display Name Can Change:** Updating a display name updates the row below without moving the worktree folder.  
- **Grouping Rule (from old NedsNodes):** Group work by **shared context, not workload** — *"does doing the first task make the agent smarter about the second?"* Idle agents are cheap; never merge unrelated subjects into one agent.  
- **Note on Old NedsNodes:** The old repo intentionally kept **no static roster in git** (`~/agents/<seat>` directories on each machine were the live roster, and each seat's untracked `CLAUDE.local.md` stated what it owned). The candidate list below was reconstructed from scheduled jobs, hooks, scripts, and wiki references in `nedsnodes/nedsnodes`.

---

## 1\. Active NN 2.0 Long-Lived Agents

*(Empty until we decide which seats to carry over or create for NN 2.0 — move rows up from Section 2 as we activate them.)*

| Initial Remote Control Name (Worktree Folder) | Current Display Name | Owns / Subject Area | Machine | Status |
| :---- | :---- | :---- | :---- | :---- |
| *(TBD)* | *(TBD)* | *(TBD)* | *(TBD)* | Planned |

---

## 2\. Candidate Fleet from Old NedsNodes

These named agent-seats were active, scheduled, or referenced in `nedsnodes/nedsnodes`. Let's decide for each whether to **Keep**, **Merge**, **Rename**, or **Retire** in NN 2.0:

| Old Seat Name | What It Owned in Old NedsNodes | Primary Evidence in Old Repo | NN 2.0 Decision |
| :---- | :---- | :---- | :---- |
| `merge-lane-1` | PR review management (tie-order reviewer assignee \#1) | `merge-lane-open-prs-watch-and-reviewer-assign.py` | TBD |
| `merge-lane-2` | Merges every reviewed PR into `main` (GitHub identity `ned-review-merge`); owns PR watcher & provisional GHI auto-merge jobs | `CLAUDE.md`, `scheduled-jobs-on-each-machine.json` | TBD |
| `merge-lane-3` | PR review management (tie-order reviewer assignee \#2) | `merge-lane-open-prs-watch-and-reviewer-assign.py` | TBD |
| `MD-skills` | Repo layout rationalization PRs (moving misplaced/misnamed files), `clean-worktrees`, snapshot-owner check | `nedsnodes-file-naming-and-location-standards.md`, `scheduled-jobs-on-each-machine.json` | TBD |
| `MD-skills-2` | Terminal capture retention cleanup (\>7 days), weekly reminder-cooldown advice alerts | `scheduled-jobs-on-each-machine.json` | TBD |
| `fleet-restart-at-login` | Crash-watcher (`handoff-agent-crash-watcher`), crash repair tasks, nightly shared-DB backups & copy to Mac | `scheduled-jobs-on-each-machine.json`, `nedsnodes-glossary.md` | TBD |
| `reboot-test` | Fallback seat for unowned `user-alerts`; full scheduled test runs on `main`, transcript mirroring, idle-seat sweep, weekly hook-rule audit | `scheduled-jobs-on-each-machine.json`, `nedsnodes-glossary.md` | TBD |
| `prime-intellect` | Standing user-rulings ingestion & hook anchor indexing; exited session temp-folder cleanup | `scheduled-jobs-on-each-machine.json` | TBD |
| `ned-box-helper` | Log-store session dialogs refresh; daily cold-read credential-leak audit | `scheduled-jobs-on-each-machine.json` | TBD |
| `cold-read-research` | Cold-read research, hooks authoring, remote-control reconnect watcher | `scheduled-jobs-on-each-machine.json` | TBD |
| `cold-read-improvement` | Cold-read fast-read finding outcomes tracking & improvement | `scheduled-jobs-on-each-machine.json` | TBD |
| `pr-review-maintenance-findings-batch-fix-agent` | Batch-fixing non-blocking PR maintenance findings; timeshift snapshot list | `scheduled-jobs-on-each-machine.json` | TBD |
| `agent-instructions-editor` | Keeping architecture overviews synced with code; walk-me-through rules | `nedsnodes-handoff-architecture-overview.md` | TBD |

---

## 3\. Separate Categories (Not Standard Agent-Seats in Old NedsNodes)

### Guide-Agents (Stateless / Knowledge-Only Agents, No Seat-Brief or Handoff)

| Name | Role |
| :---- | :---- |
| `ghi-guide` | Answers questions about GitHub Issues (queried via `scripts/ghi-guide-ask.py`) |
| `ruling-guide` | Stores standing user rulings and checks walk items against them |

### Historical / Example Seat Names Seen in Repo Comments & Docs

- `new-vp`, `merge-lane-backlog`, `identity-probe`, `choirmaster`, `prof`

### GitHub & Machine Identities (Account-Level, Not Seat-Level)

| Identity | Used By |
| :---- | :---- |
| `nedlern` | Human owner |
| `ned-review-merge` | `merge-lane-2` (merges to `main`) |
| `ned-git-gatekeeper` | `main-gatekeeper` (planned sole `main` pusher) |
| `mac-claude` | Mac agent-seats \+ independent reviewer for `merge-lane-2` PRs |
| `ubuntu-claude` | `ned-box` seats other than `merge-lane-2` |
| `mac-codex` / `ubuntu-codex` | Codex review cells on Mac / `ned-box` |
| `agy / claude / codex (account handles)` | Per-agent Google Docs identities (Antigravity, Claude Code, Codex) |

