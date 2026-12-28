Owner: code_review_system_manager

Parent: [code\_review\_\_AA](../code_review__AA.md)

Read to use: [code\_review\_\_AA](../code_review__AA.md) · [code\_review\_\_runbook](./code_review__runbook.md)

Read to change: code\_review\_\_contract (Drive only) · [merge\_\_HLD](../../merge/docs/merge__HLD.md) · [mini\_agents\_\_HLD](../../../agent_systems/mini_agents/docs/mini_agents__HLD.md)

---

# How NN's code review works, and why: the design

For whoever changes the review tools, their prompts, models or rules, or reviews or tests that code. To get a PR reviewed, [code\_review\_\_AA](../code_review__AA.md) is enough. All that is described here is built, except what stands under "Not built yet". What each command promises is in code\_review\_\_contract (Drive only). What the merge tool checks before it merges is in [merge\_\_HLD](../../merge/docs/merge__HLD.md), section 2.3.

## 1. The Job

- The job: find the real problems in every pull request (PR) before it reaches main, fast and in proportion to risk. NN expects thousands of PRs, and an earlier project stopped because checking so much made its review queue grow faster than it drained.
- What makes it happen: pull\_request\_merge merges nothing without the Claude reviewer's approval and codex's or agy's, so an author can't forget the review. The author has to start it, with needed-reviews. Its answer says in next\_step what to do, and the author runs it again after each new commit.
- Who reads what: authors read [code\_review\_\_AA](../code_review__AA.md) and [code\_review\_\_runbook](./code_review__runbook.md). The reviewers get the runbook as one of their rules, in the second pass (section 3). Whoever changes review reads this page.

## 2. Who Reviews, and Whom the Author Waits For

| **Reviewer** | **Model** | **Posts as** | **Which PRs** |
| --- | --- | --- | --- |
| Claude reviewer (the review tool, pull\_request\_mini\_agent\_review) | Opus 5.6 at high effort, set in code\_review\_\_mini\_agent\_setup.json | The GitHub App nn-review1: an approval or a request for changes | Every PR |
| codex (pull\_request\_codex\_review) | gpt-6.3-astra at high effort | nn-codex: an approval, or a comment that requests changes | Every PR that it didn't write |
| agy (pull\_request\_agy\_review) | gemini-4-neon-high | nn-agy: like codex | Every PR that it didn't write |

- A test\_coder's draft PR into a coder's branch gets no review, because its commits are reviewed in the coder's PR.
- needed-reviews (pull\_request\_needed\_reviews) works out from the reviews on GitHub who must still review the head (the PR's latest commit), and starts them at the same time on that commit. On a PR's first commit those are all three, without codex or agy if it wrote the PR. After a new commit they are Claude and codex, and agy too if its last review requested changes. agy takes codex's place if codex wrote the PR or can't review, meaning that its review failed twice. If the PR conflicts with its base branch, no review starts until the author has merged that branch in, because the merge is a new commit and needs a whole new round.
- The author waits for Claude and codex, but not for agy, which is the slowest and seldom finds something that the other two don't. The exceptions: codex wrote the PR or can't review, or agy has to break a tie (section 5). If agy requests changes after needed-reviews has printed its answer, late\_agy\_finding\_alert, a timer that runs every 2 minutes on ned-box, sends its findings to the agent that the PR's branch is named for.
- Three model families review, because different models notice different problems. We want everything that they find between them, not only what they agree on. So judge a reviewer, a model or a prompt by the real problems that only it finds.
- The Claude reviewer posts on GitHub and messages nobody. Whoever runs it on another agent's PR tells that agent.

## 3. How One Review Runs

This holds for all three reviewers, except where a point names one.

1. The tool reads the PR and stops if it is closed, if its diff is over 200,000 bytes, or if this reviewer already has a standing review of this head against this base branch. A dismissed review doesn't count, so the commit can then be reviewed again.
2. The brief carries the PR's description and diff as data, each inside a backtick fence longer than any run of backticks in it. So an author can't close the fence and turn their text into instructions to a reviewer whose approval gates the merge.
3. The first pass reports everything it suspects. It gets none of NN's rules, and isn't asked for evidence: when it was, it brought only a third of the suspicions (real-case-2026-12-27).
4. The second pass gets the rules (the files that code\_review\_\_mini\_agent\_setup.json lists), the brief and the suspicions. It checks each one, and drops the wrong and trivial ones. Claude's also looks for what isn't a defect, such as broken rules, missing tests and over-engineering. codex's and agy's look for nothing new. Claude's review decides on what isn't a defect, so codex and agy rate that as minor, except exposed private data and an out-of-date Git & GitHub doc. If codex's or agy's first pass found nothing, it has no second.
5. Code looks up the evidence, drops the findings without it, and sets the verdict from those that are left (section 4).
6. The tool logs the run and posts the review, pinned to the commit. If the PR was closed, or its commit or base branch changed meanwhile, codex's and agy's tools don't post an approval. They still post a request for changes if the PR only got a new commit or was merged, because its author can still fix a real bug. Claude's tool posts its verdict all the same, and the marker shows which commit it is for. The review's last line is a marker with the commit, the base branch and the verdict. needed-reviews reads every marker, and pull\_request\_merge those of approvals.
- The rules and prompts come from main, never from the PR, so a PR can't change how it is itself reviewed. The merge gate's launcher runs main's code ([merge\_\_HLD](../../merge/docs/merge__HLD.md), section 2.3). The review tool also refuses to run if src/nn differs from origin/main. codex's and agy's tools don't check that, and rely on the launcher.
- Reviewers only read. They get the files of the head commit. Claude and agy have only tools that read. codex could run commands, but its prompt forbids running the repository's code. codex and agy run in a bwrap jail that hides the machine's keys and private folders, except the reviewer's own login. codex gets a copy of its login, which is saved back if codex refreshes it, and agy can only read its login.
- The logs are in /var/lib/nn-merge-gate/code-review/: pull\_request\_mini\_agent\_review.jsonl for Claude, pull\_request\_review.jsonl for codex and agy. Each run adds a line with its time, its tokens and the findings that were dropped for lack of a quote. The findings that were kept are there in full only for codex and agy. Claude's line has their number, and their text is in the review on the PR.

## 4. Rules

| **Rule** | **What it says** | **Why, with the case** | **What the code does** | **Example** |
| --- | --- | --- | --- | --- |
| real\_case | A finding about a failure quotes the real case that triggers it, and a finding about a broken rule quotes the rule. Otherwise nobody sees it, not even as minor. A failure that could lose data or leak a secret is no exception. Private data that stands in the PR itself is another kind, exposed\_data, and needs no quote | Forbidding speculation in the prompt didn't stop it: NN PR 769 was asked for changes round after round over made-up password cases | drop\_findings\_without\_evidence, in the review tool, looks for the quote in the named file of the head, in the PR's description and in the rules. The finding's kind says whether it needs one: failure and broken\_rule do. The others don't: missing\_test, over\_engineering, exposed\_data and git\_doc. An answer with another kind is unusable: nothing is posted, and it counts as a failed review | Dropped: "if a user ever pastes a password". Kept: a finding that quotes the timer which gives the faulty code its input |
| verdict\_from\_findings | A review requests changes only if a blocking or important finding is left, whatever the reviewer said | Without it, a reviewer whose findings were all dropped would still request changes. The test manager found that in codex's and agy's tools before NN PR 814 was merged | The same function sets the verdict | Only minor findings: approve |
| message\_text\_is\_minor | A missing check on the text of a message is always minor | It alone asked for changes on 6 of 14 replayed commits of NN PRs 763 and 769, and each request costs a round | Only the prompt says so: no code checks this | "The test doesn't assert the second line of the error": minor |
| only\_tests\_worth\_writing | A reviewer asks for a missing test only if [tests\_worth\_writing\_rules](../../../test_systems/docs/tests_worth_writing_rules.md) asks for it, also where another page asks for more. It still reports a defect in the code itself, whether or not a test for it is wanted | Of 124 missing-test findings that authors fixed from 2026-12-11 to 12-27, 63 were about tests that these rules leave out. In 33 of the 455 rounds in that time, such tests were all that was wrong | Only the prompt says so. The page is one of the rules that every second pass gets, always from main | No test that a refusal exits 2 and not 1: not reported. No test that a new folder of the `merge gate` is protected: important, in Claude's review |
| approval\_for\_one\_commit | An approval counts for one commit and one base branch | A new commit, or another base branch, brings in changes that the reviewer never saw. A stacked PR that is moved onto main is such a case ([merge\_\_HLD](../../merge/docs/merge__HLD.md), section 2.3) | The marker names both. The merge tool checks it, but accepts an approval by nn-codex that has no marker ([merge\_\_HLD](../../merge/docs/merge__HLD.md), section 2.3) | A PR moved from another branch onto main needs new reviews |
| git\_doc\_named | A PR that changes how `NN` uses Git or GitHub names in its description which of [git\_and\_github\_rules](../../git_and_github/git_and_github_rules.md), [merge\_\_HLD](../../merge/docs/merge__HLD.md), [code\_review\_\_HLD](./code_review__HLD.md) and [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) it updated. A PR that updates the merge skill or the git-and-github skill needn't. A missing name is always blocking | Agents work from these docs, so an outdated one misleads them. The two skills are such texts themselves: codex blocked `NN` PR 1009 twice, though it had changed only a waiting time that the docs leave to the skill | Only the prompt says so. task\_to\_pull\_request reminds the author when it opens the PR | A new step in the merge tool, and no doc named: blocking. A shorter waiting time in the git-and-github skill: not reported |
| diff\_size\_limit | No diff over 200,000 bytes is reviewed | The case behind it isn't recorded | Each review tool answers too\_large, so the PR can't merge until it is split | A docs export of 300 KB: split it by files |

## 5. How a Request for Changes Is Settled

pull\_request\_needed\_reviews decides this from the posted reviews, and its next\_step tells the author. The merge skill has the author's steps, and step 6 of [code\_review\_\_runbook](./code_review__runbook.md) a part of them. If you change one, change all three.

- By nn-review1 or codex: settled when the same reviewer approves a later commit. If the author declined every finding in the PR's description, an empty commit is enough to get that new review, because every review reads the description.
- By agy: settled when codex approves a later commit, because codex has then seen the fixes and read the declines. Waiting for agy again would cost the time that not waiting for it saves. If codex wrote the PR or can't review, only agy itself or nn-leader can settle it. codex's approval settles only what it could read: if agy hasn't reviewed the head, and its request on an earlier commit arrives after codex's review of the head or while needed-reviews runs, needed-reviews asks for a new commit, so that codex reads the author's answer. If agy repeats only findings that the author had declined before, codex's approval of that same commit settles them, though needed-reviews still says request\_changes, because it can't tell which findings are left.
- codex requests changes again over declined findings only (a tie): agy decides, on the same commit. It may decide only if it hasn't reviewed this commit and isn't reviewing it now, and only if its latest review of an earlier commit, if there is one, requested no changes. Otherwise nn-leader decides. What follows from agy's answer is in step 6 of the runbook.
- nn-review1 requests changes again over declined findings only: nn-leader decides. If nn-leader agrees with the reviewer, the author fixes the finding. If not, nn-review1 must still approve, so the author puts the decision in the PR's description and pushes an empty commit, because no reviewer reviews a commit twice.
- If codex requested changes and can't review the new commit, agy decides, unless its own latest review of an earlier commit requested changes too. Then nn-leader does.
- needed-reviews can't see a decision by nn-leader. It stands in the PR's description, for whoever merges and for the next review. It replaces no approval: if neither codex nor agy has approved the commit, the author pushes an empty commit after the decision, and gets it reviewed.
- codex and agy post a request for changes as a comment, on purpose: a merge must not hang on their verdict alone. As a real request on GitHub, it would block every merge until codex or agy approves, also after agy or nn-leader has decided for the author. So pull\_request\_merge can't see it, and whoever merges has to check (section 8).

## 6. Decisions

- Two passes, not one: the first looks widely, and the second is strict. When the first was also asked for evidence, it brought far fewer suspicions (section 3). Repeat reviews have two as well.
- A later round reads the whole PR again. New findings on old code are usually real bugs. A round that reads only the changes costs 43% less but misses real bugs: in a replay of 9 later rounds, one run each, it missed 4 of the 6 known bugs that the full rounds reported, and found 2 others (later-rounds-replay-2026-12-28).
- Minor findings never block. Otherwise every small remark would cost a round.
- Exports of Google Docs, except prompts, skills, AGENTS.md and the reviewers' own rules, are checked only for private data and for misleading text. Checking only for private data was tried and dropped, because 61% of the comments on their text were fixed (docs-export-rule-2026-12-26). Misleading text is minor, because the next export brings the fix to Git.
- Not Sonnet: it misses too much.
- No long-running agent to manage reviews, no new agent for each round of fixes, and no pass that grades other reviews. Each would cost more than it saves.
- No Claude Approvals, Anthropic's own PR approver. It needs a Team or Enterprise plan, can't require one approval per model family, and needs a person to approve changes to its own rules.
- Only the Unix user nn-merge-gate holds nn-review1's key on ned-box. That keeps agents from posting an approval as nn-review1 by accident. It doesn't stop a determined agent, since agents have passwordless sudo.

## 7. Changing a Reviewer

- First read \~/.local/state/nn-agents/code-review/README.md on ned-box. It lists what was already tested and dropped, the scripts for codex and agy, and the traps. A name with a date on this page, such as real-case-2026-12-27, is a folder beside it.
- A change to the review tools, prompts or rules merges like any other, once it is reviewed. If it would make reviews check less, nn-leader must agree before the merge. Before you merge a change of a reviewer's model, effort or account, test it on past PRs with known bugs: it must find at least as many of them as the reviewer had before. The same model can review much less deeply on another account.
- To test the Claude reviewer as it runs in the merge gate: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate review-replay NUMBER --head SHA --effort high. Without --effort, it runs at claude's own default and not at the setup's. To compare its prompts or rules before a change: pull\_request\_review\_replay (its --help says how). Neither posts anything. For codex and agy: second.sh in real-case-2026-12-27, whose RESULT.md says how.
- The models of codex and agy are set in pull\_request\_review.py.
- The runbook, AGENTS.md and the other files in code\_review\_\_mini\_agent\_setup.json are part of the second pass. A change to one of them changes every review. So don't write in the runbook how well a reviewer does.
- The five prompts are the prompt files beside the review tool. Each prompt file has a master, the Google Doc with the same title. Change both alike, or the next export undoes the change in Git. codex and agy get the same ones, except that pull\_request\_review has its own check\_role prompt, and gives agy a short brief of its own in place of the opening prompt.
- code\_review\_system\_manager owns the tools, the prompts and these pages. code\_review\_system\_test\_manager owns their tests. design\_to\_main\_manager owns the launcher and the merge tool.

## 8. Not Built Yet

- pull\_request\_merge doesn't stop a merge while codex's or agy's request for changes stands. An agent has to remember to check, helped by next\_step and the merge skill. nn-leader wants a block only if such merges really happen (task needed-reviews-first-cases).
- Reviewers can't see real Google Docs, so bugs in editing them can be dropped for lack of a quoted case. Nothing is planned unless such a bug reaches main.
