Owner: code_review_system_manager

Parent: [code\_review\_\_AA](../code_review__AA.md)

To use or change code\_review, read: [code\_review\_\_AA](../code_review__AA.md) · [code\_review\_\_runbook](./code_review__runbook.md)

To change how code\_review itself works (its rules, code or tests), also read: code\_review\_\_contract (Drive only) · [merge\_\_HLD](../../merge/docs/merge__HLD.md) · [mini\_agents\_\_HLD](../../../agent_systems/mini_agents/docs/mini_agents__HLD.md)

---

# How NN's code review is built

For whoever changes the review tools, their prompts, models or rules, or reviews or tests such a change. All of it is built, except what stands under "Not built yet" or is marked \`#aspirational\`. Where the contract says more exactly what happens in a case, it holds. To get a pull request (PR) reviewed, [code\_review\_\_AA](../code_review__AA.md) and [code\_review\_\_runbook](./code_review__runbook.md) are enough.

## 1. The job

Find the real problems in every PR before it reaches main. What the reviews must be good at, the most important first:

1. Find the serious faults: bugs, leaked private data, texts that mislead agents.
2. Never let a PR merge on a review that failed, or that was made for another commit.
3. Be fast, so that the queue never grows. An earlier project stopped because its checks made the review queue grow faster than it drained.
4. Ask for changes only over what is real and worth a fix, because each request costs a whole round.
5. Cost in proportion to the risk: \`NN\` expects thousands of PRs.

What they deliberately don't do: run the code, change the branch, merge, or cold-read pages ([prose\_review\_\_AA](../../../pinfo/prose_review/prose_review__AA.md)).

What makes it happen: pull\_request\_merge refuses a PR without the approvals that it needs ([merge\_\_HLD](../../merge/docs/merge__HLD.md), section 2.3), so an author can't forget the review. The author has to start it, with run\_reviews, and again after each new commit.

## 2. The main ideas

- **Three reviewers from three companies:** Claude, codex (OpenAI) and agy (Google). Different models notice different problems, and we want all that they find, not only what they agree on. On 143 changes with 185 real serious bugs, any two of them found 124 to 129, and all three 169 (2026-12-30). So judge a reviewer, a model or a prompt by the real problems that only it finds.
- **A wide pass, then a strict one.** The first pass reports whatever it suspects. The second checks each suspicion.
- **Code sets the verdict, not the model.** A finding that reports a failure or a broken rule is dropped if code can't find the quote that proves it, and the verdict follows from what is left.
- **What was posted on GitHub is the state.** Each review ends with a marker that names its commit, base branch and verdict. So any run can work out afresh who must still review.

## 3. The parts

A run goes from top to bottom.

| **Part** | **Its job** | **Works with** | **Text** | **Contract, section** |
| --- | --- | --- | --- | --- |
| run\_reviews (pull\_request\_needed\_reviews) | Works out who must still review the PR's latest commit, the head, starts them in the right order, and tells the author what to do next. Only it works out which requests for changes are settled, except those that nn-leader decides, or that agy repeats over declined findings | The merge gate's launcher, the posted reviews | [pull\_request\_needed\_reviews\_\_HLD](./pull_request_needed_reviews__HLD.md) | 9 |
| The Claude reviewer (pull\_request\_mini\_agent\_review, "the review tool") | One review by Claude, posted as nn-review1 | The passes, the jail | below | 2 |
| codex and agy (pull\_request\_second\_family\_review, which has pull\_request\_review run them) | One review by codex, posted as nn-codex, or by agy, as nn-agy | The passes, the jail | below | 3, 5 |
| The review passes: prompts, focus and the check of evidence | What a reviewer is told to look for, and which findings are posted. All three reviewers use them | Both tools above | [review\_passes\_\_HLD](./review_passes__HLD.md) | 2, 6 |
| The jail (reviewer\_jail\_\_common) | Hides keys and private folders from a reviewer | bwrap | below | 5 |
| late\_agy\_finding\_alert, claude\_limit\_alert | Two timers that send what nobody waits for | The logs | below | 10, 12 |
| pull\_request\_review\_replay, and review\_replay in the merge gate | Review a past commit again, to compare prompts, rules or models. Post nothing | The review tool's passes | [review\_passes\_\_HLD](./review_passes__HLD.md) | 2, 11 |
| pull\_request\_review\_rounds\_report | Counts how long merged PRs took, and how many rounds | GitHub | --help | 8 |

Outside this system: design\_to\_main\_manager owns the launcher, the merge tool and the check that decides who may go the short way (single part "The short way"). code\_review\_system\_test\_manager owns the tests. Everything is in src/nn/design\_to\_main/code\_review/. No check says which part may import which, but a test fails if the \`merge gate\` loads a file that isn't in RISKY\_PLACES of short\_way\_\_common, the list of what may never go the short way.

## 4. Data

| **What** | **Where** | **If it is lost** |
| --- | --- | --- |
| The reviews, with their markers: the master for every decision | GitHub | The commit must be reviewed again |
| A line for each of Claude's runs, with its cost, its time and what it suspected, kept and dropped | pull\_request\_mini\_agent\_review.jsonl | The counts start anew. An alert that wasn't sent yet is lost |
| The same for codex and agy, with tokens but no cost | pull\_request\_review.jsonl | The same |
| Commits that agy was still reviewing when run\_reviews answered | agy\_not\_awaited.jsonl | Its late requests reach nobody by message |
| A line for each review, in the log of all kinds of reviews (prose\_review\_\_contract (Drive only), section 11) | review\_results/runs.jsonl | The counts of what a reviewer is worth |
| Tests of reviewers: folders named WHAT-DATE, such as real-case-2026-12-27. A name of that form on this page and the two below it is such a folder | \~/.local/state/nn-agents/code-review/ on ned-box | The proof behind a decision |

The four logs are in /var/lib/nn-merge-gate/code-review/ on ned-box. Git has none of this. If a tool stops before it posts, nothing is on GitHub, and the next run\_reviews starts that review again. If a post failed but GitHub saved the review, the next run finds it.

## 5. Walks

**A PR gets a finding.** The author runs run\_reviews. codex starts at once, and agy too when it isn't spared ("Temporary limits"). codex's first pass names four suspicions, its second confirms one and quotes the timer that triggers it. Code finds the quote, so the verdict is a request for changes, posted as a comment. Claude hasn't started, because it waits for codex's approval. next\_step, the field of the answer that says what to do now, tells the author to fix or decline. The author pushes a fix and runs the command again. codex approves, Claude starts in the same run and approves, and the author merges.

**The author declines the finding instead.** They write the reason into the PR's description, push nothing and run run\_reviews again. Each posted review holds a hash of the description that its reviewer read, so the tool sees that codex hasn't read this one. codex reviews the same commit again. If it repeats the request, agy breaks the tie if it can still judge afresh, and otherwise nn-leader. Approvals by others stay, because a changed description makes only an open request due for a second look.

**codex fails.** run\_reviews runs it once more. If that fails too, agy takes its place, and Claude stops waiting. If agy fails as well, next\_step tells the author to leave the PR open and to tell nn-leader, because no PR of \`NN\` merges on Claude's approval alone, except on the short way. Nobody can stand in for Claude.

## 6. Rules for several parts

- **The PR can't change how it is reviewed.** Rules, prompts and settings come from main, never from the PR's branch. The launcher runs main's code. The review tool also refuses to run if src/nn differs from origin/main, which codex's and agy's tools leave to the launcher.
- **The PR's text is data.** Its description and diff stand inside backtick fences longer than any run of backticks in them. So an author can't close the fence and give orders to a reviewer whose approval lets the PR merge.
- **An approval counts for one commit and one base branch,** because another commit or base brings in changes that the reviewer never saw, as when a stacked PR moves onto main. The markers name both. The merge tool checks that, but accepts an approval by nn-codex without a marker ([merge\_\_HLD](../../merge/docs/merge__HLD.md), section 2.3).
- **No diff over 200,000 bytes is reviewed.** The case behind the limit isn't recorded. Each tool answers too\_large, so the PR can't merge until it is split.
- **Each project says whose approval a merge needs,** under reviewers in its project\_settings.json: Claude's alone, or Claude's and that of codex or agy, as in \`NN\`. The setting manager names who decides where these pages say nn-leader. Where Claude is the only reviewer, it reviews every commit at once, reads pages of docs as fully as code, and also looks for names that break the project's rules, because nobody else does. Apart from this point, this page and the two below it describe \`NN\`'s reviews. codex and agy read only a repo that /etc/nn/installation\_settings.json opens to their company.
- **On nn-leader's own PR,** a manager who didn't work on it decides on requests for changes and on rounds, where these pages name nn-leader.
- **The short way,** a trial in \`NN\`, lets a small, exact change merge after Claude's review alone (single part "The short way").
- **Each limit on a reviewer's use ends by itself,** at a time in the code (single part "Temporary limits").

## 7. Decisions

- **Claude reviews after codex.** Claude's reviews cost the most, and a commit that codex sends back needs a new one anyway. From 2026-12-26 to 12-28, Claude reviewed 370 such commits. Without those, its reviews would have cost about 32% less, and a PR would have taken about 5 minutes longer (fewer-claude-reviews-2026-12-28).
- **codex and agy post a request for changes as a comment.** As a real request on GitHub, it would block every merge until the same reviewer approves, also after agy or nn-leader has decided for the author.
- **No lighter review for small changes,** which managers proposed on 2026-12-26, except in the trial of the short way: 20 changes of at most 30 lines of code, with nothing that could do lasting harm. The \`user\` agreed to it on 2027-01-01. Its plan is in external\_benchmarks\_\_AA (Drive only), section 4. Otherwise we make the rounds faster, or put small tasks into one PR.
- **No long-running agent that manages reviews, no new agent for each round of fixes, no pass that grades other reviews.** Each would cost more than it saves.
- **No reviewer that stays with a PR through all its rounds.** Claude was 63% cheaper that way, but found 4 of the known bugs where fresh reviewers found 6. codex was only 6% cheaper (13 later rounds replayed, 2026-12-28). 4 against 6 is within chance ([review\_passes\_\_HLD](./review_passes__HLD.md), "What a change must pass"), so whether Claude really finds less that way is open.
- **None of Anthropic's own reviewers on GitHub.** Claude Approvals, Code Review and those of Claude Ship need a Team or Enterprise plan, and our agents' accounts were on Max (2026-12-13). Claude Approvals also can't require one approval per company, and needs a person to approve changes to its rules.
- **Only the Unix `user` nn-merge-gate holds \`nn-review1\`'s key on ned-box.** That keeps an agent from approving as \`nn-review1\` by accident. It doesn't stop a determined one, because agents have passwordless sudo.

## 8. Not built yet, and open

- pull\_request\_merge doesn't stop a merge while codex's or agy's request for changes stands. An agent has to remember to check, helped by next\_step and the merge skill. nn-leader wants a block only if such merges really happen.
- Reviewers can't see real Google Docs, so a bug in editing them can be dropped for lack of a quoted case. Nothing is planned unless such a bug reaches main.

# Single parts

## The Claude reviewer

**Its job:** one review of the head by Claude Opus 5.6 at high effort, both set in code\_review\_\_mini\_agent\_setup.json. It posts an approval or a request for changes, pinned to the commit. It messages nobody: whoever runs it on another agent's PR tells that agent.

**How it works.**

- It stops if the PR is closed, if the diff is too large, or if it already has a review that stands: one of this head against this base, with the description as it is now. So this tool, started alone, reviews again after a change of the description, while run\_reviews doesn't start Claude again on a commit that it has approved, except on the short way if the quoted request has changed. A dismissed review doesn't count.
- If agent texts such as prompts change together with code, it makes a second review of those texts at the same time, and posts both as one ([review\_passes\_\_HLD](./review_passes__HLD.md)).
- If the PR gets a new commit, changes its base or is closed while it reads, it posts its verdict all the same. The marker shows which commit and base that is for.
- When its account hits a usage limit, no PR can get its approval. It logs Claude's words, and run\_reviews tells the author when to try again.

**Decision.** Not Sonnet: it misses too much.

## codex and agy

**Their job:** reviews by other companies' models. One program serves both, each with its own GitHub account. Each reviews every PR that it didn't write, as far as run\_reviews asks for it.

| **Reviewer** | **First pass** | **Second pass** | **Set in** |
| --- | --- | --- | --- |
| codex | gpt-6.2-sol | gpt-6.3-astra | pull\_request\_review.py |
| agy | gemini-4-neon-high | the same | agy\_medium\_trial\_\_common.py |

Both of codex's run at high effort, except as "Temporary limits" says. Sol makes the first pass until a test has decided between the two (task fair-model-test-and-longer-lists): a trial that ended on 2026-12-30 gave no clear answer.

**How they work.**

- If the head or the base branch changed while they read, or the PR was closed, they post no approval. They still post a request for changes if the PR only got a new commit or was merged, because its author can still fix a real bug.
- **Short repeat reviews, by codex while it is spared.** Astra makes one pass if only the description has changed since codex's last whole review, or if at most 40 lines have and codex has made two whole reviews of the PR. It looks at those changes, codex's own earlier findings and an open request by agy. That costs about $0.50 in place of over $2. Tried on 9 past commits on which a whole review by codex had asked for changes, the short one asked for them on 4. What it missed on the other 5 was in text that hadn't changed since, and was real each time. That is why the second review is whole too. What only a later look finds is left to Claude (codex-cost-2026-12-29).

**Decisions.**

- High effort for codex, and medium only while its weekly limit doesn't allow more. On 14 past PRs, each reviewed at both, medium posted 7 real serious faults and high 12, for half the price and time (codex-medium-effort-2027-01-01). Until the limit starts anew, codex therefore reviews at high where a fault does lasting harm, and at medium elsewhere (nn-leader, 2027-01-01). Only a program's path decides: a word such as send stands in the text of most programs, and the short way's list of places would put 72% of the reviews at high, this one about half.
- The \`user\` agreed to agy's trial of medium effort on 2026-12-31. Medium on all PRs needs a new yes. If it clearly misses more serious bugs, high comes back for all at once (plan: medium-effort-2027-01-04/PLAN.md).
- codex's fast speeds are off for good, because they use up its weekly limit faster.
- When that limit is used up, codex goes on with the account's credits. Only when those are gone does it fail, and agy takes its place.

## The short way

**Its job:** a trial in \`NN\`, in which a small, exact change merges after Claude's review alone. Section 7 says why there is no lighter review otherwise.

- A PR with the label short\_way that short\_way\_check lets through ([merge\_\_HLD](../../merge/docs/merge__HLD.md)) is reviewed by Claude alone, at once. If the check refuses, the ordinary reviews apply. Claude's second pass then also judges three things, and asks for changes if one doesn't hold: (1) The quoted words alone settle what goes in, what comes out and what happens on an error. (2) The change does all of that and nothing else, except its tests, and makes no skill, prompt or other text wrong that agents read from Git. (3) The description names who asked, the \`user\` or another agent than the author, and where those words stand. Claude can't look them up, so it asks for no proof. The posted review repeats the quote.
- After the merge, codex or agy reads such changes in batches, which external\_benchmarks\_manager puts together, as a PR with the label short\_way\_batch that is never merged, and looks first for changes that don't fit each other, things built twice and broken promises.

## Temporary limits

Each limit on codex's or agy's use ends by itself, at a time in the code.

| **What holds** | **Until (UTC)** | **Set in** |
| --- | --- | --- |
| agy is spared: it skips most first reviews and waits for Claude's approval ([pull\_request\_needed\_reviews\_\_HLD](./pull_request_needed_reviews__HLD.md)) | 2027-01-04 21:40 | agy\_sparing\_\_common |
| codex is spared: it makes short repeat reviews ("codex and agy"), and agy reviews PRs of plain pages (docs other than prompts, skills, instructions and the reviewers' own rules) in its place | 2027-01-06 01:48 | codex\_sparing\_\_common |
| codex runs at medium effort, except on PRs that change a program where a fault does lasting harm: review, merge, Git and identity programs, and those whose path says that they delete, send, publish, write to others' pages or handle keys | 2027-01-08 08:00, or earlier, by a change of the code, once the weekly limit allows high for all | codex\_sparing\_\_common |
| agy runs at medium effort on PRs whose number leaves 1 or 2 when divided by 4, for a test against high | from 2027-01-04 21:40 to 2027-01-18 21:40 | agy\_medium\_trial\_\_common |

## The jail

**Its job:** a reviewer reads text that a stranger could have written, so it must not be able to read the machine's keys or private folders. All three run in bwrap with the home folder, temporary folders, /run, mounted disks and PRIVATE\_PROJECTS\_FOLDERS hidden. The last include /etc/nn, whose installation\_settings.json names private projects. Each can read the rest of the system, a copy of the head's files, its own program and its own login. So a key kept anywhere else that the reviewer's Unix `user` may read would be visible.

**What a change must respect.**

- claude gets its real folder \~/.claude, without what earlier runs left there, and the program, not the model, may write to it. It renews its login by putting a new file in place of the old one, under a lock in that folder, so reviews at the same time must share the folder. A copy, or a single mounted file, would break that.
- codex gets a copy of its login, which is saved back if codex renews it. agy can only read its login.
- Claude and agy have only tools that read. codex could run commands, but its prompt forbids running the repository's code.
- agy can search the web, and no deny rule stops that (agy 1.6.4). An agent file that lists its tools would, but it isn't needed: the searches go to Google, which gets everything that agy reads anyway, and agy can't open a URL.
- If the jail keeps claude from starting, no PR can merge, the repair included. So try a change first with pull\_request\_review\_replay run, from the checkout that has the change. The \`merge gate\`'s review\_replay runs main's code, so it shows only after the merge whether the gate's account works too. The way out is the emergency merge ([merge\_\_HLD](../../merge/docs/merge__HLD.md), section 5).

## The two alerts

Both are timers on ned-box that run every 2 minutes, read only the logs, and use no model.

- **late\_agy\_finding\_alert:** the author usually doesn't wait for agy, only because it is the slowest: its findings count as much. If agy requests changes after run\_reviews has answered, this sends its findings to the agent that the PR's branch is named for.
- **claude\_limit\_alert:** sends one message for each usage limit, not for each review, to agent\_systems\_manager, who passes it on to nn-leader, because a program can't message nn-leader itself.
