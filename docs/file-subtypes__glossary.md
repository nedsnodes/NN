**Index:** [NN\_home](./README.md) *(exports to `docs/file-subtypes__glossary.md` in Git)* · `Owner: documentation-manager` · Status: #live · #edit · #last-edit: 2026-12-21 · #last-fast-review: 2026-12-04 · `#last-full-review`: 2026-12-04 **Related:** [glossaries\_\_aa](./glossary__hld.md) · [naming\_rules](./naming-rules.md) · [NN\_glossary](./glossary.md) · [tags\_\_glossary](./tags__glossary.md) · [python\_tooling\_\_hld](./python-tooling-and-pre-tool-hooks.md)

---

## Core Rule

Use a **double underscore (`__`)** to mark a file's mechanical subtype(s) so `grep`, `glob`, and pre-tool hooks can classify files reliably across `nedsnodes/NN`.

- **Casing rule:** names of files, directories and Google Docs have no spaces and no hyphens, because Python can't import a name that has either. Use snake\_case for all of them (\<name\>\_\_\<subtype\>). The double underscore is only for subtypes. Exception: a name an outside tool requires (.pre-commit-config.yaml). Target: today's Google Doc titles still have spaces, and their exports have hyphens.
- **Pytest discovery boundary:** Both `*__test.py` and `*__canary_test.py` match pytest's default `*_test.py` pattern. Default `uv run pytest` runs unit and integration `*__test.py` files while **excluding `*__canary_test.py`** via `pyproject.toml` (`addopts = ["--ignore-glob=*__canary_test.py"]`). Run canary tests explicitly with `uv run pytest -o addopts="--import-mode=importlib" <path>__canary_test.py`.

## 1. Python File Subtypes

| **Subtype Suffix** | **Purpose** |
| --- | --- |
| `__canary_test.py` | Contract test running a real external program/API (e.g., real `git` or `gh` subprocess); excluded from default `uv run pytest` and invoked explicitly |
| `__cli.py` | Command-line entrypoint (`argparse` / `uv run python -m ...`) |
| `__main__.py` | Python standard package entrypoint (`python -m <pkg>`); double underscores on both sides (Python built-in exception to NN `__<subtype>`) |
| `__shared.py` | Shared helper library imported by sibling modules inside the same subsystem |
| `__test.py` | Unit or integration test file in the tests/ subdirectory of its system or subsystem, discovered by default uv run pytest (testpaths = \["src"\], --import-mode=importlib). A test that spans top-level systems goes in src/nn/shared/tests/. Target: today's tests still sit beside their modules. |

## 2. JSON FIle Subtypes

| **Subtype Suffix** | **Purpose** |
| --- | --- |
| `__schema.json` | JSON Schema validating structured input/output of a meta-tool node (node output states like `$pass`/`$fail` are serialized without `$` in JSON—see [NN\_glossary](./glossary.md)) |
| `__agent_setup.json` | An agent or mini-agent's setup: its kind, its default model and effort, the ordered files its context pack is built from, the Claude Code built-in tools it may use without asking, and its timeout in seconds; read by mini\_agent\_start (see mini\_agents\_\_hld) |
| `__state_machine.json` | Executable JSON state-machine definition wiring typed Python nodes and mini-agent prompts |

## 3. Prose Files Subtypes (GDocs or Markdown).

Most prose subtypes also can be used to mark sections in an AA (all about) document.  Most prose masters are google docs that are exported to MD files for testing or production use. Their file extension will match what type of file they are.

| **Subtype Suffix. (Before the .gdoc or .md)** | **Purpose** | **If Prose, Cold Read Type** |
| --- | --- | --- |
| `__AA` | AA = All About. Formerly HLO or High-level-overview. A system or sub-system’s top page (\<system\_name\>\_\_aa, prose; formerly HLO): its purpose or what it is or does, when and how to use it, its gotchas and limits, and its main components, boundaries, data flow and design rationale, without implementation detail. Once the system is on main, its #live items or components are claim-checked its landed code, prose and data. | `Full` |
| `__best_practices` | How to use a system well: judgment and pitfalls; a child of the system's overview. | `Full` |
| `__candidate` | Proposed replacement rewrite awaiting review/promotion (e.g., from a 3-Round Clean Rewrite) | `None` |
| `__cold_read` | Independent fresh-session prose review output (see [prose\_review\_\_aa](./prose-review__runbook.md)) | None |
| `__contract` | A system's testable promises, one req (requirement) per entry, each with an ID req-\<name\>; the only place reqs are defined | `Full` |
| `__deferred` | Includes open questions. | `Fast` |
| `__IBIR` | A file that overview or details a IBIR = Intercept, Block, Instruct, Retry | `Full` |
| `__glossary` | Companion glossary of canonical term definitions (or syntax index pointing to NN\_glossary); used in both Google Doc titles and exported docs/ | `Full` |
| `__handoff.md` | The MD file the retiring agent writes, and its successor reads, to enable the reincarnation process. The information necessary to continue its thinking and work in the next incarnation. A special type of \_\_instruction. | `Fast` |
| `__HLD` | High-level design (HLD) of one system or living doc: what it is, its parts, boundaries, and why it is built that way. Ideally the HLD does not duplicate other sections or child docs, but it may brush on them or cite them. | `Full` |
| `__instructions` | instructions loaded when a named agent, mini-agent or sub-agent starts, reincarnates, forks or warm-starts. Instructions are split into \_\_durable (placed into their local AGENTS.MD)  and \_initial. A special type of \_\_prompt. | `Full` |
| `__list` | A list that agents or tools act on exactly as written, such as a bad names list. It sits with the system's working files, not in docs/. | `Fast` |
| `__notes` | Other notes | `Fast` |
| `__path_scoped_rules` | Contains any (Claude) path-scoped rules for this component. Triggered by a direct open, write or edit, but not by other tools, shell commands or code. | `Full` |
| `__prompt` | The master location for any reusable prompt that code or tools will put into other file subtypes, like \_\_instructions, \_\_GBIR, \_\_WCRC, etc., or that has no specific applicable subtype. | `Full` |
| `__rulings` | A file that overview or details a system’s rulings. | `Fast` |
| `__runbook` | Explanations of who, how and when to use, each and every actionable MD file (skills, instructions, prompts) for a system | `Full` |
| `__skills` | The master for this system skills | `Full` |
| `__test_plan` | A system's test approach and all of its test cases (each tc-\<name\> lists the req IDs it covers, how they are verified, and the expected result); defines no reqs | `Full` |
| \_\_WCRC | A file that explains a WCRC  = Watch, Check, Revert, Correct. | `Full` |
