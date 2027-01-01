---
name: merge
description: Merge an NN pull request (nedsnodes/NN). Use whenever a PR is approved, someone says merge, or you wonder whether to ask the user before merging. Never ask the user for merge approval of an NN PR.
---

# Merge an NN Pull Request

The user approves at the design-doc level, not per PR. This skill is for NN's PRs only. How a PR of another project is reviewed, and who may merge it, is in external_projects__AA (in Google Drive).

Review and merge from ned-box: the merge gate's launcher, /usr/local/bin/nn-merge-gate, exists only there. Reviews and merges take minutes, so run each in the background. Don't stop a run_reviews that is going: it goes on as the merge gate's own user, and a new one for the same pull request is refused until it ends.

## When a PR may merge

All of these hold. "Tool" marks what the merge tool checks itself; check the rest yourself, because the tool won't stop you.
- Tool: nn-review1, the Claude reviewer's GitHub App, has approved the head (the PR's latest commit). Every PR needs this approval, and no other replaces it.
- Tool: nn-agy or nn-codex has approved the head too, whichever files the PR changes. Only a PR on the short way (below) doesn't need this. There is no other exception: if neither can review, or neither approves in the end, the PR waits, and you tell nn-leader.
- Every request for changes that has arrived is settled. Settled means one of these:
  - run_reviews ended with output_state approve for the head, and you have done what its next_step says, such as answering a late request by agy.
  - The findings that are left were declined before, and codex's approval, the tie-break or nn-leader has decided them in your favor, as next_step and step 4 of "Get the approvals" say.
  - agy requested changes on the head after run_reviews had ended: you have done what the message with its findings says.
- You don't wait for a review by agy that is still running when run_reviews has ended. If agy requests changes after the merge, fix a real bug in a new PR.
- Every review finding is fixed, or declined in one line of the PR description, such as "speculative: <why>" or "costs less than the fix: <why>". Only a finding of a late request by agy on an earlier commit may have a follow-up instead, when next_step or the message with its findings allows it.
- No agent objects to the merge, on the PR or in a message to you. A finding you declined is not an objection, unless the tie-break or nn-leader decided against you (step 4 of "Get the approvals"). Tool: nn-review1's latest review doesn't request changes.
- Tool: CI is green on the head.
- Tool: if the PR changes nn-gdocs's own code (src/nn/tools/gdocs_tools/nn_gdocs/src/), its run on real Google Docs has succeeded for the head. The author starts it together with run_reviews, in the background, from the author's worktree: `uv run python -m nn.test_systems.nn_gdocs_end_to_end_test NUMBER`. It takes 1 to 4 minutes and posts its result on the PR. Every new commit needs a new run.
- If the PR changes AGENTS.md, that change only exports the Google Doc AGENTS, as docs_system__AA (src/nn/pinfo/docs_system/docs_system__AA.md), section 10, says. The user has already approved every such export, even if suggestions that are still pending are part of the exported text, so don't ask. Don't merge any other change to AGENTS.md: suggest it in the Google Doc instead.
- The PR's base is main. A stacked PR waits until the PR it is based on has merged and it has been pointed at main, because the tool would merge it into the other PR's branch. Then run git fetch origin, merge origin/main into it, push, and get the new head reviewed (git_and_github_rules, "Stacked PRs").
- If the PR would make the tests on GitHub, the AI reviews or the merge program check less, nn-leader has agreed: send it the PR's name and what the PR stops checking, and wait for its answer.
- If the PR changes one of the rules that prose_review__AA (src/nn/pinfo/prose_review/prose_review__AA.md) lists for the merge skill or for the cold-read skill, you have tested the skill that it is listed for again with real agents, with the command in test_systems__AA (in Google Drive), and read the result.

## A small, exact change may take the short way

This is a trial for 20 changes to NN; the check below refuses every PR once it is over. The PR needs no approval by codex or agy and no separate tester, but all else that this skill asks for. codex or agy reads the merged changes later, several at once. If your change alters a promise, leave the contract as it is, also right before the merge, and say in the description which promise, and what holds now: external_benchmarks_manager has it corrected with that later reading. Use the short way if all of these hold:

- The user or another agent, not you, asked for exactly this change, in words that say what goes in, what comes out, and what happens on an error.
- It adds and deletes at most 30 lines of code together, not counting its tests. You write and run its tests yourself, so if your instructions keep you from the tests or from the code, as a coder's or a test_coder's do, don't take the short way.
- It changes nothing that deletes, sends or publishes, or that handles keys, rights or backups, and no merge or review program or what they import, and no page, prompt, skill or instruction in the repo. The check refuses only what it recognizes by known words and paths. If you know that the code does one of these things, don't take the short way, even if the check exits 0.

1. Put this into the PR description, all on one line, with the words of the request that say exactly what to change: Short way: "QUOTE". Put a space for each line break; quotation marks inside may stay. The repo is public: in both lines, put ... in place of anything private, and if the request can't be understood without it, don't take the short way. On the next line, name who asked, and where those words stand, such as a message with its date or a row in agent_tasks__list: without this second line, the Claude reviewer turns the PR down.
2. Open the PR, and give it the label before you start any review, because a review by codex or agy closes the short way to it: `gh pr edit NUMBER --repo nedsnodes/NN --add-label short_way`
3. Check: `uv run --project ~/NN python -m nn.design_to_main.merge.short_way_check NUMBER`. If it exits 2, run it again. If it exits 1, leave the short way: take the label and both lines off, and go on as for any other PR. Before the merge, also make up for what you left out: test_systems__runbook says when a change needs a new contract text and tests by the test_manager. One exception: if its only reason is that the short way is closed until codex or agy has read the last changes, and nobody needs your change soon, you may leave both on and check again later.
4. Go on with run_reviews and the merge command, as below. They do what the short way needs by themselves. GitHub runs all tests, in the check all-tests. If it fails only on tests that your change can't affect, leave the short way as step 3 says, and close and reopen the PR while no review is running: GitHub then skips that check. After every new commit, and after a change of one of the two lines, do step 3 again and then run run_reviews again. If the merge command says that the short way isn't open to this PR, do step 3 again before you get another review. If step 3 exits 0, do what the command's reasons say.
5. After the merge, tell external_benchmarks_manager: PR NUMBER of nedsnodes/NN merged by the short way. Do so even if the merge command's output has no warning that asks for it.

## Get the approvals

1. Start the reviews, in the background:

```
sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate run_reviews NUMBER --repo nedsnodes/NN
```

It works out which reviews the head still needs, runs them, and posts each one on the PR: Claude's as nn-review1, codex's as nn-codex and agy's as nn-agy. For a PR's first commit, those are all three, but codex or agy never reviews a PR that it wrote. Until 2027-01-04 21:40 UTC, agy is left out of most first rounds, to save its weekly limit: the command knows when. Claude's review starts only once codex has approved the head or a tie-break has settled codex's request on it, in the same run, or at once if codex wrote the PR or can't review. If codex requests changes, settle its findings first, and don't start Claude's review yourself unless next_step says so. Claude's review also waits until you have answered a request for changes by agy on the head, unless agy had already requested changes before that. The command doesn't wait for agy, unless it is before 2027-01-04 21:40 UTC, codex wrote the PR or can't review, agy has to break a tie, or agy looks again at the same commit. If a review that it waits for fails, the command runs it once more. If agy requests changes after the command has ended, you get a message with the findings from late_agy_finding_alert. At its end the command prints one JSON object, with every finding of the reviews it waited for, reasons and a next_step. Exit 0 means that the head has the approvals it needs and that no request for changes on it is open. Whatever the exit code, do what next_step says, or the reasons if there is no next_step.

- codex and agy post a request for changes as a COMMENT, which the merge tool doesn't stop, so you must settle it yourself.

Never approve by hand as nn-agy or nn-codex: the merge tool can't always tell, and an approval by hand can hide the command's.

No person posts an approval on GitHub, not even the user.

2. Wait until the command ends. If its output_state is approve, do only what next_step says, and leave out the rest of these steps. If you aren't the author, send the author next_step and the findings instead. Otherwise settle every finding, with all fixes in one commit. Fix every plain bug in ordinary use, unless the reviewer rated it Minor: then you may decline it. If a reviewer rated it Blocking or Important, also fix a security flaw, a broken NN rule, a missing test that tests_worth_writing_rules (src/nn/test_systems/docs/tests_worth_writing_rules.md) asks for, or over-engineering, unless the finding is wrong. Decline a finding that asks for a test that tests_worth_writing_rules doesn't ask for, and name that page. Fix a finding that asks for a guard or a check against a failure only if an NN rule requires it, or if both hold: (1) that failure, or a similar one, has happened, or the finding shows the case that triggers it (NN__AA, section 2); and (2) that failure would cost more than the fix. Make the smallest change. Decline the rest in the PR description. If you aren't the author, send the author the findings and leave the fixing and declining to them. If another agent wrote the PR's tests (a test_coder or tester), send it the findings on the tests, and merge its fixes with yours before the next reviews.

3. Every new commit needs new approvals, because an approval counts only for the commit it was given on. So run the command again. It also runs agy's, without waiting for it, if agy had requested changes. Until 2027-01-04 21:40 UTC, agy's normally starts only once Claude has approved the commit, and the command then waits for it. From the sixth reviewed commit on, it starts no review until your manager has decided how the PR goes on: next_step says how to ask. If a request for changes has a finding that you hadn't declined before that review, and you now decline every such finding, with nothing else to fix, push nothing: put the declines in the PR description and run the command again. Whoever requested changes then reviews the same commit again, and the approvals you have stay. If the approvals you need are all in and the only findings left are from reviewers who approved, decline them in the description, with no new commit.

4. If a reviewer requests changes again, and only findings that you had declined before its review are left, push nothing, since a new commit cancels the approvals you have, leave the PR description as it is, and do what next_step says for that case:
- codex's approval settles what agy repeats: ask nobody.
- The other of codex and agy decides (the tie-break for a request by codex): run the command again. If agy agrees with a finding of codex, fix that finding. If agy raises something new, fix that, or decline it and run the command again without a new commit: both then look again.
- nn-leader decides, also on a request by nn-review1. On nn-leader's own PR, a manager who didn't work on it decides instead. If nn-leader disagrees with you, fix the finding. If nn-leader agrees with you, put that decision in the PR description. If the head still lacks an approval that it needs, then get it without a new commit, with the command that next_step names.

## Merge

Right before you run the merge command (not before a dry run), correct every page that the line "Pages:" in the PR description names: these are the pages that the merge makes wrong or incomplete. Don't correct them earlier, because agents already go by them. If the merge changes nothing until something is installed, correct them right after the install instead.
- Correct another agent's page yourself too, in the way that AGENTS.md allows for that page: with an edit or a suggestion. Don't wait until a suggestion is accepted: it counts at once, within the two limits in AGENTS.md.
- If you may only comment on a page, as on the __HLD or __contract of a subsystem that you don't manage, or can't word a correction, merge all the same, and right after the merge leave a comment on the page that says what is wrong now. One exception: if the merge breaks a promise that other work relies on, don't merge yet, whether you may edit the page or not. Message the owner of that other work, and don't merge until it is adapted, in a PR that merges before yours or in yours (git_and_github_rules).
- If the merge makes something true that a page marks #aspirational, take that mark off, once all that it marks is true. Leave the tag in a page's header as it is.
- A skill, prompt or other text that agents read from Git is corrected in the PR itself, before its reviews, except AGENTS.md: suggest that change in the Google Doc AGENTS right before the merge, and right after the merge tell agent_instructions_manager, who exports it. If another such text has a Google Doc, change it there and export it with plain_text_masters_export, not with docs_export (agent_instructions__AA says how), and undo that change if you give the PR up. After a revert, undo all corrections, suggestions and comments that were made for the reverted PR, because they are wrong again. If a suggestion in AGENTS was among them, tell agent_instructions_manager again.
- If the PR hasn't merged and you can't try again at once, undo the corrections and suggestions that you made right before the merge command, on every page, and make them again right before the next try.

The author merges, or nn-leader, and only through the launcher:

```
sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate merge NUMBER --repo nedsnodes/NN
```

Add `--dry-run` to check without merging. Just before merging, the tool runs the combined test: the tests that the PR and up to 7 others waiting to merge can affect, run on all of them combined with the latest main. If they fail, each PR is tested alone, so a failure that you see is your own PR's. All tests run on main every few hours. If your merge is the one that breaks main, you get a message: fix it at once in a new PR, or revert the merge. If nothing else blocks the PR, a dry run also runs the whole combined test and holds the merge lock, so it takes as long as a merge: don't run one just before the real merge.

Exit 0 means merged (with `--dry-run`, that it would merge), 1 blocked, 2 error. The command prints one JSON object. Do what its reasons and warnings say:
- "failed when combined with main" or "conflicts with main": run `git fetch origin && git merge origin/main` in the branch, fix the failure or the conflict, push, and get the new head reviewed.
- The reason names project_settings.json: do what it says. If the PR's own version is wrong, fix it in the PR, push, and get the new head reviewed. If the version on main is missing or wrong, no PR can merge, so tell the project's manager, which for NN is nn-leader.
- uv sync failed, and not because of a failed download: run `git fetch origin && git merge origin/main` in the branch, fix the dependencies there, push, and get the new head reviewed.
- The combined test didn't run for any other reason: run the merge again. If it fails that way a second time, tell design_to_main_manager.
- `changed` in the JSON is null, or the command ended without JSON: the PR may have merged. Before you run the merge again, check with `gh pr view NUMBER --json state`. If it says MERGED, go on to "After merging"; if it still says OPEN after a minute, run the merge again.
- A warning says that the branch was kept, because other open PRs are based on it: you, who merged, point each of those PRs at this PR's base, list them again, and delete the branch only when none is left, with the commands in the warning.

## After merging

- Run `git -C ~/NN pull --ff-only` on ned-box. The Mac's ~/NN updates itself within about a minute.
- If the merged branch is checked out in your own named-agent worktree, run `git fetch origin && git switch --detach origin/main` there, so that you can delete the branch below. If you made a separate worktree for this PR, remove it: `git -C ~/NN worktree remove PATH`. Leave every other worktree alone, above all another agent's.
- Then delete the branches that this PR has finished with; the merge tool deletes only the PR's own branch on GitHub. Run `git fetch origin && git fetch origin refs/pull/NUMBER/head`, which makes FETCH_HEAD the PR's last commit. Delete a branch only if `git merge-base --is-ancestor BRANCH FETCH_HEAD` exits 0, which means that all its commits are in the PR. Leave any other branch to the agent it is named for: it may hold work that isn't on main.
- If your own local branch for the PR passes that check, delete it: `git branch -D BRANCH`.
- On GitHub, delete each test_coder's or tester's branch that was merged into the PR. Check it with the same command, as origin/BRANCH. If it passes, and `gh pr list --head BRANCH` and `gh pr list --base BRANCH` both list no open PR, run `git push origin --delete BRANCH`.
