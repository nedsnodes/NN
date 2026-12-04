# NN Prose vs. Code: PR, Review, Test & Merge

**Index:** [NN Home](./README.md) *(exports to `docs/README.md` in Git)* · **Status:** Active draft · **Related:** [NN How to Do a Code Review](./how-to-code-review.md) · [NN How to Do a Prose Review](./how-to-prose-review.md) · [NN directory structure](./directory-structure.md)

---

## Core Idea

Human-facing prose (architecture docs, overviews, glossary, playbooks) and executable artifacts (Python code, state machines, hooks, prompts read by code) have very different risk profiles and should not share the same heavy PR/test/merge machinery.

## Two Tracks

| Dimension | Prose / Docs Track | Code / Prompts Track |
| :---- | :---- | :---- |
| **Where drafting & review happen** | Live Google Docs (human + `agy` + `codex` + `claude` via Suggested Edits & anchored comments) | Git topic branch + PR in [nedsnodes/NN](https://github.com/nedsnodes/NN) |
| **Review process** | Fast or full cross-family cold-read via [NN How to Do a Prose Review](./how-to-prose-review.md) | Two-stage code review via [NN How to Do a Code Review](./how-to-code-review.md) |
| **Testing / verification** | Link check, Markdown export sanity, no personal PII/secrets | Automated `pytest` (including error-path tests), `ruff` lint, E2E smoke test, privacy grep |
| **Approval & landing** | Human resolves comments/suggestions in Google Docs → export to `NN/docs/` (rewriting live Google Doc URLs to relative `./<file>.md` links inside `docs/`, or `docs/<file>.md` from repo-root files like `AGENTS.md`, using the paths in [NN Home](./README.md) so private Drive IDs are never committed to public Git) via lightweight docs PR | Cross-family reviewer sign-off for non-trivial PRs (fast single-model review for trivial/obvious fixes) + green tests → squash-merge to `main` |

## Boundary Rule: Prose vs. Code

- **Prose track:** Human-facing docs, overviews, playbooks, and early-stage design/rule drafts before they are turned into code or CPC.
- **Code track:** Anything parsed or executed by programs or agents at runtime—Python modules, JSON state-machine definitions, `<node>__prompt.md` files, `AGENTS.md` / `SKILL.md` once committed to Git, hooks, schemas, and machine-checked contracts.
- **Designs & contracts (default rule):** Early design exploration stays on the Prose track (Google Docs) until settled; once a design becomes a **contract** consumed by code or tests (or committed beside code in Git), changes follow the Code track.

## Open Questions (To Settle Later)

- **Docs-to-Git publish trigger:** Should exporting settled Google Docs into `NN/docs/` (and rewriting Google Doc URLs to relative `./<file>.md` / `docs/<file>.md` links) stay a manual CLI step for now, or become a small publish node once docs stabilize?
- **Automated merge gate:** Which parts of old NedsNodes's merge-lane automation should return as NN 2.0 state-machine nodes once the repo has multiple active branches?
