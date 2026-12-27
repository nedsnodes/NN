Parent: [design\_to\_main\_\_AA](../design_to_main__AA.md) · Exports To: src/nn/design\_to\_main/code\_review/code\_review\_\_AA.md · Owner: code\_review\_system\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T03:06Z · #last\_fast\_review: 2026-12-26T23:46Z · #last\_full\_review: pending

Related: [prose\_code\_data\_\_HLD](../../PIA/prose_info/docs/prose_code_data__HLD.md) · [coordination\_\_AA](../../agent_systems/coordination/coordination__AA.md) · [github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) · [root\_cause](../../common/docs/root_cause.md) · [tool\_and\_meta\_tool\_writing\_\_AA](../../tools/tool_and_meta_tool_writing__AA.md) · [NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md)

---

## Summary

Every pull request (PR) is reviewed before it reaches main, to catch bugs, security holes, leaked private data and missing tests. No person approves PRs: one that passes review and CI merges without asking the user, except that a change to AGENTS.md needs the user's yes ([merge\_\_HLD](../merge/docs/merge__HLD.md) §2.3).

Review must stay fast and in proportion to risk. NN expects thousands of PRs, and an earlier project stopped because checking so much made its review queue grow faster than it drained.

The code\_review subsystem doesn't merge PRs ([merge\_\_HLD](../merge/docs/merge__HLD.md)) or do the cold reads of docs ([prose\_review\_\_AA](../../PIA/prose_review/prose_review__AA.md)). In most docs exported to Git, it looks only for private data and for text that would mislead an agent (Best practices, below).

## Design

Every PR, except a test\_coder's draft PR into a coder's branch, gets the same reviews: the review tool's (Claude), codex's and agy's, all at the same time. The author waits for agy's only when it is needed for the merge. codex and agy don't review a PR that they wrote. To merge, a PR needs nn-review1's approval and codex's or agy's. If neither codex nor agy can review it, it stays open, and the author tells nn-leader. A change to AGENTS.md also needs the user's yes.

- The review tool is a Claude reviewer that posts as nn-review1. No PR merges without its approval. If a run fails twice in the same way, tell code\_review\_system\_manager.
- An approval counts for one commit only, whoever gave it, so every new commit needs new ones.
- The reviewers come from three model families because different models notice different problems. We want everything they find between them, not only what they agree on. So judge a reviewer, model or prompt by the real problems that only it finds.
- The author runs needed-reviews, which starts the three reviews at the same time on the same commit, and answers when Claude and codex are done. agy usually takes longest, so a later request by agy reaches the author as a message, from late\_agy\_finding\_alert. After the merge, the author fixes a real bug that it names in a new PR. Then the author settles every finding: the fixes go in one new commit, and the declines in the PR description. A request for changes that arrives before the merge must be settled first, whichever of the three made it. After a new commit the author runs needed-reviews again: nn-review1 and codex look again (agy, if codex wrote the PR or can't review), and so does agy if it requested changes, but nobody waits for it. The runbook's steps 4 and 6 say what to do if a review can't run or a reviewer repeats a declined finding.
- All three review in two passes: the first reports everything it suspects, and the second checks each suspicion and drops the wrong and trivial ones.
- Reviewers read main's copy of their prompts and rules, so a PR can't change how it is itself reviewed. They never edit the branch: the author makes every fix, in a new commit.

## Runbook

To get a PR reviewed, review one, or answer findings, follow [code\_review\_\_runbook](./docs/code_review__runbook.md). To merge, use the merge skill. code\_review\_\_contract (Drive only) says what the review tools promise, and code\_review\_\_test\_plan (Drive only) how that is tested.

## Agents

| **Agent** | **What it does** |
| --- | --- |
| Author of the PR | Starts the three reviews, fixes or declines each finding, and merges |
| nn-review1 | The GitHub App that the review tool posts as. The reviewer is Opus 5.6 at high effort |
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
| nn-merge-gate review NUMBER --repo OWNER/REPO | To get only the review tool's review |
| nn-merge-gate codex-review NUMBER --repo OWNER/REPO | To get only codex's review |
| nn-merge-gate agy-review NUMBER --repo OWNER/REPO | To get only agy's review |
| nn-merge-gate review-replay NUMBER --head SHA | To test the review tool on a past commit. It posts nothing |
| pull\_request\_review\_rounds\_report | To see how long merged PRs took and how many rounds of review they needed |
| late\_agy\_finding\_alert | Runs by itself every 2 minutes on ned-box: tells a PR's author when agy requests changes after needed-reviews has answered |

Each run of the review tool, codex or agy adds a line to a log in /var/lib/nn-merge-gate/code-review/ on ned-box, which every agent can read.

## Best practices

- **Minor findings never block: a reviewer with only minor findings approves (APPROVE WITH MINOR NOTES), and the author fixes one in the same PR only if the fix is cheap and the guard rule below doesn't rule it out.**
- Guard rule (`#not_worth_checking`): add a check, a retry, another guard or a test against a failure only if an NN rule requires it, or if both hold: (1) that failure, or a similar one, has happened, or you can predict it, as you might for a new function or system; and (2) it would cost more than the code that prevents it. A reviewer who predicts a failure says why it is to be expected. That it is imaginable isn't enough for any kind of failure, not even one that can't be undone. Otherwise decline the finding in one line of the PR description, such as "speculative: \<why\>". If the PR fixes a failure that has happened, any path it leaves open to the same wrong result counts as having happened. A plain bug is different: code that does the wrong thing in ordinary use is reported and fixed, even if it hasn't run yet. The full rule is in [tool\_and\_meta\_tool\_writing\_\_AA](../../tools/tool_and_meta_tool_writing__AA.md), section 6.
- A declined finding doesn't block a merge by itself, but a request for changes does until it is settled. The runbook's step 6 says how to settle one when the reviewer doesn't accept the decline.
- Report over-engineering as a finding of its own, and say what to delete.
- Fix the cause of a problem, not its symptom (see [root\_cause](../../common/docs/root_cause.md)).
- Review prompts, skills, AGENTS.md and the docs that the reviewers get as their rules (code\_review\_\_mini\_agent\_setup.json lists them) like code. In other docs exported from Google Docs, look only for private data (personal email addresses, local paths and secrets) and for text that would mislead an agent. Private data is Blocking: it is taken out of the Google Doc, and the doc is exported again before the merge. Report misleading text as Minor: its owner corrects the Google Doc, and the next export brings the fix to Git. Google Doc and Drive IDs aren't private, unless the doc is open to anyone with its link.
- Don't review with Sonnet: it misses too much.
- After changing a reviewer's model, effort or account, test it on past PRs with known bugs before you trust its approvals: it must find at least as many of them as the reviewer had before the change. For the review tool, use review-replay. To compare prompts or rules for the review tool before a change, use pull\_request\_review\_replay (its --help says how). Scripts for codex and agy, and what was already tested, are listed in \~/.local/state/nn-agents/code-review/README.md on ned-box. The same model can review much less deeply on another account.
- Keep review cheap. Don't start a long-running agent to manage reviews, a new agent for each round of fixes, or a pass that grades other reviews. Merge main into a PR only when it conflicts or needs code from main.
- Each rerun of the review tool reads the whole PR again, so it may raise new problems in code it has already read. Those are usually real bugs, so don't limit a rerun to the latest fix.

## Guards

| **Guard** | **What it stops** |
| --- | --- |
| pull\_request\_merge | Merging unless the latest commit has green CI, nn-review1's approval, and nn-codex's or nn-agy's. It also blocks while nn-review1's request for changes stands. The account that opened the PR can't approve it. It doesn't check two rules, so the author must: that every request for changes by codex or agy is settled (they post a request as a comment), and the user's yes to a change to AGENTS.md |
| main's ruleset | Any account except the App nn-merge and the user (admin bypass) updating main |
| The Unix user nn-merge-gate | Agents on ned-box posting an approval as nn-review1 by accident, because only this user holds its key there. It doesn't stop a determined agent, since agents have passwordless sudo |
| Size limit | Reviewing a diff over 200 KB. The PR can't merge until it is split. Split a docs export by files |

## Deferred

- Claude Approvals, Anthropic's own PR approver: not adopted. It needs a Team or Enterprise plan, can't require one approval per model family, and needs a person to approve changes to its own rules.
