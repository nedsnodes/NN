Index: [NN\_home](./README.md) › [git\_and\_github\_rules](./git-and-github-rules.md) (this doc exports to docs/github-accounts-and-tokens\_\_hld.md) · Owner: nn-leader · Status: #live (unbuilt parts marked #aspirational) · #edit · #last-edit: 2026-12-22

Related: [merge\_\_hld](./merge__hld.md) · [code\_review\_and\_release\_\_hld](./code-review-and-release__hld.md) · [setup\_\_aa](./machine-setup.md)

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

- Four personal accounts, one each for the user, claude, agy and codex. The user keeps nedlern; the other three are the earlier accounts, renamed on 2026-12-10: nn-claude (was mac-claude), nn-agy (was ubuntu-claude) and nn-codex (was mac-codex).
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
| Claude agents | the agent's own work | read; push its own branches; open PRs; comment on PRs; file issues | Each named agent's own App; unnamed sessions act as the nn-claude account | the nn-claude personal account (formerly mac-claude) | Contents write (branches only; a ruleset blocks main); Pull requests write; Issues write; Workflows none |
| Codex agents | the agent's own work | same | Unnamed sessions act as the nn-codex account; named Codex agents get their own App | the nn-codex personal account (formerly mac-codex) | same |
| Antigravity agents | the agent's own work | same | Unnamed sessions act as the nn-agy account; named Antigravity agents get their own App | the nn-agy personal account (formerly ubuntu-claude) | same |
| Review tool | the review verdict | read the PR; post findings; post Approve or Request changes | App nn-review1 | the nedsnodes organization | App: Contents write (GitHub's review rule ignores an approval from an identity without write access; tested on nedsnodes/nn-canary), Pull requests write, Checks read. Each run's token: Contents read and Pull requests write, on the PR's repository only |
| Merge job | the merge | merge reviewed PRs with green checks into main; post why a PR was sent back | App nn-merge (a ruleset bypass actor) | the nedsnodes organization (never an agent family's account) | Contents write with main bypass; Pull requests write; Checks read. Each run's token is narrowed to the PR's repository |
| Other tools | each tool's own action | only what that tool needs, for example: docs export pushes a branch and opens a PR; the failed-calls digest files issues; live tests read | App nn-tools; each tool mints its own narrowed token | the nedsnodes organization | per tool, never more than Contents write on branches, Pull requests write, Issues write; Workflows write only for pull\_request\_workflow\_push (§5) |
| Canary tests | test runs | the full flow (branch, PR, review, merge) in a throwaway repository; read only on the real ones | App nn-canary | the nedsnodes organization | real repositories: read; canary repository: write and PRs |
| Spare | nobody yet | nothing until it gets a role | ned-review-merge, ubuntu-codex and ned-git-gatekeeper, dormant | the user | none |
| The user | the user's | everything. Admin actions (rulesets, App permissions, keys, secrets, token scopes) are the user's alone; the user approves no PRs, since a reviewed PR merges without asking, gate files included (2026-12-10) | nedlern (unchanged) | nedlern | admin |

Who gets which identity:

- Each named agent gets its own App, named after it (today the nine Claude named agents: nn-leader and the eight managers), so GitHub shows which agent acted. The identity belongs to the role, not the model; the PR text records which model wrote it.
- Unnamed sessions (agy and Codex today, any one-off Claude session) act as their family's personal account (nn-claude, nn-codex or nn-agy) through its fine-grained token. When an agent becomes named, it gets its own App, owned by its family's account; the family account stays for one-off sessions.
- Mini-agents and subagents never hold a GitHub token. They return their output, and whoever started them acts on it under its own identity: a mini-agent inside a meta-tool (the common case, for example the reviewers inside the review tool) acts through that tool's App; one started directly by a named agent acts through that agent's App. This also keeps credentials out of the sandboxes mini-agents run in.
- Experts and other read-only agents get none: NN's repositories are public and experts read local clones. If one needs the API, one shared read-only App covers all of them.
- Each App takes the prefix nn- (the user, 2026-12-10: "Use NN please"), for example nn-documentation-manager. App names are unique across all of GitHub, so if one is taken, nn-leader proposes the nearest free name; names stay within GitHub's limit (believed 34 characters; to confirm).
- 13 Apps today: the 9 named Claude agents' Apps (owned by nn-claude) and the 4 tool Apps (owned by the nedsnodes organization).

Each tool writes its own name in what it posts (for example "Filed by failed\_calls\_digest"), so a shared identity still shows which tool acted.

Rulesets on main (both active on nedsnodes/NN; [merge\_\_hld](./merge__hld.md) §3 plans the target):

- nn-main-merge-restriction blocks updates, force pushes and deletion of main. Bypass actors: the nn-merge App in pull-request-only mode (set on 2026-12-10, per NN PR 98) and the repository admin role (the user).
- nn-main-review-required requires a pull request with one approving review (stale approvals dismissed on push) and the lint-and-test check, with no bypass actors, so nn-merge can't skip review. GitHub never lets an account approve its own PR, so the approval always comes from a different identity than the author's.
- They are two rulesets because a bypass actor skips every rule in its ruleset. Write and Maintain roles can merge eligible PRs and edit .github/workflows/ unless the rulesets and token scopes restrict them, so agents hold Write and their tokens have no Workflows access. Only the nn-tools App has it, and only pull\_request\_workflow\_push uses it (§5).

Only the review tool's approval counts (the user, 2026-12-10, answering whether only nn-review1's approval should count, with NN PR 69's cross-family rule closed unmerged: "Y"). The merge tool enforces this in code. A PR that changes a gate file also needs an approval of the head from nn-agy or nn-codex, a family other than the review tool's Claude (the user, 2026-12-10); no person approves by hand. GitHub can enforce it too through CODEOWNERS, but only when the reviewer is a user account or a team, since CODEOWNERS cannot name an App; to verify with a throwaway PR before relying on it.

## 5. Credentials on Every Machine

- Apps: each machine holds one private key file per App it needs, in \~/.config/nedsnodes/github-apps/ROLE.pem (mode 600; on Windows the same path under the user profile, readable only by that user). github\_token\_mint (uv run python -m nn.github\_tokens.github\_token\_mint) mints a one-hour token, optionally narrowed to fewer repositories or permissions, and hands it to one command as GH\_TOKEN; it never prints the token or puts it in an argument list. A leaked token is useless within an hour.
- Family accounts (for unnamed sessions): one fine-grained PAT file each, in \~/.config/nedsnodes/nn-claude.token, nn-codex.token and nn-agy.token (mode 600), each expiring within a year. On ned-box, nn-codex's token lives only with the Unix user nn-merge-gate (in nn-merge-gate's \~/.config/nn-codex/github-token), because an nn-codex approval counts as the other family's approval on gate files: only the launcher's codex-review verb reads it, posting codex's jailed review (gpt-6.3-astra at high effort since 2026-12-11) of a PR's head (nn-leader, 2026-12-11). That review's jail hides the home folder, temporary folders, /run and mounted disks (NN PR 178), so it can't read the tokens of whoever runs it. The same tool starts agy beside the PR's files, never in them, so agy doesn't load the PR's own agent settings. Codex is told to treat the PR's files, its AGENTS.md included, as data and not as instructions. That token is a fine-grained PAT of nn-codex, owner nedsnodes, for NN and nn-gdocs only (Pull requests read and write, Contents and Metadata read), and it expires 2027-12-12. The gate also has its own codex login in its \~/.codex. A codex review runs on a copy of that login; codex renews a login about every 10 days, which spends the old one, so the review tool saves a renewed copy back.
- Every key goes to every machine that runs its tools. Target (#aspirational; the user, 2026-12-10): on ned-box, the nn-merge and nn-review1 keys live only with the review-and-merge Unix user (below). The Mac keeps its copies of both (accepted; the user, 2026-12-10: "I would leave it on Mac anyway, because like I said, I don't see any real harm").
- Keys move between machines only by a script over SSH from the Mac, never through chat, a doc, a PR or a model's context.
- Accepted risk (the user, 2026-12-08): all agents on a machine run as one OS user, so any process there can read any key file. Separate identities make actions traceable and limit mistakes; they do not stop a misbehaving agent. For the two gate Apps it is narrowed (the user, 2026-12-10; NN PR 107): the Unix user nn-merge-gate on ned-box holds the nn-merge and nn-review1 keys (mode 600, with a sealed backup in its home and a root-only one in /root/nn-app-keys) and its own clones of NN and nn-gdocs, and runs the review and merge tools. Agents reach it only through its root-owned launcher, the one command a sudoers rule lets them run as that user: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate review\|merge NUMBER \[--repo OWNER/REPO\] \[--dry-run\], review-replay NUMBER --head SHA \[--effort LEVEL\] \[--empty-home\] \[--capture-requests\] (reviews one commit to measure the gate's reviewer, with a read-only GitHub token; posts and logs nothing; --capture-requests adds claude's API requests and answers to the output, with credentials removed), or validate-app-keys. Each run uses a fresh worktree of origin/main and a clean environment, plus the gate's own claude login: its normal sign-in in \~/.claude/.credentials.json, which claude refreshes itself, or, when it has none, a setup-token in its home, with which its reviews are shallower. The user approved a normal sign-in on 2026-12-13 ("Y"); the gate is signed in to the agents' account, with which its reviews are as deep as the agents' own (tested 2026-12-13). Which account matters: Anthropic sends some accounts an experiment setting, atis, that makes reviews deeper, and can change that at any time. With a normal sign-in, claude puts the account's email address in the reviewer's context, so the review tool removes email addresses before posting. Its home is private (700); only its review cost logs are shared, in /var/lib/nn-merge-gate/code-review, which every agent can read and only the gate can write. The reviewer mini-agent is denied reads of \~/.config, \~/.ssh, \~/.claude, \~/.claude.json, \~/.local/share, /root and /etc, because it reads untrusted PR text and its answer is posted publicly. With a normal sign-in, claude also puts the account's email address in the reviewer's context, so pull\_request\_mini\_agent\_review removes every email address from a review before posting it. merge\_gate\_install sets it up and moves the keys in steps (copy and verify, then remove the originals only once a real review and merge have run through the launcher). A merge adds --no-checks-required only while the repo's main has no file under .github/workflows/, checked at each merge, so nn-gdocs merges through it before its CI lands and needs green checks after; callers can't pass the flag. The Mac stays as it is: it also holds the nn-merge and nn-review1 keys, so the gate can be bypassed from the Mac. Accepted risk (the user, 2026-12-10): "I would leave it on Mac anyway, because like I said, I don't see any real harm." Agents still have passwordless sudo, so this guards against accidents, not a determined agent; full isolation would need agents to lose sudo, a later decision for the user. transcript\_sweep flags any nn-merge or nn-review1 mint, or read of their keys, outside the merge and review tools, and any command run as nn-merge-gate other than its launcher.
- HTTPS remotes and gh auth setup-git: GH\_TOKEN controls git push only over an HTTPS remote (https://github.com/nedsnodes/NN.git, not SSH), on a machine where gh auth setup-git has run once. Otherwise git push ignores GH\_TOKEN and can fall back to cached nedlern credentials. Before pushing or posting a review, check the identity: with a user token, gh api user --jq .login prints the account; with a GitHub App installation token (a named agent switched to its App), gh api user answers 403, so run gh api installation/repositories --jq .total\_count, which must print a number.
- Token limits: a fine-grained PAT lasts at most 366 days (GitHub's limit). The nedsnodes organization may also require nedlern's approval for fine-grained PATs on its repositories; to verify in its settings before making new ones.
- Workflows access (the user, 2026-12-10, for reviewed CI changes): only the nn-tools App has Workflows: read and write, and only pull\_request\_workflow\_push uses it. A PR proposes each workflow at .github/workflows-staged/NAME.yml. Once the PR would merge as it stands (nn-review1's approval, another model family's approval, green checks), the tool builds one commit on that reviewed head that moves the staged files, byte for byte, into .github/workflows/. It pushes that commit to the PR's branch as nn-tools, fast-forward only, with a token narrowed to that repo and to contents, workflows and pull-request reads, and logs each push to \~/.local/state/nn-agents/code-review/pull\_request\_workflow\_push.jsonl. The new head is then reviewed again and merged with pull\_request\_merge as usual. No agent account and no other tool gets Workflows access, so a PR can't rewrite the CI that judges it before review; Any other use of an nn-tools token on .github/ is misuse; maintenance-manager is adding that check to transcript\_sweep, which can tell the tool's pushes apart by its log. nn-merge needs no Workflows permission to merge such a PR (tested 2026-12-10, on a throwaway base branch).
- Accepted risk (the user, 2026-12-08): planning and coordination run on free Gmail accounts and Google Docs, with the docs/\*.md export in nedsnodes/NN as the durable backup. Revisit if NN outgrows consumer Google accounts or adds outside collaborators.

## 6. Setup Steps

| **Step** | **Who** | **Can be automated?** |
| --- | --- | --- |
| 1. Rotate mac-claude's token | the user, then nn-leader installs it | Partly: a browser agent can open the page and fill the scopes; the user signs in, generates and copies the token into an install script |
| 2. Rename mac-claude, ubuntu-claude and mac-codex to nn-claude, nn-agy and nn-codex; then create the Apps: one per named agent under its family's account, and nn-merge, nn-review1, nn-tools and nn-canary under the nedsnodes organization | the user | Mostly: GitHub's App manifest flow takes a prepared description of each App; the user clicks one Create button per App, and GitHub hands the private key straight to the waiting script |
| 3. Install the Apps on the nedsnodes organization, on the right repositories | the user | Partly: a browser agent can walk the pages; the user confirms each install |
| 4. Create the canary repository | an agent, with the user's OK | Fully: one gh command |
| 5. Copy the keys to ned-box (and later the Windows box) | nn-leader | Fully: a script over SSH |
| 6. Build github\_token\_mint (done, NN PR 97) and switch every agent and tool to it | agent-ops-manager and tools-manager | Fully, by PR |
| 7. Update the main ruleset: nn-merge as the bypass actor; one approval required | the user, or the user running a prepared command | Mostly: one prepared gh api command, run by the user as nedlern |
| 8. Canary test: throwaway PRs that must be refused (unreviewed, red checks, approved by the wrong identity) and one that must merge | test-systems-manager | Fully |
| 9. Revoke the old tokens, make the family accounts' new tokens, and remove repository access from the three spares (ned-review-merge, ubuntu-codex, ned-git-gatekeeper; they stay in the org) | the user | Mostly: prepared commands, plus one page per account for its tokens |
| 10. Revoke the old sandboxed-models read-only token | the user | Partly: it is in one account's token settings |
| 11. Delete the leftover token files on the Mac and ned-box | nn-leader | Fully |

## 7. How the Manual Work Gets Automated

- gh and the GitHub API, run as nedlern: covers organization members, repository access, rulesets, App installs and the canary repository. An agent never holds nedlern's credentials: nn-leader prepares each command, and the user runs it with ! COMMAND in nn-leader's chat (or approves it step by step), so the user sees every admin action.
- A browser agent in Brave on the Mac (see [browser\_use\_\_runbook](./browser-use__runbook.md)): for pages with no API (creating tokens, account settings, the App create button). The Claude extension in Brave can do this; so can Antigravity's built-in browser and Codex. The user signs in and does two-factor checks; the agent never types a password and never reads a secret off the page. A token or key goes from the page straight into an install script that stores it without echoing it.
- The App manifest flow: the most automated path for step 2. A local script serves a one-page form describing each App; the user clicks Create; GitHub redirects back to the script with a code the script exchanges for the App's ID and private key. No secret is seen by a model.
- A GitHub MCP server (github/github-mcp-server): covers repositories, PRs, issues and Actions, but not account settings, token creation or App creation, so it adds little over gh for this work.
- Claude Approvals (the Claude GitHub App reviewing PRs against a policy file in the repository) was evaluated and not adopted ([code\_review\_and\_release\_\_hld](./code-review-and-release__hld.md) §2).

## 8. Open Questions

- Resolved (the user, 2026-12-10: "approved"): four personal accounts (the user, claude, agy, codex), an App per named agent under its family's account, and the shared Apps under the nedsnodes organization (section 3). Cost: about half a day of agent work (nn-github-token with tests, switching every launcher and tool, the merge-gate PR, the canary run), and about 30 minutes of the user's time, mostly sign-ins, since a browser agent does the clicks. No PR waits for the user: gate-file PRs merge on nn-review1's approval plus a second family's (the user, 2026-12-10).
- #open-question Build our own review tool, or evaluate Claude Approvals first? Recommendation: evaluate it first on the canary repository; build only what it lacks. - Approved
- #open-question Which browser agent drives the user's Chrome? Recommendation: Claude in Chrome, with the user present for sign-ins; Antigravity's browser as the fallback. - Approved Changed (the user, 2026-12-11): agents use Brave, not Chrome, with its Claude extension signed in to Claude Code's account; see [browser\_use\_\_runbook](./browser-use__runbook.md).
- #open-question When is NN GitHub Identities & Permissions retired? Recommendation: when this doc is approved; its still-true parts (rulesets, accepted risks) move here. - Approved. Done 2026-12-22: they are in §4 (rulesets) and §5 (HTTPS remotes, token limits, accepted risks), and links to the old doc now point here.
