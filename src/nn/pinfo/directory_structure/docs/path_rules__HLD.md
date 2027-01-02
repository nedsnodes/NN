Owner: directory_structure_manager

Parent: [directory\_structure\_\_AA](../directory_structure__AA.md)

To use or change path\_rules, read: [directory\_structure\_\_AA](../directory_structure__AA.md) · [naming\_\_AA](../../naming__AA.md)

To change how path\_rules itself works (its rules, code or tests), also read: [changed\_files\_check\_\_HLD](../../../tools/changed_files_check/docs/changed_files_check__HLD.md) · [path\_rules\_\_messages](https://github.com/nedsnodes/NN/blob/main/src/nn/pinfo/directory_structure/path_rules/path_rules__messages.md)

---

# How NN checks the place and name of a new file: the HLD of path\_rules

For whoever changes, reviews or tests path\_rules. All eight rules are built.

## 1. The job

A new file in src/nn/ has a path that shows which part of NN it belongs to and what kind of file it is. path\_rules finds the mistakes that code can see in the path alone. The code is in src/nn/pinfo/directory\_structure/path\_rules/, and its tests are in tests/ there.

**What makes it happen:** path\_rules is a rule set of changed\_files\_check, which runs it in a hook after an agent's tool call, and when somebody asks with the command check\_path. Git's pre-commit hook runs it before each commit, but not before a merge commit or while a merge, rebase, cherry-pick or revert is unfinished. GitHub's CI and the combined test before each merge into main ([merge\_\_HLD](../../../design_to_main/merge/docs/merge__HLD.md), section 2.5) run it on every pull request. [changed\_files\_check\_\_HLD](../../../tools/changed_files_check/docs/changed_files_check__HLD.md), sections 3 to 6, says which files each of them looks at, how a file is moved or set aside, and how its maker can keep it with a reason.

## 2. Parts

| **Part** | **What it does** | **Owner** |
| --- | --- | --- |
| check\_new\_path, in path\_rules.py | Holds all the rules. It gets a folder, a file name, the subtypes and the agents' names, and reads no file | directory\_structure\_manager |
| judge, in path\_rules.py | Takes the new and moved files in src/nn/, gives check\_new\_path the subtypes from [NN\_glossary](../../glossaries/docs/NN_glossary.md) and the agents' names from [agents\_roster](../../../agent_systems/named_agents/agents_roster.md), and returns a finding for each broken rule. All findings about a file have the same action and right path (section 3) | directory\_structure\_manager |
| [path\_rules\_\_messages](https://github.com/nedsnodes/NN/blob/main/src/nn/pinfo/directory_structure/path_rules/path_rules__messages.md) | The messages, one section for each rule, under the rule's name | directory\_structure\_manager |
| changed\_files\_check | Runs judge, moves files, writes the note and the log | tools\_manager |

judge reads [NN\_glossary](../../glossaries/docs/NN_glossary.md) and [agents\_roster](../../../agent_systems/named_agents/agents_roster.md) as they are in Git on origin/main, as last fetched. If one of them is missing there, it raises FileNotFoundError. changed\_files\_check then reports that path\_rules failed, and the commit or merge goes on unchecked by it. It finds the subtypes and the agents' names by the form of the tables on those two pages. So if the form of [NN\_glossary](../../glossaries/docs/NN_glossary.md)'s table changes, known\_subtype could flag every file with a subtype. If the form of [agents\_roster](../../../agent_systems/named_agents/agents_roster.md)'s table changes, file\_name could rename a file for the hyphen in an agent's name. Nothing warns of either.

## 3. What holds for several rules

**Names that something else requires.** \_\_init\_\_.py, \_\_main\_\_.py, conftest.py, package-lock.json, README.md and names that start with a dot are judged only by files\_directly\_in\_src\_nn and directory\_name.

What happens to the file is decided once for all the rules that it breaks. The first of these that fits counts:

- **Move:** each broken rule leaves only one right path. The file is moved once, to the path that meets them all. Whatever names the old path, such as an import, is left to the maker, and the note says so.
- **Set aside**: the right path is uncertain, but the file breaks files\_directly\_in\_src\_nn, tests\_folder, docs\_folder or kept\_out\_of\_docs. No outside tool can require what these four forbid, so the file is surely wrong.
- **Tell**: the right path is uncertain, and the file breaks only the other four rules. It may be right as it is, because an outside tool may require the name.

The right path is uncertain when more than one path could be right, even if one looks likely. It is also uncertain if the name has two hyphens together, a hyphen beside an underscore, or three underscores, because such a name doesn't show where a subtype was meant.

A file counts as being in tests/ or docs/ also if it is in a directory below one, at any depth. For the three rules about these directories, only what follows the last double underscore in the name counts, so guide\_\_HLD\_\_prompt.md is a prompt.

In the cases that [changed\_files\_check\_\_HLD](../../../tools/changed_files_check/docs/changed_files_check__HLD.md), section 4, lists, such as a file that Git tracks already, the hook after a tool call only tells, and the pre-commit hook refuses the commit whatever the action is, unless the maker has kept the file with a reason.

## 4. The rules

"Reviews" are the 584 pull requests made from 2026-12-20 to 2026-12-26, searched by words, so their counts are lower bounds. "Git's history" is every branch that ned-box had on 2026-12-27, judged by today's rules. An example is real unless it says made up. Paths in the examples leave out src/nn/, and also marketing/ before lerner1\_website/.

| **Rule** | **What it says** | **Why, with the case** | **What the code does** | **Example** |
| --- | --- | --- | --- | --- |
| files\_directly\_in\_src\_nn | Only \_\_init\_\_.py, conftest.py and directories are directly in src/nn/ | Every other file belongs to a part of NN, whose manager owns it. Never broken since the rule was made. Before it, two shared modules and their tests stood there, and were moved to src/nn/common/ on 2026-12-24 | The right path is always uncertain: sets it aside. No code checks that the part chosen instead is the right one | Wrong: helpers.py. Right: common/text\_lines\_sort\_\_common.py, if it is part of several top-level parts (made up) |
| directory\_name | A directory's name has no hyphen, space or double underscore | Python can't import from a directory with a hyphen or space, and a double underscore marks the subtype of a file. In Git's history, one directory broke it: doc-sync/, with 9 files, renamed after a review of NN PR 436 | The right path is always uncertain: tells, for every new or moved file below such a directory. It moves nothing, because a command may be working in the directory. An agent's name with a hyphen is no exception here | Wrong: lerner1\_website/doc-sync/check.mjs. Right: lerner1\_website/doc\_sync/check.mjs |
| job\_file\_name | The name of a job file starts with nn-. Job files are those that end in .service, .timer (systemd) or .plist (launchd, on the Mac) | systemd gives NN\_job.conf, with the PATH and the wait for the network that every NN job needs, only to services whose names start with nn-. Before, each .service file had its own copy of these settings, and four daily jobs had been left without the wait (NN PR 685). [ned\_box\_restart\_\_runbook](../../../operations/docs/ned_box_restart__runbook.md) also stops the jobs before a restart by the pattern nn-\*.timer. For .plist files there is no such reason, only the same form of name. No file has broken the rule | The right path is always uncertain: tells. If the name doesn't start with nn-, file\_name doesn't look at it. If it does, its other hyphens are right too, and file\_name looks only for spaces | Wrong: sort-lines.timer. Right: nn-sort-lines.timer (made up) |
| file\_name | A file's name has no hyphen or space. Hyphens are right in job files (the row above) and in an agent's name, such as nn-leader | A name is written in one way everywhere, and Python can import it. In Git's history, five files broke it, such as google-export.html (NN PR 435) and nn-job.conf (NN PR 685). All were renamed before they reached main | Moves a .py, .md or .sh file, with underscores in place of the hyphens. The right path is uncertain for any other ending, because an outside tool may require the name, and for a name that has a space, a date such as 2026-12-26 or an agent's name in it: tells. This includes .conf files, which aren't job files: systemd takes any name for them, so NN\_job.conf has an underscore | Wrong: lerner1\_website/image-manifest.json. Right: lerner1\_website/image\_manifest.json |
| known\_subtype | A double underscore in a file's name comes only before a subtype that [NN\_glossary](../../glossaries/docs/NN_glossary.md) defines | The subtype tells readers and tools what kind of file it is. Reviews: NN PR 243 and 253. On 2026-12-27, 30 of the 47 prompt files on main broke the rule; they are older than the check | Looks at the parts after the first double underscore. If at least one is a subtype, and every part that isn't one comes before the first that is, it moves the file, with one underscore in place of the double one before each part that isn't a subtype. Otherwise the right path is uncertain: tells. An example is sort\_lines\_\_words.json, which has no subtype at all | Wrong: cold\_read\_\_answer\_format\_\_prompt.md. Right: cold\_read\_answer\_format\_\_prompt.md |
| tests\_folder | A \_\_test.py or \_\_outside\_dependency\_test.py file is in a tests/ directory | Whoever opens a directory sees first the files that do its work. A review of NN PR 436 found the example. Five tests of nn\_gdocs that stand beside their code reached main from 2026-12-23 to 2026-12-26 | Moves it to tests/ in the directory where it is. The right path is uncertain if its own directory or one above it, below src/nn/, is called docs or src, because the right tests/ is then further up: sets it aside. Looks only at .py files. No code checks that it is the right tests/, or that shared test code, such as code\_review\_test\_helpers\_\_common.py, is in one | Wrong: lerner1\_website/doc\_sync/package\_\_test.py. Right: lerner1\_website/doc\_sync/tests/package\_\_test.py |
| docs\_folder | An `__HLD`, `__contract`, `__runbook` or `__test_plan`, or a list whose name ends in \_risky\_cases\_\_list, is in a docs/ directory | As for tests\_folder. One file on a branch broke it, on 2026-12-22 (the example) | The right path is always uncertain: sets it aside. Looks only at .md files. No code checks the other subtypes that may be in docs/, such as `__best_practices` | Wrong: operations/efficiency/efficiency\_\_contract.md. Right: operations/efficiency/docs/efficiency\_\_contract.md |
| kept\_out\_of\_docs | An `__AA`, `__prompt`, `__messages`, `__instructions`, `__list` or `__skills` file isn't in docs/, except a list of risky cases | The directory itself holds what agents and programs load. Never broken in the repo. In Drive, the prompt of agent\_eval\_run was in test\_systems/docs/ until 2026-12-26, but path\_rules doesn't look at Drive | The right path is always uncertain: sets it aside. Looks only at .md files | Wrong: tools/docs/sort\_lines\_\_prompt.md. Right: tools/sort\_lines\_\_prompt.md (made up) |

Rules that have hardly been broken. files\_directly\_in\_src\_nn, job\_file\_name, docs\_folder and kept\_out\_of\_docs stay for now, because each is a few lines of code and has given no false alarm. The monthly look at the counts ([changed\_files\_check\_\_HLD](../../../tools/changed_files_check/docs/changed_files_check__HLD.md), section 9) decides: a rule that is at least 60 days old and has found nothing in the last 60 days goes, unless there is a good reason, as job\_file\_name has (its row).

Trial: on the 239 files that were new on main from 2026-12-24 21:20 PST to 2026-12-26 (path\_rules/tests/new\_files\_of\_december\_2026.txt), the rules found 12 mistakes, all known\_subtype, and no false alarm.

## 5. Decisions

- **path\_rules names a right path only if no other path could be right.** The other way is to move the file to the best guess. But then the maker finds its file under a name that it didn't choose and that may be wrong too, and has to move it again.
- **Only new and moved files.** The other way is to judge every changed file. But then whoever fixes one line would have to rename an old file, and change everything that names it. Old names are changed one subsystem at a time ([naming\_\_AA](../../naming__AA.md), section 7).
- **Subtypes and agents' names come from** [**NN\_glossary**](../../glossaries/docs/NN_glossary.md) **and** [**agents\_roster**](../../../agent_systems/named_agents/agents_roster.md) **on main,** not from a list in the code, which would be a second copy to keep right. So a new subtype has to reach main before the first file that uses it. Until then, the maker uses one underscore, as the message says.
- **Capitals aren't checked.** snake\_case has none, but [naming\_\_AA](../../naming__AA.md) wants abbreviations in capitals, as in parse\_JSON\_report. Code can't tell an abbreviation from another word, so SortLines.py passes.
- Job files keep their hyphens. The other way is underscores after nn-, as in other names. But systemd's rule for shared settings needs the hyphen after nn-, so these names can't follow the rule for other files in any case. [naming\_\_AA](../../naming__AA.md), section 6, has this exception.
- **No rules about what a file imports.** They would find shared code that lacks `__common`, and tests that span several parts of NN; the reviews had 9 such findings. A trial on the same 239 files gave 11 alarms, and at most 2 were right.

## 6. Changing a rule, and what no rule checks

If you change a rule, change these together: its row here, check\_new\_path, its message in [path\_rules\_\_messages](https://github.com/nedsnodes/NN/blob/main/src/nn/pinfo/directory_structure/path_rules/path_rules__messages.md), its tests, and every other place on this page that names or counts rules. [changed\_files\_check\_\_HLD](../../../tools/changed_files_check/docs/changed_files_check__HLD.md), section 4, names the rules that set a file aside: if those change, ask tools\_manager to change it. If the rule is also in [directory\_structure\_\_AA](../directory_structure__AA.md) or [naming\_\_AA](../../naming__AA.md), ask pinfo\_manager to change it there. Then run the rules over the files that were new on main in the last week, and read every finding. If more than 1 in 10 findings of the changed rule is a false alarm, narrow it ([changed\_files\_check\_\_HLD](../../../tools/changed_files_check/docs/changed_files_check__HLD.md), section 7). In a worktree with your change, this moves nothing and prints each file with a finding, its right path and the broken rules, in about half a minute: git log origin/main --since="7 days ago" --diff-filter=AR --name-only --format= -- src/nn \| sort -u \| xargs -d '\\n' -P 8 -n 1 uv run python -m nn.tools.changed\_files\_check check\_path 2\> /dev/null \| jq -r 'select(.output\_state != "passed") \| \[.path, .right\_path, .findings\[\].rule\] \| @tsv'

Left to makers and reviewers, with no check planned: whether a file is in the right part of NN or the right tests/, whether a test is named after what it tests, and whether a name says what the thing is.
