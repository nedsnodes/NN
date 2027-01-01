# naming\_\_AA

Owner: pinfo_manager

Parent: [pinfo\_\_AA](./pinfo__AA.md) · #live

Read to use: [directory\_structure\_\_AA](./directory_structure/directory_structure__AA.md) · [NN\_glossary](./glossaries/docs/NN_glossary.md)

---

Naming in NN: how to name anything, and why

Why we have naming rules. To a compiler, a name is an arbitrary string: it knows the scope, so `n` works as well as anything. People and agents search across everything and see a name without its scope. So a name must make sense wherever it turns up.

## 1. A name explains itself

Someone who has never seen the thing can guess what it is or does from its name alone.

Name a thing directly, for what it decides or does, not for a reason behind it.

## 2. One name, one meaning

Different things get different names, and the same thing has the same name everywhere. Two kinds of things that we plan, use and report on in the same way count as one thing, so one name is enough. Before you coin a name, look in all our glossaries at once, with glossary\_term\_find, both for the name and for a few words of its meaning. If a term already means what you need, use it. Define each new term once. A term is a word or phrase with its own meaning in `NN`. If only one subsystem uses it, it goes in that subsystem's glossary, otherwise in [NN\_glossary](./glossaries/docs/NN_glossary.md). [glossaries\_\_AA](./glossaries/glossaries__AA.md) has the details. When a second thing of the same kind appears, check whether the first one's name is still specific enough.

## 3. Naming rules cover every name

Including directories, files, docs, branches, functions, classes, variables, commands, tags, states, phases, agents, subsystems, and the parts we divide things into. Public or private makes no difference. When a subsystem has its own agent, the subsystem's page and the agent are named after the subsystem, and the worktree and branches after the agent: [tools\_\_AA](../tools/tools__AA.md), tools\_manager, \~/NN-worktrees/tools\_manager, tools\_manager/rename\_commands. If the subsystem's name is also the name of a task that other agents do, its own agents add \_system, as in code\_review\_system\_manager, so that nobody takes them for the agents who do the task. An agent that stands for a model is named for its command-line tool, so codex and not gpt.

## 4. A name is good, plain English

Use the words you'd say aloud, in natural order. The name of an action starts with its verb: `start_named_agent`. A command may start with what it acts on instead, so that related commands are listed together: named\_agent\_start, named\_agent\_park. The name of a thing ends with what it is: `session_handoff_note`. Be specific: `helper`, `data`, `num` and `result` say nothing. Use enough words to be clear, then stop. Prefer a standard software development (SDLC) term to plain English when it has one clear meaning and we mean exactly that, as with `mutation_testing`: people and AI models already know it. Otherwise, avoid the standard term and use plain English, because readers will assume a meaning we didn't intend. For example, integration\_test is a poor name, because people disagree about what it covers.

## 5. A search finds only our term

Join two or more words with underscores: `root_cause`, `frozen_head`. Put NN\_ in front of a glossary term that is one ordinary word: `NN_deferred`. A tag (#), state ($) or subtype (\_\_) already has its marker, so it needs no NN\_: `#deferred`, $deferred, `__deferred`. All four forms of deferred mean the same thing, which is defined once.

In code, write a name in one piece. If a program builds it from parts, as in `"code_" + "review"`, a search for `code_review` won't find it.

## 6. Names are all written one way

Use snake\_case, with no spaces or hyphens and with abbreviations in capitals: `parse_JSON_report`, `tools__AA`, `edit_replace --dry_run`. One reason is Python, which can't import a file whose name has spaces or hyphens. A double underscore comes only before a subtype.

There are six exceptions: a name that a language or outside tool requires, such as \_\_init\_\_.py, README.md or nn-disk-space-check.service (systemd gives our shared job settings only to services whose names start with nn-); Python classes, such as PullRequestDiff; Python constants, such as MAX\_RETRIES; agent names, which are all lower case, such as pinfo\_manager; names of Python files, which are also all lower case, such as google\_api\_errors.py, except for a subtype that is itself written in capitals, such as `__CPC`; and the IDs in agent\_tasks\_\_list (Drive only), which have hyphens, such as long-page-split-trial.

## 7. Existing names change too

A name that only code uses, such as a variable that no doc or prompt names, is changed by whoever works on that code anyway, and only if it misleads: in a test, changing the others brought agents nothing ([maintenance\_\_HLD](../operations/maintenance/docs/maintenance__HLD.md), section 9). All other names that break these rules, such as terms, files, commands and docs, get changed everywhere, because it only gets harder as the project grows, but not by whoever happens to meet one: one subsystem at a time, and pinfo\_manager says which is next. Whoever renames something that is named in more than one file uses the rename-or-move-everywhere skill. Until its turn comes, use the old name as it is. If one that isn't only in code misleads you, tell pinfo\_manager.
