Owner: maintenance_manager

Parent: [maintenance\_\_AA](../maintenance__AA.md)

To use or change maintenance, read: [maintenance\_\_AA](../maintenance__AA.md) · [file\_restore\_\_runbook](./file_restore__runbook.md) · [maintenance\_manager\_\_runbook](./maintenance_manager__runbook.md)

To change how maintenance itself works (its rules, code or tests), also read: maintenance\_\_contract (Drive only) · [root\_cause](../../../common/docs/root_cause.md) · [tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md)

---

# How NN's Maintenance Is Designed

Read this page to change maintenance, or to review or test its code. [maintenance\_manager\_\_runbook](./maintenance_manager__runbook.md) is for running it.

## 1. How Maintenance Jobs Are Found, Chosen, Paced and Ended

What had to be swept once probably has to be swept regularly. So the set of maintenance jobs needs upkeep of its own.

Find. A one-time sweep or cleanup is the best sign that a job is missing. Whoever does one says at its end what it becomes, in its pull request or, if there is none, in a message to maintenance\_manager:

- a rule in changed\_files\_check, the program that checks agents' files as they make them and commit them. [changed\_files\_check\_\_HLD](../../../tools/changed_files_check/docs/changed_files_check__HLD.md) says which files it checks, and when. Of the three, this is the first choice, because it catches the problem when it is made.
- a regular job, or a line in the weekly or monthly checks that maintenance\_manager does itself. This is only a proposal, so send it to maintenance\_manager even if it is in a pull request.
- nothing, with the reason, such as that the cause is gone

Maintenance also looks for unused things: programs that nobody runs, old files, names that were replaced. maintenance\_manager asks their owner, and nothing is deleted until the owner says that it may go. A design in progress isn't unused, because it is a plan.

Choose. First try to end the problem at its source. Only a problem that has happened, or whose triggering case you can show, gets a job. [maintenance\_\_AA](../maintenance__AA.md), section 7, has the full rule and says who approves a job.

Pace. [maintenance\_\_AA](../maintenance__AA.md), section 6, has the rule. An empty round doubles the wait, and a round with at least one find halves it, within the shortest and the longest wait. So, unless it reaches one of them, a job settles at the pace at which about every second round finds something. Going back to the shortest wait after each find would make a job whose finds are rare run often again each time. maintenance\_manager sets the job's first and shortest wait between two rounds, from what a round costs and how fast the problem comes back.

Start. A job that goes through many items reviews only what is new or changed, and starts as soon as something is due and ned-box is quiet. A weekday would only make a problem wait, and a pass over everything would pay again for items that can't have become wrong. [maintenance\_\_AA](../maintenance__AA.md), section 6, says how. Its batches go slowly, a few items at a time.

End. A job whose pace changes doesn't end after empty rounds: its wait grows to 30 days, at which it costs next to nothing and still notices when the problem comes back. Any other job ends when something that it names has come, such as a number of runs without a find. But maintenance\_manager keeps a job whose problem is rare and would cost much, such as a full disk, however long it finds nothing.

An example: a weekly check counts the throwaway scripts that agents write. When at least 10 agents together write 100 scripts or more of a new kind in a week, one that no earlier count found, maintenance\_manager asks the owner of the tool that should do that work to add it to the tool. The check ends after four weeks without such a kind.

## 2. Why Job Files Are Copied

The job files in \~/.config/systemd/user on ned-box are copies, not links to the repo: if a linked file were moved, its job would stop without a word. Nothing updates a copy by itself. So once a change to a job file is merged, install the file again: the comment at the top of each .service file says how. If the change removes a job, disable its timer and delete its copies. maintenance\_manager's weekly check compares the copies with the repo, and finds those that someone forgot.

## 3. Why a Measurement Waits for a Quiet Moment

A timing taken while ned-box is busy says little about the program that was timed: the run of all tests takes 90 seconds when ned-box is under 32% busy, and 171 to 183 seconds at 70 to 85%. A fixed hour at night doesn't solve this, because agents work at every hour. So run\_when\_ned\_box\_is\_quiet waits until ned-box is quiet, runs the command that it was given, and says how busy other programs kept ned-box meanwhile, because a quiet moment can end while the command runs.

- It waits until ned-box was under 35% busy over the last 5 minutes. 35% is just above the level at which the tests still took 90 seconds. The last 15 seconds must be under 35% too, because the average shows a program that has just started only minutes later. It takes the 5 minutes itself, so it never starts sooner: the averages that sar keeps cover 10 minutes and can be 10 minutes old.
- Waiting for the disk doesn't count as busy, because a processor that waits can do other work.
- It doesn't look at memory: in the records of nine days, ned-box never had less than 38 of its 59 GB available.
- It never waits forever: after a latest time it starts the command anyway, and says so.
- What the command itself used is known from Linux's count for ended child processes. The other way, a systemd scope around the command, gave the same number in a trial, and would need systemd.
- When the command itself fills all processors, as a run of all tests does, others can slow it down and still stay under the limit, because their share of the time doesn't show what they wanted but didn't get. So the report also says how busy ned-box was in all. If that is near 100%, all that others got was taken from the command, so the caller compares their share with a lower limit of its own, such as 10%, and measures again above it.
- There is no queue. Two commands that wait at the same time start together, and each then counts the other as a busy program. A lock would prevent that, but nobody has shown that two wait at once; the log of runs would show it.
- Jobs with many items use it to start ([maintenance\_\_AA](../maintenance__AA.md), section 6). Timeshift, nn-all-tests and jobs that take only seconds don't: they stay at their fixed times.

## 4. What Maintenance Is For

Maintenance finds and fixes what goes wrong between tasks: agents doing something wasteful or wrong, stale state, drifted copies, files that need checking. maintenance\_manager owns it ([agents\_roster](../../../agent_systems/named_agents/agents_roster.md)).

Cleaning up a mess belongs to whoever makes it ([maintenance\_\_AA](../maintenance__AA.md), section 1). A scheduled job is for what that can't cover: checks that must run on a schedule, backups, and leftovers that slip through, such as those of a session that crashed.

## 5. How the Transcript Sweep and the Digest Are Built

The transcript sweep runs in two tiers, because a Fable judge costs $2.77 a run and an hourly judge would be $66/day. The hourly tier is script only, at $0 in model spend. The judge tier isn't automatic: maintenance\_manager judges the flags ([maintenance\_manager\_\_runbook](./maintenance_manager__runbook.md), section 1, which also says who may change what is flagged).

The failed-calls digest sets its own pace (maintenance\_\_contract (Drive only), section 4). An hourly timer starts it, and code looks whether a search is due.

- Only maintenance\_manager can say whether a repeat was worth fixing, so a round that sent new repeats stays open, and the wait as it is, until --judged is run. A round that ran to its end without any closes by itself as empty.
- The model gets only what it hasn't judged in 14 days. If it got every repeat of the last 24 hours in each round, an hourly pace would pay up to 24 times for the same answers.
- It looks back at least 24 hours in each search, and to the last search if that was longer ago, because the two calls of a repeat can be hours apart.
- The signs of recurring problems keep a daily pace of their own, and run also while the digest waits, because their search counts hits per day, and each message about them has to be judged by hand. A sign whose pattern also finds much else has a question, which a cheap model (Sonnet) answers for each hit, for about 10 cents a day in all. Haiku missed 2 or 3 of 19 known cases in a trial, and Sonnet none.

The failed-calls digest's prompt is changed only in its Google Doc, failed\_calls\_digest\_\_prompt (Drive only), which is then exported with plain\_text\_masters\_export and a pull request.

## 6. How the Mac's Files Reach ned-box

ned-box agents need some Mac files, mainly transcripts, and ned-box can't read the Mac's files, so the Mac pushes them. Every minute its launchd job com.nedsnodes.nn-mac-transcripts-push runs mac\_files\_push --apply, which copies them over SSH to \~/.local/state/nn-agents/ on ned-box. Only nedlern can open the copies.

It chooses sessions by folder, not by what is in them. So a copied session can still hold something from outside `NN` that a command in it read. It copies:

- Claude's transcripts from the project folders of \~/NN and \~/NN-worktrees, to mac-transcripts/
- codex sessions whose recorded working folders are all in those two, to mac-codex-sessions/
- named logs, the exported instructions and a status file, mac-status.txt, to mac-state/
- the daily logs of `NN`'s program runs, to mac-state/program\_runs/. Of these it sends only a fixed list of fields, without the programs' arguments.

It leaves out agy's sessions, compressed codex sessions and anything it can't tell is `NN`'s. maintenance\_\_contract (Drive only), section 11, has the exact rules.

identity\_and\_security\_manager must approve each new folder, log or kind of file before the push copies it, and each new folder before ned\_box\_records\_fetch, the nightly copy of ned-box's records to the Mac, does. For the records fetch, folders that tools add to \~/.local/state are approved already, but [maintenance\_\_AA](../maintenance__AA.md), section 5, says what to do about keys, tokens and sign-in files there.

## 7. Low-Priority Work (#aspirational, not yet)

If ned-box is ever really short of CPU or memory, jobs that take only seconds are to wait too: with nice/ionice, and a load and free-memory check before each item.

## 8. What the Pages for Agents That Use It Are For

[maintenance\_\_AA](../maintenance__AA.md) is for every agent except maintenance\_manager, in the middle of its own work. Its goals:

- Every agent knows what the jobs delete, stop or flag.
- A big batch leaves enough of the shared quotas, because using one up stops everyone else's work, code reviews included.
- A failed job reaches its owner through maintenance\_manager, and maintenance\_manager's list of the Mac's jobs stays complete.
- Only a problem whose harm outweighs a job's cost gets a job.
- An agent finds the Mac's files on ned-box, and leaves any new access into the Mac to the `user`, because it changes the access scope.
- No key, token or sign-in file gets into the compressed archives, because compressed archives are never deleted.

[file\_restore\_\_runbook](./file_restore__runbook.md) is for any agent that needs something back, or as it was at a certain time. Its goals:

- The reader goes straight to the quickest place that can hold what was lost.
- A restore never damages the current file or the backups.
- The reader knows how far to trust a copy, because some copies can be wrong in ways that no tar file shows.
- Nobody calls a file lost without saying where they looked and couldn't look.
- No agent asks for Full Disk Access on the Mac, because it would let agents read nearly every file there.
- Restoring the whole system is left to the `user`, because it would overwrite the running system.

## 9. Making All Code Simpler, and Its Names Better

The `user`'s job of 2026-12-30: go over all of `NN`'s code, about 67,000 lines outside tests, in a steady trickle. The passes run since that day, started by hand; a program that runs the whole job, with a stop at its daily budget, and the renaming are `#aspirational`. The state is in \~/.local/state/nn-agents/maintenance\_manager/simpler\_code/PLAN.md on ned-box. [maintenance\_\_AA](../maintenance__AA.md), section 6, has the sizes of the passes and when one is bad.

Why at all. Code that agents write has more syntax than its job needs. Simpler code and clear names help everybody who reads it later, testers included, and each pass gives the tests another chance to find old faults. The gain for a single change is small, perhaps 2 or 3%, so it can't be shown in a small trial; the trials only have to rule out harm.

How a pass goes.

- Claude Opus gets one file and one sentence: write it so that it does exactly the same with about 8% less syntax. In the study before, that cut more than longer instructions did. Syntax is counted in nodes of the syntax tree, not in lines, because lines can be squeezed together.
- The writer sees no tests. Code runs them and shows it only numbers, so that it can't write for the tests.
- Fresh readers compare the result with the file as it was before its first pass, without knowing which is new. The places that they find harder go into the next pass, to be made plain again.
- A tester then looks for an input on which old and new behave differently (the directed pass). Once for a file, when it has been both simplified and renamed, another gets only the new code and looks for anything that is broken (the default pass). As long as the renaming isn't live, that waits, and the simplified file merges after the directed pass alone.
- No existing test is changed or deleted for it, except that a new name also goes into the tests. An old fault that a tester finds stays as it is in this pull request: it goes to the file's owner, who mends it in another. A new lasting test is written only for a proven fault that no test catches, with that mending.
- What costs speed on large inputs is no gain, even if it is simpler.

Names (`#aspirational`).

- A program does each rename, never a model by hand: in the study, a model changed a field in only some places.
- Private names and names that other files use are two separate steps. Fields that a program reads from old logs or state files, and the options and JSON output of commands, count as used elsewhere: they change only together with all their readers, and a reader of files also goes on accepting the old name for as long as files with it are kept. Clearer names in messages and in new fields are welcome.
- A name that was changed once isn't changed again for taste, only if it is wrong.
- A clear name can also do harm: a tester may believe it where the code does something else. So whoever chooses names reports where a name and the code disagree, and a test compares how often testers overlook such faults with old and new names. If that shows clear harm that a warning in the testers' brief doesn't cure, the renaming stops.
- Whether names or simplifying should come first is being tried: 20 files, 10 of each order, drawn by lot. What counts are the syntax saved, the passes thrown away, the faults brought in and what the readers say; an order that is worse in none of them and cheaper stays.

What is done and what is due stands in a table with one row for each file, sorted by path, files.tsv in the same folder: when the file was last simplified and renamed, with a hash of its content, its lines before and now, and the size at which it stopped. A table and not a log, because the question is always about one file. The single passes are in passes.jsonl, only to be counted. A file that isn't done yet, or of which a fifth is new, comes next when somebody changes it for another reason, in a pull request of its own after theirs, so that no review has to tell the two apart.
