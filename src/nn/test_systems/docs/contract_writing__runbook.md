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
2. For each, give the inputs, outputs, states and errors as a caller sees them. When a caller must act on a refusal or an error, say what its message must name, such as the next command to run or the setting to change, but don't promise the wording. Say too what holds once the caller has done that. Don't say how the code works, because the tests would then check that instead of the promise.
3. List what must already be true outside the subsystem, such as a program being installed or a GitHub setting being on. For each, say what the caller sees when it isn't true, or write "not checked".
4. For each command and function, say what a run changes, and name what a caller might wrongly think it changes: "--dry-run writes nothing".
5. Name a way to pass in a fake for each outside program and online service, because tests may not patch private functions. Put † after a promise that can be checked only by running the real program, and say in the contract what † means.
6. In SUBSYSTEM\_risky\_cases\_\_list, list the cases most likely to go wrong, each as someone using the tool would see it. Keep the list out of the contract, so that the test\_manager works out its own cases before seeing yours. Create each of the two pages that doesn't exist yet, SUBSYSTEM\_\_contract and SUBSYSTEM\_risky\_cases\_\_list, with nn-gdocs create --title NAME --beside DESIGN --from-md FILE, where DESIGN is the design's link, and FILE is a Markdown file with the page's header ([docs\_system\_\_AA](../../pinfo/docs_system/docs_system__AA.md), section 5) and below it a line ---, which can't be added later.
7. Have the contract checked, also after each later change of a promise, but not again for the corrections that this check itself brings. Start a fresh Opus subagent with the Agent tool (not a fork), and give it this brief, with the titles and section numbers filled in (all sections of a new contract, and later those that the change touches): "Read the design (TITLES) and the contract (TITLE) with nn-gdocs. One agent writes the program from sections N of the contract, and another writes tests from the contract alone, without seeing the code. Find what in sections N would make either of them stop and ask, or build or test the wrong thing. Missing: an ordinary case, input, state or failure for which the contract doesn't say what happens, or something that the design says the program does for its callers and the contract doesn't promise. Wrong: a promise that would do harm, conflicts with the design, or can't work with what the contract says about outside programs. Contradictory: two promises that can't both hold. Untestable: a promise that a test can't clearly pass or fail, or that needs a fake for which the contract names no way in. Should go: a promise that is better dropped than corrected, because nobody seems to rely on it, and it was made for one single case, forbids what would be right in an ordinary case, or only guards against our own distrust. Before you list a point, look whether the rest of the contract settles it. Leave out unlikely cases, matters of style, and how the program works inside. Give at most 25 points, the most harmful first, each with its kind, the contract's words, the case in which it matters, and a fix in one sentence. Change nothing. If you find nothing, say so." For a new contract or a new section, also give the brief to Neon, with the command in models\_\_AA (Drive only), section 3. Neon can't open Google Docs, so put the text of the pages into its folder D as files, and name those files in the brief in place of "with nn-gdocs". If Neon gives no usable answer in two tries, go on without it. Settle each point of both: change the contract or, if it is the design that is wrong, the design, or decide that both are right as they are. Look first whether somebody relies on a promise before you drop it. Then send the subagent the changed sentences, and the promises that you dropped, with SendMessage, to look at the fixes, and settle what it still finds.
8. Message SUBSYSTEM\_test\_manager that the contract is ready, which also starts it if it is parked. Say that the risky cases are beside it, to open after it has its own. It first sends you objections to the design, or one line that it has none. Answer each one, by a change or a reason. If the code is still to be written, message the coder with the job only after that, and go on from step 2 of "All Four: Change a Subsystem That Has Tests" in [test\_systems\_\_runbook](./test_systems__runbook.md). If the subsystem has no test\_manager yet, message test\_systems\_manager instead, who then sends you the objections too.

## Gotchas

- nn-gdocs create without --beside or --folder puts the new doc in the default `NN` folder, away from the contract.
