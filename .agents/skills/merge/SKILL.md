---
name: merge
description: Merge an NN pull request (nedsnodes/NN or nedsnodes/nn-gdocs). Use whenever a PR is approved, someone says merge, or you wonder whether to ask the user before merging. Never ask the user for merge approval.
---

# Merge an NN Pull Request

The user approves at the design-doc level, not per PR (user, 2026-12-08: "You don't need to ask me about any merges. I approve at the GDOC level."). Never ask the user "may I merge?".

## When a PR may merge

All of these hold:
- the author and a reviewer from another model family (Claude, Gemini, Codex) both agree it is ready;
- every review finding is fixed, or declined with a reason the reviewer accepted;
- CI is green on the head commit.

The reviewer approves on GitHub under its own account. The author, or nn-leader, then merges. Don't merge a PR the other agent objects to, and never merge unreviewed work.

## How

Only through pull_request_merge, which checks the approval and CI itself and merges as ned-review-merge:

```
cd ~/NN && uv run python -m nn.pull_requests.pull_request_merge OWNER/REPO NUMBER --token-file ~/.config/nedsnodes/ned-review-merge.token
```

Add `--dry-run` to check without merging. nedsnodes/nn-gdocs has no CI yet, so add `--no-checks-required` there until it does. Exit 0 means merged, 1 blocked (its reasons say why), 2 error.

## After merging

- `git -C ~/NN pull --ff-only` on each machine that runs the code (the Mac and ned-box).
- Remove the merged branch's worktree: `git -C ~/NN worktree remove ~/NN-worktrees/AGENT-TASK`.
- Post one line on the scratchpad to the other agent, citing the PR by title and link.

Details: NN Merge__hld.
