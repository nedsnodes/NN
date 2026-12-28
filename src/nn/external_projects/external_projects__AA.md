Owner: external_projects_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

---

# External projects: what the subsystem is for, how to work on a project other than NN, and its limits

`NN` develops and improves other projects, not only itself. Each job should also improve `NN`: what gets in the way becomes a fix here.

- external\_projects\_manager leads the work on each project. The user chooses the projects.
- Writing a design from a project's code is on [code\_to\_design\_\_AA](../code_to_design/code_to_design__AA.md). Public benchmarks belong to external\_benchmarks\_manager.
- Limit: our programs for branches, tests, code reviews and merging work only on `NN`'s own repo. In a project, do the job by hand, as below.

## Start Work on a Project

Send external\_projects\_manager the job and where the project is, also if the user gave it to you directly, and wait for its go before you read the project. It first settles with the user:

- whether the project is public. Until the user says that it is, treat it as private
- which companies' models may read it. Until the user allows others, only Claude, also if the project is public
- what the job is, and its cost limit. Before you pass the limit, stop and ask external\_projects\_manager

Give no agent, app or person new access to the project without the user's yes.

## What Applies Where

|  | **In the project** | **In `NN`** |
| --- | --- | --- |
| Code, tests and docs | Its own repo holds the originals | Nothing of it |
| Rules, style and words | Its own come first, but not on access, pushing and models: there, this page holds. For what it has no rule on, use [NN\_principles](../common/docs/NN_principles.md), sections 1 to 3 and 5 | `NN`'s names, tags, doc headers and glossary stay in `NN` |
| What may leave the project | The stricter holds: its own rule, or the sections on this page about access and private projects |  |
| Merging and going live | Its owner does both | Our `merge gate` isn't used for it |

## Do a Job in a Project

1. Work in a copy or worktree of the project, never inside \~/NN or \~/NN-worktrees. [directory\_structure\_\_AA](../pinfo/directory_structure/directory_structure__AA.md), "Outside the repo", says where it goes.
2. Make the change on a branch, with plain git. Don't push it, unless the user has said that you may. If the project's code can reach a live service, leave its keys out of your copy. If a check needs them, don't run it, and say so when you hand over.
3. Run the project's own checks, such as tests, type check, lint and build, on its main branch too, so that you can tell a new failure from an old one. Fix the new ones.
4. Have a fresh Claude agent review the change, against the project's rules, and fix what it finds.
5. Give external\_projects\_manager the branch, the results, what still fails and what you didn't test. It checks the change, and either sends it back to you or shows it to the project's owner.

## Keep a Private Project Private

`NN`'s repo is public, and no program checks yet whether something of a private project gets into it. So:

- Keep all notes, designs, findings and reports that you write about the project in its private folders on ned-box. external\_projects\_manager tells you which, and whether a design also goes into the project's repo. Session transcripts and the cold read's log are saved elsewhere, outside every repo: copy nothing from them into `NN`.
- Put nothing of it, not even its name, in `NN`'s repo, branches, commit messages, pull requests, issues or Google Docs.
- An `NN` issue or pull request that the work leads to describes the general case only, with an example made up for it. Don't say that it came from a project.
- Send nothing of it to a model that the user hasn't allowed. A usual cold read (run\_cold\_read) uses a GPT model. For Claude only, run it with --reader fast-clarify and without --full.

If something of it got out, stop what still sends it, and tell the user and identity\_and\_security\_manager at once. They decide how it is removed.

## When NN Gets in the Way

Message the manager of the `NN` tool or rule ([agents\_roster](../agent_systems/named_agents/agents_roster.md) lists them), and describe what to change as a general case. Tell external\_projects\_manager too, so that nobody asks twice. Ask only for what the job in hand needs. Meanwhile go on by hand, or tell external\_projects\_manager if you can't.
