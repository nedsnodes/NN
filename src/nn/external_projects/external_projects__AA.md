Owner: external_projects_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

---

# External projects: what the subsystem is for, how to work on a project other than NN, and its limits

- What it is for: `NN` is to be a harness that takes other projects from start to end. Building `NN` with `NN` tests it all the time, but only on building `NN`. An outside project shows what that can't: for example, `NN` had no way to test a `user` interface until a project needed one. So after each job, what was in the way and would be in the way of other projects too becomes a fix in `NN`.
- external\_projects\_manager leads the work on each project. The `user` chooses the projects. To learn from, about ten projects go through `NN` from start to end (`#aspirational`): propose ones with a clear starting and ending point, which JHawk lacks.
- Writing a design from a project's code is on [code\_to\_design\_\_AA](../code_to_design/code_to_design__AA.md). Public benchmarks belong to external\_benchmarks\_manager. Our own shared document editor, an open-source project of its own, is on doc\_editor\_\_HLD (Drive only).
- Limit: our programs for code reviews and merging serve only `NN` and those repos of nedsnodes that have a project\_settings.json on their default branch ("Review and Merge a Project's Pull Request" below). In any other project, a fresh agent reviews, and only whoever the repo's owner has allowed to merge does so. task\_to\_pull\_request, which starts a branch and opens its pull request, affected\_tests\_run, which runs the project's test commands, and the hook that git\_hooks\_install --repo installs against wrong pushes, also work in a project that has a project\_settings.json at the top of its repo (design\_to\_main\_\_contract (Drive only), section 2.1). "Do a Job in a Project", step 2, says when you may push. The hook refuses every push to the project's main branch, so in a new repo install it once main is on GitHub, in any other at once, and never in a project without pull requests.

## Harness or Project

`#aspirational`

`NN` is two things: a harness that every project uses, and the first project built with it. For each program, skill, prompt or page, ask: would another project need it?

- If yes, it belongs to the harness: the way from design to merge, tests, reviews, how prose is written and kept right, starting and waking agents, and the loop that learns from mistakes. Its code may not depend on `NN`'s repo, on ned-box or on our accounts. What differs between projects is a setting of the project.
- If no, it belongs to one project: its code, pages, tests, tasks and settings, and the managers, coders and test agents of its own subsystems, as many as its size asks for. `NN`'s managers work on `NN`'s subsystems and don't go along to other projects.

A project is one of three kinds, and all three use the same harness with their own settings. `NN`'s own: a lesson goes straight into `NN`. A joint project, with people whom the `user` trusts: it has its own repo, pages and decisions, and its lessons go into `NN` too, without what is private. The shared document editor is the first. Somebody else's project: as a joint one, but nothing of it goes into `NN`, except a general lesson that its owner has agreed to. Joint projects come first. So that a joint project doesn't hide what still depends on `NN`, the same programs also have to take a second project from start to end unchanged.

Making the harness usable is a limited job. It ends when a fresh project goes from start to end without anyone changing the harness's code for it by hand. Improving the harness never ends. A lesson from a project goes into the harness if it would help other projects and the project's kind allows it, and otherwise stays with the project.

## Start Work on a Project

Send external\_projects\_manager the job and where the project is, also if the user gave it to you directly, and wait for its go before you read the project. It first settles with the user:

- whether the project is public. Until the user says that it is, treat it as private
- which companies' models may read it. Until the `user` allows others, only Claude, also if the project is public. The reviewers in project\_settings.json keep to this too. A usual cold read (run\_cold\_read) uses a GPT model, so for Claude only, run it with --reader sentence\_restater and without --full
- how a change goes live: who pushes it, and whether the host accepts our agents' commits. Vercel's free plan, for example, deploys only those of the account's owner
- what the job is, and its cost limit. Before you pass the limit, stop and ask external\_projects\_manager

A doc about a project may be in `NN`'s Google Drive folder only if the project isn't private and other companies' models may read it. If either isn't so, keep the doc in the project's own folders on ned-box. So protecting a project is never a reason to mark a doc in the Drive folder, or to leave it out of a cold read: a doc in the Drive folder gets the one that its kind needs, as [prose\_review\_\_AA](../pinfo/prose_review/prose_review__AA.md) says.

JHawk is an exception, for that project alone: the `user` left both of the first two points to us ("Do whatever you want with jhawk. I don't care if it's public or private", nn-leader's chat, 2026-12-28), and nn-leader decided that all companies' models may read about it and that docs about it may be in `NN`'s Drive folder. A yes to a public project is otherwise no yes to other companies' models. This doesn't cover keys, and what club members sent or shared stays with Claude alone.

Give no agent, app or person new access to the project without the user's yes.

Before agents use `NN`'s programs for branches, tests, reviews and merging in a project, its manager gives its repo two things:

1. The Git remote: origin has the address of its GitHub repo. The first push to an empty repo goes straight to main, after the `user` has allowed agents to push to this repo, and after a check that nothing in the commits, history included, is a private name, a copied page or a key.
2. project\_settings.json at the top of its default branch; design\_to\_main\_\_contract (Drive only), section 2.1, says what it holds. Reviews and merges by our programs also need its fields manager, reviewers, review\_rules and github\_checks. It can be in that first push. Later it comes in like any other change: by pull request, or, in a project without pull requests, by a push.

Work on other projects is one of `NN`'s main goals and doesn't wait for work on `NN` itself. If both need the same usage limit at the same time, nn-leader decides which goes first.

To choose an open-source project to build on, read its code and its GitHub issues, not only its list of features. Architecture counts most: little code of its own on good, widely used frameworks, so that it is easy to change. The issues show what goes wrong and whether anyone fixes it; none at all is a very bad sign. A project that nobody works on any more may be broken or simply finished: the trial below shows which.

Before you build on a base, try at least two kinds of it, each in one small page with the same content. One of them should be a finished product of the kind that we want. Test both yourself first, then ask the `user` to try them on their own devices, with a row in user\_tasks\_\_list (Drive only). Then the `user` chooses the base. If they have said that they want no questions about it, nn-leader chooses, by what the trial showed. Until the base is chosen, build only what doesn't depend on it.

## Contribute to Somebody Else's Open-Source Project

external\_projects\_manager proposes a project that `NN` itself uses and whose rules allow AI help, and the `user` chooses. What might be a security hole goes only to nn-leader from the moment you suspect it, and from the `user` to the maintainer in private.

1. Read its open issues first, then the closed ones, open changes and the manual, so that you don't report what is known, declined or intended.
2. For a fault that you suspect, have a second agent write a test that triggers it. No trigger, no report. Report only what someone would meet in ordinary use.
3. Prepare one small thing at a time, with its test, and say in its description that an AI helped.
4. Explain it to the `user` so carefully that they can explain it themselves: what goes wrong, what each changed line does, and what the maintainer may ask.
5. The `user` approves the exact text and sends it.

## What Applies Where

|  | **In the project** | **In `NN`** |
| --- | --- | --- |
| Code, tests and docs | Its own repo holds the originals. Plans, rules, contracts and instructions for agents are plain Markdown files there; Google Docs is an extra that a project can switch on | Nothing of it |
| Rules, style and words | Its own come first. On access, pushing and models, the stricter of its own rule and this page holds. For what it has no rule on, use [NN\_\_AA](../../../NN__AA.md), sections 1 to 3 and 5 | `NN`'s names, tags, doc headers and glossary stay in `NN` |
| What may leave the project | The stricter holds: its own rule, or this page's rules on access, pushing, models and private projects |  |
| Merging and going live | Its owner does both | Our `merge gate` serves it only if its repo is in nedsnodes and has a project\_settings.json on its default branch |

## Do a Job in a Project

1. Work in a copy or worktree of the project, never inside \~/NN or \~/NN-worktrees. [directory\_structure\_\_AA](../pinfo/directory_structure/directory_structure__AA.md), "Outside the repo", says where it goes.
2. Make the change on a branch. If the `user` has said that you may push, and the project has a project\_settings.json, use task\_to\_pull\_request, which pushes. Otherwise use plain git, and push only with the `user`'s yes. If the project's code can reach a live service, leave its keys out of your copy. If a check needs them, don't run it, and say so when you hand over.
3. Run the project's own checks, such as tests, type check, lint and build, on its main branch too, so that you can tell a new failure from an old one. If it has a project\_settings.json, run the tests with uv run --project \~/NN python -m nn.test\_systems.affected\_tests\_run, which waits while too many others test. To find out who can read or change its database, list the access rules in the live database: the repo may not hold them all. For a Supabase database, look things up with Supabase's official MCP, read only and limited to that one project, not by clicking through the browser or with an unofficial MCP. The `user` signs in for it. Write a change as a file in the project's repo for Supabase's command-line program, and test it on a copy; the owner applies it to the live database.
4. Have a fresh Claude agent review the change, against the project's rules, and fix what it finds in your change. Then run the checks of step 3 again.
5. Give external\_projects\_manager the path of your copy, the branch, the results, what still fails and what you didn't test. It checks the change, and either sends it back to you or shows it to the project's owner.

## Review and Merge a Project's Pull Request

This is for a repo of nedsnodes with a project\_settings.json on its default branch, on ned-box. No project has gone the whole way from pull request to merge yet.

1. Get it reviewed: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate run\_reviews NUMBER --repo nedsnodes/NAME. Then do what next\_step in its answer says. Without --repo, this command and the next one take `NN`'s pull request with the same number.
2. Where the author can't decide on a finding, the project's manager does, whom project\_settings.json names.
3. Merge: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate merge NUMBER --repo nedsnodes/NAME. external\_projects\_manager says for each project who may merge, within what the `user` has allowed. In NNWiki, the repo of our document editor, that is external\_projects\_manager alone, and a merge puts nothing live.
4. If the answer after a merge warns that commits came to main without the `merge gate`, the project's manager finds out whose they are and has them reviewed.

The `merge gate` reads project\_settings.json on the default branch. So a project's first one can't come in through it: if a rule on GitHub protects that branch, the `user` approves and merges that one pull request. The same holds for its repair if the file is missing or broken there, and until then nothing else can merge through the gate.

## Find Faults That Nobody Thought Of

Do this when the job is to find or fix faults in a project that reads files or data from outside.

1. Collect inputs from the test folders of open-source programs that read the same format. Keep them out of the project's repo and `NN`'s, because of licenses and privacy.
2. Run the project's own code on all of them. Compare what goes in with what comes out in a few numbers that its users go by, such as a total. Where a file holds its own total, compare with that too.
3. Read only the outliers, and the files on which the code crashed, hung or gave no result. Find the cause of each, and check it in the real environment, such as a browser: a stand-in for it, or a time limit in your own script, can raise a false alarm.
4. For each fault, make up a small input that fails on the old code. Add it to the project's tests together with the fix. If your job is only to find faults, make no fix, and hand over the test with your findings.

To see whether the project's tests would notice a fault, use `mutation_testing` on a separate copy of its code, and repair a test that can't fail.

## Keep a Private Project Private

`NN`'s repo is public. `NN` has a check for ned-box and the Mac that refuses a push or a gh call that holds a private project's names, copied text, map coordinates or copied files. It is off until external\_projects\_manager has it switched on for a project that must stay private, before anyone starts work there ([identity\_and\_security\_\_AA](../identity_and_security/identity_and_security__AA.md)). It can't recognize a private fact in your own words, and it doesn't cover Google Docs. So:

- Keep all notes, designs, findings and reports that you write about the project in its private folders on ned-box. external\_projects\_manager tells you which, and whether a design also goes into the project's repo. Session transcripts, the cold read's log and the `merge gate`'s logs of reviews and merges (/var/lib/nn-merge-gate on ned-box, with the repo's name, findings and short quotes of code) are saved elsewhere, outside every repo: copy nothing from them into `NN`.
- Put nothing of it, not even its name, in `NN`'s repo, branches, commit messages, pull requests, issues or Google Docs.
- An `NN` issue or pull request that the work leads to describes the general case only, with an example made up for it. Don't say that it came from a project.
- The check knows only the folders on its list, which external\_projects\_manager keeps. Tell external\_projects\_manager of each new folder that holds anything of the project. Before you move or delete a listed folder, ask it to put the new place on the list and take the old one off, and wait until it has: while a listed folder is missing, every push from ned-box is refused.

If something of it got out, stop what still sends it, and tell the user and identity\_and\_security\_manager at once. They decide how it is removed.

## When NN Gets in the Way

Message the manager of the `NN` tool or rule ([agents\_roster](../agent_systems/named_agents/agents_roster.md) lists them), and describe what to change as a general case. Tell external\_projects\_manager too, so that nobody asks twice. Ask only for what the job in hand needs. Meanwhile go on by hand, or tell external\_projects\_manager if you can't. But never do by hand what a check, hook, review or the `merge gate` refused.
