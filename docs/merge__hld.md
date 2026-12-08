Index: [NN Home](./README.md) (this doc exports to docs/merge\_\_hld.md) · Owner: merge-manager · Status: #placeholder · #edit · #last-edit: 2026-12-08 · #last-fast-review: pending · #last-full-review: pending

Builds: NN's merge system: the local gate script, the merge tool (pull\_request\_merge), the rulesets on main, and the scheduled merge job.

Runbooks: none yet.

Related: [NN Git & GitHub Rules](./git-and-github-rules.md) · [NN GitHub Identities & Permissions](./github-identities-and-permissions.md) · [NN Code Review\_\_hld](./code-review__hld.md) · [NN Documentation\_\_hld](./documentation__hld.md)

---

This page covers how an NN code change gets from an agent's branch onto main: its states, who or what moves it, the one gate at GitHub, and send-backs. It doesn't cover how to review code ([NN Code Review\_\_hld](./code-review__hld.md)) or how accounts and tokens are provisioned ([NN GitHub Identities & Permissions](./github-identities-and-permissions.md)). Parts are marked #live (runs today) or #aspirational (target); almost all of the state machine is #aspirational.

## 1. Goal and Principles

Goal: every change that reaches main is formatted, linted, tested, approved by a reviewer from another model family under another account, and is exactly the commit that was reviewed, at the lowest total NN-cost.

1\. Our system owns the process. A change moves through a small state machine (§2) driven by NN's own tools and named agents. The rules for approval, green and cross-family review live in our code, where we can read, test and change them.

2\. GitHub is storage plus one simple gate. It stores the PRs, reviews, labels and CI results our tools read, and enforces one rule: only ned-review-merge, whose token only the merge tool loads, can update main. GitHub is complex and sometimes goes down, so we depend on as few of its rules as we can.

3\. Minimize total cost over days 1 to 999. Review and testing serialize, so a step that runs on every PR must be cheap, and a rare failure with a cheap fix doesn't earn a guard (2-Condition Guard Rule).

4\. Use plain code wherever no judgment is needed. Only review needs a model.

5\. Catch problems while the author has the context. The author runs the same gate script CI runs before pushing, and keeps the session open until the merge, so a send-back reaches it in context.

## 2. The State Machine

A change is one PR. Its state is not stored anywhere new: the merge tool computes it each run from facts GitHub already holds (draft flag, label, reviews, CI result and mergeable for the head commit).

The merge rule (#live): a PR merges only when its author and a reviewer from another model family agree, and only through pull\_request\_merge ([AGENTS.md](https://github.com/nedsnodes/NN/blob/main/AGENTS.md), [NN Git & GitHub Rules](./git-and-github-rules.md)). A relayed instruction is not an approval.

### 2.1 States

\| State \| Computed from \|

\| --- \| --- \|

\| $pull\_request\_drafting \| Draft, or no ready-to-merge label and no send-back on the head SHA \|

\| $pull\_request\_in\_review \| Label present; no valid approval of the head SHA (§2.3) \|

\| $pull\_request\_approved \| Valid approval of the head SHA; CI pending or mergeable not yet computed \|

\| $pull\_request\_ready \| Valid approval, green, no conflict, gate-files rule met \|

\| $pull\_request\_sent\_back \| No label, and the job's send-back comment names the current head SHA \|

\| $pull\_request\_merged \| End state: squash-merged to main by ned-review-merge \|

\| $pull\_request\_closed \| Closed without merging \|

### 2.2 Transitions

\| From → To \| Driver and trigger \|

\| --- \| --- \|

\| (none) → $pull\_request\_drafting \| Author runs the gate script locally, pushes, opens the PR \|

\| $pull\_request\_drafting → $pull\_request\_in\_review \| Author marks it ready and adds the label ("merge when approved and green": intent, never authorization) \|

\| $pull\_request\_in\_review → $pull\_request\_approved \| Reviewer of another family posts an APPROVED review of the head SHA \|

\| $pull\_request\_approved → $pull\_request\_ready \| Computed: CI turns green and mergeable is known \|

\| $pull\_request\_approved or $pull\_request\_ready → $pull\_request\_in\_review \| Author pushes a new commit; the old approval no longer covers the head \|

\| $pull\_request\_ready → $pull\_request\_merged \| Merge job only, through pull\_request\_merge, pinned to the head SHA \|

\| $pull\_request\_in\_review, $pull\_request\_approved or $pull\_request\_ready → $pull\_request\_sent\_back \| Merge job: CI failed, $conflict, or changes requested \|

\| $pull\_request\_sent\_back → $pull\_request\_in\_review \| Author fixes in new commits in the same session and re-adds the label \|

\| any but $pull\_request\_merged → $pull\_request\_closed \| Author or Ned \|

Only named agents and the merge job move a change between states. Subagents (headless reviewers, fix-round helpers, mini-agents) report to the named agent that started them, and that agent acts under its own token. A subagent never touches the label, posts an approval, closes a PR or calls the merge tool.

### 2.3 What our system checks

pull\_request\_merge checks these itself; they replace GitHub ruleset rules (§3).

\- Approved: an account other than the author's, of a different model family (§4), has an APPROVED review of the current head SHA as its latest review; that account did not push the head commit; and no account's latest review is CHANGES\_REQUESTED.

\- Green: the CI check lint-and-test succeeded on the head SHA. Other checks don't count.

\- No conflict: mergeable is true. If it is null, wait.

\- Gate-files rule: a PR that changes .github/, pyproject.toml, the gate script, pull\_request\_merge or the merge job also needs nedlern's approval, so a PR can't weaken its own gate unnoticed.

\- Main is green: if main's latest CI result failed, merge nothing and alert Ned.

The job runs pull\_request\_merge from main, never from the PR's branch, so a PR can't change the checks that judge it.

### 2.4 The merge job (#aspirational)

Every 5 minutes the merge job (plain code, no model) takes a single-flight lock (exiting if another run holds it), checks that main is green, lists open PRs labeled ready-to-merge oldest first, and acts on each. After each merge it re-reads the remaining PRs.

\| pull\_request\_merge reports \| Job action \|

\| --- \| --- \|

\| (draft) \| Skipped before the tool is called \|

\| $merged \| Done \|

\| $check\_pending (CI running, or mergeable null) \| Wait; alert Ned after 60 minutes pending \|

\| $not\_approved \| Wait \|

\| $check\_failed, $conflict, $changes\_requested \| Send back \|

\| $needs\_owner\_approval (gate files) \| Wait; tell Ned once per head SHA \|

\| $sha\_mismatch (head moved) \| Wait; re-read next run \|

\| $transient\_error (5xx, rate limit, timeout) \| Retry next run; after a timed-out merge call, read the PR's state first \|

\| $fatal\_error (bad token, unknown response) \| Skip the PR and alert Ned \|

Send-back: the job posts the reason as a PR comment as ned-review-merge, removes the label, and posts an entry to the scratchpad of the agent the branch prefix names (\<agent\>/\<task\>), falling back to nn-leader, at most once per (PR, head SHA, failure kind).

Waiting: the author's session checks the PR every few minutes until it merges or comes back, and tells nn-leader if it is approved and green but unmerged after an hour.

## 3. What GitHub Does vs. What Our System Does

\| Concern \| Where it lives now \| Note \|

\| --- \| --- \| --- \|

\| Only ned-review-merge (and Ned, for emergencies) updates main \| GitHub ruleset (kept) \| The one simple gate \|

\| Block force pushes and deletion of main \| GitHub ruleset (kept) \| Same ruleset \|

\| Agent tokens have no Workflows access \| GitHub token scope (kept) \| A PR can't rewrite the CI that judges it \|

\| Run CI \| GitHub Actions (kept) \| Our tool reads the result; it is not a required check \|

\| Required approving review \| Our system (§2.3) \| No longer needed in GitHub \|

\| Required status checks \| Our system (§2.3) \| No longer needed in GitHub \|

\| Dismiss stale approvals on push \| Our system: only an approval of the head SHA counts \| No longer needed in GitHub \|

\| Approval of the most recent push \| Our system: the approver did not push the head commit \| No longer needed in GitHub \|

\| CODEOWNERS on gate files \| Our system: gate-files rule \| No longer needed in GitHub \|

\| Squash merges only \| Our system: pull\_request\_merge always squashes \| No longer needed in GitHub \|

\| Cross-family approval, conflict and main-is-green checks \| Our system \| GitHub can't see model families \|

\| Delete head branch after merge \| GitHub repo setting (kept, optional) \| GitHub then retargets a stacked child PR onto main \|

So the two rulesets in [NN GitHub Identities & Permissions](./github-identities-and-permissions.md) shrink to one: nn-main-merge-restriction stays; nn-main-review-required is retired.

## 4. Identities and the Boundary

Everything on a machine runs as one Unix user; agents don't get separate OS users or VMs. The boundary is:

\- Each agent or agent type uses its own GitHub token, so every push, review and comment shows who did it, and privileges can be reserved per account.

\- Only the merge tool loads the ned-review-merge token. No agent session loads it or calls GitHub's merge API.

This is attribution plus convention, not prevention: any process of that user could read any token file. The job's alert on merges it didn't make (§6) makes a breach visible.

pull\_request\_merge holds an account-to-model-family map, because account names don't match agents (agy uses ubuntu-claude, claude uses mac-claude, codex uses mac-codex).

## 5. Lessons from Design-to-Main

Design-to-main was the old NedsNodes workflow from a design to a merged change ([design-to-main-state-machine.system.design.md](https://github.com/nedsnodes/nedsnodes/blob/main/docs/design-to-main/design-to-main-state-machine.system.design.md)): about 15 states, ending at a merge lane that merged as ned-review-merge.

Keep:

\- Code moves the change; agents only return verdicts. Its program held the legal transitions and checked each agent's exit against them.

\- One record. It used the branch as the record instead of a separate store; here the PR is the record and the state is computed from it.

\- One way onto main, pinned to the reviewed commit, with send-backs going to the agent that holds the context.

Avoid:

\- Subagents acting on their own. A subagent inherits its parent's token and session ID, so its pushes were credited to the parent and the subagent was recorded nowhere. Here only named agents and the merge job move states; subagents only report.

\- Designing the whole machine before running any of it. The old spec grew to 78 transition rows, and no end-to-end run is on record. This one has seven states: build the checks, run them by hand, then schedule the job.

\- A separate OS user for the merge token. The old project withdrew it when every agent turned out to have sudo. Here the boundary is per-agent tokens plus the job's alert on merges it didn't make.

## 6. Today vs. Target, and Operations

\| Piece \| Today \| Target \| Owner \|

\| --- \| --- \| --- \| --- \|

\| Gate script \| None; CI runs ruff check and pytest \| Read-only script (format check, lint, tests) run locally and called by CI \| merge-manager \|

\| CI calls the gate script \| Not yet; PR [ruff: format at line length 160](https://github.com/nedsnodes/NN/pull/21) asks for the format check \| ci.yml calls the gate script; nn-gdocs gets the same workflow \| Ned \|

\| Rulesets on main \| Two, on NN and nn-gdocs \| nn-main-merge-restriction only; Ned tests it on a throwaway PR \| Ned \|

\| pull\_request\_merge \| One PR per run; reports merged, blocked or error; pins the head \| Computes the state and runs every check in §2.3 \| merge-manager \|

\| Approval bridge \| An interactive session posts approvals under its own account \| The other-family named agent posts the review under its own account (open question 3) \| merge-manager \|

\| Merge job \| None; the tool is run by hand \| Scheduled every 5 minutes on one host (open question 1) \| merge-manager builds; Ned installs \|

\| Label and send-back \| None \| ready-to-merge label; PR comment, label removal, scratchpad entry \| merge-manager \|

Operations (#aspirational):

1\. Interval: every 5 minutes.

2\. Log: one line per run, giving main's CI state, each PR with its state and action, and any error.

3\. Dead-man alert: each completed run records its time; a separate check alerts Ned if the last success is more than 30 minutes old. Ned also gets a warning 14 days before the ned-review-merge token expires.

4\. Merges the job didn't make: each run compares main's new commits with its own merges and alerts Ned about any other, so every bypass or misused token leaves a record.

5\. Emergency merge: Ned merges as nedlern through the ruleset's admin bypass and posts the reason as a PR comment.

Suggestion (pending Ned): change the branch-sync rule in [AGENTS.md](https://github.com/nedsnodes/NN/blob/main/AGENTS.md) to match [NN Git & GitHub Rules](./git-and-github-rules.md): rebase and force-push only before review starts; after that, merge origin/main and push without force. Squash-merge makes rebasing pointless.

## 7. Open Questions

1\. #open-question Which host runs the merge job? Recommendation: ned-box, because it is always on and the identities doc already places ned-review-merge there; a sleeping Mac would stop merges.

2\. #open-question How does pull\_request\_merge find the author's family for a PR opened under nedlern? Recommendation: use the agent named by the branch prefix, and drop the case once each agent pushes under its own account.

3\. #open-question How does a headless reviewer's verdict become a GitHub review? Recommendation: a named agent of the reviewer's family (for example codex for a claude PR) runs or receives the headless review, decides, and posts it under its own account. The headless reviewer only reports, so no separate bridge is needed.

4\. #open-question Is Ned's one-time install of the merge job his standing permission to merge? Recommendation: yes, since the job runs pull\_request\_merge from main, is the only loader of the merge token, and alerts on merges it didn't make.

5\. #open-question Do we bring back any of design-to-main's earlier states (design, test-design, their reviews)? Recommendation: not now. Start with these seven PR states and add earlier ones only when a real failure shows one is needed.
