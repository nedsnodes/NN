Owner: code_review_system_manager

Parent: [code\_review\_\_HLD](./code_review__HLD.md)

To use or change pull\_request\_needed\_reviews, read: [code\_review\_\_AA](../code_review__AA.md) · [code\_review\_\_runbook](./code_review__runbook.md)

To change how pull\_request\_needed\_reviews itself works (its rules, code or tests), also read: [code\_review\_\_HLD](./code_review__HLD.md) · code\_review\_\_contract (Drive only) · [merge\_\_HLD](../../merge/docs/merge__HLD.md)

---

# How run\_reviews decides who reviews a pull request, and when a request for changes is settled

For whoever changes run\_reviews (pull\_request\_needed\_reviews), or reviews or tests such a change. It is built. code\_review\_\_contract (Drive only), section 9, has every case exactly, and where the two differ, it holds. Here are the outline and the reasons. The head is the PR's latest commit.

## Its job

From the reviews posted on GitHub, it works out who must still review the head, runs those reviews, and tells the author in next\_step what to do. It posts nothing itself, and it doesn't merge.

**Entrance:** the `merge gate`'s command run\_reviews. It starts each review through the launcher too, with claude\_review, codex\_review or agy\_review. An agent can also run one of these alone, and the next run\_reviews counts that review. The author has to remember to run it after each new commit. If they forget, the new commit has no approvals, and the merge tool refuses to merge a commit that lacks one that it needs. It doesn't check that run\_reviews itself ran.

## Who must review

| **Situation** | **Who** |
| --- | --- |
| No reviewer has reviewed an earlier commit | Claude, codex and agy |
| A later commit | Claude and codex, and agy too if its last review requested changes |
| codex wrote the PR, or its review failed twice in this run | agy takes codex's place |
| agy wrote the PR | Claude and codex |
| The project has Claude as its only reviewer, or the PR goes the short way | Claude alone |
| The PR conflicts with its base branch | Nobody, until the author has merged that branch in: the merge is a new commit, which needs a new round anyway |
| A draft PR that only brings tests into a coder's branch | Nobody starts a review, because its commits are reviewed in the coder's PR. That is a custom: no code checks it |

**While agy is spared** ([code\_review\_\_HLD](./code_review__HLD.md), "Temporary limits"), two things change:

- It skips the first round. It still reviews there if codex doesn't review the PR, or if the PR changes something in RISKY\_PATHS of agy\_sparing\_\_common: the review, merge and Git programs, .github/, project\_settings.json and a few programs for tokens and rights. Tests and .md files in those folders don't count, except prompts. If agy's review of such a program didn't come about in the first round, agy makes it on a later commit. It still stands in for codex and breaks ties.
- It starts only once Claude has approved the head, also where it stands in for codex. If codex repeats a request for changes, agy starts at once, because Claude then waits. run\_reviews waits for a spared agy that it starts, except where agy starts beside codex's repeated request only because its own last review requested changes. It waits so that nobody merges before its answer.

Why: otherwise its weekly limit would have been used up on 2026-12-31, days before it starts anew (nn-leader, 2026-12-31). It waits for Claude because a request by Claude brings a new commit, which agy would have to review again: before Claude waited for codex, Claude asked for changes on 28% of 1,565 commits. The price is the faults that only a third reviewer finds ([code\_review\_\_HLD](./code_review__HLD.md), section 2).

**While codex is spared** (the same part of that page), agy also takes its place on a PR that changes only plain pages, which are docs other than prompts, skills, instructions and the reviewers' own rules. There are three exceptions: agy wrote the PR, codex has already reviewed it, or agents get one of the pages in their first prompt. In these, codex reviews as usual. In all others, it reviews only if agy fails twice. Otherwise nobody looks for misleading text, because Claude and agy look there only for private data ([review\_passes\_\_HLD](./review_passes__HLD.md)). The `user` decided to spare codex on 2026-12-30.

## Who waits for whom

- **Claude waits for codex,** because its reviews cost the most ([code\_review\_\_HLD](./code_review__HLD.md), section 7): it starts once codex has approved the head, or a tie-break has settled codex's request on it. It also waits while a first request by agy on the head is unanswered, because the author must act on that first anyway. The exception to both: if codex wrote the PR, has failed twice, or needn't review because agy does so in its place, Claude waits for nobody.
- **The author waits for Claude and codex, but not for agy,** because agy is the slowest. The author does wait if agy reviews in codex's place, breaks a tie, looks at this head a second time, or is spared (with the exception named there). What agy finds later reaches the author through late\_agy\_finding\_alert.
- All reviews that needn't wait run at the same time.

## When a request for changes is settled

**By Claude or codex:** when the same reviewer approves a later commit, or this one in a second look. For a second look the author declines every finding in the PR's description, pushes nothing and runs run\_reviews again. The reviewer then reads the same commit with the new description. Approvals by others stay.

**By agy:** when agy or codex approves a later commit. codex's approval is enough, because codex has then seen the fixes and read the declines. Waiting for agy again would cost the time that not waiting for it saves. The special cases:

- codex wrote the PR or can't review: only agy itself or nn-leader can settle it, also in the cases below.
- The request is on the head: agy takes the second look itself. If it repeats the request, codex settles it, if need be with one more look of its own.
- The request is on an earlier commit, but was posted after codex's review of the head or while run\_reviews ran, so codex couldn't read the author's answer: the approvals of the head are still enough. The author answers each finding in the description, and pushes a fix only for what would do harm once merged. Asking for a new commit there cost `NN` PR 955 11 more rounds after both had approved it.
- agy repeats only what the author had declined, and codex approved that commit with the declines in the description: that settles it. run\_reviews still says request\_changes, because it can't tell which findings are left, and next\_step says to merge once Claude has approved too.

**A tie** is a second request by the same reviewer over findings that the author has declined.

| **Who repeats it** | **Who decides** |
| --- | --- |
| codex | agy, on the same commit, if it can still judge afresh: it isn't reviewing this commit now, and either hasn't reviewed it and didn't request changes in its last review of an earlier one, or approved it with another description than codex read. Otherwise nn-leader |
| Claude | nn-leader. If nn-leader agrees with the author, `nn-review1` must still approve, so the author writes the decision into the description and runs run\_reviews again |
| Nobody, but codex requested changes on an earlier commit and can't review the new one | agy, unless its own last review of an earlier commit requested changes too. Then nn-leader |

**A decision by nn-leader** stands in the PR's description, for whoever merges and for the next review. run\_reviews can't see it, and it replaces no approval. If nn-leader agrees with the reviewer, the author fixes the finding. If nn-leader agrees with the author:

- If neither codex nor agy has approved the head, the author runs run\_reviews again once the decision stands there, for a second look by whoever requested changes.
- If agy has approved the head and only Claude's review is missing, because it waits for codex, next\_step names the command that starts Claude's review alone. Otherwise Claude would never start if codex went on requesting changes.

## When many rounds are needed

A round is one reviewed commit.

- **From round 4 on,** next\_step asks the author which part most findings are about, and what to do with it, a simpler promise included. Authors had named such a part and gone on patching it (`NN` PRs 955, 870, 1406 and 1431). No review waits for the answer.
- **Before rounds 6, 9, 12 and so on,** the author's manager decides how the PR goes on: take out, split, rewrite, simpler promise, count (handle only the rare cases that the logs or files show to occur) or go on. The contract gives the form of the line. No review starts until the description has the decision, unless the head already has a review, or the last reviewed commit had no open request. The case: `NN` PR 955 took 23 rounds, although its author had the rule to rewrite after 3.
- The numbers are a choice, not a natural limit. Of 576 PRs merged from 2026-12-26 to 12-28, 70 reached round 4 and 27 reached round 6, and in each of these rounds about 40% of the PRs that had reached it were done.
- **Why rounds repeat:** a review names one case, the author fixes exactly that, and the next review finds its neighbor. In 15 of 24 PRs with four or more reviews, the author never asked for the cause, though asking might have saved a round (two AI judges, 2026-12-28). So the author searches for the other places, as [root\_cause](../../../common/docs/root_cause.md), section 3, says.

## What else a change must touch

- How a request is settled also stands in section 9 of the contract, in next\_step, in the merge skill and in step 6 of [code\_review\_\_runbook](./code_review__runbook.md), because authors act by the last three. Change all together.
- That another manager decides in place of nn-leader on nn-leader's own PR, on requests for changes and on rounds, stands in next\_step, the merge skill (only for requests), step 6 of the runbook and [code\_review\_\_HLD](./code_review__HLD.md), section 6.
- The merge tool reads the markers of approvals too, so a change to their form needs design\_to\_main\_manager. late\_agy\_finding\_alert reads agy\_not\_awaited.jsonl.
- run\_reviews starts no first review of a PR until the description has the line "Pages: ..." (pages\_line\_\_common). [review\_passes\_\_HLD](./review_passes__HLD.md), rule git\_doc\_named, says what reviewers do with it.

## Decisions

- **A later round reads the whole PR again.** New findings on code that an earlier round had read are usually real bugs. A round that reads only the changes costs 43% less, but in a replay of 9 later rounds, one run each, it missed 4 of the 6 known bugs that the full rounds reported, and found 2 others (later-rounds-replay-2026-12-28). In all that is 6 bugs against 4, which is within chance, so how much such a round misses is open. codex's short repeat reviews ([code\_review\_\_HLD](./code_review__HLD.md), "codex and agy") break this rule while codex is spared. Claude and agy keep it.
- **No fresh agent that looks for where else a reported bug appears.** It was tried and missed its mark (2026-12-30).
