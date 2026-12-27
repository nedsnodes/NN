---
name: rename-or-move-everywhere
description: Rename or move something in NN everywhere at once, in code, Google Docs, agents and ned-box, with the tool rename_or_move_everywhere, which plans first and can undo. Use before you rename or move a term, module, file, folder, Google Doc or named agent that is named in more than one place, before you search and replace a name by hand, and when you find an old name that a rename left behind.
---

# Rename or Move Everywhere

The tool finds every place that holds an old name and changes them all. It changes nothing that it is unsure of: `plan` lists those places, and you decide them in the names file.

- TOOL below is `uv run python -m nn.tools.meta_tools.rename_or_move_everywhere`, run from your worktree. `TOOL --help` has the options, and section 13 of tools__contract (Google Doc) every detail.
- GDOCS below is `~/.local/share/nn-gdocs-venv/bin/nn-gdocs --account ACCOUNT`, where ACCOUNT is claude, codex or agy, your model family's.
- Keep all files of the rename, such as names.json below, in one folder: ~/.local/state/nn-agents/YOUR_NAME/rename_NEW_NAME/, never in a checkout. Write their whole paths in the commands, which are shortened here. The journals are what undo needs.
- Exit 2 always means that a command couldn't finish. Do what its reason says and run it again: it goes on from there. After a rate limit, wait a minute first.

If only a Google Doc's title changes, use `GDOCS rename` instead: it changes the title and the links to the doc.

## 1. Settle the names

1. Check that each new name follows naming__AA (src/nn/pinfo/naming__AA.md), and that nothing else has it. If an earlier rename left old names behind, the new name is settled: skip step 2 here.
2. If you don't own what you rename, ask its owner, and wait for the answer. You need the user's yes, asked through nn-leader, for a term that the user coined or approved, a named agent's name and a line in AGENTS.md.
3. Write names.json:

```
{"names": [{"old": "red_car", "new": "blue_van", "kind": "name"}],
 "keep": {"experiments/*": "records of old experiments", "doc:doc_move__list": "record of old moves"},
 "decisions": [{"find": "red_car became blue_van", "new": null, "why": "it tells of this rename", "path": "tools__AA"}],
 "drive_folders": [{"id": "FOLDER_ID", "old": "red_car", "new": "blue_van"}]}
```

- kind is name for a name in one piece (a file, folder, doc, module or term), word for one or more words in a sentence, such as red car, agent for a named agent, github_app for a GitHub App.
- keep leaves whole files and docs alone, by path or by doc:TITLE, and says why.
- decisions settle single places: find is the text with enough words around it, new is the new text, or null to leave it. path is the file, or the doc's title.
- drive_folders lists the Google Drive folders to rename. `GDOCS list-folder` shows the folders by path. List every one that has the old name and belongs to what you rename.

## 2. Plan until nothing is undecided

1. `GDOCS docs_text_save docs.json` saves the text of all docs, in about 20 seconds.
2. `TOOL plan names.json --docs_file docs.json --plan_file plan.json`. Exit 1 means that places are undecided. They are under undecided in plan.json: decide each in names.json, and plan again.
3. In plan.json, look at the places whose context has the new name too, or says "renamed", "formerly" or "wrong". The tool would turn "red_car became blue_van" into "blue_van became blue_van". Give these a decision with new null, and plan again.
4. Search for what the tool can't see, and change it by hand on the branch of part 3: names that code builds from parts (`git grep -nE '__\{|\}__'` finds many), and programs that read a file by its old path from an old commit or from saved state. Text that is only suggested in a doc isn't searched either: `GDOCS docs_text_find` finds it in a doc that holds the name in its normal text too.
5. pull_requests in what `plan` prints are open pull requests that change the same files. Tell their owners: whichever merges second merges main in.

## 3. Change the code

If plan.json has no places in the repo except in exported files, skip this part. If part 5 applies, read it now: its first step comes before the merge.

1. On a new branch, `TOOL apply_repo names.json` changes and moves the files. Repo files that are exported from Google Docs move, but keep their text until the next export. If a folder with such files moves, read about --exports_later in `TOOL --help` first, because that takes several pull requests.
2. Run all tests with `uv run pytest -n 6`, and get the pull request reviewed and merged with the merge skill. If it changes the merge gate or a file in .github/, ask nn-leader before the merge whether it needs the user's yes.

## 4. Change the docs, right after the merge, if there is one

Files and doc titles don't match until this is done, and the export of prompts and skills refuses to run.

1. Repeat steps 1 and 2 of part 2, because docs change all the time. If a doc in the plan has open comments by the user, read them first: a comment that is attached to exactly the old name comes loose when the name changes, so add a reply that says which words it was about.
2. Run each of these with --dry-run first and read what it would do, then without it. NN_FOLDER_ID is folder_id in ~/.config/nn-agents/nn-agents.json.
   - `TOOL apply_titles names.json --docs all --folder NN_FOLDER_ID --account ACCOUNT --journal journal_docs.jsonl`
   - `TOOL apply_text names.json --docs all --account ACCOUNT --journal journal_docs.jsonl`
3. Exit 1 lists under left what wasn't changed, and why. #suggest docs are among them: suggest the new name there with `GDOCS doc_change_list_apply`, or, if the user has approved direct edits of these docs, run apply_text again with `--suggest_docs edit`. Where a pending suggestion is in the way, tell the doc's owner. If the user has said yes to the change in AGENTS.md, run apply_text once more with --docs and the ID of its Google Doc, which stands beside AGENTS.md in ~/.config/nedsnodes/docs-export.json.

## 5. Change agents, exports and ned-box, if they hold the old name

Do this only if you rename a named agent, an exported file's path or something that ned-box's settings name. That is so if machine_moves in what `plan` prints isn't 0, or if plan.json has places whose path starts with ~/.

1. Before the merge, agree on the time with nn-leader, who changes the Mac's settings, and with docs_manager, because no export may run meanwhile. Each agent that gets a new name must be parked by then. So you can't rename yourself: ask nn-leader for another agent.
2. In the same minute as the merge, and before part 4, `TOOL apply_export_config names.json --journal journal_machine.jsonl`. After part 4, `TOOL apply_machine names.json --journal journal_machine.jsonl`. Do what by_hand in the result says.

## 6. Check, and tell

1. Save the docs again, because docs.json still has the old text. Then `TOOL check names.json --docs_file docs.json --plan_file check.json`. Exit 0 means that no old name is left. Exit 1 is right as long as only exported files are left (group exported in check.json), or places that wait for somebody. For any other place, go back to part 2.
2. Tell docs_manager to export the changed docs, and tell everyone you asked or told before. After the export, check once more.

To undo: `TOOL undo names.json --journal JOURNAL --account ACCOUNT`, first with journal_machine.jsonl, then with journal_docs.jsonl. Leave out a journal that you don't have. Take the code back with a pull request that reverts yours, merged at the same time.
