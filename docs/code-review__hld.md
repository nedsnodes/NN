Index: [NN Home](./README.md) (this doc exports to docs/code-review\_\_hld.md) · Owner: code-review-manager · Status: #placeholder · #edit · #last-edit: 2026-12-08 · #last-fast-review: pending · #last-full-review: pending Builds: NN's code review system (two-stage cross-family review funnel, read-only verification loop, guard-rule triage, separation-of-duties approval) Runbooks: [NN Code Review\_\_runbook](./code-review__runbook.md) Related: [NN Prose Code Data\_\_hld](./prose-code-data__hld.md) · [NN Working with Other Agents\_\_hld](./working-with-other-agents__hld.md) · [NN GitHub Identities & Permissions](./github-identities-and-permissions.md) · [NN Root Cause](./root-cause.md) · [NN Tool Writing\_\_runbook](./tool-writing__runbook.md) · [NN Glossary](./glossary.md)

---

## 1. Purpose

NN separates authoring from reviewing so bugs, security flaws, privacy leaks, and missing error-path tests are caught before code lands on main. Reviewers stay read-only and never edit the branch; the PR author applies fixes in new commits on top of the frozen head (never force-pushing) so every review round remains auditable.

## 2. Two-Stage Cross-Family Funnel

Handing a rough PR directly to multiple deep reviewers wastes turns on surface noise and leaves patchwork behind. NN reviews run in two stages:

| **Stage** | **When Used** | **Reviewers** | **Goal** |
| --- | --- | --- | --- |
| Stage 1 — Fast Pass | Every PR before Stage 2; sufficient alone for trivial/obvious fixes | Single workhorse: gemini-4-neon-high (or gemini-4-neon-xhigh on tricky code) | Clear obvious bugs, lint/test gaps, and privacy issues quickly |
| Stage 2 — Full Cross-Family Pass | Every non-trivial PR once Stage 1 is clean and tests pass | Two independent model families in parallel: Google (gemini-4-neon-xhigh) + OpenAI (gpt-6.2-sol --effort xhigh), plus optional 3rd family Claude Opus on high-stakes code | Surface distinct blind spots across model families |

## 3. Core Design Rules

- **Separation of duties (Rung 1):** Main requires an approving GitHub review from a distinct account with write access; authors cannot approve their own PRs. See [NN GitHub Identities & Permissions](./github-identities-and-permissions.md).
- **Guard-rule triage (****`#paranoia`****):** Every suggested check, guard, validation, retry, or fallback is judged by the 2-condition guard rule in [NN Glossary](./glossary.md). Fix every real bug; decline speculative guards with `#paranoia` naming the failing condition. Silence is never golden: never accept code that hides corrupt or missing inputs behind silent empty fallbacks.
- **Root-cause default:** Defect fixes remove the underlying cause (`#root-cause`) rather than patching symptoms; see [NN Root Cause](./root-cause.md) and [NN Tags\_\_glossary](./tags__glossary.md).
- **3-round clean rewrite:** After about 3 substantive review rounds on a module, commission a fresh agent to rewrite it cleanly from the settled spec and tests, then re-test and re-review (see 3-round-rewrite rule in [NN Glossary](./glossary.md)).
- **Automation path:** Today the review loop runs manually via [NN Code Review\_\_runbook](./code-review__runbook.md); once wrapper scripts move into nedsnodes/NN, the parallel fan-out, consolidation, and incremental re-verification steps become a reusable CPC node/skill.

## 4. Runbooks

| **Runbook** | **Task** |
| --- | --- |
| [NN Code Review\_\_runbook](./code-review__runbook.md) | Step-by-step procedure for pre-flighting, reviewing, triaging, and approving a PR |
