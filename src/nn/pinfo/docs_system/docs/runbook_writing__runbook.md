Parent: [docs\_system\_\_AA](../docs_system__AA.md) · Exports To: src/nn/pinfo/docs\_system/docs/runbook\_writing\_\_runbook.md · Owner: docs\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T11:18Z · #last\_fast\_review: 2026-12-27T11:18Z · #last\_full\_review: 2026-12-25T22:51Z

Related: [AA\_writing\_\_runbook](./AA_writing__runbook.md) · [HLD\_writing\_\_runbook](./HLD_writing__runbook.md) · [tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md) · [naming\_\_AA](../../naming__AA.md)

---

How to write a runbook: the steps

Who does it: any agent that needs a runbook. When to read this: before you write a runbook, add a job to one, or fix one that failed in use. Done when the runbook passes the test in step 6 and is linked as step 7 says.

A runbook is the numbered steps for one repeated task, or one list of steps for each job in a subsystem, read by whoever does the work, every time (see Doc types in [docs\_system\_\_AA](../docs_system__AA.md) §4). Agents load runbooks often, so every line costs context on every use: keep it short.

## Steps

1. First look for an existing runbook on the same task (gdocs\_list\_folder on the NN folder, and git ls-files '\*\_\_runbook.md' in the repo), and extend that one rather than starting a second. If there is none, choose the kind and the name. A subsystem's own runbook is SUBSYSTEM\_\_runbook, and covers the jobs that most of its readers do ([pinfo\_\_runbook](../../docs/pinfo__runbook.md)). Start one when the subsystem has two or more jobs that need steps. Name any other runbook after its task, as a noun phrase with the object first, then `__runbook`: pull\_request\_opening\_\_runbook, not how\_to\_open\_a\_pull\_request. The Google Doc's name ends in `__runbook`, and the exported file's name is the same plus .md. (The title line in step 2 is separate, and is in normal words.) A new job in a subsystem that has a SUBSYSTEM\_\_runbook becomes a section of it, if most readers of that runbook do the job at some time. If not, it gets a runbook of its own: SUBSYSTEM\_manager\_\_runbook for the steps that only the manager takes, or a runbook named after the task. In a subsystem's runbook, give each job its own section, which starts with the three lines in step 2. A runbook for one task covers what one person does from start to finish; when the task passes to someone else (a review, a merge), link to the runbook that covers that part, or if there is none, say who does it.
2. Create the Google Doc as [gdocs\_tools\_\_runbook](../../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) says, and ask docs\_manager to add it to the export to Git. Start with the header every NN page has, as at the top of this doc ([docs\_system\_\_AA](../docs_system__AA.md) §5 says what goes in each field). Its Parent is its subsystem's `__AA` page. Below the header, open with a title line in normal words, such as "How to park a named agent: the steps" ([docs\_system\_\_AA](../docs_system__AA.md) §5). Then write three lines: "When to read this:" (the moment the task starts), "Who does it:" (any agent, unless the task is assigned to particular agents) and "Done when:" (what is true at the end).
3. Write the steps as a numbered list. Each step is one action, with the exact command, path or doc name filled in; write a placeholder in capitals (BRANCH-NAME) only for a value the reader must supply. Give the condition before any step that doesn't always apply. When you don't know a command, look it up (its --help, its tool's row in [tools\_\_list](../../../tools/tools__list.md)); if it still isn't clear, ask the subsystem's owner rather than guessing.
4. Give a step's reason, in a few words, only where the reader would do the step wrongly without it. The subsystem itself (what it is, its parts) belongs in its HLD: the HLD is the what and why; the runbook is the how and when of the work. Leave history out of both. Delete a reason that fails this test instead of moving it to the HLD.
5. End with a Gotchas section: one line per mistake someone actually made on this task, with its fix. In a new runbook, list only mistakes you have seen; if there are none, write "None recorded yet."
6. Test it cold: for each job the runbook covers, give a mini-agent (the call-agent skill says how to start one) only the runbook and a short description of a real situation, and ask what it would do at each step. If some steps apply only under a condition, test enough situations to reach each of them. Where it would do something the runbook didn't intend, reword the runbook and test again, with a new mini-agent each round. (A mini-agent has only the context its job needs, and none of yours; see [mini\_agents\_\_HLD](../../../agent_systems/mini_agents/docs/mini_agents__HLD.md).) It passes when the mini-agent would take the intended action at every step.
7. Link it both ways: link to it from its parent page, and name that page as Parent in its header. If agents could start the task without knowing that the runbook exists, also have something name it at that moment: a skill if most agents do the task at least weekly, otherwise a hook or a tool's output. Don't ask for a line about it in AGENTS.md.

## Keeping It Tuned

When a runbook fails in real use (someone followed it and still went wrong), fix the runbook that day: correct the step, or add the missing step or gotcha, then rerun step 6. When you change its steps for any other reason, rerun step 6 for the jobs you changed.

When a step is mechanical (no judgment), move it into a tool or skill ([tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md)) and shrink the step to the command that runs it.

## Gotchas

A runbook that explains why at length gets skimmed; give only the reasons that step 4 allows, in a few words each. Two runbooks for one task drift apart; merge them into one, change every link to the other so that it goes to the one you keep, and put a link to that one at the top of the other. A step that says "check X" without saying how gets skipped; give the command.
