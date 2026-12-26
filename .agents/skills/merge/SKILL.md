---
name: merge
description: Merge an NN pull request (nedsnodes/NN or nedsnodes/nn-gdocs). Use whenever a PR is approved, someone says merge, or you wonder whether to ask the user before merging. Never ask the user for merge approval, except for a change to AGENTS.md.
---

# Merge an NN Pull Request

The user approves at the design-doc level, not per PR (user, 2026-12-08: "You don't need to ask me about any merges. I approve at the GDOC level."). Never ask the user "may I merge?", except for a change to AGENTS.md (below).

Review and merge from ned-box: the merge gate's launcher, /usr/local/bin/nn-merge-gate, exists only there. Reviews and merges take minutes, so run each in the background.

## When a PR may merge

All of these hold. "Tool" marks what the merge tool checks itself; check the rest yourself, because the tool won't stop you.
- Tool: nn-review1, the review tool's GitHub App, has approved the head (the PR's latest commit). Every PR needs this approval, and no other replaces it.
- Tool: if the PR changes a protected file (below), nn-agy or nn-codex has approved the head too. The PR waits for that approval, however long it takes. If neither has reviewed it 2 hours after you asked, ask nn-leader what to do.
- If it changes no protected file, an agent of another model family than the author's has approved the head, if one is running (the user, 2026-12-10). codex is running while its command runs. agy counts as running if, within 30 minutes of the author's request, it posted its review or an entry on the scratchpad saying it has started one. If agy did neither, the author notes "no other family answered within 30 minutes" on the PR and merges on nn-review1's approval alone, without having to ask codex too. This doesn't hold for a tie-break (code_review__runbook step 6), which always waits for its answer. If agy said it has started but posts no review in the next 30 minutes, ask it what is holding it up, and tell nn-leader. If there is still no review 2 hours after your request, ask nn-leader what to do.
- Every review finding is fixed, or declined in one line of the PR description, such as "unlikely: <why>" or "costs less than the fix: <why>".
- No agent objects to the merge, on the PR or in a message to you. A finding you declined is not an objection, unless the tie-break in code_review__runbook step 6 went against you. Tool: no reviewer's latest review requests changes.
- Tool: CI is green on the head. A repo with no workflows on main needs no checks, and the launcher sees to that.
- If the PR drops a command from pull_request_combined_test__commands.json, the list of commands that every PR is tested with, its description says why. A `--dry-run` merge warns about each command dropped for the PR's own repo. Nothing warns about an NN PR that drops one of nn-gdocs' commands, so check the diff for that.
- If the PR changes AGENTS.md, the user has said yes. An export of text the user has already accepted in the Google Doc NN AGENTS.md has that yes; for any other change, ask through nn-leader before merging.
- If the PR changes one of the rules that prose_review__AA (src/nn/PIA/prose_review/prose_review__AA.md) lists for the merge skill and for the cold-read skill, test_systems_manager has tested that skill again with real agents. Ask it, and wait for the result.

## Get the approvals

1. nn-review1, for every PR:

```
sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate review NUMBER --repo OWNER/REPO
```

It posts APPROVE or REQUEST_CHANGES on the PR and prints its findings as JSON. If its output_state is too_large, split the PR. Exit 2 means there was no review: do what its reasons say.

2. Once nn-review1 approves, one agent of a second model family: agy or codex, or the other one if one of them wrote the PR. For codex, which posts as nn-codex:

```
sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate codex-review NUMBER --repo OWNER/REPO
```

It posts APPROVE, or its findings as a COMMENT. A COMMENT doesn't block the merge by itself, but it isn't an approval, and its findings are fixed or declined like any others. If the command exits 2, there was no review: run it once more, and if it fails again, ask agy instead (or nn-leader, if agy wrote the PR).

For agy, post a scratchpad entry as the call-agent skill (.agents/skills/call-agent/SKILL.md) says, under "Ask agy for a pull request review". agy then runs its own tool, pull_request_agy_review, on the Mac. On a protected file, agy's approval counts only when that tool posted it. The merge tool reads only agy's latest review, so agy must not also approve by hand.

No person posts an approval on GitHub, not even the user (the user, 2026-12-10). The user's yes to a change to AGENTS.md isn't a GitHub approval either.

3. Fix only the findings whose failure is likely and costs more than the fix, with the smallest change. Decline the rest in the PR description. If you aren't the author, send the author the findings and leave the fixing and declining to them.

4. Every new commit needs new approvals, because an approval counts only for the commit it was given on. If nn-review1 requested changes and you declined everything it raised, put the declines in the PR description, push a commit (an empty one will do: `git commit --allow-empty -m "Decline the review's findings"`) and run its review again: it reads the description, but doesn't review an unchanged head twice. If codex or agy doesn't approve, and only findings you declined are left, follow code_review__runbook step 6 (src/nn/design_to_main/code_review/docs/code_review__runbook.md) before you push anything, because a new commit cancels the approvals you have.

## Protected files

A change to one of these always needs the second family's approval, because it could weaken the review or merge checks:
- .github/, AGENTS.md, pyproject.toml and uv.lock
- this skill, the merge tool and the merge gate
- the review tools (nn-review1's, codex's and agy's), their setup code_review__mini_agent_setup.json, and pull_request_workflow_push
- mini_agent_start, github_token_mint, github_account_token_store and mac_requests (what ned-box may make the user's Mac do)
- every NN module that any tool in this list imports

The tools' output, their code and some docs, code_review__runbook included, still call them gate files. The full list is GATE_FILE_PREFIXES in src/nn/design_to_main/merge/pull_request_merge/pull_request_merge.py. If you're unsure, a `--dry-run` merge names the protected files that still need an approval.

## Merge

The author merges, or nn-leader, and only through the launcher:

```
sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate merge NUMBER --repo OWNER/REPO
```

Add `--dry-run` to check without merging. Just before merging, the tool runs the combined test: it tests the PR combined with the latest main, one PR at a time. If nothing else blocks the PR, a dry run also runs the whole combined test and holds the merge lock, so it takes as long as a merge: don't run one just before the real merge.

Exit 0 means merged (with `--dry-run`, that it would merge), 1 blocked, 2 error. The command prints one JSON object. Do what its reasons and warnings say:
- "failed when combined with main" or "conflicts with main": merge origin/main into the branch, fix the failure or the conflict, and get the new head reviewed.
- "the combined test didn't run: pull_request_combined_test__commands.json", followed by what is wrong with that list: fix the list and get the new head reviewed. Running the merge again won't help. The list is in NN, also for nn-gdocs, so fixing nn-gdocs' entry takes an NN PR. Once that has merged, run the nn-gdocs merge again.
- uv sync failed, and not because of a failed download: merge origin/main into the branch, fix the dependencies there, and get the new head reviewed.
- The combined test didn't run for any other reason: run the merge again. If it fails that way a second time, tell design_to_main_manager.
- `changed` in the JSON is null: the PR may have merged. Find out with `gh pr view NUMBER --repo OWNER/REPO --json state` before you run the merge again. If it says MERGED, go on to "After merging". If it still says OPEN after a minute, the PR didn't merge, so run the merge again.
- A warning says that the branch was kept, because other open PRs are based on it and GitHub closes a PR whose base branch is deleted: you, who merged, point each of those PRs at this PR's base, list them again, and delete the branch only when none is left. The warning gives the commands.

## After merging

- For NN, run `git -C ~/NN pull --ff-only` on each machine that runs the code (the Mac and ned-box).
- If the merged branch is checked out in your own named-agent worktree, run `git fetch origin && git switch --detach origin/main` there, or your next session starts on old code. If you made a separate worktree for this PR, remove it: `git -C ~/NN worktree remove PATH`. Leave every other worktree alone, above all another agent's.
- Then delete the branches that this PR has finished with; the merge tool deletes only the PR's own branch on GitHub. Run `git fetch origin && git fetch origin refs/pull/NUMBER/head`, which makes FETCH_HEAD the PR's last commit. Delete a branch only if `git merge-base --is-ancestor BRANCH FETCH_HEAD` exits 0, which means that all its commits are in the PR. Leave any other branch to the agent it is named for: it may hold work that isn't on main.
- If your own local branch for the PR passes that check, delete it: `git branch -D BRANCH`.
- On GitHub, delete each tester's branch that was merged into the PR. Check it with the same command, as origin/BRANCH. If it passes, and `gh pr list --head BRANCH` and `gh pr list --base BRANCH` both list no open PR, run `git push origin --delete BRANCH`.

Details: merge__HLD (src/nn/design_to_main/merge/docs/merge__HLD.md).
