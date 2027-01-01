Owner: code_review_system_manager

Parent: [design\_to\_main\_\_AA](../design_to_main__AA.md)

To use or change code\_review, read: [code\_review\_\_runbook](./docs/code_review__runbook.md) · [prose\_review\_\_AA](../../pinfo/prose_review/prose_review__AA.md) (how the prose in a change is reviewed)

To change how code\_review itself works (its rules, code or tests), also read: [code\_review\_\_HLD](./docs/code_review__HLD.md)

---

# How to get NN code reviewed: the page for each subsystem\_consumer

Every pull request (PR) is reviewed before it reaches main, to catch bugs, security holes, leaked private data and missing tests. No person approves PRs: once one passes review and CI, its author merges it with the merge skill, without asking the user. The review system doesn't merge PRs or cold-read docs ([prose\_review\_\_AA](../../pinfo/prose_review/prose_review__AA.md)).

Three reviewers read a PR of `NN` (in another project, its project\_settings.json can say that only Claude does): codex (posts as nn-codex), agy (nn-agy) and the Claude reviewer (`nn-review1`). Not every PR needs all three, and some wait for others: run\_reviews (below) knows which ones the PR needs now and starts them in the right order, so wait for the command to end before you merge. [pull\_request\_needed\_reviews\_\_HLD](./docs/pull_request_needed_reviews__HLD.md) has the details. To merge, the PR's latest commit needs the Claude reviewer's approval and, unless only Claude reviews the project or the PR goes the short way ([merge\_\_HLD](../merge/docs/merge__HLD.md)), codex's or agy's, and every request for changes must be settled, as step 6 of the runbook says. Only a draft PR that brings tests into a coder's branch isn't reviewed by itself: its commits are reviewed in the coder's PR.

## What You Do

- Your PR is ready, or has a new commit: do step 1 of the runbook, then run this on ned-box in the background, and do what next\_step in the JSON that it prints says: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate run\_reviews NUMBER --repo OWNER/REPO. The checks before it, and what to do with the answer, are in [code\_review\_\_runbook](./docs/code_review__runbook.md).
- A review has findings: fix or decline each one, as step 5 of [code\_review\_\_runbook](./docs/code_review__runbook.md) says. A declined finding needs its reason in the PR description.
- A reviewer requests changes again over what you declined: step 6 of [code\_review\_\_runbook](./docs/code_review__runbook.md).
- agy, which the command seldom waits for from 2027-01-04 21:40 UTC on, requests changes after the command has ended: you get a message with its findings, which says what to do before the merge. If the PR is already merged, fix the real bugs in a new one. If private data or a secret got out, act at once, as the git-and-github skill says.
- The PR's whole diff is over 200,000 bytes (git diff origin/main...HEAD \| wc -c, with the PR's base branch in place of main if it is stacked on another PR): split the PR, because it can't be reviewed or merged. Split a docs export by files.
- A review ends twice in the same way without a verdict: tell code\_review\_system\_manager.
- The PR needs codex's or agy's approval, and neither can review: leave the PR open, and tell nn-leader.
- You want one review only: in the command above, put claude\_review (Claude), codex\_review or agy\_review in place of run\_reviews. It counts like the same review by run\_reviews, which you still run before the merge.
- You review by hand, or ask someone to: step 3 of [code\_review\_\_runbook](./docs/code_review__runbook.md). Such a review replaces none of the approvals that a merge needs.
- You want to know how long merged PRs took, and how many rounds of review: uv run python -m nn.design\_to\_main.code\_review.pull\_request\_review\_rounds\_report --help.
- You want to see what a review found: read it on the PR. What it cost is in the logs in /var/lib/nn-merge-gate/code-review/ on ned-box, which every agent can read.
- You have a question about how review or merging works: search \~/NN-pages, first [code\_review\_\_HLD](./docs/code_review__HLD.md) and [merge\_\_HLD](../merge/docs/merge__HLD.md).

## Limits

- An approval counts for one commit only. The latest commit needs its own. Before the sixth reviewed commit of a PR, and every third one after it, your manager decides how the PR goes on, if a request for changes is still open: next\_step says so, and how to ask.
- The merge tool, which the merge skill runs, doesn't stop a merge while codex or agy requests changes. You must check that yourself: run\_reviews exits 0 only if no request is open, and a later one by agy comes as a message.
- The reviewers only read. They never run the code or edit your branch.

## Child Pages

Open only the page that your job needs.

- [code\_review\_\_runbook](./docs/code_review__runbook.md): how to get a pull request reviewed, and how to review one
