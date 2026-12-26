Parent: [documentation\_\_AA](../documentation__AA.md) · Exports To: src/nn/PIA/prose\_info/docs/runbook\_writing\_\_runbook.md · Owner: prose\_info\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T22:51Z · #last\_fast\_review: 2026-12-25T22:51Z · #last\_full\_review: 2026-12-25T22:51Z

Related: [tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md) · [naming\_\_AA](../../naming__AA.md)

---

How to write a runbook: the steps

Who does it: any agent that needs a runbook. When to read this: before you write a runbook, add a job to one, or fix one that failed in use. Done when the runbook passes the test in step 6 and is linked as step 7 says.

A runbook is the numbered steps for one repeated task, or one list of steps for each job in a subsystem, read by whoever does the work, every time (see Doc types in [documentation\_\_AA](../documentation__AA.md) §4). Agents load runbooks often, so every line costs context on every use: keep it short.

## Steps

1. First look for an existing runbook on the same task (gdocs\_list\_folder on the NN folder, and git ls-files '\*\_\_runbook.md' in the repo), and extend that one rather than starting a second. If there is none, choose the kind and the name. A subsystem's own runbook is SUBSYSTEM\_\_runbook, and covers all of that subsystem's jobs ([PIA\_\_runbook](../../docs/PIA__runbook.md)). Start one when the subsystem has two or more jobs that need steps. Name any other runbook after its task, as a noun phrase with the object first, then `__runbook`: pull\_request\_opening\_\_runbook, not how\_to\_open\_a\_pull\_request. The Google Doc's name ends in `__runbook`, and the exported file's name is the same plus .md. (The title line in step 2 is separate, and is in normal words.) A new job in a subsystem that has a SUBSYSTEM\_\_runbook becomes a section of it. In a subsystem's runbook, give each job its own section, which starts with the three lines in step 2. A runbook for one task covers what one person does from start to finish; when the task passes to someone else (a review, a merge), link to the runbook that covers that part, or if there is none, say who does it.
2. Create the Google Doc as [gdocs\_tools\_\_runbook](../../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) says, and ask prose\_info\_manager to add it to the export to Git. Start with the header every NN page has, as at the top of this doc ([documentation\_\_AA](../documentation__AA.md) §5 says what goes in each field). Its Parent is the HLD of the system that the task uses or, if that system has no HLD, its subsystem's `__AA` page. Below the header, open with a title line in normal words, such as "How to park a named agent: the steps" ([documentation\_\_AA](../documentation__AA.md) §5). Then write three lines: "When to read this:" (the moment the task starts), "Who does it:" (any agent, unless the task is assigned to particular agents) and "Done when:" (what is true at the end).
3. Write the steps as a numbered list. Each step is one action, with the exact command, path or doc name filled in; write a placeholder in capitals (BRANCH-NAME) only for a value the reader must supply. Give the condition before any step that doesn't always apply. When you don't know a command, look it up (its --help, its tool's row in [tools\_\_list](../../../tools/tools__list.md)); if it still isn't clear, ask the subsystem's owner rather than guessing.
4. Give each step its why in a few words (what goes wrong if it's skipped), so the reader can handle a case the steps didn't foresee. The subsystem itself (what it is, its parts, alternatives considered) belongs in its HLD: the HLD is the what; the runbook is the how, when and why of one task. Leave history out of both.
5. End with a Gotchas section: one line per mistake someone actually made on this task, with its fix. In a new runbook, list only mistakes you have seen; if there are none, write "None recorded yet."
6. Test it cold: for each job the runbook covers, give a mini-agent (the call-agent skill says how to start one) only the runbook and a short description of a real situation, and ask what it would do at each step. If some steps apply only under a condition, test enough situations to reach each of them. Where it would do something the runbook didn't intend, reword the runbook and test again, with a new mini-agent each round. (A mini-agent has only the context its job needs, and none of yours; see [mini\_agents\_\_HLD](../../../agent_systems/mini_agents/docs/mini_agents__HLD.md).) It passes when the mini-agent would take the intended action at every step.
7. Link it both ways: link to it from its parent page, and name that page as Parent in its header. When most agents do the task at least weekly, ask agent\_instructions\_manager to propose a row for it in the "Before You Do X, Read Y" table of AGENTS.md. Don't add the row yourself, because a change to AGENTS.md needs the user's yes.

## Keeping It Tuned

When a runbook fails in real use (someone followed it and still went wrong), fix the runbook that day: correct the step, or add the missing step or gotcha, then rerun step 6. When you change its steps for any other reason, rerun step 6 for the jobs you changed. NN runs for 1000 days, so a gap that caused one failure will cause many more unless the runbook changes.

When a step is mechanical (no judgment), move it into a tool or skill ([tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md)) and shrink the step to the command that runs it.

## Gotchas

A runbook that explains why at length gets skimmed; keep each why to a few words, and put a longer explanation in the HLD. Two runbooks for one task drift apart; merge them into one, change every link to the other so that it goes to the one you keep, and put a link to that one at the top of the other. A step that says "check X" without saying how gets skipped; give the command.
