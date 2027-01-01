Owner: code_to_design_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

To change how code\_to\_design itself works (its rules, code or tests), also read: [code\_to\_design\_\_HLD](./docs/code_to_design__HLD.md) · code\_to\_design\_\_contract (Drive only)

---

# code\_to\_design: what it is for, how to get a design of existing code, and its limits

Writes an up-to-date design from code that exists. It is a lasting part of `NN`, with two uses:

- Before a new feature. Once code exists, it is the main source for what the program does, and its old design may be out of date. So `code_to_design` writes the design anew from the code, and the feature is added to that design. Then agents change the existing code to match, through `design_to_main`. They don't build the program again.
- Before a rewrite of a whole project, ours or someone else's, that we want to improve and whose architecture is worth keeping. Whoever orders the rewrite judges that first, or asks an agent to. If it is, `code_to_design` writes the design, and the improvements are added to it. If it isn't, don't use `code_to_design`: write a new architecture design and UI design, with the features taken from the old program, its code included, and from the manuals and screens of other good ones. In both cases, agents then build the project again through `design_to_main`.

## Get a Design

No tool writes a design yet (code\_to\_design\_program\_plan (Drive only) is the plan for one), and no rule asks you to use it before a feature. If you want a design of existing code, message code\_to\_design\_manager, who makes it by hand. Say:

- where the code is
- whether it is for a new feature or a rewrite, and which feature, or what the rewrite should make better
- if there are any: its old design, its other records, such as issues and pull requests, and people who know the code

You get links to a set of docs that say what the project does, with every public interface, what its parts are, and why it is built that way.

- What the design says about behavior comes from the code. A reason comes with a quote from a record, or the design says "reason unknown". If your work depends on an unknown reason, ask code\_to\_design\_manager. If nobody knows, tell your `user` or manager about the risk.
- Each behavior is marked as meant, accident or not known. Someone may depend on an accident too, so in a rewrite too, keep every behavior that the design describes. The exceptions are what your feature, or the improvement for which the rewrite was ordered, needs changed, and changes that have been approved.
- The design describes the code's faults too. A list of open points names the probable ones, and the places where docs and code disagree. Unless one of the exceptions above applies, keep the behavior as it is until somebody has decided the point. Who decides isn't settled yet, so ask code\_to\_design\_manager.
- For a feature, add it to the design. Then go on with [design\_to\_main\_\_AA](../design_to_main/design_to_main__AA.md).
- If the design turns out to be wrong, or misses something that you need, tell code\_to\_design\_manager, and don't build that part until it is corrected.

## Compare a Program with Its Contract

design\_code\_differences\_find lists where the code of an `NN` program and its contract disagree, with the words of each side and a case in which it matters. It doesn't say which side is right: the program's manager decides that. [design\_to\_main\_\_AA](../design_to_main/design_to_main__AA.md) says when to run it. Run it on ned-box, from the top of the `NN` worktree that has the code. PROGRAM is the name of its folder or file, such as docs\_export:

uv run python -m nn.code\_to\_design.design\_code\_differences\_find compare PROGRAM

- One run costs about $0.10 to $1.
- It takes the sections of the contract whose heading names the program, and compared in its output lists them. Without listing them, it also adds the first section if its heading says that it is shared, sections on known gaps, and sections that the listed ones refer to by number; left\_out names only those that were too long. If the program depends on any other section, run it with --sections and the numbers of all sections that it needs, the listed ones too, such as --sections 1 4 7. If it finds no section, it says so and is an error, not a clean result.
- Its output says what to do with the findings. A test\_manager or test\_coder must not run it or see its findings, because they tell what the code does.

## How Far to Trust a Design

We have tested designs only on small programs, or small parts of one, with at most 7,000 words of code. There, agents who had only the design built copies that passed 98 to 99% of the program's own tests. [code\_to\_design\_\_HLD](./docs/code_to_design__HLD.md), "How We Test `code_to_design`", has the numbers. Three things went wrong or helped less than hoped:

A design left out a reason that stood in the program's docs, and agents who later changed the program got that change wrong. So before you change something that looks odd, search its docs, commits and pull requests for the reason yourself.

A correction brought two rules into a design that contradict each other, and our checks missed it. So if two rules of a design disagree, don't choose one by guessing: look in the code or, if you may not see it, ask code\_to\_design\_manager what the code does. A test\_manager or test\_coder asks the subsystem's manager instead which rule is meant.

A design helps most when agents build from it without seeing the code. For a small change, expect little from it if everything that the change needs, the reasons too, can be read in the code.
