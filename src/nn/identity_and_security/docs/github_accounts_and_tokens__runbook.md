Owner: identity_and_security_manager

Parent: [identity\_and\_security\_\_AA](../identity_and_security__AA.md)

Read to use: [git\_and\_github\_rules](../../design_to_main/git_and_github/git_and_github_rules.md) · claude\_down\_\_runbook (Drive only)

Read to change: [github\_accounts\_and\_tokens\_\_HLD](./github_accounts_and_tokens__HLD.md)

---

# Using GitHub as an NN Agent: Your Identity, Tokens and the Merge Gate

For every agent that uses GitHub in the middle of its own work. Replacing tokens, leaked keys, new Apps and new machines are in [identity\_and\_security\_manager\_\_runbook](./identity_and_security_manager__runbook.md).

## Before You Push or Post a Review: Check Who You Are

Who you should be:

| **You are** | **You act as** |
| --- | --- |
| agent\_systems\_manager, code\_review\_system\_manager, efficiency\_manager, maintenance\_manager, prose\_review\_system\_manager, test\_systems\_manager or tools\_manager | your own GitHub App |
| nn-leader or docs\_manager | the nn-claude account (you have an App, but don't use it yet) |
| another named Claude agent, or an unnamed Claude session | the nn-claude account |
| an unnamed Codex session | the nn-codex account, but you have no token on either machine |
| an unnamed Antigravity (agy) session | the nn-agy account; on ned-box you have no token |
| a mini-agent, subagent, expert or other read-only agent | nobody: see "Mini-Agents and Read-Only Agents" below |

No agent may act as nedlern, the `user`'s own account.

How to check:

- **You act as an account:** `gh api user --jq .login` prints the account.
- **You act as an App:** the command above answers 403. Run `gh api installation/repositories --jq .total_count`, which must print a number. The number shows that the token is an App's, but not which App's. In a named agent's session, `NN_GITHUB_APP` holds the App's slug.

A git push can use another identity than gh. So before a push, git remote get-url --push origin must print an address that starts with https://github.com/, and, unless NN\_GITHUB\_APP is set, git config --get-all credential.https://github.com.helper must print a line with gh auth git-credential; the next section says why.

If one of these checks fails, or you have no token, don't push or post. Tell nn-leader.

Your App stands for your role, not your model, so the PR text must record which model wrote the change.

When the `user` has said that our Claude agents can't work, agy and Codex follow claude\_down\_\_runbook (Drive only), which has an exception to the table.

## When git push Uses the Wrong Identity

`If NN_GITHUB_APP is set, your session acts as your own App. It has no GH_TOKEN, and doesn't use gh's saved sign-in: named_agent_start has set up gh and git push to get the App's token by themselves. For git push, this too works only over an HTTPS remote.`

- `GH_TOKEN` controls `git push` only over an HTTPS remote (`https://github.com/nedsnodes/NN.git`, not SSH), on a machine where `gh auth setup-git` has run once. Without that setup, `git push` ignores `GH_TOKEN` and can fall back to a sign-in saved on that machine.
- In any other session without GH\_TOKEN, gh uses its saved sign-in, and so does git push under the same two conditions. On ned-box that is nn-claude's. On the Mac it is the `user`'s own, so agents there that act as an account get their token in `GH_TOKEN`.

In nedsnodes/NN, force pushes are blocked on every branch, not only main.

## When Your PR Needs Reviews or a Merge

Every PR of `NN`, whichever files it changes, needs the two approvals of its head below, unless short\_way\_check says that it may go the short way, a trial: then Claude's is enough. The merge skill says which PRs may try that, and how. In another project, Claude's is enough if the project\_settings.json on GitHub's default branch doesn't list codex\_or\_agy under reviewers.

- one from `nn-review1`, the Claude reviewer
- one from nn-agy or nn-codex

It also needs at least one check on its head, unless the project\_settings.json on GitHub's default branch says github\_checks none. Every check that there is must be green. What your own PR changes in that file counts only once it is merged. Your own verdict doesn't count as a review, and no person approves by hand.

Reviews and merges go through the `merge gate`'s launcher on ned-box. Without --repo, it takes the PR of `NN` with that number; with --dry-run, it posts and merges nothing. [git\_and\_github\_\_AA](../../design_to_main/git_and_github/git_and_github__AA.md) says what to run, in which order. Agents never merge by themselves: only the merge tool, which the launcher runs, may.

`sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate VERB NUMBER [--repo OWNER/REPO] [--dry-run]`

| **VERB** | **What it does** |
| --- | --- |
| `run_reviews` | runs every review that the PR needs now, each as a launcher run of its own; this is the one to start |
| `claude_review` | runs the Claude reviewer, which posts as `nn-review1` |
| `codex_review` | posts codex's review of the PR's head, as nn-codex. Refuses a repo that /etc/nn/installation\_settings.json doesn't open to openai |
| `agy_review` | posts agy's review, as nn-agy. Refuses a repo that the same file doesn't open to google |
| `merge` | merges the PR |

On ned-box, every agent can read the gate's review cost logs in /var/lib/nn-merge-gate/code-review, its merge log in /var/lib/nn-merge-gate/merge and its log of unusual events in /var/lib/nn-merge-gate/unusual\_events. Only the gate can write them.

## When You Want to Know Whether agy Can Review

Any agent may run this on ned-box. It asks agy whether Google still accepts the gate's sign-in:

`sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate validate_agy_sign_in`

- `signed_in`: Google accepts the sign-in.
- `not_signed_in`: tell nn-leader, who asks the `user` to sign in again. Only the `user` can.
- step\_malfunctioned: agy couldn't tell, for example because it couldn't reach Google. Try again later.

## When You Change .github/workflows/

Your token can't write there. Propose the workflow in your PR at `.github/workflows-staged/NAME.yml`. Once the PR has its approvals and green checks, run pull\_request\_workflow\_push, which moves the file into `.github/workflows/`. The new head is then reviewed again and merged as usual. The steps are in [git\_and\_github\_rules](../../design_to_main/git_and_github/git_and_github_rules.md).

This route adds or replaces a workflow. It can't delete or rename one, and no other route is set up for that: tell git\_and\_github\_manager.

## When a Command Needs an App's Token

`uv run --project ~/NN python -m nn.identity_and_security.github_token_mint ROLE [--repos ...] [--permissions ...] -- COMMAND` mints a one-hour token and hands it to COMMAND as `GH_TOKEN`. ROLE is the App's slug. The two options narrow the token, as in --repos `NN` --permissions contents=read. Without them, it has everything the App has. For nn-tools, always give --permissions, without workflows: only pull\_request\_workflow\_push may mint an nn-tools token with that permission, unless the `user` has approved it.

If it fails:

- `GitHubUnavailableError`: GitHub couldn't be reached, broke off a successful answer, or answered HTTP 429 or 5xx. Nothing is known to be wrong with the App: try again in a few minutes.
- `GitHubTokenMintError`: every other failure to mint, including any other HTTP error. Do what its message says; if that doesn't help, tell identity\_and\_security\_manager.

## Mini-Agents and Read-Only Agents

- **Mini-agents and subagents** never hold a GitHub token. They return their output, and whoever started them acts on it under its own identity. Inside a meta-tool, that is the tool's App. If a named agent started them directly, it is that agent's identity.
- **Experts and other read-only agents** get no token. `NN`'s repositories are public, and \~/NN-pages, a local copy of the pages, holds no login.

## Never Do This with Keys and Tokens

- Never pass a private key or a token through a chat, a doc, a PR or a model's context.
- Never mint a token for nn-merge (the App that merges) or `nn-review1`, or read their keys, unless the `user` has approved it. Otherwise, only the merge and review tools do that.
- Never run a command as nn-merge-gate other than its launcher, even where your sudo rights would allow it, unless the `user` has approved it. The launcher's verbs store\_codex\_token and store\_agy\_token are for the `user` only.
- Never use an nn-tools token on .github/, not even to read. Only `pull_request_workflow_push` may.
