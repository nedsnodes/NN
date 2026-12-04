# NN Naming Rules (Provisional Prose Spec)

**Index:** [NN Home](./README.md) *(exports to `docs/README.md` in Git)* · **Status:** Provisional NN 2.0 prose spec (to be turned into automated checks/CPC once settled) · **Related:** [NN directory structure](./directory-structure.md) · [NN Glossary](./glossary.md)
**Predecessor Repo Detailed References:** [How to Choose a Name](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-how-to-choose-a-name-for-files-code-and-glossary-terms.md) · [File Naming & Location Standards](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-file-naming-and-location-standards.md) · [Hashtag Glossary (72 legacy tags)](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-hashtag-glossary.md)

---

## 1. Core Goal: Global Uniqueness for `grep` and `glob`

Once a repository reaches hundreds or thousands of files, **every shared/public name must be globally unique** so `grep` and `glob` find every definition and reference cleanly with zero false positives:

- **Scope:** Applies to every name visible beyond a single file—file names, directory names, Python modules/packages, global constants, shared functions/classes, `$states`, `#tags`, branch names, PR titles, and glossary terms. Local variables and file-private helpers are exempt.
- **Fresh-reader test:** A reader with **zero prior context** (seeing only the name + [NN Glossary](./glossary.md)) must be able to tell what the name refers to.
- **Write names whole (never split):** Never concatenate fixed shared names in code (`"agent" + "-seat"`)—always write literal strings so `grep` finds every site.

## 2. Word Order, Length Balance & Reuse

1. **Reuse before coining:** Check [NN Glossary](./glossary.md) and `git grep -i <word> origin/main` before inventing a new name. Reuse an existing name (and schedule a clean rename if it's weak) rather than creating a synonym.
2. **3-part word order:** `<system or subsystem> → <what it acts on / holds> → <what it does or is>`
   - Examples: `cold_read_report_parse`, `pull_request_diff_fetch`, `named_agent_worktree_create`.
   - Avoid vague bare tails (`manager`, `handler`, `helper`, `utils`, `data`, `check`); qualify them with what they actually do.
   - Whole-project concepts omit a system prefix. Use `nn-` / `nn_` only when colliding with a standard SDLC word.
3. **Length balance:** **3 to 9 words** is normal for shared names—long enough to be globally unique and self-explanatory to a fresh agent, short enough to read and type cleanly. Stop adding words once a fresh reader can tell what it is. Hard cap: keep file stems under **180 characters** so derived artifacts never hit POSIX's 255-byte filename limit.
4. **Abbreviations:** Avoid unapproved abbreviations. Only [NN Glossary](./glossary.md) or universal technical tokens (e.g., `api`, `cli`, `json`, `mcp`, `md`, `ghi`, `pr`, `id`, `url`, `nn`, `cpc`) are allowed, lowercase.

## 3. Rules by Artifact Type

| Artifact | Convention | Example / Notes |
| :---- | :---- | :---- |
| **Files (global basename uniqueness)** | No two tracked files may share a basename (case-insensitive), except `README.md`, `SKILL.md`, `__init__.py`, `.gitkeep` | Python uses `snake_case`; Markdown/docs use `kebab-case` (or `snake_case` beside a Python node) |
| **Directories** | Descriptive `snake_case` inside Python `src/` packages; `kebab-case` for docs/worktrees | One node's private files live inside its own node directory; related nodes group under a subsystem directory |
| **Global symbols (same words, same order)** | Map the exact same words across every layer: concept `kebab-case`, Python var/fn `snake_case`, constant/env `UPPER_SNAKE_CASE`, class `CapWords`, CLI `--kebab-case` | `named-agent` / `named_agent` / `NAMED_AGENT` / `NamedAgent` / `--named-agent` |
| **File role subtypes (`__<role>`)** | Provisional NN 2.0 rule: append `__<role>` before the extension (evolves old repo's hyphen/dot subtypes without breaking Python imports or globs) | `<node>__prompt.md`, `<node>__test.py` *(under `tests/` or beside node—TBD in `NN directory structure`)*, `<system>__overview.md`, `<node>__schema.json` |
| **Node output states (`$<state>`)** | Provisional NN 2.0 rule: prefix named node output states with `$` in docs/specs so states never collide with `#tags` or headings. Standard outcomes (`$pass`, `$fail`, `$needs_human`, `$timed_out`) are intentionally reused across nodes; node-specific custom states are globally unique. | `$pass`, `$fail`, `$needs_human`, `$timed_out` *(open question: keep literal `$` in JSON keys too, or strip in JSON?)* |
| **Tags (`#<snake_case>#`)** | Provisional NN 2.0 rule: closed lowercase `snake_case` multi-word tags for structured markers; never put a tag at column 0 in Markdown (collides with `#` headings) | `#root_cause#`, `#follow_up#`, `#not_in_this_run#` *(aligns old repo's closing-`#` migration; see old [72-tag inventory](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-hashtag-glossary.md))* |
| **Branches** | Descriptive topic name off `origin/main`; keep once chosen | `fix/doc-id-validation` or `ghi-5-harden-doc-id-validation` |
| **PR titles** | Single atomic topic in one sentence: `<Area>: <what changed>` | `nn-gdocs: validate doc_id and skip live TOC in find_text_range` |

## 4. Checking New Names & Safe Renaming

- **Before landing a new shared name:**
  1. Check **both** file paths and file contents on `origin/main` with extended case-insensitive regex (`-Ei`) to catch cross-case and filename-only collisions (`named-agent`, `named_agent`, `NamedAgent`):
     - `git ls-tree -r --name-only origin/main | grep -Ei '<word1>[-_]?<word2>'`
     - `git grep -Ei '<word1>[-_]?<word2>' origin/main`
  2. Run a quick blind check with a fresh subagent: give it **only** the proposed name (no file context) and ask what it thinks the name refers to.
- **When renaming an existing name:**
  1. Update every active caller, import, test, doc, and config in the **same PR** (isolate pure renames in their own commit when practical).
  2. Leave immutable historical records untouched (git history, closed GHIs, archived logs).
  3. Verify zero dangling references with `git grep` on the old basename/symbol before merging.
