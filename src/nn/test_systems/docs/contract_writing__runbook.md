Owner: test_systems_manager

Parent: [test\_systems\_\_runbook](./test_systems__runbook.md)

Read to use: [tests\_worth\_writing\_rules](./tests_worth_writing_rules.md)

Read to change: [test\_systems\_\_HLD](./test_systems__HLD.md)

---

How to write a subsystem's contract: the steps for its manager

- When to read this: before you write or change a subsystem's contract or its risky cases. If only the risky cases change, do step 6 alone, and tell the test\_manager.
- Who does it: SUBSYSTEM\_manager. Read [test\_systems\_\_runbook](./test_systems__runbook.md) first: it says how the four agents work together, who may read and write what, and who does the steps of an agent that a subsystem doesn't have yet. test\_systems\_manager answers questions about this page.
- Done when: the contract and the risky cases are written, the contract has been checked, you have answered each objection of the test\_manager, and the coder has the job if code is still to be written.

[efficiency\_\_contract](../../operations/efficiency/docs/efficiency__contract.md) is a good model of a whole contract.

## Steps

1. List the commands and functions that others may call. Leave out the parts inside a tool, unless a likely mistake in one wouldn't show in a test of the whole tool. For example, a log reader that counts too few tokens gives a normal-looking report with wrong numbers, so list the log reader too, with how to call it.
2. For each, give the inputs, outputs, states and errors as a caller sees them. Write each promise so that a test can clearly pass or fail it. When a caller must act on a refusal or an error, say what its message must name, such as the next command to run or the setting to change, and what is true after that step. Don't promise the wording: a test checks what the message names, and can run the command. Don't say how the code works, because the tests would then check that instead of the promise.
3. List what must already be true outside the subsystem, such as a program being installed or a GitHub setting being on. For each, say what the caller sees when it isn't true, or write "not checked".
4. For each command and function, say what a run changes. Then name the things that a caller might think it changes, but it doesn't: "--dry-run writes nothing". Nobody tests for a side effect that isn't written down.
5. Name a way to pass in a fake for each outside program and online service, because tests may not patch private functions. Put † after a promise that can be checked only by running the real program, and say in the contract what † means.
6. In SUBSYSTEM\_risky\_cases\_\_list, list the cases most likely to go wrong. Describe each as someone using the tool would see it: "two jobs ask at the same moment, and together they would pass the limit". Keep the list out of the contract, so that the test\_manager works out its own cases before seeing yours. Create each of the two pages that doesn't exist yet, SUBSYSTEM\_\_contract and SUBSYSTEM\_risky\_cases\_\_list, with nn-gdocs create --title NAME --beside DESIGN --from-md FILE, where DESIGN is the design's link, and FILE is a Markdown file with the page's header ([gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md), section 3) and below it a line ---, which can't be added later.
7. Have the contract checked, also after each later change of a promise. Start a fresh subagent with the Agent tool (not a fork), and give it this brief, with the titles and section numbers filled in (all sections of a new contract, and later those that the change touches): "Read the design (TITLES) and the contract (TITLE, sections N) with nn-gdocs. List each thing that the design says the program does for its callers and that the contract doesn't promise, with the design's exact words. Before you list one, look for it in the rest of the contract too. Leave out how the program works inside. Change nothing. If nothing is missing, say so." Add what is missing to the contract, or decide that it is no promise. Then send the same subagent the changed sentences with SendMessage, to look at the fix.
8. Message SUBSYSTEM\_test\_manager that the contract is ready, which also starts it if it is parked. Say that the risky cases are beside it, to open after it has its own. It first sends you objections to the design, or one line that it has none. Answer each one, by a change or a reason. If the code is still to be written, message the coder with the job only after that, and go on from step 2 of "All Four: Change a Subsystem That Has Tests" in [test\_systems\_\_runbook](./test_systems__runbook.md). If the subsystem has no test\_manager yet, message test\_systems\_manager instead, who then sends you the objections too.

## Gotchas

- nn-gdocs create without --beside or --folder puts the new doc in the default `NN` folder, away from the contract.
