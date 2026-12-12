Index: [NN Home](./README.md) · [NN Git & GitHub\_\_overview](./git-and-github__overview.md) (this doc exports to docs/merge\_\_hld.md) · Owner: merge-manager (planned; code-review-manager holds it until then) · Status: #live · #edit · #last-edit: 2026-12-11 · #last-fast-review: pending · #last-full-review: pending

Builds: NN's merge system: the local gate script, the merge tool (pull\_request\_merge), the rulesets on main, and the scheduled merge job.

Runbooks: none yet.

Related: NN Git & GitHub Rules · [NN GitHub Accounts and Tokens\_\_hld](./github-accounts-and-tokens__hld.md) · NN Code Review\_\_hld · [NN Code Review and Release\_\_hld](./code-review-and-release__hld.md) · [NN Documentation\_\_hld](./documentation__hld.md)

---

This page covers how an NN code change gets from an agent's branch onto main: its states, who or what moves it, the one gate at GitHub, and send-backs. It doesn't cover how to review code ([NN Code Review\_\_hld](./code-review__hld.md)) or how accounts, Apps and tokens are provisioned ([NN GitHub Accounts and Tokens\_\_hld](./github-accounts-and-tokens__hld.md)). Parts are marked #live (runs today) or #aspirational (target); almost all of the state machine is #aspirational.

## 1. Goal and Principles

Goal: every change that reaches main is formatted, linted, tested, approved by the review tool (and, for gate files or while another family is running, by an agent of another model family), and is exactly the commit that was reviewed, at the lowest total NN-cost.

1\. Our system owns the process. A change moves through a small state machine (§2) driven by NN's own tools and named agents. The rules for approval, green and the gate files' second-family review live in our code, where we can read, test and change them.

2\. GitHub is storage plus one simple gate. It stores the PRs, reviews, labels and CI results our tools read, and enforces one rule: only the nn-merge App, whose token only the merge tool mints, can update main (besides the user's admin bypass). GitHub is complex and sometimes goes down, so we depend on as few of its rules as we can.

3\. Minimize total cost over days 1 to 999. Review and testing serialize, so a step that runs on every PR must be cheap, and a rare failure with a cheap fix doesn't earn a guard (2-Condition Guard Rule).

4\. Use plain code wherever no judgment is needed. Only review needs a model.

5\. Catch problems while the author has the context. The author runs the same gate script CI runs before pushing, and keeps the session open until the merge, so a send-back reaches it in context.

## 2. The State Machine

A change is one PR. Its state is not stored anywhere new: the merge tool computes it each run from facts GitHub already holds (draft flag, label, reviews, CI result and mergeable for the head commit).

The merge rule (#live): a PR merges only through pull\_request\_merge, as the nn-merge App, once the review tool's App nn-review1 has approved its head commit and CI is green; a gate-file PR also needs an approval of the head from an agent of another model family (§2.3); any other PR needs one only while another family is running (NN Git & GitHub Rules), which pull\_request\_merge doesn't check. A relayed instruction is not an approval. No PR waits for the user's yes, gate-file PRs included (the user, 2026-12-08: "You don't need to ask me about any merges. I approve at the GDOC level."; 2026-12-10: a PR that has passed review merges without asking).

Today (#live): once those approvals are in, the interactive author agent runs pull\_request\_merge --app nn-merge by hand. Target (#aspirational): only the scheduled merge job (§2.4) runs it, and hand runs stop once the job is installed. The rest of §2 describes the target.

### 2.1 States (#aspirational)

A state is a fact about the PR. The tool checks these rules in order, and the first that matches is the PR's state.

\| Order \| State \| Matches when \|

\| --- \| --- \| --- \|

\| 1 \| $pull\_request\_merged \| End state: squash-merged to main by nn-merge \|

\| 2 \| $pull\_request\_closed \| End state: closed without merging \|

\| 3 \| $pull\_request\_drafting \| Draft flag set \|

\| 4 \| $pull\_request\_sent\_back \| No ready-to-merge label, and the job's latest send-back comment names the head SHA \|

\| 5 \| $pull\_request\_drafting \| No ready-to-merge label \|

\| 6 \| $pull\_request\_in\_review \| No valid approval of the head SHA (§2.3) \|

\| 7 \| $pull\_request\_ready \| Green, no conflict, and the gate-files rule met \|

\| 8 \| $pull\_request\_approved \| Anything else: CI pending or failed, mergeable null or false, or a gate-file PR waiting on its second-family approval \|

### 2.2 Transitions (#aspirational)

\| From → To \| Driver and trigger \|

\| --- \| --- \|

\| (none) → $pull\_request\_drafting \| Author runs the gate script locally, pushes, opens the PR \|

\| $pull\_request\_drafting → $pull\_request\_in\_review \| Author marks it ready and adds the label ("merge when approved and green": intent, never authorization) \|

\| $pull\_request\_in\_review → $pull\_request\_approved \| nn-review1 posts an APPROVED review of the head SHA (for a gate-file PR, an agent of another family approves it too) \|

\| $pull\_request\_approved → $pull\_request\_ready \| Computed: CI turns green and mergeable is known \|

\| $pull\_request\_approved or $pull\_request\_ready → $pull\_request\_in\_review \| Author pushes a new commit; the old approval no longer covers the head \|

\| $pull\_request\_ready → $pull\_request\_merged \| Merge job only, through pull\_request\_merge, pinned to the head SHA \|

\| $pull\_request\_in\_review, $pull\_request\_approved or $pull\_request\_ready → $pull\_request\_sent\_back \| Merge job: CI failed, $conflict, or changes requested on the head SHA \|

\| $pull\_request\_sent\_back → $pull\_request\_in\_review \| Author fixes in new commits in the same session and re-adds the label \|

\| any but $pull\_request\_merged → $pull\_request\_closed \| Author or the user \|

Only named agents and the merge job move a change between states. Subagents (headless reviewers, fix-round helpers, mini-agents) report to the named agent that started them, and that agent acts under its own token. A subagent never touches the label, posts an approval, closes a PR or calls the merge tool.

### 2.3 What our system checks

pull\_request\_merge checks these itself; they replace rules in the GitHub rulesets (§3). Reviews that count, stale approvals, the gate-files rule and green are #live; the rest is #aspirational.

- Reviews that count: an approval counts only from the review tool's App, nn-review1\[bot\] (user type Bot, so an account can't claim its login), as its latest review of the head commit. Besides nn-review1, only reviews by the repo's owner, org members and collaborators count, since on a public repo anyone can leave a review; any of them whose latest review asks for changes blocks. A review by a deleted account (GitHub gives it no user) neither approves nor blocks.
- Stale approvals: nn-review1's approval binds to the head and the base branch through the marker on its review's last line. A missing, dismissed or older-head approval, or a marker naming another base (a stacked PR retargeted onto main), blocks until the review tool reviews again.
- Untrusted PR text: the review tool's brief carries the PR's description and diff as data, each inside a backtick fence longer than any backtick run in it, so a PR author can't close the fence and turn their text into instructions to the reviewer whose approval gates the merge.
- Pusher (#aspirational, for a gate file's second-family approver): the account that pushed the head commit comes from GitHub's repository activity API (GET /repos/nedsnodes/\<repo\>/activity?ref=refs/heads/\<branch\>): the actor of the push whose after SHA equals the head SHA. The commit's author or committer never stands in for it. If no such push is found, the tool fails closed ($fatal\_error).
- Green: on GitHub, the ruleset requires the CI check lint-and-test to pass on the head SHA. pull\_request\_merge's own check is looser: it needs at least one check run on the head SHA (none is allowed only with --no-checks-required), every check completed, and each concluding success, skipped or neutral. It doesn't look at check names.
- No conflict: mergeable is true. If it is null, wait.
- Gate-files rule: a PR that changes a gate file (GATE\_FILE\_PREFIXES in pull\_request\_merge: .github/, the merge skill, the merge and review tools, the code\_review recipe, mini\_agent\_start, the GitHub token code, the Mac's ssh forced command (src/nn/mac\_requests), the codex review tool (pull\_request\_codex\_review, which posts as nn-codex through the merge gate's codex-review verb, and the pull\_request\_review reviewer it runs), and the modules they import) also needs an APPROVED review of the head from an agent of another model family than the review tool's Claude, today nn-agy or nn-codex (GATE\_FILE\_OTHER\_FAMILY\_APPROVERS), so a PR can't weaken its own gate unnoticed. No person approves by hand (the user, 2026-12-10). Rulesets aren't files: changing them is an admin action the user takes.
- Main is green: if main's latest CI result failed, merge nothing and alert the user.

The job runs pull\_request\_merge as the review-and-merge Unix user (§4), from its own private clone, hard-reset to origin/main on each run, never from the PR's branch, so a PR can't change the checks that judge it.

### 2.4 The merge job (#aspirational)

Every 5 minutes the merge job (plain code, no model) takes a single-flight lock (exiting if another run holds it), checks that main is green, lists open PRs labeled ready-to-merge oldest first, and acts on each. After each merge it re-reads the remaining PRs.

§2.1 is the PR's state; this table is what pull\_request\_merge reports for one PR, and what the job does next. The tool reports the first row that applies, top to bottom; $transient\_error and $fatal\_error can stop it at any point.

\| pull\_request\_merge reports \| Job action \|

\| --- \| --- \|

\| (draft) \| Skipped before the tool is called \|

\| $fatal\_error (bad token, unknown response, unmapped author, pusher not found) \| Skip the PR and alert the user \|

\| $changes\_requested (on the head SHA) \| Send back \|

\| $conflict \| Send back \|

\| $check\_failed \| Send back \|

\| $not\_approved (including a CHANGES\_REQUESTED on an older SHA) \| Wait \|

\| $check\_pending (CI running, or mergeable null) \| Wait; alert the user after 60 minutes pending \|

\| blocked: a gate-file PR without its second-family approval \| Wait; tell the author once per head SHA \|

\| $sha\_mismatch (head moved) \| Wait; re-read next run \|

\| $transient\_error (5xx, rate limit, timeout) \| Retry next run; after a timed-out merge call, read the PR's state first \|

\| $merged \| Done \|

Alerts: every alert for the user becomes a task in NN User Tasks (open question 9).

Send-back: the job posts the reason as a PR comment as nn-merge, removes the label, and posts an entry to the shared agent scratchpad addressed to the author (--to \<agent\>, the agent the author's account maps to), falling back to nn-leader, at most once per (PR, head SHA, failure kind).

Waiting: the author's session checks the PR every few minutes until it merges or comes back, and tells nn-leader if it is approved and green but unmerged after an hour.

## 3. What GitHub Does vs. What Our System Does

The Target ownership column is where each concern lives after the cutover (§6). Until then both rulesets stay active.

\| Concern \| Target ownership \| Note \|

\| --- \| --- \| --- \|

\| Only nn-merge (and the user, for emergencies) updates main \| GitHub ruleset (kept) \| The one simple gate \|

\| Block force pushes and deletion of main \| GitHub ruleset (kept) \| Same ruleset \|

\| Squash merges only \| GitHub repo setting (squash only); pull\_request\_merge also always squashes \| A repo setting, not a ruleset rule \|

\| Agent tokens have no Workflows access \| GitHub token scope (kept) \| A PR can't rewrite the CI that judges it \|

\| Run CI \| GitHub Actions (kept) \| Our tool reads the result; it is not a required check \|

\| Required approving review \| Our system (§2.3) \| In GitHub until the cutover; GitHub counts nn-review1's approval only because the App holds Contents: write (tested on nedsnodes/nn-canary) \|

\| Required status checks \| Our system (§2.3) \| In GitHub until the cutover \|

\| Dismiss stale approvals on push \| Our system: only an approval of the head SHA counts \| In GitHub until the cutover \|

\| Approval of the most recent push \| Our system: the approver did not push the head commit (activity API) \| In GitHub until the cutover \|

\| CODEOWNERS on gate files \| Our system: gate-files rule (a second family's approval) \| In GitHub until the cutover \|

\| Second-family approval on gate files, conflict and main-is-green checks \| Our system \| GitHub can't see model families \|

\| Delete head branch after merge \| GitHub repo setting (kept, optional) \| Off today; pull\_request\_merge deletes the branch by API, which closes a stacked child PR, so the child is retargeted first (NN Git & GitHub Rules §1) \|

So the two rulesets (recorded in [NN GitHub Accounts and Tokens\_\_hld](./github-accounts-and-tokens__hld.md)) shrink to one, nn-main-merge-restriction, and nn-main-review-required is retired after the cutover. The remaining ruleset's shape:

- Rules: update, non\_fast\_forward and deletion on main.
- Bypass: the nn-merge App in pull-request-only mode (set on 2026-12-10, per NN PR 98), and the user as org admin, always.
- Agents hold Write only, so they can push branches and open PRs but can't update main.
- The bypass list is recorded in [NN GitHub Accounts and Tokens\_\_hld](./github-accounts-and-tokens__hld.md).

## 4. Identities and the Boundary

Each actor has its own GitHub identity, so every push, review and merge shows who did it: agents use their own accounts (nn-claude, nn-agy, nn-codex), the review tool posts as the App nn-review1, and pull\_request\_merge merges as the App nn-merge. Both Apps belong to the nedsnodes organization. Each tool mints a one-hour token per run with github\_token\_mint, narrowed to the PR's repository: the merge tool gets contents write, pull requests write and checks read; the review tool gets contents read and pull requests write. The boundary is:

- Today (#live): both App keys are in \~/.config/nedsnodes/github-apps/ on ned-box and on the Mac, readable by every agent session on each, and the author agent runs pull\_request\_merge by hand. transcript\_sweep flags any nn-merge or nn-review1 mint, or any read of their keys, outside pull\_request\_merge and pull\_request\_mini\_agent\_review.
- Target (#aspirational; the user, 2026-12-10; agent-ops-manager is building it): a separate Unix user on ned-box holds both App keys (mode 600) and its own clones of NN and nn-gdocs, and runs the review tool and the merge job. Agents reach it only through a narrow entry point (sudo -u for exactly those commands, or a queue). The Mac keeps its copies of both keys (accepted; the user, 2026-12-10: "I would leave it on Mac anyway, because like I said, I don't see any real harm").

Agents keep passwordless sudo, so even the separate user guards against accidents, not a determined agent; full isolation would need agents to lose sudo, a later decision for the user. The job's alert on merges it didn't make (§6) makes a breach visible.

pull\_request\_merge needs no account-to-family map: only nn-review1's approval counts, and for gate files it accepts the second-family approval only from the accounts in GATE\_FILE\_OTHER\_FAMILY\_APPROVERS (nn-agy, nn-codex), since the review tool's reviewer is Claude.

## 5. Lessons from Design-to-Main

Design-to-main was the old NedsNodes workflow from a design to a merged change ([design-to-main-state-machine.system.design.md](https://github.com/nedsnodes/nedsnodes/blob/main/docs/design-to-main/design-to-main-state-machine.system.design.md)): about 15 states, ending at a merge lane that merged as ned-review-merge.

Keep:

- Code moves the change; agents only return verdicts. Its program held the legal transitions and checked each agent's exit against them.
- One record. It used the branch as the record instead of a separate store; here the PR is the record and the state is computed from it.
- One way onto main, pinned to the reviewed commit, with send-backs going to the agent that holds the context.

Avoid:

- Subagents acting on their own. A subagent inherits its parent's token and session ID, so its pushes were credited to the parent and the subagent was recorded nowhere. Here only named agents and the merge job move states; subagents only report.
- Designing the whole machine before running any of it. The old spec grew to 78 transition rows, and no end-to-end run is on record. This one has seven states: build the checks, run them by hand, then schedule the job.
- Treating a separate OS user as a wall. The old project withdrew its merge user when every agent turned out to have sudo. NN builds one anyway (§4), as a guard against accidents, and keeps the job's alert on merges it didn't make.

## 6. Today vs. Target, and Operations

\| Piece \| Today \| Target \| Owner \|

\| --- \| --- \| --- \| --- \|

\| Gate script \| None; CI runs ruff check and pytest \| Read-only script (format check, lint, tests) run locally and called by CI \| merge-manager \|

\| CI calls the gate script \| ci.yml runs ruff check and pytest; adding the docs export gate (docs\_export --verify-gate) waits on a push with workflow scope, which no agent token has. It never checks formatting or line length: ruff format stays a local habit (the user, 2026-12-10) \| ci.yml calls the gate script; nn-gdocs gets the same workflow \| The user \|

\| Rulesets on main \| Two, on NN and nn-gdocs: nn-main-merge-restriction (nn-merge is its bypass actor) and nn-main-review-required, both active \| nn-main-merge-restriction only (shape in §3), after the cutover below \| The user \|

\| pull\_request\_merge \| One PR per run, as nn-merge; counts only nn-review1's approval and checks the gate-files rule; reports merged, blocked or error; pins the head \| Computes the state and runs every check in §2.3 \| merge-manager \|

\| Approval bridge \| The review tool (pull\_request\_mini\_agent\_review) posts APPROVE or REQUEST\_CHANGES as nn-review1 \| pull\_request\_review's panel of three families posts as nn-review1 ([NN Code Review and Release\_\_hld](./code-review-and-release__hld.md)) \| merge-manager \|

\| Merge job \| None; once approved, the interactive author agent runs pull\_request\_merge by hand \| Scheduled every 5 minutes on ned-box, as the review-and-merge Unix user (§4), from its own private clone hard-reset to origin/main each run; hand runs stop once it is installed \| merge-manager builds; the user installs \|

\| Label and send-back \| None \| ready-to-merge label; PR comment, label removal, scratchpad entry to the author \| merge-manager \|

Cutover, in order:

1\. Build each §2.3 check and the gate script, with tests, while nn-main-review-required stays active.

2\. The user runs deliberately bad throwaway PRs, and the tool must refuse each: unapproved, approved only by the same family, a stale approval (of an older SHA), red CI, an approval from an account other than nn-review1, and a gate-file change without a second family's approval.

3\. Only then retire nn-main-review-required (open question 7).

Operations (#aspirational):

1\. Interval: every 5 minutes.

2\. Log: one line per run, giving main's CI state, each PR with its state and action, and any error.

3\. Dead-man alert: each completed run records its time; a separate check alerts the user if the last success is more than 30 minutes old. The canary checks that nn-merge and nn-review1 can each mint a token narrowed to what they need.

4\. Merges the job didn't make: each run compares main's new commits with its own merges and alerts the user about any other, so every bypass or misused token leaves a record.

5\. Emergency merge: the user merges as nedlern through the ruleset's admin bypass and posts the reason as a PR comment.

Branch sync follows NN Git & GitHub Rules §1: a pushed commit is never rewritten, and a PR merges origin/main only when it conflicts.

## 7. Open Questions

1\. Settled (the user, 2026-12-10): the merge job runs on ned-box, as a separate Unix user that alone holds the nn-merge and nn-review1 keys on ned-box; the Mac keeps its copies (§4).

2\. Settled: the author's family no longer matters to what pull\_request\_merge counts, since only nn-review1's review approval counts (the user, 2026-12-10). The process rule adds an approval from another family than the author's while one is running (the user, 2026-12-10).

3\. Settled: the review tool posts the verdict as nn-review1 (NN PR 98); headless reviewers only report.

4\. Settled (the user, 2026-12-10): a PR that has passed review merges without asking the user, gate-file PRs included; rulesets, App permissions, keys, secrets and token scopes stay the user's hard stops.

5\. #open-question Do we bring back any of design-to-main's earlier states (design, test-design, their reviews)? Recommendation: not now. Start with these seven PR states and add earlier ones only when a real failure shows one is needed.

6\. #open-question When main's CI is red, the job merges nothing, so it can't merge the PR that fixes main. How does the fix land? Options: the user emergency-merges the fix (§6 Operations), or a label lets the job merge exactly one PR while main is red. Recommendation: the user's emergency merge for now; it needs no new code, and a red main should be rare because every PR is green before it merges. Build the label path only if red mains recur.

7\. #open-question When is nn-main-review-required retired? Recommendation: only after every §2.3 check is built and tested and the user's throwaway PRs (§6 cutover) are each refused, and not before the merge job is installed. Until then it stays as a second gate at no extra cost.

8\. Settled: gate files are the paths in GATE\_FILE\_PREFIXES (§2.3), and they need a second family's approval, not the user's (2026-12-10). pyproject.toml and the gate script are not gate files. Rulesets are admin actions, which stay with the user.

9\. #open-question Where do alerts for the user go? Recommendation: NN User Tasks, the one list of what needs the user, so alerts don't scatter across PR comments and scratchpads.
