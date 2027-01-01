Owner: maintenance_manager

Parent: [maintenance\_\_AA](../maintenance__AA.md)

To change how maintenance itself works (its rules, code or tests), also read: [maintenance\_\_HLD](./maintenance__HLD.md) · maintenance\_\_contract (Drive only) (sections 14 and 19)

---

# Getting Back a Lost or Older File

This page is for any agent that needs back a file, folder, Google Doc, session or record that was deleted, overwritten or changed, or its text as it was at a certain time. The partner page for maintenance\_manager, who keeps the backups going, is [maintenance\_manager\_\_runbook](./maintenance_manager__runbook.md).

| **What was lost** | **How long ago** | **Go to** |
| --- | --- | --- |
| A file or folder on ned-box | up to 48 hours | section 2 |
| A file or folder on ned-box | longer, or ned-box's own disk broke | section 3 |
| A file on ned-box whose path or date you don't know | more than 48 hours, or not in the snapshots of section 2 | section 4 |
| An agent's temporary files, its other files in `~/.local/state/nn-agents`, or a worktree's uncommitted files, as they were at a certain time | up to 90 days | section 5 |
| A Google Doc, or its earlier text | any time | section 6 |
| A page of `NN` in \~/NN-pages or \~/NN-closed-pages, or its earlier text | since 2026-12-30; for older text, section 6 | section 11 |
| A session, a file in `~/.local/state` or an old NedsNodes log from ned-box | not in sections 2 and 3, or ned-box's disks are lost | section 7 |
| A file on the Mac | any time | section 8 |
| The whole system | any time | section 9 |

## 1. Rules for Restoring a File or Folder

- Copy the file or folder to a new place, where nothing stands yet, never straight over the current one. Check the copy, compare it with the current file if there is one, and only then put it in place.
- Never change or delete anything in /mnt/backup.
- Before you say that a file is lost, say where you looked and where you couldn't look, such as the Mac.
- Only root can open the snapshots on ned-box. Named agents can use sudo there. Keep the `sh -c '...'` in the commands below: without root, the `*` finds nothing, and a missing right looks like a missing folder.

## 2. A File on ned-box From the Last 48 Hours

ned-box takes a snapshot of its whole disk every hour, all but the swap file, and keeps 48 hours of them in /.snapshots. They also hold \~/.cache and /tmp.

1. List the versions, with the file's normal full path: `sudo sh -c 'ls -ld /.snapshots/*/FULL_PATH'`. Each snapshot is named by its start in Pacific time, such as ned-box.20261228T1400.
2. If you don't know the path: `sudo find /.snapshots/NAME$HOME` -name FILE. For a file outside the home folder, such as in /tmp, leave out $HOME.
3. Copy it: sudo cp -a /.snapshots/NAME/FULL\_PATH NEW\_PLACE.
4. This was tested on 2026-12-28 with a file and a folder: contents, rights, owner and times were as before. In every command on this page, put a path or title with a space in double quotes, but leave any \* outside them. If a command that writes to a new place gives an error, delete what it wrote: it isn't the whole file.
5. Check the copy: sudo diff -r --no-dereference /.snapshots/NAME/FULL\_PATH NEW\_PLACE.

## 3. An Older File on ned-box

Timeshift copies ned-box's system and nedlern's home folder to a USB disk, /mnt/backup, at 04:00, 12:00 and 20:00. The newest finished snapshot can be 11 hours old. The disk keeps the 8-hourly snapshots for 24 days, and 30 daily, 5 weekly and 12 monthly ones. On 2026-12-30, the oldest was from 2026-08-14. A file that was made and deleted between two snapshots is in none of them.

1. List the snapshots: `sudo ls /mnt/backup/timeshift/snapshots`. Use only one that has an info.json file; one without it is still being made, or its run failed.
2. To see every saved version of the file, by its normal full path: sudo sh -c 'ls -l /mnt/backup/timeshift/snapshots/\*/localhost/FULL\_PATH'.
3. Copy it: `sudo cp -a /mnt/backup/timeshift/snapshots/SNAPSHOT/localhost/FULL_PATH NEW_PLACE`.
4. Check the copy: sudo diff -r --no-dereference /mnt/backup/timeshift/snapshots/SNAPSHOT/localhost/FULL\_PATH NEW\_PLACE. Then go on as section 1 says.

## 4. A File on ned-box Whose Path or Date You Don't Know

1. Look in Git first, which is quicker: git -C \~/NN log --all --oneline --name-status -- ':(glob)\*\*/NAME' also finds deleted files, in any folder. It shows each commit with the file's PATH, and D where the commit deleted it.
2. `Search the lists of new and changed files in the USB disk's snapshots, which also finds names that only begin with NAME: sudo sh -c 'grep -F /NAME /mnt/backup/timeshift/snapshots/*/rsync-log-changes'`.
3. If that finds nothing, search the full list of one older snapshot at a time, which takes about 20 seconds: sudo grep -F /NAME /mnt/backup/timeshift/snapshots/SNAPSHOT/rsync-log.
4. Copy the file as in section 3, or, if Git had it, with git -C \~/NN show COMMIT:PATH \> NEW\_PLACE. If the commit deleted the file (D), the file is only in the commit before it: write COMMIT\~1:PATH.

## 5. An Agent's Files as They Were at a Certain Time

These copies are on ned-box, in \~/.local/state/nn-agents/agent\_temp\_files\_kept, and are deleted after 90 days. The oldest are from the end of December 2026: the hourly changes from 12-24, closed sessions from 12-26, and the moments of sessions and the weekly saves from 12-28.

**Temporary files of an agent whose session has closed:** the folder AGENT has a tar file of each claude\_tmp folder that was deleted, named by the UTC time of the deletion; tar tf TAR lists its files, and tar xf TAR -C NEW\_FOLDER NAME takes one out, with NAME as the list shows it. This works for every tar.gz file in this section. Tar files over a week old are packed together, in FIRST\_to\_LAST.tar.zst, named for the times of the first and the last one: zstd -dc PACK \| tar xf - -C NEW\_FOLDER TIME.tar takes one out, and tar xf TIME.tar then takes the files out of that. Where another page names TIME.tar.gz, look for TIME.tar in a pack. It leaves out what can be made again, sign-in files and files over 10 MB.

**A session's files at each moment:** the folder session\_SESSION has a named agent's temporary files and its worktree's uncommitted files.

- They were saved when the session started, and before each call that may change a doc or a pull request, commit or push. Each save holds what changed since the session's last one.
- moments.jsonl has a line for each moment. It goes on naming TIME.tar.gz after that file was packed: it is then TIME.tar in a pack.
- maintenance\_\_contract (Drive only), section 19, has the exact rule and the steps for reopening a session.
- Only sessions on ned-box have this, and only once the agent's worktree was at a main that has the hook session\_state\_save\_hook.
- The 90 days count from the session's last moment.

**Agents' other files in `~/.local/state/nn-agents`, outside claude\_tmp:** files\_outside\_claude\_tmp has the changes, saved hourly at half past. files\_outside\_claude\_tmp\_all has all files, saved once in 7 days. Both leave out files over 1 MB, sign-in files, the Mac's copies (mac-transcripts, mac-codex-sessions and mac-state), and what can be made again: Git repositories, copies of the `NN` repo, virtual environments and caches. If a path isn't in any tar file, search for the file's name alone: when its folder was renamed, the file stands under the old name until it changes or the next weekly save comes. To find a file as it was at a certain time:

1. Look in the next tar file after that time. For a time over a week ago, that is mostly in a pack (above). If the file is there with a modification time before that time, take it.
2. Otherwise go back from that time, through the changes and to the last weekly save before that time. Take the first copy you find.

A copy from step 2 can be wrong in two ways that no tar file shows:

- The file was changed or made again between that copy and your time, and once more before the next run, so your version was never saved.
- The file was already deleted by then.

If you find no copy, that doesn't prove that the file wasn't there.

Mini-agents' requests and answers: mini\_agent\_requests has a folder for each UTC day, deleted as a whole after 90 days. Of the backups, only the hourly snapshots in /.snapshots hold them, for up to 48 hours.

## 6. A Google Doc

1. Look in Google's version history first: nn-gdocs doc\_versions\_list DOC lists the versions, though Google can leave some out, and nn-gdocs doc\_version\_read DOC --as\_of TIME --output FILE saves the text of the newest listed version from that time or before. An edit made between that version and next\_version\_time in the output isn't in it, even if it was made before TIME. Suggestions that were pending then are left out; add --pending\_suggestions apply to have them in the text. If the doc is gone, look in its trash, which keeps a doc for 30 days. Only Google has the comments and the formatting.
2. Docs that are exported to Git have a copy there, as old as the last export.
3. A page of `NN`, also one that is only in Drive, is in the Git folders of section 11, with its versions since 2026-12-30. For an older text of a doc, ned-box has the last of the daily copies that a retired program made of most docs' first tabs until the end of 2026: \~/.local/state/user\_decision\_check/docs/TITLE.md, with \_ for each / in the title. Suggestions that were pending stand in the text as \[+SUGGESTED\_INS:...\], \[-SUGGESTED\_DEL:...\] and the like. Handoffs, trial docs, docs in temp or archived folders, and docs with archive in the title are left out.
4. For an earlier one of those daily copies, look in ned-box's snapshots (sections 2 and 3), or in the compressed archives on the Mac. There, `zstd -dc PACK | tar xOf - ./user_decision_check/docs/TITLE.md` prints the doc, where PACK is a file in `~/NN_records_from_ned-box/.local/state`. Start with the newest compressed archive from before the change. A compressed archive holds only what was new that night, so if tar says that the file isn't in it, go back one compressed archive at a time. An error by zstd, or "Unexpected EOF" by tar, means that the archive is damaged: say so when you report what you found.

`Before you put the text into a new doc, take out the suggestion marks, or they become part of its text: cd ~/NN && uv run python -c "import sys; from nn.tools.gdocs_tools.remove_suggestion_markers import remove_suggestion_markers as r; print(r(sys.stdin.read()), end='')" < OLD_FILE > FILE gives the text as it was without the suggestions. Keep OLD_FILE and compare the two,` because a doc about suggestions can hold such marks as examples, which are then gone too: put those back. If the doc is gone, make a new one: nn-gdocs create --title TITLE --from-md FILE. If it is still there, change its text with nn-gdocs doc\_change\_list\_apply, so that its address and comments stay. If nn-gdocs refuses because the page's home is a file, use page\_change instead (section 11, step 4).

## 7. A Session or Record From the Compressed Archives on the Mac

Every night at 03:30, a job on the Mac saves what is new in ned-box's durable records as compressed archives in `~/NN_records_from_ned-box` on the Mac. The records are the agents' sessions, the old NedsNodes logs, \~/.local/state, which holds `NN`'s logs, what tools remember, and experiments, and `NN`'s pages in \~/NN-pages and \~/NN-closed-pages (section 11). The compressed archives don't hold the copies of section 5, agents' temporary files, sign-in files, or ned-box's copies of the Mac's files. No compressed archive is ever deleted.

Do this on the Mac. It needs zstd: `brew install zstd`.

1. For a session or a state file, look in the compressed archives of its folder, from the newest to the oldest. For a file that was overwritten, start with the newest compressed archive from before the change: `zstd -dc PACK | tar tf - | grep NAME`. An old log is in the compressed archive named for its top folder.
2. Unpack that one file into a new, empty folder: `zstd -dc PACK | tar xf - -C NEW_FOLDER ./PATH`. For an old log, the path starts with the top folder's name, without `./`.

## 8. A File on the Mac

For `NN` transcripts, codex sessions, logs, exported instructions and the status file of the Mac, there is a second copy on ned-box ([maintenance\_\_AA](../maintenance__AA.md), section 4).

Otherwise, an agent can see whether a Time Machine backup holds the file, but only the `user` can restore it.

**What the agent does, in a shell on the Mac:**

1. Get the file's full path. macOS lets an agent list no folder in a backup, so wildcards find nothing.
2. Run `mount | grep -i timemachine`, which shows the snapshots that macOS has already mounted. An agent can't mount another one. If the date you need isn't there, the `user` looks in Finder.
3. Run `ls -l` on the file's full path in one of them, which gives its size and date:
   - In the Mac's own local snapshots, about the last day: below /Volumes, `com.apple.TimeMachine.localsnapshots/Backups.backupdb/MAC_NAME/DATE/Data/Users/<LOGIN>/PATH`
   - On the backup disk: below /Volumes, `.timemachine/DISK_ID/DATE.backup/DATE.backup/Data/Users/<LOGIN>/PATH`

An agent can't read or copy the file there, even with sudo: macOS answers "Operation not permitted". Don't ask for Full Disk Access to restore a file, because it would let agents read nearly every file on the Mac.

**What the `user` does, in Finder.** Tell them the folder and the date to go back to, and these steps:

1. Open the folder.
2. Click the Time Machine icon in the menu bar and choose Browse Time Machine Backups.
3. Go back to that date, select the file and click Restore. If a file that was deleted comes back, this puts it straight in its old place.
4. If Finder asks, choose Keep Both, so that nothing is replaced.

## 9. The Whole System

Don't start this yourself. It would overwrite the running system, so it is the `user`'s decision, through nn-leader. Restoring the whole system has never been tested.

## 10. What Isn't Backed Up

- **ned-box, on the USB disk** (the hourly snapshots of section 2 do hold these)**:** /root, /tmp, Docker's data (/var/lib/docker), and in nedlern's home folder: .cache, .npm, Downloads, .local/share/Trash, .local/share/claude/versions and some large folders that can be downloaded again. Of the other users' home folders, those of nn-merge-gate and nn-merge-test are left out. Each snapshot's exclude.list has the full list.
- **Outside ned-box:** nothing copies the snapshots. The durable records are also on the Mac (section 7) and, encrypted, in cloud storage ([records\_cloud\_copy\_after\_a\_fire\_\_runbook](./records_cloud_copy_after_a_fire__runbook.md) says how the `user` gets them back), and what was pushed to GitHub is safe there.
- **The Mac:** Time Machine backs up to one external disk. It covers /private/tmp and, in the `user`'s home folder, .claude, .codex, .config, .local/state, agents, Documents, Downloads, `NN`, NN-worktrees, NN\_records\_from\_ned-box and Projects. For another folder, run tmutil isexcluded FOLDER on the Mac.

## 11. A Page of NN From the Git Folders

`NN`'s pages are also Markdown files in two folders on ned-box, \~/NN-pages and \~/NN-closed-pages (test plans and lists of risky cases, so only for those who may read them). Each is a Git repository with a version for each time that the program looked: edits made shortly after each other are one version, and Google Docs' own history may have those in between. In \~/NN-closed-pages the files are in test\_plans/ and risky\_cases/. A / in a title is a \_ in the file's name. The files show pending suggestions as if they were accepted. Which text was only suggested, comments and formatting are only in Google Docs (section 6).

1. If the folder on ned-box is there, find the version: git -C \~/NN-pages log --oneline -- TITLE.md. Then git -C \~/NN-pages show COMMIT:TITLE.md \> NEW\_PLACE gives the page as it was then. For a closed page, write \~/NN-closed-pages, and test\_plans/TITLE.md or risky\_cases/TITLE.md, in these commands and those of step 2.
2. If the folder is damaged or lost, do the same on the Mac, in its own \~/NN-pages, which is at most a minute or so behind while the Mac is awake. If ned-box's history had lost versions, the Mac's branches kept/TIME/BRANCH still have them: git -C \~/NN-pages branch lists them, and git -C \~/NN-pages log BRANCH -- TITLE.md searches one.
3. If both are lost, unpack the compressed archives of the folder (section 7) from the oldest to the newest into one new folder. Then run git init in that folder: an archive leaves out empty folders that git needs, and this makes them again. If git log then shows no commits, the history wasn't unpacked: look for the archives again. Then go on as in step 1.
4. Don't put a file back into the folder by hand: only programs write there, and they undo what anybody changes by hand. If the file's first line says that the file is the page's home, bring the earlier text back with page\_change, whose command stands there (--undo COMMIT takes back what COMMIT itself changed, so give it the commit of the unwanted change, not the good version of step 1), and skip the rest of this step. Otherwise go on. Before you use the text, take out the file's first line, which says that the file is a copy, and the Owner line below it: neither is in the Google Doc. The file has no suggestion marks: a suggested addition stands in it like any other text, and a suggested deletion is missing. So where the Google Doc shows that a suggestion was never accepted, take its added words out and put its deleted words back. If the Google Doc is gone, nobody can tell which words were only suggested: say so when you hand over the text. Then give the text to docs\_manager, or put it into the Google Doc as section 6 says. Afterwards, compare the page with its history in Google Docs: a file has no backslashes that tell a typed \*\* or # from formatting, so such signs can turn into bold text or headings.
