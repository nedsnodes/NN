Owner: identity_and_security_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

Read to use: [github\_accounts\_and\_tokens\_\_runbook](./docs/github_accounts_and_tokens__runbook.md) · [identity\_and\_security\_manager\_\_runbook](./docs/identity_and_security_manager__runbook.md)

Read to change: [github\_accounts\_and\_tokens\_\_HLD](./docs/github_accounts_and_tokens__HLD.md)

---

Which accounts, tokens and permissions people, agents and tools use, and how we keep them safe.

- To keep them safe: only the user creates or changes accounts, stored tokens, keys and permissions. Agents and tools may make one-hour GitHub tokens with github\_token\_mint. A credential never goes into chat, a doc, a PR or a model's context.
- If a credential leaks, for example into a commit, a message or a transcript: tell nn-leader and identity\_and\_security\_manager at once, naming the credential and where it leaked, but never quoting it. If it is in a commit, follow the git-and-github skill. nn-leader tells the user, who replaces the credential and revokes the old one. Don't revoke it yourself: running agents may still use it.
- If a project of the `user` must stay private: `NN`'s repo is public, so nothing from that project may go into it, nor into a pull request, issue or comment. Keep all notes and reports on it in its own folders, and describe only the general case in `NN`. A check can refuse pushes and gh calls that hold its names, copied text, coordinates or files. It is switched off, because no project needs it now, and it can't find a private fact in your own words. To switch it on, ask identity\_and\_security\_manager, who does this on each machine: write the list of private projects, \~/.config/nn-agents/private\_projects.json (identity\_and\_security\_\_contract (Drive only), section 6.1), which alone switches on the check of pushes; for gh, link \~/.local/bin/gh as the first lines of gh\_private\_project\_check.py say; and have agent\_systems\_manager write the agents' gh shims again. To switch it off, delete the list.
- If you or your tool need access that you don't have: ask identity\_and\_security\_manager, who works out the least that will do. nn-leader then asks the user for it.
- The Google accounts, one per AI tool, are in [machine\_setup\_\_runbook](../operations/setup/docs/machine_setup__runbook.md): What the User Chooses First, step 3, and Google Setup Mistakes to Avoid. The Claude accounts that ned-box's agents and the merge gate use are in claude\_accounts\_\_list (Drive only). No doc lists the other AI tools' own sign-ins, such as codex's to OpenAI, yet.

| **Doc** | **What it covers** |
| --- | --- |
| claude\_accounts\_\_list (Drive only) | Which of the user's Claude accounts the agents on ned-box and the merge gate's reviewer use, and how to check |
| identity\_and\_security\_\_contract (Drive only) | What our programs promise to their callers: the requests that ned-box sends to the user's Mac (such as opening a doc there), github\_token\_mint, which makes one-hour GitHub tokens, and github\_account\_token\_store, with which the user stores an agent account's new token |
| ways\_out\_of\_nn\_\_list (Drive only) | What can leave NN for good and what checks it, and what isn't backed up |
