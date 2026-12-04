# NN Home (Docs Index)

**Purpose:** Navigation home page for **NedsNodes 2.0 (NN)** working docs in Google Drive (exports to `docs/README.md` in [nedsnodes/NN](https://github.com/nedsnodes/NN)). Every NN doc links back to `NN Home` at the top (or `NN Home › <Subsystem Home>` once subsystems add their own indexes).
**Repositories:** [nedsnodes/NN](https://github.com/nedsnodes/NN) (main SDLC repo) · [nedsnodes/nn-gdocs](https://github.com/nedsnodes/nn-gdocs) (Google Docs CLI/MCP tool) · [nedsnodes/nedsnodes](https://github.com/nedsnodes/nedsnodes) (predecessor reference repo)

---

## Start Here

| Document | Git Export Path (`~/NN/docs/`) | Purpose | Status |
| :---- | :---- | :---- | :---- |
| [What is NedsNodes (NN)](../README.md) | `../README.md` *(repo root)* | **Read first:** SDLC 2.0 overview (`AI + BI/CPC + CI + HI`) and why NN rebuilds SDLC as modular state machines | Active draft |
| [NN Setup Checklist](./setup-checklist.md) | `setup-checklist.md` | Human-only upfront choices, repo + OAuth/MCP bootstrap flow, and sharp gotchas (links to `nedsnodes/nn-gdocs`) | Active draft |
| [NN Glossary](./glossary.md) | `glossary.md` | Canonical NN 2.0 terms (CPC, nodes, `$states`, cold-read, guard rules) with links to full old-repo glossaries | Starter draft |
| [NN AGENTS.md (Draft)](../AGENTS.md) | `../AGENTS.md` *(repo root)* | Concise standing agent rules destined for `~/NN/AGENTS.md` (shrinks as hooks/tests take over) | Starter draft |

## Core Architecture & Naming

| Document | Git Export Path (`~/NN/docs/`) | Purpose | Status |
| :---- | :---- | :---- | :---- |
| [NN directory structure](./directory-structure.md) | `directory-structure.md` | Checkout layout (`~/NN`, `~/NN-worktrees/`), Python `src/` layout, state-machine node layout, and name-structure notes | Active draft |
| [NN Naming Rules](./naming-rules.md) | `naming-rules.md` | Provisional prose spec for global grep/glob-unique names (files, dirs, symbols, branches, PRs, `__subtypes`, `$states`, `#tags`) | Active draft |
| [NN Long-Lived Agent Names (Roster)](./named-agents-roster.md) | `named-agents-roster.md` | Mutable roster of long-lived agent names, permanent worktree folders, display names, and old-fleet candidates | Active draft |

## Reviews, Workflows & Multi-Agent Operations

| Document | Git Export Path (`~/NN/docs/`) | Purpose | Status |
| :---- | :---- | :---- | :---- |
| [NN Prose vs Code PR, Review, Test & Merge](./prose-vs-code-workflow.md) | `prose-vs-code-workflow.md` | Lightweight Google-Docs-to-`docs/` prose track vs. Git PR/test/merge code track | Active draft |
| [NN How to Do a Code Review](./how-to-code-review.md) | `how-to-code-review.md` | Two-stage funnel (Fast → Full cross-family), model picks, 3-round clean rewrite rule, and prompt calibration | Starter draft |
| [NN How to Do a Prose Review](./how-to-prose-review.md) | `how-to-prose-review.md` | Fast vs. full cross-family cold-reads, two-step live `nn-gdocs` hybrid, and 3-round clean rewrite rule | Starter draft |
| [NN Calling Other Agents](./calling-other-agents.md) | `calling-other-agents.md` | Persistent subagent calls, opening-brief cold-read rule, and Codex/Antigravity/Claude headless gotchas | Active draft |

## Planned Docs (Not Yet Created)

- **NN Named Agents Overview (`nn-named-agents__overview.md`)** — Lifecycle procedures for adding, renaming, and retiring named agents (referenced from [NN directory structure](./directory-structure.md)).
- **NN Machine Setup (Mac & `ned-box`)** — Updated dual-machine setup replacing old [nedsnodes-mac-and-ned-box-machine-setup.md](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-mac-and-ned-box-machine-setup.md).
