Owner: git_and_github_manager

Parent: [design\_to\_main\_\_AA](../design_to_main__AA.md)

Read to use: [git\_and\_github\_rules](./git_and_github_rules.md) (rules and best practices for Git and GitHub: read-only reference checkouts, one worktree per agent, one branch per pull request, which can join several tasks, forward-only branches, syncing with main only on conflict, how worktrees stay current with main, subagents and stacked PRs, HTTPS remotes, the one way onto main; also a list of mechanisms worth porting from nedsnodes v1, NN's predecessor) · the merge skill (.agents/skills/merge/SKILL.md: when a PR may merge, the merge command, what to do after) · [code\_review\_\_runbook](../code_review/docs/code_review__runbook.md) (getting reviews)

Read to change: [merge\_\_HLD](../merge/docs/merge__HLD.md) (the design: when a PR may merge and who merges it, what pull\_request\_merge checks, the combined test of the PR together with the latest main, what GitHub's rulesets enforce, which GitHub App and Unix user does each step, who can read the Apps' keys) · git\_and\_github\_\_contract (Drive only) (what the tools promise)

# Getting your change onto main

This page is for every agent with a change to merge: what the pull request (PR) needs, how to merge it, and which docs to correct. git\_and\_github\_manager's own checks are in [git\_and\_github\_manager\_\_runbook](./docs/git_and_github_manager__runbook.md).

## 1. Get your PR approved

Work in your own worktree on your own branch and open a PR. Push fixes as new commits; never rewrite a pushed one.

Start all the reviews that the PR needs with one command, nn-merge-gate run\_reviews NUMBER. [code\_review\_\_runbook](../code_review/docs/code_review__runbook.md) gives it in full (step 2). If its output\_state is pages\_line\_needed, it started no review: put the line "Pages:" in the description (section 3), and run it again.

The PR needs two approvals of its head commit (its latest commit), so each new commit needs new reviews:

- The Claude reviewer, pull\_request\_mini\_agent\_review, which approves or requests changes as the GitHub App `nn-review1`.
- codex or agy, which post on GitHub as nn-codex and nn-agy. Neither can approve its own PR: if one of the two wrote it, the other approves. Don't wait for agy to approve too, unless codex wrote the PR or can't review.

What can come up:

- A reviewer requests changes: settle every request before the merge, even if the PR has its approvals. The merge skill, under "When a PR may merge", says what settles a request.
- You pushed a new commit, or need the tie-break: see [code\_review\_\_runbook](../code_review/docs/code_review__runbook.md), step 6.
- A review can't run: see [code\_review\_\_runbook](../code_review/docs/code_review__runbook.md), step 4.
- No agent that may give the codex or agy approval can review the PR: the PR waits, and you tell nn-leader.

## 2. Merge it

Once the PR has its approvals, every request for changes is settled and CI is green, run the one merge command, on ned-box:

sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate merge NUMBER --repo OWNER/REPO

The first nn-merge-gate is the Unix `user` on ned-box that holds the Apps' keys. The second is the program that agents run as that `user`. It runs the merge tool, pull\_request\_merge, which merges as the GitHub App nn-merge, pinned to the reviewed head.

If it refuses, its output says why, and the merge skill says what to do.

Don't hold a finished PR for the `user`: none waits for the `user`.

## 3. Say which pages your change makes wrong

Every PR's description needs one line that names the pages that its change makes wrong or incomplete: "Pages: TITLE, TITLE", or "Pages: none, because REASON". The git-and-github skill, step 3, says how to find them, and the merge skill, under "Merge", when to correct them.

- Without the line, task\_to\_pull\_request refuses to open the PR, unless you give it --draft. run\_reviews starts no review of a PR that nobody has reviewed yet, and ends with output\_state pages\_line\_needed. Put the line in the PR's description, and run run\_reviews again.
- If your change alters how `NN` uses Git or GitHub, check the Git & GitHub docs, which [git\_and\_github\_rules](./git_and_github_rules.md) lists, above all. The reviewers block a PR that makes a passage in one of them wrong, even if only in some cases, and doesn't name that doc.
- If your change makes the merge skill or the git-and-github skill wrong or incomplete, name the skill in the line too, but correct it in the same PR, before the reviews, because agents read the skills from Git. Change its master, the Google Doc merge\_skill\_\_instructions (Drive only) or git\_and\_github\_skill\_\_instructions (Drive only), not SKILL.md, and export it.

## 4. If your change touches the agents' hooks

- agent\_tool\_call\_check (the hook that checks agents' tool calls): tell git\_and\_github\_manager, who replays recorded calls through the changed script. Merge only after they say that the replay is fine.
- .codex/hooks.json: tell nn-leader before the PR merges, as that file's description says.

## 5. If you need a GitHub admin change

Rulesets, Apps, App permissions, keys, secrets and token scopes are changed outside PRs, and only the `user` changes them. Ask through nn-leader.

The agent that asked for the change, or that the `user` told about it, corrects the pages that it makes wrong along with it, above all the Git & GitHub docs that [git\_and\_github\_rules](./git_and_github_rules.md) lists.

## 6. Who owns what

- git\_and\_github\_manager: branches, worktrees, commits and opening PRs; this page, [git\_and\_github\_rules](./git_and_github_rules.md) and git\_and\_github\_\_contract (Drive only).
- design\_to\_main\_manager: the `merge gate`, the merge tool, [merge\_\_HLD](../merge/docs/merge__HLD.md) and the merge skill.
- Code Review ([code\_review\_\_AA](../code_review/code_review__AA.md)): whether a change is good.
- Security ([github\_accounts\_and\_tokens\_\_HLD](../../identity_and_security/docs/github_accounts_and_tokens__HLD.md)): who holds which GitHub account, App and key.

## Child Pages

Open only the page that your job needs.

- [git\_and\_github\_rules](./git_and_github_rules.md): the day-to-day rules for branches, worktrees, pull requests and merges
- [git\_and\_github\_manager\_\_runbook](./docs/git_and_github_manager__runbook.md): for git\_and\_github\_manager: the checks to run when a hook changes
