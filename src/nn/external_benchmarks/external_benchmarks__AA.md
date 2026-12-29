Owner: external\_benchmarks\_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

Read to use: [benchmark\_systems\_\_AA](../benchmark_systems/benchmark_systems__AA.md) · [external\_projects\_\_AA](../external_projects/external_projects__AA.md)

---

Public benchmarks: entering `NN` as the harness around existing AI models

external\_benchmarks enters `NN` in benchmarks that others publish. The model is an existing one, such as Claude Opus, and `NN` is the harness around it: the roles, prompts and checks that turn the model into a team. It has two purposes: to find out whether `NN`'s way of working solves more tasks than the same model alone, or as many for less, and to find what in `NN` needs fixing.

Experiments on our own methods, other than trials on a public benchmark, are [benchmark\_systems\_\_AA](../benchmark_systems/benchmark_systems__AA.md). Using `NN` to build other projects is [external\_projects\_\_AA](../external_projects/external_projects__AA.md).

## 1. Which Benchmark

We are choosing the first one, and haven't entered any yet. To propose a benchmark, or to ask about a run or its result, message external\_benchmarks\_manager.

## 2. Rules

A run is one attempt at a benchmark's tasks, and a trial is a set of runs that answers a question. These rules hold for every agent that takes part in either, or that opens their files.

1. Submit or publish nothing outside `NN` without the user's yes: no entry, no run sent in for scoring, no result, and no message to a benchmark's authors.
2. Keep every rule of the benchmark, such as no internet during a run. If a run broke one, tell external\_benchmarks\_manager: the run doesn't count.
3. No agent of ours looks at a benchmark's hidden tests or reference solutions, or searches the web for its answers. The official scorer may use the hidden tests, if our agents see only how many tests each task passed, and no test's name, content or error message. If you have seen any of this, or see that another agent has, tell external\_benchmarks\_manager at once. That run doesn't count, nor does a later one that could use what was seen, and the report says so.
4. Before a trial starts, its plan says in writing which tasks it uses and how they were picked, the limits on money and time, and which result would make us go on with the benchmark or drop it.
5. A trial's report lists all its runs, with the result and cost of each, including the runs that failed or were broken off.

## 3. When NN Gets in the Way

If a tool, prompt or rule of `NN` keeps a benchmark run from working, don't work around it or change it yourself. Send external\_benchmarks\_manager the real case: what you ran, and what happened. It asks the owner for the change.
