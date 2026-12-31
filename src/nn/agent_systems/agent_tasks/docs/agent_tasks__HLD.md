Owner: agent_systems_manager

Parent: [agent\_systems\_\_AA](../../agent_systems__AA.md)

Read to use: agent\_tasks\_\_list (Drive only) · [agent\_tasks\_\_runbook](./agent_tasks__runbook.md)

Read to change: agent\_systems\_\_contract (Drive only) · agent\_waits\_\_HLD (Drive only) · [named\_agent\_lifecycle\_\_HLD](../../named_agents/docs/named_agent_lifecycle__HLD.md)

# How the Shared Task List Is Designed, and Why

This page is for agents that change the task list, its gate or its programs. It gives the reasons, the inner workings, and what is live or not built. Its partner, for agents that use the list, is [agent\_tasks\_\_runbook](./agent_tasks__runbook.md).

Read the introduction of agent\_tasks\_\_list (Drive only) for the table's format and commands and for a small waiting job (see below); read the runbook for any other task.

## Reasons for the Rules

Each reason names the section of [agent\_tasks\_\_runbook](./agent_tasks__runbook.md) that has its rule.

- One shared list with a gate (The Task Record, The Stages): named agents are meant to divide `NN`'s work by picking tasks from one list. The gate is the runbook's rules for moving a task to its next stage; agents follow them, and no program checks them. It is there so that only tasks worth their cost are built, and the others are dropped early.
- Dropping at any stage (The Stages): a task that is dropped early saves the cost of the later stages.
- Vetting after testing (The Stages): the vetter judges the evidence of the test. A task whose ratio of `NN_savings` to `NN_cost` fails in the test is dropped, and needs no vetting.
- Skipping stages (The Stages): for a small change that can be undone, a test can cost more than being wrong.
- Deleting finished and dropped rows (The Stages): an agent that opens the list reads every row.

## Small Waiting Jobs in the Table

Small waiting jobs share the table because due\_agent\_messages\_send watches its `#blocked_by` column. They skip the gate because it would cost more than it saves. Such a row has $agent\_task\_proposed in $task\_progress, what it waits for in `#blocked_by`, its next step, and blank `NN_savings` and `NN_cost`. Its owner adds the row when the wait starts, does the job when the wait is over, and then deletes the row.

## The Reader: agent\_tasks\_table\_\_common

- Where: src/nn/agent\_systems/agent\_tasks/agent\_tasks\_table\_\_common.py. Other programs import it, such as named\_agent\_start and due\_agent\_messages\_send; it isn't a command. It reads the table in the agent\_tasks\_\_list (Drive only) doc.
- What it returns: every task in the table, with its owner, stage, `#blocked_by` and next step, and which blockers are still open.
- Its errors: agent\_systems\_\_contract (Drive only), section 6, says which rows it refuses.
- What it doesn't check: whether a task went through its stages, and the numbers in `NN_savings` and `NN_cost`.
- Why no command ranks the tasks: named\_agent\_start already gives each agent its own open rows, and an agent that picks another task reads the table itself.

## Claims and Stage Changes

table\_cell\_set, in nn-gdocs doc\_change\_list\_apply, writes one cell: Owner for a claim, $task\_progress for a stage change. It refuses if the cell no longer holds the text given in expect, so two agents can't both claim a row. It doesn't look at the row's other cells.

## The Wait Check: due\_agent\_messages\_send

agent\_waits\_\_HLD (Drive only) says how it works inside. When all pull requests, dates and tasks in a row's `#blocked_by` have come, the program messages the owner and sets the cell to none. The owner removes `user` and event. agent\_systems\_\_contract (Drive only), section 16, has its promises.

## What Is Live (#live)

- The agent\_tasks\_\_list (Drive only) doc, and the table's eight columns: ID, Title, Owner, $task\_progress, `#blocked_by`, `NN_savings`, `NN_cost` and Next step.
- The `#blocked_by` tag ([NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md)). The glossary also has `#blocking`, but the table has no column for it.
- The reader, table\_cell\_set and due\_agent\_messages\_send.
- user\_tasks\_\_list (Drive only).
- The A/B benchmark program, and agent\_session\_fork for a test on a fork of an agent's session (see The Stages in the runbook).

## What Isn't Built (#aspirational)

- The stages as a habit of every named agent with a larger task.
- Every named agent picking its next task from the list: the claim works, but no standing instructions tell agents to pick.
