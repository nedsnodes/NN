Owner: identity_and_security_manager

Parent: [identity\_and\_security\_\_AA](../identity_and_security__AA.md)

Read to use: [github\_accounts\_and\_tokens\_\_runbook](./github_accounts_and_tokens__runbook.md) · [browser\_use\_\_runbook](../../tools/browser_use/docs/browser_use__runbook.md)

Read to change: [github\_accounts\_and\_tokens\_\_HLD](./github_accounts_and_tokens__HLD.md) · [setup\_\_AA](../../operations/setup/setup__AA.md)

---

# Looking After NN's GitHub Keys, Tokens, Apps and Sign-Ins

For identity\_and\_security\_manager, nn-leader, maintenance\_manager (which gets and judges the `transcript_sweep` flags) and whoever gives the `user` the steps. Agents that use GitHub in their own work read [github\_accounts\_and\_tokens\_\_runbook](./github_accounts_and_tokens__runbook.md).

**These steps are no approval.** Anything that creates, changes or deletes a key, token, App or account waits for the `user`. The exception is an App's one-hour token: agents and tools mint those in their normal work.

How the `user`'s steps are done:

- **Admin commands:** nn-leader prepares each command. The `user` runs it with `! COMMAND` in nn-leader's chat, or approves it step by step, and so sees every admin action.
- **Browser pages:** a browser agent can open and fill them, in Brave on the Mac, or in Chrome when Brave can't be connected ([browser\_use\_\_runbook](../../tools/browser_use/docs/browser_use__runbook.md)). The `user` signs in and does two-factor checks. The agent never types a password and never reads a secret off the page. A token or key goes from the page straight into an install script that stores it without echoing it.

## When transcript\_sweep Raises a Flag

maintenance\_manager gets the flags and judges them as [maintenance\_manager\_\_runbook](../../operations/maintenance/docs/maintenance_manager__runbook.md), section 1, says: from the transcript, and by whether the `user` had approved the action. If a key or token got out, follow "When a Key Leaks". An agent that runs one of this page's sign-in commands, or the check of claude's or codex's sign-in, runs it directly as nn-merge-gate, so that raises a flag too. It isn't a misuse if the `user` had approved it, and both the commands and these two checks need that approval. agy's check goes through the launcher and raises no flag. transcript\_sweep flags these uses of the GitHub keys:

- any nn-merge or `nn-review1` mint, or read of their keys, outside the merge and review tools
- any command run as nn-merge-gate other than its launcher
- any nn-tools token minted with the workflows permission outside `pull_request_workflow_push`, even if nothing touches `.github/`
- any git push or gh api call on .github/ with an nn-tools token other than by `pull_request_workflow_push`. It looks for this each hour, in the agents' session records that it reads. The tool logs each of its own pushes to `~/.local/state/nn-agents/code-review/pull_request_workflow_push.jsonl`.

Reads of other key files raise no flag. To look for a misuse, search the agents' commands with `transcript_search`. transcript\_search doesn't cover codex or agy sessions, or what a script does inside.

## When the Merge Gate's Sign-Ins Need Checking or Renewing

**Who runs the checks: any agent may run agy's, because it goes through the launcher. The checks of claude's and codex's sign-ins run directly as nn-merge-gate, so the** `user` **runs them, or an agent once the** `user` **has approved it.**

**agy's sign-in to Google.** The gate has its own, separate from the agents' one on ned-box. The check and its answers are in [github\_accounts\_and\_tokens\_\_runbook](./github_accounts_and_tokens__runbook.md). To sign in again:

1. The `user` runs in the Mac's Terminal: `ssh -t nedlern@ned-box 'cd / && sudo -n -H -u nn-merge-gate ~nn-merge-gate/.local/bin/agy login --no-browser'`
2. It prints a Google address. The `user` opens it in a browser and chooses their personal Google account. Google refused their other one on 2026-12-26, asking for account verification.
3. The `user` allows the access and pastes the code that Google shows into Terminal. The address and the code never go into a chat.
4. Run the check again. It must answer `signed_in`.

**claude's sign-in.** It is a normal sign-in, in nn-merge-gate's `~/.claude/.credentials.json`, and claude refreshes it itself, but it ends for good on its loginExpiresAt date. If it stops working, Claude's reviews stop, so no new commit can get the approval that it needs to merge, until the `user` signs the gate in again. claude\_accounts\_\_list (Drive only) names the gate's account and has the command that shows whether the sign-in works and when it ends. To sign in again:

1. nn-leader gives the `user` the name of the account from that page. Don't write the name in this page or anywhere else public.
2. The `user` runs in the Mac's Terminal: ssh -t nedlern@ned-box 'cd / && sudo -n -H -u nn-merge-gate \~nn-merge-gate/.local/bin/claude auth login'
3. The `user` opens the address that it prints in a browser that is signed in to that account, and pastes the code back into Terminal. The address and the code never go into a chat.
4. Run the check on claude\_accounts\_\_list (Drive only) again. It must show loggedIn true and the right account.
- The gate is signed in to a different account from the agents'. Which account matters: Anthropic sends some accounts an experiment setting, `atis`, that makes reviews deeper, and can change that at any time. Before the gate moves to another account, test its reviews there as the comment at the top of merge\_gate\_install.py says.
- The gate's earlier setup-token is valid until December 2027. It is deleted from ned-box but not revoked, because no other copy is known. If a copy turns up, ask nn-leader to have the `user` revoke it.

**codex's sign-in.** The gate has its own, in nn-merge-gate's `~/.codex`. pull\_request\_second\_family\_review saves it back when codex renews it. The check, on ned-box, which the `user` runs or approves first: sudo -n -H -u nn-merge-gate codex login status. It must say that it is logged in using ChatGPT. To sign in again:

1. The `user` runs in the Mac's Terminal: ssh -t nedlern@ned-box 'cd / && sudo -n -H -u nn-merge-gate codex login --device-auth'
2. The `user` opens the address that it prints, signs in to ChatGPT and types in the code that it prints. Neither goes into a chat.
3. Run the check again. Then the launcher's codex\_review verb must post a review on a PR that needs one.

## Token End Dates

| **Token** | **Expires** | **What watches it** |
| --- | --- | --- |
| nn-agy's (named nn-ubuntu-claude on GitHub) | 2027-12-01 | the row github-tokens-renew in agent\_tasks\_\_list (Drive only), which wakes identity\_and\_security\_manager on 2027-11-01 |
| nn-codex's | 2027-12-12 | the same row |
| nn-claude's | 2027-12-26 | the same row. Also, outside\_dependency\_tests fail when ned-box's token has less than 14 days left |

These are fine-grained personal access tokens (PATs), each expiring within a year. GitHub's limit is 366 days.

## When a Family Account's Token Must Be Replaced

This is for a token that hasn't leaked. If it has, follow "When a Key Leaks" instead. The order is: make, store, check, restart the agents, and only then delete the old token. **Never press Regenerate or delete first:** either cuts off every running agent that uses the token.

Before making one, verify in the nedsnodes organization's settings whether it requires nedlern's approval for fine-grained PATs on its repositories. It may. If it does, the `user` approves the new token there, as nedlern, before storing it.

The store command is `uv run --project ~/NN python -m nn.identity_and_security.github_account_token_store ACCOUNT`. For every account, it first proves that the token belongs to ACCOUNT and may write contents and pull requests on nedsnodes/NN.

The `user` makes the new token on GitHub. A browser agent can open the page and fill the scopes. The `user` signs in, generates the token and pastes it into the store command. The token's owner is nedsnodes. nn-claude's and nn-agy's get the permissions of the agents' role in [github\_accounts\_and\_tokens\_\_HLD](./github_accounts_and_tokens__HLD.md) §4, and never Workflows. They cover the same repositories as the old token, which its page on GitHub shows.

**nn-claude:**

1. On the Mac, the `user` stores it on both machines: `uv run --project ~/NN python -m nn.identity_and_security.github_account_token_store nn-claude --also_on nedlern@ned-box`
2. The command also renews gh's saved sign-in if that is this account's, as on ned-box.
3. On ned-box, sessions use the new token at once, because `named_agent_start` gives them no token of their own there. On the Mac, agents keep the old token until their next start, so nn-leader gets them restarted.
4. On ned-box, uv run --project \~/NN python -m nn.identity\_and\_security.github\_account\_token\_store --check nn-claude must answer unused. If it answers still\_used, restart what it names and run it again. If it answers error, do what its reasons say. Until it answers unused, the old token stays.
5. Only when the Mac's sessions have restarted and step 4 finds nothing does the `user` delete the old token on GitHub.

**nn-agy:**

1. The `user` stores it in the `merge gate` on ned-box, not on the Mac. The `user` runs in the Mac's Terminal: ssh -t nedlern@ned-box 'cd / && sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate store\_agy\_token'. It asks for the token without showing it, and stores it with github\_account\_token\_store.
2. `--check` can't answer for a token that only the gate holds. Instead, a run of the launcher's agy\_review verb that started after the new token was stored must have posted a review on a PR as nn-agy. A run that started earlier proves nothing, even if it posts later, because each run reads the token from its file once, at its start.
3. Then the `user` deletes the old token.

**nn-codex:** a new token can't be stored yet; see "What Isn't Done Yet". The current one has the owner nedsnodes and covers only `NN` and nn-gdocs, with Pull requests read and write, and Contents and Metadata read. The check is the same as step 2 for nn-agy, with codex\_review and nn-codex.

## When a Key Leaks

Whoever finds a leak tells nn-leader and identity\_and\_security\_manager at once: which key or token, and where it is, but never the key or token itself. nn-leader tells the `user` at once.

Any agent on a machine can read the key files there, except the `merge gate`'s on ned-box. So a key that leaked on one machine counts as leaked on all.

- An App's token stops working an hour after it was minted. Nothing has to be replaced.
- **An App's private key** works until it is deleted. The `user` makes a new key on the App's settings page on GitHub and deletes the leaked one there. nn-leader copies the new one to the machines.
- An account's token (nn-claude's, nn-agy's or nn-codex's) works until it is deleted or expires, so here the old token goes first, even though that stops whoever uses it.

After a leak of an account's token:

1. The `user` signs in to GitHub as that account and deletes the leaked token before making a new one. If the `user` can't sign in to that account, they revoke the token's access as nedlern, in the nedsnodes organization's settings, under the active fine-grained tokens.
2. The `user` makes a new token and stores it with the command for that account in "When a Family Account's Token Must Be Replaced". For nn-codex that isn't possible yet. Until it is, codex\_review doesn't work, and neither does run\_reviews, which reads the pull request with nn-codex's token. So nn-leader tells the agents to run the launcher's verbs claude\_review and agy\_review themselves, and only nn-agy can give the second approval. Once the new token is stored, run\_reviews NUMBER --dry-run must work again. Then make the check that the section gives for that account.
3. For nn-claude, nn-leader gets the Mac's agents restarted. Until the new token is stored, no agent that acts as nn-claude can push or comment. On ned-box, agents use the new one as soon as it is stored.
4. identity\_and\_security\_manager looks on GitHub at what the account did since the leak, or since the token was made if nobody knows when it leaked: pushes, PR changes, comments, issues and approvals that none of our agents or tools made. It tells nn-leader what it finds, and nn-leader tells the `user`. For nn-agy and nn-codex, it checks every PR that merged with that account's approval since then.

## Which Key and Token Belongs on Which Machine

Every key goes to every machine that runs its tools. Key and token files have mode 600. On Windows, an App's key file has the same path under the `user` profile, readable only by that `user`.

| **Credential** | **Where** |
| --- | --- |
| Private key of each App that the machine needs | `~/.config/nedsnodes/github-apps/ROLE.pem`, with ROLE.json beside it, which holds the App's id. ROLE is the App's slug, such as nn-tools-manager |
| nn-merge and `nn-review1` keys | On ned-box, only the Unix `user` nn-merge-gate has the keys in use. A sealed backup is in its home, and a root-only one in /root/nn-app-keys. The Mac keeps its copies of both |
| nn-claude's token | `~/.config/nedsnodes/nn-claude.token` on both machines |
| nn-codex's token | Only in the `merge gate` on ned-box, in nn-merge-gate's `~/.config/nn-codex/github-token` |
| nn-agy's one token | Only in the `merge gate` on ned-box. The Mac still has old files of it: see "What Isn't Done Yet" |

- Keys move between machines only by a script over SSH from the Mac.
- When you clear out old token files, keep every file named here, and `mac-claude.token`, which `nn-claude.token` links to.
- The launcher's verb for the gate's App keys is `validate_app_keys`.

## When an Agent or Tool Needs a New App

Each named agent that works on GitHub gets its own App. An unnamed session doesn't.

1. **Choose the name:** the prefix nn-, and for an agent its name, for example nn-docs-manager. GitHub allows at most 34 characters, and no two Apps on GitHub can have the same name. If the name is too long or taken, nn-leader proposes the nearest one that works. For a tool, use that. An agent's App can't have another name yet, because named\_agent\_start works the name out from the agent's. So for an agent, before the App is created, ask agent\_systems\_manager to change named\_agent\_start so that the agent's entry in nn-agents.json can give the proposed name. Too long are identity\_and\_security\_test\_manager (37 with the prefix) and prose\_review\_system\_test\_manager (35).
2. **Create it:** the `user` does this, under the agent's family account. An App that guards or serves everyone goes under the nedsnodes organization. The App manifest flow in [github\_accounts\_and\_tokens\_\_HLD](./github_accounts_and_tokens__HLD.md) §7 needs one click per App.
3. **Install it:** the `user` installs it on the nedsnodes organization, only on the repositories that it works on, with the permissions of its role in [github\_accounts\_and\_tokens\_\_HLD](./github_accounts_and_tokens__HLD.md) §4. A browser agent can walk the pages, and the `user` confirms each install.
4. **Copy the key:** nn-leader copies it to the machines that run the agent or tool. On each, check it with this command, which must print the number of repositories chosen in step 3: uv run --project \~/NN python -m nn.identity\_and\_security.github\_token\_mint ROLE -- gh api installation/repositories --jq .total\_count
5. Switch the agent: on the machine where it runs, put "github\_app": true in its entry in \~/.config/nn-agents/nn-agents.json, and also the App's name if step 1 gave it another one. It uses the App from its next start. A tool is switched to `github_token_mint` by PR, with agent\_systems\_manager and tools\_manager.

## When an App Is Renamed or Deleted

If an agent is renamed:

1. The `user` renames its App on GitHub. The id and the key stay the same.
2. On each machine, rename the App's two files in `~/.config/nedsnodes/github-apps` to the new slug.
3. Correct `name`, `slug` and `html_url` in the JSON.
4. On each machine, run the check in step 4 of "When an Agent or Tool Needs a New App".

Only the `user` can delete an App. First set its agent's github\_app to false and restart the agent, or move the tool to another App by PR. After the deletion, remove the App's two files on each machine.

## When a New Machine Is Set Up

1. nn-leader copies the App keys and nn-claude's token that belong there, by the script over SSH. Leave the `merge gate`'s tokens out: they belong only in the gate (step 3).
2. On ned-box, sign gh in once as nn-claude, as [machine\_setup\_\_runbook](../../operations/setup/docs/machine_setup__runbook.md), step 4, says. On every machine, run gh auth setup-git once, and use HTTPS remotes.
3. If ned-box itself is rebuilt, it needs its `merge gate` again: [machine\_setup\_\_runbook](../../operations/setup/docs/machine_setup__runbook.md), step 4, has the steps.

## What Isn't Done Yet

- **Storing a new nn-codex token.** `github_account_token_store` refuses a token that may not write contents, and the launcher has a store command only for nn-agy's. Both must change before the token expires.
- **Old sign-ins on the Mac:** nn-agy's token files, `nn-agy.token` and `ubuntu-claude.token`, and the folder `~/.config/gh-mac-claude`, nn-claude's old sign-in. The `user` chose to keep them until agy and codex have GitHub keys of their own. Once those keys work, nn-leader asks the `user` again whether the old files may be deleted, and deletes them only on a yes.
- **The later Windows box.** Its keys have not been copied.
- **The canary test:** [github\_accounts\_and\_tokens\_\_HLD](./github_accounts_and_tokens__HLD.md) §6.
