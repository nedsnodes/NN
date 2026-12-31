Owner: external_projects_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

---

# External projects: what the subsystem is for, how to work on a project other than NN, and its limits

- What it is for: `NN` is to be a harness that takes other projects from start to end. Building `NN` with `NN` tests it all the time, but only on building `NN`. An outside project shows what that can't: for example, `NN` had no way to test a `user` interface until a project needed one. So after each job, what was in the way becomes a fix in `NN`.
- external\_projects\_manager leads the work on each project. The user chooses the projects.
- Writing a design from a project's code is on [code\_to\_design\_\_AA](../code_to_design/code_to_design__AA.md). Public benchmarks belong to external\_benchmarks\_manager.
- Limit: our programs for branches, tests, code reviews and merging work only on `NN`'s own repo. In a project, do the job by hand, as below.

## Harness or Project

`#aspirational`

`NN` is two things: a harness that every project uses, and the first project built with it. For each program, skill, prompt or page, ask: would another project need it?

- If yes, it belongs to the harness: the way from design to merge, tests, reviews, how prose is written and kept right, starting and waking agents, and the loop that learns from mistakes. It may not name `NN`, ned-box or our accounts. What differs between projects is a setting of the project.
- If no, it belongs to one project: its code, pages, tests, tasks and settings, and the managers, coders and test agents of its own subsystems, as many as its size asks for. `NN`'s managers work on `NN`'s subsystems and don't go along to other projects.

Making the harness usable is a limited job. It ends when a fresh project goes from start to end without anyone changing the harness's code for it by hand. Improving the harness never ends. A lesson from a project goes into the harness if it would help other projects, and otherwise stays with the project.

## Start Work on a Project

Send external\_projects\_manager the job and where the project is, also if the user gave it to you directly, and wait for its go before you read the project. It first settles with the user:

- whether the project is public. Until the user says that it is, treat it as private
- which companies' models may read it. Until the `user` allows others, only Claude, also if the project is public. A usual cold read (run\_cold\_read) uses a GPT model, so for Claude only, run it with --reader sentence\_restater and without --full
- how a change goes live: who pushes it, and whether the host accepts our agents' commits. Vercel's free plan, for example, deploys only those of the account's owner
- what the job is, and its cost limit. Before you pass the limit, stop and ask external\_projects\_manager

A doc about a project may be in `NN`'s Google Drive folder only if the project isn't private and other companies' models may read it. If either isn't so, keep the doc in the project's own folders on ned-box. So protecting a project is never a reason to mark a doc in the Drive folder, or to leave it out of a cold read: it gets the one that its kind of doc needs, as [prose\_review\_\_AA](../pinfo/prose_review/prose_review__AA.md) says.

Settled for JHawk: the `user` leaves it to us whether it is public or private ("Do whatever you want with jhawk. I don't care if it's public or private", nn-leader's chat, 2026-12-28). So all companies' models may read about it, and docs about it may be in `NN`'s Drive folder. This doesn't cover keys, and what club members sent or shared stays with Claude alone.

Give no agent, app or person new access to the project without the user's yes.

Work on other projects is one of `NN`'s main goals and doesn't wait for work on `NN` itself. If both need the same usage limit at the same time, nn-leader decides which goes first.

## Contribute to Somebody Else's Open-Source Project

Choose a project that `NN` itself uses and whose rules allow AI help.

1. Read its open issues first, then the closed ones, open changes and the manual, so that you don't report what is known, declined or intended.
2. For a fault that you suspect, have a second agent write a test that triggers it. No trigger, no report. Report only what someone would meet in ordinary use.
3. Prepare one small thing at a time, with its test, and say in it that an AI helped.
4. Explain it to the `user` so carefully that they can explain it themselves: what goes wrong, what each changed line does, and what the maintainer may ask.
5. The `user` approves the exact text and sends it. What might be a security hole goes only to nn-leader, and from the `user` to the maintainer in private.

## What Applies Where

|  | **In the project** | **In `NN`** |
| --- | --- | --- |
| Code, tests and docs | Its own repo holds the originals | Nothing of it |
| Rules, style and words | Its own come first. On access, pushing and models, the stricter of its own rule and this page holds. For what it has no rule on, use [NN\_\_AA](../../../NN__AA.md), sections 1 to 3 and 5 | `NN`'s names, tags, doc headers and glossary stay in `NN` |
| What may leave the project | The stricter holds: its own rule, or this page's rules on access, pushing, models and private projects |  |
| Merging and going live | Its owner does both | Our `merge gate` isn't used for it |

## Do a Job in a Project

1. Work in a copy or worktree of the project, never inside \~/NN or \~/NN-worktrees. [directory\_structure\_\_AA](../pinfo/directory_structure/directory_structure__AA.md), "Outside the repo", says where it goes.
2. Make the change on a branch, with plain git. Don't push it, unless the user has said that you may. If the project's code can reach a live service, leave its keys out of your copy. If a check needs them, don't run it, and say so when you hand over.
3. Run the project's own checks, such as tests, type check, lint and build, on its main branch too, so that you can tell a new failure from an old one. To find out who can read or change its database, list the access rules in the live database: the repo may not hold them all. For a Supabase database, look things up with Supabase's official MCP, read only and limited to that one project, not by clicking through the browser or with an unofficial MCP. The `user` has to sign in once. Make changes with Supabase's command-line program, from files in the project's repo, so that each can be tested first and stays on record.
4. Have a fresh Claude agent review the change, against the project's rules, and fix what it finds in your change. Then run the checks of step 3 again.
5. Give external\_projects\_manager the path of your copy, the branch, the results, what still fails and what you didn't test. It checks the change, and either sends it back to you or shows it to the project's owner.

## Find Faults That Nobody Thought Of

Do this when the job is to find or fix faults in a project that reads files or data from outside.

1. Collect inputs from the test folders of open-source programs that read the same format. Keep them out of the project's repo and `NN`'s, because of licenses and privacy.
2. Run the project's own code on all of them. Compare what goes in with what comes out in a few numbers that its users go by, such as a total. Where a file holds its own total, compare with that too.
3. Read only the outliers, and the files on which the code crashed, hung or gave no result. Find the cause of each, and check it in the real environment, such as a browser: a stand-in for it, or a time limit in your own script, can raise a false alarm.
4. For each fault, make up a small input that fails on the old code. Add it to the project's tests together with the fix. If your job is only to find faults, hand it over with your findings.

To see whether the project's tests would notice a fault, use `mutation_testing` on a separate copy of its code, and repair a test that can't fail.

## Keep a Private Project Private

`NN`'s repo is public. `NN` has a check for ned-box and the Mac that refuses a push or a gh call that holds a private project's names, copied text, map coordinates or copied files. It is off until external\_projects\_manager has it switched on for a project that must stay private, before anyone starts work there ([identity\_and\_security\_\_AA](../identity_and_security/identity_and_security__AA.md)). It can't recognize a private fact in your own words, and it doesn't cover Google Docs. So:

- Keep all notes, designs, findings and reports that you write about the project in its private folders on ned-box. external\_projects\_manager tells you which, and whether a design also goes into the project's repo. Session transcripts and the cold read's log are saved elsewhere, outside every repo: copy nothing from them into `NN`.
- Put nothing of it, not even its name, in `NN`'s repo, branches, commit messages, pull requests, issues or Google Docs.
- An `NN` issue or pull request that the work leads to describes the general case only, with an example made up for it. Don't say that it came from a project.
- The check knows only the folders on its list, which external\_projects\_manager keeps. Tell external\_projects\_manager of each new folder that holds anything of the project. Before you move or delete a listed folder, ask it to take the folder off, and wait until it has: while a listed folder is missing, every push from ned-box is refused.

If something of it got out, stop what still sends it, and tell the user and identity\_and\_security\_manager at once. They decide how it is removed.

## When NN Gets in the Way

Message the manager of the `NN` tool or rule ([agents\_roster](../agent_systems/named_agents/agents_roster.md) lists them), and describe what to change as a general case. Tell external\_projects\_manager too, so that nobody asks twice. Ask only for what the job in hand needs. Meanwhile go on by hand, or tell external\_projects\_manager if you can't. But never do by hand what the check for private projects refused.
