Owner: code_to_design_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

To change how code\_to\_design itself works (its rules, code or tests), also read: [code\_to\_design\_\_HLD](./docs/code_to_design__HLD.md) · code\_to\_design\_\_contract (Drive only)

---

# code\_to\_design: what it is for, how to get a design of existing code, and its limits

Writes an up-to-date design from code that exists. It is a lasting part of `NN`, with two uses:

- Before a new feature. Once code exists, it is the main source of truth, and its old design may be out of date. So `code_to_design` writes the design anew from the code, and the feature is added to that design. Then agents change the existing code to match, through `design_to_main`. They don't build the program again.
- Before a rewrite of a whole project, ours or someone else's, that we want to improve. Agents build it again from its design, also through `design_to_main`.

## Get a Design

No tool writes a design yet, and no rule asks you to use it before a feature. If you want a design of existing code, message code\_to\_design\_manager, who makes it by hand. Say:

- where the code is
- whether it is for a new feature or a rewrite, and which feature, or what the rewrite should make better
- if there are any: its old design, its other records, such as issues and pull requests, and people who know the code

You get links to a set of docs that say what the project does, with every public interface, what its parts are, and why it is built that way.

- Each statement says where it comes from, such as lines of the code, a record or a guess. Before you build on a guess, ask code\_to\_design\_manager. If nobody knows, build so that the guess doesn't matter, or tell your user or manager about the risk.
- Each behavior is marked as meant, accident or not known. Someone may depend on an accident too, so in a rewrite too, keep every behavior, unless your feature needs it changed or a change to it has been approved.
- The design may propose changes, such as a fix for a bug. Don't build these until they are approved. Who approves them isn't decided yet, so ask code\_to\_design\_manager.
- For a feature, add it to the design. Then go on with [design\_to\_main\_\_AA](../design_to_main/design_to_main__AA.md).
- If the design turns out to be wrong, or misses something that you need, tell code\_to\_design\_manager, and don't build that part until it is corrected.

## Compare a Program with Its Contract

design\_code\_differences\_find lists where the code of an `NN` program and its contract disagree, with the words of each side and a case in which it matters. It doesn't say which side is right: the program's manager decides that. [design\_to\_main\_\_AA](../design_to_main/design_to_main__AA.md) says when to run it. Run it on ned-box, from the top of the `NN` worktree that has the code. PROGRAM is the name of its folder or file, such as docs\_export:

uv run python -m nn.code\_to\_design.design\_code\_differences\_find compare PROGRAM

- One run costs about $0.10 to $1.
- It takes the sections of the contract whose heading names the program, and compared in its output lists them. Without listing them, it also adds the first section if its heading says that it is shared, sections on known gaps, and sections that the listed ones refer to by number; left\_out names only those that were too long. If the program depends on any other section, run it with --sections and the numbers of all sections that it needs, the listed ones too, such as --sections 1 4 7. If it finds no section, it says so and is an error, not a clean result.
- Its output says what to do with the findings. A test\_manager or test\_coder must not run it or see its findings, because they tell what the code does.

## How Far to Trust a Design

On 2026-12-27 we tested the way to get a design on a small and easy program of `NN`. Three agents rebuilt the program from its design alone, and the copies passed 345, 350 and 350 of its 352 tests. But the design left out a reason that stood in the program's docs, and agents who later changed the program with this design got one of three changes wrong. So before you change something that looks odd, search its docs, commits and pull requests for the reason yourself.

On 2026-12-28 we tested it on JHawk, a map app that isn't part of `NN`. Five agents rebuilt two of the eight files of its track cleaning from the design alone, and each rebuild gave the same output as the old code on all 461 test tracks. When ten other agents made a change with the old code at hand, the five with our design did no better than the five with the project's old docs.

On 2026-12-30 we tested it on a small outside program that reads cron schedules. Three rebuilds from the design passed 113 of its 114 tests each, and two without the design 96 and 98. But a correction had brought two rules into the design that contradict each other, and our checks missed it. So if two rules of a design disagree, don't choose one by guessing: look in the code or, if you may not see it, ask code\_to\_design\_manager which one the code follows.

A design helps most when agents build from it without seeing the code. For a small change, expect little from it if everything that the change needs, the reasons too, can be read in the code.
