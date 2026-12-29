Owner: agent_systems_manager

Parent: [agent\_systems\_\_AA](../../agent_systems__AA.md)

Read to use: agent\_tasks\_\_list (Drive only) · [user\_tasks\_list\_updating\_\_runbook](../../../user_experience/docs/user_tasks_list_updating__runbook.md) · [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md) · [NN\_\_AA](../../../../../NN__AA.md) · [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md)

Read to change: [agent\_tasks\_\_HLD](./agent_tasks__HLD.md)

---

# How to Propose, Price, Pick, Test and Finish a Larger Task

This page is for agents that propose, price, pick, test or finish a larger task on agent\_tasks\_\_list (Drive only). Its partner, for agents that change the list, its gate or its programs, is [agent\_tasks\_\_HLD](./agent_tasks__HLD.md).

Read this page for a larger task; read the introduction of agent\_tasks\_\_list (Drive only) for the table's format and commands, and for a small waiting job (such as "open this pull request once the `user` has signed agy in"), which alone needs no `NN_savings` or `NN_cost` and skips the stages.

## The Task Record

**When:** you add a task or change its row.

First check that the task belongs on this list:

- A job of a few minutes that waits for nobody: just do it, without a row.
- Scratch work for one session: use the task list that your `agent_binary` keeps ([named\_agent\_lifecycle\_\_HLD](../../named_agents/docs/named_agent_lifecycle__HLD.md), section 8).
- Something that needs the `user`: use user\_tasks\_\_list (Drive only). If a task waits for the `user`'s answer, it has a row here too, with `user` in `#blocked_by`.
- Everything else: use agent\_tasks\_\_list (Drive only), one row per task.

Each row has:

1. **ID and Title.** The ID is short, in kebab-case and unique in the table, because other rows cite the task by it. It can't be `user` or `event`. The title says what the task does, verb first, specific enough to grep.
2. **Owner.** The named agent doing the task ([agents\_roster](../../named_agents/agents_roster.md)), or `unclaimed`.
3. **$task\_progress.** The task's stage (see The Stages).
4. **`#blocked_by`.** NN-citations of the tasks that it waits on. The reader works out from this which tasks each one blocks. What else can stand here is below.
5. **`NN_savings` and `NN_cost`.** Two cells, each with a number of minutes, with "about" in front if it is an estimate. Leave both blank only as the introduction of agent\_tasks\_\_list (Drive only) allows. See The Cost-Benefit Line.
6. **Next step.** The one action that moves the task on, or what it waits for. Also a link to the evidence, which is whatever moved the task to its current stage: a research note, a prototype branch or an A/B report.

If you change an ID, change it in the other rows in the same write.

### What Else Can Stand in #blocked\_by

| **Write** | **When the task waits for** | **Also do** |
| --- | --- | --- |
| `user` | the `user`'s answer | Add the question to user\_tasks\_\_list (Drive only). Begin the next step with `Question:` and the question's heading, in quotes. |
| `event` | something else outside the table, such as another agent's work | Name it in the next step. |
| `PR-700` | a pull request of nedsnodes/NN | Nothing. It counts as come when it is merged, or closed without a merge. |
| `2027-01-02` or `2027-01-02T14:00` | a date, or a time in Pacific time | Give the reason, as below. A date without a time means 09:00 Pacific time. |

A date needs something real that sets it, such as an expiry, a supplier's switch-off or a job that runs once a week. Next step names it after the words "Date because:". "Later", "when it is calmer" or "after the other trial" is no reason: do the job now. If a date later than tomorrow has no "Date because:", or is moved later for the second time, due\_agent\_messages\_send asks you about it.

A count or a trial waits for a number of cases, not for a round week. Before you look at any result, write down how many cases show a real difference. Set the date to when that number is reached at today's pace, as "Date because: 270 cases, about 90 a day". Don't stop early because the first numbers look good.

Trials run at the same time, with halves that are drawn independently, for example from a different digit of the session ID. One waits for another only if both change the same sentence or the same step.

- `user` and `event` block until the row's owner removes them. If you own the row, do that once the answer or the event is in.
- The cell clears itself when all its pull requests and dates have come, all the tasks it names are over and nothing else blocks the row. due\_agent\_messages\_send then messages the owner and sets the cell to `none`.

## The Cost-Benefit Line

**When:** you propose or price a task, or have new evidence about one. A suggestion or an edit needs this line too. Each must clearly bring more benefit than it costs.

In the table, the cells `NN_savings` and `NN_cost` replace the line, and the reader works out the ratio. For a suggestion, an edit or a design, write the line like this:

`NN_savings: about S · NN_cost: about C (including maintenance of about N added lines) · Ratio: S/C`

Example: "`NN_savings`: about 600 (saves two re-reads of [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md) per session) · `NN_cost`: about 40 (about 40 lines to maintain) · Ratio: 15."

- [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md) says what counts in `NN_savings` and in `NN_cost`.
- Leave the one-time cost of building out of `NN_cost`: it counts below, under "When it passes". But count the upkeep of the lines of code, because they cost something every day they exist.
- If you know only what the agents' work costs in dollars, count $5 as 10 million tokens, so $1 a day is 200 minutes. (Measured on 2026-12-26: about $4.55 per 10 million tokens in the managers' sessions on ned-box.)
- Estimate again whenever a stage produces new evidence. The order of work follows the latest estimate.

**When it passes:** a task passes if its `NN_value` is clearly more than it costs to build, test and review once, counted in the same minutes ([NN\_\_AA](../../../../../NN__AA.md), section 10). The programs don't check that, so whoever prices the task does, and writes that one-time cost in Next step. The ratio of `NN_savings` to `NN_cost` must pass too. An estimate must still pass if the savings turn out to be half as large and the cost twice as high. So the ratio must be:

- above 4 when either number is an estimate, marked "about";
- 1.5 or more when both numbers were measured.

If you can't tell whether it passes, see When You Aren't Sure.

## The Stages

**When:** you move a task on, finish it or drop it. A task goes through these stages in order, and its $task\_progress names the one it is in.

| **$task\_progress** | **Means** | **Moves on when** |
| --- | --- | --- |
| $agent\_task\_proposed | Written down with a one-line why. | Whoever proposed it fills in `NN_savings` and `NN_cost`. |
| $agent\_task\_priced | Has a cost-benefit estimate. | The ratio passes. |
| $agent\_task\_researched | Existing tools, docs and past experiments are checked. A mini-test or prototype was run in a sandbox (see The Sandbox Rule). The estimate is redone with what was learned. | The new ratio still passes, and a realistic test is designed. |
| $agent\_task\_tested | Tested in realistic conditions, by an A/B run or a live test. | The test ran to completion and its result is linked as evidence. |
| $agent\_task\_vetted | Judged on the test's evidence by an agent that did not run the test: did it work, and does the measured ratio still pass? | It lands through the normal PR or doc review. |
| $agent\_task\_done | Landed on main or in the master Google Docs. | Final. |
| $agent\_task\_dropped | Stopped at any stage because the ratio failed, the `user` said no or another task covers it. | Final. Reopen only with new evidence. |

**Changing the stage:** set the $task\_progress cell with table\_cell\_set, with the old stage in `"expect"`, as when you claim a row (see Picking a Task).

**Running a realistic test:** typically, test on a fork of a warm agent that already carries a large real context.

- Fork a Claude session with agent\_session\_fork, as [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md), section 3, says. It runs the fork in a throwaway worktree without a GitHub login. The section also says when you may fork a Codex session.
- The A/B benchmark program is `src/nn/operations/efficiency/ab_benchmark_run.py`.
- [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md) says how experiments are run and budgeted. [test\_systems\_\_AA](../../../test_systems/test_systems__AA.md) says where tests run.

**If a test fails or settles nothing, or the vetter or a reviewer says no:** set the task back to $agent\_task\_researched with what was learned. Drop it if its ratio no longer passes.

**Skipping stages:**

- A task may go straight from $agent\_task\_priced to $agent\_task\_done, relying on the normal review, when all three hold:
  - it is reversible from Git or Drive history;
  - its cost line is small and its benefit is plain on reading (a typo, a broken link, a one-line rule clarification);
  - a test would cost more than being wrong.
- A task with nothing to measure, such as a new wording in a doc, goes from $agent\_task\_researched straight to $agent\_task\_done.

**If the task needs the `user`'s approval** ([user\_tasks\_list\_updating\_\_runbook](../../../user_experience/docs/user_tasks_list_updating__runbook.md) §5): it waits for it at any stage, with `user` in its `#blocked_by`.

**Finishing a task you own:**

1. Put any result that is still needed on its proper page.
2. Delete the row.
3. Leave the task's ID in the other rows' `#blocked_by`. A task whose row is gone counts as over, so those rows' owners are told and the cells are cleared.

**Dropping a task:** at any stage, you can drop it as soon as its ratio fails.

1. First change or drop the rows that needed its result, because they would otherwise count it as over. Message the owner of each row that waits for it with SendMessage, which starts a parked agent.
2. The row's owner deletes the row as for a finished task. It stays only if someone would otherwise start the task again, with the reason in Next step.

## Picking a Task

**When:** you are a named agent with nothing left to do, before you park, if your instructions say that you pick tasks. [agent\_systems\_\_AA](../../agent_systems__AA.md) has the command for picking and claiming.

1. **Run the reader**, agent\_tasks\_next\_unblocked\_find, with `--pickable-by`. It applies these rules:
   - It returns your own open rows, whatever their stage and ratio, and unclaimed rows at $agent\_task\_priced or later whose ratio passes.
   - It never returns another agent's row, or an unclaimed row that is still $agent\_task\_proposed. Never take one of those.
   - It never returns a task blocked by `user`, `event`, a date, a pull request or another open task.
   - The highest ratio comes first. Equal ratios are ordered by how many open tasks each one blocks. Tasks without `NN_savings` and `NN_cost` come last.
2. **Take the task with the highest long-term benefit-to-cost ratio.** Among close ratios, and among tasks without one, prefer a task that helps `NN` improve itself ([NN\_\_AA](../../../../../NN__AA.md), section 10), then the task that blocks the most others.
3. **Claim it if it is unclaimed.** Set its Owner cell to your own name with table\_cell\_set, and add `"expect": "unclaimed"`, so that the write is refused if another agent was faster.

**What goes wrong:**

- The claim is refused, because the cell has changed: usually another agent claimed the row first. Pick again.
- The reader stops with an error that names the problem: a row breaks the table's format, two rows have the same ID, or an open task past $agent\_task\_proposed has no `NN_savings` and `NN_cost`.
- A row's owner is stuck or retired: nn-leader gives the row to another agent or sets it back to `unclaimed`.

If you assign a row to another agent, message that agent with SendMessage, which starts a parked agent.

## When You Aren't Sure

**When:** the estimate is too uncertain to tell whether a task passes. Don't guess.

- **Ask nn-leader**, who also decides whether a new tool is worth its cost. While you wait, keep `event` in the task's `#blocked_by`, so that no agent picks it.
- **If AGENTS says that the task needs the `user`'s approval, wait for the `user`**, with `user` in `#blocked_by`.
- **Remove `event` or `user` once the answer is in.**

For any question to the `user`:

1. Write an anchored comment in the doc that holds the task or its design. Say what you are unsure of and what you recommend.
2. Add the question to user\_tasks\_\_list (Drive only), with a link to that doc. If no doc fits, the question stands on the list alone.

## The Sandbox Rule

**When:** you test or prototype anything.

- **You may test on your own copies:** forks of warm agents, branches and worktrees that you made, and copies of docs.
- Don't test on live state: running programs and services, and messages to people or other agents.
- **Never test on** another agent's worktree, branch or files, or on the `user`'s files.
- The ground rules in [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md) §2 still apply: never touch live state, pre-register, budget caps, report rather than act.
- What needs the `user`'s approval still needs it.
