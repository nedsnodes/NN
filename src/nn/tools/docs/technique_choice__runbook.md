Parent: [tools\_\_AA](../tools__AA.md) · Exports To: src/nn/tools/docs/technique\_choice\_\_runbook.md · Owner: meta\_tools\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T10:02Z · #last\_fast\_review: 2026-12-26T05:26Z · #last\_full\_review: 2026-12-26T05:26Z

Related: [tool\_and\_meta\_tool\_writing\_\_AA](../tool_and_meta_tool_writing__AA.md) · [efficiency\_\_AA](../../operations/efficiency/efficiency__AA.md) · [agent\_instructions\_\_AA](../../agent_systems/agent_instructions/agent_instructions__AA.md) · [agent\_context\_loading\_\_best\_practices](../../agent_systems/agent_instructions/docs/agent_context_loading__best_practices.md) · [runbook\_writing\_\_runbook](../../pinfo/docs_system/docs/runbook_writing__runbook.md) · [meta\_tools\_\_HLD](../meta_tools/docs/meta_tools__HLD.md)

---

# How to choose a technique for something you need to write: the steps

When to read this: you have a job, a rule or a fact to write down for NN, and you haven't settled what form it should take: a tool, a prompt, a skill, a runbook, an instruction, or nothing new at all.

Who does it: any agent. meta\_tools\_manager keeps this page current.

Done when: one of the first three steps has ended the search, or you have named one form, checked that it pays, and opened the page that says how to write it, or you have found that nothing pays.

## Steps

The first three steps can end the search. If they don't, list the job's steps, which is the fourth, and take the first of the next three that fits: each one names a form. Then do the last two, whichever form you chose.

1. Look for one that exists. Search [tools\_\_list](../tools__list.md), [skills\_\_list](../skills__list.md) and the repo (git grep), and ask documentation-expert. If something does the job, use it and stop. If something does nearly the same job, agree with its owner to extend it (a tool gets an option, a doc gets a section), and stop. Two similar things drift apart, and every fix is then needed twice.
2. Is it a rule or a fact, and not a job? If following the rule takes several steps, or the rule only says how one job's result must look, it is part of a job: go to the next step. A fact or definition goes in the one doc that owns its subject, and you stop there; if you can't tell which doc, ask pinfo\_manager. For a rule, ask whether code can tell that it was broken. If code can, let code enforce it, by refusing the action or by undoing it afterwards: [agent\_context\_loading\_\_best\_practices](../../agent_systems/agent_instructions/docs/agent_context_loading__best_practices.md), section 3, says which way. If code can't, write the rule as an instruction: [agent\_instructions\_\_AA](../../agent_systems/agent_instructions/agent_instructions__AA.md), section 2, says where. If code can catch only some breaches, do both. Then do the last two steps.
3. It is a job. Will it come up again? If not, write nothing lasting. Do it now with the tools you have, and put the mechanical part in one throwaway script, because every separate tool call you make reads your whole context again.
4. List the job's steps and mark each one mechanical or judgment. A step is mechanical if you could write down a rule that gives the right answer every time: counting, parsing, committing, moving files, retrying. Any other step is judgment, such as deciding whether a comment was really answered.
5. Every step is mechanical: write a plain tool or a `meta_tool`, with no model in it. It is a `meta_tool` if an agent would otherwise do the job in several calls of its own. It is a plain tool if the agent would need only one call, or if no agent does the job at all, such as a cleanup run by a timer. The rules for writing both are in [tool\_and\_meta\_tool\_writing\_\_AA](../tool_and_meta_tool_writing__AA.md).
6. There are steps of both kinds, and the calling agent needs only the result, not what happens between the steps: write a `smart_meta_tool`, in which code does the mechanical steps and joins them up ([tool\_and\_meta\_tool\_writing\_\_AA](../tool_and_meta_tool_writing__AA.md)). If you are turning an existing prompt or skill into code plus focused prompts, the result is a `CPC` (`__CPC`) instead, built the same way. For each judgment step, ask what the model needs to see:
   1. Code can collect all of it beforehand: use a `CPC` step, which is one focused prompt between two pieces of code.
   2. The model has to search or read around to find it: use a `mini_agent` step with read-only tools. If a change is needed, the model writes the new text and code puts it in place.
   3. Only the calling agent or the user knows it: don't guess inside the tool. End the run there and return the question. The caller runs the tool again with the answer as an argument, so make a second run safe. If a timer runs the tool, send the question to the agent that owns the tool, who runs it again.
7. Every step is judgment, or the agent doing the job has to follow it from step to step: write instructions. Put any mechanical steps in a command that the instructions name. Take the first of these that fits:
   1. The job can be done from a short brief, without knowing what the agent that needs it has been doing: a prompt for a `mini_agent` ([mini\_agents\_\_HLD](../../agent_systems/mini_agents/docs/mini_agents__HLD.md)).
   2. Some doc or tool message that the agent sees anyway can point to the steps at the right moment: a runbook ([runbook\_writing\_\_runbook](../../pinfo/docs_system/docs/runbook_writing__runbook.md)). Agents load it only when they need it.
   3. Nothing would point to it, so the agent has to notice the moment itself: a skill. Named agents have its description in front of them on every turn, which is how they notice, and which costs tokens on every turn. [agent\_instructions\_\_AA](../../agent_systems/agent_instructions/agent_instructions__AA.md), section 2, compares a skill with the other kinds of instruction.
8. If you chose a tool of any kind, does it branch or loop? This changes how you build it, not which kind it is. If the steps run in one order, write them as ordinary code; skipping a step, trying one again or stopping at a failure doesn't change that. If a result chooses between different next steps, or sends the run back to an earlier one, lay the job out as a `state_machine`: small steps that each do one job and report one state, with the paths between them listed apart from the steps. Then a step can be replaced or moved without rewriting the others. Give every loop a limit, and report reaching it as a result of its own, never as success. Use the states that [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md) defines wherever one fits. NN has no shared program that runs a `__state_machine` JSON file yet, so for now list the paths in one table in the tool's own Python.
9. Check that it pays before you build it. Whatever you write must save more, in work or in harm avoided, than it costs to write, read and maintain. For a check or a refusal in code, use the test in [tool\_and\_meta\_tool\_writing\_\_AA](../tool_and_meta_tool_writing__AA.md), section 6. For a `meta_tool` of either kind, see [meta\_tools\_\_HLD](../meta_tools/docs/meta_tools__HLD.md), section 2.1. If a tool doesn't pay, do the job by hand. If enforcing a rule in code doesn't pay, write the rule as an instruction. If even the instruction doesn't pay, leave the rule out.

Code comes before a prompt in these steps because it is cheaper, can be tested, and gives the same answer every time. If you can't decide, ask meta\_tools\_manager.

## Gotchas

None recorded yet.
