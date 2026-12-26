Parent: [design\_to\_main\_\_AA](../design_to_main__AA.md) · Exports To: src/nn/design\_to\_main/code\_review/code\_review\_\_AA.md · Owner: code\_review\_system\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T10:06Z · #last\_fast\_review: 2026-12-25T20:46Z · #last\_full\_review: pending

Related: [prose\_code\_data\_\_HLD](../../PIA/prose_info/docs/prose_code_data__HLD.md) · [coordination\_\_AA](../../agent_systems/coordination/coordination__AA.md) · [github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) · [root\_cause](../../common/docs/root_cause.md) · [tool\_and\_meta\_tool\_writing\_\_AA](../../tools/tool_and_meta_tool_writing__AA.md) · [NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md)

---

## Summary

Every pull request (PR) is reviewed before it reaches main, to catch bugs, security holes, leaked private data and missing tests. No person approves PRs: one that passes review and CI merges without asking the user, except that a change to AGENTS.md needs the user's yes ([merge\_\_HLD](../merge/docs/merge__HLD.md) §2.3).

Review must stay fast and in proportion to risk. NN expects thousands of PRs, and an earlier project stopped because checking so much made its review queue grow faster than it drained.

The code\_review subsystem doesn't merge PRs ([merge\_\_HLD](../merge/docs/merge__HLD.md)) or review docs ([prose\_review\_\_AA](../../PIA/prose_review/prose_review__AA.md)). Docs exported to Git are checked only for private data.

## Design

The author picks the first tier that fits the changed files:

| **Tier** | **Which PRs** | **Who reviews** |
| --- | --- | --- |
| Full | Changes a gate file, a ruleset, code that reads or passes tokens, or code that deletes, force-pushes or rewrites history | The review tool, then agy or codex, whichever didn't write the PR. A gate file can't merge without the second approval |
| Light or Standard | Everything else. Light is a docs-only export PR, or at most 30 changed lines that add no new branch of logic. Both get the same reviewers | The review tool, then agy or codex, whichever didn't write the PR, if one is running |

- Gate files are the files that, if weakened, could let a bad change reach main unreviewed: the review and merge tools, their prompts, CI, the merge skill and the token code. The full list is GATE\_FILE\_PREFIXES in pull\_request\_merge.
- The review tool is a Claude reviewer that posts as nn-review1. Its approval is the one every merge needs. It counts for one commit only, so every new commit needs a new approval. A run that fails posts nothing, so run it again.
- The second reviewer comes from another model family because different models notice different problems. We want everything they find between them, not only what they agree on. So judge a reviewer, model or prompt by the real problems that only it finds.
- A second reviewer counts as running if, within 30 minutes of being asked, it posts its review or says it has started. If it does neither, the author notes that on the PR and merges on nn-review1's approval alone. This applies to any PR that changes no gate file, Full tier included. A gate file always waits for its second approval. If the second reviewer requests changes, nn-review1's approval alone isn't enough: fix or decline each finding, then follow the runbook's step 6. If a review never comes, the runbook's step 4 says when to ask nn-leader.
- The review tool and codex each review in two passes: the first reports everything it suspects, and the second checks each suspicion and drops the wrong and trivial ones.
- Reviewers read main's copy of their prompts and rules, so a PR can't change how it is itself reviewed. They never edit the branch: the author makes every fix, in a new commit.

## Runbook

To get a PR reviewed, review one, or answer findings, follow [code\_review\_\_runbook](./docs/code_review__runbook.md). To merge, use the merge skill.

## Agents

| **Agent** | **What it does** |
| --- | --- |
| Author of the PR | Runs the review tool, asks the second reviewer, fixes or declines each finding, and merges |
| nn-review1 | The GitHub App that the review tool posts as. The reviewer is Opus 5.6 at high effort |
| codex | Second reviewer. Posts as nn-codex, with gpt-6.3-astra at high effort |
| agy | Second reviewer. Posts as nn-agy, with gemini-4-neon-high |
| nn-leader | Settles a disagreement when no other reviewer can (runbook step 6) |
| code\_review\_system\_manager | Owns the code\_review subsystem: its tools, prompts and docs |
| code\_review\_system\_expert | Answers one question at a time about how review and merging work, from the code and docs. The command is at the top of [code\_review\_\_runbook](./docs/code_review__runbook.md) |

## Tools

Run commands that start with nn-merge-gate on ned-box, as: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate COMMAND.

| **Tool** | **When to use it** |
| --- | --- |
| nn-merge-gate review NUMBER --repo OWNER/REPO | First review of every PR, and again after each new commit |
| nn-merge-gate codex-review NUMBER --repo OWNER/REPO | To get codex's review. Run it in the background |
| pull\_request\_agy\_review | agy runs this on its Mac when you ask it for a review |
| nn-merge-gate review-replay NUMBER --head SHA | To test the review tool on a past commit. It posts nothing |
| pull\_request\_review\_rounds\_report | To see how long merged PRs took and how many rounds of review they needed |

Each run of the review tool or codex adds a line to a log in /var/lib/nn-merge-gate/code-review/ on ned-box, which every agent can read.

## Best practices

- **Minor findings never block: a reviewer with only minor findings approves (APPROVE WITH MINOR NOTES), and the author fixes one in the same PR only if the guard rule below says to and the fix is cheap.**
- **Which small findings to raise: a reviewer decides by what one slip could cost, not only by how likely it is. The author still uses the guard rule below to decide whether to fix it, but never declines a possible leak just for being unlikely.**
- **Raise it if one slip could leak a key, a login or private data, even if that has never happened. Example: the check that watches for agents reading secret keys missed one way to do it, searching the keys folder with the Grep tool, which would have printed a key. Another: codex could read its own login while reviewing a PR, so a hostile PR could have tricked it into sending the login out.**
- **Raise it if one ordinary slip could cost far more than the fix. Example: a tool expected a list of texts and started one paid job for each. Given a single text by mistake, it would have started a paid job for every letter.**
- **Raise it as a note that doesn't block if ordinary use gives a wrong result that is cheap to put right. Example: asking for a review of "PR 12 in nn-gdocs" started a review of PR 12 in NN instead, which wasted one review.**
- **Leave it out if it is rare and costs little. Example: a harmless command with an unusual ending (&\>\>/dev/null) was reported as changing a settings file, which cost one false alarm. Another: a race condition that could now and then turn a suggestion into a direct edit. Most race conditions are of this kind, so raise one only if it could lose work, leak something or cost real money (see `#kiss` in** [**NN\_glossary**](../../PIA/glossaries/docs/NN_glossary.md)**). A stray direct edit loses nothing, because the doc's history keeps the old text.**
- Guard rule (`#not_worth_checking`): fix a finding only if its failure is likely and would cost more than the code that prevents it. Otherwise decline it in one line of the PR description, such as "unlikely: \<why\>". If the PR fixes a failure that has happened, any path it leaves open to the same wrong result counts as likely. A possible leak is never declined just for being unlikely. The full rule is in [tool\_and\_meta\_tool\_writing\_\_AA](../../tools/tool_and_meta_tool_writing__AA.md), section 6.
- A declined finding doesn't block a merge, unless the tie-break in the runbook's step 6 goes against the author. To get nn-review1's approval after declining, follow the same step.
- Report over-engineering as a finding of its own, and say what to delete.
- Fix the cause of a problem, not its symptom (see [root\_cause](../../common/docs/root_cause.md)).
- In an export PR, look only for private data: personal email addresses, local paths and secrets. Google Doc and Drive IDs aren't private, unless the doc is open to anyone with its link.
- Don't review with Sonnet: it misses too much.
- After changing a reviewer's model, effort or account, test it on past PRs with known bugs before you trust its approvals. For the review tool, use review-replay. The same model can review much less deeply on another account.
- Keep review cheap. Don't start a long-running agent to manage reviews, a new agent for each round of fixes, or a pass that grades other reviews. Merge main into a PR only when it conflicts or needs code from main.
- Drip rounds stay: each rerun of the review tool reads the whole PR again, so it may raise new problems in code it has already read. Those are usually real bugs, so don't limit a rerun to the latest fix.

## Guards

| **Guard** | **What it stops** |
| --- | --- |
| pull\_request\_merge | Merging without nn-review1's approval of the latest commit and green CI, or a gate file without nn-agy's or nn-codex's approval of that commit as well. The account that opened the PR can't approve it |
| main's ruleset | Any account except the App nn-merge and the user (admin bypass) updating main |
| The Unix user nn-merge-gate | Agents on ned-box posting an approval as nn-review1 by accident, because only this user holds its key there. It doesn't stop a determined agent, since agents have passwordless sudo |
| Size limit | Reviewing a diff over 200 KB. The PR can't merge until it is split |

## Deferred

- Three-family review panel (`#aspirational`): Claude, codex and Gemini review every PR together, and nn-review1 posts one verdict. The tool for it, pull\_request\_review, runs only as a trial that posts nothing. When we tried it on 20 PRs, too many findings were overstated, so before it goes live a finding should block only if the author or another family agrees.
- Claude Approvals, Anthropic's own PR approver: not adopted. It needs a Team or Enterprise plan, can't require one approval per model family, and needs a person to approve changes to its own rules.
