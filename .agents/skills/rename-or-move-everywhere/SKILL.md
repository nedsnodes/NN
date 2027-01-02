---
name: rename-or-move-everywhere
description: Rename something in NN, or move a file or repo folder, everywhere at once, in code, Google Docs, agents and ned-box, with the tool rename_or_move_everywhere, which plans first and can undo. Use before you rename or move a term, module, file, folder, Google Doc or named agent that is named in more than one place, before you search and replace a name by hand, and when you find an old name that a rename left behind.
---

# Rename or Move Everywhere


- TOOL below is `uv run python -m nn.tools.meta_tools.rename_or_move_everywhere`, run from your worktree. `TOOL --help` has the options, and section 13 of tools__contract (Google Doc) every detail.
- GDOCS below is `~/.local/share/nn-gdocs-venv/bin/nn-gdocs --account ACCOUNT`, where ACCOUNT is claude, codex or agy, your model family's.
- Keep all files of the rename, such as names.json below, in one folder: ~/.local/state/nn-agents/YOUR_NAME/rename_NEW_NAME_DATE/, never in a checkout. Make a new folder for each rename, also when you finish an earlier one that left old names behind: undo takes back everything in the journal. Write their whole paths in the commands, which are shortened here.
- Exit 2 means that a command couldn't finish. Do what its reason says and run it again: it goes on from there. Exception: if check says not_all_searched, look by hand at what its reasons name. After a rate limit, wait 20 seconds before you run it again, and 40 seconds before a second and last try. If that fails too, stop and report it.

The tool renames Google Docs and Drive folders, but doesn't move them into another Drive folder: that is a separate step in Drive.

If only the title of a Google Doc changes, nothing exports the doc, no code names it (`git grep -iF -e 'OLD'`), and other docs name it only in links (`GDOCS docs_text_find OLD` gives link for each hit), do only steps 1 and 2 of part 1, and then `GDOCS rename DOC --title NEW --expect-title OLD`. Then change by hand the links that it names in links_left and what `GDOCS docs_text_find OLD` still finds, such as a link that spells the title differently.

## 1. Settle the names

1. Check that each new name follows naming__AA (src/nn/pinfo/naming__AA.md), and that nothing else has it. If an earlier rename left old names behind, the new name is settled: skip step 2 here.
2. If you don't own what you rename, ask its owner, and wait for the answer. You need the user's yes, asked through nn-leader, for a term that the user coined or approved and for a named agent's name.
3. Write names.json:

```
{"names": [{"old": "red_car", "new": "blue_van", "kind": "name"}],
 "keep": {"experiments/*": "records of old experiments", "doc:doc_move__list": "record of old moves"},
 "decisions": [{"find": "red_car became blue_van", "new": null, "why": "it tells of this rename", "path": "tools__AA"}],
 "drive_folders": [{"id": "FOLDER_ID", "old": "red_car", "new": "blue_van"}]}
```

- kind is name for a name without spaces (a file, folder, doc, module or term): the tool changes it wherever it is spelled exactly so. If the old name is written like RedCar, list red_car with its new name too: the tool finds RedCar from red_car, but not red_car from RedCar. It is word for anything with a space, a title too, and for words in a sentence: you decide each place. List a name that is also an ordinary word, such as merge, once as name and once as word. The tool then still changes the places that look like a name, such as "merge" in quotes in code or merge/ in a path: read them under places and moves in plan.json, and give each one that means something else a decision with new null. It is agent for a named agent, and github_app for a GitHub App.
- To move a file or folder, give its paths in the repo as old and new, with the kind name, such as src/nn/cars/red_car.py and src/nn/vans/red_car.py. For Python code, add a second entry with the module's name, nn.cars.red_car and nn.vans.red_car, because the path doesn't find imports.
- keep leaves whole files and docs alone, by path or by doc:TITLE, and says why. Other texts keep a kept file's path too, if it is written from the top of the repo (old/red_car.txt or ~/NN/old/red_car.txt) or from the folder of the text's own file. But they get the new name in the file's module name, in any other form of its path, such as its file name alone in a text of another folder, and in a kept doc's title: look for these under places in plan.json, and where one must stay, give it a decision with new null. Its find must be longer than the old name, if only by the .txt or a quotation mark beside it, because a find that is only the old name has no effect. If a file stands at the kept file's new path too, as with the stand-in in part 2, step 4, other texts get the new path even where they have the kept file's path from the top of the repo or from their own folder.
- decisions settle single places: find is the text with enough words around it, new is what replaces all of it, or null to leave it. path is the file or the doc's title, as before the rename.
- drive_folders lists the Google Drive folders that apply_titles renames. folders in the output of `GDOCS list-folder` has their IDs and paths. List every one that has the old name and belongs to what you rename.

## 2. Plan until nothing is undecided

1. `GDOCS docs_text_save docs.json` saves the text of all docs, in about 20 seconds.
2. `TOOL plan names.json --docs_file docs.json --plan_file plan.json`. Exit 1 means that places are undecided. They are under undecided in plan.json: decide each in names.json, and plan again.
3. Under places in plan.json, look at those whose context has the new name too, or says "renamed", "formerly" or "wrong". Some of them need the old name: the tool would turn "red_car became blue_van" into "blue_van became blue_van". Give only those a decision with new null, and plan again.
4. Search for what the tool can't see, and change it by hand once you are on the branch of part 3: names that code builds from parts (`git grep -nE '__\{|\}__'` finds many); after a move, imports such as `from nn.cars import red_car` and links with a relative path; and programs that read a file by its old path from an old commit or from saved state, which must then know both paths; and jobs on the Mac that name a program, such as a launchd plist: after apply_repo has moved the module, write a one-line stand-in at its old path that imports the new module's main function and runs sys.exit(main()), so that the job keeps its exit code, and only then put that path under keep and plan again. After the merge, ask nn-leader to install the job again, with a row in agent_tasks__list to delete the stand-in and its keep entry once that is done. Where an old path has to stay, give it a decision with new null, and name a whole file that stays at its old path under keep. Text that is only suggested in a doc isn't searched either: `GDOCS docs_text_find` finds it, but only in a doc that also holds the name in its normal text.
5. pull_requests in what `plan` prints are open pull requests that change the same files. Tell their owners.
6. In five cases, stop here and message meta_tools_manager, with the path of plan.json. It does the rename with you. Case 1: you rename a named agent, or machine_moves in what `plan` prints isn't 0, or its counts have machine or machine_name. Case 2: under moves in plan.json is a page that is exported from a Google Doc (its path is in src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json). Prompts and skills aren't in that list. Case 3: a name in names.json has the kind github_app, because the user must rename the app on GitHub at the right moment. Case 4: you rename or move modules of nn-gdocs (src/nn/tools/gdocs_tools/nn_gdocs/), because GDOCS then fails until it is installed again, also after an undo. Case 5: `GDOCS rename DOC --title NEW --expect-title OLD --dry-run` refuses a doc that you rename, because its page is kept elsewhere.

## 3. Change the code

Skip this part if plan.json has no moves and no places in the repo except in exported files, and step 4 of part 2 found nothing to change in the repo.

1. On a new branch, `TOOL apply_repo names.json` changes and moves the files. Repo files that are exported from Google Docs keep their text until the next export. If it puts a workflow into .github/workflows-staged/, section 1 of git_and_github_rules (src/nn/design_to_main/git_and_github/git_and_github_rules.md) says how that goes live. Then make the changes of part 2, step 4, by hand.
2. Run all tests: `uv run python -m nn.test_systems.affected_tests_run --then-others -- --tb=no -rN --disable-warnings`. Then get the pull request reviewed and merged with the merge skill.

## 4. Change the docs: right after the merge, or now if you have no pull request

Files and doc titles don't match until this is done, and the export of prompts and skills refuses to run.

1. Repeat steps 1 to 3 of part 2, because docs change all the time. If a doc in the plan has open comments by the user, read them first: one that is attached to exactly the old name comes loose when the name changes, and Google Docs may close it. If something in it is still open, raise it again before you go on, in a new comment on words that stay, and name the words that it was about.
2. Run each of these with --dry-run first and read what it would do, then without it. NN_FOLDER_ID is folder_id in ~/.config/nn-agents/nn-agents.json.
   - `TOOL apply_titles names.json --docs all --folder NN_FOLDER_ID --account ACCOUNT --journal journal_docs.jsonl`
   - `TOOL apply_text names.json --docs all --account ACCOUNT --journal journal_docs.jsonl`
3. Exit 1 lists under left what wasn't changed, and why. #suggest docs are among them. If the change there is PAC (NN_glossary says what is), such as a new name that the user has approved everywhere, run the same apply_text command again with `--suggest_docs edit`, and with the IDs of just these docs (from docs.json) in place of all. Otherwise suggest it with `GDOCS doc_change_list_apply`. Where a pending suggestion is in the way, tell the doc's owner. If left says that a page's Google Doc is frozen, the page's text is kept in a file and no option of the tool changes it: use the command that how_to_change names in the output of `GDOCS read DOC --pending_suggestions mark`. But if it is a test plan or a list of risky cases that you may not read, don't open it: ask test_systems_manager to change it. The doc of AGENTS.md is never part of all. Suggest the change there with `GDOCS doc_change_list_apply --mode suggest`, without asking the user first, and never edit it directly. Its ID stands beside AGENTS.md in ~/.config/nedsnodes/docs-export.json.

## 5. Check, and tell

1. Save the docs again, as docs_after.json, because docs.json has the old text, which an undo needs. Then `TOOL check names.json --docs_file docs_after.json --plan_file check.json`. Exit 0 means that it found no old name but those you kept. Exit 1 is right as long as only exported files are left (exported, machine_exported and AGENTS.md in counts), or places that wait for somebody, such as a suggestion that nobody has accepted. Name those in a row in agent_tasks__list now. Once they are settled, do this part again, and delete the row when nothing is left. For any other place, go back to part 2, and save the docs there under another name than docs.json.
2. Get the exports done. For pages, ask docs_manager. For prompts and skills, run `uv run python -m nn.pinfo.docs_system.plain_text_masters_export` on a branch, and open a pull request of your own. For AGENTS.md, ask agent_instructions_manager. For machine_exported places, run `uv run --project ~/NN python -m nn.operations.maintenance.instructions_export_drift_check --apply` on ned-box, which rewrites all of them but the agents' own NAME__instructions.md. It reads the Google Docs, so it needn't wait for a merge. An agent's own file gets the new name at its next start or compaction, and that needn't be waited for. The Mac's copies get the new name with its next daily export; if that is too late, ask nn-leader to run that export there.
3. When all that is merged, get the newest main into your worktree and do step 1 once more. Then tell everyone you asked or told before.

To undo: if your pull request is merged, first get one approved that reverts it, and merge that. If it isn't merged, close it and give up your branch. Right after that, or first if you have no pull request, take back the changes in docs: run `TOOL undo names.json --journal journal_docs.jsonl --account ACCOUNT` if that journal exists, and if you used GDOCS rename, run GDOCS rename again with the two titles swapped. Then take back by hand what no journal holds (your suggestions, your edits by hand, and, through nn-leader, a job that was installed again on the Mac), and get the exports done again. Last, get the newest main into your worktree and search for each new name with `GDOCS docs_text_find blue_van` and `git grep -iF -e blue_van -e 'blue\_van'`, because exported pages write it with a backslash: only places that had it before the rename may be left. For the repo, the same git grep in the commit before your merge shows them, and for docs, docs.json. Text that is only suggested may be missed, so read each doc in which you suggested the new name, and see that your suggestion is gone.
