Owner: agent_systems_manager

Parent: [agent\_systems\_\_AA](../../agent_systems__AA.md)

Read to use: [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md)

Read to change: [mini\_agents\_\_HLD](./mini_agents__HLD.md) · [cold\_read\_\_HLD](../../../pinfo/prose_review/cold_read/docs/cold_read__HLD.md)

---

How to add or change a kind of mini-agent, and how to test the change: the steps

When to read this: when your subsystem needs a new kind of mini-agent, or when you change the prompt, the pack, the model or the effort of one that it has.

Who does it: the manager of the subsystem that uses the kind.

Done when: every check on this page that fits the kind and the change has passed, and the change is live: its pull request is merged or, if only a doc in Google Docs changed, the export of that doc is.

## Add or Change a Kind of Mini-Agent

This job is for the manager of the subsystem that uses the kind. To start a mini-agent for one job, the call-agent skill is enough.

Write its setup, NAME\_\_mini\_agent\_setup.json (git ls-files '\*\_\_mini\_agent\_setup.json' lists the ones we have, to copy the form from), in the folder of the subsystem that uses it: the kind, a default model and effort, the files of its `context pack` in a fixed order (for code-review, the list review\_rules in project\_settings.json names them instead), the claude tools allowed, and a timeout. Add "cache\_ttl": "1h" only if the kind often starts again with the same pack after 5 to 60 minutes ([mini\_agents\_\_HLD](./mini_agents__HLD.md), section 2, says why). Take the cheapest model that is good enough. The setup is code, so it needs a pull request and its review.

Put in the pack only what the job needs. Leave AGENTS.md out of a new kind's pack (a few packs hold it on purpose: [mini\_agents\_\_HLD](./mini_agents__HLD.md), section 2, says why): its rules are for agents that use Git, Drive and Python. A kind that needs some of them, such as the writing rules, gets those from a prompt file listed in its setup. Every file in a pack has a master in Google Docs: fix that, never the pack or the exported file.

Whenever the pack changes, join the new pack and a sample task brief in one file, and run run\_cold\_read, the tool of the cold-read skill, on it with --zero\_context. Settle the findings. For a change to the list of files, do that before the merge. A doc in the pack that somebody else changes is in use as soon as its export is merged, and nobody tells you.

If you change the prompt, the model or the effort of an existing kind, test that before the merge, as "Test a Change to a Mini-Agent's Prompt, Pack or Model" below says. If you change its pack, whether the list of files, their order or their text, compare the new pack with the current one, in each check below that fits the kind.

- Run each task of the check at least twice with each pack. The new pack passes if its average on every task is at least as high as the current pack's. If leaving out one run of a task would change the result, run that task twice more with both packs, and average all its runs.
- If the new pack fails, don't merge the change; if the cause is the text of a doc, take it up with the doc's owner, because other setups and readers may use that text. Tell agent\_systems\_manager, who records the failure. If the current pack does badly too, that is a fault of its own to fix, and not a reason to pass the new one. A smaller pack that passes every check may be used, but fewer tokens never make up for a failed check.
- A kind whose pack holds AGENTS.md, the glossary or the naming rules, or held one of them before the change: the six-task A/B with tools off, which asks whether the agent knows and applies `NN`'s terms and naming rules. [efficiency\_\_AA](../../../operations/efficiency/efficiency__AA.md), section 8.2, describes the tasks and the scorer; the plan is in experiments/ab\_always\_on\_glossary\_naming/.
- cold-read: the planted-defect A/B of the cold read (ask prose\_review\_system\_manager) finds as many planted defects as with the current pack, with no more wrong findings.
- code-review: a replay of past PRs with known bugs finds as many of them, with no more wrong findings. code\_review\_system\_manager picks the PRs, and uses the same ones for both packs. Run both arms on the same machine with the same CASE.json: uv run python -m nn.design\_to\_main.code\_review.pull\_request\_review\_replay case NUMBER --head SHA \> CASE.json makes it for a commit that still has the known bugs. The same command with run CASE.json tests the pack on main, and with run CASE.json --review\_rules\_commit COMMIT the new one, after you commit the changed rules, or the changed list review\_rules in project\_settings.json, locally, on top of the same commit of main. It takes project\_settings.json, the files that it names and the setup from that commit, so leave the setup's model, effort, tools and time limit as they are on main. Don't use the `merge gate`'s review\_replay for either arm: its account, effort and PR description can differ, and a later description may name the bugs.

## Test a Change to a Mini-Agent's Prompt, Pack or Model

Some kinds already have checks: see the section above and, for the cold read, [run\_cold\_read\_\_HLD](../../../pinfo/prose_review/cold_read/docs/run_cold_read__HLD.md), "Changing a prompt, a model or the pack". benchmark\_systems\_manager helps with a larger test.

1. Before the first run, write down what changes, the cases, the score, the pass mark and the most that it may cost. Change one thing at a time: the prompt, the pack, the model or the effort.
2. Take real past jobs as cases, with an answer that is known: a defect that was fixed later, or something that the user decided. Invent a mistake only for a kind of which there is no real case. Add cases in which there is nothing to find, because they show false alarms: findings that are wrong, or about a case that nobody can show to happen.
3. Give the mini-agent what it would have had then, through the command that really runs it. Check that neither the pack nor the brief gives the answer away: a pull request's description, for example, often names the later fixes.
4. Run the old and the new version on the same cases, the same number of times, at least twice. A difference no larger than that between the old one's own runs proves nothing.
5. Count what each version finds and, apart from that, its false alarms. A real defect that isn't on your list isn't a false alarm. Let code score what code can check. For the rest, [benchmark\_systems\_\_AA](../../../benchmark_systems/benchmark_systems__AA.md), section 2, rule 7, says who judges.
6. If you choose among several versions, or change one after seeing its results, test the chosen one again on cases that you haven't used.
7. With the result, say how large a loss the test could have missed. For example, 30 known defects don't show whether a version misses 1 in 15.
