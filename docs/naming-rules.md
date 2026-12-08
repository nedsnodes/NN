# NN Naming Rules

**Index:** [NN Home](./README.md) *(exports to docs/naming-rules.md in Git)* · Owner: documentation-expertdocumentation-manager · Status: #placeholder · #suggest · #last-fast-review: 2026-12-04 · #last-full-review: 2026-12-04 ·   
**Related:** [NN Directory Structure](./directory-structure.md) · [NN Glossary](./glossary.md)   
**Predecessor Repo Detailed References:** [How to Choose a Name](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-how-to-choose-a-name-for-files-code-and-glossary-terms.md) · [File Naming & Location Standards](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-file-naming-and-location-standards.md) · [Hashtag Glossary (72 legacy tags)](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-hashtag-glossary.md)

---

## 1. Goal: Global and Public Name Uniqueness for `grep` and `glob`

The goal, `grep` and `glob` find every definition and reference cleanly with minimal false positives:

**Scope:** Applies to every name visible outside the file in every Ned project (nedsnodes/nn-gdocs included; Ned, 2026-12-04)—file names, directory names, Python modules/packages. For names within modules or programs, while languages enforce global names that are unique within that program, they do not enforce making those names grep-able or glob-able over a large repo with hundreds of programs. This needs an additional enforcement layer, so that this project’s public names: global constants, shared functions/classes, state machine states aka `$states`, hashtags aka `#tags`, github branch names, PR titles and metadata, GitHub issue titles and metadata, and glossary terms are either unique, or have a consistent meaning across all the paths and worktrees this project uses. Names required or set by some other system, hidden, local variables and file-private names are exempt.

**Fresh-reader test:** A reader with **zero prior context** (seeing only the name + [NN Glossary](./glossary.md)) must correctly guess what this project’s public names represent, what they do, or what their purpose is. We call these names self-documenting.   

**Write names whole:** Minimize concatenating fixed shared names in code (`"agent" + "-master"`)—write literal strings so `grep` finds every site.

## 2. Word Order, Length Balance & Reuse

1. **Reuse before coining:** Check [NN Glossary](./glossary.md) and `git grep -i <word> origin/main` before inventing a new name. Reuse an existing name rather than creating a synonym. If in the process you discover a weak name, a name that holds an ambiguous or conflicting meaning, add it to [NN Weak Names](./weak-names.md).  
2. `Word order depends on the kind of name. Names people browse in sorted lists (files, directories, modules, scheduled jobs, CLI subcommands, agent tools, $states and #tags) use [<system or subsystem>] → <what it acts on / holds> → <what it does or is>, so related names sort together. A file holding a class or several functions is named for what it holds (pull_request_diff.py). Function and method names use the same words but put the verb first: <what it does> → [<system or subsystem>] → <what it acts on>, so call sites read as sentences and match Python and its libraries. Class and constant names are nouns with no verb: [<system or subsystem>] → <what it is>. Include the system only when the other words would not be unique or clear without it; whole-project concepts never take one (see below). Names private to one file are exempt (see Scope).`  
   - Examples: files pull_request_diff_fetch.py, cold_read_report_parse.py; CLI subcommand named-agent-worktree-create; functions fetch_pull_request_diff(), parse_cold_read_report(), create_named_agent_worktree(); class PullRequestDiff; constant PULL_REQUEST_DIFF_MAX_BYTES. Casing: CLI subcommands kebab-case with no leading -- (flags are --kebab-case), agent (MCP) tools snake_case, and a scheduled job is named by its script's file stem. Spell a concept the same way in every layer: if you abbreviate pull request as pr, use pr everywhere.  
   - Avoid vague words (handler, helper, utils, data, check, process, handle) anywhere in a name; replace them with what the code actually does (for example is_, has_ or validate_ instead of check_).  
   - Whole-project concepts omit a system prefix. Use `nn-` / `nn_` only when colliding with a standard SDLC word.  
3. **Length balance:** **3 to 9 words** is normal for shared names—long enough to be globally unique and self-explanatory to a fresh agent, short enough to read and type cleanly. Stop adding words once a fresh reader can tell what it is. Hard cap: keep file stems under **180 characters** so derived artifacts never hit POSIX's 255-byte filename limit.  
4. **Abbreviations:** Avoid unapproved abbreviations. Only [NN Glossary](./glossary.md) or universal technical tokens (e.g., `api`, `cli`, `json`, `mcp`, `md`, `ghi`, `pr`, `id`, `url`, `nn`, `cpc`) are allowed, lowercase.

## 3. Rules by Artifact Type

| Artifact | Convention | Example / Notes |
| :---- | :---- | :---- |
| **Files (global basename uniqueness)** | No two tracked files may share a basename (case-insensitive), except names mandated by external systems, e.g.: `README.md`, `SKILL.md`, `__init__.py`, `.gitkeep` | Python uses `snake_case`; Markdown/docs use `kebab-case` (or `snake_case` beside a Python node) |
| **Directories** | Descriptive `snake_case` inside Python `src/` packages; `kebab-case` for docs/worktrees | One node's private files live inside its own node directory; related nodes group under a subsystem directory |
| **Global symbols (same words)** | A concept's words keep the same order in every layer; a function adds its verb in front, and a file or CLI subcommand adds it at the end: concept `kebab-case`, Python var/fn `snake_case`, constant/env `UPPER_SNAKE_CASE`, class `CapWords`, CLI `--kebab-case` | `named-agent / named_agent / NAMED_AGENT / NamedAgent / --named-agent; create_named_agent() / named_agent_create.py` |
| **File subtypes (`__<subtype>`)** | append `__<subtype>` before the extension if that file’s contents matches the definition to [NN File Subtypes__glossary](./file-subtypes__glossary.md).  | `<node>__prompt.md`, `<node>__test.py` *(beside the node's code; top-level tests/ is reserved for tests that don't fit in one system)*, `<system>__overview.md`, `<node>__schema.json.` See note for Python below.  |
| **Node output states (`$<state>`)** | Prefix named node output states with `$` in docs/specs so states never collide with `#tags` or headings. Standard outcomes (`$pass`, `$fail`, `$needs_human`, `$timed_out`) are intentionally reused across nodes; node-specific custom states are globally unique. | `$pass`, `$fail`, `$needs_human`, `$timed_out`  *strip \$ prefix in JSON keys and values (e.g., "output_state": "pass").*  |
| **Tags (#\<kebab-case\>)** | `kebab-case.` Never put a tag at column 0 in Markdown (collides with `#` headings). Add a space if necessary.  | `#root-cause` *Strip # prefix in JSON keys and values. See [NN Tags__glossary](./tags__glossary.md). see old [72-tag inventory](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-hashtag-glossary.md))* |
| **Branches** | Descriptive topic name off `origin/main`; long lived agents keep once chosen | `fix/doc-id-validation` or `ghi-5-harden-doc-id-validation<agent>/<task> (for example claude/glossary-cleanup or agy/watch-optional-time)` |
| **PR titles** | Single atomic topic in one sentence: `<Area>: <what changed>` | `nn-gdocs: validate doc_id and skip live TOC in find_text_range` |
| **GHI titles** | Single concrete bug, feature, or goal: \<Area\>: \<imperative summary\> (no dates, status words, or unapproved abbreviations) | `nn-gdocs: validate doc_id and skip live TOC in find_text_range` |

\*Note for Python: Python's own dunder files (__init__.py, __main__.py) use leading double underscores and stay exempt; NN's middle double underscore (foo__prompt.md, foo__common.pyfoo__shared.py) is valid in Python module names and doesn't clash.

## 4. Checking New Names & Safe Renaming

- **Before landing a new shared name:**  
  1. Check **both** file paths and file contents on `origin/main` with extended case-insensitive regex (`-Ei`) to catch cross-case and filename-only collisions (named-agent, named_agent, NamedAgent). Search the concept's words without the verb (pull[-_]?request[-_]?diff, not diff[-_]?fetch), so one search finds both the file order and the function order:  
     - `git ls-tree -r --name-only origin/main | grep -Ei '<word1>[-_]?<word2>'`  
     - `git grep -Ei '<word1>[-_]?<word2>' origin/main`  
  2. Run a quick blind check with a fresh subagent: give it **only** the proposed name (no file context) and ask what it thinks the name refers to.  
- **When renaming an existing name:**  
  1. Update every active caller, import, test, doc, and config in the **same PR** (isolate pure renames in their own commit when practical).  
  2. Leave immutable historical records untouched (git history, closed GHIs, archived logs).  
  3. Verify zero dangling references with `git grep` on the old basename/symbol before merging.
