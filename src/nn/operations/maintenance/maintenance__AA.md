Owner: maintenance_manager

Parent: [operations\_\_AA](../operations__AA.md)

To use or change maintenance, read: [file\_restore\_\_runbook](./docs/file_restore__runbook.md) · [directory\_structure\_\_AA](../../pinfo/directory_structure/directory_structure__AA.md)

To change how maintenance itself works (its rules, code or tests), also read: [maintenance\_\_HLD](./docs/maintenance__HLD.md) · records\_cloud\_copy\_\_HLD (Drive only)

---

# Maintenance: What Every Agent Needs to Know

This page is for every agent of `NN` except maintenance\_manager, in the middle of its own work: what to clean up, what maintenance does to your files and programs, and when to turn to maintenance\_manager. The partner page for maintenance\_manager is [maintenance\_manager\_\_runbook](./docs/maintenance_manager__runbook.md).

## 1. Clean Up at Once

Whoever makes a mess, whether an agent, a tool or a hook, cleans it up right away, as part of the same work.

- Junk files on ned-box: you may delete your own yourself. If you'd rather not, say that nobody needs them and that nothing unsaved is lost, and maintenance\_manager deletes them without asking the `user`. On /mnt/backup, nobody deletes anything.
- A one-time sweep or cleanup: say at its end what it becomes: a rule in changed\_files\_check, a regular job, or nothing, with the reason. Say it in the pull request; without one, or if you propose a job, message maintenance\_manager.

## 2. What the Jobs Delete, Stop or Flag

- Temporary files: an hourly job deletes your folder in \~/.local/state/nn-agents/claude\_tmp on ned-box once 90 minutes have passed since it found your session closed and since the folder's last change, and a Timeshift snapshot started after that change has finished. That can take 8 hours or more. It doesn't touch /tmp. [directory\_structure\_\_AA](../../pinfo/directory_structure/directory_structure__AA.md), "Temporary files", says where to put these files.
- Programs left running for nothing on ned-box: an hourly job stops them with a normal stop signal. If it stops one that you were using, tell maintenance\_manager.
- Your transcript: an hourly sweep only flags actions that may need the `user`'s approval, and permission denials. You hear from maintenance\_manager only if a flag is real.
- Your open pull request, unless it is a draft or has DO NOT MERGE in its title: if its `head_commit` has had no non-author review for 30 minutes, you get a message, and again after 4 hours if it is still stuck. Run the reviews.
- Space on ned-box's main disk: if an hourly snapshot holds a file, its space becomes free only up to 48 hours after you delete it. If you need it sooner, ask maintenance\_manager.
- Large folders and merged worktrees: maintenance\_manager may ask you to clear a folder, or whether a worktree can go.

If you need a file that was lost, or a file as it was earlier, go to [file\_restore\_\_runbook](./docs/file_restore__runbook.md).

## 3. Before a Big Batch or a Timing

Run a big batch slowly, even one that runs only once, such as clearing a backlog or judging old records again: one item after another, or a few at a time, over hours, at night if it can. Rather 6 hours than 20 agents at once for 10 minutes. Work that someone is waiting for, such as reviews that hold up a merge, isn't such a batch.

First check what is left of each quota that the batch shares, such as a model's weekly limit.

To start a batch when ned-box is quiet, or to time something, run this in the background:

uv run --project \~/NN python -m nn.operations.maintenance.run\_when\_ned\_box\_is\_quiet -- COMMAND

It waits until ned-box was under 35% busy for 5 minutes, or 2 hours at most (--start\_anyway\_after MINUTES changes that). Its last line on stderr says how busy others kept ned-box meanwhile.

- Timing: keep the limit of 35%. If others\_too\_busy is true, time it once more. If it is true again, give the result with the words "measured on a busy ned-box". If your command fills nearly all processors by itself, as a run of all tests does, also time it again if others\_busy\_percent is above 10.
- Batch: never run it again because of that line. If you know roughly what percentage of all processors it uses (after an earlier run: busy\_percent minus others\_busy\_percent, in that last line or in \~/.local/state/NN\_logs/operations/maintenance/run\_when\_ned\_box\_is\_quiet/runs.jsonl), set --busy\_limit to 80 minus that. If that gives less than 35, or you don't know the percentage, keep 35 or run fewer items at a time.

## 4. Files From the Mac, and New Access

The Mac copies `NN` files to \~/.local/state/nn-agents/ on ned-box every minute while it is awake: transcripts to mac-transcripts/, codex sessions to mac-codex-sessions/, logs to mac-state/logs/. If yours isn't there, ask maintenance\_manager; [maintenance\_\_HLD](./docs/maintenance__HLD.md), section 6, says what is copied and who approves more.

ned-box can't read the Mac's files or run commands of its choice there, only the few fixed requests that the `user` approved, such as opening nn-leader. Any new access from ned-box into the Mac is the `user`'s call.

## 5. Your Own Scheduled Job or Tool

- Failure alert for a job on ned-box: let the job exit 2 when it can't do its work, and add this to the \[Unit\] section of its .service file: OnFailure=nn-job-failure-alert@%N.service. maintenance\_manager gets the alert and passes it on to you.
- `NN` job on the Mac: if you add, change or remove one, tell maintenance\_manager.
- Tool that will keep a key, token or sign-in file in \~/.local/state: before the first copy, see that it is left out. In CHANGING\_FOLDERS in ned\_box\_records\_fetch.py, find the entry of the folder that holds it, and add its path, counted from that folder, to the names in brackets there: those are left out. For \~/.local/state/mytool/token.json, that is mytool/token.json, or mytool for the whole folder, in the entry .local/state. A new entry would do the opposite, and copy it. Then tell identity\_and\_security\_manager. The nightly copies on the Mac, called compressed archives, are never deleted.

## 6. A Job or Check With Many Items: Review Only What Is Due

This is for each job or check that goes through many items, such as docs, functions or messages, and costs AI tokens or much time.

What is due. The job keeps a record for each item: when it was last reviewed, a hash of its content at that time, the version of the check, and the result. An item is due only if it is new, if its content has changed, or if the check has changed so that it could find more. Whoever changes a check in that way raises its version number; other changes to it make nothing due. So there is no weekly pass over everything. Two kinds of problem need more than that:

- A problem that shows only over many items or a longer time, such as a small mistake that happens every day: look for it in the records, not by reviewing the items again.
- An item that can become wrong without changing, such as a doc that describes code: the hash also covers what the item depends on.

A job that makes texts or code shorter or simpler is an exception: a small change to an item doesn't make it due. What another pass would gain is about the share of the item that is new, times what a first pass took out. Below 2% it isn't worth a pass. So prose is due again when a tenth of the page is new, if a first pass takes out about 20%, which is a guess until the log of passes shows the real number.

Making an item shorter goes in passes. Code that is on main isn't shortened as a job of its own, unless a file is plainly wordy: one pass took out only about 3% of the syntax, and testers found as many faults in the unchanged code. A pass over code has no aim in percent: it asks for code that is clear, direct, specific and crisp and does exactly the same. Nor does a tester go over all code that is on main: of 28 faults proven in four much-used files, 3 had ever happened, and none did much harm. Code that seldom runs but must work when it is needed, such as restores and alerts, is worth such a test. For prose a pass aims at 16% less, and another one follows as long as they are good. A bad pass is thrown away, and from then on the passes are half the size: 8% and then 4%. When the smallest is bad, the item is done until enough of it is new. Compare each pass with the item as it was before the first one, not only with the last pass, because small losses add up. A pass is bad if a test fails, if old and new code behave differently, if a fresh agent misses something with the shorter text that it gets from the original, or if one of the two or more judges, who don't know which is new, finds it worse ([benchmark\_systems\_\_AA](../../benchmark_systems/benchmark_systems__AA.md), section 2, rule 9; the three companies' judges of rule 7 there are for choosing a method, not for each item). If in doubt, it is bad. To learn what a page, test, tool or rule is worth, have the same job done with it and without it. What is needed once in 500 jobs can't be tested so: go by the harm that it prevents. Pages that the `user` has edited get only suggestions. For prose, repeated passes are still being tried: until that is done, a page is finished after its first look, whatever that takes out.

When it starts. An hourly timer has code check whether something is due and the job's wait since its last round is over (see "How often"). If so, it does the batch through run\_when\_ned\_box\_is\_quiet (section 3), unless a round takes only a few minutes of one processor at low priority (Nice=10 in the job's .service file). A date or a fixed time stays only where time itself matters, such as for backups, tokens that expire, files that are deleted after 90 days, or a trial that needs a week of data.

Code first. Code does all that it can, and AI gets only due items that code can't settle.

How often. A round is a run that reviewed items. After one that found nothing worth fixing, the wait doubles, up to 30 days; no number of such rounds ends a job. After one that found something worth fixing, even if it was cut off, the wait halves, down to the job's shortest wait. A round that was cut off before it found anything, or whose result isn't known yet, doesn't change the wait. But a job whose problem is rare and would cost much, such as a full disk, keeps its pace, however long it finds nothing.

A big backlog, as when a new check or an improvement applies to everything that exists already, isn't done all at once. Spread it evenly: over about 100 hours if it is huge, such as all of `NN`'s code, and over about 10 hours if it is smaller, or longer if its budget or a quota doesn't allow that. If somebody changes an item for another reason meanwhile, take that item next, in a change of its own right after theirs; otherwise go on with the rest. The job's record shows which items are done.

What it names. A job with many items names those items (a list that code can make), the cost per item (time and $), the most that it may spend in a round, its first and its shortest wait between rounds, and the version of its check. ReviewedItems, in src/nn/common/reviewed\_items\_\_common.py, keeps the record and works out the wait; its promises are in maintenance\_\_contract (Drive only), section 25. A job that keeps a record of its own already may go on with it.

## 7. When a Problem Deserves a Job

First ask whether whoever makes the mess could clean it up on the spot. If so, propose that to its owner instead.

If not, a problem is a candidate when it was seen at least twice in a day, or once if it costs more than $1 or risks lost work. It must also pass the guard\_worth\_adding\_rule ([tool\_and\_meta\_tool\_writing\_\_AA](../../tools/tool_and_meta_tool_writing__AA.md), section 6): it has happened, or you can show the case that triggers it ([NN\_\_AA](../../../../NN__AA.md), section 2), and its harm outweighs the job's cost, both priced in $/day over the project's 1,000 days. Propose it to maintenance\_manager. nn-leader approves each new `maintenance_job`.

## Child Pages

Open only the page that your job needs.

- [file\_restore\_\_runbook](./docs/file_restore__runbook.md): how to get back a lost file, or an older version of one
- [maintenance\_manager\_\_runbook](./docs/maintenance_manager__runbook.md): for maintenance\_manager: how to run the jobs, judge flags and handle alerts
