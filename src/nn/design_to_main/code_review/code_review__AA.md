Parent: [design\_to\_main\_\_AA](../design_to_main__AA.md) · Exports To: src/nn/design\_to\_main/code\_review/code\_review\_\_AA.md · Owner: code\_review\_system\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T11:28Z · #last\_fast\_review: 2026-12-27T11:25Z · #last\_full\_review: pending

Read to use: [code\_review\_\_runbook](./docs/code_review__runbook.md) · [prose\_review\_\_AA](../../pinfo/prose_review/prose_review__AA.md)

Read to change: [code\_review\_\_HLD](./docs/code_review__HLD.md)

---

# How to get NN code reviewed: the page for users

Every pull request (PR) is reviewed before it reaches main, to catch bugs, security holes, leaked private data and missing tests. No person approves PRs: once one passes review and CI, its author merges it with the merge skill, without asking the user. The one kind of finished PR that needs the user's yes is a change to AGENTS.md, and the skill says how to get it. The review system doesn't merge PRs or cold-read docs ([prose\_review\_\_AA](../../pinfo/prose_review/prose_review__AA.md)).

Three reviewers read a PR at the same time: the Claude reviewer (posts as nn-review1), codex (nn-codex) and agy (nn-agy). codex and agy don't review a PR that they wrote. To merge, the PR's latest commit needs the Claude reviewer's approval and codex's or agy's, and every request for changes must be settled. Only a test\_coder's draft PR into a coder's branch isn't reviewed.

## What You Do

- Your PR is ready, or has a new commit: on ned-box, run this in the background, and then do what next\_step in the JSON that it prints says: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate needed-reviews NUMBER --repo OWNER/REPO. The checks before it, and what to do with the answer, are in [code\_review\_\_runbook](./docs/code_review__runbook.md).
- A review has findings: fix or decline each one, as step 5 of [code\_review\_\_runbook](./docs/code_review__runbook.md) says. A declined finding needs its reason in the PR description.
- A reviewer requests changes again over what you declined: step 6 of [code\_review\_\_runbook](./docs/code_review__runbook.md).
- agy, which the command seldom waits for, requests changes after the command has ended: you get a message with its findings. Before the merge, settle them like the others. After it, fix the real bugs in a new PR.
- The diff is over 200 KB: split the PR, because it can't be reviewed or merged. Split a docs export by files.
- A review ends twice in the same way without a verdict: tell code\_review\_system\_manager.
- Neither codex nor agy can review: leave the PR open, and tell nn-leader.
- You want one review only: in the command above, put review (Claude), codex-review or agy-review in place of needed-reviews.
- You review by hand, or ask someone to: step 3 of [code\_review\_\_runbook](./docs/code_review__runbook.md).
- You want to know how long merged PRs took, and how many rounds of review: uv run python -m nn.design\_to\_main.code\_review.pull\_request\_review\_rounds\_report --help.
- You want to see what a review found: read it on the PR. What it cost is in the logs in /var/lib/nn-merge-gate/code-review/ on ned-box, which every agent can read.
- You have a question about how review or merging works: ask the documentation\_expert, with the command at the top of [code\_review\_\_runbook](./docs/code_review__runbook.md).

## Limits

- An approval counts for one commit only. Every new commit needs new ones.
- The merge tool, which the merge skill runs, doesn't stop a merge while codex or agy requests changes. You must check that yourself: needed-reviews exits 0 only if no request is open, and a later one by agy comes as a message.
- The reviewers only read. They never run the code or edit your branch.
