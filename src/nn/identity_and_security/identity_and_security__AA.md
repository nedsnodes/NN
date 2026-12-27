Parent: [NN\_\_AA](../../../NN__AA.md) · Exports To: src/nn/identity\_and\_security/identity\_and\_security\_\_AA.md · Owner: identity\_and\_security\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T01:04Z · #last\_fast\_review: 2026-12-26T04:35Z · #last\_full\_review: 2026-12-26T04:35Z

---

Which accounts, tokens and permissions people, agents and tools use, and how we keep them safe.

- To keep them safe: only the user creates or changes accounts, stored tokens, keys and permissions. Agents and tools may make one-hour GitHub tokens with github\_token\_mint. A credential never goes into chat, a doc, a PR or a model's context. [github\_accounts\_and\_tokens\_\_HLD](./docs/github_accounts_and_tokens__HLD.md), section 5, says where the GitHub credentials live, what each may be used for and which risks we accept.
- If a credential leaks, for example into a commit, a message or a transcript: tell nn-leader and identity\_and\_security\_manager at once, naming the credential and where it leaked, but never quoting it. If it is in a commit, follow the git-and-github skill. nn-leader tells the user, who replaces the credential and revokes the old one. Don't revoke it yourself: running agents may still use it.
- If you or your tool need access that you don't have: ask identity\_and\_security\_manager, who works out the least that will do. nn-leader then asks the user for it.
- The Google accounts, one per AI tool, are in [setup\_\_AA](../operations/setup/setup__AA.md), sections 2 to 5. The Claude accounts that ned-box's agents and the merge gate use are in claude\_accounts\_\_list (Drive only) (Drive only). No doc lists the other AI tools' own sign-ins, such as codex's to OpenAI, yet.

| **Doc** | **What it covers** |
| --- | --- |
| [github\_accounts\_and\_tokens\_\_HLD](./docs/github_accounts_and_tokens__HLD.md) | Our GitHub identities, what each may do and where their credentials live |
| claude\_accounts\_\_list (Drive only) (Drive only) | Which of the user's Claude accounts the agents on ned-box and the merge gate's reviewer use, and how to check |
| identity\_and\_security\_\_contract (Drive only) | What our programs promise to their callers: the requests that ned-box sends to the user's Mac (such as opening a doc there), github\_token\_mint, which makes one-hour GitHub tokens, and github\_account\_token\_store, with which the user stores an agent account's new token |
| identity\_and\_security\_risky\_cases\_\_list (Drive only) | The cases most likely to go wrong. identity\_and\_security\_test\_manager reads it only after working out its own cases from the contract |
| identity\_and\_security\_\_test\_plan (Drive only) | Which promises of the contract are tested, and how |
| ways\_out\_of\_nn\_\_list (Drive only) | What can leave NN for good and what checks it, and what isn't backed up |
