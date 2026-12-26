---
name: merge
description: Merge an NN pull request (nedsnodes/NN). Use whenever a PR is approved, someone says merge, or you wonder whether to ask the user before merging. Never ask the user for merge approval, except for a change to AGENTS.md.
---

# Merge an NN Pull Request

The user approves at the design-doc level, not per PR. Never ask the user "may I merge?", except for a change to AGENTS.md (below).

Review and merge from ned-box: the merge gate's launcher, /usr/local/bin/nn-merge-gate, exists only there. Reviews and merges take minutes, so run each in the background.

## When a PR may merge

All of these hold. "Tool" marks what the merge tool checks itself; check the rest yourself, because the tool won't stop you.
- Tool: nn-review1, the review tool's GitHub App, has approved the head (the PR's latest commit). Every PR needs this approval, and no other replaces it.
- Tool: if the PR changes a protected file (below), nn-agy or nn-codex has approved the head too. The PR never merges without it. If neither codex-review nor agy-review (below) gives a review, or neither codex nor agy approves in the end, ask nn-leader what to do.
- If it changes no protected file, nn-agy or nn-codex has approved the head too. Only if both commands below exit 2, twice each, may the author note "no other family could review" on the PR and merge on nn-review1's approval alone. If agy or codex wrote the PR and the other one's command exits 2 twice, ask nn-leader instead.
- Every request for changes is settled, whichever of the three reviewers made it: the same reviewer has approved a later commit, or the tie-break or nn-leader has decided for the author (step 4 below).
- Every review finding is fixed, or declined in one line of the PR description, such as "never happened: <why>" or "costs less than the fix: <why>".
- No agent objects to the merge, on the PR or in a message to you. A finding you declined is not an objection, unless the tie-break or nn-leader decided against you (step 4 below). Tool: nn-review1's latest review doesn't request changes. The tool can't see a request by codex or agy.
- Tool: CI is green on the head.
- If the PR changes AGENTS.md, the user has said yes. An export of text the user has already accepted in the Google Doc NN AGENTS.md has that yes; for any other change, ask through nn-leader before merging.
- If the PR changes one of the rules that prose_review__AA (src/nn/PIA/prose_review/prose_review__AA.md) lists for the merge skill and for the cold-read skill, you have tested that skill again with real agents, with the command in test_systems__AA, section 10.2 (in Google Drive), and read the result.

## Get the approvals

1. Start all three reviews at the same time, on the same commit, each in the background. If agy or codex wrote the PR, leave its own review out.

```
sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate review NUMBER
sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate codex-review NUMBER
sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate agy-review NUMBER
```

Each posts its review on the PR and prints its findings as JSON. Exit 0 means it approves. On exit 1, read output_state: request_changes means it wants changes, too_large means split the PR, and for anything else do what the reasons say. Exit 2 means there was no review.

- review is Claude's, and posts as nn-review1. If it exits 2, do what its reasons say: no PR merges without it.
- codex-review posts as nn-codex, and agy-review as nn-agy. They post a request for changes as a COMMENT, which the merge tool doesn't stop, so you must settle it yourself. If one exits 2, run it once more. If it fails again, note on the PR that it couldn't review, and go on with the other reviews.

Never approve by hand as nn-agy or nn-codex. On a protected file, only the command's approval counts, and a later one by hand hides it from the merge tool.

No person posts an approval on GitHub, not even the user. The user's yes to a change to AGENTS.md isn't a GitHub approval either.

2. Wait for all the reviews you started, then settle every finding in one commit. Fix every plain bug in ordinary use, unless the reviewer rated it Minor: then you may decline it. Fix a finding that asks for a guard, a check or a test against a failure only if an NN rule requires it, or if that failure, or a similar one, has happened and costs more than the fix. Make the smallest change. Decline the rest in the PR description. If you aren't the author, send the author the findings and leave the fixing and declining to them. If another agent wrote the PR's tests (a test_coder or tester), send it the findings on the tests, and merge its fixes with yours before the next reviews.

3. Every new commit needs new approvals, because an approval counts only for the commit it was given on. Run again, at the same time: review, and codex-review or agy-review for each of those two that requested changes. If codex or agy requested changes but can't run again, the other of the two decides, as in step 4. If neither did, run review and codex-review, or agy-review in place of codex-review if codex wrote the PR or can't run. If a reviewer requests changes again and only findings you declined are left, go to step 4. If a reviewer requested changes for the first time and you declined all its findings, with nothing else to fix, push an empty commit first (`git commit --allow-empty -m "Decline the review's findings"`), because no reviewer reviews the same commit twice. Each reads the declines in the PR description. If the approvals you need are all in and the only findings left are from reviewers who approved, decline them in the description, with no new commit.

4. If a reviewer requests changes again, and only findings you declined are left:
- codex or agy: push nothing, since a new commit cancels the approvals you have. The tie-break: the other of the two decides, by reviewing the same commit. If it approves, that settles it. code_review__runbook step 6 (src/nn/design_to_main/code_review/docs/code_review__runbook.md) says what to do if it doesn't.
- nn-leader decides instead if codex and agy have each requested changes twice, or if the other one wrote the PR, has already reviewed this commit or can't run. If nn-leader disagrees with you, fix the finding. If nn-leader agrees with you but neither codex nor agy has approved this commit, put that decision in the PR description, push an empty commit and go back to step 3.
- nn-review1: nn-leader decides. The merge tool still needs nn-review1's approval, so if nn-leader agrees with you, put that decision in the PR description, push an empty commit and go back to step 3.

## Protected files

A change to one of these always needs the second family's approval, because it could weaken the review or merge checks:
- .github/, AGENTS.md, pyproject.toml and uv.lock
- this skill, the merge tool and the merge gate
- the review tools (nn-review1's, codex's and agy's), their setup code_review__mini_agent_setup.json, and pull_request_workflow_push
- mini_agent_start, github_token_mint, github_account_token_store, mac_requests (what ned-box may make the user's Mac do) and mac_files_push and ned_box_records_fetch (which the Mac runs from main by itself)
- every NN module that any tool in this list imports

The tools' output, their code and some docs, code_review__runbook included, still call them gate files. The full list is GATE_FILE_PREFIXES in src/nn/design_to_main/merge/pull_request_merge/pull_request_merge.py. If you're unsure, a `--dry-run` merge names the protected files that still need an approval.

## Merge

The author merges, or nn-leader, and only through the launcher:

```
sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate merge NUMBER
```

Add `--dry-run` to check without merging. Just before merging, the tool runs the combined test: it tests the PR combined with the latest main, one PR at a time. If nothing else blocks the PR, a dry run also runs the whole combined test and holds the merge lock, so it takes as long as a merge: don't run one just before the real merge.

Exit 0 means merged (with `--dry-run`, that it would merge), 1 blocked, 2 error. The command prints one JSON object. Do what its reasons and warnings say:
- "failed when combined with main" or "conflicts with main": merge origin/main into the branch, fix the failure or the conflict, and get the new head reviewed.
- The reason says that pull_request_combined_test__commands.json has no command that starts with uv run pytest: fix that list in the PR and get the new head reviewed.
- uv sync failed, and not because of a failed download: merge origin/main into the branch, fix the dependencies there, and get the new head reviewed.
- The combined test didn't run for any other reason: run the merge again. If it fails that way a second time, tell design_to_main_manager.
- `changed` in the JSON is null: the PR may have merged. Find out with `gh pr view NUMBER --json state` before you run the merge again. If it says MERGED, go on to "After merging". If it still says OPEN after a minute, the PR didn't merge, so run the merge again.
- A warning says that the branch was kept, because other open PRs are based on it and GitHub closes a PR whose base branch is deleted: you, who merged, point each of those PRs at this PR's base, list them again, and delete the branch only when none is left. The warning gives the commands.

## After merging

- Run `git -C ~/NN pull --ff-only` on ned-box. The Mac's ~/NN updates itself within about a minute.
- If the merged branch is checked out in your own named-agent worktree, run `git fetch origin && git switch --detach origin/main` there, so that you can delete the branch below. If you made a separate worktree for this PR, remove it: `git -C ~/NN worktree remove PATH`. Leave every other worktree alone, above all another agent's.
- Then delete the branches that this PR has finished with; the merge tool deletes only the PR's own branch on GitHub. Run `git fetch origin && git fetch origin refs/pull/NUMBER/head`, which makes FETCH_HEAD the PR's last commit. Delete a branch only if `git merge-base --is-ancestor BRANCH FETCH_HEAD` exits 0, which means that all its commits are in the PR. Leave any other branch to the agent it is named for: it may hold work that isn't on main.
- If your own local branch for the PR passes that check, delete it: `git branch -D BRANCH`.
- On GitHub, delete each test_coder's or tester's branch that was merged into the PR. Check it with the same command, as origin/BRANCH. If it passes, and `gh pr list --head BRANCH` and `gh pr list --base BRANCH` both list no open PR, run `git push origin --delete BRANCH`.

Details: merge__HLD (src/nn/design_to_main/merge/docs/merge__HLD.md).
