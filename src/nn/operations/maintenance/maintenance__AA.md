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

- Temporary files: after your session closes, an hourly job deletes your folder in \~/.local/state/nn-agents/claude\_tmp on ned-box. It waits until 90 minutes after it first found the session closed and after the folder's last change, and until a Timeshift snapshot that started after that change has finished. That can take 8 hours or more. It doesn't touch /tmp. [directory\_structure\_\_AA](../../pinfo/directory_structure/directory_structure__AA.md), "Temporary files", says where to put these files.
- Programs left running for nothing on ned-box: an hourly job stops them with a normal stop signal. If it stops one that you were using, tell maintenance\_manager.
- Your transcript: an hourly sweep flags actions that may need the `user`'s approval, and permission denials. It never blocks or changes anything. You hear from maintenance\_manager only if a flag is real.
- Your open pull request, unless it is a draft or has DO NOT MERGE in its title: if its latest head has had no non-author review for 30 minutes, you get a message, and again after 4 hours if it is still stuck. Run the reviews.
- Space on ned-box's main disk: if an hourly snapshot holds a file, its space becomes free only up to 48 hours after you delete it. If you need it sooner, ask maintenance\_manager.
- Large folders and merged worktrees: maintenance\_manager may ask you to clear a folder, or whether a worktree can go.

If you need a file that was lost, or a file as it was earlier, go to [file\_restore\_\_runbook](./docs/file_restore__runbook.md).

## 3. Before a Big Batch or a Timing

Run a big batch slowly, even one that runs only once, such as clearing a backlog or judging old records again: one item after another, or a few at a time, over hours, at night if it can. Rather 6 hours than 20 agents at once for 10 minutes. Work that someone is waiting for, such as reviews that hold up a merge, isn't such a batch.

First check what is left of each quota that the batch shares, such as a model's weekly limit. Using it up stops everyone else's work, code reviews included.

To start a batch when ned-box is quiet, or to time something, run this in the background:

uv run --project \~/NN python -m nn.operations.maintenance.run\_when\_ned\_box\_is\_quiet -- COMMAND

It waits until ned-box was under 35% busy for 5 minutes, or 2 hours at most (--start\_anyway\_after MINUTES changes that). Its last line on stderr says how busy others kept ned-box meanwhile.

- Timing: keep the limit of 35%. If others\_too\_busy is true, time it once more. If it is true again, give the result with the words "measured on a busy ned-box". If your command fills nearly all processors by itself, as a run of all tests does, also time it again if others\_busy\_percent is above 10.
- Batch: never run it again because of that line. If you know roughly what percentage of all processors it uses, set --busy\_limit to 80 minus that, such as 60 for 20%. If that gives less than 35, or you don't know the percentage, keep 35 or run fewer items at a time. After an earlier run, the percentage is busy\_percent minus others\_busy\_percent, in that last line or in \~/.local/state/NN\_logs/operations/maintenance/run\_when\_ned\_box\_is\_quiet/runs.jsonl.

## 4. Files From the Mac, and New Access

The Mac copies `NN` files to \~/.local/state/nn-agents/ on ned-box every minute while it is awake: transcripts to mac-transcripts/, codex sessions to mac-codex-sessions/, logs to mac-state/logs/. If yours isn't there, ask maintenance\_manager; [maintenance\_\_HLD](./docs/maintenance__HLD.md), section 6, says what is copied and who approves more.

ned-box can't read the Mac's files or run commands of its choice there, only the few fixed requests that the `user` approved, such as opening nn-leader. Any new access from ned-box into the Mac is the `user`'s call.

## 5. Your Own Scheduled Job or Tool

- Failure alert for a job on ned-box: let the job exit 2 when it can't do its work, and add this to the \[Unit\] section of its .service file: OnFailure=nn-job-failure-alert@%N.service. maintenance\_manager gets the alert and passes it on to you.
- A check with many items: section 6.
- `NN` job on the Mac: if you add, change or remove one, tell maintenance\_manager.
- Tool that will keep a key, token or sign-in file in \~/.local/state: before the first copy, see that it is left out. In CHANGING\_FOLDERS in ned\_box\_records\_fetch.py, find the entry of the folder that holds it, and add its path, counted from that folder, to the names in brackets there: those are left out. For \~/.local/state/mytool/token.json, that is mytool/token.json, or mytool for the whole folder, in the entry .local/state. A new entry would do the opposite, and copy it. Then tell identity\_and\_security\_manager. The nightly copies on the Mac, called packs, are never deleted.

## 6. A Job or Check With Many Items: Review Only What Is Due

This is for each job or check that goes through many items, such as docs, functions or messages, and costs AI tokens or much time. A script that checks everything in seconds, at $0, may do so in every run.

What is due. The job keeps a record for each item: when it was last reviewed, a hash of its content at that time, the version of the check, and the result. An item is due only if it is new, if its content has changed, or if the check has changed so that it could find more. Whoever changes a check in that way raises its version number; other changes to it make nothing due. So there is no weekly pass over everything. Two kinds of problem need more than that:

- A problem that shows only over many items or a longer time, such as a small mistake that happens every day: look for it in the records, not by reviewing the items again.
- An item that can become wrong without changing, such as a doc that describes code: the hash also covers what the item depends on.

When it starts. It starts when something is due, the job's wait since its last round is over ("How often" says how long that is) and ned-box is quiet. It has no set day or hour. An hourly timer has code look at the first two. If nothing is due or the wait isn't over, the run ends there; otherwise it does the batch through run\_when\_ned\_box\_is\_quiet (section 3), unless a round takes only a few minutes of one processor at low priority (Nice=10 in the job's .service file). A date or a fixed time stays only where time itself matters, such as for backups, tokens that expire, files that are deleted after 90 days, or a trial that needs a week of data.

Code first. Code does all that it can, and AI gets only due items that code can't settle.

How often. What a job finds sets its pace. A round is a run that reviewed items; a run that found nothing due isn't one. After a round that found nothing worth fixing, the job waits twice as long before the next round as it did before this one. The longest wait is 30 days. After a round with a real find, also one that was cut off, it waits half as long, down to its shortest wait. A round that was cut off, for example at its spending limit, before it found anything doesn't count as empty and doesn't change the wait. Nor does one whose result isn't known yet, for example until the owners say which findings they take. No number of empty rounds ends a job, because a round every 30 days costs next to nothing. But a job whose problem is rare and would cost much, such as a full disk, keeps its pace, however long it finds nothing.

What it names. A job with many items names those items (a list that code can make), the cost per item (time and $), the most that it may spend in a round, its first and its shortest wait between rounds, and the version of its check. If a round is cut off, the record shows what is left, so the next round goes on from there. ReviewedItems, in src/nn/common/reviewed\_items\_\_common.py, keeps the record and works out the wait; its promises are in maintenance\_\_contract (Drive only), section 25. A job that keeps a record of its own already may go on with it.

## 7. When a Problem Deserves a Job

First ask whether whoever makes the mess could clean it up on the spot. If so, propose that to its owner instead.

If not, a problem is a candidate when it was seen at least twice in a day, or once if it costs more than $1 or risks lost work. It must also pass the guard\_worth\_adding\_rule ([tool\_and\_meta\_tool\_writing\_\_AA](../../tools/tool_and_meta_tool_writing__AA.md), section 6): it has happened, or you can show the case that triggers it ([NN\_principles](../../common/docs/NN_principles.md), section 2), and its harm outweighs the job's cost, both priced in $/day over the project's 1,000 days. Propose it to maintenance\_manager. nn-leader approves each new job.
