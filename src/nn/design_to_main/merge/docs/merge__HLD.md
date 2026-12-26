Parent: [design\_to\_main\_\_AA](../../design_to_main__AA.md) · [git\_and\_github\_\_AA](../../git_and_github/git_and_github__AA.md) · Exports To: src/nn/design\_to\_main/merge/docs/merge\_\_HLD.md · Owner: design\_to\_main\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T05:00Z · #last\_fast\_review: 2026-12-26T04:42Z · #last\_full\_review: 2026-12-25T23:51Z

Builds: NN's merge subsystem: the local gate script, the merge tool (pull\_request\_merge), the rulesets on main, and the scheduled merge job.

Runbooks: none yet.

Related: [git\_and\_github\_rules](../../git_and_github/git_and_github_rules.md) · [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) · [code\_review\_\_AA](../../code_review/code_review__AA.md) · [documentation\_\_AA](../../../PIA/prose_info/documentation__AA.md)

---

This page covers how an NN code change gets from an agent's branch onto main: its states, who or what moves it, the one gate at GitHub, and send-backs. It doesn't cover how to review code ([code\_review\_\_AA](../../code_review/code_review__AA.md)) or how accounts, Apps and tokens are provisioned ([github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)). Parts are marked `#live` (runs today) or `#aspirational` (target); almost all of the state machine is `#aspirational`.

## 1. Goal and Principles

Goal: every change that reaches main is formatted, linted, tested, approved by the review tool (and, for protected files or while another family is running, by an agent of another model family), and is exactly the commit that was reviewed, at the lowest total NN-cost.

1\. Our system owns the process. A change moves through a small state machine (§2) driven by NN's own tools and named agents. The rules for approval, green and the protected files' second-family review live in our code, where we can read, test and change them.

2\. GitHub is storage plus one simple gate. It stores the PRs, reviews, labels and CI results our tools read, and enforces one rule: only the nn-merge App, whose token only the merge tool mints, can update main (besides the user's admin bypass). GitHub is complex and sometimes goes down, so we depend on as few of its rules as we can.

3\. Minimize total cost over days 1 to 999. Review and testing serialize, so a step that runs on every PR must be cheap, and a rare failure with a cheap fix doesn't earn a guard (2-Condition Guard Rule).

4\. Use plain code wherever no judgment is needed. Only review needs a model.

5\. Catch problems while the author has the context. The author runs the same gate script CI runs before pushing (`#aspirational`: today the author runs ruff and pytest by hand, §5), and keeps the session open until the merge, so a send-back reaches it in context.

## 2. The State Machine

A change is one PR. Its state is not stored anywhere new: the merge tool computes it each run from facts GitHub already holds (draft flag, label, reviews, CI result and mergeable for the head commit).

The merge rule (`#live`): a PR merges only through pull\_request\_merge, as the nn-merge App, once the review tool's App nn-review1 has approved its head commit and CI is green; a protected-file PR also needs an approval of the head from an agent of another model family (§2.3); any other PR needs one only while another family is running ([git\_and\_github\_rules](../../git_and_github/git_and_github_rules.md)), which pull\_request\_merge doesn't check. A relayed instruction is not an approval. No PR waits for the user's yes, protected-file PRs included, except a change to AGENTS.md (§2.3).

Today (`#live`): once those approvals are in, the interactive author agent runs pull\_request\_merge --app nn-merge by hand. Target (`#aspirational`): only the scheduled merge job (§2.4) runs it, and hand runs stop once the job is installed, except for PRs that change AGENTS.md (§2.3). The rest of §2 describes the target.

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

\| 7 \| $pull\_request\_ready \| Every check in §2.3 passes, and the PR's base is main. A PR that changes AGENTS.md never matches, because the job leaves it to an agent \|

\| 8 \| $pull\_request\_approved \| Anything else: CI pending or failed, mergeable null or false, or a protected-file PR waiting on its second-family approval \|

### 2.2 Transitions (#aspirational)

\| From → To \| Driver and trigger \|

\| --- \| --- \|

\| (none) → $pull\_request\_drafting \| Author runs the gate script locally, pushes, opens the PR \|

\| $pull\_request\_drafting → $pull\_request\_in\_review \| Author marks it ready and adds the label ("merge when approved and green": intent, never authorization) \|

\| $pull\_request\_in\_review → $pull\_request\_approved \| nn-review1 posts an APPROVED review of the head SHA \|

\| $pull\_request\_approved → $pull\_request\_ready \| Computed: CI is green, mergeable is true, and any second-family approval the PR needs is in (§2.3) \|

\| $pull\_request\_approved or $pull\_request\_ready → $pull\_request\_in\_review \| Author pushes a new commit; the old approval no longer covers the head \|

\| $pull\_request\_ready → $pull\_request\_merged \| Merge job, through pull\_request\_merge, pinned to the head SHA (an agent, for a PR that changes AGENTS.md) \|

\| $pull\_request\_in\_review, $pull\_request\_approved or $pull\_request\_ready → $pull\_request\_sent\_back \| Merge job: CI or the combined test failed, $conflict, or changes requested on the head SHA \|

\| $pull\_request\_sent\_back → $pull\_request\_in\_review \| Author fixes in new commits in the same session and re-adds the label \|

\| any but $pull\_request\_merged → $pull\_request\_closed \| Author or the user \|

Only named agents and the merge job move a change between states. Subagents (headless reviewers, fix-round helpers, mini-agents) report to the named agent that started them, and that agent acts under its own token. A subagent never touches the label, posts an approval, closes a PR or calls the merge tool.

### 2.3 What our system checks

pull\_request\_merge checks these itself; they replace rules in the GitHub rulesets (§3). Reviews that count, stale approvals, untrusted PR text, green, no conflict and the protected-files rule are `#live`. The pusher, a second family's approval on other PRs, and main is green are `#aspirational`.

- Reviews that count: the approval that every PR needs counts only from the review tool's App, nn-review1\[bot\] (user type Bot, so an account can't claim its login), as its latest review of the head commit. Besides nn-review1, only reviews by the repo's owner, org members and collaborators count, since on a public repo anyone can leave a review; any of them whose latest review asks for changes blocks. A review by a deleted account (GitHub gives it no user) neither approves nor blocks.
- Stale approvals: nn-review1's approval binds to the head and the base branch through the marker on its review's last line. A missing, dismissed or older-head approval, or a marker naming another base (a stacked PR retargeted onto main), blocks until the review tool reviews again. The second family's approval of a protected file doesn't count either if its marker names another base.
- Untrusted PR text: the review tool's brief carries the PR's description and diff as data, each inside a backtick fence longer than any backtick run in it, so a PR author can't close the fence and turn their text into instructions to the reviewer whose approval gates the merge. The review runs in two passes: the first reports every problem it suspects, and the second checks those findings under the brief and drops the wrong and trivial ones. A real defect that is unlikely is reported as minor, which never blocks; for the rest the brief asks only for likely failures. When a PR fixes a failure that has happened, any path it leaves open to the same wrong result counts as likely.
- Pusher (`#aspirational`, for a protected file's second-family approver): the account that pushed the head commit comes from GitHub's repository activity API (GET /repos/nedsnodes/\<repo\>/activity?ref=refs/heads/\<branch\>): the actor of the push whose after SHA equals the head SHA. The commit's author or committer never stands in for it. If no such push is found, the tool fails closed ($fatal\_error).
- Green: on GitHub, the ruleset requires the CI check lint-and-test to pass on the head SHA. pull\_request\_merge's own check is looser: it needs at least one check run on the head SHA (none is allowed only with --no-checks-required), every check completed, and each concluding success, skipped or neutral. It reads all of GitHub's pages of check runs, counts only the latest run of each check (same name, same GitHub App), and requires no check by name. Before the cutover (§5) it must require lint-and-test by name, because GitHub then no longer does, and any other check that passed would be enough.
- A second family's approval on other PRs (`#aspirational`): today the agent that merges checks it, when another family is running. pull\_request\_merge must check it before the merge job replaces that agent, because the job is plain code and nothing else would.
- No conflict (`#live`): if mergeable is false, the PR is blocked, and its author is told to merge the base into the branch. GitHub starts no checks for a PR that conflicts. So when there are none and mergeable is still null, the reason says that a conflict may be why. If there are checks, the combined test (§2.5) finds the conflict.
- Protected-files rule: a PR that changes a protected file (GATE\_FILE\_PREFIXES in pull\_request\_merge: .github/, the merge skill, the merge, review and workflow-push tools, the merge gate (src/nn/design\_to\_main/merge/merge\_gate), the code\_review setup, mini\_agent\_start, the GitHub token code, the tool that stores nn-agy's token in the merge gate (src/nn/identity\_and\_security/github\_account\_token\_store), the Mac's ssh forced command (src/nn/identity\_and\_security/mac\_requests), the agy review tool (pull\_request\_agy\_review, which posts as nn-agy, on the Mac or through the merge gate's agy-review verb), the codex review tool (pull\_request\_codex\_review, which posts as nn-codex through the merge gate's codex-review verb, and the pull\_request\_review reviewer it runs, in which codex finds problems in one pass and checks them in a second), and the modules they import) also needs an APPROVED review of the head from an agent of another model family than the review tool's Claude, today nn-agy or nn-codex (GATE\_FILE\_OTHER\_FAMILY\_APPROVERS; nn-agy's counts only when pull\_request\_agy\_review posted it, and no account's approval of its own PR counts), so a PR can't weaken its own gate unnoticed. pyproject.toml, uv.lock and AGENTS.md are protected files too. No person approves by hand, but a change to AGENTS.md, the rules every agent works by, also needs the user's yes. A PR that only exports text the user has already accepted in the Google Doc AGENTS.md is exported from has that yes; any other change to AGENTS.md needs it separately. pull\_request\_merge can't check for the yes, so the agent that merges does, and the merge job (§2.4) leaves these PRs to an agent. Rulesets aren't files: changing them is an admin action the user takes.
- Main is green: if main's latest CI result failed, merge nothing and alert the user.

The job runs pull\_request\_merge as nn-merge-gate (§4), from its own private clone, hard-reset to origin/main on each run, never from the PR's branch, so a PR can't change the checks that judge it.

### 2.4 The merge job (#aspirational)

Every 5 minutes the merge job (plain code, no model) takes a single-flight lock (exiting if another run holds it), checks that main is green, lists open PRs labeled ready-to-merge oldest first, and acts on each. After each merge it re-reads the remaining PRs.

Independent PRs never wait for each other: if 3 of 10 are rejected, the other 7 merge. A stacked PR waits until its base has merged, even if it passed its own review. A rejected base is normally fixed, not dropped; if it is dropped, the PRs stacked on it are reworked or closed.

Nothing reaches main until the exact combination being merged has been tested together, because PRs that each pass alone can still break main together. The combined test (§2.5) enforces it. CI alone doesn't: it tests each PR, but GitHub doesn't require the branch to be up to date with main.

What runs the combined test: pull\_request\_merge itself, one PR at a time (the user, 2026-12-24; §2.5). Their yes doesn't cover other ways to run it: GitHub's merge queue, changing the rulesets or .github/ for it, or testing several PRs as a group. Ask before any of those.

§2.1 is the PR's state; this table is what pull\_request\_merge reports for one PR, and what the job does next. The tool reports the first row that applies, top to bottom; $transient\_error and $fatal\_error can stop it at any point.

\| pull\_request\_merge reports \| Job action \|

\| --- \| --- \|

\| (draft) \| Skipped before the tool is called \|

\| $fatal\_error (bad token, unknown response, pusher not found) \| Skip the PR and alert the user \|

\| $changes\_requested (on the head SHA) \| Send back \|

\| $conflict \| Send back \|

\| $check\_failed \| Send back \|

\| $not\_approved (including a CHANGES\_REQUESTED on an older SHA) \| Wait \|

\| $check\_pending (CI running, or mergeable null) \| Wait; alert the user after 60 minutes pending \|

\| blocked: a protected-file PR without its second-family approval \| Wait; tell the author once per head SHA \|

\| $sha\_mismatch (head moved) \| Wait; re-read next run \|

\| $transient\_error (5xx, rate limit, timeout) \| Retry next run; after a timed-out merge call, read the PR's state first \|

\| $merged \| Done \|

Results of the combined test (§2.5) come on top of the table. The job sends the PR back when its tests failed, it conflicts with main, or its dependencies can't be installed. It waits for its next run when the tests couldn't run, the wait for the lock ran out, main moved twice, or a protected file changed on main. When it is unknown whether the PR merged, it reads the PR's state first.

Alerts: every alert for the user becomes a task in user\_tasks\_\_list (Drive only) (open question 4).

Send-back: the job posts the reason as a PR comment as nn-merge, messages the author with send\_named\_agent\_message, and removes the label last, so that a run that fails halfway is finished by the next one. If the author's account maps to no named agent, the message goes to nn-leader. Each comment and message is sent at most once per (PR, head SHA, failure kind).

Waiting: the author's session checks the PR every few minutes until it merges or comes back, and tells nn-leader if it is approved and green but unmerged after an hour.

Recovery: there is only main, with no release-candidate or last-known-good branch. Changes are tested before they reach main, and a change that still fails in use is reverted there. Squash merging makes each PR one commit on main, so the PR is the unit of revert. If main's CI is red, a revert meets the same block as any other fix (open question 2).

Picking up main (`#aspirational`): agents get updated tools, MCP servers, prompts and skills as soon as they are on main. Each machine pulls main after every merge. Agents load tools, skills and prompts from the main checkout, not from their own worktree, except to test a change to them. A running MCP server and a session's standing instructions don't change until a restart, so agents that use them are told to restart at their next pause.

### 2.5 The combined test (#live)

Just before it merges a PR, pull\_request\_merge tests the PR combined with the latest main, and merges only if every test passes. It works the same whether an agent or the merge job (§2.4) starts it. The PR gets no extra review, and its branch is never changed, so its approvals still count.

Steps, after every check in §2.3 has passed:

1\. Take the repo's merge lock, so that only one PR in that repo is tested and merged at a time. A run that finds the lock taken waits for it. If it is still taken when the wait runs out, the PR is blocked, and the message says to run it again. The same happens if a protected file changed on NN's main while the run waited, since the run still has the old rules.

2\. Read main's commit and combine it with the PR's head in a throwaway clone, giving the same files that the squash merge will give.

3\. Copy those files to a new, empty folder of the Unix user nn-merge-test, and run the repo's CI commands there: first uv sync, which downloads the packages, then the rest at the same time. The commands for NN and nn-gdocs are in pull\_request\_combined\_test\_\_commands.json, and a test checks that NN's match ci.yml. NN's are read from the combined files, so a PR that changes CI, or moves a folder CI uses, is tested with its own list. A list without a command at the top of the repo that starts with uv run pytest blocks the PR, because it would pass with no tests run. If the PR's list lacks a command that main's has, the PR isn't blocked, but a warning names the command, and the PR's description must say why. The list is a protected file, so both reviews guard it.

4\. Check that main is still at the commit from step 2. If it has moved, go back to step 2 once. If it moves again, the PR is blocked.

5\. Read the PR, its reviews and its CI results again, and repeat every `#live` check in §2.3 and the draft check, because the wait and the tests take minutes. If one no longer holds, the PR is blocked. Then merge, with the PR's head pinned. If the merge call fails with anything but a refusal by GitHub (HTTP 4xx), the PR may have merged: changed is null, and the reason says how to check before running it again. Then check that main's new commit has exactly the tested files and follows the tested main. If it doesn't, the tool's output warns the agent that merged, who checks main's CI run and tells nn-leader if it fails. Once the job merges, it sends the warning to nn-leader. GitHub can pin the PR's head but not main, so someone who merges without the gate in the second between steps 4 and 5 (only the user can) is noticed, not stopped.

What the author sees when the PR doesn't merge:

- Tests failed: "failed when combined with main at COMMIT", the commands that failed, the names of the failed tests and the end of the output. The author merges origin/main into the branch, fixes the failure and gets the new head reviewed. A PR that conflicts with main gets the same instruction, with the names of the conflicting files if the combined test found the conflict, and without them if GitHub had already reported it (§2.3).
- The tests couldn't run (no nn-merge-test user, uv sync failed, time ran out): the PR is blocked, and the message says that the tests didn't run, not that they failed. The author runs it again, and tells design\_to\_main\_manager if it happens twice. If uv sync failed for another reason than a failed download, the combined dependencies are at fault: the author merges origin/main into the branch and fixes them there. §2.4 says what the merge job does in each case.

Where the tests run: a PR's code can run during uv sync as well as during the tests, so both run as nn-merge-test. That user can't read nn-merge-gate's home, where the App keys are, and can't write to anything the gate runs. It has no keys, no logins and no sudo. Its environment is cleared, and its uv cache is its own. A sudoers rule lets nn-merge-gate, and no agent, run commands as nn-merge-test. merge\_gate\_install creates the user and the rule. Each run gets its own process list (bwrap --unshare-pid --die-with-parent), so when time runs out nothing is left running, and its folder is deleted afterwards.

Time: the wait for the lock has a limit of 1,800 seconds. The tests have their own limit of 480 seconds, which starts after the wait, so a long queue never shortens a test. The launcher stops a merge after 2,700 seconds, which leaves time for the checks before and after. NN's tests run in 6 processes at once (uv run pytest -n 6), here and in ci.yml. That takes about 40 seconds, measured on ned-box outside the gate on 2026-12-25; in one process, the same tests took 248 seconds in the gate. Six leaves 10 of ned-box's 16 CPUs to the agents.

Changing the combined test, in this order, because a gate that wrongly blocks everything would also block its own fix:

1\. Run the changed code on an open PR first, as nn-merge-test. The launcher can't do this, because it runs only main's code, so the agent that changes it uses its own sudo rights for this one step.

2\. Merge the change.

3\. Right after that merge, run the launcher with --dry-run on an open PR that is ready to merge, which runs the combined test but merges nothing. If the gate is broken, the way out is the user's emergency merge (§5) of a revert.

## 3. What GitHub Does vs. What Our System Does

The Target ownership column is where each concern lives after the cutover (§5). Until then both rulesets on main stay active.

\| Concern \| Target ownership \| Note \|

\| --- \| --- \| --- \|

\| Only nn-merge (and the user, for emergencies) updates main \| GitHub ruleset (kept) \| The one simple gate \|

\| Block force pushes and deletion of main \| GitHub ruleset (kept) \| Same ruleset \|

\| Block force pushes on every branch of nedsnodes/NN \| GitHub ruleset (kept) \| Its own ruleset, nn-all-branches-no-force-push, with no other rule \|

\| Squash merges only \| GitHub repo setting (squash only); pull\_request\_merge also always squashes \| A repo setting, not a ruleset rule \|

\| Agent tokens have no Workflows access \| GitHub token scope (kept) \| An agent can't push a change to .github/workflows/. A PR can still change the combined test's list of commands, which is a protected file (§2.5) \|

\| Run CI \| GitHub Actions (kept) \| Our tool reads the result; it is not a required check \|

\| Required approving review \| Our system (§2.3) \| In GitHub until the cutover; GitHub counts nn-review1's approval only because the App holds Contents: write (tested on nedsnodes/nn-canary) \|

\| Required status checks \| Our system (§2.3) \| In GitHub until the cutover \|

\| Dismiss stale approvals on push \| Our system: only an approval of the head SHA counts \| In GitHub until the cutover \|

\| Approval of the most recent push \| Our system: the approver did not push the head commit (activity API) \| In GitHub until the cutover \|

\| CODEOWNERS on protected files \| Our system: protected-files rule (a second family's approval) \| In GitHub until the cutover \|

\| Second-family approval on protected files, conflict and main-is-green checks \| Our system \| GitHub can't see model families \|

\| Delete head branch after merge \| GitHub repo setting (kept, optional) \| Off today; pull\_request\_merge deletes the branch by API, but keeps it while open PRs are based on it, because GitHub would close them ([git\_and\_github\_rules](../../git_and_github/git_and_github_rules.md) §1) \|

So the two rulesets on main (recorded in [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)) shrink to one, nn-main-merge-restriction, and nn-main-review-required is retired after the cutover. The remaining ruleset's shape:

- Rules: update, non\_fast\_forward and deletion on main.
- Bypass: the nn-merge App in pull-request-only mode, and the user as org admin, always.
- Agents hold Write only, so they can push branches and open PRs but can't update main.

## 4. Identities and the Boundary

Each actor has its own GitHub identity, so every push, review and merge shows who did it: agents use their own accounts (nn-claude, nn-agy, nn-codex), the review tool posts as the App nn-review1, and pull\_request\_merge merges as the App nn-merge. Both Apps belong to the nedsnodes organization. Each tool mints a one-hour token per run with github\_token\_mint, narrowed to the PR's repository: the merge tool gets contents write, pull requests write and checks read; the review tool gets contents read and pull requests write. The boundary is:

- Today (`#live`): on ned-box, a separate Unix user, nn-merge-gate, alone holds both App keys and its own clones of NN and nn-gdocs, and runs the review and merge tools. Agents reach it only through its launcher (sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate), which the author agent runs by hand. The Mac keeps its copies of both keys (accepted). transcript\_sweep flags any nn-merge or nn-review1 mint, or any read of their keys, outside pull\_request\_merge and pull\_request\_mini\_agent\_review.
- Target (`#aspirational`): the merge job runs there on its own, with no agent starting it.

Agents keep passwordless sudo, so even the separate user guards against accidents, not a determined agent; full isolation would need agents to lose sudo, a later decision for the user. The job's alert on merges it didn't make (§5) makes a breach visible.

## 5. Today vs. Target, and Operations

\| Piece \| Today \| Target \| Owner \|

\| --- \| --- \| --- \| --- \|

\| Gate script \| None; CI runs ruff check and pytest \| Read-only script (lint, tests) run locally and called by CI. The formatting check runs only locally (ruling of 2026-12-10) \| design\_to\_main\_manager \|

\| CI calls the gate script \| ci.yml runs ruff check, NN's pytest, nn\_gdocs's own pytest (in src/nn/tools/gdocs\_tools/nn\_gdocs, with that project's environment; added by NN PR 223) and the docs export gate (nn.PIA.prose\_info.docs\_export --verify-gate). An agent changes ci.yml only through pull\_request\_workflow\_push. It never checks formatting or line length: ruff format stays a local habit \| ci.yml calls the gate script; nn-gdocs gets the same workflow \| The user \|

\| Rulesets on main \| Two, on NN and nn-gdocs: nn-main-merge-restriction (nn-merge is its bypass actor) and nn-main-review-required, both active \| nn-main-merge-restriction only (shape in §3), after the cutover below \| The user \|

\| pull\_request\_merge \| One PR per run, as nn-merge; counts only nn-review1's approval and checks the protected-files rule; reports merged, blocked or error; pins the head \| Computes the state and runs every check in §2.3 \| design\_to\_main\_manager \|

\| Approval bridge \| The review tool (pull\_request\_mini\_agent\_review, whose code\_review setup sets its model and effort) posts APPROVE or REQUEST\_CHANGES as nn-review1 and logs its effort and claude version \| pull\_request\_review's panel of three families posts as nn-review1 ([code\_review\_\_AA](../../code_review/code_review__AA.md), Deferred) \| design\_to\_main\_manager \|

\| Merge job \| None; once approved, the interactive author agent runs pull\_request\_merge by hand \| Scheduled every 5 minutes on ned-box, as nn-merge-gate (§4), from its own private clone hard-reset to origin/main each run; hand runs stop once it is installed, except for PRs that change AGENTS.md \| design\_to\_main\_manager builds; the user installs \|

\| Label and send-back \| None \| ready-to-merge label; PR comment, message to the author, label removal \| design\_to\_main\_manager \|

Cutover, in order:

1\. Build each §2.3 check and the gate script, with tests, while nn-main-review-required stays active.

2\. The user runs deliberately bad throwaway PRs, and the tool must refuse each: unapproved, a stale approval (of an older SHA), red CI, an approval from an account other than nn-review1, and a protected-file change that only nn-review1 has approved. One good throwaway PR must merge.

3\. The user installs the merge job, and it has run without errors.

4\. Only then retire nn-main-review-required (open question 3).

Operations (`#aspirational`):

1\. Interval: every 5 minutes.

2\. Log: one line per run, giving main's CI state, each PR with its state and action, and any error.

3\. Dead-man alert: each completed run records its time; a separate check alerts the user if the last success is more than 60 minutes old, because one merge alone may take 45 (§2.5). The canary checks that nn-merge and nn-review1 can each mint a token narrowed to what they need.

4\. Merges the job didn't make: each run compares main's new commits with its own merges and alerts the user about any other, so every bypass or misused token leaves a record.

5\. Emergency merge: the user merges as nedlern through the ruleset's admin bypass and posts the reason as a PR comment.

## 6. Open Questions

1\. #open-question Do we bring back any of design-to-main's earlier states (design, test-design, their reviews)? Recommendation: not now. Start with these seven PR states and add earlier ones only when a real failure shows one is needed.

2\. #open-question When main's CI is red, the job merges nothing, so it can't merge the PR that fixes main. How does the fix land? Options: the user emergency-merges the fix (§5 Operations), or a label lets the job merge exactly one PR while main is red. Recommendation: the user's emergency merge for now; it needs no new code, and a red main should be rare because every PR is green before it merges. Build the label path only if red mains recur.

3\. #open-question When is nn-main-review-required retired? Recommendation: only after every §2.3 check is built and tested and the user's throwaway PRs (§5 cutover) are each refused, and not before the merge job is installed. Until then it stays as a second gate at no extra cost.

4\. #open-question Where do alerts for the user go? Recommendation: user\_tasks\_\_list (Drive only), the one list of what needs the user, so alerts don't scatter across PR comments and scratchpads.

## 7. Rulings

The user's decisions this design rests on, newest first. The design above already follows them.

- 2026-12-25: A change to the merge gate's code that has passed review in a PR doesn't need the user's yes. Asked exactly that, with no as the recommendation: "I'm happy to defer to our own agents on the merge-gate rules." What the agents decided under this ruling: .github/ files count as gate code, because they are protected files (§2.3); installing on ned-box exactly what a merged PR contains (merge\_gate\_install) needs no further yes. Still the user's: a change to AGENTS.md, rulesets, App permissions, keys, secrets, token scopes, and other ways to run the combined test (§2.4).
- 2026-12-24: AGENTS.md is a protected file, and a change to it needs the user's yes (§2.3). "I want agents.md to be protected too."
- 2026-12-21: Nothing reaches main untested in combination. "Nothing should get to main that hasn't been tested together. Partial testing is just that."
- 2026-12-21: One main, with no release-candidate or last-known-good branch. "Ideally we just have main, and things don't go to main until they are tested"
- 2026-12-21: Each merge run takes whatever is ready. "Merges maybe simply sweep up whatever is ready to merge since the last successful merge?"
- 2026-12-21: Agents get updated tools, MCP servers, prompts and skills as soon as they are on main.
- 2026-12-10: A PR that has passed review merges without asking the user, protected-file PRs included. Rulesets, App permissions, keys, secrets and token scopes still need the user's approval.
- 2026-12-10: Only nn-review1's review approval counts toward a merge. While another model family is running, an agent of a family other than the author's approves too.
- 2026-12-10: Protected files need a second model family's approval, not the user's.
- 2026-12-10: The merge job runs on ned-box, as a separate Unix user that alone holds the nn-merge and nn-review1 keys there. The Mac keeps its copies: "I would leave it on Mac anyway, because like I said, I don't see any real harm"
- 2026-12-10: CI never checks formatting or line length. Running ruff format is a local habit.
- 2026-12-08: No merge waits for the user. "You don't need to ask me about any merges. I approve at the GDOC level."

## 8. Notes

What we learned from design-to-main, the old NedsNodes workflow from a design to a merged change ([design-to-main-state-machine.system.design.md](https://github.com/nedsnodes/nedsnodes/blob/main/docs/design-to-main/design-to-main-state-machine.system.design.md)):

- Subagents acted on their own. A subagent inherits its parent's token and session ID, so its pushes were credited to the parent and the subagent was recorded nowhere. That is why only named agents and the merge job move states here.
- The whole machine was designed before any of it ran. The spec grew to 78 transition rows, and no end-to-end run is on record. That is why we build the checks, run them by hand, and only then schedule the job.
- A separate OS user was treated as a wall, then withdrawn when every agent turned out to have sudo. That is why NN's separate user (§4) counts only as a guard against accidents.
