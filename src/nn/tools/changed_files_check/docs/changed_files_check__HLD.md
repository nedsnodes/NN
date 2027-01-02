Owner: tools_manager

Parent: [tools\_\_AA](../../tools__AA.md)

Read to use: [directory\_structure\_\_AA](../../../pinfo/directory_structure/directory_structure__AA.md) · [naming\_\_AA](../../../pinfo/naming__AA.md)

Read to change: tools\_\_contract (Drive only) · [merge\_\_HLD](../../../design_to_main/merge/docs/merge__HLD.md)

---

# How changed\_files\_check works and why: the design

For whoever builds, tests or changes changed\_files\_check, or adds rules to it.

changed\_files\_check looks at the files that an agent has just made, changed or deleted, asks a list of rules about them, puts right what it safely can, and tells the agent. Plain code decides, and no model is asked.

All of it is live: the four steps of section 10, with two rule sets, path\_rules and program\_file\_length. In this doc, the maker of a file is the agent whose session made it, and the merge check is this check's run in GitHub's CI and in the combined test before each merge (section 6).

## 1. Two parts

- **The shared part** does what is the same for every rule: it finds the files, remembers what it has judged, moves files, writes the note, logs, counts, and reports failures. It is in src/nn/tools/changed\_files\_check/, and tools\_manager owns it.
- **A rule set** only judges. It is a small module in the folder of the manager who owns it. That manager answers for its findings and false alarms.

There are two rule sets:

- path\_rules, owned by directory\_structure\_manager: the rules of [directory\_structure\_\_AA](../../../pinfo/directory_structure/directory_structure__AA.md) and [naming\_\_AA](../../../pinfo/naming__AA.md) that code can check on a path alone. [path\_rules\_\_HLD](../../../pinfo/directory_structure/docs/path_rules__HLD.md) has a table of them, with the reason and the real case of each.
- program\_file\_length, owned by tools\_manager: a reminder about a program file with over 800 lines. The exact rule is in tools\_\_contract (Drive only), section 16, and its reason, with counts, in [tool\_and\_meta\_tool\_writing\_\_AA](../../tool_and_meta_tool_writing__AA.md), section 11.

The shared part has only what these two need.

Why a check after each call, and not a file system monitor: a monitor sees a new file within a second, but not whether the command has finished with it. In 172 of 184 traced cases, the same command went on to use the file or to run other tools, so a move could have broken it. And it usually can't tell who made a file outside a worktree. Why no block in the kernel: the agent would see only "Operation not permitted", the file has no content yet to judge, and one wrong refusal could break Git or an installer. Why not a check on Claude's own file tools alone: only 2 of the 239 newest files were made with them (2026-12-26).

## 2. What a rule set gets and returns

A rule set is one function, judge(changes, file\_lookup), which returns a list of findings.

- **changes:** every file to judge, with its path and whether it is new, changed, moved (then with its old path too) or deleted. The function gets them all at once, because a rule can be about two files.
- **file\_lookup:** answers whether a path exists, what its text is, and what text main has for it (origin/main as last fetched; for the merge check, the commit that the pull request is merged into). The text is None if the file is missing, isn't UTF-8 or is larger than 1 MB. A file is read only when a rule asks.

A finding is never about a deleted file. A finding has:

- the path, and the name of the rule that it breaks;
- the action: move, set\_aside, tell or remind (section 4);
- for a move, the right path;
- the values for the message, such as the name that is wrong.

One Markdown file beside the rule set, MODULE\_\_messages.md, holds its messages, one section for each rule. Each gives the rule, why it exists, and what to do: the exact command, or the exact line to write. The shared part fills in the values and adds the rule's owner, with the request to tell the owner at once if the finding is wrong.

## 3. Which files the hook judges

The first row that fits decides, with one exception: a file that is not judged for its path can still go, by the row "On main too", to a rule set with judges\_changed\_files.

| **The file** | **The hook sees it as** |
| --- | --- |
| A merge, rebase, cherry-pick or revert is unfinished | Not judged until it is finished. The commit that finishes it isn't checked either, but the merge check judges its files |
| The hook moved it or set it aside in this session, and it is back at its old path | Not judged again: its maker wants it there. The commit check still judges it |
| Judged earlier in this session by the same rule set, at the same path | Not judged. For a rule set with judges\_changed\_files, this row counts only once it has found something in the file, because a file can grow |
| Moved from another folder, whether or not Git knows of the move: a file of the same name, which main, the last commit or this session had elsewhere, is gone | Not judged for its path, so that a big rename doesn't set the hook off. The commit check judges it (section 6). A new \_\_init\_\_.py is missed too when another one was deleted, which does little harm |
| Has the same text at the same path on main | Not judged |
| Reported by Git as renamed on this branch, also under a new name | Not judged for its path. The commit check judges its new name |
| Not tracked by Git, and not covered by .gitignore | New |
| Staged or committed on this branch, and not on main | New, but the hook only tells |
| On main too, but this branch changes its text, committed or not | Changed. Only a rule set with judges\_changed\_files gets it, such as program\_file\_length; path\_rules is only about paths. Such a rule set also gets the new files, and once they are staged those that were moved and changed, all as changed |
| Deleted | Not judged. Only the commit check and the merge check give deleted files to the rule sets |
| Anything else, such as a file that a finished merge or pull brought | Not judged |

The hook looks only at the agent's own worktree. path\_rules needs no place outside it, so that part isn't built. When a rule set does, such as one for loose files in /tmp, it should only tell, and only about paths that the call names: about 45 agents share ned-box, and a list of files doesn't say who made one.

## 4. What the hook does with a finding

- **move:** one path alone is right. The file goes there.
- set\_aside: the file is surely wrong, but only its maker knows the right path. It goes to temp/wrong\_place/ in the same worktree, under its old path. Git ignores temp/, so it isn't judged there. Only a rule without exceptions asks for this. In path\_rules those are files\_directly\_in\_src\_nn, docs\_folder and kept\_out\_of\_docs, and tests\_folder where more than one folder could be right (below a docs/ or a second src/). A session's first call names the files that are still in temp/wrong\_place/, because temp/ goes when the worktree does.
- tell: anything else. The file stays.
- remind: the finding is about the file's text, not its path, such as its length. The note says it, and the file stays. If another rule set finds something about the file's path at the same call, the reminder waits for the next call, so that it doesn't hold up a move.

The hook only tells, whatever the finding asks for, if any of these is true of the file:

- Git tracks it (it is staged or committed), it isn't a regular file, or it is an export of a Google Doc;
- something is at the new path already;
- the file was there when the hook first looked in this session, because an older session may have made it. The hook looks after a call, so this includes a file that the session's first call made;
- a command that this session started is still running, because it may be using the file. The hook finds such processes in /proc by the session's ID in their environment. Processes started through tmux or systemd-run don't inherit it, so after such a command the hook only tells for the rest of the session. A Mac has no /proc, so there it always only tells;
- two rules want different things for it. The note gives both;
- the time of the hook is up (section 8).

A lock for each session makes parallel calls and subagents wait for each other. All rule sets judge first, and only then does anything move. Nothing is overwritten or deleted, and no rule changes a file's text.

All findings of a call are in one note, which the agent reads before its next step. It says what was done, by which rule, and how to take it back. It shows at most 20 files with findings. For the rest it gives their number and the log (section 9), which holds the same facts for each, with the old and the new path.

## 5. When the maker disagrees

`uv run python -m nn.tools.changed_files_check keep_file PATH --reason "ONE SENTENCE" [--rule RULE]`

PATH is where the maker wants the file. If the hook has moved it or set it aside, the command brings it back from there; if something is at PATH by now, it refuses and says so. It also refuses when the file is staged or committed at its new place, and gives the git mv command that brings it back. If the file is still at PATH, it only records the reason. It refuses if no reason is given, if it finds the file in neither place, or if the file breaks no rule at PATH. Nobody judges the reason: having to read the rule and answer it is what helps.

The command writes one small file, src/nn/tools/changed\_files\_check/kept\_files/PATH.json, with the maker, the rules that the reason answers, and the reason. It is committed with the file, so codex, agy and the reviewers see it too. All callers read it from what they judge (the worktree, Git's index or the commit), not from \~/NN, and leave out the findings that it answers. No rule set judges the files in kept\_files/. One shared list would make two pull requests that each add a line conflict, and a conflict costs a new round of reviews.

The reason holds for the rules that it names, as long as the file is at PATH. With --rule, that is the one rule named. Without it, those are the rules about the file's path that it breaks, or, if it breaks none of them, the reminder about its text. So a reason for a long file doesn't excuse its wrong name, which would stop the commit. Whoever moves or deletes the file deletes the reason too. If they forget, that is a finding of the shared part, which stops the commit and the merge.

Once a week each rule's owner reads the new reasons. If several makers give the same one, the rule is probably wrong, and the owner changes it.

## 6. Who calls it

| **Caller** | **Which agents** | **Which files** | **What it does with a finding** |
| --- | --- | --- | --- |
| Hook after each Bash, Edit, Write and NotebookEdit call | Claude Code | Section 3 | Moves, sets aside or tells |
| Commit check: check\_changes --staged, run by Git's pre-commit hook | All | Those that the commit adds, changes, moves or deletes, read from Git's index. None while a merge, rebase, cherry-pick or revert is unfinished | Refuses the commit, whatever the action, and gives the commands |
| Merge check: check\_changes --base HEAD^, run by GitHub's CI and by the combined test before each merge ([merge\_\_HLD](../../../design_to_main/merge/docs/merge__HLD.md), section 2.5) | All | Those that the pull request adds, changes, moves or deletes | Fails, which blocks the merge |
| check\_path PATH, a command | Whoever asks, before making a file | The one path | Says that it is right, or gives the rule, and the right path if one alone is right. Its list unchecked is for rules that need the file's text. It is always empty, because no such rule set names check\_path as a caller |

- Only new mistakes count, for every caller, with one exception: the hook's reminder about a long program file also comes when the file was long already, because it asks for no fix in this job. A changed or moved file passes if it broke the same rule before the change, at its old path: in the last commit for the commit check, in HEAD^ for the merge check. Otherwise an agent that fixes one line would be stopped by someone else's old mistake.
- What HEAD^ is. In the merge check, HEAD is the pull request merged into its base branch, so HEAD^ is that branch: main, or the parent's branch when GitHub's CI checks a stacked pull request. On a topic branch, HEAD^ is only the commit before the last, so to judge the whole branch, give --base the commit where it left main (git merge-base origin/main HEAD).
- **Every finding stops a commit,** because the maker can always answer it: put it right, or run keep\_file. A rule set that only suspects a mistake names the hook as its only caller (section 7).
- **Whose rules.** The hook and the commit check run \~/NN's copy, which is main's, so a branch can't change its own check. The merge check runs the rules in the code that it judges, which is the pull request merged into its base branch. A pull request can therefore change a rule that judges it, and the reviewers see that.
- **If the check itself fails,** the hook and the commit check say so in one line, and the work goes on. The merge check prints a warning and passes, because a bug in the check would otherwise stop every merge. The tool's tests catch most pull requests that would break the check; one that breaks it only for certain files can still get through, and the warning shows it.

## 7. Adding a rule set

1. Count how often the mistake did harm in the last 2 weeks, from reviewers' findings, logs and transcripts, not only how often it happened. Build it only if its `NN_value` (`NN_savings` minus `NN_cost`) is clearly more than it costs to build.
2. Write the module and its message file in your subsystem's folder. It may import only the standard library, the shared types and files of its own folder, so that it starts fast and little can break it. A test starts the hook and checks what was really loaded: only those, the \_\_init\_\_.py files above them, and nn.common.program\_run\_log\_\_common, which src/nn/\_\_init\_\_.py imports.
3. Add tests in your subsystem's tests/: for each rule, at least one path that must pass and one that must fail.
4. Try it on the files that were new or changed in the last week, and read every finding. If more than 1 in 10 is a false alarm, narrow the rules.
5. Switch it on with one entry in RULE\_SETS in the shared part: name, module, owner and callers. First measure it against the budget in section 8. The callers are hook, commit, merge and check\_path, or some of them. Add judges\_changed\_files=True if the hook should give it changed files too (section 3); without it, the hook gives it only new ones.

## 8. When a rule set fails or is slow

- Each rule set is imported and run by itself. If one fails, the note names it and its owner, once per session, and the others go on.
- The hook has 5 seconds. The rule sets together get 4 of them, so that time is left for the moves, and each gets at most what is left. A timer (signal.setitimer) stops a rule set that takes longer or never returns, with an exception derived from BaseException, so that a rule's own "except Exception" can't catch it. The hook then skips the rule sets that are left. The note says which one was stopped. The skipped ones are only in the log, because they judge the same files at the next call. Rule sets run in the order of RULE\_SETS. In the commit check and the merge check too, the rule sets together get 4 seconds, and a timer stops one that takes longer. There, a rule set that fails, is stopped or is skipped gives only a warning, and the findings of the others count. If none could judge, the check itself has failed (section 6).
- When Git takes longer than 3 seconds to list the files, the hook only logs it (git\_too\_slow), and the next call looks again. A message to the agent would be the other way, but the agent can do nothing about it, and nothing is lost. The hook doesn't wait longer, because every call of the agent waits for it.
- What a rule set has judged is remembered for that rule set alone, so files that it skipped because the time was up are judged at the next call. A rule set that failed or was stopped isn't run again in that session: one that hangs would cost every call 4 seconds. The commit check still runs it.
- The timer can't stop one long call into C code that never looks at signals. Then Claude Code stops the hook after 10 seconds, and the findings of that call are lost, but nothing has moved yet.
- The budget is about 60 ms for a call with nothing to judge, and it is used up. On ned-box on 2026-12-26, when the hook judged only new files, such a call took about 56 ms: 43 ms for Python's start and imports, and 13 ms for Git. Finding changed files has since added about 4 ms, and program\_run\_log about 1.3 ms. The call is measured again before each rule set goes live. A rule set that makes it slower waits until it, or the shared part, is faster. Most don't, because a rule set is loaded only when it has a file to judge.

## 9. Counts

The hook and the commit check write each finding to \~/.local/state/NN\_logs/tools/changed\_files\_check/findings.jsonl. The merge check can't, because it runs on GitHub and as another Unix user. A forgotten reason in kept\_files/ is neither logged nor given an ID: the counts show which rules should go, and this finding comes from the shared part, not from a rule set. Each other finding has an ID, made from its worktree, branch, path and rule, and the note gives it. So the same mistake counts once, whoever found it and however often.

The command rule\_counts sorts each rule's findings by how they ended:

| **Ended as (the first row that fits)** | **When** |
| --- | --- |
| False alarm | The rule's owner ran mark\_false\_alarm ID, after a maker's message. This only counts. The owner also corrects the rule, and until then the maker uses keep\_file |
| Kept | The maker ran keep\_file |
| Open | The rule still finds the mistake at the file's path, or nothing is at that path and the file is still set aside |
| Put right by the check | The hook moved the file, it stayed there, and nothing is at its old path |
| Put right by the maker | The rule no longer finds anything, or the file is gone from its path and the branch has a file with the same name, apart from hyphens, underscores, spaces and capitals |
| Gone | None of these: nothing is left of the file in the branch |

Once a month tools\_manager runs rule\_counts and asks the owner about each rule that is at least 60 days old and found nothing in the last 60, or whose kept findings and false alarms together outnumber those put right. Such a rule goes, unless its owner has a good reason. No timer or task reminds anyone of this review yet, or of the weekly one in section 5.

## 10. Order of work

1. **The shared part with path\_rules, for the hook, and check\_path.**
2. set\_aside, keep\_file, rule\_counts, mark\_false\_alarm and the commit check, live since 2026-12-27 (`NN` PR 808). Git's pre-commit hook starts the commit check in git\_hook\_check.py, which git\_and\_github\_manager owns.
3. The merge check, as one command in ci.yml and under checks in project\_settings.json, which pull\_request\_combined\_test runs, live since 2026-12-27 (`NN` PR 840).

4\. program\_file\_length, a second rule set, for the hook alone, live since 2026-12-28 (`NN` PR 1010): a reminder about a program file with over 800 lines (tools\_\_contract (Drive only), section 16).

Possible later rule sets, none built now: loose files in /tmp, direct edits of files that are exported from Google Docs, and edits in .github/workflows/. The user dropped another one on 2026-12-27: tags in each new file that say what it belongs to, because folders and names already say so.
