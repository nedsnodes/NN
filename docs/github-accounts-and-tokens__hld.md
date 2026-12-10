Index: [NN Home](./README.md) › [NN Git & GitHub Rules](./git-and-github-rules.md) (Drive only until the user approves it; then exports to docs/github-accounts-and-tokens\_\_hld.md) · Owner: nn-leader · Status: #aspirational · #edit · #last-edit: 2026-12-10

Related: [NN GitHub Identities & Permissions](./github-identities-and-permissions.md) (this doc replaces it once approved) · [NN Merge\_\_hld](./merge__hld.md) · [NN Machine Setup (Mac & ned-box)](./machine-setup.md)

---

## 1. What This Doc Decides

Which GitHub identities NN uses, what each may do, how their credentials reach every machine (Mac, ned-box, and later a Windows box), and how the setup work can be automated.

- Claude, Codex and Antigravity agents are symmetrical and interchangeable.
- Agents never merge. One merge identity, used only by the merge tool, is the way into main, so every merge happens one tested way.
- A review tool (a meta-tool) gives the verdict that counts, not an agent's judgment in one session.
- A tool that acts on its own decision acts under the tool's identity, whichever agent started it. An agent's own work (its branch, its PR, its comments) stays under the agent's identity.
- Canary tests get a more restricted identity.
- Every machine gets the same credentials in the same places.

## 2. Accounts, Tokens and Apps

- An account is an identity. Every push, PR, comment and approval shows its name, and its repository access is the most anything acting as it can do.
- A token is a key that acts as one account. It can be narrowed below the account (fewer repositories, fewer permissions) but never widened, and GitHub shows its actions under the account's name. One account can hold many tokens, each revocable on its own.
- A GitHub App is GitHub's built-in identity for software. It shows as NAME\[bot\], needs no email address or password, and has no limit on how many an owner may create. Its tokens last one hour and are minted on demand from a private key, and each mint can ask for fewer permissions or repositories than the App has.

Rule of thumb: accounts or Apps for who did it; tokens for what may be done.

## 3. Personal and Machine Accounts

An owner can register up to 100 Apps (to confirm on the first App page), so NN can give an identity to every named agent.

The layout

- Four personal accounts, one each for the user, claude, agy and codex. The user keeps nedlern; the other three reuse current accounts, renamed: mac-claude becomes nn-claude, ubuntu-claude becomes nn-agy, mac-codex becomes nn-codex.
- Unnamed sessions of a family act as that family's account, through its own fine-grained token.
- Each named agent gets a GitHub App owned by its family's account (the nine named Claude agents' Apps are owned by nn-claude).
- The Apps that guard or serve everyone (nn-merge, nn-review1, nn-tools, nn-canary; nn-review1 because nn-review belongs to someone else's account) are owned by the nedsnodes organization, so only its owners (today only the user) can manage them. An App's owner can make new keys for it and change its permissions, so the merge App must never belong to an agent family's account.
- Owning an App gives an account no power over the repositories: what an App may touch comes from installing it on the nedsnodes organization, which only the user does.
- ned-review-merge, ubuntu-codex and ned-git-gatekeeper become dormant spares (no tokens, no repository access).
- Later, out of testing: the user sets up a business organization. nedsnodes can be upgraded in place, so its Apps don't move; the family-owned Apps can be transferred to it, since GitHub lets an App's owner transfer it.
- Accepted risk until then: GitHub's terms allow each person one free personal account plus one free machine account ([GitHub Terms of Service](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service)), so four accounts under one person is over the limit. The business organization resolves it.

## 4. Roles (Target)

| **Role** | **Whose decision it records** | **Can do** | **Identity (recommended)** | **Owned by** | **Permissions** |
| --- | --- | --- | --- | --- | --- |
| Claude agents | the agent's own work | read; push its own branches; open PRs; comment on PRs; file issues | Each named agent's own App; unnamed sessions act as the nn-claude account | the nn-claude personal account (today's mac-claude, renamed) | Contents write (branches only; a ruleset blocks main); Pull requests write; Issues write; Workflows none |
| Codex agents | the agent's own work | same | Unnamed sessions act as the nn-codex account; named Codex agents get their own App | the nn-codex personal account (today's mac-codex, renamed) | same |
| Antigravity agents | the agent's own work | same | Unnamed sessions act as the nn-agy account; named Antigravity agents get their own App | the nn-agy personal account (today's ubuntu-claude, renamed) | same |
| Review tool | the review verdict | read the PR; post findings; post Approve or Request changes | App nn-review1 | the nedsnodes organization | Contents read; Pull requests write; Checks read |
| Merge job | the merge | merge reviewed PRs with green checks into main; post why a PR was sent back | App nn-merge (a ruleset bypass actor) | the nedsnodes organization (never an agent family's account) | Contents write with main bypass; Pull requests write; Checks read |
| Other tools | each tool's own action | only what that tool needs, for example: docs export pushes a branch and opens a PR; the failed-calls digest files issues; live tests read | App nn-tools; each tool mints its own narrowed token | the nedsnodes organization | per tool, never more than Contents write on branches, Pull requests write, Issues write |
| Canary tests | test runs | the full flow (branch, PR, review, merge) in a throwaway repository; read only on the real ones | App nn-canary | the nedsnodes organization | real repositories: read; canary repository: write and PRs |
| Spare | nobody yet | nothing until it gets a role | ned-review-merge, ubuntu-codex and ned-git-gatekeeper, dormant | the user | none |
| The user | the user's | everything, including approving changes to the merge rules | nedlern (unchanged) | nedlern | admin |

Who gets which identity:

- Each named agent gets its own App, named after it (today the nine Claude named agents: nn-leader and the eight managers), so GitHub shows which agent acted. The identity belongs to the role, not the model; the PR text records which model wrote it.
- Unnamed sessions (agy and Codex today, any one-off Claude session) act as their family's personal account (nn-claude, nn-codex or nn-agy) through its fine-grained token. When an agent becomes named, it gets its own App, owned by its family's account; the family account stays for one-off sessions.
- Mini-agents and subagents never hold a GitHub token. They return their output, and whoever started them acts on it under its own identity: a mini-agent inside a meta-tool (the common case, for example the reviewers inside the review tool) acts through that tool's App; one started directly by a named agent acts through that agent's App. This also keeps credentials out of the sandboxes mini-agents run in.
- Experts and other read-only agents get none: NN's repositories are public and experts read local clones. If one needs the API, one shared read-only App covers all of them.
- Each App takes the prefix nn- (the user, 2026-12-10: "Use NN please"), for example nn-documentation-manager. App names are unique across all of GitHub, so if one is taken, nn-leader proposes the nearest free name; names stay within GitHub's limit (believed 34 characters; to confirm).
- 13 Apps today: the 9 named Claude agents' Apps (owned by nn-claude) and the 4 tool Apps (owned by the nedsnodes organization).

Each tool writes its own name in what it posts (for example "Filed by failed\_calls\_digest"), so a shared identity still shows which tool acted.

Only the review tool's approval counts (the user, 2026-12-10, answering whether only nn-review1's approval should count, with NN PR 69's cross-family rule closed unmerged: "Y"). The merge tool enforces this in code. GitHub can enforce it too through CODEOWNERS, but only when the reviewer is a user account or a team, since CODEOWNERS cannot name an App; to verify with a throwaway PR before relying on it.

## 5. Credentials on Every Machine

- Apps: each machine holds one private key file per App it needs, in \~/.config/nedsnodes/github-apps/ROLE.pem (mode 600; on Windows the same path under the user profile, readable only by that user). A small helper, nn-github-token ROLE, mints a one-hour token and hands it to the process as GH\_TOKEN. A leaked token is useless within an hour.
- Family accounts (for unnamed sessions): one fine-grained PAT file each, in \~/.config/nedsnodes/nn-claude.token, nn-codex.token and nn-agy.token (mode 600), each expiring within a year.
- Every key goes to every machine.
- Keys move between machines only by a script over SSH from the Mac, never through chat, a doc, a PR or a model's context.
- Accepted risk (the user, 2026-12-08): all agents on a machine run as one OS user, so any process there can read any key file. Separate identities make actions traceable and limit mistakes; they do not stop a misbehaving agent. Revisit when the merge job gets its own OS user.

## 6. Setup Steps

| **Step** | **Who** | **Can be automated?** |
| --- | --- | --- |
| 1. Rotate mac-claude's token | the user, then nn-leader installs it | Partly: a browser agent can open the page and fill the scopes; the user signs in, generates and copies the token into an install script |
| 2. Rename mac-claude, ubuntu-claude and mac-codex to nn-claude, nn-agy and nn-codex; then create the Apps: one per named agent under its family's account, and nn-merge, nn-review1, nn-tools and nn-canary under the nedsnodes organization | the user | Mostly: GitHub's App manifest flow takes a prepared description of each App; the user clicks one Create button per App, and GitHub hands the private key straight to the waiting script |
| 3. Install the Apps on the nedsnodes organization, on the right repositories | the user | Partly: a browser agent can walk the pages; the user confirms each install |
| 4. Create the canary repository | an agent, with the user's OK | Fully: one gh command |
| 5. Copy the keys to ned-box (and later the Windows box) | nn-leader | Fully: a script over SSH |
| 6. Build nn-github-token and switch every agent and tool to it | agent-ops-manager and tools-manager | Fully, by PR |
| 7. Update the main ruleset: nn-merge as the bypass actor; one approval required | the user, or the user running a prepared command | Mostly: one prepared gh api command, run by the user as nedlern |
| 8. Canary test: throwaway PRs that must be refused (unreviewed, red checks, approved by the wrong identity) and one that must merge | test-systems-manager | Fully |
| 9. Revoke the old tokens, make the family accounts' new tokens, and remove repository access from the three spares (ned-review-merge, ubuntu-codex, ned-git-gatekeeper; they stay in the org) | the user | Mostly: prepared commands, plus one page per account for its tokens |
| 10. Revoke the old sandboxed-models read-only token | the user | Partly: it is in one account's token settings |
| 11. Delete the leftover token files on the Mac and ned-box | nn-leader | Fully |

## 7. How the Manual Work Gets Automated

- gh and the GitHub API, run as nedlern: covers organization members, repository access, rulesets, App installs and the canary repository. An agent never holds nedlern's credentials: nn-leader prepares each command, and the user runs it with ! COMMAND in nn-leader's chat (or approves it step by step), so the user sees every admin action.
- A browser agent in the user's Chrome: for pages with no API (creating tokens, account settings, the App create button). Claude in Chrome can do this; so can Antigravity's built-in browser and Codex. The user signs in and does two-factor checks; the agent never types a password and never reads a secret off the page. A token or key goes from the page straight into an install script that stores it without echoing it.
- The App manifest flow: the most automated path for step 2. A local script serves a one-page form describing each App; the user clicks Create; GitHub redirects back to the script with a code the script exchanges for the App's ID and private key. No secret is seen by a model.
- A GitHub MCP server (github/github-mcp-server): covers repositories, PRs, issues and Actions, but not account settings, token creation or App creation, so it adds little over gh for this work.
- Claude Approvals (the Claude GitHub App reviewing PRs against a policy file in the repository) is a candidate for the review tool itself; worth evaluating before building our own.

## 8. Open Questions

- Resolved (the user, 2026-12-10: "approved"): four personal accounts (the user, claude, agy, codex), an App per named agent under its family's account, and the shared Apps under the nedsnodes organization (section 3). Cost: about half a day of agent work (nn-github-token with tests, switching every launcher and tool, the merge-gate PR, the canary run), and about 30 minutes of the user's time, mostly sign-ins, since a browser agent does the clicks. The only wait is the user's GitHub approval of the merge-gate PR.
- #open-question Build our own review tool, or evaluate Claude Approvals first? Recommendation: evaluate it first on the canary repository; build only what it lacks. - Approved
- #open-question Which browser agent drives the user's Chrome? Recommendation: Claude in Chrome, with the user present for sign-ins; Antigravity's browser as the fallback. - Approved
- #open-question When is NN GitHub Identities & Permissions retired? Recommendation: when this doc is approved; its still-true parts (rulesets, accepted risks) move here. - Approved.
