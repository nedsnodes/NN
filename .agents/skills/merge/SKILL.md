---
name: merge
description: Merge an NN pull request (nedsnodes/NN). Use whenever a PR is approved, someone says merge, or you wonder whether to ask the user before merging. Never ask the user for merge approval.
---

# Merge an NN Pull Request

The user approves at the design-doc level, not per PR. Never ask the user "may I merge?".

Review and merge from ned-box: the merge gate's launcher, /usr/local/bin/nn-merge-gate, exists only there. Reviews and merges take minutes, so run each in the background.

## When a PR may merge

All of these hold. "Tool" marks what the merge tool checks itself; check the rest yourself, because the tool won't stop you.
- Tool: nn-review1, the Claude reviewer's GitHub App, has approved the head (the PR's latest commit). Every PR needs this approval, and no other replaces it.
- Tool: nn-agy or nn-codex has approved the head too, whichever files the PR changes. There is no exception: if neither can review, or neither approves in the end, the PR waits, and you tell nn-leader.
- Every request for changes that has arrived is settled. One by nn-review1: it has approved since, either a later commit or this one again after your declines. One by codex: the same, or the tie-break or nn-leader has decided for the author (step 4 below), or codex couldn't review again, and agy has approved in its place after your declines and has no open request itself. One by agy: each of its findings is fixed, or declined in the PR description, and codex or agy itself has given an approval after that, so that it could read the findings and your reasons. But if Claude and codex have both approved the head, a request by agy on an earlier commit that came too late for codex to read your answer needs no new commit: answer each of its findings in the PR description as next_step says, and push a fix only for what would do harm once merged (break something that works on main, lose data, or publish a key or private text; in doubt, it is harm). If codex wrote the PR or can't review, only agy can settle its own request, by approving a later commit, or this one again after your declines, or nn-leader decides.
- You don't wait for agy's review. If agy requests changes after the merge, fix a real bug in a new PR.
- Every review finding is fixed, or declined in one line of the PR description, such as "speculative: <why>" or "costs less than the fix: <why>". Only a finding of the late request by agy above may have a follow-up instead.
- No agent objects to the merge, on the PR or in a message to you. A finding you declined is not an objection, unless the tie-break or nn-leader decided against you (step 4 below). Tool: nn-review1's latest review doesn't request changes. The tool can't see a request by codex or agy.
- Tool: CI is green on the head.
- If the PR changes AGENTS.md, it only exports the Google Doc AGENTS, as docs_system__AA (src/nn/pinfo/docs_system/docs_system__AA.md), section 10, says. The user has already approved every such export, even if suggestions that are still pending are part of the exported text, so don't ask. Don't merge any other change to AGENTS.md: suggest it in the Google Doc instead.
- The PR's base is main. A stacked PR waits until the PR it is based on has merged and it has been pointed at main, because the tool would merge it into the other PR's branch. Then merge origin/main into it, push, and get the new head reviewed (git_and_github_rules, "Stacked PRs").
- If the PR would make the tests on GitHub, the AI reviews or the merge program check less, nn-leader has agreed. Send nn-leader the PR's name and what it stops checking. Any other change to them needs only the usual approvals.
- If the PR changes one of the rules that prose_review__AA (src/nn/pinfo/prose_review/prose_review__AA.md) lists for the merge skill and for the cold-read skill, you have tested that skill again with real agents, with the command in test_systems__AA (in Google Drive), and read the result.

## Get the approvals

1. Start the reviews, in the background:

```
sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate needed-reviews NUMBER
```

It works out which reviews the head still needs, starts them at the same time, and posts each one on the PR: Claude's as nn-review1, codex's as nn-codex and agy's as nn-agy. For a PR's first commit, those are all three, but codex or agy never reviews a PR that it wrote. It doesn't wait for agy, unless codex wrote the PR or can't review, agy has to break a tie, or agy looks again at the same commit. If a review that it waits for fails, the command runs it once more. If agy requests changes after the command has ended, you get a message with the findings from late_agy_finding_alert. At its end the command prints one JSON object, with every finding of the reviews it waited for, reasons and a next_step. Exit 0 means that the head has the approvals it needs and that no request for changes on it is open. A late request by agy on an earlier commit may still need your answer: next_step says so. Whatever the exit code, do what next_step says, or the reasons if there is no next_step.

- codex and agy post a request for changes as a COMMENT, which the merge tool doesn't stop, so you must settle it yourself.

Never approve by hand as nn-agy or nn-codex: the merge tool can't always tell, and an approval by hand can hide the command's.

No person posts an approval on GitHub, not even the user.

2. Wait until the command ends. If its output_state is approve, do only what next_step says, and leave out the rest of these steps. If you aren't the author, send the author next_step and the findings instead. Otherwise settle every finding in one commit. Fix every plain bug in ordinary use, unless the reviewer rated it Minor: then you may decline it. If a reviewer rated it Blocking or Important, also fix a security flaw, a broken NN rule, a missing test that tests_worth_writing_rules (src/nn/test_systems/docs/tests_worth_writing_rules.md) asks for, or over-engineering, unless the finding is wrong. Decline a finding that asks for a test that tests_worth_writing_rules doesn't ask for, and name that page. Fix a finding that asks for a guard or a check against a failure only if an NN rule requires it, or if both hold: (1) that failure, or a similar one, has happened, or the finding shows the case that triggers it (NN_principles, section 2); and (2) that failure would cost more than the fix. Make the smallest change. Decline the rest in the PR description. If you aren't the author, send the author the findings and leave the fixing and declining to them. If another agent wrote the PR's tests (a test_coder or tester), send it the findings on the tests, and merge its fixes with yours before the next reviews.

3. Every new commit needs new approvals, because an approval counts only for the commit it was given on. So run the command again. It runs Claude's review and codex's, and also agy's, without waiting for it, if agy had requested changes. From the sixth reviewed commit on, it starts no review until your manager has decided how the PR goes on: next_step says how to ask. If a reviewer requests changes again and only findings that you had declined before its review are left, go to step 4. If a request for changes has a finding that you hadn't declined before that review, and you now decline every such finding, with nothing else to fix, push nothing: put the declines in the PR description and run the command again. Whoever requested changes then reviews the same commit again, because the description has changed, and the approvals you have stay. If the approvals you need are all in and the only findings left are from reviewers who approved, decline them in the description, with no new commit.

4. If a reviewer requests changes again, and only findings that you had declined before its review are left:
- agy: if codex approves the commit on which agy repeats its request, and your declines stood in the description when codex read it, that settles it. If codex had reviewed the commit before you wrote them, change nothing and run the command again: codex then reviews it again and decides. next_step says which it is. Ask nobody.
- codex: push nothing, since a new commit cancels the approvals you have, and leave the description as it is. The tie-break: run the command again, and agy decides, by reviewing the same commit. If it approves, that settles it. If it raises something new, fix that, or decline it and run the command again without a new commit: both then look again. code_review__runbook step 6 (src/nn/design_to_main/code_review/docs/code_review__runbook.md) says what to do if it doesn't.
- nn-leader decides instead if codex and agy have each requested changes twice; if codex repeats its request, and agy wrote the PR, has already approved this commit with these declines in the description, is reviewing it, or can't run; or if agy repeats its request, and codex wrote the PR, can't run, or didn't approve this commit. If nn-leader disagrees with you, fix the finding. If nn-leader agrees with you but neither codex nor agy has approved this commit, put that decision in the PR description and go back to step 3, without a new commit.
- nn-review1: nn-leader decides. If nn-leader disagrees with you, fix the finding. The merge tool still needs nn-review1's approval, so if nn-leader agrees with you, put that decision in the PR description and go back to step 3, without a new commit.


## Merge

The author merges, or nn-leader, and only through the launcher:

```
sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate merge NUMBER
```

Add `--dry-run` to check without merging. Just before merging, the tool runs the combined test: it tests the PR combined with the latest main, and with up to 7 other PRs that are waiting to merge then. It runs the tests that they can affect. If they fail, each PR is tested alone, so a failure that you see is your own PR's. All tests run on main every few hours. If your merge is the one that breaks main, you get a message: fix it at once in a new PR, or revert the merge. If nothing else blocks the PR, a dry run also runs the whole combined test and holds the merge lock, so it takes as long as a merge: don't run one just before the real merge.

Exit 0 means merged (with `--dry-run`, that it would merge), 1 blocked, 2 error. The command prints one JSON object. Do what its reasons and warnings say:
- "failed when combined with main" or "conflicts with main": run `git fetch origin && git merge origin/main` in the branch, fix the failure or the conflict, and get the new head reviewed.
- The reason says that pull_request_combined_test_commands.json has no command that runs the tests: fix that list in the PR and get the new head reviewed.
- uv sync failed, and not because of a failed download: run `git fetch origin && git merge origin/main` in the branch, fix the dependencies there, and get the new head reviewed.
- The combined test didn't run for any other reason: run the merge again. If it fails that way a second time, tell design_to_main_manager.
- `changed` in the JSON is null: the PR may have merged. Find out with `gh pr view NUMBER --json state` before you run the merge again. If it says MERGED, go on to "After merging". If it still says OPEN after a minute, the PR didn't merge, so run the merge again.
- A warning says that the branch was kept, because other open PRs are based on it and GitHub closes a PR whose base branch is deleted: you, who merged, point each of those PRs at this PR's base, list them again, and delete the branch only when none is left. The warning gives the commands.

## After merging

- Run `git -C ~/NN pull --ff-only` on ned-box. The Mac's ~/NN updates itself within about a minute.
- If the merged branch is checked out in your own named-agent worktree, run `git fetch origin && git switch --detach origin/main` there, so that you can delete the branch below. If you made a separate worktree for this PR, remove it: `git -C ~/NN worktree remove PATH`. Leave every other worktree alone, above all another agent's.
- Then delete the branches that this PR has finished with; the merge tool deletes only the PR's own branch on GitHub. Run `git fetch origin && git fetch origin refs/pull/NUMBER/head`, which makes FETCH_HEAD the PR's last commit. Delete a branch only if `git merge-base --is-ancestor BRANCH FETCH_HEAD` exits 0, which means that all its commits are in the PR. Leave any other branch to the agent it is named for: it may hold work that isn't on main.
- If your own local branch for the PR passes that check, delete it: `git branch -D BRANCH`.
- On GitHub, delete each test_coder's or tester's branch that was merged into the PR. Check it with the same command, as origin/BRANCH. If it passes, and `gh pr list --head BRANCH` and `gh pr list --base BRANCH` both list no open PR, run `git push origin --delete BRANCH`.
