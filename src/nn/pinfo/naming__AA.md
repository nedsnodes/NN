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

Different things get different names, with one exception (section 3), and the same thing has the same name everywhere. Two kinds of things that we plan, use and report on in the same way count as one thing, so one name is enough. Before you coin a name, look in all our glossaries at once, with glossary\_term\_find, both for the name and for a few words of its meaning. If a term already means what you need, use it. Define each new term once. A term is a word or phrase with its own meaning in `NN`. If only one subsystem uses it, it goes in that subsystem's glossary, unless it is a tag (#), state ($) or subtype (\_\_); all others go in [NN\_glossary](./glossaries/docs/NN_glossary.md). [glossaries\_\_AA](./glossaries/glossaries__AA.md) has the details. When a second thing of the same kind appears, check whether the first one's name is still specific enough (section 7 says who changes it). Before you write a function, search our code for the words of its job, with the verbs that section 4 puts in brackets too, because old names still have them. List all functions, and then filter by one word of the name after the other, so that their order doesn't matter: git grep -n -E "^\\s\*(async )?(def\|class\|function) " \| grep -i count \| grep -i word. Read what you find. If a function does the same job for its callers, use it, or make it shared if only its own file can use it now. If it does nearly the same, see whether one function with a few parameters can serve both. Only if the jobs really differ does yours get another name, which says the difference, as in count\_words\_outside\_code.

## 3. Naming rules cover every name

Including directories, files, docs, branches, functions, classes, variables, commands, tags, states, phases, agents, subsystems, and the parts we divide things into. Public names and names that only one file uses follow the same rules, with one difference: a name that only one file uses needn't be unique in `NN`. Give it the plain, specific name of its job, such as count\_words or run\_git, also when other files have that name already, and never add a word only to tell it apart. The same name in many files then shows that they may do the same job, which one shared function should do. When a subsystem has its own agent, the subsystem's page and the agent are named after the subsystem, and the worktree and branches after the agent: [tools\_\_AA](../tools/tools__AA.md), tools\_manager, \~/NN-worktrees/tools\_manager, tools\_manager/rename\_commands. If the subsystem's name is also the name of a task that other agents do, its own agents put \_system after the subsystem's name, as in code\_review\_system\_manager, so that nobody takes them for the agents who do the task. An agent that stands for a model is named for its command-line tool, so codex and not gpt.

## 4. A name is good, plain English

Use the words you'd say aloud, in natural order. The name of an action starts with its verb: `start_named_agent`. A command may start with what it acts on instead, so that related commands are listed together: named\_agent\_start, named\_agent\_park. The name of a thing ends with what it is: `session_handoff_note`. Be specific: `helper`, `data`, `num` and `result` say nothing. Use enough words to be clear, then stop. Prefer a standard term of software development to plain English when it has one clear meaning and we mean exactly that, as with `mutation_testing`: people and AI models already know it. Otherwise, avoid the standard term and use plain English, because readers will assume a meaning we didn't intend. For example, integration\_test is a poor name, because people disagree about what it covers.

In code, begin the name of a function with one of these verbs if it does that action, so that whoever looks for it finds it. In brackets are words not to use for the same action. If two verbs fit, take the more exact one, such as log\_ and not add\_ for a log. If none fits, take the plain word for the job.

- read\_: gets what a file, page, program or service holds (load, get, fetch)
- find\_: looks for what fits, which may be nothing (search, locate, look\_up, get)
- list\_: gives all there are of a kind (collect, gather)
- choose\_: takes some of several by a rule (pick, select)
- parse\_: turns text into a value, such as a number or an object (extract, decode)
- build\_: makes a value in memory (make, create, generate)
- describe\_: says in words what a value is or what happened (explain)
- format\_: writes a value as text in a set form, such as a date or a table (render)
- create\_: makes something new that lasts, such as a doc or a worktree (make)
- write\_: puts the whole content into a file or page (save, store)
- add\_: puts one more into what is there (append, insert)
- log\_: adds a line to a log (record, note)
- change\_: alters what is there (update, set, edit)
- delete\_: takes away something lasting, such as a file or a row (remove, drop, clear)
- remove\_: returns a value without a part of it, and leaves the value itself as it was (strip, drop, clean, without)
- check\_: says what is wrong, in its result or with an error (validate, verify, require, refuse)
- is\_, has\_, can\_, may\_: answer yes or no, and change nothing
- run\_: starts a program or job and waits for its end; start\_: doesn't wait for the end (launch)
- ask\_: gets an answer from a model or a person (query, request)
- send\_: gives an agent or a person a message (tell, post, notify, report)

## 5. A search finds only our term

Join two or more words with underscores: `root_cause`, `frozen_head`. Put NN\_ in front of a glossary term that is one ordinary word: `NN_deferred`. A tag (#), state ($) or subtype (\_\_) already has its marker, so it needs no NN\_: `#deferred`, $deferred, `__deferred`. All four forms of deferred mean the same thing, which is defined once.

In code, write a name in one piece. If a program builds it from parts, as in `"code_" + "review"`, a search for `code_review` won't find it.

## 6. Names are all written one way

Use snake\_case, with no spaces or hyphens and with abbreviations in capitals: `parse_JSON_report`, `tools__AA`, `edit_replace --dry_run`. One reason is Python: its import statement can't name a file with spaces or hyphens. A double underscore comes only before a subtype.

There are six exceptions: a name that a language or outside tool requires, such as \_\_init\_\_.py, README.md, a skill's name, which has hyphens between its words, or nn-disk-space-check.service (systemd gives our shared job settings only to services whose names start with nn-); Python classes, such as PullRequestDiff; Python constants, such as MAX\_RETRIES; agent names, which are all lower case, such as pinfo\_manager; names of Python files, which are also all lower case, such as google\_api\_errors.py, except for a subtype that is itself written in capitals, such as `__CPC`; and the IDs in agent\_tasks\_\_list (Drive only), which have hyphens, such as long-page-split-trial.

## 7. Existing names change too

A name that only code uses, such as that of a function, a class or a variable, is changed only by whoever works on that code anyway, and only if it misleads: in two tests, agents worked just as well with the old names, and fresh coders used the function that existed in 55 of 60 jobs ([maintenance\_\_HLD](../operations/maintenance/docs/maintenance__HLD.md), section 9, has the first). All other names that break these rules, such as terms, files, commands and docs, get changed everywhere, because it only gets harder as the project grows, but not by whoever happens to meet one: one subsystem at a time, and pinfo\_manager says which is next. Whoever renames something that is named in more than one file uses the rename-or-move-everywhere skill. Until its turn comes, use the old name as it is. If one that isn't only in code misleads you, tell pinfo\_manager.
