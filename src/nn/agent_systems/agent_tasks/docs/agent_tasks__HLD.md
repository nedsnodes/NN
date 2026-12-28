Owner: agent_systems_manager

Parent: [agent\_systems\_\_AA](../../agent_systems__AA.md)

Read to use: agent\_tasks\_\_list (Drive only) · [user\_tasks\_list\_updating\_\_runbook](../../../user_experience/docs/user_tasks_list_updating__runbook.md) · [NN\_principles](../../../common/docs/NN_principles.md)

Read to change: agent\_systems\_\_contract (Drive only) · [named\_agent\_lifecycle\_\_HLD](../../named_agents/docs/named_agent_lifecycle__HLD.md) · agent\_waits\_\_HLD (Drive only)

Scope: the shared list of work NN's agents do (agent\_tasks\_\_list (Drive only)), the record each task carries, the cost-benefit gate every task passes from proposal to done, how tasks are prioritized, and where uncertainty goes. Out of scope: what needs the user ([user\_tasks\_list\_updating\_\_runbook](../../../user_experience/docs/user_tasks_list_updating__runbook.md)), how experiments are run and budgeted ([benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md)), and where tests run ([test\_systems\_\_AA](../../../test_systems/test_systems__AA.md)). If you only add, take or finish a task, the introduction of agent\_tasks\_\_list (Drive only) is enough.

## 1. Why

A suggestion, an edit or a task must bring much more benefit than it costs, and carries a cost-benefit line. If you're not sure that it does, section 5 says what to do. Work goes in the order of the best long-term benefit-to-cost ratio, and each task passes a gate: does it make sense, and is the research, small test or prototype done?

Named agents divide and conquer NN's work by picking tasks from one shared list. This doc says what a task on that list looks like and the gate it passes, so that every task that lands has earned its cost, and tasks that can't earn it are dropped early and cheaply.

## 2. The Task Record (#aspirational)

agent\_tasks\_\_list (Drive only) is a Drive doc with one record per task, kept as one table. Each record has:

1. ID and Title: a short kebab-case ID, unique in the table, by which other rows cite the task; and what the task does, verb first, specific enough to grep.
2. Owner: the named agent doing it ([agents\_roster](../../named_agents/agents_roster.md)), or "unclaimed".
3. $task\_progress: where it is in the gate (section 3).
4. `#blocked_by` and `#blocking`: NN-citations of the tasks it waits on and the tasks waiting on it, kept cross-linked as the [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md) defines them. `#blocked_by` may also name the reserved ID user, meaning the task waits on the user's answer (add the question to user\_tasks\_\_list (Drive only), and begin the next step with Question: and its heading, in quotes). A pull request of nedsnodes/NN (PR-700) or a date (2027-01-02, or 2027-01-02T14:00, Pacific time) can stand there too: when all of them have come, all the tasks it names are over and nothing else blocks the row, agent\_task\_waits\_check messages the owner and sets the cell to none (agent\_systems\_\_contract (Drive only), section 16). The other reserved ID, event, means that the task waits on something else outside the table, such as another agent's work, which its next step names. user and event always block until the row's owner, once the answer or the event is in, removes them, and no task may use either as its ID.
5. Cost-benefit line: "`NN_savings`: about S · `NN_cost`: about C (including maintenance of about N added lines) · Ratio: S/C". What counts in each of the two is in [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md). If you know only what the agents' work costs in dollars, count $5 as 10 million tokens, so $1 a day is 200 minutes (measured on 2026-12-26: about $4.55 per 10 million tokens in the managers' sessions on ned-box). The initial implementation is ignored except as lines of code, which carry a maintenance cost every day they exist. The ratio passes if it is 5 or more.
6. Evidence: a link to whatever moved the task to its current stage (a research note, a prototype branch, an A/B report).
7. Next step: the one action that moves the task on, or what it waits for. For a dropped row that stays (section 3), the reason.

Example cost-benefit line: "`NN_savings`: about 600 (saves two re-reads of [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md) per session) · `NN_cost`: about 40 (about 40 lines to maintain) · Ratio: 15."

A plain-code reader, agent\_tasks\_next\_unblocked\_find, reads agent\_tasks\_\_list (Drive only) and returns, for a given owner (--owner), for an agent that wants its next task (--pickable-by, which applies the picking rules in section 4) or for anyone, the open tasks, highest ratio first, that wait for nothing (a task blocked by user, event, a date, a pull request or another open task is never returned). A task whose row is gone counts as over. So whoever finishes a task leaves its ID in the other rows' `#blocked_by`, because agent\_task\_waits\_check then tells their owners and clears the cells. Whoever drops a task first changes or drops the rows that needed its result, and whoever changes an ID changes it in the other rows in the same write. The reader stops with an error that names the problem if a row breaks the table's format, if two rows have the same ID, or if an open task past $agent\_task\_proposed has no `NN_savings` and `NN_cost`. It doesn't check whether a task went through its stages. Plain code, not a prompt: sorting and filtering are mechanical.

## 3. The Gate (#aspirational)

Every task moves through these stages in order; its $task\_progress names the one it is in. Any stage can end in $agent\_task\_dropped as soon as the ratio fails, with the reason recorded, so a task that fails early costs only the stages it reached. If a test fails or settles nothing, or the vetter or a reviewer says no, the task goes back to $agent\_task\_researched with what was learned, and is dropped if its ratio no longer passes.

| **$task\_progress** | **Means** | **Moves on when** |
| --- | --- | --- |
| $agent\_task\_proposed | Written down with a one-line why. | Whoever proposed it fills in the cost-benefit line. |
| $agent\_task\_priced | Has a cost-benefit estimate. | The benefit far exceeds the cost. If the estimator is unsure, the task waits for an answer (section 5). |
| $agent\_task\_researched | Homework done: existing tools, docs and past experiments checked, and a mini-test or prototype run in a sandbox (section 6); the estimate is redone with what was learned. | The re-estimated ratio still passes, and a realistic test is designed. |
| $agent\_task\_tested | Tested in realistic conditions: an A/B run or a live test, typically on a fork of a warm agent already carrying a large real context ([benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md)). The result is recorded as evidence. | The test ran to completion and its evidence is linked. |
| $agent\_task\_vetted | Judged on the test's evidence by an agent that did not run the test: did it work, and does the measured ratio still pass? | It lands through the normal PR or doc review. |
| $agent\_task\_done | Landed on main or in the master Google Docs. Its owner then deletes the row, after putting any result that is still needed on its proper page, and leaves its ID in the other rows' `#blocked_by`: the list holds open tasks only, because agents read all of it. | Terminal. |
| $agent\_task\_dropped | Stopped at any stage because the ratio failed, the user said no or another task covers it. Its owner deletes the row in the same way. It stays, with the reason in Next step, only if someone would otherwise start the task again. | Terminal; reopen only with new evidence. |

Vetting comes after testing because nothing can be judged good or bad until it actually works; many tasks fail the ratio during testing and never need vetting at all.

A small waiting job, such as "open this pull request once the user has signed agy in", skips the gate: its row is $agent\_task\_proposed, with what it waits for in `#blocked_by`, no `NN_cost`, and its next step. Its owner adds the row when the wait starts, does the job when the wait ends, and then deletes the row. A job of a few minutes that waits for nobody doesn't go on the list; the agent just does it. agent\_tasks\_\_list (Drive only) has the commands for adding and deleting rows.

Small, obviously cheap tasks skip stages, so the gate never costs more than it saves. A task may go straight from $agent\_task\_priced to $agent\_task\_done, relying on the normal review, when all three hold: it is reversible from Git or Drive history; its cost line is small and its benefit is plain on reading (a typo, a broken link, a one-line rule clarification); and a test would cost more than being wrong. A task with nothing to measure, such as a new wording in a doc, goes from $agent\_task\_researched straight to $agent\_task\_done. Only small waiting jobs need no cost-benefit line. A task that needs the user's approval ([user\_tasks\_list\_updating\_\_runbook](../../../user_experience/docs/user_tasks_list_updating__runbook.md) §5) waits for it at any stage, with user in its `#blocked_by`.

## 4. Prioritization

Work the open, unblocked task with the highest long-term benefit-to-cost ratio first. Among close ratios, prefer the task that blocks the most others. Re-estimate a task's ratio whenever a stage produces new evidence; the order follows the latest estimate.

Picking a task: a named agent with nothing left to do runs agent\_tasks\_next\_unblocked\_find before it parks. It takes the task with the highest ratio among its own rows and the unclaimed rows at $agent\_task\_priced or later whose ratio passes (section 2). It never takes a row owned by another agent, or an unclaimed row that is still $agent\_task\_proposed. It claims an unclaimed row by setting the row's Owner cell from unclaimed to its own name, with a compare-and-swap cell write. If another agent claimed the row first, that write is refused, and the agent picks again. It records each $task\_progress change the same way. If a row's owner is stuck or retired, nn-leader gives the row to another agent or sets it back to unclaimed. Whoever assigns a row to an agent, or drops a task that a row waits for, messages that row's owner with SendMessage, which starts a parked agent.

## 5. Where Uncertainty Goes

When an agent isn't sure that a task passes, because the estimate is too uncertain, it doesn't guess: it asks nn-leader, who also decides whether a new tool is worth its cost. If the task would change a rule that the user set, it waits for the user, because only they can decide that. While the task waits, the agent keeps user in its `#blocked_by`, or event if it asked nn-leader, so that no agent picks it, and removes it once the answer is in. For a question to the user, it says what it is unsure of and what it recommends in an anchored comment in the doc that holds the task or its design, and adds the question to user\_tasks\_\_list (Drive only), with a link to that doc. If no doc fits, the question stands on the list alone.

## 6. The Sandbox Rule

Except for live state (running programs and services, and messages to people or other agents), your own copies are fair game for testing: forks of warm agents, branches and worktrees that you made, and copies of docs. Never test on another agent's worktree, branch or files, or on the user's files. This extends the ground rules in [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md) §2 (never touch live state, pre-register, budget caps, report rather than act), which still apply. What needs the user's approval still needs it.

## 7. What Exists Today

Live (`#live`): the A/B benchmark program (src/nn/operations/efficiency/ab\_benchmark\_run.py); forking a warm agent's session (claude --resume ID --fork-session, codex exec fork ID; measured in [cold\_read\_\_HLD](../../../pinfo/prose_review/cold_read/docs/cold_read__HLD.md)); the `#blocked_by` and `#blocking` tags ([NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md)); user\_tasks\_\_list (Drive only).

Live (`#live`): the agent\_tasks\_\_list (Drive only) doc; the agent\_tasks\_next\_unblocked\_find reader (src/nn/agent\_systems/agent\_tasks/), which reads that doc's table; a safe way to claim a row or change its $task\_progress (table\_cell\_set in nn-gdocs doc\_change\_list\_apply, which refuses if the cell changed since it was read); and picking the next task from the list, for agents whose instructions say so (8 of 24 managers on 2026-12-24).

Aspirational (`#aspirational`): the gate's stages above as a habit every agent follows, and every named agent picking its next task from the list.

## 8. Other Task Lists

The task list that an `agent_binary` keeps is scratch work for one session ([named\_agent\_lifecycle\_\_HLD](../../named_agents/docs/named_agent_lifecycle__HLD.md), section 8). user\_tasks\_\_list (Drive only) lists only what needs the user. agent\_tasks\_\_list (Drive only) is the shared, cross-agent list of everything else.
