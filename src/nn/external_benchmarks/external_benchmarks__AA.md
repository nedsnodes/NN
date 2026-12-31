Owner: external\_benchmarks\_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

Read to use: [benchmark\_systems\_\_AA](../benchmark_systems/benchmark_systems__AA.md) · [external\_projects\_\_AA](../external_projects/external_projects__AA.md)

---

Public benchmarks: entering `NN` as the harness around existing AI models

external\_benchmarks enters `NN` in benchmarks that others publish. The model is an existing one, such as Claude Opus, and `NN` is the harness around it: the roles, prompts and checks that turn the model into a team. It has two purposes: to find out whether `NN`'s way of working solves more tasks than the same model alone, or as many for less, and to find what in `NN` needs fixing. Our own recent work decides what we change in `NN`; a public benchmark is a second check. Work on `NN` itself goes first, because it helps every later project: while its jobs need the same usage limit, start nothing new here until nn-leader says so.

Experiments on our own methods, other than trials on a public benchmark, are [benchmark\_systems\_\_AA](../benchmark_systems/benchmark_systems__AA.md). Using `NN` to build other projects is [external\_projects\_\_AA](../external_projects/external_projects__AA.md).

## 1. Which Benchmark

Choose benchmarks with long, hard tasks, where a design, separate testers and reviews can matter. With the same model, the harness rarely changes how many tasks get solved, but it changes the cost a lot (https://arxiv.org/abs/2612.05657). So compare dollars and time too.

We have entered none yet. At home, we have tried `NN` on two programs of ProgramBench, where an agent rebuilds a program that it can only run. We have also tried `NN`'s code review on ReviewBench (reviewing pull requests), and prepared a trial on mistakes put into scientific papers. Don't run SWE-sweep, a benchmark of finding and fixing bugs in whole projects: its licence doesn't allow our kind of use (checked 2026-12-30). To propose a benchmark, or to ask about a run or its result, message external\_benchmarks\_manager.

## 2. Rules

A run is one attempt at a benchmark's tasks, and a trial is a set of runs that answers a question. These rules hold for every agent that takes part in either, or that opens their files.

1. Submit or publish nothing outside `NN` without the user's yes: no entry, no run sent in for scoring, no result, and no message to a benchmark's authors.
2. Keep every rule of the benchmark, such as no internet during a run. If a run broke one, tell external\_benchmarks\_manager, and stop it if you can: the run doesn't count.
3. No agent of ours looks at a benchmark's hidden tests or reference solutions, or searches the web for its answers. The official scorer may use the hidden tests, if our agents see only how many of its tests each task passed, and no test's name, content or error message. If you have seen hidden tests, reference solutions or answers, or see that another agent has, tell external\_benchmarks\_manager at once. That run doesn't count, nor does a later one that could use what was seen, and the report says so. One exception: if the answers are public and the trial's plan sets some tasks aside for practice, by lot and before any run, external\_benchmarks\_manager may read the answers of those practice tasks once both sides have been scored on them, to improve `NN`'s prompts. Later runs on the trial's other tasks still count. Practice tasks don't count in the result. Before the tasks that count are run, both sides are frozen: no prompt or program changes after that.
4. Before a trial starts, its plan says in writing which tasks it uses and how they were picked, the limits on money and time, what happens to a run that reaches one, and which result would make us go on with the benchmark or drop it.
5. A trial's report lists all its runs, with the result and cost of each, including the runs that failed or were broken off. If a result or cost isn't known, it says so.
6. In a benchmark run, `NN` works with Markdown files and not with Google Docs: its agents read `NN`'s pages, and write their own plans and notes, as .md files. Before the run, external\_benchmarks\_manager makes the change in the run's own copy of `NN`, never in `NN` itself. It keeps the rules and pages, rewords for .md files each rule that names Google Docs, and leaves out only how to work the Google Docs tools.
7. Nothing from a benchmark goes into `NN` while it runs, except a fault in `NN` that stops a run. Go through its logs once at the end. A lesson goes into `NN` only if it also helps on a real project. Build no special benchmark mode into `NN`.

## 3. When NN Gets in the Way

If a tool, prompt or rule of `NN` keeps a benchmark run from working, don't work around it or change it yourself. Send external\_benchmarks\_manager the real case: what you ran, and what happened. It asks the owner for the change.

## 4. What Our Trials Taught Us

Results on ProgramBench, one run for each side on each program (December 2026, Opus 5.6):

- samtools: `NN` passed 93.2% of the 1,425 hidden tests, and plain Claude Code 87.6%, for about $99 each.
- lightningcss: `NN` passed 98.4% of the 2,828 hidden tests for $96, and plain Claude Code 98.7% for $81.
- This doesn't show that `NN` is better: by our estimate, chance alone can move a score by about 5 points, and only `NN`'s prompts used what the benchmark's paper says about how the hidden tests are made. These runs came before rule 6: the agents had only their own prompts, not `NN`'s rules, pages or skills, so the results say nothing about those.
- ProgramBench scores only what the program does. So it doesn't show whether `NN` builds software that stays easy to change, and is no reason to cut reviews in `NN`.
- The public tables rank by the share of programs that pass every hidden test. Neither side reached that on either program.

Result on ReviewBench, 30 tasks (December 2026, Opus 5.6, only Claude's part of `NN`'s review):

- `NN` had an F1 of 0.68 on known problems of high and medium severity, for $46, and plain Claude Code 0.73, for $35. So there is no sign that `NN` is better. The difference may be chance (p = 0.11).
- `NN`'s side had a softer check rule than `NN` itself: a failure counts if it can be traced from an input that ordinary use can produce. With `NN`'s own rule, which asks for a quoted real case, the check kept 73 of 172 known problems instead of 88.
- This is our own number, not an entry in the public table.

To improve `NN` on a benchmark with many tasks, we practice on one task at a time, and go to the next when a pass gains little. A task on which we practiced no longer shows how good `NN` is. The first pass on a new task, drawn by lot, does.

For a job where an agent rebuilds a program that it can run:

- Compare the copy with the original on fixed cases and on thousands of random combinations. On ProgramBench's lightningcss task, `NN`'s copy matched the original more often than plain Claude Code's on `NN`'s fixed cases, and less often on plain's random ones.
- To find behavior that the copy lacks, have an agent guess single behaviors of the program from its training, and try each guess on the original and on the copy. Don't have it write a whole `user` guide from its training first. Of 50 guesses, 7 were true and missing in the copy; of 50 statements from such a guide, none. This is from one program. ProgramBench's rules don't clearly say whether guesses from training are allowed, so use them only as things to try, and keep a record of each guess and what the trying showed. Before an official entry, ask the `user` whether we may ask the benchmark's authors.
- First build everything that the program's own text and help state, and only then explore: three small copies built that way passed 74% to 92% of the hidden tests for $1 to $3 each. Put most of the money into building and comparing.
- Explorers go wide first, and try a thing three times at most. Ask for guesses that are about as likely to be wrong as right: of 100 safe guesses, only four told us something new.
- Don't rely on the manual: it describes well enough only 27% of ordinary use and 5% of errors and odd cases (400 checks on ten programs, 2026-12-28). A refusal on purpose is a rule to copy, with the exact wording of its message; a fault of the sandbox stays out of the description.
