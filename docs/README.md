**Owner: documentation-expert · Status: #live · #suggest**

**Exports to:** `docs/README.md` in nedsnodes/NN.

---

**Summary:** This is the home page of the NN project. It lists all the top level NN documents.

**Repositories:** [nedsnodes/NN](https://github.com/nedsnodes/NN) (main repo) · [nedsnodes/nn-gdocs](https://github.com/nedsnodes/nn-gdocs) (Google Docs CLI/MCP tool) · [nedsnodes/nedsnodes](https://github.com/nedsnodes/nedsnodes) (obsolete reference repo)

Project Icon. [Balloons.PNG](https://drive.google.com/file/d/11jZaKM5twYahpZaIPjrxIOrJyit4bMUh/view?pli=1)

How the doc system works (the doc graph, page titles and headers, statuses, and review tracking): [NN Documentation\_\_hld](./documentation__hld.md). Status and review tags are defined in [NN Tags\_\_glossary](./tags__glossary.md).

The documentation system is intended to be a complete information architecture, designed to be agent friendly, and primarily agent maintained, more code like than a traditional IA. For instance the system should be somewhat recursive, if that overviews may contain sections, which may link to their own overviews, or if narrowly focused, a specific document subtype (other than overviews.

---

## Start Here

| **Document** | **Summary** |
| --- | --- |
| NN User Tasks (Drive only) | The user's digest:  A list of the documents the user needs to review suggestions on, plus any other items the system needs the user input on.  what agents did and the few things that need them (hard stops, things only they can do). Kept by nn-leader. See [NN User Tasks\_\_runbook](./user-tasks__runbook.md). Drive-only: left out of the Git export. |
| [What is NedsNodes (NN)](../README.md) | SDLC 2.0 overview (AI + BI/CPC + CI + HI) and why NN rebuilds SDLC as modular state machines |
| [NN AGENTS.md](../AGENTS.md) | Concise standing agent rules destined for \~/NN/AGENTS.md (shrinks as ruff/CI take over) |
| [NN Glossary](./glossary.md) | Canonical NN 2.0 terms (meta-tools, CPC, nodes, $states, cold-read, guard rules, hack) |
| [NN Goals](./goals.md) | One-page agent summary of NN's goals and principles; read it first |

## Core Architecture & Naming

| **Document** | **Summary** |
| --- | --- |
| [NN Agents Roster](./named-agents-roster.md) | Mutable roster of long-lived named agents, areas of responsibility, and GitHub identities |
| [NN Citations](./citations.md) | How to cite GHIs, PRs, commits, files, docs and rulings so a reader can find them in one step |
| [NN Directory Structure](./directory-structure.md) | Checkout layout (\~/NN, \~/NN-worktrees/), src/nn/\<system\>/\<node\>/ package layout, co-located tests |
| [NN File Subtypes\_\_glossary](./file-subtypes__glossary.md) | Canonical \_\_\<subtype\> suffixes for Python, meta-tool, and Markdown files, or anything that can be enhanced with a path scoped rule or by being easily GLOB’d. |
| [NN Glossary\_\_hld](./glossary__hld.md) | Why and how NN builds its glossaries: single-definition rule, which glossary a term goes in, entry format |
| [NN Naming Rules](./naming-rules.md) | Global grep/glob-unique naming rules (files, dirs, symbols, branches, PRs, \_\_subtypes, $states, #tags, GHIs) |
| [NN Tags\_\_glossary](./tags__glossary.md) | Lowercase #kebab-case tag syntax, JSON stripping rules, and core NN 2.0 tags |
| [NN Weak Names](./weak-names.md) | Log of ambiguous or conflicting names to batch-clean later |

## Reviews, Workflows & Multi-Agent Operations

| **Document** | **Summary** |
| --- | --- |
| [**NN Agent Instructions**](./agent-instructions.md) | **Where each kind of agent instruction belongs (AGENTS.md, prompts, \_\_instructions.md, task files) and when to use it; moving rules out of harness memory into docs, skills and hooks:** [**NN Agent Memory\_\_hld**](./agent-memory__hld.md) |
| [NN Code Review\_\_hld](./code-review__hld.md) | Design of NN's code review system: two-stage cross-family funnel, separation of duties, #paranoia triage, and 3-round rewrite rule |
| [NN Code Review\_\_runbook](./code-review__runbook.md) | Step-by-step PR review runbook: pre-flight, Stage 1/2 funnel, brief checklist, #paranoia triage, incremental verification, and approval |
| [NN Documentation\_\_hld](./documentation__hld.md) | Design of the doc system: doc graph, page titles, headers, statuses, and review tracking |
| [NN Google Docs\_\_runbook](./google-docs__runbook.md) | Page-editor rules: #edit vs. #suggest pages, clickable links, Pageless + wide tables, suggestion hygiene, cold-read before review; batch bridge design in [NN Google Docs Content Bridge\_\_hld](./google-docs-content-bridge__hld.md) |
| [NN Named Agent Lifecycle\_\_hld](./named-agent-lifecycle__hld.md) | #placeholder lifecycle, canonical worktree naming (mac-2-expert -\> \~/NN-worktrees/mac-2), per-task topic branches; the shared task list named agents pick from, and the cost-benefit gate each task passes: [NN Agent Tasks\_\_hld](./agent-tasks__hld.md) |
| [NN Prose Code Data\_\_hld](./prose-code-data__hld.md) | How NN handles prose, code, and data: Google-Docs-to-docs/ prose track, Git PR/test/merge code track, and versioned vs. runtime data boundaries |
| [NN Prose Review\_\_runbook](./prose-review__runbook.md) | Prose review runbook: fast vs. full cross-family cold-reads, copy-paste commands/prompt template, warm-start, two-step live hybrid, and 3-round rewrite rule |
| [NN Root Cause](./root-cause.md) | What a root cause is, how to find one, and how root-cause fixes, point fixes, workarounds and hacks differ |
| [NN Warm-Start Cold Readers](./warm-start-cold-readers.md) | Zero-context vs onboarded cold readers, and warm-starting them without leakage: design, experiments and measured results |
| [NN Working with Other Agents\_\_hld](./working-with-other-agents__hld.md) | Calling subagents/CLIs (headless prompts, cold-read briefs), async peer coordination (scratchpad watch/entry-post), and Codex/Antigravity/Claude gotchas |

## Setup & Tooling

| **Document** | **Summary** |
| --- | --- |
| [github\_accounts\_and\_tokens\_\_hld](./github-accounts-and-tokens__hld.md) | Which GitHub identity each agent and tool uses, what each may do, the two main rulesets, and where credentials live on each machine |
| [NN Machine Setup (Mac & ned-box)](./machine-setup.md) | Dual-machine topology (Mac + ned-box), canonical paths, per-worktree .venv/, bootstrap order, what the user chooses first, and Google setup mistakes to avoid |
| [NN Browser Use\_\_runbook](./browser-use__runbook.md) | How agents use a browser: Brave on the Mac (not the default browser), the Claude extension on Claude Code's account, and sign-ins left to the user |
| [NN Python Tooling & Pre-Tool Hooks](./python-tooling-and-pre-tool-hooks.md) | uv workflow commands, pyproject.toml (--import-mode=importlib), ruff TID251 + CI enforcement; where each kind of test runs (CI, ned-box batch jobs, canaries): [NN Test Systems\_\_hld](./test-systems__hld.md) |
| [NN Skills List](./skills-list.md) | The /skills NN needs, what each does, and its status |
| [NN Tool Writing\_\_runbook](./tool-writing__runbook.md) | How to write an NN tool or meta-tool: one entry point, JSON output and exit codes, messages to agents, dry-runs, guards, secrets and tests |
| [NN Tools List](./tools-list.md) | The programs, hooks and wrappers NN has or needs, with status and owner; the generic meta-tool runner, the meta-tools to build and the pilot that decides: [NN Meta-Tools\_\_hld](./meta-tools__hld.md) |
