Parent: [design\_to\_main\_\_AA](../design_to_main__AA.md) · Owner: git\_and\_github\_manager · Status: `#raw` · `#edit` · Exports To: src/nn/design\_to\_main/git\_and\_github/git\_and\_github\_\_AA.md · `#last_edit`: 2026-12-26T20:44Z · #last\_fast\_review: 2026-12-26T20:44Z · `#last_full_review`: 2026-12-26T04:36Z

Children: [merge\_\_HLD](../merge/docs/merge__HLD.md) · [git\_and\_github\_rules](./git_and_github_rules.md) (best practices for Git and GitHub) · git\_and\_github\_\_contract (Drive only) (what its tools promise) · git\_and\_github\_\_test\_plan (Drive only) (how the testers test them) · git\_and\_github\_risky\_cases\_\_list (Drive only) (the cases most likely to go wrong; testers read it only after working out their own) · the merge skill (.agents/skills/merge/SKILL.md, the git\_and\_github subsystem's runbook)

Related: [github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) · [code\_review\_\_AA](../code_review/code_review__AA.md)

## 1. What the git\_and\_github Subsystem Is

The Git & GitHub subsystem is how a change gets from an agent's branch onto main. It covers the Git habits every agent follows, the merge gate at GitHub, and the merge tool. Two other subsystems own what it relies on. Code Review decides whether a change is good. Security decides who holds which GitHub account, App and key ([github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)).

Owners: git\_and\_github\_manager owns branches, worktrees, commits and opening pull requests, and this page, [git\_and\_github\_rules](./git_and_github_rules.md) and git\_and\_github\_\_contract (Drive only). design\_to\_main\_manager owns the merge gate, the merge tool, [merge\_\_HLD](../merge/docs/merge__HLD.md) and the merge skill.

## 2. The Merge Gate Today

- An agent works in its own worktree on its own branch, opens a PR, and pushes fixes as new commits, never rewriting a pushed one.
- The review tool, pull\_request\_mini\_agent\_review, approves or requests changes as the GitHub App nn-review1. Every PR needs its approval of the head commit (the PR's latest commit), so the author runs the tool, and runs it again after each new commit.
- A PR that changes a protected file (such as the merge gate's own files or AGENTS.md; the full list is GATE\_FILE\_PREFIXES in pull\_request\_merge) also needs one approval of the head from the agent agy or codex, which post on GitHub as nn-agy and nn-codex, and waits until it has it. An agent can't approve its own PR: if one of the two wrote it, the other approves. Any other PR needs this second approval too, unless neither agy nor codex can give a review (a request for changes is a review). The author starts all three reviews (nn-review1's, codex's and agy's) at the same time, and settles every request for changes before the merge, even if the PR has its approvals: the same reviewer approves a later commit, or the tie-break or nn-leader decides for the author. [code\_review\_\_runbook](../code_review/docs/code_review__runbook.md) gives the commands (step 2), and says what to do if a review can't run (step 4), which reviews to run again after a new commit, and how the tie-break works (step 6).
- Once the PR has its approvals, every request for changes is settled and CI is green, the author runs the merge command in section 5. It runs pull\_request\_merge, which merges as the GitHub App nn-merge, pinned to the reviewed head. If it refuses, its output says why, and the merge skill says what to do.
- No PR waits for the user, PRs that change a protected file included, except a change to AGENTS.md ([merge\_\_HLD](../merge/docs/merge__HLD.md) §2.3). Rulesets, App permissions, keys, secrets and token scopes are changed outside PRs, and only the user changes them: an agent asks through nn-leader.

## 3. Rules for Git and GitHub ([git\_and\_github\_rules](./git_and_github_rules.md))

The day-to-day rules: read-only reference checkouts, one worktree and branch per task, forward-only branches, syncing with main only on conflict, how worktrees stay current with main, subagent and stacked-PR handling, HTTPS remotes, and the one way onto main. It also lists the mechanisms worth porting from nedsnodes v1, NN's predecessor.

## 4. How Merging Works ([merge\_\_HLD](../merge/docs/merge__HLD.md))

The design: when a PR may merge and who merges it; what pull\_request\_merge checks; the combined test, which tests the PR together with the latest main; what GitHub's rulesets enforce; which GitHub App and Unix user does each step; and who can read the Apps' keys.

## 5. Merging a PR (the merge skill)

The step list is the merge skill, .agents/skills/merge/SKILL.md: when a PR may merge, the one command (on ned-box, sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate merge NUMBER --repo OWNER/REPO), and what to do after. In that command, the first nn-merge-gate is the Unix user on ned-box that holds the Apps' keys, and the second is the program that agents run as that user. nn-merge is the GitHub App that does the merge. The skill's master is the Google Doc merge\_skill\_\_instructions (Drive only), exported to Git through a reviewed PR: edit the doc, not SKILL.md. Since it is the runbook, the git\_and\_github subsystem has no separate `__runbook` page.

## 6. Keeping These Docs Current

Keep the GitHub rules, overview, best practices, design and runbook up to date as the setup changes. Those are [git\_and\_github\_rules](./git_and_github_rules.md) (rules and best practices), this page (overview), [merge\_\_HLD](../merge/docs/merge__HLD.md) (design) and the merge skill (runbook). git\_and\_github\_\_contract (Drive only) and [github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) are kept up to date in the same way. Two rules do it:

- Before a PR that changes how NN uses Git or GitHub merges, its author corrects each of these docs that the change makes wrong, and names them in the PR's description. Editing the live Google Doc is enough: its export to Git can follow later. The merge skill is the exception: agents read it from Git, so a change to it reaches them only through a PR. The review tool blocks a PR that changes how NN uses Git or GitHub unless its description names an update of [git\_and\_github\_rules](./git_and_github_rules.md), [merge\_\_HLD](../merge/docs/merge__HLD.md) or [github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md), or the PR itself updates the merge skill.
- A GitHub admin change outside a PR (rulesets, Apps, keys) is made by the user, and comes with an update of these docs. The agent that asked for the change, or that the user told about it, updates them.

## 7. What's Next (#aspirational)

- The three-family review panel ([code\_review\_\_AA](../code_review/code_review__AA.md), section Deferred). Once it posts as nn-review1, PRs no longer need the separate second approval. #open-question Does that hold for protected files too?
