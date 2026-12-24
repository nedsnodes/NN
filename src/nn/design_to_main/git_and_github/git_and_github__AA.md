Index: [NN\_home](../../../../docs/README.md) · Owner: merge-manager (planned; code-review-manager holds it until then) · Status: #live · #edit (this doc exports to docs/git-and-github\_\_overview.md) · #last-edit: 2026-12-21

Children: [merge\_\_hld](../merge/docs/merge__HLD.md) · [git\_and\_github\_rules](../../../../docs/git-and-github-rules.md) (this system's best practices) · the merge skill (.agents/skills/merge/SKILL.md, this system's runbook)

Related: [github\_accounts\_and\_tokens\_\_hld](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) · [code\_review\_\_hld](../code_review/code_review__AA.md) · [code\_review\_and\_release\_\_hld](../../../../docs/code-review-and-release__hld.md)

## 1. What This System Is

The Git & GitHub system is how a change gets from an agent's branch onto main. It covers the Git habits every agent follows, the merge gate at GitHub, and the merge tool. Two neighbors own the rest. Code Review decides whether a change is good. Security decides who holds which GitHub account, App and key ([github\_accounts\_and\_tokens\_\_hld](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)).

Owner: a gap. merge-manager is planned to own Git, GitHub and the merge system; until it exists, code-review-manager holds this system and its docs.

## 2. The Merge Gate Today

- An agent works in its own worktree on its own branch, opens a PR, and pushes fixes as new commits, never rewriting a pushed one.
- The review tool approves or requests changes as the GitHub App nn-review1. Its approval of the head commit is the only approval that counts.
- A PR that changes a gate file also needs an approval of the head from an agent of another model family: nn-agy or nn-codex. Any other PR needs one only while an agent of another family than the author's is running, meaning it answers the author's review request within 30 minutes (git\_and\_github\_rules).
- Once CI is green, the author merges with pull\_request\_merge, which merges as the GitHub App nn-merge, pinned to the reviewed head.
- No PR waits for the user, gate-file PRs included. Rulesets, App permissions, keys, secrets and token scopes are changed outside PRs, so they stay the user's hard stops.

## 3. Rules for Git and GitHub ([git\_and\_github\_rules](../../../../docs/git-and-github-rules.md))

The day-to-day rules: read-only reference checkouts, one worktree and branch per task, forward-only branches, syncing with main only on conflict, subagent and stacked-PR handling, HTTPS remotes, and the one way onto main. It also lists the v1 mechanisms worth porting. It becomes NN Git & GitHub\_\_best-practices in the doc-tree migration; its rules stay binding.

## 4. How Merging Works ([merge\_\_hld](../merge/docs/merge__HLD.md))

The design: a PR's states, computed from facts GitHub already holds; what pull\_request\_merge checks; what GitHub's rulesets still enforce; the identities and the key boundary; and the planned merge job, which will run every 5 minutes on ned-box as its own Unix user.

## 5. Merging a PR (the merge skill)

The step list is the merge skill, .agents/skills/merge/SKILL.md: when a PR may merge, the one command (uv run python -m nn.pull\_requests.pull\_request\_merge OWNER/REPO NUMBER --app nn-merge), and what to do after. Its master is a Google Doc under agent\_instructions\_\_aa, exported to Git through a reviewed PR. Since it is the runbook, this system has no separate \_\_runbook page.

## 6. Keeping These Docs Current

The user, 2026-12-10: keep the GitHub rules, overview, best practices, design and runbook up to date as the setup changes. Two rules do it:

- A PR that changes how NN uses Git or GitHub updates these docs in the same round. The review tool's prompt asks it of every PR as a blocking question (being added to the prompt now).
- A GitHub admin change outside a PR (rulesets, Apps, keys) updates these docs in the same round, made by whoever makes or relays it.

## 7. What's Next (#aspirational)

- The review-and-merge Unix user on ned-box (agent-ops-manager is building it): the only holder on ned-box of the nn-review1 and nn-merge keys (the Mac keeps its copies, accepted by the user), reached through one narrow launcher.
- The scheduled merge job, which takes over from authors running pull\_request\_merge by hand.
- The three-family review panel (code\_review\_and\_release\_\_hld). Once it posts as nn-review1, the separate other-family agent approval stops.
