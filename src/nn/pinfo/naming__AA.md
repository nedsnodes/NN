# naming\_\_AA

Owner: pinfo_manager

Parent: [pinfo\_\_AA](./pinfo__AA.md) · #live · #suggest

Read to use: [directory\_structure\_\_AA](./directory_structure/directory_structure__AA.md) · [NN\_glossary](./glossaries/docs/NN_glossary.md)

---

Naming in NN: how to name anything, and why

Why we have naming rules. To a compiler, a name is an arbitrary string: it knows the scope, so `n` works as well as anything. People and agents search across everything and see a name without its scope. So a name must make sense wherever it turns up.

## 1. A name explains itself

Someone who has never seen the thing can guess what it is or does from its name alone.

Name a thing directly, for what it decides or does, not for a reason behind it. For example, #stable and #unstable were meant to set how often a doc is cold-read. But they say only how often the doc changes, so agents missed their purpose and proposed to delete them. A name such as cold\_read\_frequency would have said it directly.

## 2. One name, one meaning

Different things get different names, and the same thing has the same name everywhere. Two kinds of thing need two names only if we treat them differently. If we plan, use and report on them the same way, one name is enough. Search before you coin a name, and define each new term, a word or phrase with its own meaning in NN, once, in [NN\_glossary](./glossaries/docs/NN_glossary.md).

When a second thing of the same kind appears, check whether the first one's name is still specific enough. For example, review was clear while we only reviewed code. Once we also review prose, we need two names: code\_review and prose\_review.

When a subsystem has its own agent, the subsystem's page and the agent are named after the subsystem, and the worktree and branches after the agent: tools\_\_AA, tools\_manager, \~/NN-worktrees/tools\_manager, tools\_manager/rename\_commands. If the subsystem's name is also the name of a task that other agents do, its own agents add \_system, as in code\_review\_system\_manager, so that nobody takes them for the agents who do the task. An agent that stands for a model is named for its command-line tool: `codex`, not `gpt`.

## 3. This covers every name

Directories, files, docs, branches, functions, classes, variables, commands, tags, states, phases, agents, subsystems, and the parts we divide things into. Public or private makes no difference.

## 4. A name is good, plain English

Use the words you'd say aloud, in natural order. The name of an action starts with its verb: `start_named_agent`. A command may start with what it acts on instead, so that related commands are listed together: named\_agent\_start, named\_agent\_park. The name of a thing ends with what it is: `session_handoff_note`. Be specific: `helper`, `data`, `num` and `result` say nothing. Use enough words to be clear, then stop. Prefer a standard software development (SDLC) term to plain English when it has one clear meaning and we mean exactly that, as with `mutation_testing`: people and AI models already know it. Otherwise, avoid the standard term and use plain English, because readers will assume a meaning we didn't intend. For example, integration\_test is a poor name, because people disagree about what it covers.

## 5. A search finds only our term

Join two or more words with underscores: `root_cause`, `frozen_head`. Put NN\_ in front of a glossary term that is one ordinary word: `NN_deferred`. A tag (#), state ($) or subtype (\_\_) already has its marker, so it needs no NN\_: `#deferred`, $deferred, `__deferred`. All four forms of deferred mean the same thing, which is defined once.

In code, write a name in one piece. If a program builds it from parts, as in `"code_" + "review"`, a search for `code_review` won't find it.

## 6. Names are all written one way

Use snake\_case, with no spaces or hyphens and with abbreviations in capitals: `parse_JSON_report`, `tools__AA`, `edit_replace --dry_run`. One reason is Python, which can't import a file whose name has spaces or hyphens. A double underscore comes only before a subtype.

There are six exceptions: a name that a language or outside tool requires, such as \_\_init\_\_.py, README.md or nn-disk-space-check.service (systemd gives our shared job settings only to services whose names start with nn-); Python classes, such as PullRequestDiff; Python constants, such as MAX\_RETRIES; agent names, which are all lower case, such as pinfo\_manager; names of Python files, which are also all lower case, such as google\_api\_errors.py, except for a subtype in capitals, such as `__CPC`; and the IDs in agent\_tasks\_\_list (Drive only), which have hyphens, such as long-page-split-trial.

## 7. Existing names change too

Rename what breaks these rules, carefully and soon: it only gets harder as the project grows. Change a name everywhere in one step, as the rename-or-move-everywhere skill says. We bring names up to these rules one subsystem at a time, and a subsystem's old names stay valid until its turn comes. pinfo\_manager says when that is. Until then, don't rename one yourself. If it misleads you, tell pinfo\_manager.
