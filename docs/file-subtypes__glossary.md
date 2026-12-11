**Index:** [NN Home](./README.md) *(exports to `docs/file-subtypes__glossary.md` in Git)* · `Owner: documentation-manager` · Status: #live · #edit · #last-edit: 2026-12-10 · #last-fast-review: 2026-12-04 · `#last-full-review`: 2026-12-04 **Related:** [NN Glossary\_\_hld](./glossary__hld.md) · [NN Naming Rules](./naming-rules.md) · [NN Glossary](./glossary.md) · [NN Tags\_\_glossary](./tags__glossary.md) · [NN Python Tooling & Pre-Tool Hooks](./python-tooling-and-pre-tool-hooks.md)

---

## Core Rule

Use a **double underscore (`__`)** to mark a file's mechanical subtype so `grep`, `glob`, and pre-tool hooks can classify files reliably across `nedsnodes/NN`.

- **Casing rule:** Python modules and node artifacts use `snake_case` stems (`<node_name>__<subtype>.py`, `<node_name>__prompt.md`); standalone human-facing Markdown docs use `kebab-case` stems (`<doc-name>__<subtype>.md`).
- **Pytest discovery boundary:** Both `*__test.py` and `*__canary_test.py` match pytest's default `*_test.py` pattern. Default `uv run pytest` runs unit and integration `*__test.py` files while **excluding `*__canary_test.py`** via `pyproject.toml` (`addopts = ["--ignore-glob=*__canary_test.py"]`). Run canary tests explicitly with `uv run pytest -o addopts="--import-mode=importlib" <path>__canary_test.py`.

## 1. Python File Subtypes

| **Subtype Suffix** | **Purpose** | **Example** |
| --- | --- | --- |
| `__canary_test.py` | Contract test running a real external program/API (e.g., real `git` or `gh` subprocess); excluded from default `uv run pytest` and invoked explicitly | `git_merge__canary_test.py` |
| `__cli.py` | Command-line entrypoint (`argparse` / `uv run python -m ...`) | `nn_gdocs__cli.py` |
| `__hack.py` | Intentional best-effort component (not a workaround; see hack in NN Glossary) isolated in its own file—no non-`__hack` file may contain hack code. Must meet the hack conditions defined in [NN Glossary](./glossary.md) (the only definition of those conditions) | `smb_lock__hack.py` |
| `__main__.py` | Python standard package entrypoint (`python -m <pkg>`); double underscores on both sides (Python built-in exception to NN `__<subtype>`) | `nn_gdocs/__main__.py` |
| `__mini_agent_recipe.json` | A mini-agent's recipe: its kind, its default model, the ordered files its context-pack is built from, the Claude Code built-in tools it may use without asking, and its timeout in seconds; read by mini\_agent\_start (see NN Mini-Agent\_\_hld) | `code_review__mini_agent_recipe.json` |
| `__shared.py` | Shared helper library imported by sibling modules inside the same subsystem | `review_loop__shared.py` |
| `__test.py` | Unit or integration test file co-located beside its node under src/nn/\<system\>/\<node\>/ and discovered by default uv run pytest (testpaths = \["src"\], --import-mode=importlib; top-level tests/ is reserved for tests that don't fit in one system) | `doc_id_validator__test.py` |

## 2. Meta-Tool & Agent Artifact Subtypes

| **Subtype Suffix** | **Purpose** | **Example** |
| --- | --- | --- |
| `__instructions.md` | Standing role instructions loaded for a named agent (see [NN Named Agents Roster](./named-agents-roster.md)) | `pr-reviewer__instructions.md` |
| `__checkpoint` | A named agent's checkpoint doc: its saved state, which it rewrites to save a checkpoint and reads first on every start, whether after a wake, a hand-off or a crash. A Google Doc in Drive only, never exported to Git; named\_agent\_create creates it (see NN Project and Agent State\_\_hld §3) | `NN nn-leader__checkpoint` |
| `__prompt.md` | Prompt text that code reads at runtime: a mini-agent step's prompt, or a named agent's or expert's prompt text, such as a first prompt or a system prompt. Its master is a Google Doc (Code track in [NN Prose Code Data\_\_hld](./prose-code-data__hld.md)) | `pr_reviewer__prompt.md` |
| `__schema.json` | JSON Schema validating structured input/output of a meta-tool node (node output states like `$pass`/`$fail` are serialized without `$` in JSON—see [NN Glossary](./glossary.md)) | `pr_reviewer__schema.json` |
| `__state_machine.json` | Executable JSON state-machine definition wiring typed Python nodes and mini-agent prompts | `code_review__state_machine.json` |

## 3. Markdown & Review Artifact Subtypes

| **Subtype Suffix** | **Purpose** | **Example** |
| --- | --- | --- |
| `__candidate.md` | Proposed replacement rewrite awaiting review/promotion (e.g., from a 3-Round Clean Rewrite) | `naming-rules__candidate.md` |
| `__cold_read.md` | Independent fresh-session prose review output (see [NN Prose Review\_\_runbook](./prose-review__runbook.md)) | `setup-checklist__cold_read.md` |
| `__contract.md` | A system's testable promises, one req (requirement) per entry, each with an ID req-\<name\>; the only place reqs are defined | `code_review__contract.md` |
| `__design_requirements.md` | Pre-implementation goals, constraints, and non-goals for a subsystem or node | `merge-lane__design_requirements.md` |
| `__draft.md` | Work-in-progress Markdown draft not yet promoted to its canonical filename | `machine-setup__draft.md` |
| `__glossary.md` | Companion glossary of canonical term definitions (or syntax index pointing to NN Glossary); used in both Google Doc titles and exported docs/ | `tags__glossary.md` |
| `__overview.md` | The top page of a system, a subsystem or the whole project: what it is, who owns it, and links to its children (\_\_hld, \_\_runbook, \_\_best-practices). A small system is one overview with sections. #aspirational: none exist until the doc-tree migration (NN Documentation\_\_hld §3) | `documentation__overview.md` |
| `__hld.md` | High-level design (HLD) of one system or living doc: what it is, its parts, boundaries, and why it is built that way | `glossary__hld.md` |
| `__runbook.md` | Step-by-step procedure (runbook) for one repeated task: when to read it, who does it, done when, numbered steps with why, and gotchas (replaces retired \_\_how\_to) | `code-review__runbook.md` |
| `__best-practices.md` | How to use one system well: judgment and pitfalls; a child of the system's overview. The one subtype spelled with a hyphen (the user's ruling, 2026-12-10). #aspirational until the doc-tree migration (NN Documentation\_\_hld §3) | `code-review__best-practices.md` |
| `__readme.md` | Code-adjacent landing page inside a module's directory: what the module does, why and when to use it, its high-level architecture and key entry points, with links to the relevant source files | `code_review__readme.md (the repo's top-level README.md keeps its standard name)` |
| `__test_plan.md` | A system's test approach and all of its test cases (each tc-\<name\> lists the req IDs it covers, how they are verified, and the expected result); defines no reqs | `code_review__test_plan.md` |
