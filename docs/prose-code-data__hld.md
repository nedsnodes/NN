# NN Prose vs. Code: PR, Review, Test & Merge

**Index:** [NN Home](./README.md) (this doc exports to docs/prose-code-data\_\_hld.md) · Owner: documentation-manager · Status: #placeholder · #edit · #last-edit: 2026-12-08 · #last-fast-review: pending · #last-full-review: pending Related: [NN Google Docs\_\_runbook](./google-docs__runbook.md) · [NN Code Review\_\_runbook](./code-review__runbook.md) · [NN Prose Review\_\_runbook](./prose-review__runbook.md) · [NN Directory Structure](./directory-structure.md) · [NN File Subtypes\_\_glossary](./file-subtypes__glossary.md)

---

## Core Idea

NN divides every artifact into three text-kinds (see text-kind in [NN Glossary](./glossary.md)): prose (human- and agent-facing docs, glossaries, playbooks), code (Python modules, hooks, scripts, executable prompts), and data (configs, schemas, state-machine graphs, test fixtures, metrics, logs, and local runtime state). Each kind has a different risk profile, storage home, and review/verification bar, so they do not share one heavy PR/test/merge pipeline.

## Three Kinds: Prose, Code, and Data

| **Dimension** | **Prose / Docs Track** | **Code / Prompts Track** | **Data Track (Versioned vs. Runtime)** |
| --- | --- | --- | --- |
| **Approval & landing** | Human resolves comments/suggestions in Google Docs → export to `NN/docs/` (or repo-root `README.md` / `AGENTS.md`), rewrite **both clickable links and any literal Google Doc URLs** to relative `./<file>.md` links inside `docs/` (or `docs/<file>.md` from repo-root files) using the paths in [NN Home](./README.md), grep for `docs.google.com`, and land via lightweight docs PR | Cross-family reviewer sign-off for non-trivial PRs (fast single-model review for trivial/obvious fixes) + green tests → squash-merge to `main` | Versioned data (schemas, configs, state graphs, sanitized fixtures): reviewed PR + green tests → squash-merge to main. Runtime/local data (logs, transcripts, tokens, caches): never committed to public Git. |
| **Review process** | Fast or full cross-family cold-read via [NN Prose Review\_\_runbook](./prose-review__runbook.md) | Two-stage code review via [NN Code Review\_\_runbook](./code-review__runbook.md) | Versioned data changes follow [NN Code Review\_\_runbook](./code-review__runbook.md) alongside their reader/schema tests; runtime data is validated fail-closed by the tool that reads or writes it. |
| **Testing / verification** | Link check, grep for leftover `docs.google.com` URLs, Markdown export sanity, no personal PII/secrets (and never export Google Docs comment threads to public Git) | Automated `uv run pytest` (unit/integration + error-path tests; `*__canary_test.py` explicit opt-in), `uv run ruff check .`, E2E smoke test, privacy grep | Schema/JSON validation, round-trip fixture tests via uv run pytest, and privacy grep (zero personal emails, local host paths, private Drive IDs, or tokens in committed fixtures). |
| **Where drafting & review happen** | Live Google Docs (human + `agy` + `codex` + `claude` via Suggested Edits & anchored comments) | Git topic branch + PR in [nedsnodes/NN](https://github.com/nedsnodes/NN) | Versioned data: Git topic branch + PR in [nedsnodes/NN](https://github.com/nedsnodes/NN) alongside the code that consumes it. Runtime/working data: local host (\~/.local/state/, \~/.config/, git-ignored) or Drive-only working docs. |

## Boundary Rule: Prose, Code, and Data

- **Prose track:** Human-facing docs, overviews, playbooks, and early-stage design/rule drafts before they are turned into code or CPC.
- **Code track:** Anything parsed or executed by programs or agents at runtime—Python modules, JSON state-machine definitions, `<node>__prompt.md` files (see [NN File Subtypes\_\_glossary](./file-subtypes__glossary.md)), `AGENTS.md` / `SKILL.md` once committed to Git, pre-tool hooks ([NN Python Tooling & Pre-Tool Hooks](./python-tooling-and-pre-tool-hooks.md)), schemas, and machine-checked contracts.
- Data split (versioned vs. runtime): Versioned data consumed by code or tests (configs, JSON/YAML schemas, state-machine definitions, sanitized test fixtures, golden files) lives in Git and follows the Code track (reviewed PR + schema/fixture tests + privacy grep). Ephemeral or host-specific runtime data (logs, session transcripts, caches, OAuth tokens, Drive-only working state) stays local (\~/.local/state/nn-agents/, \~/.config/nedsnodes/, git-ignored) or in Drive-only working docs and never enters public Git; tools validate it fail-closed on read.
- Designs, contracts & mixed text (default rule): Early design exploration stays on the Prose track (Google Docs) until settled; once a design becomes a contract consumed by code or tests (or committed beside code in Git), changes follow the Code track. Per text-kind in [NN Glossary](./glossary.md), quoted spans keep their own kind (a command quoted in prose is code; an English message inside code is prose), and mixed artifacts follow the stricter track once parsed by code.

## Open Questions (To Settle Later)

- **Automated merge gate (****`#open-question`****):** When should code-merge-expert (using ned-review-merge) automate approved squash-merges and the trusted approval-posting CPC bridge once the repo has multiple active branches?
- **Docs-to-Git publish trigger (****`#open-question`****):** Should exporting settled Google Docs into `NN/docs/` (and rewriting Google Doc URLs to relative `./<file>.md` / `docs/<file>.md` links) stay a manual CLI step for now, or become a small publish node once docs stabilize?
