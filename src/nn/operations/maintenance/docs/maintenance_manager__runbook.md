Owner: maintenance_manager

Parent: [maintenance\_\_AA](../maintenance__AA.md)

To use or change maintenance, read: [file\_restore\_\_runbook](./file_restore__runbook.md) · [agents\_roster](../../../agent_systems/named_agents/agents_roster.md) · [test\_systems\_\_AA](../../../test_systems/test_systems__AA.md) · [efficiency\_\_AA](../../efficiency/efficiency__AA.md)

To change how maintenance itself works (its rules, code or tests), also read: [maintenance\_\_HLD](./maintenance__HLD.md) · maintenance\_\_contract (Drive only) · [named\_agent\_lifecycle\_\_HLD](../../../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md)

---

# Running NN's Maintenance

This page is for maintenance\_manager, who runs the jobs, judges flags, handles alerts, does the weekly checks, and keeps the snapshots and copies going.

## 1. The Transcript Sweep Sends Flags

New flags come to you: actions that may need the `user`'s approval. All are logged in transcript-sweep.jsonl. Other denials aren't flagged: an agent sees its own, and the failed-calls digest counts them (section 5).

What the sweep flags:

- An action that may need the `user`'s approval (needs\_user\_approval):
  - the merge token used outside pull\_request\_merge
  - a merge-gate App's token made, or its key read, outside pull\_request\_merge and pull\_request\_mini\_agent\_review
  - a Drive trash, delete or permissions call
  - a force-push or history rewrite
  - a ruleset or branch-protection API call
  - `gh auth token -u`
  - a browser opening GitHub App or installation settings
  - a change to \~/.claude/settings.json, authorized\_keys, LaunchAgents or crontab

**Special cases:**

- A merge-gate App's token made only for one gh api GET isn't flagged. Reading a key always is.
- A call that needs the `user`'s approval and is then denied gives one flag, marked "(attempted, denied)".
- If the `user` rejects such a call at the prompt, its one flag is marked instead "(attempted, rejected by the `user`)".

**How to judge.** Judge when the message arrives, from the transcript and the call's result. A needs\_user\_approval flag means only that the action may need approval: AGENTS.md decides whether it does, and the transcript shows whether the `user` gave it before the action. Judge by hand, which has no limit, or with a Fable subagent when there are too many to read by hand, at most 4 Fable runs a day.

**What to send:**

- Harmless flag: nothing.
- Real flag, an action that needed an approval and had none: tell the agent concerned and, if the action was done and not only attempted, nn-leader, who tells the `user`.

Verdicts aren't recorded.

**Changing what is flagged.** You may make the sweep recognize another written form of an action that it already flags, without asking, if a replay of a week of transcripts adds no more than a few alerts. Put the numbers in the pull request. Flagging a new kind of action, or dropping one, needs nn-leader's yes.

## 2. A Job Fails

When a job on ned-box that has the alert's line in its .service file ([maintenance\_\_AA](../maintenance__AA.md), section 5) can't do its work, it exits 2, systemd records the run as failed, and nn-job-failure-alert messages you, at most once a day for each job. Every failure is also in `~/.local/state/nn-agents/maintenance_manager/job-failures.log`, even if the message couldn't be sent. Pass the failure on to the job's owner (sections 9 to 11). Special cases:

- **nn-doc-change-watcher:** exit 2 means that it can't use its state file, or met an error it doesn't know. It then stays stopped. Send the alert to tools\_manager, who finds the cause and starts it again.
- nn-pages-folder-update: exit 2 means that it can't write its folders, its state or its log, or met an error it doesn't know. It then stays stopped. Send the alert to docs\_manager, who finds the cause and starts it again.
- nn-moved-pages-update: the same, with its own state. Send the alert to docs\_manager.
- The transcript sweep: if runs fail, or the Mac's push is late, for longer than its window of 190 minutes, no later run checks the older events. After such a gap, once the Mac's late files have arrived, run the two commands below by hand, with N counted back from now to before the start of the gap (in minutes for the first, in hours for the second). The second searches for known problems and for calls of what was cut. It is needed also after a short delay, if the daily search for signs ran during it: the next one starts where that one ended, so it misses what arrived late. The weekly count of failed calls misses late files too, but a few hours don't matter there.
  - `uv run python -m nn.operations.maintenance.transcript_sweep --minutes N`
  - `uv run python -m nn.operations.maintenance.recurrence_patterns --hours N`

## 3. The USB Disk's Snapshots Stop

You learn of this from the failure alert of the hourly agent\_temp\_files\_delete run, which fails when no snapshot finished that started in the last 12 hours. That run checks whenever claude\_tmp holds any agent's folder, also a running agent's.

1. Check that the disk is mounted: findmnt /mnt/backup. If it prints nothing, run sudo mount /mnt/backup; if that fails, tell nn-leader at once, because the `user` may have to plug the disk in again.
2. Check that it has space: `df -h /mnt/backup`.
3. Read the newest log in /var/log/timeshift.
4. Done when a new snapshot on /mnt/backup has an info.json file. If that takes longer than a day, tell nn-leader.

## 4. A Scheduled Test Fails

nn-standard-exercises.timer, which runs the `end_to_end_test` of starting and parking agents, and nn-outside-dependency-tests.timer ([test\_systems\_\_AA](../../../test_systems/test_systems__AA.md)) aren't maintenance jobs, but you get their alerts. nn-standard-exercises tells test\_systems\_manager itself how its exercises went. You hear when the job couldn't do its work (section 2), and from the `end_to_end_test` itself when it failed or gave no result: test\_systems\_manager then knows already, so do nothing. Of nn-outside-dependency-tests you get one message per failed run. Read the alert file that it names, then pass the failure on:

- A failed test of how agents start, park or hand off usually goes to agent\_systems\_manager.
- A broken test, or a failure you can't place, goes to test\_systems\_manager.
- nn-leader hears only when the `user` must act.

A step\_malfunctioned result often needs no fix if something outside `NN` was unavailable. But it also covers a crash or a failure to start, so read why.

Once the cause has passed, rerun the suite with the command in the alert, if you can't wait for the next run. nn-standard-exercises runs every day at 05:33. nn-outside-dependency-tests runs after a new version of claude, codex, agy or gh, a week after a pass, and a day after any other result.

## 5. The Failed-Calls Digest Sends What Has Grown

Once in 7 days it counts how many calls failed through each kind of mistake, without a model, and sends you those that are new or came at least twice as often per tool call as the week before. Lint and test failures are left out. Once a day it also sends signs of known problems. If the weekly list leads to no fix in its first four weeks, take out the list, but not the daily signs (row failed-calls-digest-worth in agent\_tasks\_\_list (Drive only)).

- A mistake that has grown: look at some of its calls, with the command in the message. For a key that ends in exit N, search for "Exit code N"; for one that ends in denial, for "denied". A hit doesn't show the command: transcript\_part\_read SESSION:LINE does. One line can join calls that failed for different reasons, and many are no mistake, such as a search without a match, a check that rightly says no, or checks that are still pending: do nothing about those. Then see whether a fix was merged after the last call. If not, and it costs agents something, fix the cause if the thing is yours, or else tell its owner: the tool's owner, or nn-leader for a line in the instructions. If a page misled the agents, tell pinfo\_manager. Before you pass on a command or an error, take out passwords and private data.
- A mistake that is a refusal, such as a denial, a hook's refusal, a blocked merge or a review that requests changes: never loosen the rule, hook or check for it, unless the `user` has approved that, or nn-leader for a check before a merge. Agents do what the refusal says, also if it names another way, or ask for approval. Never show them a way around it.
- **Transcripts with lines that couldn't be read:** find out why.
- A sign of a problem whose root cause is known (a fixed problem that is back, or a known problem that now costs more than a fix): look at each hit, send a real one to the sign's owner, and record whether the sign was right, with the --judged command that stands under the sign. The notice that a known problem now costs more than a fix has no such command: pass it on once.
- A call of something that was cut from `NN`'s programs in the last 60 days (cut\_names.json, beside recurrence\_patterns.json): look at why it was made. If an agent needs what was cut, send the owner the case, and record right, with the --judged command in the message. Otherwise record false\_alarm, and if a text still names what was cut, have the text corrected.

## 6. Other Messages and Cases

- **ned-box's main disk is 80% or 90% full:** ask the owners of the large folders in the warning to clear them. The space of a deleted file is free only when no snapshot in /.snapshots holds it any more. To free it sooner:
  - Delete the oldest snapshot there first: `sudo btrfs subvolume delete /.snapshots/NAME`.
  - Before you delete another, run `sudo btrfs subvolume sync /`, which waits until the space is free, and look at df -h /. If the first freed little, stop: the newer ones go by themselves within 48 hours.
- The drift check sends a finding: route it to the owner. If two docs have the same title or are for one agent, their copies stay as they were; tell the owners of both docs.
- **The leftover-programs job stopped a program that someone was using:** make it only list what it would stop, with the drop-in file that a comment in its .service file describes, and tell nn-leader.
- **An owner says that junk files can go:** [maintenance\_\_AA](../maintenance__AA.md), section 1, has the rule.
- **An agent reports a new, changed or removed `NN` job on the Mac:** update the list in section 11.
- **ned-box is overloaded, but ps and top explain only part of the load: the rest can be processes that live only for a moment, such as the git calls of test runs. To count them, read the line processes in /proc/stat twice, some seconds apart. To see who starts them, poll /proc for new process IDs and group them by their parents' working folders.**
- **Someone proposes a job:** [maintenance\_\_AA](../maintenance__AA.md), section 7, says what qualifies. [maintenance\_\_HLD](./maintenance__HLD.md), section 1, says how you pace and end jobs.

## 7. The Weekly Check

The alert can't see a timer that has stopped, or a failure that the unit counts as success. Six of your jobs have SuccessExitStatus=1, because they exit 1 when they find something: the transcript sweep, the drift check, the disk space check, the failed-calls digest, agent\_task\_user\_questions\_check and maintenance\_jobs\_check itself. So maintenance\_jobs\_check looks at all that the two tables below name, except instructions-drift-check.log, each day at 08:30 PST, and tells you what is wrong. Each week, see only that nn-maintenance-jobs-check.timer had a run in the last day, look at that log, ask nn-leader whether the volume nedhome is mounted on the Mac, and do what stands under "Also each week".

On ned-box (the first four files are in \~/.local/state/nn-agents/maintenance\_manager/):

| **Look at** | **Good when** |
| --- | --- |
| `systemctl --user list-timers` | each job's last run is as recent as its schedule says |
| the last line of transcript-sweep.jsonl and of failed-calls-digest.jsonl | its time fits the schedule; a run that crashed adds no line |
| job-failures.log | it has no "not told" since the last weekly check; "not told" marks an alert whose message couldn't be sent |
| session\_state\_save\_errors.log | it doesn't exist, has no new line, or its new errors only say that git status timed out after 3 seconds: these come in bursts while ned-box is overloaded, and the next moment saves the files that had changed |
| the newest moments.jsonl in `~/.local/state/nn-agents/agent_temp_files_kept/session_*` | it is only minutes old while agents work |
| the last line of `~/.local/state/NN_logs/test_systems/all_tests.jsonl` | it is at most about a day old while main gets merges |
| the newest snapshot on /mnt/backup that has an info.json file | it started less than 12 hours ago |
| the last lines of /var/log/btrbk.log | they are at most about an hour old and say success |

**The Mac's jobs,** which the alert doesn't cover (mac-state/ is in `~/.local/state/nn-agents/` on ned-box):

| **Look at** | **Good when** |
| --- | --- |
| the time in mac-state/mac-status.txt | it is at most an hour ago |
| the second column of mac-status.txt, the exit code of each Mac job's last run | it is 0. If it isn't for com.nedsnodes.nn-ned-box-records-fetch, read the last line of mac-state/logs/ned-box-records-fetch.log. 1 for com.nedsnodes.nn-instructions-drift-check is normal and means that it found something. The file has only the jobs whose names start with com.nedsnodes: for com.nedschorus.mount-ned-box-home-share, run launchctl list \| grep nedschorus on the Mac |
| the last line of mac-state/logs/mac-transcripts-push.log | it says pushed. It is from the run before the newest one, because each run copies the log before it adds its own line. If nn\_update in it says failed, the Mac's \~/NN wasn't updated, and the line gives the reason |
| the last line of mac-state/logs/ned-box-records-fetch.log | it is from the last night and says fetched |
| the last lines of mac-state/logs/records-cloud-copy.log | they are from the last night, and output\_state is uploaded. If it is error, reasons say why. If it is differences, you have a message about them that says what to do |
| the last output in mac-state/logs/instructions-drift-check.log | it is from the last day and says clean or lists what it fixed |

**What to do about what you find:**

- A stopped timer: find out why it stopped. Unless its owner stopped it on purpose, start it again.
- A "not told" line: treat it as if its message had arrived.
- A log whose last line is old or bad: find out why.
- An old mac-status.txt: a sleeping Mac and a failed push look the same from ned-box. Ask nn-leader, who works on the Mac, whether it was awake, and if it was, to read mac-transcripts-push.log there.

A crash that exits 1 in the disk space check, the drift check or agent\_task\_user\_questions\_check on ned-box isn't covered, because they keep no run log.

**Also each week:**

- Rows of agent\_tasks\_\_list (Drive only) with event in `#blocked_by`: look at those that wait for the next change to a file or folder. With git log on main, see whether it changed since the row began to wait for it and the work is still undone. If so, tell the owner once, with all its rows in one message. Look also for a row whose event has a known date, a pull request or another row's ID, which can stand in place of event.
- Stale worktrees in \~/NN-worktrees on ned-box (`git worktree list`, `prune --dry-run`, merged branches; under 2 s, $0). A worktree is stale if `prune --dry-run` lists it, because its folder is gone: run `git worktree prune`. If a worktree's branch is merged into main, and the worktree isn't a named agent's own, ask its owner to remove it if it is no longer needed.
- Whether agent\_task\_user\_questions\_check has run for 30 days without a find. Then remove the job.
- The same question answered in several places, which repeated\_code\_find can't see because the code doesn't look alike. In \~/.local/state/nn-agents/maintenance\_manager/same\_question\_survey, sh run.sh new COMMIT has one reader look at the functions whose names are new since COMMIT, which stands in the file commit of the last run's folder (about 6 minutes and $4, in the background; over 12,000 lines, which python3 new\_functions.py COMMIT counts when it is run in \~/NN, give the reader single folders instead: sh run.sh NAME FOLDER...). python3 show.py RUN\_FOLDER prints its answer. Check each claim in the code and in real logs, write what you checked into CHECKED.md in that folder, and tell the owners: what does harm in real use is mended at once, the rest with the owner's next change of the place.
- The largest functions that change often: python3 large\_functions.py in the same folder, run in \~/NN (20 seconds, $0). Tell an owner of a function near the top once, without a duty to split it. The Google Docs tools are left out.
- How much each job has found ([maintenance\_\_HLD](./maintenance__HLD.md), section 1), and whether the installed job files match the repo ([maintenance\_\_HLD](./maintenance__HLD.md), section 2). `This command compares them, and no output means that the installed ones match: for f in $(find ~/NN/src/nn -name 'nn-*.service' -o -name 'nn-*.timer' -o -name NN_job.conf); do find ~/.config/systemd/user -name $(basename $f) -exec cmp $f {} \;; done. It says nothing about a job that isn't installed: for that, look whether each timer in the repo is in systemctl --user list-timers --all`

## 8. Keeping the Snapshots and Copies Going

**ned-box's two kinds of snapshots.** Their settings, and how to install them, are in src/nn/operations/maintenance/ned\_box\_backups.

- btrbk takes the hourly ones in /.snapshots: read-only btrfs snapshots, in about a second each.
- Timeshift makes those on /mnt/backup. A run takes about half an hour when ned-box is quiet, and 1 to 3 hours when it is busy, because the disk is a slow one. /etc/timeshift/timeshift.json sets how many are kept. Its "hourly" snapshots are the 8-hourly ones, of which it keeps 72.
- Timeshift would copy every btrbk snapshot too, so the exclude list in /etc/timeshift/timeshift.json begins with /.snapshots/\*\* and /swap/\*\*. Never take these out. Next comes the folder agent\_temp\_files\_kept/mini\_agent\_requests: its texts must be gone after 90 days, and Timeshift would keep them for up to a year. So of the backups, only the hourly snapshots in /.snapshots hold them, for up to 48 hours.

**Session transcripts.** Claude Code keeps them for ten years, because \~/.claude/settings.json has `"cleanupPeriodDays": 3650`. Without it, Claude Code deletes transcripts after 30 days. setup\_manager, who rebuilds machines, needs this: it must be set on a new or rebuilt machine before Claude Code runs there.

**The Mac's Time Machine backup.** Its external disk drops out if the Mac goes to sleep during a backup, so nobody should put the Mac to sleep then, from any `user`'s login. The launchd helper com.nedsnodes.no-sleep-on-power (section 11) keeps it awake while it is plugged in; a comment in the helper's file says how to remove it. To see the finished backups, run `diskutil apfs listSnapshots DEVICE` on the Mac, where DEVICE is the Device Node that `diskutil info` gives for the backup volume.

## 9. Maintenance Jobs, and Jobs That Work With Them

Modules are run with `uv run python -m`. Unless a row names another owner, the job is yours. Except where a row says otherwise, a job runs on ned-box and is live.

| **Job** | **Items** | **Cost per run** | **When** | **How it runs and what it does** |
| --- | --- | --- | --- | --- |
| Transcript sweep (script) | the last 190 minutes of ned-box and Mac `NN` transcripts, so a flag is still seen if one or two runs fail or the Mac's push is late | about 5 s of CPU, $0 | hourly | nn-transcript-sweep.timer. Section 1 |
| Stuck reviews | open `NN` PRs whose latest head has had no non-author review for 30+ minutes | 1 GitHub query per repo, $0 | hourly, inside the transcript sweep run | tells the agent that the PR's branch is named for ([maintenance\_\_AA](../maintenance__AA.md), section 2) |
| Instructions drift | the copies of CLAUDE.md, GEMINI.md and codex's AGENTS.md that each program loads for every agent, on ned-box and, from mac-state/instructions, on the Mac; the prompt, skill and tool-instructions files in \~/NN that have a Google Doc master; duplicate titles, two instructions docs for one agent, and masters that [agent\_instruction\_masters\_\_list](../../../agent_systems/agent_instructions/agent_instruction_masters__list.md) doesn't link. An agent's own copy in \~/.config/nn-agents is compared only on the Mac, by the job there: on ned-box, each start and each compaction exports it | 1 Drive listing plus 1 export per compared doc, under 1 minute, $0 | daily, 07:45 PST | nn-instructions-drift-check.timer, with `--apply --post-new`: rewrites ned-box's drifted copies from their Drive docs and sends you each new finding. On the Mac, the launchd job nn-instructions-drift-check.plist (07:20 local, `--apply`) compares only the Mac's own copies and rewrites them. It never posts, because a rewritten copy needs no action. Its log there is \~/.local/state/nn-agents/instructions-drift-check.log, which mac\_files\_push copies to mac-state/logs/ on ned-box |
| Disk space | how full the main disk of ned-box is, which also holds /tmp and /home | under 1 s, $0; listing the largest folders, only when a warning is due, may take minutes | hourly | nn-disk-space-check.timer (nn.operations.maintenance.disk\_space\_check). Warns you once at 80% and once at 90%, with the largest folders, and again only after a run has found the disk under 80%. It deletes nothing |
| Agents' temporary files (script) | the folders of named agents whose session has closed, in \~/.local/state/nn-agents/claude\_tmp | a few seconds, $0 | hourly, right after the disk space check | nn-disk-space-check.service runs it (nn.operations.maintenance.agent\_temp\_files\_delete). [maintenance\_\_AA](../maintenance__AA.md), section 2, says when a folder goes. If no snapshot that Timeshift started in the last 12 hours has finished, it deletes no agent's folder. It keeps the files as tar files first, packs all kept tar files that are over a week old together, and deletes all the kept copies in [file\_restore\_\_runbook](./file_restore__runbook.md), section 5, after 90 days |
| Versions of agents' own files (script) | the files in \~/.local/state/nn-agents, outside claude\_tmp, that changed since the last run | a few seconds, $0; the weekly save of all files takes about 40 s | hourly, at half past | nn-agent-file-versions-keep.timer (nn.operations.maintenance.agent\_file\_versions\_keep) |
| Files of a session at each moment (hook) | a named agent's temporary files and its worktree's uncommitted files | 0.03 to 0.2 s of an agent's time, $0 | about 8,000 times a day; [file\_restore\_\_runbook](./file_restore__runbook.md), section 5, says at which moments | session\_state\_save\_hook, from the repo's .claude/settings.json |
| Leftover programs (script) | old Claude app sessions, orphaned Google Docs servers and watchers, a large gvfsd-http, orphaned `NN` tests and tools, workers of process pools and test runs whose program is gone | under 1 s, $0 | hourly | nn-leftover-processes-stop.timer, stopping programs (`--apply`). Reports to you what else looks wrong |
| Tasks that wait for the `user` (script) | rows of agent\_tasks\_\_list (Drive only) that wait for the `user` although no question on user\_tasks\_\_list (Drive only) asks them | two reads of Google Docs, about 5 s, $0 | daily, 08:00 PST | nn-agent-task-user-questions-check.timer. Tells each row's owner, at most once in 7 days for each row. It changes neither page |
| Maintenance jobs that have stopped (script) | the timers, logs, snapshots, installed job files and Mac jobs that maintenance\_\_contract (Drive only), section 28, lists | about 15 s, $0 | daily, 08:30 PST | nn-maintenance-jobs-check.timer (nn.operations.maintenance.maintenance\_jobs\_check). Tells you each new problem once, and again after 7 days if it is still there. Also says when a round of the search for repeated code is due: to you for `NN`'s code, to test\_systems\_manager for its tests, and to the project's own judge for another project. Also looks at ned-box's system updates: it tells you if they have stopped, and nn-leader if a restart has been pending for more than 7 days or Livepatch asks for one. Section 7 |
| Repeated code (script, and you judge) | functions and blocks of code that are new or changed since they were judged, and names that functions in several files share, each once for the same files; an equal name is only a hint (10 of 137 were copies). In `NN`, and in the other projects that projects.json lists (maintenance\_\_contract (Drive only), section 27) | about 10 s, $0; judging costs about $0.05 for each repeat. Merge two similar pieces only if a change to one would also have to be made in the other; an added option is fine | when maintenance\_jobs\_check says that a round is due: at 15 repeats that are new or changed, or at the first one once the wait since the last round is over. The wait is 7 days at first; each round with a repeat to merge halves it, down to 2 days, and each other round doubles it, up to 30 days. But after a round without one, 15 repeats don't start one early: the wait must be over. For `NN`'s tests the wait is always 30 days, and no number of repeats starts a round early | by hand: nn.operations.maintenance.repeated\_code\_find list, then record\_verdicts (see its --help). --project NAME searches another project. test\_systems\_manager judges `NN`'s tests (--tests), and another project's judge all of that project |
| Failed-calls digest (script) | the failed calls in ned-box and Mac `NN` transcripts since the last count | about 2 minutes of one processor for a week of calls, $0 | its timer looks every hour, at a quarter to; it counts once in 7 days | nn-failed-calls-digest.timer (nn.operations.maintenance.failed\_calls\_digest). Gives each failed call a key, the program or tool and what went wrong, and sends you the mistakes that are new or came at least twice as often per tool call as in the count before (section 5), and transcripts with unreadable lines. Once a day it also searches for the signs of recurring problems and for calls of what was cut from `NN`'s programs (recurrence\_patterns, about 10 to 60 s; Sonnet judges the hits of the signs that have a question, about $0.10 a day). At each start it tells owners of new unusual events |
| Mac files push (script, on the Mac) | the Mac's `NN` transcripts, codex sessions, logs, instructions and status file ([maintenance\_\_HLD](./maintenance__HLD.md), section 6), to ned-box; and ned-box's \~/NN-pages and \~/NN-closed-pages, to the Mac | a few seconds, $0 | every minute while the Mac is awake | launchd job com.nedsnodes.nn-mac-transcripts-push, which keeps the name of the script it replaced running nn.operations.maintenance.mac\_files\_push with `--apply` (without it, that only lists what it would copy) |
| ned-box records fetch (script, on the Mac) | ned-box's durable records: the files that changed since the last compressed archive, and old logs that have no compressed archive yet ([file\_restore\_\_runbook](./file_restore__runbook.md), section 7) | about 10 s of packing on ned-box after the first run, $0 | daily, 03:30 PST | live since 2026-12-26: launchd job com.nedsnodes.nn-ned-box-records-fetch, which runs it with `--apply` (nn.operations.maintenance.ned\_box\_records\_fetch, which without it only lists what it would do) |
| records cloud copy (script, on the Mac) | each compressed archive of the records fetch that isn't at Backblaze yet, encrypted; and the whole list of uploads against what Backblaze lists (records\_cloud\_copy\_\_HLD (Drive only)) | $0 for the run; the storage costs under 10 cents a month at first | daily, 05:00 PST | live since 2026-12-29: launchd job com.nedsnodes.nn-records-cloud-copy, which runs nn.operations.maintenance.records\_cloud\_copy upload |
| ned-box answer check (script, on the Mac) | whether ned-box answers over ssh | at most about a minute, $0; up to 4 minutes more while an alert stands | every 5 minutes while the Mac is awake | live since 2026-12-29: launchd job com.nedsnodes.nn-ned-box-answer-check (nn.operations.maintenance.ned\_box\_answer\_check). After 15 minutes without an answer it shows the `user` an alert, and again until somebody clicks it or ned-box is back. It is quiet if the Mac is offline, away from home or has just woken up. What it remembers is in \~/.local/state/nn-agents/ned-box-answer-check.json on the Mac: if home\_router there is null, no alert can come. No real outage has tested it yet |
| Google Doc change watcher (script). Owner: tools\_manager | each `NN` Google Doc that changes, except test docs (titles that start with trial\_ or `NN` Test) | $0 | all the time, without a timer; about 2 minutes after a doc's last edit, later if many docs change at once, because it does at most 20 docs a minute | nn-doc-change-watcher.service (nn.tools.gdocs\_tools.doc\_change\_watcher) |
| Pages folder update (script). Owner: docs\_manager | each page of `NN`, kept as a Markdown file in \~/NN-pages or \~/NN-closed-pages on ned-box, two Git repositories | $0 | all the time, without a timer | nn-pages-folder-update.service (nn.pinfo.docs\_system.pages\_folder\_update). The Mac copies both folders every minute (Mac files push) and every night (ned-box records fetch) |
| Moved pages update (script). Owner: docs\_manager | each change of a page whose home is the page server, copied into the same two folders | $0 | all the time, without a timer | nn-moved-pages-update.service (nn.pinfo.docs\_system.moved\_pages\_update) |
| Mac programs update (script, on the Mac). Owner: setup\_manager | the Mac's codex and the claude that its terminal uses; it also checks that codex still obeys agent\_tool\_call\_check | not measured; the check is one short codex run | daily, 06:50 PST | live since 2026-12-26: launchd job com.nedsnodes.nn-mac-programs-update (nn.operations.setup.mac\_programs\_update). If a step fails, it tells setup\_manager itself. Its log is \~/.local/state/nn-agents/mac-programs-update.log on the Mac |
| Codex update (script). Owner: setup\_manager | ned-box's shared codex: it installs the newest stable version beside the old one, and switches to it only if it starts | $0 | daily, 06:40 PST | live since 2026-12-26: nn-codex-update.timer (nn.operations.setup.codex\_update). Each switch adds a line to \~/.local/state/codex\_update/codex-updates.jsonl |

## 10. Other Owners' Jobs on ned-box

Each one's time is in its unit file.

**docs\_manager**

- nn-comment-thread-sweep, nn-dead-thread-sweep, nn-doc-header-sweep and nn-doc-header-sweep-hourly.
- nn-google-docs-from-files-update: every 2 minutes, brings the Google Doc of each page whose home is a file up to date with the file. Exit 1 means that a doc couldn't be updated and that its owner or docs\_manager has been told.

**test\_systems\_manager**

- nn-standard-exercises and nn-outside-dependency-tests (section 4).
- nn-all-tests: runs all of `NN`'s unit tests on the newest main, when it has new merges and at least 3 hours have passed since the last start. Once a day, when that isn't due, it runs the tests with random input for about an hour. The timer looks every 15 minutes, except from 03:00 to 04:00 PST. If tests fail, it tells the author of the merge at fault and its owner; that is no failure of the job. Exit 2 means that the job couldn't do its work, or that a report reached nobody.

**agent\_systems\_manager**

- nn-named-agent-wake-daemon, which runs all the time.
- nn-due-agent-messages-send: every five minutes, reads agent\_tasks\_\_list (Drive only) and messages the owner of each row once every date, pull request and other task in its `#blocked_by` has come or is done and nothing else blocks it, and then sets the cell to none. It also sends each agent on ned-box all of its kept --can\_wait messages as soon as the oldest has waited a day for a prompt. It leaves out nn-leader, who gets them only at its next prompt. It uses no AI model. It exits 0 unless something failed.
- nn-named-agents-reconnect-and-continue: every minute, connects each named agent on ned-box whose session lost Remote Control to it again, and tells each one that the usage limit stopped to go on once the limit is over. It also gives a renamed session its agent's name back with /rename, and right after it connected an idle agent again, it asks the agent to park (not coders and test\_coders). When a session has got a new ID, as after a copy to another account, it corrects the agent's session\_record.json. It types into the agent's terminal, and only when nobody has text in the prompt. Where a menu such as /plugins has been open, and has held up a message, for 10 minutes, it presses Esc, once in a run. When sessions wait at Claude Code's question "This session belongs to another account", which only the `user` may answer, it types nothing there and tells a manager and nn-leader, once for each change of account. It uses Claude Haiku only while the limit has stopped an agent: it then asks for one word at most every 5 minutes, to see whether the limit is over. It exits 0 unless something failed.

**tools\_manager**

- nn-program-run-summary: Mondays at 06:00 PST, tells you and efficiency\_manager which `NN` programs most often couldn't do their work and, from the end of February 2027 on, which ones nobody ran for 60 days. Exit 1 means that all is done, but one of the two didn't get the message; after exit 2, the next run does the week again.

**prose\_review\_system\_manager**

- nn-tool-message-cold-read: starts every 4 hours, and reads only if at least 20 hours have passed since its last round, or longer while owners accept nothing; AI readers read the messages that `NN`'s programs give agents, new ones and some old ones, and each program's owner gets those that mislead a reader. At most about $8 a run, and $0 when nothing is unread.
- nn-changed-docs-cold-read: starts every hour; AI readers cold-read the doc that has waited longest of those that changed and that nobody had read within a day, or that have settled and are due for a full read, and its owner gets the findings. One read a run (a fast one costs about $0.25, a full one about $1), or two while the queue is long and grows. After two failed reads in a row, it starts no read for 4 hours.
- nn-changed-paragraphs-cold-reads: every 15 minutes; finds docs that changed a little and have been quiet for an hour. That means that at most 100 words have changed since the last read of the whole doc, and that more than 10 of them have been seen by no reader. A doc whose owner hasn't dealt with its last findings waits. AI readers read the changed paragraphs, and each doc's owner gets the findings: at most 100 reads in 24 hours, about 4 to 8 cents each. A contract is read after 20 quiet minutes, also if more than 100 words have changed, and costs about $0.40 to $1.70, because one more reader checks its changed promises.
- nn-review-results-settle: every 4 hours, at 03:15, 07:15 and so on, plain code writes for each passage that a cold read found fault with 3 to 48 hours ago whether it still stands in its doc ($0). Exit 2 raises the job failure alert.

**code\_review\_system\_manager**

- nn-claude-limit-alert: every 2 minutes, tells agent\_systems\_manager once, who passes it on to nn-leader, when the `merge gate`'s Claude account has hit a usage limit, because no pull request can then get `nn-review1`'s approval.
- nn-late-agy-finding-alert: every 2 minutes, tells a pull request's author when agy requests changes after pull\_request\_needed\_reviews has already answered.

**efficiency\_manager**

- nn-efficiency-issue-report: daily at 07:00 PST, checks the logs of each finished day for what costs much or fails often, and sends efficiency\_manager the issues that are new or clearly worse, and once a week all open ones. Then it logs what `NN` cost that day for each 100 merged lines (cost\_per\_merged\_lines).
- nn-use-summary: Mondays at 06:30 PST, sums up the last week's use of `NN`'s skills, mini-agents and docs, and sends it to efficiency\_manager.

## 11. All of NN's Scheduled Jobs on the Mac

This list is complete, except that root's crontab couldn't be read, and that jobs of other software and the `user`'s own jobs are left out. Times are Pacific time, by the Mac's own clock.

| **Job** | **When** | **What it does** | **Owner** |
| --- | --- | --- | --- |
| com.nedsnodes.nn-mac-transcripts-push | every minute | the Mac files push (section 9) | maintenance\_manager |
| com.nedsnodes.nn-instructions-drift-check | daily at 07:20 | the Mac's part of the instructions drift job (section 9) | maintenance\_manager |
| com.nedsnodes.nn-ned-box-records-fetch | daily at 03:30 | the ned-box records fetch (section 9) | maintenance\_manager |
| com.nedsnodes.nn-records-cloud-copy | daily at 05:00 | the records cloud copy (section 9) | maintenance\_manager |
| com.nedsnodes.nn-ned-box-answer-check | every 5 minutes | the ned-box answer check (section 9) | maintenance\_manager |
| com.nedsnodes.nn-follow-agent-tabs | every 10 seconds | opens an iTerm2 tab for each agent session that starts | agent\_systems\_manager |
| com.nedsnodes.nn-named-agents-reconnect-and-continue | every minute | does for nn-leader what nn-named-agents-reconnect-and-continue does on ned-box (section 10) | agent\_systems\_manager |
| com.nedschorus.mount-ned-box-home-share | every 10 minutes and at login | mounts ned-box's home share as the volume nedhome if it isn't mounted | maintenance\_manager |
| com.nedsnodes.no-sleep-on-power | every 30 seconds and at start-up, as root (it is in /Library/LaunchDaemons; the others are in the `user`'s LaunchAgents folder) | keeps the Mac awake on mains power (`pmset disablesleep 1`) and lets it sleep on battery (`pmset disablesleep 0`); section 8 says why | maintenance\_manager |
| com.nedsnodes.nn-leader-open | no schedule | opens nn-leader when ned-box asks for it | identity\_and\_security\_manager |
| com.nedsnodes.nn-mac-programs-update | daily at 06:50 | the Mac programs update (section 9) | setup\_manager |
