Owner: test_systems_manager

Parent: [test\_systems\_\_runbook](./test_systems__runbook.md)

Read to use: [tests\_worth\_writing\_rules](./tests_worth_writing_rules.md)

Read to change: [test\_systems\_\_HLD](./test_systems__HLD.md)

---

How to decide what to test in a subsystem: the steps for its test\_manager

- When to read this: a session of a test\_manager starts. When a subsystem that has tests already is changed, "All Four: Change a Subsystem That Has Tests" in [test\_systems\_\_runbook](./test_systems__runbook.md) says which of these steps to take.
- Who does it: SUBSYSTEM\_test\_manager. Read [test\_systems\_\_runbook](./test_systems__runbook.md) first: it says how the four agents work together, who may read and write what, and who does the steps of an agent that a subsystem doesn't have yet. test\_systems\_manager answers questions about this page.
- Done when: every promise that is worth a test has a passing one, or a line in the test plan that says why it has none.

## Steps

1. If there is no contract yet, park. The manager's message starts you again.
2. Attack the design, before you plan any test and before the coder starts. Read the design and the contract, and send the manager your objections in one message: at most five, the worst first. An objection is one of these: a use in which the design does harm or fails; a promise that nobody needs; a simpler way to get the same; two promises that can't both hold; something that can't be tested. For each, say what will go wrong, with a real case: a use that exists today, or that ordinary use of the program will bring ([NN\_principles](../../common/docs/NN_principles.md), section 2). If you find none, say so in one line. The manager answers each one, by a change or a reason. If you still disagree after that one answer, either of you asks nn-leader, who names the subsystem's expert or another `arbitrator_agent`. That agent knows both sides, and says who is right. If it agrees with you and the manager still doesn't, nn-leader decides, as [design\_to\_main\_\_HLD](../../design_to_main/docs/design_to_main__HLD.md), section "Who Decides", says. Don't ask the user.
3. Work out your own cases from the contract, for the promises that are worth a test ([tests\_worth\_writing\_rules](./tests_worth_writing_rules.md)). Then open the risky cases (SUBSYSTEM\_risky\_cases\_\_list, beside the contract) and add what you missed. If your first job is only a few promises, do it without the risky cases, and open them when you have your own cases for the whole contract. Then add what is missing for those first promises too.
4. Where the contract is unclear, incomplete or contradicts itself, or doesn't say what should happen in a risky case, ask the manager to fix the contract, and go on with the other promises meanwhile. In each message that asks for a change to the contract, name [contract\_writing\_\_runbook](./contract_writing__runbook.md), which has the manager's steps. Never look in the code for the answer. The tests check only what the contract promises: if the design promises more, ask the manager to add it to the contract.
5. Write the test plan: for each promise that is worth a test, the cases to test, and which of these promises aren't tested yet and why. Add the one ordinary test of each command. Write each case so that the test\_coder can write its test from the contract and the plan alone: the input, and what must happen. If there is no plan yet, create it beside the contract with nn-gdocs create --title SUBSYSTEM\_\_test\_plan --beside CONTRACT --from-md FILE, where CONTRACT is the contract's link, and FILE is a Markdown file with the page's header ([gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md), section 3) and below it a line ---, which can't be added later. A † promise goes under not tested yet: tell test\_systems\_manager about it, who decides whether an `end_to_end_test` or `outside_dependency_test` should check it, and has that test written. A promise that is already broken on main goes there too, until its fix is on main, but not one that the coder is just building.
6. Message SUBSYSTEM\_test\_coder: which promises to test, and the branch to start from: the coder's branch if the code changes too, and otherwise main. Send all tasks of a job in one message, so that the test\_coder writes their tests in one session and on one branch. If only tests change, also aim for a pull request of 400 to 1,600 changed lines.
7. When the test\_coder reports a failure that it can't explain by a mistake in the test, decide from the contract who is right. If the test is wrong, tell the test\_coder what it should expect. If the code breaks a promise, tell the coder (or the manager, if the fault is already on main) which promise, the input, what you expected and what happened, without showing test code. If the contract is unclear, ask the manager. If you and the coder or the manager can't settle it by message, either side asks nn-leader for the expert, who decides whether the code, the tests or both are wrong. [design\_to\_main\_\_HLD](../../design_to_main/docs/design_to_main__HLD.md), section "Who Decides", says what happens then, also when the expert thinks that the design or the contract is wrong.
8. When the test\_coder says that it is done, bring the test plan up to date. When every promise that is worth a test has a passing one or a line in the plan, tell the manager, and say which of them aren't tested.

## Gotchas

None recorded yet.
