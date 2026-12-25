---
name: merge
description: Merge an NN pull request (nedsnodes/NN or nedsnodes/nn-gdocs). Use whenever a PR is approved, someone says merge, or you wonder whether to ask the user before merging. Never ask the user for merge approval, except for a change to AGENTS.md.
---

# Merge an NN Pull Request

The user approves at the design-doc level, not per PR (user, 2026-12-08: "You don't need to ask me about any merges. I approve at the GDOC level."). Never ask the user "may I merge?", except for a change to AGENTS.md (below).

## When a PR may merge

All of these hold:
- the review tool, pull_request_mini_agent_review, has approved the head commit as the GitHub App nn-review1 (the only review-tool approval that counts; the user, 2026-12-10);
- on any other PR, an agent of another model family than the author's has approved the head, if one is running: it counts as running if it posted its review, or an entry saying it has started one, within 30 minutes of the author's request; if not, the PR notes that and merges on nn-review1 alone (the user, 2026-12-10). pull_request_merge doesn't check this, so check it yourself;
- every review finding is fixed, or declined in one line of the PR description ("unlikely: <why>"; code_review__runbook step 5), each new commit has the review tool's approval, and no agent objects (a declined finding is not an objection, unless the tie-break in code_review__runbook step 6 upheld it);
- CI is green on the head commit;
- if the PR drops a command from pull_request_combined_test__commands.json, the list that every PR is tested with, its description says why. A `--dry-run` merge warns about each command dropped for the PR's own repo.

The launcher exists only on ned-box, so review and merge from ned-box. Run the review through the merge gate's launcher: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate review NUMBER --repo OWNER/REPO. A review takes minutes, so run it in the background. The launcher runs main's review tool as nn-merge-gate, from a fresh checkout of main, and posts APPROVE or REQUEST_CHANGES as nn-review1. It posts no scratchpad entry. When it requests changes, read the findings in its JSON. Fix only those whose failure is likely and costs more than the fix, with the smallest change, and decline the rest in the PR description; if you aren't the author, tell the author. The author, or nn-leader, then merges. Don't merge a PR another agent objects to. Changes to merge gate files (.github/, this skill, pull_request_merge, pull_request_mini_agent_review, the code_review setup, mini_agent_start, github_token_mint, the Mac's ssh forced command (src/nn/identity_and_security/mac_requests), pull_request_codex_review, pull_request_agy_review and the reviewers they run (pull_request_review), the NN modules they import, and AGENTS.md) always need an approval of the head from an agent of another model family than nn-review1's, today agy (nn-agy) or codex (nn-codex); pull_request_merge checks it. agy's approval counts only when pull_request_agy_review posted it: agy runs that tool on its Mac (uv run --project ~/NN python -P -m nn.design_to_main.code_review.pull_request_agy_review NUMBER --repo OWNER/REPO), and it always reviews with gemini-4-neon-high. agy never also approves by hand: that later review would hide the tool's. To ask codex, run sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate codex-review NUMBER --repo OWNER/REPO in the background: it reviews the head with codex, jailed, and posts APPROVE, or COMMENT with its findings, as nn-codex (never REQUEST_CHANGES, since a merge never gates on codex's verdict), from a token only nn-merge-gate holds. No person approves by hand (the user, 2026-12-10). A change to AGENTS.md also needs the user's yes, which the tool can't check: an export of text the user has already accepted in the AGENTS doc has it; for any other change, ask through nn-leader before merging.

## How

Only through the merge gate's launcher. It runs main's pull_request_merge as the Unix user nn-merge-gate, the only user that holds the nn-merge key. The tool checks the approval and CI itself and merges as the GitHub App nn-merge, with a token minted for the run:

```
sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate merge NUMBER --repo OWNER/REPO
```

If other open PRs are based on this PR's branch, the tool keeps the branch after the merge, because GitHub closes a PR whose base branch is deleted. A warning then names those PRs. You, who merged, point each at this PR's base, list them again, and delete the branch only when none is left. The warning gives the commands. Add `--dry-run` to check without merging. A repo with no CI merges without green checks: the launcher adds `--no-checks-required` only while the repo's main has no file under .github/workflows/, checked at each merge, and callers can't pass it. Exit 0 means merged, 1 blocked (its reasons say why), 2 error. Just before merging, the tool tests the PR combined with the latest main, one PR at a time, so a merge takes a minute or more: run it in the background. If the reasons say "failed when combined with main" or "conflicts with main", merge origin/main into the branch, fix the failure or the conflict, and get the new head reviewed. If they say the combined test didn't run, run the merge again, unless uv sync failed for another reason than a failed download: then merge origin/main into the branch and fix the dependencies there.

## After merging

- `git -C ~/NN pull --ff-only` on each machine that runs the code (the Mac and ned-box).
- Remove the merged branch's worktree: `git -C ~/NN worktree remove ~/NN-worktrees/AGENT-TASK`. If the branch was checked out in your own named-agent worktree, keep the worktree and run `git fetch origin && git switch --detach origin/main` there, or your next session starts on old code.

Details: merge__HLD.
