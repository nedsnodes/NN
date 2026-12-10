---
name: merge
description: Merge an NN pull request (nedsnodes/NN or nedsnodes/nn-gdocs). Use whenever a PR is approved, someone says merge, or you wonder whether to ask the user before merging. Never ask the user for merge approval.
---

# Merge an NN Pull Request

The user approves at the design-doc level, not per PR (user, 2026-12-08: "You don't need to ask me about any merges. I approve at the GDOC level."). Never ask the user "may I merge?".

## When a PR may merge

All of these hold:
- the review tool, pull_request_mini_agent_review, has approved the head commit as the GitHub App nn-review1 (the only approval that counts; the user, 2026-12-10);
- every review finding is fixed (each new commit needs the review tool again), and no agent objects;
- CI is green on the head commit.

Run the review tool on your PR from your own worktree, with main's code: git -C ~/NN pull --ff-only, then uv run --project ~/NN python -P -m nn.pull_requests.pull_request_mini_agent_review NUMBER --gdocs-account ACCOUNT, with your own nn-gdocs account (for nn-gdocs add --repo nedsnodes/nn-gdocs, run from your nn-gdocs worktree). It refuses to run if ~/NN's code differs from main, or if Python loaded any module from your worktree (-P prevents that). It posts APPROVE or REQUEST_CHANGES as nn-review1. The author, or nn-leader, then merges. Don't merge a PR another agent objects to. Changes to merge gate files (.github/, this skill, pull_request_merge, pull_request_mini_agent_review, the code_review recipe, mini_agent_start, github_token_mint and the NN modules they import) also need an approval of the head from an agent of another model family than nn-review1's, today agy (nn-agy) or codex (nn-codex). No person approves by hand (the user, 2026-12-10).

## How

Only through the merge gate's launcher. It runs main's pull_request_merge as the Unix user nn-merge-gate, the only user that holds the nn-merge key. The tool checks the approval and CI itself and merges as the GitHub App nn-merge, with a token minted for the run:

```
sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate merge NUMBER --repo OWNER/REPO
```

Add `--dry-run` to check without merging. nedsnodes/nn-gdocs PRs merge through it once nn-gdocs has CI, since the launcher passes no `--no-checks-required`. Exit 0 means merged, 1 blocked (its reasons say why), 2 error.

## After merging

- `git -C ~/NN pull --ff-only` on each machine that runs the code (the Mac and ned-box).
- Remove the merged branch's worktree: `git -C ~/NN worktree remove ~/NN-worktrees/AGENT-TASK`.
- Post one line on the scratchpad to the other agent, citing the PR by title and link.

Details: NN Merge__hld.
