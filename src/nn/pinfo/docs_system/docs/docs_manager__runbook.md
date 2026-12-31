Owner: docs_manager

Parent: [docs\_system\_\_AA](../docs_system__AA.md)

To use or change docs\_system, read: [gdocs\_tools\_\_runbook](../../../tools/gdocs_tools/docs/gdocs_tools__runbook.md)

To change how docs\_system itself works (its rules, code or tests), also read: [docs\_system\_\_HLD](./docs_system__HLD.md) · docs\_system\_\_contract (Drive only) · [documentation\_expert\_\_HLD](../documentation_expert/docs/documentation_expert__HLD.md)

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

- Renamed: change its path in doc\_export\_map, and add the old path to retired\_files.
- Trashed: take its line out of doc\_export\_map, and add its path to retired\_files. The next export then deletes its file in Git.

## Gotchas

- Anyone who has the link can open the Google Doc What is NedsNodes (`NN`), so keep its ID out of Git.
- On ned-box, two git fetches into \~/NN at the same time can fail. So when you add a systemd timer whose job fetches there, set it some minutes apart from the others.
