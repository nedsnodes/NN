Index: [NN Home](./README.md) (this doc exports to docs/merge\_\_hld.md) · Owner: merge-manager · Status: #placeholder · #edit · #last-edit: 2026-12-08 · #last-fast-review: pending · #last-full-review: pending

Builds: NN's merge system: the local gate script, the merge tool (pull\_request\_merge), the rulesets on main, and the scheduled merge job.

Runbooks: none yet.

Related: [NN Git & GitHub Rules](./git-and-github-rules.md) · [NN GitHub Identities & Permissions](./github-identities-and-permissions.md) · [NN Code Review\_\_hld](./code-review__hld.md) · [NN Documentation\_\_hld](./documentation__hld.md)

---

This page covers how an NN code change gets from an agent's branch onto main: the gate before the push, review, the merge, and what happens when a merge fails. It doesn't cover how to review code (see [NN Code Review\_\_hld](./code-review__hld.md)) or how accounts and tokens are provisioned (see [NN GitHub Identities & Permissions](./github-identities-and-permissions.md)). Each part is marked #live (runs today) or #aspirational (target).

## 1. Goal and Principles

Goal: every change that reaches main is formatted, linted, tested, approved by a reviewer from another model family under another account, and is exactly the commit that was reviewed, at the lowest total NN-cost.

1\. Minimize total cost over days 1 to 999 from now, not today's work. The limit is serialization: review and testing. A step that runs on every PR must be cheap, and a rare failure with a cheap fix doesn't earn a guard (2-Condition Guard Rule).

2\. Catch problems while the author has the context. Every check that can run before the push runs before the push, in the author's session. The author's session stays open until the merge, so a send-back reaches it in context.

3\. Use plain code wherever no judgment is needed. Only review needs a model.

4\. Run one gate in two places. The author runs the same read-only gate script locally that CI calls, so a green local run predicts a green CI run.

## 2. The Flow

The merge rule (#live): a PR merges only when its author and a reviewer from another model family agree, and only through pull\_request\_merge, which requires green CI and an approval from another account. [AGENTS.md](https://github.com/nedsnodes/NN/blob/main/AGENTS.md) and [NN Git & GitHub Rules](./git-and-github-rules.md) both state this rule. A relayed instruction is not an approval.

1\. Gate locally (#aspirational). Before pushing, the author runs the gate script: ruff format --check, ruff check, then pytest, all via uv run. CI calls the same script and runs the PR's own tests. Today CI runs ruff check and pytest but not the format check, and there is no shared script.

2\. Open the PR with the label (#aspirational). The author opens the PR and adds the ready-to-merge label at once. The label means "merge when approved and green". It is intent, never authorization. To hold a PR back, the author opens it as a draft.

3\. Get review (partly #live). A fresh mini-agent and a reviewer from another model family review the PR ([NN Code Review\_\_hld](./code-review__hld.md)). A headless reviewer has no GitHub credentials, so today an interactive agent session posts the approval under its own account. The approval bridge (§6) replaces this step.

4\. Fix in-session and get re-approval (#live). The author fixes findings in new commits in the same session and asks for re-approval. The ruleset dismisses an approval when commits are pushed, and pull\_request\_merge accepts only an approval of the head commit. Once review starts, the author never force-pushes ([NN Git & GitHub Rules](./git-and-github-rules.md)).

5\. Wait for the merge (#aspirational). The author's session stays open and checks the PR's state, labels and comments every few minutes until the PR merges or comes back. If the PR is approved and green but still unmerged after an hour, the author tells nn-leader.

6\. Merge on a schedule (#aspirational). Every 5 minutes the merge job (plain code, no model) runs as below. pull\_request\_merge squash-merges as ned-review-merge, pinned to the head SHA.

1\. Take a single-flight lock; if another run holds it, exit.

2\. Read main's latest CI result. If main is red, merge nothing and alert Ned.

3\. List open PRs labeled ready-to-merge, oldest first.

4\. For each, act on its state (table below). After each merge, re-read the remaining PRs' state before acting on them.

7\. Send back (#aspirational). The job posts the reason as a PR comment as ned-review-merge and removes the label. The waiting author fixes, re-adds the label, and returns to step 4. The job also posts an entry to the scratchpad of the agent the branch prefix names (\<agent\>/\<task\>), falling back to nn-leader, at most once per (PR, head SHA, failure kind).

\| PR state \| pull\_request\_merge reports \| Job action \|

\| --- \| --- \| --- \|

\| Approved and green \| merged \| Merge \|

\| Checks still running \| check\_pending \| Wait; alert Ned after 60 minutes pending \|

\| Required check failed \| check\_failed \| Send back \|

\| Conflicts with main \| conflict \| Send back \|

\| GitHub hasn't computed mergeable yet (null) \| check\_pending \| Wait \|

\| No approval of the head commit, or approval dismissed by a push \| not\_approved \| Wait \|

\| A reviewer requested changes \| changes\_requested \| Send back \|

\| Draft \| (job skips it before calling the tool) \| Skip \|

\| Head moved between read and merge \| sha\_mismatch \| Wait; re-read next run \|

\| GitHub 5xx, rate limit, timeout \| transient\_error \| Retry next run; after a merge call times out, read the PR's state first \|

\| Anything else (bad token, unknown response) \| fatal\_error \| Skip the PR and alert Ned \|

Definitions used by pull\_request\_merge:

\- Approved: some account other than the author's, whose model family differs from the author's (§4), has an APPROVED review of the current head SHA as its latest review, and no account's latest review is CHANGES\_REQUESTED.

\- Green: the required check lint-and-test succeeded on the head SHA. Other checks don't count.

## 3. Roles

\| Role \| Does \| Never \|

\| --- \| --- \| --- \|

\| Author \| Gates locally, opens the PR with the ready-to-merge label, fixes findings, waits for the merge \| Approves its own PR; merges; force-pushes once review starts \|

\| Reviewer \| Reviews and approves under its own account, from another model family \| Edits the branch \|

\| merge-manager \| Owns the gate script, pull\_request\_merge and the merge job; works only when they change \| Merges PRs day to day; changes rulesets, workflows or the job's host \|

\| Merge job \| Merges, waits or sends back, per §2 \| Runs PR code; makes judgment calls \|

\| Ned \| Owns privileged setup: rulesets, repo settings, CI workflows, CODEOWNERS, installing the job. Makes emergency merges (§7) \|  \|

## 4. Safety Rules

What enforces each boundary. Today (#live) the agent tokens (mac-claude, ubuntu-claude) and the ned-review-merge token are all readable by the one OS user every agent runs as. So "another account approves" and "only the merge tool merges" are prompt rules: an agent could read another account's token. Target (#aspirational): the merge job and the ned-review-merge token live on ned-box under a separate OS user, run by a systemd timer that Ned installs. Agents can't edit its unit, its checkout or its token, or start it by hand. It runs from a deployed, pinned checkout that changes only when Ned redeploys it, and it never runs PR code.

\| Rule \| Status \| Notes \|

\| --- \| --- \| --- \|

\| Pin the merge to the reviewed head commit \| #live \| pull\_request\_merge passes the head SHA to the merge call and accepts only an approval of that SHA; the ruleset dismisses stale approvals on push. \|

\| Approval of the most recent push \| #aspirational \| Off today, so an account that pushes to another's PR can then approve it. Ned turns it on. \|

\| Cross-family approval \| #aspirational \| GitHub enforces a different account, not a different model family, and the account names are misleading: agy uses ubuntu-claude, claude uses mac-claude, codex uses mac-codex. pull\_request\_merge holds an account-to-family map and requires the reviewer's family to differ from the author's. PRs opened under nedlern are open question 3. \|

\| Protected gate files \| #aspirational \| CODEOWNERS makes nedlern owner of .github/, pyproject.toml, the gate script and pull\_request\_merge, with code-owner review required, so a PR can't weaken its own gate unnoticed. CI runs the PR's own tests. \|

\| Conflict check \| #aspirational \| pull\_request\_merge reads mergeable. Today a conflicted PR comes back as an error from GitHub. \|

\| Non-strict required checks; never merge into a red main \| #aspirational \| Strict checks plus dismissal of stale reviews would force a re-review of every concurrent PR. Instead the job checks main's latest CI first. \|

\| Squash merges only \| #aspirational \| The ruleset allows merge, squash and rebase today. Ned restricts it to squash. \|

\| Append-only branch once review starts \| #live in NN Git & GitHub Rules \| Push new commits or merge origin/main; never force-push. AGENTS.md still says rebase and force-push (Suggestion in §5). \|

\| Stacked PRs \| #aspirational \| GitHub's automatic deletion of head branches replaces the tool's own branch delete. After a parent squash-merges, the child PR updates onto main and is re-approved. \|

\| Checks always required \| #aspirational \| The job never passes --no-checks-required. \|

## 5. Open Questions

1\. #open-question Is Ned's one-time install of the merge job its standing permission to merge? Recommendation (both reviewers): yes, provided the job runs under a separate OS user agents can't reach, holds the only copy of the ned-review-merge token, and runs from a pinned checkout (§4).

2\. #open-question Until that separate OS user exists, does Ned accept that the account boundaries are prompt rules only? Recommendation (Fable): Ned accepts it in writing for that period, and the merge job doesn't run on the Mac.

3\. #open-question How does pull\_request\_merge find the author's family for a PR opened under nedlern? Recommendation: use the agent named by the branch prefix, and drop the case once each agent pushes under its own account.

4\. #open-question Who builds the approval bridge? Recommendation: merge-manager, since merges wait on it, with security-manager reviewing because it handles reviewer tokens.

Suggestion (pending Ned): change the branch-sync rule in [AGENTS.md](https://github.com/nedsnodes/NN/blob/main/AGENTS.md). Rebase and force-push only before review starts. After that, sync append-only by merging origin/main and pushing without force. Squash-merge makes rebasing pointless. [NN Git & GitHub Rules](./git-and-github-rules.md) already says this.

## 6. What Exists Today vs. Target

\| Piece \| Today \| Target \| Owner \|

\| --- \| --- \| --- \| --- \|

\| Gate script \| None; CI runs ruff check and pytest \| Read-only script (format check, lint, tests) run locally and called by CI \| merge-manager \|

\| CI calls the gate script \| Not yet; agent tokens have no Workflows access. PR [ruff: format at line length 160](https://github.com/nedsnodes/NN/pull/21) asks for the format check \| ci.yml calls the gate script \| Ned \|

\| Rulesets on main \| Both active on NN and nn-gdocs \| Same, plus the rows below \| Ned \|

\| Approval of the most recent push \| Off \| On \| Ned \|

\| Merge methods \| Merge, squash and rebase allowed \| Squash only \| Ned \|

\| Automatic deletion of head branches \| Off \| On \| Ned \|

\| CODEOWNERS \| None \| nedlern owns .github/, pyproject.toml, the gate script and the merge tool; code-owner review required \| Ned \|

\| Ruleset test \| Not run; bypass actors aren't visible to agent tokens \| Ned runs a throwaway-PR test of both rulesets (including that GitHub retargets a stacked child PR) and records the result in [NN GitHub Identities & Permissions](./github-identities-and-permissions.md) \| Ned \|

\| CI on nn-gdocs \| No workflow \| lint-and-test required check. Until then the job covers only repos with the required check (NN) \| Ned \|

\| pull\_request\_merge \| One PR per run; reports merged, blocked or error; pins the head; deletes the branch \| Distinct states (§2), reads mergeable, account-to-family map, leaves branch deletion to GitHub \| merge-manager \|

\| Approval bridge \| Missing; an interactive session posts approvals under its own account \| A trusted step outside the sandbox posts the reviewer's approval under the reviewer's account \| Open question 4 \|

\| ready-to-merge label \| None \| Added by the author when opening the PR \| merge-manager \|

\| Merge job \| None; the tool is run by hand per PR \| systemd timer on ned-box, separate OS user, pinned checkout \| merge-manager builds; Ned installs \|

\| Send-back \| None \| PR comment, label removal and scratchpad entry \| merge-manager \|

## 7. Operations (#aspirational)

1\. Interval: the merge job runs every 5 minutes.

2\. Log: one line per run, giving main's CI state, each PR seen with its action, and any error.

3\. Last success: each completed run records its time.

4\. Dead-man alert: if the last success is more than 30 minutes old, Ned gets an alert. Ned also gets a warning 14 days before the ned-review-merge token expires.

5\. Emergency merge: Ned merges as nedlern through the ruleset's admin bypass and posts the reason as a PR comment. The job logs every merge to main it didn't make, so each bypass leaves a record.
