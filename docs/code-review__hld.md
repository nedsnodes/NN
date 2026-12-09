Index: [NN Home](./README.md) (this doc exports to docs/code-review\_\_hld.md) · Owner: code-review-manager · Status: #placeholder · #edit · #last-edit: 2026-12-08 · #last-fast-review: pending · #last-full-review: pending Builds: NN's code review system (mini-agent first review, risk tiers, one cross-family reviewer by default, guard-rule triage, separation-of-duties approval) Runbooks: [NN Code Review\_\_runbook](./code-review__runbook.md) Related: [NN Prose Code Data\_\_hld](./prose-code-data__hld.md) · [NN Working with Other Agents\_\_hld](./working-with-other-agents__hld.md) · [NN GitHub Identities & Permissions](./github-identities-and-permissions.md) · [NN Root Cause](./root-cause.md) · [NN Tool Writing\_\_runbook](./tool-writing__runbook.md) · [NN Glossary](./glossary.md)

---

## 1. Purpose

NN separates authoring from reviewing so bugs, security flaws, privacy leaks, and missing error-path tests are caught before code lands on main. Reviewers stay read-only and never edit the branch; the PR author applies fixes in new commits on top of the frozen head (never force-pushing) so every review round remains auditable.

Review must stay proportional to risk. NN expects thousands of PRs (perhaps 20,000 over 1,000 days), and the predecessor project stalled when deep, repeated cross-checking made the review queue grow faster than it drained. So every PR gets one cheap first review and one cross-family reviewer, and only PRs that can break the merge gate or leak secrets get two.

## 2. First Review and Review Tiers

First review: every PR's first review is the code\_review mini-agent, run by its author with pull\_request\_mini\_agent\_review (uv run python -m nn.pull\_requests.pull\_request\_mini\_agent\_review NUMBER --gdocs-account ACCOUNT). It reads the whole repo at the PR's head, with the base branch's recipe as its standing context, and posts a GitHub COMMENT review, for about $0.20 and 20 seconds a run. A COMMENT never counts toward the merge gate, so the mini-agent can't approve a PR; it clears obvious bugs and test gaps before a costlier reviewer spends turns on them. When it requests changes, the tool tells the branch's owner agent on the scratchpad; the author fixes in a new commit and runs it again (a rerun on an already-reviewed head does nothing). A diff over 200 KB isn't reviewed this way and goes straight to the Full tier.

Tiers: the author picks the tier from the changed files; the first that matches wins.

Full tier: the PR touches the merge gate or secrets: .github/, rulesets, src/nn/pull\_requests/pull\_request\_merge/, code that reads or passes tokens, or code that deletes, force-pushes or rewrites history. Reviewers: the mini-agent, then Codex (code) and agy (docs and tests) in parallel; both must approve. Ned's hard stops still apply to gate changes.

Light tier: a docs-only export PR (every file under docs/, written by a docs export, so its content was already reviewed in Drive), or a diff of at most 30 changed lines that adds no new branch of logic (a typo, a config value, a one-line fix with its test). Reviewers: the mini-agent, then one cross-family reviewer in a single pass over the inline diff, with no tools. For an export PR that pass checks only privacy: no personal emails, local paths, private Drive IDs or secrets.

Standard tier: everything else. Reviewers: the mini-agent, then one cross-family reviewer: Codex when the PR is mostly code, agy when it is mostly docs or tests. Until Codex can approve on ned-box (§3, open question), that one reviewer is agy, and Codex reviews only Full-tier PRs.

In short:

| **Stage** | **When Used** | **Reviewers** | **Goal** |
| --- | --- | --- | --- |
| Stage 1 — First Review | Every PR, by its author | code\_review mini-agent (claude-sonnet-5-5) via pull\_request\_mini\_agent\_review; posts a COMMENT, never gates | Clear obvious bugs, test gaps and privacy issues cheaply |
| Stage 2 — Cross-Family Review | Every PR once Stage 1 is clean; depth by tier | One reviewer from another family (Codex for code, agy for docs and tests); Full tier: both | Catch what one model family misses; approve on GitHub |

## 3. Core Design Rules

- **One cross-family reviewer is the default. A second deep reviewer is for the Full tier only, because each extra reviewer adds a round of findings to triage on every PR at projected volume.**
- **Re-review the fix, not the PR: a second round reads only the diff since the reviewed commit (git diff PREV\_SHA..HEAD) plus the author's fix and decline notes.**
- **Minor findings never block: a reviewer with only minor findings approves (APPROVE WITH MINOR NOTES), and the author fixes them in the same PR only if it is cheap.**
- **Separation of duties (Rung 1):** Main requires an approving GitHub review from a distinct account with write access; authors cannot approve their own PRs. See [NN GitHub Identities & Permissions](./github-identities-and-permissions.md).
- **Guard-rule triage (`#paranoia`):** Every suggested check, guard, validation, retry, or fallback is judged by the 2-condition guard rule in [NN Glossary](./glossary.md). Fix every real bug; decline speculative guards with `#paranoia` naming the failing condition. Silence is never golden: never accept code that hides corrupt or missing inputs behind silent empty fallbacks.
- **Root-cause default:** Defect fixes remove the underlying cause (`#root-cause`) rather than patching symptoms; see [NN Root Cause](./root-cause.md) and [NN Tags\_\_glossary](./tags__glossary.md).
- **3-round clean rewrite:** After about 3 substantive review rounds on a module, commission a fresh agent to rewrite it cleanly from the settled spec and tests, then re-test and re-review (see 3-round-rewrite rule in [NN Glossary](./glossary.md)).
- Measuring: pull\_request\_mini\_agent\_review appends one JSON line per run (PR, commit, verdict, cost, time, tokens, finding counts) to \~/.local/state/nn-agents/code-review/pull\_request\_mini\_agent\_review.jsonl on the machine it ran on, for efficiency-manager. Cross-family review cost and per-PR turnaround are not logged yet.
- Open question (needs Ned, because tokens are his call): no Codex account has a GitHub token on ned-box, so a Codex verdict can't become a GitHub approval there. Until one does, agy (as ubuntu-claude) is the one cross-family reviewer in the Light and Standard tiers, and Codex reviews only Full-tier PRs, alongside agy, which posts the approval. Recommendation: give ubuntu-codex a write-access token on ned-box so Codex approves code PRs under its own account.
- Automation path: the cross-family stage runs manually via [NN Code Review\_\_runbook](./code-review__runbook.md); once wrapper scripts move into nedsnodes/NN, the parallel fan-out, consolidation, and incremental re-verification steps become a reusable meta-tool node/skill.

## 4. Runbooks

| **Runbook** | **Task** |
| --- | --- |
| [NN Code Review\_\_runbook](./code-review__runbook.md) | Step-by-step procedure for pre-flighting, reviewing, triaging, and approving a PR |
