Owner: agent_systems_manager

Parent: [agent\_systems\_\_AA](../../agent_systems__AA.md)

Read to use: agent\_tasks\_\_list (Drive only) · [agent\_tasks\_\_runbook](./agent_tasks__runbook.md)

Read to change: agent\_systems\_\_contract (Drive only) · agent\_waits\_\_HLD (Drive only) · [named\_agent\_lifecycle\_\_HLD](../../named_agents/docs/named_agent_lifecycle__HLD.md)

# How the Shared Task List Is Designed, and Why

This page is for agents that change the task list, its gate or its programs. It gives the reasons, the inner workings, and what is live or not built. Its partner, for agents that use the list, is [agent\_tasks\_\_runbook](./agent_tasks__runbook.md).

Read the introduction of agent\_tasks\_\_list (Drive only) for a small waiting job and for the table's format and commands; read the runbook for a larger task.

## Reasons for the Rules

Each reason names the section of [agent\_tasks\_\_runbook](./agent_tasks__runbook.md) that has its rule.

- One shared list with a gate (The Task Record, The Stages): named agents divide and conquer `NN`'s work by picking tasks from one list. The gate makes sure that every task that lands has earned its cost, and that tasks that can't earn it are dropped early and cheaply.
- Dropping at any stage (The Stages): a task that fails early costs only the stages it reached.
- Vetting after testing (The Stages): nothing can be judged good or bad until it actually works. Many tasks turn out during testing to have too low a ratio of `NN_savings` to `NN_cost`, and never need vetting at all.
- Skipping stages (The Stages): the gate must never cost more than it saves.
- Deleting finished and dropped rows (The Stages): the list holds open tasks only, because agents read all of it.

## Small Waiting Jobs in the Table

Small waiting jobs share the table but skip the gate. Such a row is $agent\_task\_proposed, with what it waits for in `#blocked_by`, no `NN_cost`, and its next step. Its owner adds the row when the wait starts, does the job when the wait ends, and then deletes the row.

## The Reader: agent\_tasks\_next\_unblocked\_find

- Where: src/nn/agent\_systems/agent\_tasks/. It reads the table in the agent\_tasks\_\_list (Drive only) doc.
- What it can be asked for: the open tasks that wait for nothing, for a given owner (--owner), for an agent that wants its next task (--pickable-by) or for anyone.
- Its filter, order and errors: see Picking a Task in the runbook.
- What it doesn't check: whether a task went through its stages.
- Why it is plain code, not a prompt: sorting and filtering are mechanical.

## Claims and Stage Changes

table\_cell\_set, in nn-gdocs doc\_change\_list\_apply, writes the cell. It refuses if the cell no longer holds the text given in expect, which makes it safe to claim a row or change its $task\_progress.

## The Wait Check: due\_agent\_messages\_send

agent\_waits\_\_HLD (Drive only) says how it works inside. agent\_systems\_\_contract (Drive only), section 16, has its promises.

## What Is Live (#live)

- The agent\_tasks\_\_list (Drive only) doc, and the table's eight columns: ID, Title, Owner, $task\_progress, `#blocked_by`, `NN_savings`, `NN_cost` and Next step.
- The `#blocked_by` tag ([NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md)). The glossary also has `#blocking`, but the table has no column for it.
- The reader, table\_cell\_set and due\_agent\_messages\_send.
- user\_tasks\_\_list (Drive only).
- The A/B benchmark program and forking a warm agent's session (The Stages in the runbook has the path and commands).

The reader and the claim work, but no agent's instructions tell it to pick tasks today.

## What Isn't Built (#aspirational)

- The stages as a habit of every agent.
- Every named agent picking its next task from the list.

## What the Runbook Is For

[agent\_tasks\_\_runbook](./agent_tasks__runbook.md) holds the rules on the record, the gate and the order of work for an agent with a larger task. What needs the `user` is in [user\_tasks\_list\_updating\_\_runbook](../../../user_experience/docs/user_tasks_list_updating__runbook.md), how experiments are run and budgeted in [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md), and where tests run in [test\_systems\_\_AA](../../../test_systems/test_systems__AA.md).
