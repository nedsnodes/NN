# naming\_rules

**Index:** [NN\_\_AA](../../../../NN__AA.md) *(exports to docs/naming-rules.md in Git)* · Owner: documentation-manager · Status: #live · #suggest · #last-fast-review: pending · #last-full-review: pending · #last\_user\_approval: 2026-12-22

**Related:** [directory\_structure\_\_AA](../directory_structure/directory_structure__AA.md) · [NN\_glossary](../glossaries/docs/NN_glossary.md) · public\_name\_vetting\_\_HLD (Drive only)

---

**Why we have naming rules.** To a compiler, a name is an arbitrary string: it knows the scope, so `n` works as well as anything. People and agents search across everything and see a name without its scope. So a name must make sense wherever it turns up.

## 1. A name explains itself

Someone who has never seen the thing can guess what it is or does from its name alone.

## 2. One name, one meaning

Different things get different names, and the same thing has the same name everywhere. Search before you coin a name, and define a new one in [NN\_glossary](../glossaries/docs/NN_glossary.md), once.

When a second thing of the same sort appears, both names must say which one they mean. Don't assume the old name was right: it was specific enough for one thing, and may not be for two.

A system, the agent that owns it, that agent's worktree and its branches share a name: tools\_\_AA, tools\_manager, \~/NN-worktrees/tools\_manager, tools\_manager/rename\_commands. An agent that stands for a model is named for its command-line tool: `codex`, not `gpt`.

## 3. This covers every name

Directories, files, docs, branches, functions, classes, variables, commands, tags, states, phases, agents, systems, and the parts we divide things into. Public or private makes no difference.

## 4. A name is good, plain English

Use the words you'd say aloud, in natural order. The name of an action starts with its verb: `start_named_agent`. The name of a thing ends with what it is: `named_agent_checkpoint`. Be specific: `helper`, `data`, `num` and `result` say nothing. Use enough words to be clear, then stop.

## 5. A search finds only our term

Join two or more words with underscores: `root_cause`, `frozen_head`. Put `NN_` in front of a single word: `NN_deferred`. A tag, state or subtype already has its marker, so it needs no `NN_`: `#deferred`, `$deferred`, `__deferred`. All of these have the same meaning, defined once.

In code, write a name in one piece. If a program builds it from parts, as in `"code_" + "review"`, a search for `code_review` won't find it.

## 6. Names are all written one way

Use snake\_case, with no spaces or hyphens and with abbreviations capitalized: `parse_JSON_report`, `tools__AA`, `edit_replace --dry_run`. A double underscore comes only before a subtype. One reason is Python, which can't import a file whose name has spaces or hyphens.

There are two exceptions: a name that a language or outside tool requires, such as `__init__.py` or `README.md`, and Python classes, which are written `PullRequestDiff`.

## 7. Existing names change too

Rename what breaks these rules, carefully and soon: it only gets harder as the project grows. Change a name everywhere it's used, code and docs, in one step. An old name stays valid until its system is renamed.
