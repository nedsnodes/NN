Parent: [design\_to\_main\_\_AA](../../design_to_main__AA.md) · [git\_and\_github\_\_AA](../../git_and_github/git_and_github__AA.md) · Exports To: src/nn/design\_to\_main/merge/docs/merge\_\_HLD.md · Owner: design\_to\_main\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T10:02Z · #last\_fast\_review: 2026-12-27T01:47Z · #last\_full\_review: 2026-12-25T23:51Z

Builds: NN's merge subsystem: the local gate script, the merge tool (pull\_request\_merge) and the rulesets on main.

Runbooks: none yet.

Related: [git\_and\_github\_rules](../../git_and_github/git_and_github_rules.md) · [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) · [code\_review\_\_AA](../../code_review/code_review__AA.md) · [docs\_system\_\_AA](../../../pinfo/docs_system/docs_system__AA.md)

---

This page covers how an NN code change gets from an agent's branch onto main: what must hold first, who merges it, and the one gate at GitHub. It doesn't cover how to review code ([code\_review\_\_AA](../../code_review/code_review__AA.md)) or how accounts, Apps and tokens are provisioned ([github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)). Parts are marked `#live` (runs today) or `#aspirational` (target).

## 1. Goal and Principles

Goal: every change that reaches main is formatted, linted, tested, approved by the review tool and by codex or agy, and is exactly the commit that was reviewed, at the lowest total NN-cost.

1\. Our system owns the process. A change gets to main through NN's own tools and named agents (§2). The rules for approval, green and the second family's review live in our code, where we can read, test and change them.

2\. GitHub is storage plus one simple gate. It stores the PRs, reviews and CI results our tools read, and enforces one rule: only the nn-merge App, whose token only the merge tool mints, can update main (besides the user's admin bypass). GitHub is complex and sometimes goes down, so we depend on as few of its rules as we can.

3\. Minimize total cost over days 1 to 999. Review and testing serialize, so a step that runs on every PR must be cheap, and a rare failure with a cheap fix doesn't earn a guard (2-Condition Guard Rule).

4\. Use plain code wherever no judgment is needed. Only review needs a model.

5\. Catch problems while the author has the context. The author runs the same gate script CI runs before pushing (`#aspirational`: today the author runs ruff and pytest by hand, §5), and keeps the session open until the merge, so a failure reaches it in context.

## 2. From a Branch to Main

### 2.1 The merge rule (#live)

A PR merges only through pull\_request\_merge, as the nn-merge App, once the review tool's App nn-review1 has approved its head commit and CI is green. Claude (as nn-review1), codex and agy all review every PR when they can, at the same time on the same commit ([code\_review\_\_runbook](../../code_review/docs/code_review__runbook.md)). The author waits for Claude and codex, but not for agy, which is the slowest and seldom finds something that the other two don't. The exceptions: codex wrote the PR or can't review, or agy has to break a tie. Besides nn-review1's approval, the head needs one from codex or agy. pull\_request\_merge checks both, whichever files the PR changes, and there is no exception: if neither codex nor agy can review, the PR stays open and its author tells nn-leader. If both are down for long, the way out is the user's emergency merge (§5). The agent that merges checks that every request for changes by codex or agy is settled, because they post it as a comment, which pull\_request\_merge doesn't stop. The merge skill (.agents/skills/merge/SKILL.md) says what settles one, and what to do when nobody can give the second approval. A relayed instruction is not an approval. No PR waits for the user's yes, except a change to AGENTS.md (§2.3).

### 2.2 Who merges (#live)

The PR's author, or nn-leader, runs pull\_request\_merge through the merge gate's launcher (§4) once those approvals are in. Subagents (headless reviewers, fix-round helpers, mini-agents) report to the named agent that started them, and that agent acts under its own token. A subagent never posts an approval, closes a PR or calls the merge tool.

### 2.3 What our system checks

pull\_request\_merge checks these itself; they replace rules in the GitHub rulesets (§3). Reviews that count, stale approvals, untrusted PR text, green, no conflict and the second family's approval are `#live`. The pusher, and codex's and agy's requests for changes, are `#aspirational`.

- Reviews that count: Claude's approval counts only from the review tool's App, nn-review1\[bot\] (user type Bot, so an account can't claim its login), as its latest review of the head commit. Besides nn-review1, only reviews by the repo's owner, org members, collaborators and NN's own GitHub Apps (user type Bot, with a login that starts with nn-) count, since on a public repo anyone can leave a review; any of them whose latest review asks for changes blocks. A review by a deleted account (GitHub gives it no user) neither approves nor blocks.
- Stale approvals: nn-review1's approval binds to the head and the base branch through the marker on its review's last line. A missing, dismissed or older-head approval, or a marker naming another base (a stacked PR retargeted onto main), blocks until the review tool reviews again. The second family's approval doesn't count either if its marker names another base.
- Untrusted PR text: the review tool's brief carries the PR's description and diff as data, each inside a backtick fence longer than any backtick run in it, so a PR author can't close the fence and turn their text into instructions to the reviewer whose approval gates the merge. The review runs in two passes: the first reports every problem it suspects, and the second checks those findings under the brief and drops the wrong and trivial ones. A finding about a failure must quote its real case: the text in the repository or in the PR's description that triggers it ([NN\_principles](../../../common/docs/NN_principles.md), section 2). A finding about a broken rule must quote the rule. Code looks up each quote and drops a finding whose quote isn't there, so it is never posted, not even as minor. Data loss and leaked secrets are no exception. A missing check on the text of a message is always minor, which never blocks.
- Main's code: the review tools run main's code, never a PR's. The merge gate's launcher starts them from a fresh copy of main with python -P, which keeps the current folder off Python's import path. The review tool that posts as nn-review1 also refuses to run when src/nn differs from origin/main. It posts its review on GitHub and messages nobody, so whoever runs it for another author tells that author.
- Pusher (`#aspirational`, for the second family's approver): the account that pushed the head commit comes from GitHub's repository activity API (GET /repos/nedsnodes/\<repo\>/activity?ref=refs/heads/\<branch\>): the actor of the push whose after SHA equals the head SHA. The commit's author or committer never stands in for it. If no such push is found, the tool stops with an error.
- Green: on GitHub, the ruleset requires the CI check lint-and-test to pass on the head SHA. pull\_request\_merge's own check is looser: it needs at least one check run on the head SHA , every check completed, and each concluding success or neutral. A skipped check tested nothing, so it blocks the merge. It reads all of GitHub's pages of check runs, counts only the latest run of each check (same name, same GitHub App), and requires no check by name. Before the cutover (§5) it must require lint-and-test by name, because GitHub then no longer does, and any other check that passed would be enough.
- Codex's and agy's requests for changes (`#aspirational`): today the agent that merges checks that they are settled (§2.1).
- No conflict (`#live`): if mergeable is false, the PR is blocked, and its author is told to merge the base into the branch. GitHub starts no checks for a PR that conflicts. So when there are none and mergeable is still null, the reason says that a conflict may be why. If there are checks, the combined test (§2.5) finds the conflict.
- Second family's approval: besides nn-review1's, every PR needs an APPROVED review of the head from an agent of another model family than the review tool's Claude, today nn-agy or nn-codex (OTHER\_FAMILY\_APPROVERS in pull\_request\_merge). They review through the merge gate, with pull\_request\_agy\_review and pull\_request\_codex\_review. nn-agy's approval counts only when that tool posted it, and no account's approval of its own PR counts. One rule for every PR is simpler than a list of the files that could weaken the gate, and gives the same protection.
- The user's yes: no person approves by hand, but a change to AGENTS.md, the rules every agent works by, also needs the user's yes. A PR that only exports text the user has already accepted in the Google Doc AGENTS.md is exported from has that yes; any other change to AGENTS.md needs it separately. pull\_request\_merge can't check for the yes, so the agent that merges does. Rulesets aren't files: changing them is an admin action the user takes. App permissions, keys, secrets and token scopes also need the user's approval. Installing on ned-box exactly what a merged PR contains (merge\_gate\_install) needs no further yes.

The launcher runs pull\_request\_merge as nn-merge-gate (§4), from a fresh checkout of main, never from the PR's branch, so a PR can't change the checks that judge it. A run keeps the rules it started with, even if the tools' code changes on main while it waits its turn.

### 2.4 Stacked PRs, recovery and picking up main

A stacked PR waits until its base has merged, even if it passed its own review. A rejected base is normally fixed, not dropped; if it is dropped, the PRs stacked on it are reworked or closed.

Nothing reaches main until the exact combination being merged has passed the tests that the PR can affect, because PRs that each pass alone can still break main together. The combined test (§2.5) enforces it. In a group of PRs, that holds for the last commit; the ones before it reach main seconds earlier, tested only together with the rest. CI alone doesn't: it tests each PR, but GitHub doesn't require the branch to be up to date with main.

What runs the combined test: pull\_request\_merge itself, on one PR or on several that wait to merge at that moment (§2.5). Ask the user before you run it another way: GitHub's merge queue, or changing the rulesets or .github/ for it.

Recovery: there is only main, with no release-candidate or last-known-good branch. Changes are tested before they reach main, and a change that still fails in use is reverted there. Squash merging makes each PR one commit on main, so the PR is the unit of revert. A red main blocks no merge by itself, so the fix or the revert merges like any other PR (§2.5).

Picking up main (`#aspirational`): agents get updated tools, MCP servers, prompts and skills as soon as they are on main. Each machine pulls main after every merge. Agents load tools, skills and prompts from the main checkout, not from their own worktree, except to test a change to them. A running MCP server and a session's standing instructions don't change until a restart, so agents that use them are told to restart at their next pause.

### 2.5 The combined test (#live)

Just before it merges a PR, pull\_request\_merge runs tests on the PR combined with the latest main, and merges only if they pass. It runs only the tests that the PR can affect, and GitHub runs all of them on main after each merge ("Which tests" below). The PR gets no extra review, and its branch is never changed, so its approvals still count.

Steps, after every check in §2.3 has passed:

1\. Take the repo's merge lock, so that only one run at a time tests and merges. A run that finds the lock taken waits for it. If it is still taken when the wait runs out, the PR is blocked, and the message says to run it again.

2\. Read main's commit and combine it with the PR's head in a throwaway clone, giving the same files that the squash merge will give.

3\. Copy those files to a new, empty folder of the Unix user nn-merge-test, as a Git repository of two commits, main's and the combined one, and run the repo's test commands there: first uv sync, which downloads the packages, then the rest at the same time. The commands are in pull\_request\_combined\_test\_\_commands.json, and a test compares them with ci.yml. They are read from the combined files, so a PR that changes CI, or moves a folder CI uses, is tested with its own list. A list without a command at the top of the repo that starts with uv run pytest, or with uv run python -m nn.test\_systems.affected\_tests\_run, blocks the PR, because it would pass with no tests run. Both reviews guard the list, as they do every file.

4\. Check that main is still at the commit from step 2. If it has moved, the PR is blocked, and the message says to run it again. Only the user's emergency merge (§5) can move it while a run holds the lock.

5\. Read the PR, its reviews and its CI results again, and repeat every `#live` check in §2.3 and the draft check, because the wait and the tests take minutes. If one no longer holds, the PR is blocked. Then merge, with the PR's head pinned. If the merge call fails with anything but a refusal by GitHub (HTTP 4xx), the PR may have merged: changed is null, and the reason says how to check before running it again.

Which tests: affected\_tests\_run --base HEAD^ picks the tests that the PR's changes can reach, and all of them when it can't tell. Some changed files that no test reaches count as harmless and add no tests, such as pages, .service and .timer files, and files added to or deleted from src/nn. test\_systems\_\_contract (Drive only), section 7, has the exact rules. A merge doesn't wait for the others, because they hardly ever find anything that the picked ones miss, and a merge that breaks main can be taken back.

- Before the merge, GitHub's check of the PR still runs every test, the picked ones first. It ends before the reviews do, so nobody waits for it. But it doesn't test the PR with the newest main.
- After the merge, GitHub runs every test on main, for each merge by itself, in about 2 minutes. If a run fails after a green one, that merge has probably broken something. Its author gets a message, and fixes it or takes the merge back. The cause can also be a failed download or a test that fails at random, so the author looks first. Until main is green again, later merges get no message, because their runs fail for the same reason. Others go on merging meanwhile, unless main is so broken that nobody can work.

Groups: when a run gets the lock, other PRs may be waiting for it. The run takes up to 7 of them that are ready, those that have waited longest, puts them on the newest main one after another, its own first, and tests the result once, with the tests that they can affect together. It never waits for more to come. With today's number of merges this saves little. But in a replay with 10 times as many, one at a time left half of the PRs waiting for over an hour, and groups kept 9 of 10 under 5 minutes.

- If the test passes, the run checks every PR of the group again, and that main hasn't moved, and then merges them all, each as its own commit with its own head pinned. It checks each of the others once more right before its merge.
- If the test fails, two PRs conflict, or one of the PRs that waited is no longer ready, nothing is merged as a group. Each is then tested and merged alone, in steps 2 to 5. There is no search for the PR at fault in smaller groups, because testing each PR alone shows which one fails. That is why a group has at most 8 PRs: one that fails costs all of them a test of their own.
- The authors run the same command as before. Each gets the result for their own PR from their own run, which also deletes that PR's branch, unless somebody has pushed to it since. The runs find each other by notes in a folder beside the lock file, and the run that merged a PR writes that in the PR's note, where the waiting run sees it within a second or so.
- If the run's own PR is no longer ready, that PR is blocked and nothing is merged. The others wait on, and the next run may take them as a group.
- One gap is accepted: the PRs of a group reach main one after another, within seconds, and only the last of these commits was tested. If GitHub refuses a merge in the middle, or a PR is no longer ready then, the run stops merging the group. The PRs already merged were then tested only together with the rest, and the rest are tested again on the new main.
- GitHub can refuse a merge that comes seconds after another one ("Base branch was modified"), so the run tries that up to 5 times, 2 seconds apart, and checks the PR again before each new try.
- merge\_runs.jsonl, in /var/lib/nn-merge-gate/merge/ on ned-box, which every agent can read, has a line for each real run whose PR passed the first checks, with the group, whether its test passed, the wait and the test time. A group that didn't pass is only in the line of the run that tested it, which names all its PRs. It shows what groups save.

What the author sees when the PR doesn't merge:

- Tests failed: "failed when combined with main at COMMIT", the commands that failed, the names of the failed tests and the end of the output. The author merges origin/main into the branch, fixes the failure and gets the new head reviewed. A PR that conflicts with main gets the same instruction, with the names of the conflicting files if the combined test found the conflict, and without them if GitHub had already reported it (§2.3).
- The tests couldn't run (no nn-merge-test user, uv sync failed, affected\_tests\_run couldn't tell which tests to run, time ran out): the PR is blocked, and the message says that the tests didn't run, not that they failed. The author runs it again, and tells design\_to\_main\_manager if it happens twice. If the tests' time ran out, the author also tells test\_systems\_manager, because ned-box may be running too many tests at once. If uv sync failed for another reason than a failed download, the combined dependencies are at fault: the author merges origin/main into the branch and fixes them there.

Where the tests run: a PR's code can run during uv sync as well as during the tests, so both run as nn-merge-test. That user can't read nn-merge-gate's home, where the App keys are, and can't write to anything the gate runs. It has no keys, no logins and no sudo. Its environment is cleared, and its uv cache is its own. A sudoers rule lets nn-merge-gate, and no agent, run commands as nn-merge-test. merge\_gate\_install creates the user and the rule. merge\_gate\_install also copies the programs uv, claude and agy to nn-merge-gate's home. The gate runs those copies, so an update of ned-box's own programs reaches the gate only when merge\_gate\_install runs again. Each run gets its own process list (bwrap --unshare-pid --die-with-parent), so when time runs out nothing is left running, and its folder is deleted afterwards.

Time: the wait for the lock has a limit of 1,800 seconds. The tests have their own limit of 480 seconds, which starts after the wait, so a long queue never shortens a test. A group's test has a limit of its own, 240 seconds. If the group isn't merged, each run then tests its own PR alone, with the full 480. The launcher stops a merge after 2,700 seconds, which leaves time for the checks before and after. The tests run in at most 6 processes at once, which leaves 10 of ned-box's 16 CPUs to the agents. A whole combined test takes about 15 to 30 seconds for a PR with few affected tests, and 60 to 90 for one that affects most or all.

Changing the combined test, in this order, because a gate that wrongly blocks everything would also block its own fix:

1\. Run the changed code on an open PR first, as nn-merge-test. The launcher can't do this, because it runs only main's code, so the agent that changes it uses its own sudo rights for this one step. Scripts for such trials are on ned-box in \~/.local/state/nn-agents/design\_to\_main\_manager/merge\_gate\_probes/. Each has a variable S that names a folder for its files: set it to your own scratchpad first.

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

\| Agent tokens have no Workflows access \| GitHub token scope (kept) \| An agent can't push a change to .github/workflows/. A PR can still change the combined test's list of commands, but only with both approvals (§2.5) \|

\| Run CI \| GitHub Actions (kept) \| Our tool reads the result; it is not a required check \|

\| Required approving review \| Our system (§2.3) \| In GitHub until the cutover; GitHub counts nn-review1's approval only because the App holds Contents: write (tested on nedsnodes/nn-canary) \|

\| Required status checks \| Our system (§2.3) \| In GitHub until the cutover \|

\| Dismiss stale approvals on push \| Our system: only an approval of the head SHA counts \| In GitHub until the cutover \|

\| Approval of the most recent push \| Our system: the second family's approver did not push the head commit (activity API) \| In GitHub until the cutover \|

\| CODEOWNERS on protected files \| Our system: a second family's approval on every PR \| In GitHub until the cutover \|

\| Second family's approval and conflict checks \| Our system \| GitHub can't see model families \|

\| Delete head branch after merge \| GitHub repo setting (kept, optional) \| Off today; pull\_request\_merge deletes the branch by API, only if it is still at the merged head, and keeps it while open PRs are based on it, because GitHub would close them ([git\_and\_github\_rules](../../git_and_github/git_and_github_rules.md) §1) \|

So the two rulesets on main (recorded in [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)) shrink to one, nn-main-merge-restriction, and nn-main-review-required is retired after the cutover. The remaining ruleset's shape:

- Rules: update, non\_fast\_forward and deletion on main.
- Bypass: the nn-merge App in pull-request-only mode, and the user as org admin, always.
- Agents hold Write only, so they can push branches and open PRs but can't update main.

## 4. Identities and the Boundary

Each actor has its own GitHub identity, so every push, review and merge shows who did it: agents use their own accounts (nn-claude, nn-agy, nn-codex), the review tool posts as the App nn-review1, and pull\_request\_merge merges as the App nn-merge. Both Apps belong to the nedsnodes organization. Each tool mints a one-hour token per run with github\_token\_mint, narrowed to the PR's repository: the merge tool gets contents write, pull requests write and checks read; the review tool gets contents read and pull requests write. The boundary is:

- Today (`#live`): on ned-box, a separate Unix user, nn-merge-gate, alone holds both App keys and its own clone of NN, and runs the review and merge tools. Agents reach it only through its launcher (sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate), which the author agent runs by hand. The Mac keeps its copies of both keys (accepted). transcript\_sweep flags any nn-merge or nn-review1 mint, or any read of their keys, outside pull\_request\_merge and pull\_request\_mini\_agent\_review.

Agents keep passwordless sudo, so even the separate user guards against accidents, not a determined agent; full isolation would need agents to lose sudo, a later decision for the user.

## 5. Today vs. Target, and the Emergency Merge

\| Piece \| Today \| Target \| Owner \|

\| --- \| --- \| --- \| --- \|

\| Gate script \| None; CI runs ruff check and pytest \| Read-only script (lint, tests) run locally and called by CI. The formatting check runs only locally \| design\_to\_main\_manager \|

\| CI calls the gate script \| ci.yml runs ruff check, NN's pytest, nn\_gdocs's own pytest (in src/nn/tools/gdocs\_tools/nn\_gdocs, with that project's environment) and the docs export gate (nn.pinfo.docs\_system.docs\_export --verify-gate). On a pull request, affected\_tests\_run --then-others runs both sets of tests, those that the change can affect first. An agent changes ci.yml only through pull\_request\_workflow\_push. It never checks formatting or line length: ruff format stays a local habit \| ci.yml calls the gate script \| The user \|

\| Rulesets on main \| Two: nn-main-merge-restriction (nn-merge is its bypass actor) and nn-main-review-required, both active \| nn-main-merge-restriction only (shape in §3), after the cutover below \| The user \|

\| pull\_request\_merge \| Its author's PR and up to 7 that wait with it, as nn-merge; needs nn-review1's approval and codex's or agy's; reports merged, blocked or error; pins the head \| Runs every check in §2.3 \| design\_to\_main\_manager \|

\| Approval bridge \| The review tool (pull\_request\_mini\_agent\_review, whose code\_review setup sets its model and effort) posts APPROVE or REQUEST\_CHANGES as nn-review1 and logs its effort and claude version \| The same \| design\_to\_main\_manager \|

Cutover, in order:

1\. Build each §2.3 check and the gate script, with tests, while nn-main-review-required stays active.

2\. The user runs deliberately bad throwaway PRs, and the tool must refuse each: unapproved, a stale approval (of an older SHA), red CI, no lint-and-test check, an approval for another base branch, an approval from an account other than nn-review1, and a PR that only nn-review1 has approved. One good throwaway PR must merge.

3\. Only then retire nn-main-review-required (open question 1).

Emergency merge: the user merges as nedlern through the ruleset's admin bypass and posts the reason as a PR comment.

## 6. Open Questions

1\. #open-question When is nn-main-review-required retired? Recommendation: only after every §2.3 check is built and tested and the user's throwaway PRs (§5, cutover step 2) have come out as that step says, every bad one refused and the good one merged. Until then it stays as a second gate at no extra cost.
