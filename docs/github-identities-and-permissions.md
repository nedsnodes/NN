**Index:** [NN Home](./README.md) *(this doc exports to* *`docs/github-identities-and-permissions.md`**)* · `Owner: security-manager` · `Status: #placeholder · #edit` · `#last-fast-review`: 2026-12-04 · `#last-full-review`: 2026-12-04 Related: [NN Named Agents Roster](./named-agents-roster.md) · [NN Named Agents Lifecycle](./named-agents-lifecycle.md) · [NN Python Tooling & Pre-Tool Hooks](./python-tooling-and-pre-tool-hooks.md) · [NN Machine Setup (Mac & ned-box)](./machine-setup.md) · [NN Setup Checklist](./setup-checklist.md) · [Enforcement Ladder](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-enforcement-ladder.md)

---

## 1. Security Model: [Rung 1](./enforcement-ladder.md) Separation of Duties

GitHub prevents an account from approving its own PR. Assigning separate GitHub accounts per host/tool enforces **separation of duties (author vs. reviewer vs. merger)** at [Rung 1](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-enforcement-ladder.md) (external platform controls), rather than relying on prompt rules alone.

**Critical GitHub permission boundary (roles alone are NOT enough):**

- Standard GitHub `Write` and `Maintain` repository roles **both** allow merging eligible PRs and editing `.github/workflows/` unless restricted separately.
- Therefore, NN enforces the merge and workflow boundaries through **three layers together**:
  1. **Two GitHub Rulesets on** **`main`** *(no rulesets exist on* *`nedsnodes/NN`* *yet)*: A bypass actor skips every rule in its ruleset, and rulesets accept only **roles, teams, and apps** as bypass actors (not individual accounts). So split the rules:
     - **`nn-main-merge-restriction`****:** Restrict updates, block force pushes, block deletion; bypass actors = the **Repository admin role** (`nedlern`) and an org team containing only `ned-review-merge` (e.g., `nn-mergers`).
     - **`nn-main-review-required`****:** Require a pull request with 1 approving review and passing status checks; **zero bypass actors**, so the merger cannot skip review.
     - Rules from both rulesets apply together. When configuring, test both boundaries on a throwaway PR: a `write`-role account cannot merge an approved PR, and `ned-review-merge` cannot merge an unapproved one.
  2. **Fine-grained PAT scopes per agent:** Author/reviewer tokens get `Contents: read/write` (or `Contents: read-only` for review-only runs), **`Pull requests: write`** (required by GitHub API even to submit a PR review!), `Issues: write`, and **`Workflows: no access`** so agent tokens cannot modify GitHub Actions workflows.
  3. **Cross-account review pairing:** Because two agents sharing `ubuntu-claude` cannot approve each other's PRs on GitHub, PRs opened by `ubuntu-claude` must be reviewed/approved by a different account (`mac-claude`, `ubuntu-codex`, or `nedlern`). GitHub counts an approval only from an account with **`write`** (or higher) repo access.
- **Approval bridge (missing today):** Headless reviewers run read-only with no `gh` credentials (see [NN Working with Other Agents\_\_hld](./working-with-other-agents__hld.md)), so a reviewer's `APPROVE` verdict never becomes a GitHub approval on its own. Until a trusted CPC step outside the sandbox posts `gh pr review` under the reviewer account's token, Ned (or an interactive, non-sandboxed reviewer session under its own account) posts the approval by hand.

## 2. Accounts, Hosts & Planned Repo Access (`nedsnodes/NN` & `nedsnodes/nn-gdocs`)

*Provisioning status (2026-12-04): On* *`nedsnodes/NN`* *and* *`nedsnodes/nn-gdocs`**, only* *`nedlern`* *is currently added as a repo collaborator. The accounts below are planned/unprovisioned on* *`NN`* *until multi-agent branches start. (Old v1* *`ned-git-gatekeeper`* */* *`main-gatekeeper`* *was dropped per Ned's ruling—**`nn-main-merge-restriction`* *already restricts* *`main`* *updates to* *`ned-review-merge`* *+* *`nedlern`**.)*

| **GitHub Account** | **Host / Tool** | **Planned Repo Role** | **Token Scopes & Allowed Actions** | **Assigned Named Agents** |
| --- | --- | --- | --- | --- |
| `mac-agy` *(Day-1 prerequisite to create)* | Mac (`agy`) | `write` | Topic branches (`Contents: write`), PR creation & reviews (`Pull requests: write`), `Workflows: no access`; blocked from `main` by ruleset | `agy-expert` |
| `mac-claude` | Mac (`claude`) | `write` | Topic branches (`Contents: write`), PR creation & cross-account PR reviews (`Pull requests: write`), `Workflows: no access`; blocked from `main` by ruleset | `mac-expert`, Mac-side Claude reviewers |
| `mac-codex` | Mac (`codex`) | `write` *(so its approvals count; review-only runs are limited by PAT scopes)* | Ad-hoc Mac-side Codex PR reviews (`Pull requests: write`, `Contents: read`) or topic-branch work; blocked from `main` by ruleset | Ad-hoc Mac Codex runs (non-resident) |
| `ned-review-merge` | `ned-box` (automation) | `maintain` *(sole member of* *`nn-mergers`* *bypass team on* *`nn-main-merge-restriction`**)* | Executes approved squash-merges to `main` after cross-account review + green checks; `Workflows: no access` | `code-merge-expert` |
| `nedlern` | Human (Ned) | `admin` (org owner) | Full repo, org, ruleset, and workflow administration | Human owner |
| `ubuntu-claude` | `ned-box` (`claude`) | `write` | Topic branches (`Contents: write`), PR creation/updates (`Pull requests: write`), `Workflows: no access`; blocked from `main` by ruleset | All `ned-box` Claude Experts & Guides (`agent-ops-expert`, `documentation-expert`, `nn-setup-expert`, `security-expert`, `tools-expert`, `ux-expert`, etc.) |
| `ubuntu-codex` | `ned-box` (`codex`) | `write` *(so its approvals count; review-only runs are limited by PAT scopes)* | Cross-family PR reviews (`Pull requests: write`, `Contents: read`) on `ubuntu-claude` PRs, plus Codex topic-branch work | `codex-expert` and `ned-box` Codex reviewers |

## 3. Credential Setup, `gh auth setup-git` & Token Policy

- **HTTPS remote + Git credential helper (mandatory):** `GH_TOKEN` controls `git push` **only** when the repo remote uses **HTTPS** (`https://github.com/nedsnodes/NN.git`, not SSH) **and** `gh auth setup-git` has been run once on the machine so Git delegates auth to `gh auth git-credential`. Without `gh auth setup-git`, `git push` silently ignores `GH_TOKEN` and can fall back to cached `nedlern` credentials.
- **Token storage & injection convention:** Store each agent's fine-grained PAT in `~/.config/nn-github/<github-account>.token` (`chmod 700 ~/.config/nn-github` and `chmod 600` on every token file). Agent launcher scripts inject `GH_TOKEN="$(cat ~/.config/nn-github/<account>.token)"` into the agent process environment—never store agent tokens in `~/.zshrc` or inside Git repos.
- **Verify active identity before pushing/reviewing:** Run `GH_TOKEN=... gh api user --jq .login` and verify `git remote -v` shows `https://github.com/...` before an agent pushes or posts a PR review.
- **PAT policy notes:**
  - *GitHub platform default (confirmed):* Fine-grained PATs have a maximum lifetime of 366 days.
  - *Inherited v1 org policy (verify on* *`nedsnodes`* *org settings before provisioning new agent tokens):* Restrict classic PAT lifetimes to ≤ 366 days and require org owner (`nedlern`) approval for fine-grained PATs targeting org repos.

## 4. Day-1 Prerequisite: `mac-agy` GitHub Account

Today `agy` pushes and opens PRs under Ned's own `gh` session (`nedlern`). GitHub blocks approving your own PR, so once `nn-main-review-required` is on, Ned cannot approve `agy`'s PRs. Create `mac-agy` (repo role `write`, same PAT scopes as `mac-claude`) before enabling required reviews. `agy` runs only on the Mac today; add `ubuntu-agy` only if `agy` is later installed on `ned-box`.
