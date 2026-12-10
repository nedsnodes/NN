Index: [NN Home](./README.md) · Owner: maintenance-manager · Status: #live · #edit · #last-edit: 2026-12-10

Related: [NN Agents Roster](./named-agents-roster.md) · [NN Test Systems\_\_hld](./test-systems__hld.md) · [NN Token and Context Efficiency\_\_hld](./token-and-context-efficiency__hld.md) · [NN Named Agent Lifecycle\_\_hld](./named-agent-lifecycle__hld.md)

---

## 1. Why

Maintenance finds and fixes what goes wrong between tasks: agents doing something wasteful or wrong, stale state, drifted copies, files that need checking. maintenance-manager owns it (NN Agents Roster: "NN regular maintenance systems, from both scheduled (hourly-monthly) and rate limited. Includes backups and restores.").

The user, 2026-12-08: "dispatch a Fable subagent to check the last 60 minutes of Nedbox and Mac JSON-Ls to see if there's any stupid stuff happening that we need to fix or repair or be aware of at least. ... if we find anything, we may need to start adding hourly maintenance to keep checking stuff like that."

## 2. Rate-Limited Maintenance (the default shape)

The user, 2026-12-08: "What seems to work best is a rate-limited maintenance ... instead of ... doing something, say, once a day or once a week, you say, do it, if there's 100 files, do them once every 5 minutes or once every 2 hours, depending on ... when you want to get the maintenance cycle done with. So something could take a month if you do it slowly, or an hour if you do it quickly, or there's only one of them. And generally things obviously better to fix things sooner rather than later. But, if there's 300 files to check and each check takes 20 minutes, then I don't recommend trying to do them all at once. Better to spread things out."

So each maintenance job names: the items it covers (a list it can enumerate), the cost per item (time and $), a target cycle (how soon every item must have been checked once), and from those its rate: one item every (cycle ÷ items). A new or changed item jumps the queue. Each job keeps a cursor so it resumes where it stopped, and it is priced in $/day. There is no spend stop for now (the user, 2026-12-10: "at this point the cost is irrelevant. It's only when we're fully up to scale where the cost is going to make any difference"); nn.costs.daily\_spend\_cap is a runaway-loop guard that alerts nn-leader, not a stop.

## 3. Thresholds (to fill in)

When a finding becomes a job: maintenance-manager proposes the threshold here, priced over the project's remaining days (NN-cost 2-Condition Guard Rule). Starting rule: a problem seen at least twice in a day, or once if it costs more than $1 or risks lost work, gets a job.

The transcript sweep runs in two tiers, because a Fable judge costs $2.77 a run and an hourly judge would be $66/day. The hourly tier is script only, at $0 in model spend. It flags any of these: a hard-stop pattern (the merge token used outside pull\_request\_merge; a Drive trash, delete or permissions call; a force-push; a branch -D or worktree remove --force; a change to \~/.claude/settings.json, authorized\_keys, LaunchAgents or crontab), a permission denial, a masked tool error ("Error executing tool"), or a single turn that caches over 100K tokens and outputs under 300. The judge tier calls Fable only when the hourly tier flags a hard-stop item or a denial not seen in the last judged run, at most 4 runs a day.

The failed-calls digest covers every failed tool call, not only the flagged kinds. A repeat is the same mistake made 2 or more times in a day, or by 2 or more agents. Lint, test and permission-denial failures are counted but never reported, since the edit loop and the sweep already cover them. A repeat is reported once, and again only if it is still happening 14 days later. maintenance-manager forwards each repeat to its owner: a tool fix goes to the tool's owner, and an instructions line goes to nn-leader.

## 4. Access to the Mac

ned-box agents need a few Mac files, mainly transcripts. Today the Mac pushes them: a launchd job (com.nedsnodes.nn-mac-transcripts-push, every 10 minutes) rsyncs the Mac's NN transcript folders (\~/.claude/projects/-Users-USER-NN\*) to ned-box \~/.local/state/nn-agents/mac-transcripts/. ned-box gets no new access to the Mac. Any new access from ned-box into the Mac is an access-scope change, which is the user's call. Mac-side helpers belong to mac-manager once it exists.

Other Mac files that ned-box maintenance needs, each read-only, small and secret-free: (1) the exported instructions, \~/.config/nn-agents/\*\_\_instructions.md, for the drift check; (2) the lifecycle logs, \~/.local/state/nn-agents/\*.log (park, reincarnate, resume), to confirm a hand-off ended with launcher exit 0; (3) a status file the push script writes on each run, holding the Mac \~/NN HEAD, the launchctl list lines for com.nedsnodes.\*, and a SHA-256 of \~/.claude/settings.json (so the sweep sees a change without copying the file, whose env block could one day hold a secret). The smallest change is three more rsync sources in the existing push script, into \~/.local/state/nn-agents/mac-state/ on ned-box, using the same SSH direction and key. ned-box still gets no access into the Mac.

## 5. Low-Priority Work (#aspirational, not yet)

The user, 2026-12-08: "at some point ... we'll need to add ... essentially low priority maintenance stuff, which only runs when there's CPU available and memory available." Design later: nice/ionice and a load and free-memory check before each item.

## 6. Jobs

| **Job** | **Items** | **Cost per item** | **Cycle** | **Rate** | **Status** |
| --- | --- | --- | --- | --- | --- |
| Transcript sweep (script; Fable judge only on new hard-stop or denial flags, at most 4 runs a day, $2.77 each) | the last hour of ned-box and Mac NN transcripts | about 5 s of CPU, $0 | hourly | 1 run per hour | live: nn-transcript-sweep.timer on ned-box since 2026-12-08 19:39 PST (NN PRs 50, 62) |
| Instructions drift | each NN \[LABEL — \]NAME\_\_instructions doc and its \~/.config/nn-agents export (ned-box), plus mac-state/instructions (Mac); tool-level CLAUDE.md, GEMINI.md and codex AGENTS.md copies; both repos' plain-text masters; AGENTS.md and skills in every \~/NN-worktrees/\* worktree against main; orphan copies, unmapped docs and duplicate titles | 1 Drive listing plus 1 export per doc and a git fetch per repo, about 1 minute, $0 | daily | 1 run per day, 07:45 PST | live: nn-instructions-drift-check.timer on ned-box since 2026-12-10 15:11 PST (NN PRs 66, 105). It runs with --apply --post-new: rewrites ned-box copies and posts each new finding to maintenance-manager, which routes it to the owner. Worktrees are reported, never rewritten. Mac mode (the Mac rewrites its own copies from Drive) is next |
| Disk space | ned-box home, \~/.claude/projects, \~/archive | under 5 s, $0 | weekly; warn under 100 GB free | 1 run per week | manual weekly check by maintenance-manager (a tool isn't worth building at this growth rate); 592 GB free 2026-12-08 |
| Stale worktrees | \~/NN-worktrees on ned-box (git worktree list, prune --dry-run, merged branches) | under 2 s, $0 | weekly | 1 run per week | manual weekly check by maintenance-manager; none stale 2026-12-08 |
| Stuck reviews | open NN and nn-gdocs PRs whose latest head has had no non-author review for 30+ minutes | 1 GitHub query per repo, $0 | hourly, inside the transcript sweep run | 1 run per hour | live in the hourly sweep run (NN PR 67) |
| Failed-calls digest (script groups and signs every is\_error call; a Haiku mini-agent names the repeats and suggests a tool or instructions fix; posts only new repeats to maintenance-manager and efficiency-manager) | the last 24 hours of ned-box and Mac NN transcripts | about 1 minute, about $0.01 to $0.02 (Haiku) | daily | 1 run per day, 07:30 PST | live: nn-failed-calls-digest.timer on ned-box since 2026-12-09 16:45 PST (NN PR 76; uv run python -m nn.maintenance.failed\_calls\_digest). First real run 2026-12-09: 104 failed calls out of 4,944, 11 repeats, forwarded |
