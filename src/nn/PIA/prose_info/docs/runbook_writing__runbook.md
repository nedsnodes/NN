Parent: [documentation\_\_AA](../documentation__AA.md) · Exports To: src/nn/PIA/prose\_info/docs/runbook\_writing\_\_runbook.md · Owner: prose\_info\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T07:04Z · #last\_fast\_review: 2026-12-25T05:31Z · #last\_full\_review: pending

Related: [tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md) · [naming\_\_AA](../../naming/naming__AA.md)

---

How to write a runbook: the steps

Who does it: any agent that needs a runbook. When to read this: before writing a new runbook, or changing one that failed in use. Done when the runbook passes a cold test (step 6) and is linked from its HLD.

A runbook is the numbered steps for one repeated task, or for each of one subsystem's jobs, read by whoever does the work, every time (see Doc types in documentation\_\_AA §4). Agents load runbooks often, so every line costs context on every use: keep it short.

## Steps

1. Choose the kind and the name. A subsystem's own runbook is SUBSYSTEM\_\_runbook, and covers all of that subsystem's jobs (PIA\_\_runbook). Name any other runbook after its task, as a noun phrase with the object first, then \_\_runbook: pull\_request\_opening\_\_runbook, not how\_to\_open\_a\_pull\_request. The Google Doc's name and the export's file name both end in \_\_runbook. (The title line in step 2 is separate, and is in normal words.) First look for an existing runbook on the same task (gdocs\_list\_folder on the NN folder, and git ls-files '\*\_\_runbook.md' in the repo); extend that one rather than starting a second. A new job in a subsystem that has a SUBSYSTEM\_\_runbook becomes a section of it. In a subsystem's runbook, give each job its own section, and say at its start who does it. A runbook for one task covers what one person does from start to finish; when the task passes to someone else (a review, a merge), link to the runbook that covers that part, or if there is none, say who does it.
2. Start with the header every NN page has (the Parent, Owner and Status line, as at the top of this doc; Parent links to the parent page). Below the header, open with a title line in normal words, such as "How to park a named agent: the steps" ([documentation\_\_AA](../documentation__AA.md) §5). Then write three lines: "When to read this:" (the moment the task starts), "Who does it:" (any agent, unless the task is assigned to particular agents; name the owner who keeps the runbook current) and "Done when:" (what is true at the end).
3. Write the steps as a numbered list. Each step is one action, with the exact command, path or doc name filled in; write a placeholder in capitals (BRANCH-NAME) only for a value the reader must supply. Give the condition before any step that doesn't always apply. When you don't know a command, look it up (its --help, its tool's row in tools\_\_list); if it still isn't clear, ask the subsystem's owner rather than guessing.
4. Give each step its why in a few words (what goes wrong if it's skipped), so the reader can handle a case the steps didn't foresee. The subsystem itself (what it is, its parts, alternatives considered) belongs in its HLD: the HLD is the what; the runbook is the how, when and why of one task. Leave history out of both. The parent HLD is the one whose Builds: line names the subsystem the task belongs to (for a PR, the HLD for GitHub workflow). If there is none yet, use documentation\_\_AA as the parent and tell prose\_info\_manager with SendMessage that the HLD is missing.
5. End with a Gotchas section: one line per mistake someone actually made on this task, with its fix. In a new runbook, list only mistakes you have seen; if there are none, write "None recorded yet."
6. Test it cold: for each job the runbook covers, give a mini-agent (the call-agent skill says how to start one) only the runbook and a short description of a real situation, and ask what it would do at each step. Where it would do something the runbook didn't intend, reword the runbook and test again, with a new mini-agent each round. (A mini-agent has only the context its job needs, and none of yours; see mini\_agents\_\_HLD.) It passes when the mini-agent would take the intended action at every step.
7. Link it both ways: add it to its HLD's list of runbooks and name the HLD as its parent in its header; when most agents do the task at least weekly, add a row to the "Before you do X, read Y" table in NN AGENTS.md, the Google Doc that exports to the repo's AGENTS.md.

## Keeping It Tuned

When a runbook fails in real use (someone followed it and still went wrong), fix the runbook that day: correct the step, or add the missing step or gotcha, then rerun step 6. NN runs for 1000 days, so a gap that caused one failure will cause many more unless the runbook changes.

When a step is mechanical (no judgment), move it into a tool or skill (tool\_and\_meta\_tool\_writing\_\_AA) and shrink the step to the command that runs it.

## Gotchas

A runbook that explains why at length gets skimmed; move the why to the HLD. Two runbooks for one task drift apart; merge them and point the old title at the survivor. A step that says "check X" without saying how gets skipped; give the command.
