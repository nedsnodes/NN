Index: [NN Home](./README.md) · Owner: maintenance-manager · Status: #placeholder · #edit · #last-edit: 2026-12-08

Related: [NN Agents Roster](./named-agents-roster.md) · [NN Test Systems\_\_hld](./test-systems__hld.md) · [NN Token and Context Efficiency\_\_hld](./token-and-context-efficiency__hld.md) · [NN Named Agent Lifecycle\_\_hld](./named-agent-lifecycle__hld.md)

---

## 1. Why

Maintenance finds and fixes what goes wrong between tasks: agents doing something wasteful or wrong, stale state, drifted copies, files that need checking. maintenance-manager owns it (NN Agents Roster: "NN regular maintenance systems, from both scheduled (hourly-monthly) and rate limited. Includes backups and restores.").

Ned, 2026-12-08: "dispatch a Fable subagent to check the last 60 minutes of Nedbox and Mac JSON-Ls to see if there's any stupid stuff happening that we need to fix or repair or be aware of at least. ... if we find anything, we may need to start adding hourly maintenance to keep checking stuff like that."

## 2. Rate-Limited Maintenance (the default shape)

Ned, 2026-12-08: "What seems to work best is a rate-limited maintenance ... instead of ... doing something, say, once a day or once a week, you say, do it, if there's 100 files, do them once every 5 minutes or once every 2 hours, depending on ... when you want to get the maintenance cycle done with. So something could take a month if you do it slowly, or an hour if you do it quickly, or there's only one of them. And generally things obviously better to fix things sooner rather than later. But, if there's 300 files to check and each check takes 20 minutes, then I don't recommend trying to do them all at once. Better to spread things out."

So each maintenance job names: the items it covers (a list it can enumerate), the cost per item (time and $), a target cycle (how soon every item must have been checked once), and from those its rate: one item every (cycle ÷ items). A new or changed item jumps the queue. Each job keeps a cursor so it resumes where it stopped, and it stays under the $20/day recurring-spend line (use daily\_spend\_cap once NN PR "Merge, export and spend gates" merges).

## 3. Thresholds (to fill in)

When a finding becomes a job: maintenance-manager proposes the threshold here, priced over the project's remaining days (NN-cost 2-Condition Guard Rule). Starting rule: a problem seen at least twice in a day, or once if it costs more than $1 or risks lost work, gets a job.

## 4. Access to the Mac

ned-box agents need a few Mac files, mainly transcripts. Today the Mac pushes them: a launchd job (com.nedsnodes.nn-mac-transcripts-push, every 10 minutes) rsyncs the Mac's NN transcript folders (\~/.claude/projects/-Users-USER-NN\*) to ned-box \~/.local/state/nn-agents/mac-transcripts/. ned-box gets no new access to the Mac. The old project's forced-command SSH key into the Mac still exists; widening it would be an access-scope change, which is Ned's call. Mac-side helpers belong to mac-manager once it exists.

## 5. Low-Priority Work (#aspirational, not yet)

Ned, 2026-12-08: "at some point ... we'll need to add ... essentially low priority maintenance stuff, which only runs when there's CPU available and memory available." Design later: nice/ionice and a load and free-memory check before each item.

## 6. Jobs

| **Job** | **Items** | **Cost per item** | **Cycle** | **Rate** | **Status** |
| --- | --- | --- | --- | --- | --- |
| Transcript sweep | the last hour of ned-box and Mac NN transcripts | to measure | hourly | 1 run per hour | first manual run 2026-12-08 |
