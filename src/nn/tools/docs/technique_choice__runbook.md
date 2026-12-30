Owner: meta_tools_manager

Parent: [tools\_\_AA](../tools__AA.md)

Read to use: [tool\_and\_meta\_tool\_writing\_\_AA](../tool_and_meta_tool_writing__AA.md) · [runbook\_writing\_\_runbook](../../pinfo/docs_system/docs/runbook_writing__runbook.md) · [pinfo\_\_runbook](../../pinfo/docs/pinfo__runbook.md) · [agent\_instructions\_\_AA](../../agent_systems/agent_instructions/agent_instructions__AA.md) · [meta\_tools\_\_AA](../meta_tools/meta_tools__AA.md) · [mini\_agent\_kind\_change\_\_runbook](../../agent_systems/mini_agents/docs/mini_agent_kind_change__runbook.md)

Read to change: [meta\_tools\_\_HLD](../meta_tools/docs/meta_tools__HLD.md)

---

# How to choose a technique for something you need to write: the steps

When to read this: you have a job, a rule or a fact to write down for NN, and you haven't settled what form it should take: a tool, a prompt, a skill, a runbook, an instruction, or nothing new at all.

Who does it: any agent. meta\_tools\_manager keeps this page current.

Done when: the tree has ended at "stop", and you have done what the lines that you took say. If that was to write something, section 7 names the page that says how.

## The decision tree

Start at 1. In each step, take the first line that fits. The sections below have the details of each step.

\`\`\`

1\. Does something do this already?

yes -\> use it; stop

nearly, and its owner agrees to an extension that pays -\> extend it; stop

no, or it can't be extended -\> 2

2\. What do you want to write down?

a rule for more than one job: what agents must do or must not do -\> 3

a fact or a definition -\> put it in the one doc that owns its subject; stop

a job -\> 4

3\. A rule. Which is the first of these that is possible?

code follows it for the agents, or stops or undoes the mistake -\> 7

code sends the agent a message at the moment when the rule matters -\> 7

the command's --help says it -\> 7

a page says it -\> 7

4\. A job. Will it come up again?

no -\> do it now, without writing a tool or instructions for it; stop

yes -\> list its steps, mark each one mechanical or judgment -\> 5

5\. Does the agent that needs the job done need only its result?

yes, and every step is mechanical -\> a plain tool or a meta\_tool -\> 7

yes, and there are steps of both kinds -\> a smart\_meta\_tool or a CPC -\> 7

yes, and every step is judgment -\> a prompt for a mini\_agent -\> 7

no, it has to do or follow the steps itself -\> instructions -\> 6

6\. Instructions. Does something that the agent reads at that moment anyway point to them, or can you make it do so?

yes -\> a runbook -\> 7

no, the agent has to notice the moment by itself -\> a skill -\> 7

7\. Does it save more than it costs?

yes -\> write it; stop

no, and it is a rule -\> take the next way in 3, or leave the rule out if none is left; stop

no, and it is a job -\> write nothing; do the job by hand, or not at all; stop

\`\`\`

If you can't decide, ask meta\_tools\_manager.

## 1. Look for one that exists

Search [tools\_\_list](../tools__list.md), [skills\_\_list](../skills__list.md) and the repo (git grep), and ask the docs (the ask-docs skill). A near match is worth extending, for example with an option or a new section, because two similar things drift apart. Unless the extension is small, both to make and to maintain, ask first whether it pays, as in step 7.

## 2. Rule, fact or job

- A rule that is only about one job is part of that job. A rule that takes several steps to follow is a job itself.
- If no doc owns the subject of a fact, or you can't tell which one does, ask pinfo\_manager.

## 3. A rule

[pinfo\_\_runbook](../../pinfo/docs/pinfo__runbook.md), under Get Agents to Follow a Rule, explains the four ways and says which page a rule goes on. If code can catch only some of the mistakes, ask step 7 about the code, and write the rule on a page whatever the answer.

## 4. The steps of a job

A step is mechanical if you could write down a rule that gives the right answer every time: counting, parsing, committing, moving files, trying again. Any other step is judgment, such as deciding whether a comment was really answered. Split a step that is partly both.

## 5. A tool, a prompt or instructions

If the agent needs only the result, choose between the tools by what they replace. [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md) defines them.

- A plain tool replaces a single call, or does a job that no agent does, such as a cleanup run by a timer.
- A `meta_tool` replaces several tool calls that an agent would otherwise make. If at least one of its steps asks a model for a judgment, it is a `smart_meta_tool`.
- A `CPC` replaces a prompt or skill that agents follow, also one that tells them to make several tool calls.

It is a sign that a judgment fits in a tool if it needs detailed rules of its own but hardly anything about the rest of `NN`. The tool then holds those rules, and the agents that call it needn't read them. Where the judgment's information comes from decides how the tool gets it:

- Code can collect all of it: one focused prompt between two pieces of code.
- The model has to search for it: a `mini_agent` with read-only tools.
- Only the calling agent or the `user` knows it: the tool returns the question before it changes anything, and is run again with the answer.

If the agent has to follow the steps itself, still put the mechanical ones in commands that the instructions name.

## 6. A runbook or a skill

- Runbook: agents read it when a page, a tool's message or another skill points to it at the right moment.
- Skill: named agents have its description in front of them on every turn. That is how they notice the moment, and it costs tokens on every turn.

A tool that agents start has to be found too. Name its command in what they read at the moment when they need it, such as a step of a skill or the output of the tool that they run before it. Agents seldom think of a tool from a list. If they read nothing at that moment, write a short skill that names the command.

## 7. Does it pay, and how to write it

It pays if its `NN_value` over 1000 days, with the harm that it avoids, is clearly more than it costs to write ([NN\_\_AA](../../../../NN__AA.md), "Do the most valuable work first").

- Tool of any kind, or a check, a message or a --help in code: [tool\_and\_meta\_tool\_writing\_\_AA](../tool_and_meta_tool_writing__AA.md). Its section 6 has the test for a check, and [meta\_tools\_\_AA](../meta_tools/meta_tools__AA.md), section 3, says which meta-tools don't pay. If results in the tool choose between different next steps, or send it back to an earlier one, write it as a `state_machine` ([meta\_tools\_\_HLD](../meta_tools/docs/meta_tools__HLD.md), section 5). Trying a failed step again, or ending the run at a failure, doesn't count as a choice: ordinary code is enough for that.
- Prompt for a `mini_agent`: [mini\_agent\_kind\_change\_\_runbook](../../agent_systems/mini_agents/docs/mini_agent_kind_change__runbook.md).
- Runbook: [runbook\_writing\_\_runbook](../../pinfo/docs_system/docs/runbook_writing__runbook.md).
- Skill, or a rule on a page: [agent\_instructions\_\_AA](../../agent_systems/agent_instructions/agent_instructions__AA.md).

## Gotchas

None recorded yet.
