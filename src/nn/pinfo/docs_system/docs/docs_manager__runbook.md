Owner: docs_manager

Parent: [docs\_system\_\_AA](../docs_system__AA.md)

To use or change docs\_system, read: [gdocs\_tools\_\_runbook](../../../tools/gdocs_tools/docs/gdocs_tools__runbook.md)

To change how docs\_system itself works (its rules, code or tests), also read: [docs\_system\_\_HLD](./docs_system__HLD.md) · docs\_system\_\_contract (Drive only)

---

# Running the Docs Export

For docs\_manager, who runs the export of our Google Docs to Git. What every agent needs to know about it, such as how to get a page into Git, is in [docs\_system\_\_AA](../docs_system__AA.md), section 4.

When to read this: before you add a page to the export, run the export, or rename or trash an exported page. Export when enough docs have changed, or when someone needs a change on main.

Done when: the export's pull requests are merged as the merge skill says, and whoever asked for a page has been told.

## Before a Page Is Added

1. Read the page for anything private. The repo is public, and of private content, the export gate recognizes only local paths, email addresses, Drive addresses and a short list of forbidden texts. If something is private, leave the page out and tell its owner.
2. Add a line to doc\_export\_map: the Google Doc's ID, and the path that its copy gets in the repo. The map is in \~/.config/nedsnodes/docs-export.json on ned-box.

## Run the Export

1. Work in your own worktree on ned-box, never in \~/NN, on a new branch from the newest main.
2. Run uv run python -m nn.pinfo.docs\_system.docs\_export --export --repo-root . there. It exports every doc listed in \~/.config/nedsnodes/docs-export.json on ned-box, except AGENTS.md, rewrites the links between them, and runs the export gate. It takes about two minutes and reads every doc once or twice, so start no other bulk Google Docs reads beside it.
3. The gate fails (exit 1) on broken links between the exported files, leftover Google Drive links, email addresses, local paths, forbidden texts and leftover suggestion marks. It doesn't check web links or links to a section. If it fails, fix the Google Doc, not the exported file, or the page's path in doc\_export\_map if that is wrong, and export again. To run the gate alone, use --verify-gate instead of --export.
4. The export lists the suggestions that it included in the manifest (src/nn/pinfo/docs\_system/docs\_export/docs\_export\_manifest.json), and reports which were added or removed since the last export. Comment threads are never exported.
5. Read the changes for private content. If you find some, take it out of the Google Doc or leave the page out of this export, before you push anything.
6. Commit, check the size (next section), and open the PR. NN\_\_AA.md is at the repo's root, so git add src misses it.

## When an Export Is Too Large to Review

A diff over 200,000 bytes (commit it, run git fetch origin, then git diff origin/main...HEAD \| wc -c) is too large for pull\_request\_needed\_reviews. Commit it all on one branch, one commit per part, then cherry-pick each part onto its own branch from main.

- Put the manifest in only one of the PRs.
- New files go in the same PR as the manifest. It merges before the PRs with docs that link to them.
- A renamed page goes in the same PR as every link to it.
- A page that is deleted goes in the same PR as the manifest, and its incoming links go in that PR or an earlier one.
- If no file is new, renamed or deleted, the PRs can merge in any order.

## When an Exported Page Is Renamed or Trashed

Both lists are in \~/.config/nedsnodes/docs-export.json on ned-box.

- Renamed: change its path in doc\_export\_map, and add the old path to retired\_files. After rename\_or\_move\_everywhere apply\_repo --exports\_later, wait with retired\_files until the links at the old folders are gone: the old path still leads to the new file through them, and the export would delete that.
- Trashed: take its line out of doc\_export\_map, and add its path to retired\_files. The next export then deletes its file in Git.

## After a Change of How \~/NN-pages Is Written

pages\_folder\_update writes a page only when it changes, so after a change of page\_text.py, or of how nn-gdocs export writes text, old files keep the old form. Have all pages written afresh once, on ned-box, right after the merge:

1. Before the merge: systemctl --user stop nn-pages-folder-update.service. Otherwise it may start on the new code first.
2. Merge, and pull \~/NN.
3. In \~/.local/state/nn-agents/pages\_folder\_update/state.json, set needs\_rewrite to true for every entry of pages.
4. systemctl --user start nn-pages-folder-update.service. It takes 2 to 5 minutes for 330 pages, and in that time no other change arrives in the folder. The state file shows it only at the end.
5. Look in \~/.local/state/NN\_logs/pinfo/docs\_system/user\_typing\_told.jsonl whether an owner was told of a change that the `user` didn't make.

## Move Pages to Files, or Back

1. A page can move if the \`user\` has never typed in it, its header has no \`#suggest\`, its Google Doc has only one tab and no open suggestion, nobody outside `NN` can open the doc with its link (nn-gdocs list-folder --open\_to\_anyone gives false), and its file is the same as the doc's export. The `user` also hasn't commented there or decided a suggestion since 2026-12-27 ([docs\_system\_\_HLD](./docs_system__HLD.md), section 4b).
2. Tell the page's owner. Then put the title and the ID of its Google Doc into src/nn/pinfo/docs\_system/page\_change/pages\_with\_file\_as\_home.json, in a pull request.
3. A few minutes after the merge, the first line of each file must say that the file is the page's home. If not, docs\_manager has a message that says why, or journalctl --user -u nn-google-docs-from-files-update.service shows it.
4. To move a page back, ask its owner not to change it until you are done, wait until its Google Doc has the file's text, and then take the page out of the list. Do that merge by the steps of the section above, but set needs\_rewrite only for this page. pages\_folder\_update then writes the file from the doc again; without this, the old first line would stay until the next change of the doc.

## Add a New Table to the Google Doc of Such a Page

When to read this: google\_docs\_from\_files\_update reports "A new table can't be added this way" for a page whose home is its file. Who does it: docs\_manager. Done when: the last command prints "same text: True". The doc keeps its ID, links and comments.

1. Find the line number of the new table's first row: grep -n '^\|' \~/NN-pages/TITLE.md. An older table can have the same first row. If the page is a test plan or risky cases, don't open it: ask test\_systems\_manager to do these steps, with \~/NN-closed-pages in place of \~/NN-pages.
2. Put the table in: \~/.local/share/nn-gdocs-venv/bin/python \~/.local/state/nn-agents/docs\_manager/new\_table\_add/insert\_table.py DOC\_ID \~/NN-pages/TITLE.md LINE. This only prints the line that the table goes below. If that is the line above the table in the file, or the nearest one above that the doc already has, run it again with --write at the end. Otherwise LINE is wrong: go back to step 1. Run --write only once for each table, and do all new tables, the topmost first, before step 3. It refuses a table with a link in a cell: run it on a copy of the file without that link, and step 3 then adds the link from the real file.

3\. Within 10 minutes, bring in the other changed lines: uv run python \~/.local/state/nn-agents/docs\_manager/new\_table\_add/bring\_rest.py DOC\_ID \~/NN-pages/TITLE.md EMPTY\_FOLDER \~/.local/state/nn-agents/pages\_folder\_update/state.json --write, in an NN worktree. Later than that, the page's owner is told that somebody typed in the doc; if that happens, tell the owner that it was you. If the command fails or prints "same text: False", correct what it names and run only this step again, with another empty folder, because it refuses one that holds a draft.

## When a Page Whose Home Is Its File Is Missing

This is for the pages in src/nn/pinfo/docs\_system/page\_change/pages\_with\_file\_as\_home.json. pages\_folder\_update says "is missing" when neither the folder nor its newest commit has the file. Putting the text into the Google Doc doesn't help here, because such a page is never written from Google.

1. On ned-box: systemctl --user stop nn-pages-folder-update.service.
2. Find a repository that still has the page, with its history. FOLDER is NN-pages or, for test plans and lists of risky cases, NN-closed-pages: the Mac's \~/FOLDER, also in its branches kept/TIME/BRANCH, or an archive ([file\_restore\_\_runbook](../../../operations/maintenance/docs/file_restore__runbook.md), section 11). Look with git -C COPY log --all --oneline -- PATH.
3. If ned-box has lost its whole folder, put that copy in its place. If the program has already made a new \~/FOLDER, move that aside first. Then mkdir -m 700 \~/FOLDER, because the test plans in \~/NN-closed-pages are closed to other accounts, then git clone COPY \~/FOLDER, and git -C \~/FOLDER log --oneline must show the old commits, and the folder the missing page. If step 2 found the page only in another branch of the copy, bring it back by step 4. Pages whose home is Google are written afresh by step 5.
4. If only this page is missing, bring back its text: git -C COPY show COMMIT:PATH \> \~/FOLDER/PATH, then git -C \~/FOLDER add PATH and git -C \~/FOLDER commit -m "Brought back: TITLE".
5. systemctl --user start nn-pages-folder-update.service. After its first round, "is missing" must be gone from journalctl --user -u nn-pages-folder-update.service.

## Gotchas

- Anyone who has the link can open the Google Doc What is NedsNodes (`NN`), so keep its ID out of Git.
- On ned-box, two git fetches into \~/NN at the same time can fail. So when you add a systemd timer whose job fetches there, set it some minutes apart from the others.
