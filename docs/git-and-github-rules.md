Index: [NN Home](./README.md) · [NN Git & GitHub\_\_overview](./git-and-github__overview.md) (this doc exports to docs/git-and-github-rules.md) · Owner: code-review-manager · Status: #live · #edit · #last-edit: 2026-12-11 · #last-fast-review: pending · #last-full-review: pending

Related: [NN GitHub Accounts and Tokens\_\_hld](./github-accounts-and-tokens__hld.md) · [NN Merge\_\_hld](./merge__hld.md) · [NN Prose Code Data\_\_hld](./prose-code-data__hld.md) · [NN Code Review\_\_runbook](./code-review__runbook.md) · [NN Named Agent Lifecycle\_\_hld](./named-agent-lifecycle__hld.md)

---

**Scope:** Covers day-to-day Git, worktree, branch, PR, and merge rules (both #live today and #aspirational ideas ported from v1 `nedsnodes`). Does not cover GitHub accounts, Apps, tokens or rulesets (see [NN GitHub Accounts and Tokens\_\_hld](./github-accounts-and-tokens__hld.md)), how the merge tool checks a PR (see [NN Merge\_\_hld](./merge__hld.md)), or prose-vs-code review tiers (see [NN Prose Code Data\_\_hld](./prose-code-data__hld.md)).

## 1. Live Rules Today (#live)

### Checkouts & Worktrees

- **Keep reference and shared checkouts read-only on `main`:** Never edit files, create branches, or switch branches inside `~/NN` or shared editable checkouts (for example the shared nn-gdocs checkout).
- **Work in your own worktree and branch:** Create an isolated worktree under `~/NN-worktrees/<agent>-<task>` on branch `<agent>/<task>` (for example `agy/citation-checker`), with its own local `.venv/` via `uv sync`. Never touch another agent's worktree or branch. (Once named-agent permanent worktrees land in [NN Named Agent Lifecycle\_\_hld](./named-agent-lifecycle__hld.md), cut a fresh `<agent>/<task>` topic branch from `origin/main` inside that agent's worktree.)
- **Check open work first:** Run `gh pr list` and `git fetch --prune origin` before starting work or concluding what branches are open or merged. Never rely on unfetched local refs.

### Branches, Commits & Frozen-Head Discipline

- **One atomic topic per PR:** Each PR merges one focused `<agent>/<task>` branch. Do not accumulate unrelated commits on a long-lived agent branch and cherry-pick them later.
- Forward-only branches: Rewrite commits (rebase, amend) only before you first push them. Once pushed, a commit is never amended, rebased or force-pushed: every push adds commits on top, so a reviewer can always diff from the head they reviewed and nobody else's commits get dropped. src/nn/pull\_requests/pull\_request\_branch\_rule/pull\_request\_branch\_rule\_\_test.py runs this rule end to end in scratch clones (uv run pytest), and shows where rebase-and-force-push breaks. This holds even for a stray file or a leaked string: push a commit that removes it, since pull\_request\_merge squash-merges and only the final tree reaches main. Force-pushing would not unpublish it anyway, because GitHub keeps a pushed commit fetchable by its SHA, so rotate any real secret and tell nn-leader.
- Sync with main only when you must: pull\_request\_merge squash-merges and GitHub doesn't require an up-to-date branch, so a PR still merges after main moves. Merge main in only when the PR conflicts or needs code from main: git fetch origin && git merge origin/main, resolve, then a plain git push (a hand-merge). Every push voids the approval, which is pinned to the head SHA, so never sync routinely.
- Fix rounds: push fixes as new commits. The reviewer reads git diff REVIEWED\_SHA..HEAD; across a hand-merge, git show --remerge-diff MERGE\_SHA shows only the hand resolution.
- Subagents: git won't check out one branch in two worktrees. A subagent works in its own worktree on a local branch cut from the PR branch (git worktree add -b \<agent\>/\<task\>-\<subtask\> PATH \<agent\>/\<task\>), commits there and never pushes; the parent merges that branch, pushes, then removes the worktree and the branch.
- Stacked PRs: cut the child from the base branch, and merge the base into the child after each base fix round (git merge origin/\<base\>). Right before the base merges, whoever merges it retargets the child to main (gh pr edit CHILD --base main), because pull\_request\_merge deletes the base branch and GitHub then closes the child (it closed NN PR 69 that way). After the base lands, merge origin/main into the child; its PR diff is then only its own changes.
- **Draft PRs for human-gated changes:** When committed work waits on a human ruling, push it as a Draft PR linking the ruling item, and mark it Ready for Review only after the human rules.

### GitHub Identities, Remotes & Merging

- **HTTPS remotes only:** Clone via HTTPS (`https://github.com/nedsnodes/...`) with `gh auth setup-git` so `GH_TOKEN` controls `git push` (SSH ignores `GH_TOKEN`).
- One way onto main: a PR merges only through pull\_request\_merge, which merges as the GitHub App nn-merge, and only when the review tool's App nn-review1 has approved the head commit, CI is green, nothing conflicts and no trusted reviewer's change request is open. A PR that changes a gate file (pull\_request\_merge, the review tool and its prompts, the codex review tool that posts as nn-codex, .github/, the merge skill, the GitHub token code and the Mac's ssh forced command; the full list is GATE\_FILE\_PREFIXES in the code) also needs an approval of the head from an agent of another model family than the review tool's (Claude), today nn-agy or nn-codex; pull\_request\_merge enforces this. Any other PR also needs an approval of the head from an agent of another model family than its author's, but only while one is running (the user, 2026-12-10: "I'd only require multiple families, if multiple families are running"): today agy (nn-agy) when it is up, for a Claude author. Running is checkable: the author asks that agent with entry-post --to AGENT, and the family counts as running if the agent posts its review, or an entry saying it has started one, within 30 minutes. If it doesn't, the author notes on the PR "no other family answered within 30 minutes" and merges on nn-review1 alone. pull\_request\_merge doesn't check this part. A PR that has passed review merges without asking the user, gate-file PRs included (the user, 2026-12-10). No agent merges by any other route, and a relayed merge instruction is not an approval. Details: [NN Merge\_\_hld](./merge__hld.md) and the merge skill.
- Workflow changes go through pull\_request\_workflow\_push: no agent token can push .github/workflows/. Put the new or changed workflow at .github/workflows-staged/NAME.yml in the PR. Once the PR is approved and its checks pass, run uv run python -m nn.pull\_requests.pull\_request\_workflow\_push OWNER/REPO N, which moves the file into place as the nn-tools App; then get the new head reviewed and merge it as usual. Details: NN GitHub Accounts and Tokens\_\_hld §5.
- **No agent PR comments under the human's handle:** Agents post GitHub PR comments and reviews only from their own accounts (Claude: nn-claude; agy: nn-agy; Codex: nn-codex; see [NN GitHub Accounts and Tokens\_\_hld](./github-accounts-and-tokens__hld.md)), never under nedlern. An agent's approval never merges a PR on its own: it is the other-family approval a gate-file PR needs, or that a running other family gives any other PR.
- Admin changes stay with the user and update these docs: rulesets, App permissions, App keys, secrets and token scopes change outside PRs, as nedlern, so they stay hard stops for agents. Whoever makes or relays such a change updates the Git & GitHub docs (these rules, NN Merge\_\_hld, NN GitHub Accounts and Tokens\_\_hld) in the same round. Likewise, a PR that changes how NN uses Git or GitHub names, in its description, the Git & GitHub doc it updated, or updates the merge skill; the review tool blocks it otherwise.

## 2. Aspirational Rules & Automation from v1 (#aspirational)

Nothing in this section is built in `nedsnodes/NN` yet. These are the highest-value Git/GitHub mechanisms proven in obsolete v1 `nedsnodes` (worth porting once NN 2.0's first code PRs land):

| **Idea (#aspirational)** | **Enforcement** | **What It Prevents / Buys** |
| --- | --- | --- |
| **Session-location write guard** (`PreToolUse` in Claude & `agy` `.agents/hooks.json`) | Block | Refuses file writes on detached `HEAD` or landing inside the reference checkout (`~/NN`), with a self-detecting refusal naming the file, reason, and fix. |
| **Blocking-guard escape rule** | Principle | Every blocking guard must carry a self-repairable fix or explicit override lane (the one exception is backup immutability); refusals teach the rule at the trigger moment instead of bloating `AGENTS.md`. |
| **Run review, test, and merge tools from `main`** | Platform control / Default | Runs the test runner, conflict checker, Codex reviewer, and merge gate from a clean `main` worktree — never from the PR branch — so a PR cannot weaken its own gate. |
| **Merge-gate `head_sha` pinning & stacked-PR retargeting** | Block | Pins every merge to the exact reviewed `head_sha` (refusing if unreviewed commits landed after approval) and retargets any open PR stacked on the merging branch before deleting it (preventing GitHub from auto-closing stacked PRs). |
| **Fix-round delta reviews** | Default | After a changes-requested round, reviews only commits pushed since the last reviewed `frozen-head` (falling back to a full diff only if `main` was merged in or history was rewritten). |
| **Pre-merge conflict & accidental-revert checks** | Block | Fast automated checks catching merge conflicts and branches that accidentally revert a file to an older `main` version before reviewers spend tokens. |
| **Turn-boundary checkout freshness & lag indicator** | Default / Remind | Automatically fetches `origin/main` (throttled) and shows branch/lag (`⇣N`) on the status line; forces an agent turn only on a failed merge cleanup, never on routine syncs. |
| **Vacancy-proven worktree reaper** | Detect | Reaps merged worktrees only when vacancy is proven (e.g. `lsof` confirms no running process — ambiguity keeps) and reports dead `/tmp` worktree registrations with `git worktree prune`. |
| **Read-only backup & snapshot stores** | Block (no override lane) | Unconditionally blocks agent writes to Time Machine / Timeshift backup stores (no override lane; reading stays free for recovery). |

## Gotchas

- **Shared `nn-gdocs` checkout stays on `main`:** Multiple local agents invoke \~/.local/share/nn-gdocs-venv/bin/nn-gdocs against the shared editable nn-gdocs checkout; switching that checkout off `main` breaks sibling agents mid-run.
- **Unfetched local refs hide merged branches:** Always run `git fetch --prune origin` before auditing or pruning branches.
- **GitHub closes stacked PRs on base-branch delete:** Retarget dependent open PRs to main before merging their base, since pull\_request\_merge deletes the merged branch (see §1, Stacked PRs).

Reference (obsolete v1, for history only): `nedsnodes-fleet-git-worktree-working-model.md` and `nedsnodes-pull-request-review-efficiency-and-parallelism.md` in `nedsnodes/nedsnodes`.
