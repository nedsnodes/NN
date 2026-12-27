Parent: [tools\_\_AA](../../tools__AA.md) · Exports To: src/nn/tools/gdocs\_tools/docs/doc\_change\_watcher\_\_HLD.md · Owner: tools\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T10:02Z · #last\_fast\_review: 2026-12-27T09:55Z · #last\_full\_review: pending

Related: tools\_\_contract (Drive only) · [gdocs\_tools\_\_runbook](./gdocs_tools__runbook.md) · docs\_system\_\_contract (Drive only)

---

Scope: doc\_change\_watcher, a program on ned-box that sees which Google Docs of NN changed and runs our checks on them a few minutes later. Plain code, no model. The hourly job (doc\_header\_sweep, run by nn-doc-header-sweep-hourly.timer) goes on beside it. The exact rules are in tools\_\_contract (Drive only), section 10; this doc says why they are as they are. It runs as the systemd user service nn-doc-change-watcher.service on ned-box. Out of scope: what each check does. For link\_doc\_names that is in section 7 of the same contract, and for doc\_header\_sweep in docs\_system\_\_contract (Drive only).

## 1. Why

Names of docs that aren't links yet, `#last_edit` and finished comment threads are to be put right in near real time. nn-gdocs already links doc names and sets `#last_edit` in what agents write with it. The watcher is for the rest: the user's own edits, suggestions that the user accepts, edits made with other tools, and comment threads whose text an edit removed.

## 2. What Google's change feed shows

Measured on 2026-12-26, for 7 minutes, asking every 10 seconds:

- The first edit of a doc shows up 3 to 24 seconds after it is made, usually within 15.
- An edit made soon after another in the same doc can show up late: three edits made 20 seconds apart came as one entry, 134 seconds after the last of them.
- Many edits show up a second time, usually 2 to 4 minutes later, with the same modified time. Renames and moves show up too, and leave the modified time as it was.
- The feed keeps only the latest entry for each file.
- A call takes 0.3 seconds and 100 of the 325,000 quota units that we have per minute. Its page tokens don't expire. Google's pages don't say what the limits for projects outside its paid tier will be from April 2027, so the interval is an option of the program, --interval\_s.

## 3. How it works

- Asking: every 10 seconds it asks for the changes since its saved page token, with nn-gdocs list-changes. While checks run, it doesn't ask; the token makes sure that nothing is missed.
- Due: a Google Doc is due when its modified time is later than the one that the watcher saved for it, or when it has none saved. So second entries, renames and moves don't make a doc due, once a time is saved for it. Docs whose titles start with "NN Test —" or "trial\_" are never due.
- Ready: a due doc is ready 2 minutes after its modified time, whoever edited it, so that a check seldom writes in the middle of someone's series of edits. The watcher asks Google for that time again just before the checks, because the feed can be late. If that time is now later, the doc is ready 2 minutes after the new one. A doc that is in the trash or gone is dropped.
- Checking: at most once a minute, the checks of section 4 run on the docs that are ready, up to 20 at a time. Then the watcher saves, for each doc without a failure, the modified time that it saw just before the checks. An edit made meanwhile is later than that, so the doc is due again.
- State: one file holds the page token, the saved times, the due docs, the failures and when tools\_manager was last messaged. It is \~/.local/state/nn-agents/doc\_change\_watcher/state.json. It is replaced in one step, in every round in which something in it changed. After a restart of the program or of ned-box, the watcher goes on where it stopped.
- First start: without a state file, it starts from now, and no doc is due.

## 4. The checks

In this order, because doc\_header\_sweep dates an edit by the doc's modified time, which a write by link\_doc\_names moves:

- doc\_header\_sweep --apply --field owner --field last\_edit (owner: docs\_manager): one call for all ready docs, with --doc for each. If it fails, only the docs that the reasons in its JSON output name count as failed, or all of them when it names none or takes too long. It takes about 7 seconds, or up to 5 minutes while another run of it is going on.
- link\_doc\_names --unattended (owner: tools\_manager): one call for each doc, about 1 second.
- comment\_thread\_sweep --apply --tell\_decisions (owner: docs\_manager): one call for each doc, about 5 seconds. It closes finished comment threads, above all those whose text is gone from the doc, which otherwise clutter it as "original content deleted". With --tell\_decisions, it also sends a message to the doc's owner, and to the agents that the header entry "Notified of user edits" names: which suggestions the user accepted or rejected, and the user's comments that no agent has answered yet, both of the last 2 days. An older decision is told again when the user has added words to its thread in that time. A state file remembers who was told what, so nobody is told the same thing after every edit. Without --tell\_decisions, the owner and these agents would hear of all this only from the daily run of comment\_thread\_sweep. It removes that entry once such a message has reached everyone and nothing by an agent is open in the doc; when the user did nothing there, only the daily run removes it, after 7 days with nothing open. If nn-gdocs refuses the removal, or the doc has just changed, the daily run tries again, and the watcher doesn't report it. A change to comments alone, such as an agent's reply, also gives the doc a new modified time. Google reports it about 2 minutes later, so the checks run 2 to 4 minutes after such a change.

All three run after every edit, an agent's too: the feed names only a doc's last editor, so it can't show that the user edited just before an agent did. Each check leaves alone the docs that aren't its business, such as docs outside the NN folder, and for link\_doc\_names `#suggest` docs and those that are published on websites. One call that takes more than 10 minutes is stopped and counts as a failure.

Not among them: changing the words of a link from a doc's old title to its current one, because old titles appear only after a rename, and nn-gdocs rename does it then; and turning glossary terms green in text that people type. The check for new docs that have no place in NN's tree of docs stays in the hourly job (doc\_header\_sweep with --check\_new\_docs), because it gives a doc's author 30 minutes to place it.

## 5. What keeps it safe

- The watcher's own write makes the doc due once more. That second pass usually finds nothing to change and writes nothing, which ends it (a doc with more than 20 finished comment threads takes more passes, because one call closes at most 20). So that doc\_header\_sweep doesn't take the watcher's own writes for an edit, it compares the doc's words with those that its last run saw, and ignores the addresses of links to Google Docs.
- Every write is tied to the version that was read, closing a comment thread too, so it never lands on top of someone's typing or closes a thread in which someone has just replied. If the doc changed meanwhile, that write isn't made, and the doc is due again because of that change. For link\_doc\_names that is no failure. doc\_header\_sweep, whose write is tried twice, and comment\_thread\_sweep then end in an error, which the log shows as a failure. But the change starts the count of failures anew and makes the doc ready after 2 minutes, not 10. Threads that comment\_thread\_sweep closed earlier in that run stay closed.
- When a check fails on a doc, the failure is logged, the checks after it are skipped for that doc, and all three run on it again after 10 minutes. After 3 failures in a row, the watcher saves the doc's modified time as if the checks had run, so the doc waits for its next edit. Any edit, also one during the 10 minutes, sets the count back to 0 and makes the doc ready 2 minutes later. The other docs go on. The safety net is the hourly job for headers and the daily run of comment\_thread\_sweep for comment threads; link\_doc\_names has none.
- When the question what changed (list-changes) fails, for example because the network isn't up yet or Google refuses the sign-in, the watcher tries again after 10 seconds. If that goes on for an hour, it messages tools\_manager, at most once a day: the sign-in may have expired. When only the question about one doc's modified time (probe-doc) fails, that counts as a failure of that doc, as above.

## 6. The service

- It is a systemd user service on ned-box, nn-doc-change-watcher.service. It restarts after a crash. After 5 crashes within an hour, or after an error that it can't go on from, such as an unusable state file (exit 2), it stays stopped, and nn-job-failure-alert tells maintenance\_manager. Whoever repairs it may delete the state file: then it starts from now, and link\_doc\_names doesn't look at the docs that were due or changed meanwhile until their next edit. The hourly job still checks their headers, and the daily run of comment\_thread\_sweep their comment threads.
- When it is told to stop, it stops the check that is running, saves its state and exits 0. All the docs of that run stay due, also those whose checks had finished.
- Each check is started as a new process, so it runs the code that is in \~/NN. The watcher itself runs its old code until it is restarted: whoever merges a change to it pulls \~/NN on ned-box, then runs systemctl --user restart nn-doc-change-watcher.service there.
- The service has a memory limit of 1 GB, checks included.

## 7. Later

human-edits-watch, the nn-gdocs command with which an agent waits for a person's edits in one doc, runs as one process per doc, and each asks Google by itself. The watcher could keep a list of the changes that it sees, and those processes could read that instead.
