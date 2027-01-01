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
- Scratch work for one session: use the task list that your `agent_binary` keeps ([named\_agent\_lifecycle\_\_HLD](../../named_agents/docs/named_agent_lifecycle__HLD.md), section 7).
- A question, a decision, a review or a job for the `user`: put it on user\_tasks\_\_list (Drive only). If work of yours waits for it, that work also gets a row on agent\_tasks\_\_list (Drive only), with `user` in `#blocked_by`.
- Everything else: use agent\_tasks\_\_list (Drive only), one row per task.

Each row has:

1. **ID and Title.** The ID is short, in kebab-case and unique in the table, because other rows cite the task by it. It can't be `user` or `event`. The title says what the task does, verb first, specific enough to grep.
2. **Owner.** The named agent doing the task ([agents\_roster](../../named_agents/agents_roster.md)), or `unclaimed`.
3. **$task\_progress.** The task's stage (see The Stages).
4. **`#blocked_by`.** NN-citations of the tasks that it waits on. The reader works out from this which tasks each one blocks, so leave the row of a blocking task as it is.
5. **`NN_savings` and `NN_cost`.** Two cells, each with a number of minutes, with "about" in front if it is an estimate.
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

A count or a trial waits for a number of cases, not for a round week. Before you look at any result, write down how many cases show a real difference. Set the date to when that number is reached at today's pace, as "Date because: 270 cases, about 90 a day". If there are too few cases on that day, move the date. Don't stop early because the first numbers look good.

Trials run at the same time, with halves that are drawn independently, for example from a different digit of the session ID. One waits for another only if both change the same sentence or the same step.

- `user` and `event` block until the row's owner removes them. If you own the row, do that once the answer or the event is in.
- The cell clears itself when all its pull requests and dates have come, all the tasks it names are over and nothing else blocks the row. due\_agent\_messages\_send then messages the owner and sets the cell to `none`.

## The Cost-Benefit Line

**When:** you propose or price a task, or have new evidence about one. A suggestion or an edit needs this line too.

In the table, the cells `NN_savings` and `NN_cost` replace the line, and whoever reads the row works out the ratio. For a suggestion, an edit or a design, write the line like this:

`NN_savings: about S · NN_cost: about C (including maintenance of about N added lines) · Ratio: S/C`

Example: "`NN_savings`: about 600 (saves two re-reads of [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md) per session) · `NN_cost`: about 40 (about 40 lines to maintain) · Ratio: 15."

- [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md) says what counts in `NN_savings` and in `NN_cost`.
- Leave the one-time cost of building out of `NN_cost`: it counts below, under "When it passes". But count the upkeep of the lines of code, because they cost something every day they exist.
- If you know only what the agents' work costs in dollars, count $5 as 10 million tokens, so $1 a day is 200 minutes. (Measured on 2026-12-26: about $4.55 per 10 million tokens in the managers' sessions on ned-box.)
- Estimate again whenever a stage produces new evidence.

**When it passes:** a task passes if its `NN_value` is clearly more than it costs to build, test and review once, counted in the same minutes ([NN\_\_AA](../../../../../NN__AA.md), section 10). The programs don't check that, so whoever prices the task does, and writes that one-time cost in Next step. The ratio of `NN_savings` to `NN_cost` must pass too. An estimate must still pass if the savings turn out to be half as large and the cost twice as high. So the ratio must be:

- above 4 when either number is an estimate, marked "about";
- 1.5 or more when both numbers were measured.

## Go Live in Growing Shares

When: something new is ready, such as a tool, a check, a prompt or a page. It has been checked as its kind needs (code: review and tests; prose: the cold read that [prose\_review\_\_AA](../../../pinfo/prose_review/prose_review__AA.md) asks for), and it can be switched off again.

The default: everybody uses the newest version at once, for a page with its pending suggestions in it, unless anyone with its link can open the page: its suggestions stay out until the `user` accepts them. Don't hold it back for a trial on old data, or until the `user` has seen it.

Start with a share only if at least one of these holds, and name it in the task's row. One gives 50%, two 25%, three 12% and four 6%:

- You doubt that it brings more than it costs.
- A mistake would be hard to notice.
- A mistake would cost many agents much time.
- Undoing it would take more than a few minutes.
1. Code draws the share, by the session ID or another number that is as good as random, and the logs say which version each session had. Agents don't choose, and aren't told. A suggested change of a page can be tried in this way only if nobody outside `NN` can open the page by its link, and if agents get the text from a program, because an agent that reads the page itself sees the suggestions anyway. The program reads the page with nn-gdocs read --pending\_suggestions apply for the sessions in the share, and with exclude for the others. That tries all the pending suggestions of the page together. If the page has others than yours, have the program hand out two texts of its own instead. In Python, is\_session\_in\_trial (src/nn/common/trial\_share\_\_common.py) draws it. The percentage stands under trial\_percentages in \~/.config/nn-agents/nn-agents.json on ned-box; the Mac has a file of its own, so nn-leader takes part only if the trial is in that one too. When you change a percentage, write the new one, the machine and the time in the task's row, and leave the sessions that ran during the change out of the count.
2. Before you start, write in the row what counts as going well, and after how many cases you look.
3. At each look: if it goes well, double the share, up to everybody. If you can't tell yet, leave it as it is. If it brings too little for its cost, improve it and halve the share; if that happens at two looks in a row, take it out.
4. If something does harm, don't wait for the next look: undo it at once, and fix the cause. Go on only with a tested repair: with the same share as before if the cause is clear, otherwise with half of it.
5. When everybody uses it, take out the code for the share.

Test it on old data or on copies first, before anybody uses it, only if what it does wrong couldn't be put right afterwards (such as deleted data), would send something wrong out of `NN`, or would stop many agents at once.

What needs the `user`'s yes still needs it, such as deleting files in Drive for good or removing what may be the `user`'s own (moving temporary files and docs of finished work to the Drive trash needs no yes: `trash_junk` in [NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md)), spending over $200 a day on a new recurring job, secrets and access rights, and publishing or sending something outside `NN`. Checking less before a merge needs nn-leader's yes, as the merge skill says.

## The Stages

**When:** you move a task on, finish it or drop it. A task goes through these stages in order, and its $task\_progress names the one it is in.

| **$task\_progress** | **Means** | **Moves on when** |
| --- | --- | --- |
| $agent\_task\_proposed | Written down with a one-line why. | Whoever proposed it fills in `NN_savings` and `NN_cost`. |
| $agent\_task\_priced | Has a cost-benefit estimate. | The ratio passes. |
| $agent\_task\_researched | Existing tools, docs and past experiments are checked. A mini-test or prototype was run in a sandbox (see The Sandbox Rule). The estimate is redone with what was learned. | The new ratio still passes, and a realistic test is designed. |
| $agent\_task\_tested | Tested in realistic conditions: by a share of real use (see Go Live in Growing Shares) or by an A/B run. | The test ran to completion and its result is linked as evidence. |
| $agent\_task\_vetted | Judged on the test's evidence by an agent that did not run the test: did it work, and does the measured ratio still pass? | It lands through the normal PR or doc review. |
| $agent\_task\_done | Landed on main or in the master Google Docs. | Final. |
| $agent\_task\_dropped | Stopped at any stage because the ratio failed, the `user` said no or another task covers it. | Final. Reopen only with new evidence. |

**Changing the stage:** set the $task\_progress cell with table\_cell\_set, with the old stage in `"expect"`, as when you claim a row (see Picking a Task).

**Running a realistic test:** typically, test on a fork of a warm agent that already carries a large real context.

- Fork a Claude session with agent\_session\_fork, as [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md), section 3, says. It runs the fork in a throwaway worktree without a GitHub login. The section also says when you may fork a Codex session.
- The A/B benchmark program is `src/nn/operations/efficiency/ab_benchmark_run.py`.
- [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md) says how experiments are run and budgeted. [test\_systems\_\_AA](../../../test_systems/test_systems__AA.md) says where tests run.

If a test shows that the ratio fails: drop the task, as below. If a test settles nothing, or fails for a reason that can be mended, or the vetter or a reviewer says no: set the task back to $agent\_task\_researched with what was learned.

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

**When:** you are a named agent with nothing left to do, before you park, if your instructions say that you pick tasks.

1. Read the table in agent\_tasks\_\_list (Drive only) with nn-gdocs read --pending\_suggestions exclude, because the programs that read it ignore suggestions too, and find the rows that you may take:
   - You may take your own open rows, whatever their stage and ratio, and unclaimed rows at $agent\_task\_priced, $agent\_task\_researched, $agent\_task\_tested or $agent\_task\_vetted whose ratio passes.
   - Never take another agent's row, or an unclaimed row that is still $agent\_task\_proposed.
   - Leave out a task whose `#blocked_by` still holds `user`, event, a date, a pull request or another open task.
2. **Take the task with the highest long-term benefit-to-cost ratio.** Among close ratios, and among tasks without one, prefer a task that helps `NN` improve itself ([NN\_\_AA](../../../../../NN__AA.md), section 10), then the task that blocks the most others.
3. **Claim it if it is unclaimed.** Set its Owner cell to your own name with table\_cell\_set, and add `"expect": "unclaimed"`, so that the write is refused if another agent was faster.

**What goes wrong:**

- A row's owner is stuck or retired: nn-leader gives the row to another agent or sets it back to `unclaimed`.

If you assign a row to another agent, message that agent with SendMessage, which starts a parked agent.

## When You Aren't Sure

When: the estimate is too uncertain to tell whether a task passes, or you have a question that only the `user` can answer. Don't guess.

- **Ask nn-leader**, who also decides whether a new tool is worth its cost. While you wait, keep `event` in the task's `#blocked_by`, so that no agent picks it.

Once a task has passed: if only the `user` can say how something new in it should work, and a first version can be undone, build that version on a branch or a copy first, and ask afterwards, with the version to look at: building it answers many questions and makes the rest better. If it can't be undone, or if the task must wait for the `user`'s approval (see The Stages), ask first.

For any question to the `user`:

1. Write an anchored comment in the doc that holds the task or its design. Say what you are unsure of and what you recommend.
2. Add the question to user\_tasks\_\_list (Drive only), with a link to that doc. If no doc fits, the question stands on the list alone.

## The Sandbox Rule

**When:** you test or prototype anything.

- **You may test on your own copies:** forks of warm agents, branches and worktrees that you made, and copies of docs.
- Don't try out unreviewed work on live state: running programs and services, and messages to people or other agents. What has been checked may go live for a share of the agents, as "Go Live in Growing Shares" says. That is the only trial on live state.
- **Never test on** another agent's worktree, branch or files, or on the `user`'s files.
- For experiments on copies, the ground rules in [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md) §2 also apply: never touch live state, pre-register, budget caps, report rather than act.
