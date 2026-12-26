Parent: [design\_to\_main\_\_AA](../design_to_main__AA.md) · Owner: git\_and\_github\_manager · Status: #raw · #edit · Exports To: src/nn/design\_to\_main/git\_and\_github/git\_and\_github\_\_AA.md · #last\_edit: 2026-12-25T07:01Z · #last\_fast\_review: 2026-12-25T06:45Z

Children: [merge\_\_HLD](../merge/docs/merge__HLD.md) · [git\_and\_github\_rules](./git_and_github_rules.md) (best practices for Git and GitHub) · git\_and\_github\_\_contract (Drive only) (what its tools promise) · the merge skill (.agents/skills/merge/SKILL.md, the git\_and\_github subsystem's runbook)

Related: [github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) · [code\_review\_\_AA](../code_review/code_review__AA.md)

## 1. What the git\_and\_github Subsystem Is

The Git & GitHub subsystem is how a change gets from an agent's branch onto main. It covers the Git habits every agent follows, the merge gate at GitHub, and the merge tool. Two other subsystems own what it relies on. Code Review decides whether a change is good. Security decides who holds which GitHub account, App and key ([github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)).

Owners: git\_and\_github\_manager owns branches, worktrees, commits and opening pull requests; design\_to\_main\_manager owns the merge gate, the merge tool and merge\_\_HLD.

## 2. The Merge Gate Today

- An agent works in its own worktree on its own branch, opens a PR, and pushes fixes as new commits, never rewriting a pushed one.
- The review tool, pull\_request\_mini\_agent\_review, approves or requests changes as the GitHub App nn-review1. The merge skill gives the command that runs it. Every PR needs its approval of the head commit.
- A PR that changes a protected file (one of the merge gate's own files or AGENTS.md; git\_and\_github\_rules lists them) also needs an approval of the head from an agent of another model family: nn-agy or nn-codex. Any other PR needs one only while an agent of another family than the author's is running, meaning it answers the author's review request within 30 minutes (git\_and\_github\_rules).
- Once CI is green, the author runs the merge command in section 5. It runs pull\_request\_merge, which merges as the GitHub App nn-merge, pinned to the reviewed head. If it refuses, its output says why, and the merge skill says what to do.
- No PR waits for the user, PRs that change a protected file included, except a change to AGENTS.md (merge\_\_HLD §2.3). Rulesets, App permissions, keys, secrets and token scopes are changed outside PRs, and changing them needs the user's approval.

## 3. Rules for Git and GitHub ([git\_and\_github\_rules](./git_and_github_rules.md))

The day-to-day rules: read-only reference checkouts, one worktree and branch per task, forward-only branches, syncing with main only on conflict, subagent and stacked-PR handling, HTTPS remotes, and the one way onto main. It also lists the mechanisms worth porting from nedsnodes v1, NN's predecessor.

## 4. How Merging Works ([merge\_\_HLD](../merge/docs/merge__HLD.md))

The design: a PR's states, computed from facts GitHub already holds; what pull\_request\_merge checks; what GitHub's rulesets still enforce; the identities and the key boundary; and the planned merge job, which will run every 5 minutes on ned-box as its own Unix user.

## 5. Merging a PR (the merge skill)

The step list is the merge skill, .agents/skills/merge/SKILL.md: when a PR may merge, the one command (on ned-box, sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate merge NUMBER --repo OWNER/REPO), and what to do after. Its master is a Google Doc under agent\_instructions\_\_AA, exported to Git through a reviewed PR. Since it is the runbook, the git\_and\_github subsystem has no separate \_\_runbook page.

## 6. Keeping These Docs Current

The user, 2026-12-10: keep the GitHub rules, overview, best practices, design and runbook up to date as the setup changes. Two rules do it:

- A PR that changes how NN uses Git or GitHub updates these docs before it merges, and names the updated doc in its description. The review tool blocks it otherwise.
- A GitHub admin change outside a PR (rulesets, Apps, keys) comes with an update of these docs. Whoever makes the change updates them, or the agent whom the user tells about it.

## 7. What's Next (#aspirational)

- The scheduled merge job, which takes over from authors running pull\_request\_merge by hand.
- The three-family review panel ([code\_review\_\_AA](../code_review/code_review__AA.md), section Deferred). Once it posts as nn-review1, the separate other-family agent approval stops.
