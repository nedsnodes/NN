Owner: code_to_design_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

To change how code\_to\_design itself works (its rules, code or tests), also read: [code\_to\_design\_\_HLD](./docs/code_to_design__HLD.md) · code\_to\_design\_\_contract (Drive only)

---

# code\_to\_design: what it is for, how to get a design of existing code, and its limits

It keeps the three texts on a part of a program true: its technical design (HLD), its contract and its test design, each made from the one before. While a part is built and repaired, what we learn often ends up only in the code. `code_to_design` reads the code, and writes what the part must do into the HLD and the contract, as rules, without the false starts and patches. From these two, the part's test\_manager then brings the test design up to date. From texts that are true, agents who never see the old code can also build the part anew. Use it in these cases:

- After a larger piece of work on a part, or when its HLD or contract is missing or out of date. Nobody writes a test design for a part before its HLD and contract are there and true.
- Before a part, or a whole project, ours or somebody else's, is built anew. Improvements that you want are added to the design before the building starts. If the old code divides the work badly, the design divides it better.
- Before a new feature in code whose design is missing or out of date. The HLD then describes the code as it is divided today, the feature is added to it, and agents change the existing code only as far as the feature needs. What the code does besides, they leave alone, also if no text names it.

## Get a Design

No tool writes a design yet (code\_to\_design\_program\_plan (Drive only) is the plan for one), and no rule asks you to use it before a feature. If you want a design of existing code, message code\_to\_design\_manager, who makes it by hand. Say:

- where the code is
- what it is for: to bring the texts up to date after work on the part, a new feature, or building the part anew. Name the feature, or what the new version should do better
- if there are any: its old design, its other records, such as issues and pull requests, and people who know the code

You get links to two docs and two lists, one of faults and one of what was left out. The test design isn't among them: once the HLD and the contract are right, ask the part's test\_manager for it.

- The HLD, as [HLD\_writing\_\_runbook](../pinfo/docs_system/docs/HLD_writing__runbook.md) describes it: the parts, who may use whom, the questions that several parts must answer alike, and the decisions. Odd behavior and faults don't stand in it. Faults that the code still has stand in the list of faults. You decide on each before the building starts. If callers depend on the faulty behavior, the contract's owner decides with you. If no record gives the reason for a decision, it says "reason unknown". If your work depends on such a reason, ask code\_to\_design\_manager. If nobody knows, tell your `user` or manager about the risk.
- The contract: everything that callers and people depend on, which the new code must keep. Where a fault was once found and repaired, it promises the right behavior. A promise changes only if the feature or the improvement that was ordered can't be built otherwise, or if the contract's owner, the manager of the part's subsystem, wants it. In both cases, ask that manager, who changes the contract before anybody changes the code. A broad aim, such as simpler code, is no reason.
- The list of what was left out on purpose: behavior of the old code that nobody seems to depend on. It counts only where code is built anew: if you only change the code, these behaviors stay as they are. Read it before the building starts. If you know of somebody who depends on one of these, tell code\_to\_design\_manager, and wait until it stands in the contract.
- For a feature or an improvement, add it to the HLD, and to the contract if callers will notice it. Then, and also if the part is to be built anew, go on with [design\_to\_main\_\_AA](../design_to_main/design_to_main__AA.md).
- If the design turns out to be wrong, or misses something that you need, tell code\_to\_design\_manager, and don't build that part until it is corrected.

## Compare a Program with Its Contract

design\_code\_differences\_find lists where the code of an `NN` program disagrees with its contract or, if it has one of its own, its HLD, with the words of each side and a case in which it matters. It doesn't say which side is right: the program's manager decides that. [design\_to\_main\_\_AA](../design_to_main/design_to_main__AA.md) says when to run it. Run it on ned-box, from the top of the `NN` worktree that has the code. PROGRAM is the name of its folder or file, such as docs\_export:

uv run python -m nn.code\_to\_design.design\_code\_differences\_find compare PROGRAM

- One run costs about $0.10 to $1.
- It takes the sections of the contract whose heading names the program, and compared in its output lists them. Without listing them, it also adds the first section if its heading says that it is shared, sections on known gaps, and sections that the listed ones refer to by number; left\_out names only those that were too long. If the program depends on any other section, run it with --sections and the numbers of all sections that it needs, the listed ones too, such as --sections 1 4 7. If it finds no section, it says so and is an error, not a clean result.
- Its output says what to do with the findings. A test\_manager or test\_coder must not run it or see its findings, because they tell what the code does.

## How Far to Trust a Design

We have tested designs only on small programs, or small parts of one, with at most 7,000 words of code. There, agents who had only the design built copies that passed 98 to 99% of the program's own tests. [code\_to\_design\_\_HLD](./docs/code_to_design__HLD.md), "How We Test `code_to_design`", has the numbers. Three things went wrong or helped less than hoped:

A design left out a reason that stood in the program's docs, and agents who later changed the program got that change wrong. So before you change something that looks odd, search its docs, commits and pull requests for the reason yourself.

A correction brought two rules into a design that contradict each other, and our checks missed it. So if two rules of a design disagree, don't choose one by guessing: look in the code or, if you may not see it, ask code\_to\_design\_manager what the code does. A test\_manager or test\_coder asks the subsystem's manager instead which rule is meant.

A design helps most when agents build from it without seeing the code. For a small change, expect little from it if everything that the change needs, the reasons too, can be read in the code.
