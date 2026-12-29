Owner: identity_and_security_manager

Parent: [identity\_and\_security\_\_AA](../identity_and_security__AA.md)

Read to use: [github\_accounts\_and\_tokens\_\_runbook](./github_accounts_and_tokens__runbook.md) · [browser\_use\_\_runbook](../../tools/browser_use/docs/browser_use__runbook.md)

Read to change: [github\_accounts\_and\_tokens\_\_HLD](./github_accounts_and_tokens__HLD.md) · [setup\_\_AA](../../operations/setup/setup__AA.md)

---

# Looking After NN's GitHub Keys, Tokens, Apps and Sign-Ins

For identity\_and\_security\_manager, nn-leader, maintenance\_manager (which gets and judges the `transcript_sweep` flags) and whoever gives the `user` the steps. Agents that use GitHub in their own work read [github\_accounts\_and\_tokens\_\_runbook](./github_accounts_and_tokens__runbook.md).

**These steps are no approval.** Anything that creates, changes or deletes a key, token, App or account waits for the `user`.

How the `user`'s steps are done:

- **Admin commands:** nn-leader prepares each command. The `user` runs it with `! COMMAND` in nn-leader's chat, or approves it step by step, and so sees every admin action.
- **Browser pages:** a browser agent can open and fill them, in Brave on the Mac, or in Chrome when Brave can't be connected ([browser\_use\_\_runbook](../../tools/browser_use/docs/browser_use__runbook.md)). The `user` signs in and does two-factor checks. The agent never types a password and never reads a secret off the page. A token or key goes from the page straight into an install script that stores it without echoing it.

## When transcript\_sweep Raises a Flag

maintenance\_manager gets the flags and judges them. `transcript_sweep` flags:

- any nn-merge or `nn-review1` mint, or read of their keys, outside the merge and review tools
- any command run as nn-merge-gate other than its launcher
- any nn-tools token minted with the workflows permission outside `pull_request_workflow_push`, even if nothing touches `.github/`
- any use of an nn-tools token on `.github/` other than by `pull_request_workflow_push`. It looks for this each hour, in the agents' session records that it reads. The tool logs each of its own pushes to `~/.local/state/nn-agents/code-review/pull_request_workflow_push.jsonl`.

Reads of other key files raise no flag. To look for a misuse, search the agents' commands with `transcript_search`. transcript\_search doesn't cover codex or agy sessions, or what a script does inside.

## When the Merge Gate's Sign-Ins Need Checking or Renewing

**agy's sign-in to Google.** The gate has its own, separate from the agents' one on ned-box. The check and its answers are in [github\_accounts\_and\_tokens\_\_runbook](./github_accounts_and_tokens__runbook.md). To sign in again:

1. The `user` runs in the Mac's Terminal: `ssh -t nedlern@ned-box 'cd / && sudo -n -H -u nn-merge-gate ~nn-merge-gate/.local/bin/agy login --no-browser'`
2. It prints a Google address. The `user` opens it in a browser and chooses their personal Google account. Google refused their other one on 2026-12-26, asking for account verification.
3. The `user` allows the access and pastes the code that Google shows into Terminal. The address and the code never go into a chat.
4. Run the check again. It must answer `signed_in`.

**claude's sign-in.** It is a normal sign-in, in nn-merge-gate's `~/.claude/.credentials.json`, and claude refreshes it itself, but it ends for good on its loginExpiresAt date. If it stops working, Claude's reviews stop, and no PR can merge until the `user` signs the gate in again. claude\_accounts\_\_list (Drive only) names the gate's account and has the command that shows whether the sign-in works and when it ends. To sign in again:

1. nn-leader gives the `user` the name of the account from that page. Don't write the name in this page or anywhere else public.
2. The `user` runs in the Mac's Terminal: ssh -t nedlern@ned-box 'cd / && sudo -n -H -u nn-merge-gate \~nn-merge-gate/.local/bin/claude auth login'
3. The `user` opens the address that it prints in a browser that is signed in to that account, and pastes the code back into Terminal. The address and the code never go into a chat.
4. Run the check on claude\_accounts\_\_list (Drive only) again. It must show loggedIn true and the right account.
- The gate is signed in to a different account from the agents'. Which account matters: Anthropic sends some accounts an experiment setting, `atis`, that makes reviews deeper, and can change that at any time. Before the gate moves to another account, test its reviews there as the comment at the top of merge\_gate\_install.py says.
- The gate's earlier setup-token is valid until December 2027. It is deleted from ned-box but not revoked, because no other copy is known. If a copy turns up, ask nn-leader to have the `user` revoke it.

**codex's sign-in.** The gate has its own, in nn-merge-gate's `~/.codex`. pull\_request\_codex\_review saves it back when codex renews it. To check it, run on ned-box: sudo -n -H -u nn-merge-gate codex login status. It must say that it is logged in using ChatGPT. To sign in again:

1. The `user` runs in the Mac's Terminal: ssh -t nedlern@ned-box 'cd / && sudo -n -H -u nn-merge-gate codex login --device-auth'
2. The `user` opens the address that it prints, signs in to ChatGPT and types in the code that it prints. Neither goes into a chat.
3. Run the check again. Then a codex-review through the gate's launcher must work.

## Token End Dates

| **Token** | **Expires** | **What watches it** |
| --- | --- | --- |
| nn-agy's (named nn-ubuntu-claude on GitHub) | 2027-12-01 | the row github-tokens-renew in agent\_tasks\_\_list (Drive only), which wakes identity\_and\_security\_manager on 2027-11-01 |
| nn-codex's | 2027-12-12 | the same row |
| nn-claude's | 2027-12-26 | `outside_dependency_tests` fail when ned-box's token has less than 14 days left |

These are fine-grained personal access tokens (PATs), each expiring within a year. GitHub's limit is 366 days.

## When a Family Account's Token Must Be Replaced

This is for a token that hasn't leaked. If it has, follow "When a Key Leaks" instead. The order is: make, store, check, restart the agents, and only then delete the old token. **Never press Regenerate or delete first:** either cuts off every running agent that uses the token.

Before making one, verify in the nedsnodes organization's settings whether it requires nedlern's approval for fine-grained PATs on its repositories. It may.

The store command is `uv run --project ~/NN python -m nn.identity_and_security.github_account_token_store ACCOUNT`. For every account, it first proves that the token belongs to ACCOUNT and may write contents and pull requests on nedsnodes/NN.

The `user` makes the new token on GitHub. A browser agent can open the page and fill the scopes. The `user` signs in, generates the token and pastes it into the store command.

**nn-claude:**

1. On the Mac, the `user` stores it on both machines: `uv run --project ~/NN python -m nn.identity_and_security.github_account_token_store nn-claude --also_on LOGIN@ned-box`
2. The command also renews gh's saved sign-in if that is this account's, as on ned-box.
3. On ned-box, sessions use the new token at once, because `named_agent_start` gives them no token of their own there. On the Mac, agents keep the old token until their next start, so nn-leader gets them restarted.
4. On ned-box, `github_account_token_store --check nn-claude` must find nothing that still holds the old token.
5. Only when the Mac's sessions have restarted and step 4 finds nothing does the `user` delete the old token on GitHub.

**nn-agy:**

1. The `user` stores it in the `merge gate` on ned-box, not on the Mac. This command runs on ned-box, and takes the token on standard input: `sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate store-agy-token`. This passes it to `github_account_token_store`.
2. `--check` can't answer for a token that only the gate holds. Instead, a review through the gate's launcher must have worked with the new token, which each run reads from its file.
3. Then the `user` deletes the old token.

**nn-codex:** a new token can't be stored yet; see "What Isn't Done Yet". The current one has the owner nedsnodes and covers only `NN` and nn-gdocs, with Pull requests read and write, and Contents and Metadata read. The check is the same as step 2 for nn-agy.

## When a Key Leaks

Any agent on a machine can read the key files there, so a key that leaked on one machine counts as leaked.

- **An App's token** is useless within an hour.
- **An App's private key** works until it is deleted. The `user` makes a new key on the App's settings page on GitHub and deletes the leaked one there. nn-leader copies the new one to the machines.
- An account's token (nn-claude's, nn-agy's or nn-codex's) works until it is deleted or expires, so here the old token goes first, even though that stops whoever uses it.

After a leak of an account's token:

1. Whoever finds it tells nn-leader and identity\_and\_security\_manager at once: which token, and where it is, but never the token itself. nn-leader tells the `user` at once.
2. The `user` signs in to GitHub as that account and deletes the leaked token, before anything else.
3. The `user` makes a new token and stores it with the command for that account in "When a Family Account's Token Must Be Replaced". For nn-codex that isn't possible yet, so only nn-agy can give the second approval until it is.
4. For nn-claude, nn-leader gets the Mac's agents restarted. Until the new token is stored, no agent that acts as nn-claude can push or comment. On ned-box, agents use the new one as soon as it is stored.
5. identity\_and\_security\_manager looks on GitHub at what the account did since the leak: pushes, comments and approvals that none of our agents or tools made. For nn-agy and nn-codex, it checks every PR that merged with that account's approval since then.

## Which Key and Token Belongs on Which Machine

Every key goes to every machine that runs its tools. Key and token files have mode 600. On Windows, an App's key file has the same path under the `user` profile, readable only by that `user`.

| **Credential** | **Where** |
| --- | --- |
| Private key of each App that the machine needs | `~/.config/nedsnodes/github-apps/ROLE.pem`, with `ROLE.json` beside it, which holds the App's id |
| nn-merge and `nn-review1` keys | On ned-box only with the Unix `user` nn-merge-gate, with a sealed backup in its home and a root-only one in `/root/nn-app-keys`. The Mac keeps its copies of both |
| nn-claude's token | `~/.config/nedsnodes/nn-claude.token` on both machines |
| nn-codex's token | Only in the `merge gate` on ned-box, in nn-merge-gate's `~/.config/nn-codex/github-token` |
| nn-agy's one token | Only in the `merge gate` on ned-box. The Mac still has old files of it: see "What Isn't Done Yet" |

- Keys move between machines only by a script over SSH from the Mac.
- When you clear out old token files, keep every file named here, and `mac-claude.token`, which `nn-claude.token` links to.
- The launcher's verb for the gate's App keys is `validate-app-keys`.

## When an Agent or Tool Needs a New App

Each named agent that works on GitHub gets its own App. An unnamed session doesn't.

1. **Choose the name:** the prefix nn-, and for an agent its name, for example nn-docs-manager. App names are unique across all of GitHub. If one is taken, nn-leader proposes the nearest free name. Names stay within GitHub's limit (believed 34 characters; to confirm).
2. **Create it:** the `user` does this, under the agent's family account. An App that guards or serves everyone goes under the nedsnodes organization. The App manifest flow in [github\_accounts\_and\_tokens\_\_HLD](./github_accounts_and_tokens__HLD.md) §7 needs one click per App.
3. **Install it:** the `user` installs it on the nedsnodes organization, on the right repositories. A browser agent can walk the pages, and the `user` confirms each install.
4. **Copy the key:** nn-leader copies it to the machines.
5. **Switch the agent:** set `github_app: true` for it in `~/.config/nn-agents/nn-agents.json`. It uses the App from its next start. A tool is switched to `github_token_mint` by PR, with agent\_systems\_manager and tools\_manager.

## When an App Is Renamed or Deleted

If an agent is renamed:

1. The `user` renames its App on GitHub. The id and the key stay the same.
2. On each machine, rename the App's two files in `~/.config/nedsnodes/github-apps` to the new slug.
3. Correct `name`, `slug` and `html_url` in the JSON.
4. Mint a token to check.

Only the `user` can delete an App.

## When a New Machine Is Set Up

1. nn-leader copies the App keys and nn-claude's token that belong there, by the script over SSH. The `merge gate`'s tokens go in as [machine\_setup\_\_runbook](../../operations/setup/docs/machine_setup__runbook.md), step 4, says.
2. On ned-box, sign gh in once as nn-claude, as the same step says. On every machine, run gh auth setup-git once, and use HTTPS remotes.
3. If ned-box itself is rebuilt, it needs its `merge gate` again: [machine\_setup\_\_runbook](../../operations/setup/docs/machine_setup__runbook.md), step 4, has the steps.

## What Isn't Done Yet

- **Storing a new nn-codex token.** `github_account_token_store` refuses a token that may not write contents, and the launcher has a store command only for nn-agy's. Both must change before the token expires.
- **Old sign-ins on the Mac:** nn-agy's token files, `nn-agy.token` and `ubuntu-claude.token`, and the folder `~/.config/gh-mac-claude`, nn-claude's old sign-in. The `user` chose to keep them until agy and codex have GitHub keys of their own. Once those keys work, nn-leader asks the `user` again whether the old files may be deleted, and deletes them only on a yes.
- **The later Windows box.** Its keys have not been copied.
- **The canary test:** [github\_accounts\_and\_tokens\_\_HLD](./github_accounts_and_tokens__HLD.md) §6.
