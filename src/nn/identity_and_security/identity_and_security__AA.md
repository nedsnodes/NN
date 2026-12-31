Owner: identity_and_security_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

Read to use: [github\_accounts\_and\_tokens\_\_runbook](./docs/github_accounts_and_tokens__runbook.md)

Read to change: [github\_accounts\_and\_tokens\_\_HLD](./docs/github_accounts_and_tokens__HLD.md) · identity\_and\_security\_\_contract (Drive only)

---

Which accounts, tokens and permissions people, agents and tools use, and how we keep them safe.

- To keep them safe: only the `user` creates or changes accounts, permissions, and tokens and keys that last. Agents and tools may make one-hour GitHub tokens with github\_token\_mint, which never prints them. A credential never goes into a chat, doc, commit, PR, log or a model's context.
- If a credential leaks, for example into a commit, a message or a transcript: tell nn-leader and identity\_and\_security\_manager at once, saying where it leaked and, if you can tell, which one it is, but never quoting it. If it is in a commit, follow the git-and-github skill. If it is in a doc, PR, issue or comment, take it out. Leave messages and transcripts alone. nn-leader tells the `user`, who revokes and replaces the credential. Don't revoke it yourself: running agents may still use it. The order is in [identity\_and\_security\_manager\_\_runbook](./docs/identity_and_security_manager__runbook.md), "When a Key Leaks".
- What matters most to protect is access to the agents, because they can reach the `user`'s hardware and accounts. That includes whatever can change their code or instructions, such as GitHub tokens and the `merge gate`'s keys. Misuse of a paid API key for an AI model does little harm by comparison, so put the effort for new guards into access first. A leaked key is still handled as above.
- If the `user` says that a project of theirs must stay private: `NN`'s repo is public, so no fact, text or file of that project may go into it, or into its pull requests, issues and comments. Describe only the general case there, and keep notes and reports on the project in its own folders. If something is already public, tell nn-leader and identity\_and\_security\_manager at once. A check can refuse pushes and gh calls that hold the project's names, text copied from its files, its map coordinates or copies of its files. It can't recognize a private fact in your own words. It is off, because no project needs it. Ask identity\_and\_security\_manager to switch it on or off.
- If you or your tool need access that you don't have: ask identity\_and\_security\_manager, who works out the least that will do, asks the `user` for it through nn-leader, and tells you the answer.
- The Google accounts with which claude, codex and agy work in Google Docs, one for each, are in [machine\_setup\_\_runbook](../operations/setup/docs/machine_setup__runbook.md): What the User Chooses First, step 3, and Google Setup Mistakes to Avoid. The Claude accounts that ned-box's agents and the `merge gate`'s Claude reviewer use are in claude\_accounts\_\_list (Drive only). No doc lists the other AI tools' own sign-ins, such as codex's to OpenAI, yet.

## Child Pages

Open only the page that your job needs.

- [github\_accounts\_and\_tokens\_\_runbook](./docs/github_accounts_and_tokens__runbook.md): for every agent that uses GitHub: its identity, tokens and the `merge gate`
- claude\_accounts\_\_list (Drive only): which Claude account each part of `NN` uses, and how to check
- ways\_out\_of\_nn\_\_list (Drive only): what can leave `NN` for good and what checks it, and what isn't backed up
- [identity\_and\_security\_manager\_\_runbook](./docs/identity_and_security_manager__runbook.md): for identity\_and\_security\_manager, nn-leader and whoever gives the `user` the steps: renewing sign-ins and tokens, what to do after a leak, new Apps, and switching on the check for private projects
