Owner: identity_and_security_manager

Parent: [identity\_and\_security\_\_AA](../identity_and_security__AA.md)

Read to use: [github\_accounts\_and\_tokens\_\_runbook](./github_accounts_and_tokens__runbook.md) · [identity\_and\_security\_manager\_\_runbook](./identity_and_security_manager__runbook.md)

Read to change: [merge\_\_HLD](../../design_to_main/merge/docs/merge__HLD.md) · [code\_review\_\_HLD](../../design_to_main/code_review/docs/code_review__HLD.md) · [setup\_\_AA](../../operations/setup/setup__AA.md)

---

# How NN's GitHub Identities, Tokens and Merge Gate Are Designed

For agents that change this setup, or review or test its code: the decisions, their reasons and the accepted risks. Agents that use it read [github\_accounts\_and\_tokens\_\_runbook](./github_accounts_and_tokens__runbook.md); whoever looks after the keys reads [identity\_and\_security\_manager\_\_runbook](./identity_and_security_manager__runbook.md).

## 1. What This Doc Decides

Which GitHub identities NN uses, what each may do, how their credentials reach every machine (Mac, ned-box, and later a Windows box), and how the setup work can be automated.

- Claude, Codex and Antigravity agents are symmetrical and interchangeable.
- Agents never merge under their own identity: they run the merge tool. One merge identity, used only by the merge tool, is the way into main, so every merge happens one tested way. The one exception is the user, whose admin role can bypass the restriction on main, but not the required review and check (section 4), for an emergency merge ([merge\_\_HLD](../../design_to_main/merge/docs/merge__HLD.md) §5).
- The review tools (meta-tools) give the verdicts that count, not an agent's judgment in one session.
- A tool that acts on its own decision acts under the tool's identity, whichever agent started it. An agent's own work (its branch, its PR, its comments) stays under the agent's identity.
- Canary tests get a more restricted identity.
- Every machine gets the same credentials in the same places, apart from the exceptions in section 5.

## 2. Accounts, Tokens and Apps

- An account is an identity. Every push, PR, comment and approval shows its name. Its repository access is the most that anything acting as it can do.
- A token is a key that acts as one account or App. It can be narrowed below the account (fewer repositories, fewer permissions) but never widened. GitHub shows its actions under the name of that account or App. One account can hold many tokens, each revocable on its own.
- A GitHub App is GitHub's built-in identity for software. It shows as NAME\[bot\] and needs no email address or password. One owner may create many. Its short-lived tokens are minted on demand from a private key, and each mint can ask for fewer permissions or repositories than the App has.

Rule of thumb: accounts or Apps for who did it; tokens for what may be done.

## 3. Who Owns What

An owner can register up to 100 Apps (to confirm on the first App page), so NN can give an identity to every named agent.

- Four personal accounts: nedlern for the `user`, and nn-claude, nn-agy and nn-codex for the agent families. A family's unnamed sessions act as its account, through its own fine-grained token. On ned-box that holds only for Claude, because only the `merge gate` has the other two tokens there (section 5).
- Named agents' Apps are owned by their family's account. The family account stays for one-off sessions.
- The Apps that guard or serve everyone (nn-merge, nn-review1, nn-tools, nn-canary) are owned by the nedsnodes organization, so only its owners (today only the user) can manage them. An App's owner can make new keys for it and change its permissions, so the merge App must never belong to an agent family's account.
- 13 Apps today: nine for named Claude agents, owned by nn-claude, and the four of the organization. [github\_accounts\_and\_tokens\_\_runbook](./github_accounts_and_tokens__runbook.md) says which agents act as theirs.
- What an App may touch comes from installing it on the nedsnodes organization, which only the `user` does. Its owner can widen neither its repositories nor its permissions there, but can make a key and act as the App.
- Three dormant spares: ned-review-merge, ubuntu-codex and ned-git-gatekeeper have no write access to `NN` or nn-gdocs, and stay in the organization. ned-review-merge has no tokens; for the other two that isn't recorded.
- Later, out of testing: the user sets up a business organization. nedsnodes can be upgraded in place, so its Apps don't move. The family-owned Apps can be transferred to it, since GitHub lets an App's owner transfer it.

Accepted risk until then: GitHub's terms allow each person one free personal account plus one free machine account ([GitHub Terms of Service](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service)). So four accounts under one person is over the limit, and the three spares add to it.

#open-question May we end this risk by moving agents from accounts to Apps, before `NN` leaves testing? Recommendation: yes.

- nn-claude stays as the one machine account that GitHub allows, and still owns its agents' Apps.
- Apps replace nn-codex and nn-agy, also for the second approval that every PR of `NN` needs. That takes a reviewed change to the merge tool.
- Once no tool uses nn-codex or nn-agy any more, the `user` deletes these two accounts. The risk ends only if the three spares go too. That is a separate question for the `user`, who kept them because needs may change and a new account is hard to set up.
- A business organization alone doesn't end the risk, because the accounts would still exist.

## 4. Roles and Rulesets

### Roles (Target)

| **Role** | **Whose decision it records** | **Can do** | **Identity (recommended)** | **Owned by** | **Permissions** |
| --- | --- | --- | --- | --- | --- |
| Claude agents | the agent's own work | read; push its own branches; open PRs; comment on PRs; file issues | each named agent's own App; unnamed sessions act as nn-claude | the nn-claude personal account | Contents write (branches only; a ruleset blocks main); Pull requests write; Issues write; Workflows none |
| Codex agents | the agent's own work | same | named agents' own Apps; unnamed sessions act as nn-codex | the nn-codex personal account | same |
| Antigravity agents | the agent's own work | same | named agents' own Apps; unnamed sessions act as nn-agy | the nn-agy personal account | same |
| Claude reviewer | the review verdict | read the PR; post findings; post Approve or Request changes | App nn-review1 | the nedsnodes organization | App: Contents write (GitHub's review rule ignores an approval from an identity without write access; tested on nedsnodes/nn-canary), Pull requests write, Checks read. Each run's token: Contents read and Pull requests write, on the PR's repository only. run\_reviews has one too, with both only read |
| Merge tool (pull\_request\_merge) | the merge | merge reviewed PRs with green checks into main | App nn-merge (a ruleset bypass actor) | the nedsnodes organization | Contents write with main bypass; Pull requests write; Checks read. Each run's token is narrowed to the PR's repository |
| Other tools | each tool's own action | only what that tool needs, for example: docs export pushes a branch and opens a PR; the failed-calls digest files issues; end\_to\_end\_tests read | App nn-tools; each tool mints its own narrowed token | the nedsnodes organization | per tool, never more than Contents write on branches, Pull requests write, Issues write; Workflows write only for pull\_request\_workflow\_push (section 5) |
| Canary tests | test runs | push branches and open PRs in a throwaway repository, nedsnodes/nn-canary, where nn-review1 reviews them and nn-merge merges them, since GitHub lets nobody approve their own PR; read only on the real ones | App nn-canary | the nedsnodes organization | real repositories: read; canary repository: write and PRs |
| Spare | nobody yet | nothing until it gets a role | the three dormant spares | the user | no write access to `NN` or nn-gdocs |
| The user | the user's | everything. Admin actions (rulesets, App permissions, keys, secrets, token scopes) are the user's alone. The `user` posts no approvals on GitHub, since a reviewed PR merges without asking. In an emergency merge, the `user` merges as admin and gives the reason in a comment, and posts an approval only if GitHub refuses the merge without one (claude\_down\_\_runbook (Drive only)) | nedlern | nedlern | admin |

- nn-codex's token has less than its role in the table: Pull requests write, but Contents only read, because nn-codex only posts reviews.
- One App per named agent lets GitHub show which agent acted. Not built yet: Apps for named Codex and Antigravity agents.
- Tools without an App of their own share nn-tools, so each tool writes its own name in what it posts, for example "Filed by failed\_calls\_digest".
- Some programs that timers start, such as transcript\_sweep\_timer\_run, plain\_tester\_timer\_run, due\_agent\_messages\_send and pull\_request\_pages\_find, run gh with its saved sign-in on ned-box (nn-claude), and only to read. That sign-in can also write, so this is no model for new programs: whoever builds one asks identity\_and\_security\_manager which identity it should use.
- Mini-agents hold no GitHub token. So none is in the sandboxes they run in. The common case is a mini-agent inside a meta-tool, for example those inside the Claude reviewer.
- Read-only agents: if one ever needs the API, one shared read-only App, not built yet, is to cover all of them.
- When Claude is down (steps in claude\_down\_\_runbook (Drive only)): this exception is for nedsnodes/NN only. It starts when the `user` has said that our Claude agents can't work, and lasts until one works again. agy and Codex may then push, open PRs and comment from ned-box as nn-claude, with gh's saved sign-in there. They never approve or merge.

### Rulesets

All three are active on nedsnodes/NN. [merge\_\_HLD](../../design_to_main/merge/docs/merge__HLD.md) §3 plans the target for main.

- nn-main-merge-restriction blocks updates, force pushes and deletion of main. Its bypass actors are the nn-merge App, in pull-request-only mode, and the repository admin role (the user). The list also shows "Unknown, Teams", left over from a deleted team. It should give nobody access, so it stays.
- nn-main-review-required requires a pull request with one approving review (stale approvals dismissed on push) and the lint-and-test check. It has no bypass actors, so nn-merge can't skip review. GitHub never lets an account approve its own PR, so the approval always comes from a different identity than the author's.
- nn-all-branches-no-force-push covers every branch. Its one rule blocks force pushes, and it has no bypass actors. It still lets a branch be created, updated and deleted.

The first two are separate because a bypass actor skips every rule in its ruleset. Write and Maintain roles can merge eligible PRs and edit .github/workflows/ unless the rulesets and token scopes restrict them. So agents hold Write, and their tokens have no Workflows access.

### The Two Approvals

For `NN`, the merge tool enforces in code the two approvals listed in [github\_accounts\_and\_tokens\_\_runbook](./github_accounts_and_tokens__runbook.md). The second comes from nn-agy or nn-codex (both posted by pull\_request\_second\_family\_review), because their models come from another company than the Claude reviewer's. For another project, the tool asks for the second approval only if reviewers in its project\_settings.json, on GitHub's default branch, lists codex\_or\_agy.

GitHub can enforce the second approval too, through CODEOWNERS, but only when the reviewer is a user account or a team, since CODEOWNERS cannot name an App. Verify this with a throwaway PR before relying on it.

## 5. Credentials, the Merge Gate and Accepted Risks

[identity\_and\_security\_manager\_\_runbook](./identity_and_security_manager__runbook.md) says which key and token belongs on which machine, with the exceptions.

### The Token Tools

- github\_token\_mint never prints the token or puts it in an argument list. Its errors never repeat the signed login (JWT) or openssl's own words, which could quote the key file.
- github\_account\_token\_store tests a new token on nedsnodes/NN only. GitHub refuses writes to an archived repository, such as nn-gdocs, whose code is now in `NN` (src/nn/tools/gdocs\_tools/nn\_gdocs).
- named\_agent\_start uses gh's saved sign-in on ned-box for a named agent that doesn't act as its own App.

### How the Merge Gate Is Built

The gate is a launcher on ned-box that runs as a Unix `user` of its own, nn-merge-gate. merge\_gate\_install sets up both.

- What it holds: the nn-merge and `nn-review1` keys, its own clone of `NN`, and in \~/repos a clone of each other repo that claude\_review or review\_replay has run on. It runs the review and merge tools for every repo of nedsnodes. On ned-box it alone holds nn-codex's and nn-agy's tokens, because either account's approval counts as the second approval of any PR that needs one.
- How it is reached: through its root-owned launcher, for which a sudoers rule exists.
- Each run has a clean environment. Each run except validate\_agy\_sign\_in also fetches `NN`'s origin/main and uses a fresh worktree of it. Only claude\_review and review\_replay need the gate's own claude login.
- What it shares: its home is private (700). Only its review cost logs, its log of review results, its merge log and its log of unusual events are shared.
- nn-codex's token is read only by the launcher's codex\_review verb. run\_reviews reads GitHub with a token of `nn-review1` that can only read.

### The Reviewers' Jails

- Claude reviewer: its mini-agent is denied reads of \~/.config, \~/.ssh, \~/.claude, \~/.claude.json, \~/.local/share, /root and /etc, because it reads untrusted PR text and its answer is posted on GitHub, publicly if the repo is public. It also runs in the bwrap jail of codex and agy, where only \~/.claude can be changed, because claude renews its sign-in there. claude puts the account's email address in the reviewer's context, so the review tool, in code, removes email addresses before posting.
- codex ([code\_review\_\_HLD](../../design_to_main/code_review/docs/code_review__HLD.md) names its models): its jail hides the home folder, temporary folders, /run, mounted disks, /etc/nn, other processes and the caller's environment, so it can't read the tokens of whoever runs it. The jail doesn't stop the connectors of our ChatGPT account, such as Google Drive and Gmail: they come with codex's login. So pull\_request\_review, which runs codex for pull\_request\_second\_family\_review, switches them off, and so does codex\_reader\_run, which runs codex for cold reads and the glossary check. Codex is told to treat the PR's files, its AGENTS.md included, as data and not as instructions.
- codex's login: a review runs on a copy of the gate's login. codex renews a login about every 10 days, which spends the old one, so pull\_request\_second\_family\_review saves a renewed copy back.
- agy: pull\_request\_second\_family\_review uses the same kind of jail for it on ned-box. There agy can read its own program and sign-in files (one or more, depending on how agy saved the sign-in) but change none of them. The tool starts agy beside the PR's files, never in them, so agy doesn't load the PR's own agent settings.

### Workflows Access

Only the nn-tools App has Workflows: read and write, and only pull\_request\_workflow\_push uses it. No agent account and no other tool gets it, so an agent's own push can't change the workflow files that judge its PR.

- When it acts: once the PR would merge as it stands.
- What it builds: one commit on the reviewed head that moves the PR's files in .github/workflows-staged/, byte for byte, into .github/workflows/.
- How it pushes: to the PR's branch as nn-tools, fast-forward only. Its token is narrowed to that repo and to contents write, workflows write and pull requests read.
- What follows: the new head has no approvals, so the PR is reviewed again and then merged as usual. nn-merge needs no Workflows permission for that (checked 2026-12-10).

Accepted risk: nothing prevents another use of an nn-tools token on .github/, since any agent on a machine that holds the nn-tools key can mint such a token. transcript\_sweep, which searches agents' transcripts, only finds such a use afterwards.

### Other Accepted Risks

- Accepted risk: all agents on a machine run as one OS user, so any process of theirs can read any key file of that `user`. Separate identities make actions traceable and limit mistakes; they do not stop a misbehaving agent. The `merge gate` narrows this risk for nn-merge and `nn-review1`.
- The gate can be bypassed on ned-box. Agents still have passwordless sudo, so the gate guards against accidents, not a determined agent. Full isolation would need agents to lose sudo. They keep it for now: so nn-leader reported the `user`'s answer on 2026-12-24.
- The gate can be bypassed from the Mac, which also holds the nn-merge and `nn-review1` keys. Accepted.
- nn-agy's token files are still on the Mac. Any agent there could use them to forge nn-agy's approval. The marker that pull\_request\_second\_family\_review puts on the approval doesn't prevent this. It opens no new way around the gate, because the Mac also holds the `nn-review1` and nn-merge keys, which are enough to approve a PR and merge it.
- Planning and coordination run on free Gmail accounts and Google Docs, with the docs export in nedsnodes/NN as the durable backup. Accepted. Revisit if NN outgrows consumer Google accounts or adds outside collaborators.

## 6. The Canary Test (Not Done)

The repository nedsnodes/nn-canary exists, with a ruleset that requires a review, and nn-canary is installed on it. nn-merge and `nn-review1` have access to all repositories of nedsnodes, later ones included.

The test, for test\_systems\_manager, can be fully automated. It opens throwaway PRs that must be refused (unreviewed, red checks, approved by the wrong identity) and one that must merge. The two PRs in nn-canary so far tested only whether `nn-review1`'s approval counts.

Before the one that must merge can run:

- nn-canary gets a project\_settings.json with its test commands in its root folder, on the base branch as well as in the PR.
- nn-canary gets a workflow whose check can pass and fail, because the test needs both.

## 7. How the Manual Work Can Be Automated

[identity\_and\_security\_manager\_\_runbook](./identity_and_security_manager__runbook.md) says how the `user` and an agent share this work.

- gh and the GitHub API, run as nedlern, cover organization members, repository access, rulesets, App installs and the canary repository. An agent never holds nedlern's credentials.
- A browser agent (the Claude extension in Brave, Antigravity's built-in browser or Codex) is for pages with no API: account settings and the form for a new App, where the `user` clicks Create. The `user` creates tokens, because GitHub shows a new token on the page, where the agent's model would see it.
- The App manifest flow is the most automated path for creating Apps. A local script serves a one-page form describing each App, and the user clicks Create. GitHub redirects back to the script with a code, which the script exchanges for the App's ID and private key. No secret is seen by a model.
- A GitHub MCP server (github/github-mcp-server) covers repositories, PRs, issues and Actions, but not account settings, token creation or App creation. So it adds little over gh for this work.
- Claude Approvals (the Claude GitHub App reviewing PRs against a policy file in the repository) was evaluated and not adopted ([code\_review\_\_HLD](../../design_to_main/code_review/docs/code_review__HLD.md), section 7).
