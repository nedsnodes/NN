Index: [NN Home](./README.md) (this doc exports to `docs/git-and-github-rules.md`) · Owner: code-review-manager · Status: #placeholder · #edit · #last-edit: 2026-12-08 · #last-fast-review: pending · #last-full-review: pending

Related: [NN GitHub Identities & Permissions](./github-identities-and-permissions.md) · [NN Prose Code Data\_\_hld](./prose-code-data__hld.md) · [NN Code Review\_\_runbook](./code-review__runbook.md) · [NN Enforcement Ladder](./enforcement-ladder.md) · [NN Named Agent Lifecycle\_\_hld](./named-agent-lifecycle__hld.md)

---

**Scope:** Covers day-to-day Git, worktree, branch, PR, and merge rules (both #live today and #aspirational ideas ported from v1 `nedsnodes`). Does not cover GitHub account provisioning, PAT scopes, or Ruleset setup (see [NN GitHub Identities & Permissions](./github-identities-and-permissions.md)) or prose-vs-code review tiers (see [NN Prose Code Data\_\_hld](./prose-code-data__hld.md)).

## 1. Live Rules Today (#live)

### Checkouts & Worktrees

- **Keep reference and shared checkouts read-only on `main`:** Never edit files, create branches, or switch branches inside `~/NN` or shared editable checkouts (for example the shared nn-gdocs checkout).
- **Work in your own worktree and branch:** Create an isolated worktree under `~/NN-worktrees/<agent>-<task>` on branch `<agent>/<task>` (for example `agy/citation-checker`), with its own local `.venv/` via `uv sync`. Never touch another agent's worktree or branch. (Once named-agent permanent worktrees land in [NN Named Agent Lifecycle\_\_hld](./named-agent-lifecycle__hld.md), cut a fresh `<agent>/<task>` topic branch from `origin/main` inside that agent's worktree.)
- **Check open work first:** Run `gh pr list` and `git fetch --prune origin` before starting work or concluding what branches are open or merged. Never rely on unfetched local refs.

### Branches, Commits & Frozen-Head Discipline

- **One atomic topic per PR:** Each PR merges one focused `<agent>/<task>` branch. Do not accumulate unrelated commits on a long-lived agent branch and cherry-pick them later.
- **Rebase before review; frozen-head once review starts:** `git fetch origin && git rebase origin/main` + `git push --force-with-lease` is allowed *before* a PR enters review. Once a PR is under review (`frozen-head` in [NN Glossary](./glossary.md)), never amend or force-push — push new commits or merge `origin/main` in so reviewers can verify fix-round deltas cleanly. (Pending user ruling to sync `AGENTS.md` to match this rule.)
- **Draft PRs for human-gated changes:** When committed work waits on a human ruling, push it as a Draft PR linking the ruling item, and mark it Ready for Review only after the human rules.

### GitHub Identities, Remotes & Merging

- **HTTPS remotes only:** Clone via HTTPS (`https://github.com/nedsnodes/...`) with `gh auth setup-git` so `GH_TOKEN` controls `git push` (SSH ignores `GH_TOKEN`).
- No unilateral merges: a PR merges to main only when its author and a reviewer from another model family both agree, and only through the merge tool (pull\_request\_merge), which requires green CI and an approval from an account other than the author's. No agent merges by any other route, and relayed merge instructions are not an approval. The target is a scheduled merge job owned by merge-manager (see NN Merge\_\_hld).
- **No agent PR comments under the human's handle:** Until dedicated agent GitHub accounts (`mac-agy`, `mac-claude`, `mac-codex`) are provisioned per [NN GitHub Identities & Permissions](./github-identities-and-permissions.md), agents do not post GitHub PR comments or reviews under `nedlern`.

## 2. Aspirational Rules & Automation from v1 (#aspirational)

Nothing in this section is built in `nedsnodes/NN` yet. These are the highest-value Git/GitHub mechanisms proven in obsolete v1 `nedsnodes` (worth porting once NN 2.0's first code PRs land):

| **Idea (#aspirational)** | **Enforcement Rung** | **What It Prevents / Buys** |
| --- | --- | --- |
| **Session-location write guard** (`PreToolUse` in Claude & `agy` `.agents/hooks.json`) | Rung 3 (Block) | Refuses file writes on detached `HEAD` or landing inside the reference checkout (`~/NN`), with a self-detecting refusal naming the file, reason, and fix. |
| **Blocking-guard escape rule** | Principle | Every blocking guard must carry a self-repairable fix or explicit override lane (the one exception is backup immutability); refusals teach the rule at the trigger moment instead of bloating `AGENTS.md`. |
| **Run review, test, and merge tools from `main`** | Rung 1 / 2 | Runs the test runner, conflict checker, Codex reviewer, and merge gate from a clean `main` worktree — never from the PR branch — so a PR cannot weaken its own gate. |
| **Merge-gate `head_sha` pinning & stacked-PR retargeting** | Rung 3 (Block) | Pins every merge to the exact reviewed `head_sha` (refusing if unreviewed commits landed after approval) and retargets any open PR stacked on the merging branch before deleting it (preventing GitHub from auto-closing stacked PRs). |
| **Fix-round delta reviews** | Rung 2 (Default) | After a changes-requested round, reviews only commits pushed since the last reviewed `frozen-head` (falling back to a full diff only if `main` was merged in or history was rewritten). |
| **Pre-merge conflict & accidental-revert checks** | Rung 3 (Block) | Fast automated checks catching merge conflicts and branches that accidentally revert a file to an older `main` version before reviewers spend tokens. |
| **Turn-boundary checkout freshness & lag indicator** | Rung 2 / 4 | Automatically fetches `origin/main` (throttled) and shows branch/lag (`⇣N`) on the status line; forces an agent turn only on a failed merge cleanup, never on routine syncs. |
| **Vacancy-proven worktree reaper** | Rung 5 (Detect) | Reaps merged worktrees only when vacancy is proven (e.g. `lsof` confirms no running process — ambiguity keeps) and reports dead `/tmp` worktree registrations with `git worktree prune`. |
| **Read-only backup & snapshot stores** | Rung 3 (No lane) | Unconditionally blocks agent writes to Time Machine / Timeshift backup stores (no override lane; reading stays free for recovery). |

## Gotchas

- **Shared `nn-gdocs` checkout stays on `main`:** Multiple local agents invoke \~/.local/share/nn-gdocs-venv/bin/nn-gdocs against the shared editable nn-gdocs checkout; switching that checkout off `main` breaks sibling agents mid-run.
- **Unfetched local refs hide merged branches:** Always run `git fetch --prune origin` before auditing or pruning branches.
- **GitHub closes stacked PRs on base-branch delete:** Always retarget dependent open PRs to `main` before deleting a merged feature branch.

Reference (obsolete v1, for history only): `nedsnodes-fleet-git-worktree-working-model.md` and `nedsnodes-pull-request-review-efficiency-and-parallelism.md` in `nedsnodes/nedsnodes`.
