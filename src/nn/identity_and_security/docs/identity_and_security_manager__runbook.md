Owner: identity_and_security_manager

Parent: [identity\_and\_security\_\_AA](../identity_and_security__AA.md)

Read to use: [github\_accounts\_and\_tokens\_\_runbook](./github_accounts_and_tokens__runbook.md) · [browser\_use\_\_runbook](../../tools/browser_use/docs/browser_use__runbook.md)

Read to change: [github\_accounts\_and\_tokens\_\_HLD](./github_accounts_and_tokens__HLD.md) · [setup\_\_AA](../../operations/setup/setup__AA.md)

---

# Looking After NN's GitHub Keys, Tokens, Apps and Sign-Ins

For identity\_and\_security\_manager, nn-leader, maintenance\_manager (which gets and judges the `transcript_sweep` flags) and whoever gives the `user` the steps. Agents that use GitHub in their own work read [github\_accounts\_and\_tokens\_\_runbook](./github_accounts_and_tokens__runbook.md).

**These steps are no approval.** Anything that creates, changes or deletes a key, token, App or account waits for the `user`. The exception is the one-hour token of any App but nn-merge and `nn-review1`: agents and tools mint and revoke those in their normal work. Without the `user`'s approval, only the merge and review tools may mint one for these two, and only pull\_request\_workflow\_push may mint an nn-tools token with the workflows permission.

How the `user`'s steps are done:

- **Admin commands:** nn-leader prepares each command. The `user` runs it with ! COMMAND in nn-leader's chat, or approves it step by step. Commands that this page has the `user` run in the Mac's Terminal are never run in a chat.
- **Browser pages:** a browser agent can open and fill them, in Brave on the Mac, or in Chrome when Brave can't be connected ([browser\_use\_\_runbook](../../tools/browser_use/docs/browser_use__runbook.md)). The `user` signs in and does two-factor checks. The agent never types a password and never reads a secret off the page. The `user` pastes a token only when the store command asks for it, never into the command line. An App's private key is a downloaded file, which nn-leader moves into place without printing it.

## When transcript\_sweep Raises a Flag

maintenance\_manager gets the flags and judges them as [maintenance\_manager\_\_runbook](../../operations/maintenance/docs/maintenance_manager__runbook.md), section 1, says: from the transcript, and by whether the `user` had approved the action. If a key or token got out, follow "When a Key Leaks". An agent that signs the `merge gate` in with a command of this page, or runs the check of claude's or codex's sign-in, runs it directly as nn-merge-gate, so that raises a flag too. It isn't a misuse if the `user` had approved it, and both the commands and these two checks need that approval. agy's check goes through the launcher and raises no flag. transcript\_sweep flags these uses of the GitHub keys:

- any nn-merge or `nn-review1` mint, or read of their keys, outside the merge and review tools, except a mint only for one gh api GET. So an empty sweep doesn't show that no such mint was made
- any command run as nn-merge-gate other than its launcher
- any nn-tools token minted with the workflows permission outside `pull_request_workflow_push`, even if nothing touches `.github/`
- any git push, whatever it changes, and any gh api call on .github/, with an nn-tools token other than by pull\_request\_workflow\_push. It looks for this each hour, in the agents' session records that it reads. The tool logs each of its own pushes to `~/.local/state/nn-agents/code-review/pull_request_workflow_push.jsonl`.

Reads of other key files raise no flag. To look for a misuse, search the agents' commands with `transcript_search`. transcript\_search doesn't cover codex or agy sessions, or what a script does inside.

## When the Merge Gate's Sign-Ins Need Checking or Renewing

**Who runs the checks: any agent may run agy's, because it goes through the launcher. The checks of claude's and codex's sign-ins run directly as nn-merge-gate, so the** `user` **runs them, or an agent once the** `user` **has approved it.**

**agy's sign-in to Google.** The gate has its own, separate from the agents' one on ned-box. The check and its answers are in [github\_accounts\_and\_tokens\_\_runbook](./github_accounts_and_tokens__runbook.md). To sign in again:

1. The `user` runs in the Mac's Terminal: `ssh -t nedlern@ned-box 'cd / && sudo -n -H -u nn-merge-gate ~nn-merge-gate/.local/bin/agy login --no-browser'`
2. It prints a Google address. The `user` opens it in a browser and chooses their personal Google account. Google refused their other one on 2026-12-26, asking for account verification.
3. The `user` allows the access and pastes the code that Google shows into Terminal. The address and the code never go into a chat.
4. Run the check again. It must answer `signed_in`.

**claude's sign-in.** It is a normal sign-in, in nn-merge-gate's `~/.claude/.credentials.json`, and claude refreshes it itself, but it ends for good on its loginExpiresAt date. The row claude-sign-ins-renew in agent\_tasks\_\_list (Drive only) wakes identity\_and\_security\_manager a week before. If it stops working, Claude's reviews stop, so no new commit can get the approval that it needs to merge, until the `user` signs the gate in again. claude\_accounts\_\_list (Drive only) names the gate's account and has the command that shows whether the sign-in works and when it ends. To sign in again:

1. nn-leader gives the `user` the name of the account from that page. Don't write the name in this page or anywhere else public.
2. The `user` runs in the Mac's Terminal: ssh -t nedlern@ned-box 'cd / && sudo -n -H -u nn-merge-gate \~nn-merge-gate/.local/bin/claude auth login'
3. The `user` opens the address that it prints in a browser that is signed in to that account, and pastes the code back into Terminal. The address and the code never go into a chat.
4. Run the check on claude\_accounts\_\_list (Drive only) again. It must show loggedIn true and the right account. identity\_and\_security\_manager then puts the new end date on that page, and a date one week earlier in the row claude-sign-ins-renew.
- The gate is signed in to a different account from the agents'. Which account matters: Anthropic sends some accounts an experiment setting, `atis`, that makes reviews deeper, and can change that at any time. Before the gate moves to another account, test its reviews there as the comment at the top of merge\_gate\_install.py says.
- The gate's earlier setup-token is valid until December 2027. It is deleted from ned-box but not revoked, because no other copy is known. If a copy turns up, ask nn-leader to have the `user` revoke it.

**codex's sign-in.** The gate has its own, in nn-merge-gate's `~/.codex`. pull\_request\_second\_family\_review saves it back when codex renews it. The check, on ned-box, which the `user` runs or approves first: cd / && sudo -n -H -u nn-merge-gate codex login status. It must say that it is logged in using ChatGPT. It says so even for a sign-in that OpenAI no longer accepts, so if codex's reviews fail with sign-in errors, sign in again anyway. To sign in again:

1. The `user` runs in the Mac's Terminal: ssh -t nedlern@ned-box 'cd / && sudo -n -H -u nn-merge-gate codex login --device-auth'
2. The `user` opens the address that it prints, signs in to ChatGPT and types in the code that it prints. Neither goes into a chat.
3. Run the check again. Then the launcher's codex\_review verb must post a review on a PR that needs one.

## Token End Dates

| **Token** | **Expires** | **What watches it** |
| --- | --- | --- |
| nn-agy's (named nn-ubuntu-claude on GitHub) | 2027-12-01 | the row github-tokens-renew in agent\_tasks\_\_list (Drive only), which wakes identity\_and\_security\_manager on 2027-11-01 |
| nn-codex's | 2027-12-12 | the same row |
| nn-claude's | 2027-12-26 | the same row. Also, the outside\_dependency\_tests, which run at least once a week, fail when ned-box's token has less than 14 days left |

When the `user` has replaced the token of one of these accounts and deleted the old one, ask them also to look at the account's lists of fine-grained and classic tokens on GitHub, or to let a browser agent look, for any other token than the new one. A clean-up on 2026-12-26 found two such forgotten tokens on nn-agy's account alone. If there is one, identity\_and\_security\_manager checks whether a program or running session uses it. If none does, it proposes to the `user` to delete it: a new one can always be made. If one does, it adds the token's name on GitHub, never the token itself, and its end date to the table above.

The three in the table are fine-grained personal access tokens (PATs), each expiring within GitHub's limit of 366 days.

## When a Family Account's Token Must Be Replaced

This is for a token that hasn't leaked. If it has, follow "When a Key Leaks" instead. **The order is: make, store, restart the agents that need it, check, delete the old token, and record the new end date. Never press Regenerate or delete first:** either cuts off every running agent that uses the token.

Last, identity\_and\_security\_manager puts the new end date in the table above and in the row github-tokens-renew, whose `#blocked_by` becomes one month before the earliest date. This is also due after a leak.

To let nn-claude's token reach another repository, don't make a new one: editing its repository access keeps the token the same, so nothing has to be stored or restarted. The `user` signs in to GitHub as nn-claude, in a private Brave window so that their own sign-in stays, opens the token under github.com/settings/personal-access-tokens, clicks Edit, changes Repository access and clicks Update, never Regenerate. As nedlern, the token can only be viewed or revoked. The Claude extension normally can't reach a private window, so the `user` does the clicks.

Before making one, verify in the nedsnodes organization's settings whether it requires nedlern's approval for fine-grained PATs on its repositories. It may. If it does, the `user` approves the new token there, as nedlern, before storing it.

The program github\_account\_token\_store stores it, with the command given below for each account. It first proves that the token belongs to ACCOUNT and has write access on nedsnodes/NN: to contents and pull requests for nn-claude and nn-agy, and only to pull requests for nn-codex. It doesn't test other permissions, such as Issues.

The `user` makes the new token on GitHub. A browser agent can open the page and fill the scopes. The `user` signs in as that account, generates the token with nedsnodes as its resource owner and the latest end date that GitHub allows, and pastes it into the store command. nn-claude's and nn-agy's get the permissions of the agents' role in [github\_accounts\_and\_tokens\_\_HLD](./github_accounts_and_tokens__HLD.md) §4, and never Workflows. They cover the same repositories as the old token, which its page on GitHub shows.

**nn-claude:**

1. In the Mac's Terminal, the `user` stores it on both machines: `uv run --project ~/NN python -m nn.identity_and_security.github_account_token_store nn-claude --also_on nedlern@ned-box`
2. The command also renews gh's saved sign-in if that is this account's, as on ned-box. If it answers error, first do what its reasons say.
3. On ned-box, every new command uses the new token at once, because `named_agent_start` gives them no token of their own there. On the Mac, agents keep the old token until their next start, so nn-leader gets them restarted.
4. On ned-box, uv run --project \~/NN python -m nn.identity\_and\_security.github\_account\_token\_store --check nn-claude must answer unused. If it answers still\_used, restart what it names and run it again. If it answers error, do what its reasons say. Until it answers unused, the old token stays.
5. Only when the Mac's sessions have restarted and step 4 finds nothing does the `user` delete the old token on GitHub.

**nn-agy:**

1. The `user` stores it in the `merge gate` on ned-box, not on the Mac. The `user` runs in the Mac's Terminal: ssh -t nedlern@ned-box 'cd / && sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate store\_agy\_token'. It asks for the token without showing it, and stores it with github\_account\_token\_store.
2. `--check` can't answer for a token that only the gate holds. Instead, a run of the launcher's agy\_review verb that started after the new token was stored must have posted a review on a PR as nn-agy. A run that started earlier proves nothing, even if it posts later, because each run reads the token from its file once, at its start. For the same reason, wait until every such earlier run has ended.
3. Only then does the `user` delete the old token on GitHub.

nn-codex: the same steps as for nn-agy, with store\_codex\_token, codex\_review and nn-codex in place of store\_agy\_token, agy\_review and nn-agy. Before store\_codex\_token is used for the first time ever, the `user` runs it with --dry-run at its end, inside the quotes, before the real store: it checks the token and stores nothing. This matters because the check hasn't been tried yet with a personal token that has only nn-codex's permissions. The new token covers exactly `NN`, nn-gdocs and every other repo whose pull requests codex reviews (those with openai in /etc/nn/installation\_settings.json on ned-box), with Pull requests read and write, and Contents and Metadata read.

## When a Key Leaks

Whoever finds a leak tells nn-leader and identity\_and\_security\_manager at once: where it is and, if they can tell, which key or token, but never the key or token itself. nn-leader tells the `user` at once.

Any agent on a machine can read the key files there, except the `merge gate`'s on ned-box. So a key that leaked on one machine counts as leaked on all.

- An App's token stops working an hour after it was minted. Nothing has to be replaced, but identity\_and\_security\_manager looks at what the App did in that hour, as step 4 below does for an account. Whoever still holds the token can end it at once (for nn-merge or `nn-review1`, once the `user` approves): gh api -X DELETE installation/token, run with it as GH\_TOKEN.
- **An App's private key** works until it is deleted. The `user` makes a new key on the App's settings page on GitHub and at once deletes the leaked one there, though that stops whoever uses the App until the new key is copied. nn-leader copies the new one to the machines and checks it there (step 4 of "When an Agent or Tool Needs a New App"; for the `merge gate`'s copy on ned-box, the launcher's verb validate\_app\_keys instead). On the Mac, checking the key of nn-merge or `nn-review1` mints a token for it, so the `user` must approve that check first. No program renews the two backups of these keys on ned-box (the table in the next section says where they are), so they keep the deleted key until nn-leader, once the `user` has approved the commands, puts the new one there. identity\_and\_security\_manager looks, in the same way, at what the App did from the leak, or from when the key was made if nobody knows when it leaked, until an hour after the leaked key was deleted, when the last token made with it has expired.
- An account's token (nn-claude's, nn-agy's or nn-codex's) works until it is deleted or expires, so here the old token goes first, even though that stops whoever uses it.

After a leak of an account's token:

1. The `user` signs in to GitHub as that account, notes which repositories the leaked token's page shows, and deletes that token before making a new one. If the `user` can't sign in to that account, they revoke the token's access as nedlern, in the nedsnodes organization's settings, under the active fine-grained tokens. The token itself still exists then, and can still read what is public. So step 2 waits until the `user` can sign in again, and they first note its repositories and delete it.
2. The `user` makes a new token and stores it with the steps for that account in "When a Family Account's Token Must Be Replaced", leaving out only the deletion of the old token, and with the repositories noted in step 1. While nn-codex has no working token, codex\_review doesn't work. run\_reviews still does, because it reads GitHub as `nn-review1`: it has agy review in codex's place, so only nn-agy can give the second approval (a PR on the short way, [merge\_\_HLD](../../design_to_main/merge/docs/merge__HLD.md), section 2.6, needs none). In a repo that agy may not read, PRs that need a second approval wait for nn-codex's new token. Once nn-codex's new token is stored, codex\_review NUMBER --dry-run must work again, for an open PR whose head nn-codex hasn't reviewed. It runs a whole review by codex and posts nothing. Then make the check that the section gives for that account.
3. For nn-claude: until the new token is stored, no agent that acts as nn-claude can push or comment. On ned-box, agents use the new one as soon as it is stored.
4. identity\_and\_security\_manager looks on GitHub at what the account did since the leak, or since the token was made if nobody knows when it leaked: pushes, PR changes, comments, issues and approvals that none of our agents or tools made. It tells nn-leader what it finds, and nn-leader tells the `user`. For nn-agy and nn-codex, it checks every PR that got that account's approval since then, merged or not.

## Which Key and Token Belongs on Which Machine

Every key goes to every machine that runs its tools. Key and token files have mode 600. On Windows, an App's key file has the same path under the `user` profile, readable only by that `user`.

| **Credential** | **Where** |
| --- | --- |
| Private key of each App that the machine needs | `~/.config/nedsnodes/github-apps/ROLE.pem`, with ROLE.json beside it, which holds the App's id. ROLE is the App's slug, such as nn-tools-manager |
| nn-merge and `nn-review1` keys | On ned-box, only the Unix `user` nn-merge-gate has the keys in use. A sealed backup is in its home, and a root-only one in /root/nn-app-keys. The Mac keeps its copies of both |
| nn-claude's token | `~/.config/nedsnodes/nn-claude.token` on both machines |
| nn-codex's token | Only in the `merge gate` on ned-box, in nn-merge-gate's `~/.config/nn-codex/github-token` |
| nn-agy's one token | Only in the `merge gate` on ned-box, in nn-merge-gate's \~/.config/nn-agy/github-token. The Mac still has old files of it: see "What Isn't Done Yet" |

- Keys move only over SSH from the Mac, piped straight into place, never printed or saved elsewhere. On the Mac: ssh nedlern@ned-box 'umask 077 && mkdir -p \~/.config/nedsnodes/github-apps && cat \> \~/.config/nedsnodes/github-apps/ROLE.pem' \< ROLE.pem. For a key of the `merge gate`, once the `user` approves it: ssh nedlern@ned-box 'cd / && sudo -n -H -u nn-merge-gate sh -c "umask 077 && mkdir -p \~/.config/nedsnodes/github-apps && cat \> \~/.config/nedsnodes/github-apps/ROLE.pem"' \< ROLE.pem.
- When you clear out old token files, keep every file named here, and `mac-claude.token`, which `nn-claude.token` links to.
- The launcher's verb for the gate's App keys is `validate_app_keys`.

## When an Agent or Tool Needs a New App

Each named agent that works on GitHub gets its own App. An unnamed session doesn't.

1. Choose the name: the prefix nn-, and for an agent its name with hyphens in place of underscores, for example nn-docs-manager for docs\_manager. GitHub allows at most 34 characters, and no two Apps on GitHub can have the same name. If the name is too long or taken, nn-leader proposes the nearest one that works. A tool can use that name at once. An agent's App can't have another name yet, because named\_agent\_start works the name out from the agent's. So for an agent, agent\_systems\_manager must first get a change to named\_agent\_start onto main, so that the agent's entry in nn-agents.json can give the proposed name. Too long are identity\_and\_security\_test\_manager (37 with the prefix) and prose\_review\_system\_test\_manager (35).
2. Create it: the `user` does this, with the permissions of its role in [github\_accounts\_and\_tokens\_\_HLD](./github_accounts_and_tokens__HLD.md) §4. An agent's App goes under the agent's family account, and must be set to be installable on any account, or step 3 can't work. A tool's goes under the nedsnodes organization. The App manifest flow in [github\_accounts\_and\_tokens\_\_HLD](./github_accounts_and_tokens__HLD.md) §7 needs one click per App.
3. **Install it:** the `user` installs it on the nedsnodes organization, only on the repositories that it works on. A browser agent can walk the pages, and the `user` confirms each install.
4. Copy the key: nn-leader copies it, with its JSON file, to the machines that run the agent or tool. On each, check it with this command, which must print exactly the repositories chosen in step 3: uv run --project \~/NN python -m nn.identity\_and\_security.github\_token\_mint ROLE -- gh api --paginate installation/repositories --jq '.repositories\[\].name'
5. Switch the agent: on each machine where it runs, put "github\_app": true in its entry in \~/.config/nn-agents/nn-agents.json, and also the App's name if step 1 gave it another one, in the field that the change to named\_agent\_start added. It uses the App from its next start. A tool is switched to `github_token_mint` by PR, with agent\_systems\_manager and tools\_manager.

## When an App Is Renamed or Deleted

If an agent or tool that has its own App is renamed:

1. The `user` renames its App on GitHub. The id and the key stay the same.
2. On each machine, nn-leader copies the App's two files in \~/.config/nedsnodes/github-apps to names with the new slug, with mode 600. The old files stay for now, because running programs still ask for the old name. For an App of the `merge gate`, the files are in nn-merge-gate's home, so the `user` must approve the command first.
3. It corrects name, slug and html\_url in the new JSON file. A tool also needs a PR that puts the new slug into its code.
4. On each machine, it runs the check in step 4 of "When an Agent or Tool Needs a New App" with the new slug; for the `merge gate`'s files on ned-box, the launcher's verb validate\_app\_keys instead, once the launcher with the new slug is installed. That verb doesn't check the Mac's copies, so on the Mac, run the check from "When an Agent or Tool Needs a New App" for them too, once the `user` has approved it, because it mints a token for nn-merge or `nn-review1`. It deletes the two old files on a machine only when both are true there: the check passes, and the new name is in use, because the agent has restarted or the tool's PR is merged and running, and nothing started before that is still running.

Only the `user` can delete an App. First set its agent's github\_app to false and restart the agent, or stop it if it is retired. For a tool, move it to another App by PR, merged and in use on each machine. Delete the App only when nothing started before that is still running. After the deletion, remove the App's two files on each machine.

## The Private Network of the User's Devices (Tailscale)

When to read this: a device joins or is lost, ned-box must join again, or somebody asks what ned-box can reach. Who does it: the \`user\` does everything in the Tailscale account, and no agent ever signs in to it, because the network's rule is kept there. Agents do the steps on ned-box. Done when: the check passes, or Machines no longer lists the lost device.

What it is: Tailscale links only the \`user\`'s own devices and ned-box. The rule in the account lets those devices open port 443 of ned-box, and nothing else, so ned-box can't open any program on them through this network. In the home network, ned-box reaches them as before. With tailscale serve, offer only one program on ned-box's https address, at port 443, and nothing at another port or path: a browser can send the program's sign-in cookie to all of them.

- A device is lost or sold: the \`user\` removes it on the page Machines of the Tailscale account. Every key and token on a lost Mac also counts as leaked ("When a Key Leaks"), and nn-leader at once has the Mac's SSH key taken out of \~/.ssh/authorized\_keys on ned-box.
- Somebody else is invited to the account: first the \`user\` puts their own login in the rule in place of autogroup:member, which lets in every member's devices.
- ned-box must join again, for example after a rebuild:
1. Install the package tailscale from pkgs.tailscale.com, with the steps on that site for its Ubuntu version.
2. Once the \`user\` has said yes, run on ned-box, with the tag that the rule names in place of TAG (ask the \`user\` for it, through nn-leader): sudo tailscale up --advertise-tags=TAG --hostname=ned-box --ssh=false --accept-dns=false --accept-routes=false
3. It prints an address, which the \`user\` opens to approve ned-box.
- Automatic updates: after ned-box has joined, run sudo tailscale set --auto-update there.
- Check after each join, on ned-box, with the three points below. If one of them is wrong (for the ports: if any other opens), run sudo tailscale down at once, which takes ned-box off this network, and tell nn-leader.

\- sudo tailscale debug prefs shows RunSSH and RouteAll as false, and Apply under AutoUpdate as true.

\- sudo tailscale funnel status shows no address marked as open to the internet (Funnel on).

\- Try to connect to all 65,535 TCP ports of both Tailscale addresses of the joined device (of all the \`user\`'s devices, if ned-box joined), with a small script: all addresses at once, 1,000 ports of each at a time, waiting 1 second, takes about a minute. Only the two ports may open that tailscale status --json shows as the device's PeerAPIURL, one on each address. They belong to Tailscale itself. If one of the two doesn't open, the device was asleep or changing networks: run the test on it again, and if that doesn't help, tell nn-leader. Try port 22 of ned-box's home address in the same way, to see that the script finds an open port.

## When a New Machine Is Set Up

1. nn-leader copies the App keys, each with its JSON file, and nn-claude's token that belong there, over SSH, as "Which Key and Token Belongs on Which Machine" says. On ned-box, leave out the `merge gate`'s tokens and its App keys (nn-merge and `nn-review1`): there they belong only in the gate (step 3). On a Mac, leave out only the gate's tokens: it does get copies of these two App keys, and that agents there could bypass the gate with them is an accepted risk ([github\_accounts\_and\_tokens\_\_HLD](./github_accounts_and_tokens__HLD.md)).
2. If the machine is ned-box, sign gh in once as nn-claude, as [machine\_setup\_\_runbook](../../operations/setup/docs/machine_setup__runbook.md), step 4, says. On every machine, run gh auth setup-git once, and use HTTPS remotes.
3. If ned-box itself is rebuilt, it needs its `merge gate` again ([machine\_setup\_\_runbook](../../operations/setup/docs/machine_setup__runbook.md), step 4) and must join Tailscale again (the section before this one).

## When a Project of the User Must Stay Private

When to read this: the `user` says that a project must stay private, or no longer needs to. Who does it: identity\_and\_security\_manager has the others do their steps. Done when, on each machine: step 4 gives what it should or, if the project no longer needs the check, its entry, or the whole list, is gone as the end of this section says.

Do this on every machine on which an agent can open the project's files: ned-box, and the Mac too.

1. Have the project added to the list of private projects, \~/.config/nn-agents/private\_projects.json, in the form that identity\_and\_security\_\_contract (Drive only), section 6.1, gives: by external\_projects\_manager on ned-box, and by nn-leader on the Mac. The list alone switches on the check of pushes. If the list is there but can't be read, pushes are refused.
2. For gh, on ned-box yourself and on the Mac through nn-leader, make the link \~/.local/bin/gh with the command at the top of src/nn/identity\_and\_security/private\_project\_check/gh\_private\_project\_check.py.
3. Have agent\_systems\_manager write the agents' gh shims again. A shim is the small gh program that an agent with its own App gets, and it names the gh to run in full. Until it is written again, that agent's gh calls aren't checked.
4. On each machine, test each part without publishing anything: echo '{"place": "test", "text": "NAME"}' \| python3 \~/NN/src/nn/identity\_and\_security/private\_project\_check/private\_project\_check.py, run once with each of the project's names as NAME, must exit 1 with output\_state found. In a session that doesn't act as its own App, command -v gh must print \~/.local/bin/gh in full, and each shim must name that path.

When one project no longer needs the check, have the agents of step 1 take only its entry out of the list on every machine or, once no project needs it, delete the list. The link and the shims can stay, because without a list they run the real gh.

## What Isn't Done Yet

- **Old sign-ins on the Mac:** nn-agy's token files, `nn-agy.token` and `ubuntu-claude.token`, and the folder `~/.config/gh-mac-claude`, nn-claude's old sign-in. The `user` chose to keep them until agy and codex have GitHub keys of their own. Once those keys work, nn-leader asks the `user` again whether the old files may be deleted, and deletes them only on a yes.
- **The later Windows box.** Its keys have not been copied.
- **The canary test:** [github\_accounts\_and\_tokens\_\_HLD](./github_accounts_and_tokens__HLD.md) §6.
