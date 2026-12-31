Owner: tools_manager

Parent: [tools\_\_AA](../../tools__AA.md)

Read to use: [gdocs\_tools\_\_runbook](./gdocs_tools__runbook.md)

Read to change: tools\_\_contract (Drive only) · docs\_system\_\_contract (Drive only)

---

Scope: doc\_change\_watcher, a program on ned-box that sees which Google Docs of NN changed and runs our checks on them a few minutes later. Plain code, no model. The exact rules are in tools\_\_contract (Drive only), section 10; this doc says why they are as they are. It runs as the systemd user service nn-doc-change-watcher.service on ned-box. Out of scope: what each check does. For link\_doc\_names that is in section 7 of the same contract, and for comment\_thread\_sweep in docs\_system\_\_contract (Drive only), section 4.

## 1. Why

Names of docs that aren't links yet and finished comment threads are to be put right in near real time. nn-gdocs already links doc names in what agents write with it. The watcher is for the rest: the user's own edits, suggestions that the user accepts, edits made with other tools, and comment threads whose text an edit removed.

## 2. What Google's change feed shows

Measured on 2026-12-26, for 7 minutes, asking every 10 seconds:

- The first edit of a doc shows up 3 to 24 seconds after it is made, usually within 15.
- An edit made soon after another in the same doc can show up late: three edits made 20 seconds apart came as one entry, 134 seconds after the last of them.
- An edit made through Google's API can show up late even when no other edit came before it: on 2026-12-30, docs\_manager made single edits with nn-gdocs edit-replace, and they showed up after 164 to 174 seconds, one of them after 3 quiet minutes. So the 3 to 24 seconds above don't hold for every edit.
- Many edits show up a second time, usually 2 to 4 minutes later, with the same modified time. Renames and moves show up too, and leave the modified time as it was.
- The feed keeps only the latest entry for each file.
- A call takes 0.3 seconds and 100 of the 325,000 quota units that we have per minute. Its page tokens don't expire. Google's pages don't say what the limits for projects outside its paid tier will be from April 2027, so the interval is an option of the program, --interval\_s.

## 3. How it works

It asks instead of being told. Google can send notices, but only to a public web address, which we would have to protect, or through its cloud message service, which needs an account with billing and a renewal at least every week. Asking is nearly as fast (checked 2026-12-25).

- Asking: every 30 seconds it asks for the changes since its saved page token, with nn-gdocs list-changes, which reads all of Google's pages before it gives the changes and the next token. The watcher saves both together. While checks run, it doesn't ask; the token makes sure that it still hears of every doc that changed meanwhile, though not of each edit.
- Due: a Google Doc is due when its modified time is later than the one that the watcher saved for it, or when it has none saved. So second entries, renames and moves don't make a doc due, once a time is saved for it, and a doc that the watcher knew before it was moved into the `NN` folder waits for its next edit. Docs whose titles start with "`NN` Test —" or "trial\_", which tests and trials make, are never due.
- Ready: a due doc is ready 2 minutes after its modified time, whoever edited it, so that a check seldom writes in the middle of someone's series of edits. The watcher asks Google for that time again just before the checks, because the feed can be late. If that time is newer, the doc is ready 2 minutes after it. A doc that is in the trash or gone is dropped.
- Checking: at most once a minute, the checks of section 4 run on the docs that are ready, up to 20 in one run, one doc after another. Then the watcher saves, for each doc without a failure or a conflict (section 5), the modified time that it saw just before the checks. An edit made meanwhile is later than that, so the doc is due again.
- State: one file holds the page token, the saved times, the due docs, the failures, since when Google has been out of reach and when tools\_manager was last messaged. It is \~/.local/state/nn-agents/doc\_change\_watcher/state.json. It is replaced in one step, in every round in which something in it changed.
- First start: without a state file, it starts from now, and no doc is due.

## 4. The checks

In this order:

- link\_doc\_names --unattended (owner: tools\_manager): one call for each doc, about 1 second.
- comment\_thread\_sweep --apply --tell\_decisions (owner: docs\_manager): one call for each doc, about 5 seconds. It closes finished comment threads, above all those whose text is gone from the doc, which otherwise clutter it. With --tell\_decisions, it also tells the doc's owner, and the agents that suggested or asked something there, which suggestions the `user` accepted or rejected in the last 2 days, and which of the `user`'s comments of those days no agent has answered yet; without it, they would hear of this only from the daily run. A state file of its own keeps anyone from being told the same thing after every edit, and a lock on that file keeps the watcher's run and the daily one from both sending a message. A change to comments alone, such as an agent's reply, also gives the doc a new modified time. Google reports it about 2 minutes later, so the checks run 2 to 4 minutes after such a change, or later if other docs are being checked then.

An agent's edit makes a doc due too: the feed names only a doc's last editor, so it can't show that the user edited just before an agent did. Each check leaves alone the docs that aren't its business, such as docs outside the NN folder, and for link\_doc\_names `#suggest` docs and those that are published on websites. One call that takes more than 10 minutes is stopped and counts as a failure.

Not among them: changing the words of a link from a doc's old title to its current one, because nn-gdocs rename does it when it renames a doc (after a rename in Google Docs itself, run nn-gdocs rename with the new title and --expect-title OLD\_TITLE); and turning glossary terms green in text that people type. Nor is doc\_header\_sweep, which has an hourly job of its own: it writes a doc's owner, which depends on the doc's folder and title and not on its text, and it checks new docs only after their author has had 30 minutes to place them.

## 5. What keeps it safe

- The watcher's own write makes the doc due once more. That second pass usually finds nothing to change and writes nothing, which ends it (a doc with more than 20 finished comment threads takes more passes, because one call closes at most 20).
- Every write is tied to the version that was read, closing a comment thread too, so it never lands on top of someone's typing or closes a thread in which someone has just replied. If the doc changed meanwhile, that write isn't made. For link\_doc\_names that is a conflict, not a failure: the watcher doesn't save the doc's time, so the doc stays due even if the feed shows no newer change, comment\_thread\_sweep is skipped for it in that run, and both checks run on it again in the next run, at least a minute later, or 2 minutes after the newer change if Google shows one by then. comment\_thread\_sweep instead ends in an error, which the log shows as a failure. But the change starts the count of failures anew and makes the doc ready after 2 minutes, not 10. Threads that comment\_thread\_sweep closed earlier in that run stay closed.
- When a check fails on a doc, the failure is only logged, and nobody gets a message about it; the check after it is skipped for that doc, and both run on it again after 10 minutes. After 3 failures in a row, the watcher saves the modified time that it last got for the doc before the failure, as if the checks had run, so the doc waits for its next edit. Any edit, also one during the 10 minutes or by a check itself, sets the count back to 0 and makes the doc ready 2 minutes later. The other docs go on. The safety net for comment threads is the daily run of comment\_thread\_sweep; link\_doc\_names has none. No reason is on record for sending no message, the 10 minutes, the 3 failures or the memory limit in section 6.
- When the question what changed (list-changes) fails, for example because the network isn't up yet or Google refuses the sign-in, the watcher runs no checks and asks again after 30 seconds. If that goes on for an hour, it messages tools\_manager, because the sign-in may have expired. It tries that at most once a day, also when the message couldn't be delivered. When only the question about one doc's modified time (probe-doc) fails or takes more than 2 minutes, that counts as a failure of that doc, as above.

## 6. The service

- It restarts after a crash. After 5 crashes within an hour, or after an error that it can't go on from, such as an unusable state file (exit 2), it stays stopped, and nn-job-failure-alert tells maintenance\_manager.
- When it is told to stop, it stops the check that is running, saves its state and exits 0. All the docs of that run stay due, also those whose checks had finished.
- Each check is started as a new process, so it runs the code that is in \~/NN.
- The watcher itself loads its new code without a restart by hand: about once a minute, but only between two rounds, so not while checks run, the watcher looks whether a file that it has loaded from \~/NN was changed, moved or deleted. If so, and the next look finds no further change (so that it doesn't start in the middle of a git pull), it replaces itself with a fresh copy of the same command. The process ID stays the same, so systemd counts no start, and frequent merges can't use up the 5 starts in an hour. If the new code needs a package that isn't installed yet, the fresh copy crashes, and systemd's restart installs it with uv sync. Only a change to the .service file has to be installed by hand.
- The watcher gives a sign of life in each round, and before and after each program that it runs. If none comes for 15 minutes, which is longer than the 10 minutes that a check may take, systemd stops it and starts it again. For that, the service runs Python itself and not uv run, because systemd, as this service is set up, accepts the sign of life only from the service's main process. uv sync runs before each start.
- The look for new code and the sign of life come from src/nn/common/daemon\_loop\_\_common.py, which every `NN` daemon that systemd runs uses (maintenance\_\_contract (Drive only), section 23).
- The service has a memory limit of 1 GB, checks included.

## 7. Later

human-edits-watch, the nn-gdocs command with which an agent waits for a person's edits in one doc, runs as one process per doc, and each asks Google by itself. The watcher could keep a list of the changes that it sees, and those processes could read that instead.
