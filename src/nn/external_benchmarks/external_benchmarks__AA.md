Owner: external\_benchmarks\_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

Read to use: [benchmark\_systems\_\_AA](../benchmark_systems/benchmark_systems__AA.md) · [external\_projects\_\_AA](../external_projects/external_projects__AA.md)

---

Public benchmarks: entering `NN` as the harness around existing AI models

external\_benchmarks enters `NN` in benchmarks that others publish. The model is an existing one, such as Claude Opus, and `NN` is the harness around it: the roles, prompts and checks that turn the model into a team. It has two purposes: to find out whether `NN`'s way of working solves more tasks than the same model alone, or as many for less, and to find what in `NN` needs fixing.

Experiments on our own methods, other than trials on a public benchmark, are [benchmark\_systems\_\_AA](../benchmark_systems/benchmark_systems__AA.md). Using `NN` to build other projects is [external\_projects\_\_AA](../external_projects/external_projects__AA.md).

## 1. Which Benchmark

We have entered none yet. We are trying `NN` at home on ProgramBench, where an agent rebuilds a program that it can only run, and are preparing trials on ReviewBench (reviewing pull requests) and a benchmark of mistakes put into scientific papers. To propose a benchmark, or to ask about a run or its result, message external\_benchmarks\_manager.

## 2. Rules

A run is one attempt at a benchmark's tasks, and a trial is a set of runs that answers a question. These rules hold for every agent that takes part in either, or that opens their files.

1. Submit or publish nothing outside `NN` without the user's yes: no entry, no run sent in for scoring, no result, and no message to a benchmark's authors.
2. Keep every rule of the benchmark, such as no internet during a run. If a run broke one, stop it and tell external\_benchmarks\_manager: the run doesn't count.
3. No agent of ours looks at a benchmark's hidden tests or reference solutions, or searches the web for its answers. The official scorer may use the hidden tests, if our agents see only how many tests each task passed, and no test's name, content or error message. If you have seen hidden tests, reference solutions or answers, or see that another agent has, tell external\_benchmarks\_manager at once. That run doesn't count, nor does a later one that could use what was seen, and the report says so. One exception: if the answers are public and the trial's plan sets some tasks aside for practice, by lot and before any run, external\_benchmarks\_manager may read the answers of those practice tasks once both sides have been scored on them, to improve `NN`'s prompts. Later runs on the trial's other tasks still count. Practice tasks don't count in the result. Before the tasks that count are run, both sides are frozen: no prompt or program changes after that.
4. Before a trial starts, its plan says in writing which tasks it uses and how they were picked, the limits on money and time, and which result would make us go on with the benchmark or drop it.
5. A trial's report lists all its runs, with the result and cost of each, including the runs that failed or were broken off. If a result or cost isn't known, it says so.
6. In a benchmark run, `NN` works with Markdown files and not with Google Docs: its agents read `NN`'s pages, and write their own plans and notes, as .md files. Before the run, external\_benchmarks\_manager makes the change in the run's own copy of `NN`, never in `NN` itself. It keeps the rules and pages, rewords for .md files each rule that names Google Docs, and leaves out only how to work the Google Docs tools.

## 3. When NN Gets in the Way

If a tool, prompt or rule of `NN` keeps a benchmark run from working, don't work around it or change it yourself. Send external\_benchmarks\_manager the real case: what you ran, and what happened. It asks the owner for the change.

## 4. What Our Trials Taught Us

For a job where an agent rebuilds a program that it can run:

- Compare the copy with the original on fixed cases and on thousands of random combinations. On ProgramBench's lightningcss task, `NN`'s copy matched the original more often than plain Claude Code's on `NN`'s fixed cases, and less often on plain's random ones.
- To find behavior that the copy lacks, have an agent guess single behaviors of the program from its training, and try each guess on the original. Don't have it write a whole `user` guide from its training first. Of 50 guesses, 7 were true and missing in the copy; of 50 statements from such a guide, none. This is from one program.
