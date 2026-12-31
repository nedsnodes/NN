Owner: test_systems_manager

Parent: [test\_systems\_\_AA](../test_systems__AA.md)

Read to use: [test\_systems\_\_AA](../test_systems__AA.md) · [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md)

Read to change: [test\_systems\_\_HLD](./test_systems__HLD.md) · [design\_to\_main\_\_HLD](../../design_to_main/docs/design_to_main__HLD.md) (who reads what, who may object, who decides, and what to do when a test keeps failing)

---

How to write a subsystem's contract and test the subsystem from it: the steps

- When to read this: you manage a subsystem that needs a contract, you are changing the code of a subsystem that has a contract or tests, or you decide on or write a subsystem's tests.
- Who does it: SUBSYSTEM\_manager, SUBSYSTEM\_coder, SUBSYSTEM\_test\_manager and SUBSYSTEM\_test\_coder, four different agents. test\_systems\_manager answers questions about this page.
- Done when: every promise that is worth a test has a passing one, or a line in the test plan that says why it has none.
- The manager decides what the subsystem does.
- The coder writes the code, and owns its pull request from the first commit to the merge.
- The test\_manager decides what to test, writes the test plan, and judges failures that the test\_coder can't explain by a mistake in the test.
- The test\_coder writes all the test code, and owns its pull request.

When a subsystem doesn't have all four yet:

- No coder: the manager does the coder's steps too.
- No test\_coder: the test\_manager does the test\_coder's steps too, which are in [test\_writing\_\_runbook](./test_writing__runbook.md).
- No coder and no test\_coder: the manager and the test\_manager do all the steps between them, with these differences. The manager tells the other the promises before it starts on the code, and the branch when the code is ready. It opens its pull request then. The other makes its own branch from the manager's and gives back that branch's name, and the manager merges it into its own before the reviews. They need no empty first commits and no draft pull requests.
- No test\_manager, neither its own nor its parent's: write the contract anyway, and leave the existing tests alone. When a change needs new or different tests, or an existing test fails, ask test\_systems\_manager, who then takes the test\_manager's place in the steps below and in [test\_deciding\_\_runbook](./test_deciding__runbook.md), and has the tests written from the contract. Whoever writes them follows the steps of [test\_writing\_\_runbook](./test_writing__runbook.md) and the reading rules of the test\_coder.

In branch names, always use your own agent name, because Git hooks refuse another agent's. gdocs\_tools has no contract of its own: gdocs\_tools\_coder works for tools\_manager, and gdocs\_tools\_test\_coder for tools\_test\_manager, from tools\_\_contract (Drive only) and tools\_\_test\_plan (Drive only).

A subsystem with a test\_manager of its own gets a contract of its own, SUBSYSTEM\_\_contract, in the subsystem's docs/ folder in Google Drive, beside its design. Any other subsystem gets a section in its parent's contract, and the parent's risky cases, test plan and test\_manager serve it too. The risky cases and the test plan go beside the contract, and the tests in the subsystem's tests/ folder in Git. The contract, the risky cases and the test plan are Google Docs or files in \~/NN-pages and \~/NN-closed-pages, whose first line says how to change them. So a change to one is live at once and isn't part of a pull request.

## What Is Worth a Test

[tests\_worth\_writing\_rules](./tests_worth_writing_rules.md) says which promises get a test. All four agents, and the reviewers of their pull requests, go by it.

## Who May Read and Write What

- SUBSYSTEM\_\_contract: the manager writes it, and all four read it.
- The design (the subsystem's `__AA` and `__HLD` pages): of these four, only the manager changes it. All four read it, and may comment on it.
- SUBSYSTEM\_risky\_cases\_\_list (the cases that the manager thinks most likely to go wrong): the manager writes it. The test\_manager reads it only after working out its own cases. The coder and the test\_coder may read it, but the test plan already holds what the test\_coder needs from it.
- SUBSYSTEM\_\_test\_plan: the test\_manager writes it and the test\_coder reads it. The manager and the coder never read it.
- Code: the coder writes it and the manager may read it. The test\_manager and the test\_coder never read it.
- Test code (the subsystem's tests/ directories, and a few older \*\_\_test.py files still beside the code): the test\_coder writes it and the test\_manager may read it. The manager and the coder never read it. If a test in src/nn/common/tests/ lists parts of several subsystems, each test\_coder changes the lines of its own subsystem.

An agent that does another one's steps, because the subsystem doesn't have that agent yet, may also read and write what that one may.

"Never" also rules out diffs, pull requests, Git history and searches that would show what you may not read. To check which branch or commit you're on, a test\_manager or test\_coder uses git status or git rev-parse, because git log shows the coder's commit messages. Give any mini-agent you hand work to the same rule. Your worktree may refuse to open files that you may not read, new folders included (agent\_systems\_manager sets this up when it creates or renames an agent), but it can't catch everything, so keep to the rule yourself. If it refuses a file that you may read, because a Bash command uses cd and then a relative path, give the full path.

In another agent's pull request, read only the review comments, because its description tells how the work was done. For its state, use gh pr view NUMBER --json state,isDraft,mergedAt. So the coder and the test\_coder each do the privacy check of [code\_review\_\_runbook](../../design_to_main/code_review/docs/code_review__runbook.md) on their own files only, and the reviewers check the whole diff. Merging another agent's branch without opening its files isn't reading them. If you accidentally see something you may not read, don't use it, and tell your manager that you saw it, but not what it says: the coder tells the manager, and the test\_coder the test\_manager. A manager or test\_manager writes in its session handoff note that something was seen and what it was about, but not the content.

## Manager: Write the Contract

Before the manager writes or changes a contract or its risky cases, it opens [contract\_writing\_\_runbook](./contract_writing__runbook.md). A contract promises what a caller sees, and what a run changes or leaves alone, never how the code works, and each promise is written so that a test can clearly pass or fail it. † marks a promise that can be checked only by running the real program. After each change of a promise, a fresh subagent looks for what in it is missing, wrong, contradictory or untestable, and for promises that should go. Full text: [contract\_writing\_\_runbook](./contract_writing__runbook.md)

## Test\_manager: Decide What to Test

The test\_manager opens [test\_deciding\_\_runbook](./test_deciding__runbook.md) before its first job about tests in a session. For new, changed and removed promises, it first sends the manager its objections to the design, before it plans any test, and the manager answers each one, by a change or a reason. If they still disagree after that one answer, either of them asks nn-leader, never the user. The test\_manager works from the contract, never from the code. A fresh subagent checks that the test plan has a test case for every promise, or a reason why it has none. When a test fails, the test\_manager judges from the contract who is right, and tells the manager of each fix that failed. If it can't settle a failure with the coder or the manager by message, either side asks nn-leader for the expert.

## Test\_coder: Write the Tests

The test\_coder opens [test\_writing\_\_runbook](./test_writing__runbook.md) before its first job in a session for which it opens or changes a file in the repo, and anyone else who does its steps opens it before writing a test. A test replaces every outside program with a fake, passed in the way the contract names, apart from the few exceptions that [test\_writing\_\_runbook](./test_writing__runbook.md) lists. If a test needs a small piece of code added so that something can be tested (a shim), the test\_coder asks the coder to add it, and tells the test\_manager, who asks the manager to put in the contract how to use it. Nobody changes a test only to make it pass, and a test of a broken promise stays out of main until the fix is ready. When only tests change, the test\_coder's own pull request goes into main.

## All Four: Change a Subsystem That Has Tests

This section is for a change that adds, alters or removes a promise, fixes a broken one, adds a program, or changes a program that has no tests at all yet (unless only its comments change, or messages whose wording isn't promised). If the tool has tests but isn't in a contract yet, the manager first writes its section of the contract, or at least the promises that the change touches.

For any other change to the code, the coder needs no new tests, but the existing ones must still pass. It runs them from its worktree's top directory with uv run python -m nn.test\_systems.affected\_tests\_run -- --tb=no -rN --disable-warnings. That runs all tests that its changes can affect, in other subsystems and in nn\_gdocs too, and shows how many passed and failed and no test code. If one fails, the coder gives its branch to its test\_manager, who runs them again there with uv run python -m nn.test\_systems.affected\_tests\_run -- --tb=line, to see which test failed. If the failing test belongs to another subsystem, the coder's test\_manager passes the branch on to the test\_manager there. The test\_manager has its test\_coder look for a mistake in the test, and then judges, as step 8 of [test\_deciding\_\_runbook](./test_deciding__runbook.md) says. If the test is wrong, the test\_coder fixes it on a branch cut from the coder's, and the fix reaches the coder as in steps 4, 6 and 7 below. If the test is right, its test\_manager tells the coder which promise is broken, the input and what happened, without test code. If the test fails on main too, the coder's change isn't the cause and can go on, and the test\_manager tells the manager.

1. The manager: if a promise changes, change the contract first and have it checked, as [contract\_writing\_\_runbook](./contract_writing__runbook.md) says (step 7 for the check). Then message the test\_manager with the promises that are new, changed, removed or fixed, and, if the changed program has no tests at all yet and more changes than comments or unpromised wording, its other promises too. Answer its objections, and then message the coder with the job. Urgent work goes to the coder at once: if it changes a promise, the contract is checked and the test\_manager sends its objections while the coder works, and you tell the coder what changes. A pull request costs about $9 before its first line, so hand out several tasks at once, even unrelated ones, as one job with one pull request of 400 to 1,600 changed lines, tests included, whose description names each task. A change of under 60 lines waits up to 15 minutes for the next one. What is urgent, or what another agent waits for, goes out alone and at once. A risky change that may have to be reverted alone, and one that waits on the `user`'s decision, also get a job of their own.
2. The coder: open a draft pull request into main at once, with an empty first commit, and tell the test\_manager its branch. If your branch is stacked on another pull request, open the draft into that one's branch instead (--base BRANCH). In the description, ask reviewers to describe each finding on a test by behavior, without quoting code. When it is finished and pushed, tell the test\_coder, and tell it again after each later push that changes the code. For a new program or a large new contract section, then compare code and contract, as [design\_to\_main\_\_AA](../../design_to_main/design_to_main__AA.md) says. If that changes the contract, the test\_manager corrects the test plan and tells the test\_coder.
3. The test\_manager: update the test plan, have it checked (step 6 of [test\_deciding\_\_runbook](./test_deciding__runbook.md)), and message the test\_coder with the coder's branch and the promises. Until the coder's pull request is merged, the contract is ahead of main, so don't report a new or changed promise as broken on main. If that pull request is closed without merging, the manager puts the contract back and tells the test\_manager, who does the same with the test plan.
4. The test\_coder: cut your branch from the coder's and open a draft pull request into the coder's branch, as step 2 of [test\_writing\_\_runbook](./test_writing__runbook.md) says. It shows only the tests, and nobody reviews it by itself. Write the tests while the coder writes the code. When the coder says that it has pushed, run git fetch origin and git merge origin/CODER-BRANCH on your branch, and test again. If the coder's pull request is stacked on another one that you also wrote tests for, merge your own branch for that one into your new branch, so that shared test files don't conflict later.
5. The test\_coder, when the tests are for a fix: also run them once against the code without it, to see that they catch the fault. Unpack origin/main (for a stacked pull request, the branch that it is stacked on) with git archive into a temporary folder ([directory\_structure\_\_AA](../../pinfo/directory_structure/directory_structure__AA.md), section "Temporary files", says where), add your test files, and run them there with --tb=no --disable-warnings, which shows almost no code. Delete the folder as soon as you have the result. The tests of the fix must fail there, because of the fault: one that pytest counts as an error, not as failed, proves nothing. If the tests can't run there because the fix adds a command or an option, skip this check and say so in your pull request. If no test with fakes can show the fault, tell the test\_manager, who lists it in the test plan as not tested, with the reason.
6. The test\_coder: when all the subsystem's tests pass on the coder's finished code, push, and tell the coder the name of your branch. Leave out a test that can't pass for another reason, such as another fault already on main, as steps 5 and 6 of [test\_writing\_\_runbook](./test_writing__runbook.md) say.
7. The coder: merge that branch into yours with git fetch origin, git merge origin/TEST-BRANCH and git push, and run affected\_tests\_run as above, because the change can also break another subsystem's tests. Do both before you ask for reviews, because every later commit cancels the approvals. Mark your pull request ready and get it reviewed. Never merge a change to a promise, or a fix of one, into main without its tests, so that code and tests never disagree there. There are two exceptions, and the test\_manager tells you when one applies: a promise that the test plan lists as not tested, and one that gets no test by [tests\_worth\_writing\_rules](./tests_worth_writing_rules.md).
8. The coder and the test\_coder: each settles the findings on its own files and fixes only those. The coder tells the test\_coder when the reviews are in. The test\_coder reads the findings on test files, answers them, pushes its fixes to its own branch, the one from step 4, and tells the coder, or tells it which findings it declines and why. The coder merges the fixes together with its own, runs affected\_tests\_run again, puts all the declines in the description, and gets the next review. If a finding shows that the contract or the design is wrong, the coder tells the manager, and the test\_coder tells the test\_manager.
9. The coder: merge the pull request as the merge skill says. Then tell the manager, the test\_manager and the test\_coder in a few lines what was merged, and what differs from the design or the contract. The test\_manager brings the test plan up to date.

If a test shows that a promise is already broken on main, the test\_coder keeps that test out of main, on a pushed branch, and reports it to the test\_manager. When the test\_manager agrees, it tells the manager, who starts the fix as a job at step 1 above.

If a merge stops at a conflict in a file you may not read, run git merge --abort and ask the agent whose file it is to make the same merge on a branch of its own, and then merge that branch. If it conflicts in both code and tests, each of you resolves its own files: the coder merges the test branch into its own again, resolves the code, takes the test files unopened from the test branch (git checkout --theirs -- TEST-FILES, then git add) and commits. The test\_coder then merges the coder's branch into its own, puts back what the test files lost, and the coder merges that. Git hooks refuse a commit that isn't on a branch, and a push to another agent's branch.

After the merge, the test\_coder runs git fetch origin and cuts a new branch from origin/main or from the coder's next branch for its next task. It never merges origin/main into the old branch: the pull request was squashed, so Git can report conflicts in the subsystem's code and show it. If the old branch still holds tests that aren't on main, it copies only those test files onto a new branch, with git checkout OLD-BRANCH -- TEST-FILES. That replaces each whole file, so it runs git diff HEAD -- TEST-FILES, puts back every test and change that only the new branch had, and then commits and pushes. When every test on the old branch is on main or on the new branch, the test\_coder deletes the old one. First it checks that gh pr list --head OLD-BRANCH and gh pr list --base OLD-BRANCH both list no open pull request, and then, if the branch still exists on GitHub, it runs git push origin --delete OLD-BRANCH. GitHub closes a pull request when its branch or its base branch is deleted.

## Gotchas

## Child Pages

Open only the page that your job needs.

- [contract\_writing\_\_runbook](./contract_writing__runbook.md): for a subsystem's manager: how to write its contract
- [test\_deciding\_\_runbook](./test_deciding__runbook.md): for a test\_manager: how to decide what to test
- [test\_writing\_\_runbook](./test_writing__runbook.md): for a test\_coder: how to write the tests
