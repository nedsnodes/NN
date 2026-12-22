# NN Naming Rules

**Index:** [NN Home](./README.md) *(exports to docs/naming-rules.md in Git)* · Owner: documentation-manager · Status: #live · #suggest · #last-fast-review: 2026-12-04 · #last-full-review: 2026-12-04 ·

**Related:** [NN Directory Structure](./directory-structure.md) · [NN Glossary](./glossary.md) · NN Public Name Vetting\_\_hld (Drive only)

**Predecessor Repo Detailed References:** [How to Choose a Name](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-how-to-choose-a-name-for-files-code-and-glossary-terms.md) · [File Naming & Location Standards](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-file-naming-and-location-standards.md) · [Hashtag Glossary (72 legacy tags)](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-hashtag-glossary.md)

---

## 1. Goal: Global and Public Name Uniqueness for `grep` and `glob`

The goal, `grep` and `glob` find every definition and reference cleanly with minimal false positives:

When: settle names, terms and folder structure early and change them freely while they live mostly in Google Docs, where a rename is cheap and low-risk; every line of code, CI workflow and habit that uses a name raises the cost of changing it later (Ned, 2026-12-08: "this is the great time to nail all the terminology").

**Scope:** Applies to every name visible outside the file in every Ned project (nedsnodes/nn-gdocs included; Ned, 2026-12-04)—file names, directory names, Python modules/packages. For names within modules or programs, while languages enforce global names that are unique within that program, they do not enforce making those names grep-able or glob-able over a large repo with hundreds of programs. This needs an additional enforcement layer, so that this project’s public names: global constants, shared functions/classes, state machine states aka `$states`, hashtags aka `#tags`, github branch names, PR titles and metadata, GitHub issue titles and metadata, and glossary terms are either unique, or have a consistent meaning across all the paths and worktrees this project uses. Names required or set by some other system, hidden, local variables and file-private names are exempt.

**Fresh-reader test:** A reader with **zero prior context** (seeing only the name + [NN Glossary](./glossary.md)) must correctly guess what this project’s public names represent, what they do, or what their purpose is. We call these names self-documenting.

**Write names whole:** Minimize concatenating fixed shared names in code (`"agent" + "-master"`)—write literal strings so `grep` finds every site.

## 2. Word Order, Length Balance & Reuse

1. **Reuse before coining:** Check [NN Glossary](./glossary.md) and `git grep -i <word> origin/main` before inventing a new name. Reuse an existing name rather than creating a synonym. If in the process you discover a weak name, a name that holds an ambiguous or conflicting meaning, add it to [NN Weak Names](./weak-names.md). When you do coin a new public name (a system, tool, doc subject, $state or #tag), add its definition to NN Glossary, or to its companion glossary, as a suggested edit in the same round of work, so Ned approves the name with the definition. A name used in docs or code without a glossary entry is a naming bug.
2. `Word order: Before you name something, ask one question: does it do stuff, or is it stuff? The two kinds put their words in opposite orders. Something that does stuff (a function, method, CLI subcommand, MCP tool, skill or scheduled job) is named <what it does> <to whom or what>, verb first (an MCP tool puts its server's name in front, and a CLI subcommand follows its program's name): start_named_agent(), nn-gdocs list-folder. Something that is stuff (a file or module, doc, directory, class, variable, constant, environment variable, CLI flag, #tag, $state, branch, worktree, agent or program) is named <whom or what it is about> <what it is>, so related names sort together: named_agent_start.py, NN nn-leader__checkpoint. One concept keeps the same words in every name; only the order, the casing and singular or plural change: start_named_agent() lives in named_agent_start.py and would run as the subcommand start-named-agent (illustrative). Names private to one file are exempt (see Scope). PR and GitHub issue titles are sentences, not names; §3 gives their form.`
   - Does stuff: verb first, then whom or what it acts on. Name only what it acts on directly, and leave out a word its program, server or class already gives: a gdocs\_ tool acts on docs, so a tool that appends text to a doc is gdocs\_append\_text (illustrative), not gdocs\_append\_doc\_text. If it needs a second object to tell it apart, that object comes right after the first (illustrative: move\_file\_folder moves a file into a folder). Words that describe an object still come before it, as in English: build\_named\_agent\_start\_parser() builds the parser for named\_agent\_start. Names never use prepositions or articles (to, from, of, the). Leave the object out when the thing acts on whatever it is handed, as a skill often does (merge merges the pull request it is given). A yes/no function starts with is\_, then its noun, then the condition; or with has\_, then the thing it looks for (see the Adjectives and conditions bullet).

| **Name** | **Word order** | **Casing** | **Examples** |
| --- | --- | --- | --- |
| CLI subcommand | \<what it does\> \<to whom or what\> | kebab-case, no leading -- | nn-gdocs list-folder, nn-gdocs reject-suggestion |
| Function or method | \<what it does\> \<to whom or what\> | snake\_case | start\_named\_agent(), build\_named\_agent\_start\_parser() |
| MCP tool | the server's name without nn-, in snake\_case, then \<what it does\> \<to whom or what\> | snake\_case | gdocs\_list\_folder, gdocs\_reject\_suggestion (on the nn-gdocs server) |
| Scheduled job or timer | nn-, then \<what it does\> \<to whom or what\>; its .service file has the same name, and the script it runs is a file, named as stuff (below) | kebab-case, then .timer | nn-refresh-documentation-expert.timer (illustrative) runs documentation\_expert\_refresh.py |
| Skill | \<what it does\> \<to whom or what\> | kebab-case | cold-read, merge (each acts on the doc or pull request it is handed) |
| Yes/no function or method | is\_, then \<whom or what it is about\> \<the condition\>; or has\_, then the thing it looks for | snake\_case | is\_pull\_request\_branch\_checked\_out(), is\_pull\_request\_open() and has\_open\_pull\_request() (both illustrative) |

  - Is stuff: whom or what it is about first, then what it is. Classes, constants, variables and #tags take no verb, except a past participle that names a condition (pull\_request\_merged) or a verb used as a noun (the Fork in AgentSessionForkError). A file whose main job is one action is that action's code, so it ends in the action's verb, even when it also holds the action's helpers (named\_agent\_start.py holds start\_named\_agent() and build\_named\_agent\_start\_parser()). A file of one class and its functions, or of several related functions with no single main job, is named for what they are about, with no verb (illustrative: pull\_request\_diff.py holds PullRequestDiff and the functions that use it). A file with one main action and a class that serves it is named for the action; a file with two equal actions is split in two.

| **Name** | **Word order** | **Casing** | **Examples** |
| --- | --- | --- | --- |
| #tag | a short phrase for what it marks, the about-words first; a tag that marks a status puts the status last, as a $state does (#human-review-pending, illustrative); a tag that records a date says which date | kebab-case after # | #root-cause, #last-full-review |
| $state | \<what it is about\> \<what has happened to it\>; the shared outcomes $pass, $fail, $needs\_human and $timed\_out stand alone, a node (one step in an NN state machine) reports one of them unless it needs a result they don't cover, and a custom $state belongs to one node and is unique across NN: if another node already uses the name, put this node's words in front | snake\_case after $ | $agent\_task\_done, $pull\_request\_merged (illustrative) |
| Agent name | \<what it works on\> \<its role\>; an agent that stands for one model family is named for that family or for the CLI it runs (claude; agy, which runs Google's Gemini), and nn- goes in front only when the name would otherwise be one generic word | kebab-case | documentation-manager, agent-ops-manager, nn-leader, claude, agy |
| Branch | \<agent name\>/\<task\>, the task in is-stuff order with any verb last | kebab-case | agent-ops-manager/checkpoint-rename |
| Class | \<what it is about\> \<what it is\>; an exception ends in Error | CapWords | AgentSessionForkError, PullRequestDiff (illustrative) |
| CLI flag | the setting it holds: the value it sets, or the condition it turns on; --no-\<condition\> turns one off | --kebab-case | --model, --timeout-seconds, --dry-run, --no-pageless (illustrative) |
| Constant | \<what it is about\> \<what it is\> | UPPER\_SNAKE\_CASE | PULL\_REQUEST\_DIFF\_MAX\_BYTES (illustrative) |
| Directory | the system or subsystem whose code it holds, plural when that system handles many of its subject | snake\_case under src/, kebab-case elsewhere | src/nn/named\_agents/ (every named agent), src/nn/documentation\_expert/ (one expert); a program's Python package is its name in snake\_case (nn\_gdocs for nn-gdocs) |
| Environment variable | NN\_, then \<what it is about\> \<what it is\>; a program whose name already starts with nn doesn't repeat it | UPPER\_SNAKE\_CASE | NN\_GDOCS\_ACCOUNT (not NN\_NN\_GDOCS\_ACCOUNT) |
| File or module | \<what it is about\> \<what it is or holds\>, then \_\_\<subtype\> if it has one | snake\_case for Python, JSON and YAML; kebab-case for Markdown in docs/, which holds the docs exported from Google Docs; a \_\_prompt file matches the Python file beside it that sends it; a tool that fixes a file's name wins (pyproject.toml) | named\_agent\_start.py, named\_agent\_start\_\_test.py, named\_agent\_start\_\_prompt.md, documentation-expert\_\_hld.md |
| Google Doc title | NN \<What It Is About\>, then \_\_\<subtype\> if it has one | NN, then Title Case; the lowercase name of an agent or program stays exactly as written | NN Documentation Expert\_\_hld, NN Agent Reincarnation\_\_runbook, NN nn-leader\_\_checkpoint |
| Program or MCP server | nn-, then \<what it works on\> | kebab-case | nn-gdocs (a program and its MCP server) |
| Variable (one shared beyond its file) | \<what it is about\> \<what it is\> | snake\_case | corpus\_path, open\_pull\_request\_count (illustrative) |
| Worktree | \<agent name\> alone for a named agent's own worktree, which it reuses for each task; a second worktree for a parallel task is \<agent name\>-\<task\>, its task words the same as its branch's, so the branch tells the two parts apart | kebab-case, under \~/NN-worktrees/ (a fixed path) | \~/NN-worktrees/documentation-manager |

  - Subtypes: a subtype is a double underscore and a lowercase word at the end of a file name or doc title (before any extension) that says what kind of file or doc it is. The common ones: \_\_test (tests for the file of the same name), \_\_shared (code several files in one system share: \<system\>\_\_shared.py), \_\_prompt (a prompt the Python file beside it sends), \_\_schema (a JSON schema), \_\_hld (a high-level design), \_\_runbook (steps to follow), \_\_glossary (term definitions), \_\_instructions (an agent's standing instructions), \_\_checkpoint (an agent's saved state, read first on every start). Use one only when the contents match its definition in NN File Subtypes\_\_glossary, which lists them all.
  - Same words everywhere: spell a concept the same way in every name; NN's names spell out pull\_request and never write pr. Add a system or subsystem word in front only when the other words aren't unique or clear without it.
  - Singular and plural: about-words are singular (transcript\_sweep.py, not transcripts\_sweep.py). Use a plural only for a count or a collection: a directory (see its row), a unit (--timeout-seconds, MAX\_BYTES), a doc that lists many (NN Naming Rules), or what a does-stuff name acts on when it acts on many (nn-sweep-transcripts.timer, illustrative).
  - Adjectives and conditions: an adjective that narrows a noun (last, open, full) sits right before that noun, as in English: #last-full-review, open\_pull\_request\_count, dry\_run. A $state, an is\_ function and a yes/no variable put their condition last instead, after its noun, whether it happened to the noun (merged) or is a plain adjective (open): $pull\_request\_merged, is\_pull\_request\_open(), and a yes/no variable such as pull\_request\_merged (variables never start with is\_). A has\_ function names the thing it looks for, in English order: has\_open\_pull\_request(). A fixed English phrase keeps its order (dry\_run). These examples are illustrative.
  - Glossary terms: a prose concept's glossary term is its words in plain lowercase prose (named agent, scratchpad entry), and a system is named the same way (the documentation expert); a system, tool, doc subject, $state or #tag goes in the glossary under its own name.
  - Avoid vague words (handler, helper, utils, data, check, process, handle) anywhere in a name; replace them with what the code actually does (for example is\_, has\_ or validate\_ instead of check\_).
  - Whole-project concepts omit a system prefix. Add nn- (NN\_ in an environment variable) only where a name must stand apart from everyone else's: when it would collide with a standard software-development word in the same namespace (test, build, review), when it would otherwise be one generic word (nn-leader), or in a namespace other programs share: environment variables (NN\_), systemd timers, programs and MCP servers (nn-). An nn- or NN\_ prefix doesn't count as a word.
1. **Length balance:** **3 to 9 words** is normal for shared names—long enough to be globally unique and self-explanatory to a fresh agent, short enough to read and type cleanly. Stop adding words once a fresh reader can tell what it is. Prefixes (NN\_, nn-, an MCP server's prefix) and subtypes don't count as words, and a name may be one or two words when a fresh reader can still tell what it is (dry\_run, --model, $pass, nn-gdocs list-folder). Hard cap: keep file stems under **180 characters** so derived artifacts never hit POSIX's 255-byte filename limit.
2. **Abbreviations:** Avoid unapproved abbreviations. Only the abbreviations defined in [NN Glossary](./glossary.md) and these technical tokens are allowed, and no others: api, cli, json, mcp, md, ghi, id, url, nn, doc, max, gdocs, hld, ops. Write them in lowercase, except where the name's casing calls for capitals: McpServer, NN\_GDOCS\_ACCOUNT, never MCPServer. In names, always spell out pull request; prose may write PR.

## 3. Rules by Artifact Type

| **Artifact** | **Convention** | **Example / Notes** |
| --- | --- | --- |
| **Files (global basename uniqueness)** | No two tracked files may share a basename (case-insensitive), except names mandated by external systems, e.g.: `README.md`, `SKILL.md`, `__init__.py`, `.gitkeep` | Casing and word order: see the File or module row in §2 |
| **Directories** | Descriptive `snake_case` inside Python `src/` packages; `kebab-case` for docs/worktrees | One node's private files live inside its own node directory; related nodes group under a subsystem directory |
| **Global symbols (same words)** | `A concept keeps the same words in every layer; only the order, casing and singular or plural change, as §2 gives for each kind of name` | `start_named_agent() / start-named-agent / named_agent_start.py` |
| **File subtypes (`__<subtype>`)** | append `__<subtype>` before the extension if that file’s contents matches the definition to [NN File Subtypes\_\_glossary](./file-subtypes__glossary.md). | `<file stem>__prompt.md, <file stem>__test.py` *(beside the node's code; top-level tests/ is reserved for tests that don't fit in one system)*, `<system>__hld.md, <file stem>__schema.json` See note for Python below. |
| **Node output states (`$<state>`)** | Prefix named node output states with `$` in docs/specs so states never collide with `#tags` or headings. Standard outcomes (`$pass`, `$fail`, `$needs_human`, `$timed_out`) are intentionally reused across nodes; node-specific custom states are globally unique. | `$pass`, `$fail`, `$needs_human`, `$timed_out`<br>*strip $ prefix in JSON keys and values (e.g., "output\_state": "pass").* |
| **Tags (#\<kebab-case\>)** | `kebab-case.` Never put a tag at column 0 in Markdown (collides with `#` headings). Add a space if necessary. | `#root-cause`<br>*Strip # prefix in JSON keys and values. See* [*NN Tags\_\_glossary*](./tags__glossary.md)*.*<br>*see old* [*72-tag inventory*](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-hashtag-glossary.md)*)* |
| **Branches** | \<agent name\>/\<task\> off origin/main, the task in is-stuff order with any verb last (see §2) | `<agent>/<task> (for example claude/glossary-cleanup or agy/watch-optional-time)` |
| **PR titles** | Single atomic topic in one sentence: `<Area>: <what changed>` | `nn-gdocs: validate doc_id and skip live TOC in find_text_range` |
| **GHI titles** | Single concrete bug, feature, or goal: \<Area\>: \<imperative summary\> (no dates, status words, or unapproved abbreviations) | `nn-gdocs: validate doc_id and skip live TOC in find_text_range` |

\*Note for Python: Python's own dunder files (\_\_init\_\_.py, \_\_main\_\_.py) use leading double underscores and stay exempt; NN's middle double underscore (foo\_\_prompt.md, foo\_\_shared.py) is valid in Python module names and doesn't clash.

Google Doc titles: Use NN \<Title Case Topic\> for NN docs (Title Case without NN for non-NN shared docs), object-first so a system's pages sort together. When a doc matches a subtype in [NN File Subtypes\_\_glossary](./file-subtypes__glossary.md), append a double underscore and lowercase subtype (\_\_hld, \_\_runbook, \_\_glossary, \_\_instructions, \_\_checkpoint) — never single-underscore \_HLD, uppercase \_\_HLD, space HLD, or parenthetical (Glossary). The lowercase name of an agent or program stays as written (e.g. NN nn-leader\_\_instructions, NN agy\_\_checkpoint). Exported Git filenames drop the NN prefix and use lowercase kebab-case keeping the subtype (e.g. NN Code Review\_\_hld -\> docs/code-review\_\_hld.md; see [NN Documentation\_\_hld](./documentation__hld.md) §4).

## 4. Checking New Names & Safe Renaming

- **Before landing a new shared name:**
  1. Check **both** file paths and file contents on `origin/main` with extended case-insensitive regex (`-Ei`) to catch cross-case and filename-only collisions (named-agent, named\_agent, NamedAgent). Search the concept's words without the verb (pull\[-\_\]?request\[-\_\]?diff, not diff\[-\_\]?fetch), so one search finds both the file order and the function order:
     - `git ls-tree -r --name-only origin/main | grep -Ei '<word1>[-_]?<word2>'`
     - `git grep -Ei '<word1>[-_]?<word2>' origin/main`
  2. Run a quick blind check with a fresh subagent: give it **only** the proposed name (no file context) and ask what it thinks the name refers to.
- **When renaming an existing name:**
  1. Update every active caller, import, test, doc, and config in the **same PR** (isolate pure renames in their own commit when practical).
  2. Leave immutable historical records untouched (git history, closed GHIs, archived logs).
  3. Verify zero dangling references with `git grep` on the old basename/symbol before merging.

## 5. Changing These Rules

A change to these rules lands in this order:

1\. It passes a zero-context cold read: a fresh reader gets only this doc's text, with no repo, glossary or other docs, and is told to sort its findings as Blocking (a case where it could not choose a name, or where two parts of the doc give different answers), Important or Minor. It passes when a round reports no Blocking finding. Fix what each round finds and rerun with a new reader, up to 3 rounds.

2\. It passes a zero-context naming test. First write down the expected name for each of a list of things to name (at least one of each kind in the two tables in §2). Then give a fresh agent only this doc's text and the list, and compare its answers with yours. A miss is an answer that differs from yours, or a case the agent says the doc doesn't settle. An answer the doc allows as plainly as yours isn't a miss: add it to your expected names. Each miss is a gap in this doc, unless the doc plainly gives the right answer and the agent misread it. It passes when a round has no misses. Fix each gap and rerun with a new agent, up to 3 rounds.

3\. After the 3rd round of step 1 or step 2, every remaining Blocking finding or naming-test miss is either fixed or listed for Ned with the reason it stays open. If the findings keep landing in the same section, that section gets one clean rewrite instead, and steps 1 and 2 start again; what remains after that is listed for Ned. (Draft, pending Ned's ruling on how steps 1 and 2 end; the alternative is to repeat each step until it comes back clean.)

4\. Ned, who owns NN, approves it. (The Owner in this doc's header is the agent that keeps the doc up to date.)

5\. Only then do reviewers from two model families (for example Claude and Gemini) audit the names in use (every kind of name in §2's tables, wherever it appears) against it, and renames follow §4. nn-leader assigns the audit and sets its output and when it is done. No audit runs before approval.
