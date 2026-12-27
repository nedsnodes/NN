Parent: [design\_to\_main\_\_AA](../design_to_main__AA.md) · Exports To: src/nn/design\_to\_main/code\_review/code\_review\_\_AA.md · Owner: code\_review\_system\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T07:36Z · #last\_fast\_review: 2026-12-27T04:45Z · #last\_full\_review: pending

Related: [prose\_code\_data\_\_HLD](../../pinfo/docs_system/docs/prose_code_data__HLD.md) · [coordination\_\_AA](../../agent_systems/coordination/coordination__AA.md) · [github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) · [root\_cause](../../common/docs/root_cause.md) · [tool\_and\_meta\_tool\_writing\_\_AA](../../tools/tool_and_meta_tool_writing__AA.md) · [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md)

---

## Summary

Every pull request (PR) is reviewed before it reaches main, to catch bugs, security holes, leaked private data and missing tests. No person approves PRs: one that passes review and CI merges without asking the user, except that a change to AGENTS.md needs the user's yes ([merge\_\_HLD](../merge/docs/merge__HLD.md) §2.3).

Review must stay fast and in proportion to risk. NN expects thousands of PRs, and an earlier project stopped because checking so much made its review queue grow faster than it drained.

The code\_review subsystem doesn't merge PRs ([merge\_\_HLD](../merge/docs/merge__HLD.md)) or do the cold reads of docs ([prose\_review\_\_AA](../../pinfo/prose_review/prose_review__AA.md)). In most docs exported to Git, it looks only for private data and for text that would mislead an agent (Best practices, below).

## Design

Every PR, except a test\_coder's draft PR into a coder's branch, gets three reviews at the same time: by the Claude reviewer, codex and agy. codex and agy don't review a PR that they wrote, so such a PR gets only the other two. To merge, a PR needs the Claude reviewer's approval and codex's or agy's. The author waits for agy only if codex wrote the PR, codex can't review it, or agy has to break a tie between codex and the author (runbook step 6). If neither codex nor agy can review it, it stays open, and the author tells nn-leader. A change to AGENTS.md also needs the user's yes.

- The Claude reviewer is a program, pull\_request\_mini\_agent\_review, that posts as nn-review1. Some docs call it the review tool. No PR merges without its approval. If a run fails twice in the same way, tell code\_review\_system\_manager.
- An approval counts for one commit only, whoever gave it, so every new commit needs new ones.
- The reviewers come from three model families because different models notice different problems. We want everything they find between them, not only what they agree on. So judge a reviewer, model or prompt by the real problems that only it finds.
- The author runs needed-reviews, which starts these reviews at the same time on the same commit, and answers when the Claude reviewer and codex are done. It waits for agy too in the three cases above, but otherwise not, because agy usually takes longest.
- Then the author fixes or declines every finding: the fixes go in one new commit, and the declines in the PR description. After a new commit, the author runs needed-reviews again, and the Claude reviewer and codex review the PR again. If codex wrote the PR or can't review, agy does so in codex's place. If agy requested changes, it also reviews again, but the author doesn't wait for that, because codex's approval is enough (below).
- A request for changes that arrives before the merge must be settled first. One by the Claude reviewer or codex is settled when the same reviewer approves a later commit, an empty one if the author declined every finding. If that reviewer requests changes again, only over declined findings, someone else decides: agy about codex's request, when the author runs needed-reviews again without a new commit, and nn-leader about the Claude reviewer's. If they agree with the reviewer, the author fixes the finding. If agy approves the PR instead, codex's request is settled. If nn-leader agrees with the author, the Claude reviewer must still approve, so the author puts the decision in the PR description and pushes an empty commit.
- A request for changes by agy is settled when codex approves a later commit, because codex has then seen the fixes and read the declines. The runbook's step 6 gives the steps for every request and the exceptions, such as when codex wrote the PR. Its step 4 says what to do if a review can't run.
- If agy requests changes after needed-reviews has answered, late\_agy\_finding\_alert sends the author its findings. Before the merge, the author settles them like any others. After the merge, the author opens a new PR to fix those that are real bugs.
- All three review in two passes: the first reports everything it suspects, and the second checks each suspicion and drops the wrong and trivial ones.
- Reviewers read main's copy of their prompts and rules, so a PR can't change how it is itself reviewed. They never edit the branch: the author makes every fix, in a new commit.

## Runbook

To get a PR reviewed, review one, or answer findings, follow [code\_review\_\_runbook](./docs/code_review__runbook.md). To merge, use the merge skill. code\_review\_\_contract (Drive only) says what the review commands promise, and code\_review\_\_test\_plan (Drive only) how that is tested.

## Agents

| **Agent** | **What it does** |
| --- | --- |
| Author of the PR | Starts the three reviews, fixes or declines each finding, and merges |
| nn-review1 | The GitHub App that the Claude reviewer posts as. The model is Opus 5.6 at high effort |
| codex | Reviews every PR that it didn't write. Posts as nn-codex, with gpt-6.3-astra at high effort |
| agy | Reviews every PR that it didn't write. Posts as nn-agy, with gemini-4-neon-high |
| nn-leader | Settles a disagreement when no other reviewer can (runbook step 6), and is told when neither codex nor agy can review a PR |
| code\_review\_system\_manager | Owns the code\_review subsystem: its tools, prompts and docs |
| documentation-expert | Answers one question at a time about how review and merging work, as about any NN doc. The command is at the top of [code\_review\_\_runbook](./docs/code_review__runbook.md) |

## Tools

Run commands that start with nn-merge-gate on ned-box, with sudo -n -u nn-merge-gate /usr/local/bin/ in front, such as: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate needed-reviews NUMBER --repo OWNER/REPO. Run every review in the background.

| **Tool** | **When to use it** |
| --- | --- |
| **nn-merge-gate needed-reviews NUMBER --repo OWNER/REPO** | **To get every review that a PR still needs: first when it is ready, and again after each new commit. It runs a failed review once more, and prints one answer with the next step** |
| nn-merge-gate review NUMBER --repo OWNER/REPO | To get only the Claude reviewer's review |
| nn-merge-gate codex-review NUMBER --repo OWNER/REPO | To get only codex's review |
| nn-merge-gate agy-review NUMBER --repo OWNER/REPO | To get only agy's review |
| nn-merge-gate review-replay NUMBER --head SHA | To test the Claude reviewer on a past commit. It posts nothing |
| pull\_request\_review\_rounds\_report | To see how long merged PRs took and how many rounds of review they needed |
| late\_agy\_finding\_alert | Runs by itself every 2 minutes on ned-box: tells a PR's author when agy requests changes after needed-reviews has answered |

Each run of the Claude reviewer, codex or agy adds a line to a log in /var/lib/nn-merge-gate/code-review/ on ned-box, which every agent can read.

## Best practices

- **Minor findings never block: a reviewer with only minor findings approves (APPROVE WITH MINOR NOTES), and the author fixes a minor finding in the same PR only if the fix is cheap and the guard rule below doesn't rule it out.**
- Guard rule (`#not_worth_checking`): add a check, a retry, another guard or a test against a failure only if an NN rule requires it, or if both hold: (1) that failure, or a similar one, has happened, or you can show the case that triggers it ([NN\_principles](../../common/docs/NN_principles.md), section 2); and (2) it would cost more than the code that prevents it. A reviewer shows the case in the finding. A failure without one isn't reported, not even as rare or minor, and also not if it couldn't be undone. If a finding shows no case, decline it in one line of the PR description, such as "speculative: \<why\>". A plain bug is different: code that does the wrong thing in ordinary use is reported and fixed, even if it hasn't run yet. The full rule is in [tool\_and\_meta\_tool\_writing\_\_AA](../../tools/tool_and_meta_tool_writing__AA.md), section 6.
- A declined finding doesn't block a merge by itself, but a request for changes does until it is settled (Design, above).
- Report over-engineering as a finding of its own, and say what to delete.
- Fix the cause of a problem, not its symptom (see [root\_cause](../../common/docs/root_cause.md)).
- Review these like code: prompts, skills, AGENTS.md and the docs that the reviewers get as their rules (code\_review\_\_mini\_agent\_setup.json lists them). In other docs exported from Google Docs, look only for private data (personal email addresses, local paths and secrets) and for text that would mislead an agent. Private data is Blocking: it is taken out of the Google Doc, and the doc is exported again before the merge. The PR's earlier commits still show it to everyone, so the author also does at once what the git-and-github skill says about private data in a pushed commit. Report misleading text as Minor: its owner corrects the Google Doc, and the next export brings the fix to Git. Google Doc and Drive IDs aren't private, unless the doc is open to anyone with its link.
- Don't review with Sonnet: it misses too much.
- After changing a reviewer's model, effort or account, test it on past PRs with known bugs before you trust its approvals: it must find at least as many of them as the reviewer had before the change. For the Claude reviewer, use review-replay. To compare its prompts or rules before a change, use pull\_request\_review\_replay (its --help says how). Scripts for codex and agy, and what was already tested, are listed in \~/.local/state/nn-agents/code-review/README.md on ned-box. The same model can review much less deeply on another account.
- Keep review cheap. Don't start a long-running agent to manage reviews, a new agent for each round of fixes, or a pass that grades other reviews. Merge main into a PR only when it conflicts or needs code from main.
- Each rerun of the Claude reviewer reads the whole PR again, so it may raise new problems in code it has already read. Those are usually real bugs, so don't limit a rerun to the latest fix.

## Guards

| **Guard** | **What it stops** |
| --- | --- |
| pull\_request\_merge | Merging unless the latest commit has green CI, nn-review1's approval, and nn-codex's or nn-agy's. It also blocks while nn-review1's request for changes stands. The account that opened the PR can't approve it. It doesn't check two rules, so the author must: that every request for changes by codex or agy is settled (they post a request as a comment), and the user's yes to a change to AGENTS.md |
| main's ruleset | Any account except the App nn-merge and the user (admin bypass) updating main |
| The Unix user nn-merge-gate | Agents on ned-box posting an approval as nn-review1 by accident, because only this user holds its key there. It doesn't stop a determined agent, since agents have passwordless sudo |
| Size limit | Reviewing a diff over 200 KB. The PR can't merge until it is split. Split a docs export by files |

## Deferred

- Claude Approvals, Anthropic's own PR approver: not adopted. It needs a Team or Enterprise plan, can't require one approval per model family, and needs a person to approve changes to its own rules.
