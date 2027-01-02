Owner: docs_manager

Parent: [docs\_system\_\_AA](../docs_system__AA.md)

To use or change docs\_system, read: [AA\_writing\_\_runbook](./AA_writing__runbook.md) · [HLD\_writing\_\_runbook](./HLD_writing__runbook.md) · [tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md) · [naming\_\_AA](../../naming__AA.md)

---

How to write a runbook: the steps

Who does it: any agent that needs a runbook. When to read this: before you write a runbook, add a job to one, or fix one that failed in use. Done when the runbook passes the test in step 6 and is linked as step 7 says.

A runbook is the numbered steps for one repeated task, or one list of steps for each job in a subsystem, read by whoever does the work, every time. Agents load runbooks often, so every line costs context on every use: keep it short.

## Steps

1. If you don't know yet whether the job needs a runbook, and not a tool, a prompt or a skill, go through the decision tree in [technique\_choice\_\_runbook](../../../tools/docs/technique_choice__runbook.md) before anything else. First look for an existing runbook on the same task (gdocs\_list\_folder on the NN folder, and git ls-files '\*\_\_runbook.md' in the repo), and extend that one rather than starting a second. A subsystem's own runbook is SUBSYSTEM\_\_runbook, and covers the jobs that most agents who use the subsystem do ([pinfo\_\_runbook](../../docs/pinfo__runbook.md)). Start one when the subsystem has two or more such jobs that need steps, and move the runbooks that these jobs already have into it. Name a runbook for a single task after that task, as a noun phrase with the object first, then `__runbook`: pull\_request\_opening\_\_runbook, not how\_to\_open\_a\_pull\_request. The exported file's name is the same plus .md. A new job in a subsystem that has a SUBSYSTEM\_\_runbook becomes a section of it, if most agents who use the subsystem do the job at some time. If not, it gets a runbook of its own: SUBSYSTEM\_manager\_\_runbook if only the manager does the job, as part of running the subsystem; otherwise a runbook named after the task. In a subsystem's runbook, give each job its own section, which starts with the three lines in step 2; they don't stand under the title then. A runbook for one task covers what one person does from start to finish; when the task passes to someone else (a review, a merge), link to the runbook that covers that part, or if there is none, say who does it.
2. Create the Google Doc as [gdocs\_tools\_\_runbook](../../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) says, and ask docs\_manager to add it to the export to Git. Start with the header every NN page has, as at the top of this doc ([docs\_system\_\_AA](../docs_system__AA.md) §5 says what goes in each field). Its Parent is its subsystem's `__AA` page. Below the header, open with a title line in normal words, such as "How to park a named agent: the steps" ([docs\_system\_\_AA](../docs_system__AA.md) §5). Then write three lines: "When to read this:" (the moment the task starts), "Who does it:" (any agent, unless the task is assigned to particular agents) and "Done when:" (what is true at the end).
3. Write the steps as a numbered list. Each step is one action, with the exact command, path or doc name filled in; write a placeholder in capitals (BRANCH-NAME) only for a value the reader must supply. Give the condition before any step that doesn't always apply. When you don't know a command, look it up (its --help, its tool's row in [tools\_\_list](../../../tools/tools__list.md)); if it still isn't clear, ask the subsystem's owner rather than guessing.
4. Give a step's reason, in a few words, only where the reader would do the step wrongly without it. What the subsystem is, its parts and the steps for changing it belong in its HLD. Leave history out of both the runbook and the HLD. Take every other reason out of the runbook, and put it in the HLD if it isn’t there yet.
5. End with a Gotchas section: one line per mistake someone actually made on this task, with its fix. In a new runbook, list only mistakes you have seen; if there are none, write "None recorded yet."
6. Test it cold: for each job the runbook covers, give a mini-agent (the call-agent skill says how to start one) only the runbook and a short description of a situation, one that really happened if you know one and otherwise a realistic one, and ask what it would do at each step. If some steps apply only under a condition, test enough situations to reach each of them. Where it would do something the runbook didn't intend, reword the runbook and test all the situations again, with a new mini-agent each round. If a step still fails after three rounds, write it anew, or move it into a tool. The runbook passes when, with the final text, the mini-agent would take the intended action at every step of every situation.
7. Link it both ways: link to it from its parent page, and name that page as Parent in its header. If agents could start the task without knowing that the runbook exists, also have something name it at that moment: a skill if most agents do the task at least weekly, otherwise a hook or a tool's output. Don't ask for a line about it in AGENTS.md.

## Keeping It Tuned

When a runbook fails in real use (someone followed it and still went wrong), fix it that day, add the mistake to its Gotchas, then rerun step 6. When you change for any other reason what its steps tell the reader to do, rerun step 6 for the jobs you changed.

When a step is mechanical (no judgment), move it into a tool or skill ([tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md)) and shrink the step to the command that runs it.

## Gotchas

Two runbooks for one task drift apart; merge them into one, change every link to the other so that it goes to the one you keep, and move the other, unless it is tagged `#archived`, to the Drive trash as [gdocs\_tools\_\_runbook](../../../tools/gdocs_tools/docs/gdocs_tools__runbook.md), section 4, says, and tell docs\_manager, who takes its copy out of Git.
