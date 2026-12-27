Parent: [test\_systems\_\_AA](../test_systems__AA.md) · Exports To: src/nn/test\_systems/docs/test\_systems\_\_runbook.md · Owner: test\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T06:03Z · #last\_fast\_review: 2026-12-27T03:24Z · #last\_full\_review: 2026-12-26T20:58Z Related: [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md) · [directory\_structure\_\_AA](../../pinfo/directory_structure/directory_structure__AA.md)

---

How to write a subsystem's contract and test the subsystem from it: the steps

- When to read this: you manage a subsystem that needs a contract, you are changing the code of a subsystem that has a contract or tests, or you decide on or write a subsystem's tests.
- Who does it: SUBSYSTEM\_manager, SUBSYSTEM\_coder, SUBSYSTEM\_test\_manager and SUBSYSTEM\_test\_coder, four different agents. test\_systems\_manager answers questions about this page.
- Done when: every promise in the contract has a passing test, or a line in the test plan that says why it has none.

The four agents work from one shared page, the contract, which lists everything the subsystem promises:

- The manager decides what the subsystem does. It writes the design and the contract.
- The coder writes the code, and owns its pull request from the first commit to the merge.
- The test\_manager decides what to test, writes the test plan, and judges failures that the test\_coder can't explain by a mistake in the test.
- The test\_coder writes all the test code, and owns its pull request.

The agents that write the code don't write its tests, because an agent that has seen the code tends to accept its mistakes as intended. Where a subsystem has all four, its manager and test\_manager write no code or tests, because that work, and the reviews after it, would fill their context.

When a subsystem doesn't have all four yet:

- No coder: the manager does the coder's steps too.
- No test\_coder: the test\_manager does the test\_coder's steps too.
- No coder and no test\_coder: the manager and the test\_manager do all the steps between them, with these differences. The manager opens its pull request when the code is ready, and tells the other the branch and the promises. The other makes its own branch from it and gives back that branch's name. They need no empty first commits, no draft pull requests and no "Now:" line.
- No test\_manager: write the contract anyway, and leave the existing tests alone. When a change needs new or different tests, or an existing test fails, ask test\_systems\_manager, who then takes the test\_manager's place in the steps below and has the tests written from the contract. Whoever writes them follows the steps and reading rules of the test\_coder.

In branch names, always use your own agent name, because Git hooks refuse a branch that is named for another agent. gdocs\_tools has a coder and a test\_coder of its own, but no contract of its own: gdocs\_tools\_coder works for tools\_manager, and gdocs\_tools\_test\_coder for tools\_test\_manager. Their contract and test plan are tools\_\_contract (Drive only) and tools\_\_test\_plan (Drive only).

[NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md) defines each kind of doc below, and [directory\_structure\_\_AA](../../pinfo/directory_structure/directory_structure__AA.md) says where contracts and tests go. A subsystem with a test\_manager of its own gets a contract of its own; a smaller one gets a section in its parent's contract. The risky cases and the test plan go beside the contract. All three are Google Docs, so a change to one is live at once and isn't part of a pull request.

## Who May Read and Write What

- SUBSYSTEM\_\_contract: the manager writes it, and all four read it.
- The design (the subsystem's `__AA` and `__HLD` pages): only the manager changes it. All four read it, and may comment on it.
- SUBSYSTEM\_risky\_cases\_\_list (the cases that the manager thinks most likely to go wrong): the manager writes it. The test\_manager reads it only after working out its own cases. The coder and the test\_coder may read it, but the test plan already holds what the test\_coder needs from it.
- SUBSYSTEM\_\_test\_plan: the test\_manager writes it and the test\_coder reads it. The manager and the coder never read it.
- Code: the coder writes it and the manager may read it. The test\_manager and the test\_coder never read it.
- Test code (the subsystem's tests/ directories, and a few older \*\_\_test.py files still beside the code): the test\_coder writes it and the test\_manager may read it. The manager and the coder never read it. If a test in src/nn/common/tests/ lists parts of several subsystems, each test\_coder changes the lines of its own subsystem.

An agent that does another one's steps, because the subsystem doesn't have that agent yet, may also read and write what that one may.

"Never" also rules out diffs, pull requests, Git history and searches that would show what you may not read. To check which branch or commit you're on, a test\_manager or test\_coder uses git status or git rev-parse, because git log shows the coder's commit messages. Give any mini-agent you hand work to the same rule. Your worktree may refuse to open files that you may not read, new folders included (agent\_systems\_manager sets this up when it creates or renames an agent), but it can't catch everything, so keep to the rule yourself. It can also refuse a file that you may read, when a Bash command uses cd and then a relative path: give the file's full path instead.

In another agent's pull request, read only the review comments, because its description tells how the work was done. So the coder and the test\_coder each do the privacy check of [code\_review\_\_runbook](../../design_to_main/code_review/docs/code_review__runbook.md) on their own files only, and the reviewers check the whole diff. Merging another agent's branch without opening its files isn't reading them. If you accidentally see something you may not read, don't use it, and tell your manager: the coder tells the manager, and the test\_coder the test\_manager. A manager or test\_manager writes down what was seen in its own handoff doc or session note.

## Manager: Write the Contract

Who does it: SUBSYSTEM\_manager. [efficiency\_\_contract](../../operations/efficiency/docs/efficiency__contract.md) is a good model of a whole contract.

1\. List the commands and functions that others may call. Leave out the parts inside a tool, unless a likely mistake in one wouldn't show in a test of the whole tool. For example, a log reader that counts too few tokens gives a normal-looking report with wrong numbers, so list the log reader too, with how to call it.

2\. For each, give the inputs, outputs, states and errors as a caller sees them. Write each promise so that a test can clearly pass or fail it. When a caller must act on a refusal or an error, say what its message must name, such as the next command to run or the setting to change, and what is true after that step. Don't promise the wording: a test checks what the message names, and can run the command. Don't say how the code works, because the tests would then check that instead of the promise.

3\. List what must already be true outside the subsystem, such as a program being installed or a GitHub setting being on. For each, say what the caller sees when it isn't true, or write "not checked".

4\. For each command, say what a run changes. Then name the things that a caller might think it changes, but it doesn't: "--dry-run writes nothing". Nobody tests for a side effect that isn't written down.

5\. Name a way to pass in a fake for each outside program, because tests may not patch private functions. Put † after a promise that can be checked only by running the real program, and say in the contract what † means.

6\. In SUBSYSTEM\_risky\_cases\_\_list, list the cases most likely to go wrong. Describe each as someone using the tool would see it: "two jobs ask at the same moment, and together they would pass the limit". Keep the list out of the contract, so that the test\_manager works out its own cases before seeing yours.

7\. Message SUBSYSTEM\_test\_manager that the contract is ready, which also starts it if it is parked. Say that the risky cases are beside it, to open after it has its own. If the subsystem has no test\_manager yet, message test\_systems\_manager instead.

## Test\_manager: Decide What to Test

Who does it: SUBSYSTEM\_test\_manager.

1\. If there is no contract yet, park. The manager's message starts you again.

2\. Read the contract and work out your own cases from it. Then open the risky cases and add what you missed, so that the test plan covers both lists. If your first job is only a few promises, do it without the risky cases, and open them when you have your own cases for the whole contract. Then add what is missing for those first promises too.

3\. Where the contract is unclear, incomplete or contradicts itself, or doesn't say what should happen in a risky case, ask the manager to fix the contract, and go on with the other promises meanwhile. Never look in the code for the answer. The tests check only what the contract promises: if the design promises more, ask the manager to add it to the contract.

4\. Write the test plan: for each promise, the cases to test, and which promises aren't tested yet and why. Write each case so that the test\_coder can write its test from the contract and the plan alone: the input, and what must happen. Create the plan beside the contract with nn-gdocs create --title SUBSYSTEM\_\_test\_plan --beside CONTRACT, where CONTRACT is the contract's link. A † promise goes under not tested yet: tell test\_systems\_manager about it, who decides whether an `end_to_end_test` or `outside_dependency_test` should check it, and has that test written. A promise that the subsystem breaks today goes there too, until its fix is on main.

5\. Message SUBSYSTEM\_test\_coder: which promises to test, and the branch to start from: the coder's branch if the code changes too, and otherwise main.

6\. When the test\_coder reports a failure that it can't explain by a mistake in the test, decide from the contract who is right. If the test is wrong, tell the test\_coder what it should expect. If the code breaks a promise, tell the coder (or the manager, if the fault is already on main) which promise, the input, what you expected and what happened, without showing test code. If the contract is unclear, ask the manager. If the coder or the manager still disagrees with you, nn-leader decides.

7\. When the test\_coder says that it is done, bring the test plan up to date. When every promise has a passing test or a line in the plan, tell the manager, and say which promises aren't tested.

## Test\_coder: Write the Tests

Who does it: SUBSYSTEM\_test\_coder.

1\. Read the design, the contract and the test plan. Don't read all the tests: list them with uv run pytest --collect-only -q --tb=line PATH \| sed 's/\\\[.\*//' \| sort -u (step 4 says what PATH is), and read only the test files that your job touches. If the plan or the contract is unclear or can't be tested as written, ask the test\_manager, and go on with the rest meanwhile.

2\. Cut your branch, SUBSYSTEM\_test\_coder/TASK, from the branch that the test\_manager named: git fetch origin, and then git switch --no-track -c SUBSYSTEM\_test\_coder/TASK origin/BRANCH. Make an empty first commit, push it with git push --set-upstream origin HEAD, and open a draft pull request into BRANCH. Put the test\_manager's message in its description, and below it a line that starts with "Now:" and says what you are doing. Update that line after each push, so that a fresh session of yours can go on from there. If the first tests need test files that are still in an open pull request, wait until that one is merged, and then cut the branch.

3\. Write the tests, in tests/. Replace every outside program with a fake, passed in the way the contract names. The only exceptions are git, on a temporary repository, and bash with ordinary text programs such as cat, grep and jq, on temporary files: these may be real. Test what the contract promises and nothing more. Before you add a test, look through the subsystem's tests for one that already checks the promise, and extend that one. Add an input to a test only if it could catch a mistake that the inputs already there would miss. When a test combines two lists of inputs, try each value once, not every pair. Don't write mutation tests, which put a mistake into the code on purpose: other tests find the same faults more cheaply. When many tests need the same slow setup, such as a Git repository, build it once and give each test a copy. Name a test file after what it covers: one module, or a whole tool. A test file never imports from another test file. Helpers and fakes that several test files share go in a NAME\_\_common.py file, such as mac\_request\_fakes\_\_common.py, in the tests/ folder of the lowest directory that covers all the tests that use them. Shared pytest fixtures go in the conftest.py of the tests/ folder. If tests in several tests/ folders share a fixture, write it in a NAME\_\_common.py file, placed as above, and import it in the conftest.py of each of these folders. Name it in that file's \_\_all\_\_ too, because ruff refuses an import that looks unused. Never put a conftest.py outside a tests/ folder: the test\_coder may not open it there. Keep an existing test if it checks a promise. Change or drop it if it checks how the code works inside, or something the contract doesn't promise.

4\. Run them with uv run pytest --tb=line PATH, where PATH is the subsystem's directory. A subsystem with a pyproject.toml of its own, such as nn\_gdocs, is a separate uv project: run every pytest command on this page from inside its directory, with . as PATH. The option --tb=line keeps nearly all of the subsystem's code out of the output. An import error or a warning can still show a line of it: treat that as seen by accident.

5\. If your branch is cut from a coder's, a test of an unfinished promise fails anyway, so judge failures only when that coder says that the code is finished. When a test then fails, first look for a mistake in the test. If you find none, tell the test\_manager which promise seems broken, the input, what you expected and what happened. Never change a test only to make it pass. Keep a test of a broken promise out of main until the fix is ready. If a test file has both passing and failing tests, put only the passing ones in the pull request, and the whole file on a second branch, cut from the pull request's branch, and tell the test\_manager that branch's name, for the test plan.

6\. When a test couldn't run or never finishes, for example because a program was missing, don't count it as passed or report a broken promise. Fix the cause, or tell the test\_manager if it is in the subsystem, and run the test again. If it still hangs when nothing is missing, that is a failure: go to step 5. If the cause can't be fixed, the test\_manager lists the promise in the test plan as not tested yet, with the reason.

7\. When only tests change, as with a subsystem's first tests, your pull request goes into main. Mark it ready, get it reviewed, settle the findings, get it reviewed again and merge it, as the merge skill says. Put this in its description for the reviewers: "This is a tests-only pull request by an agent who may not read the subsystem's code. Describe each finding by behavior and cite the contract, not the code." When the code changes too, or is new, the next section says how the tests reach main, even if they are the subsystem's first.

8\. At the end, tell the test\_manager in a few lines what was merged, which promises now have tests, and what differs from the plan.

If a reviewer wants something tested that the contract doesn't promise, ask the test\_manager, who asks the manager to add the promise. If the manager says no, decline the finding.

## All Four: Change a Subsystem That Has Tests

This section is for a change that adds, alters or removes a promise, or fixes a broken one. If the tool has tests but isn't in a contract yet, the manager first writes its section of the contract, or at least the promises that the change touches.

For any other change to the code, the coder needs no new tests, but the existing ones must still pass. It runs them from its worktree's top directory with uv run python -m nn.test\_systems.affected\_tests\_run -- --tb=no -rN --disable-warnings. That runs all tests that its changes can affect, in other subsystems and in nn\_gdocs too, and shows how many passed and failed and no test code. If one fails, the coder gives its branch to its test\_manager, who runs the tests again with --tb=line to see which test failed. If the failing test belongs to another subsystem, the coder's test\_manager passes the branch on to the test\_manager there. The test\_manager has its test\_coder look for a mistake in the test, and then judges, as step 6 of "Test\_manager: Decide What to Test" says. If the test is wrong, the test\_coder fixes it on a branch cut from the coder's, and the fix reaches the coder as in steps 4, 6 and 7 below.

1\. The manager: if a promise changes, change the contract first. Then message the coder with the job, and the test\_manager with the promises that are new, changed, removed or fixed. Each job costs the agents start-up reading, so send a day's small changes as one job. Send a fix at once.

2\. The coder: open a draft pull request into main at once, with an empty first commit, and tell the test\_manager its branch. If your branch is stacked on another pull request, open the draft into that one's branch instead (--base BRANCH). In the description, ask reviewers to describe each finding on a test by behavior, without quoting code. Write the code. When it is finished and pushed, tell the test\_coder, and tell it again after each later push that changes the code.

3\. The test\_manager: update the test plan, and message the test\_coder with the coder's branch and the promises. Until the coder's pull request is merged, the contract is ahead of main, so don't report a new or changed promise as broken on main. If that pull request is closed without merging, the manager puts the contract back and tells the test\_manager, who does the same with the test plan.

4\. The test\_coder: cut your branch from the coder's and open a draft pull request into the coder's branch, as step 2 of "Test\_coder: Write the Tests" says. It shows only the tests, and nobody reviews it by itself. Write the tests while the coder writes the code. When the coder says that it has pushed, run git fetch origin and git merge origin/CODER-BRANCH on your branch, and test again. If the coder's pull request is stacked on another one that you also wrote tests for, merge your own branch for that one into your new branch, so that shared test files don't conflict later.

5\. The test\_coder, when the tests are for a fix: also run them once against the code without it, to see that they catch the fault. Unpack origin/main (for a stacked pull request, the branch that it is stacked on) with git archive into a temporary folder ([directory\_structure\_\_AA](../../pinfo/directory_structure/directory_structure__AA.md), section "Temporary files", says where), add your test files, and run them there with --tb=no --disable-warnings, which shows almost no code. Delete the folder as soon as you have the result. The tests of the fix must fail there, because of the fault: one that pytest counts as an error, not as failed, proves nothing. If the tests can't run there because the fix adds a command or an option, skip this check and say so in your pull request. If one passes, it doesn't catch the fault, so change it until it does. If no test with fakes can show the fault, tell the test\_manager, who lists it in the test plan as not tested, with the reason.

6\. The test\_coder: when all the subsystem's tests pass on the coder's finished code, push, and tell the coder the name of your branch. Leave out a test that can't pass for another reason, such as another fault already on main, as steps 5 and 6 of "Test\_coder: Write the Tests" say.

7\. The coder: merge that branch into yours with git fetch origin, git merge origin/TEST-BRANCH and git push, and run affected\_tests\_run as above, because the change can also break another subsystem's tests. Do both before you ask for reviews, because every later commit cancels the approvals. GitHub then shows the test\_coder's pull request as merged, but its job goes on until yours is merged, and it keeps its "Now:" line true until then. Mark your pull request ready and get it reviewed. Never merge a change to a promise, or a fix of one, into main without its tests, so that code and tests never disagree there. The only exception is a promise that the test plan lists as not tested: the test\_manager tells you so.

8\. The coder and the test\_coder: each settles the findings on its own files and fixes only those. The coder tells the test\_coder when the reviews are in. The test\_coder reads the findings on test files, answers them, pushes its fixes to its own branch, the one from step 4, and tells the coder, or tells it which findings it declines and why. The coder merges the fixes together with its own, runs affected\_tests\_run again, puts all the declines in the description, and gets the next review. If a finding shows that the contract or the design is wrong, the coder tells the manager, and the test\_coder tells the test\_manager.

9\. The coder: merge the pull request as the merge skill says. Then tell the manager, the test\_manager and the test\_coder in a few lines what was merged, and what differs from the design or the contract. The test\_manager brings the test plan up to date.

If a test shows that a promise is already broken on main, the test\_coder keeps that test out of main, on a pushed branch, and reports it to the test\_manager. When the test\_manager agrees, it tells the manager, who starts the fix as a job at step 1 above. In step 4, the test\_coder copies the test from the branch that holds it, as the last paragraph of this section says, instead of writing it again.

If a merge stops at a conflict in a file you may not read, run git merge --abort and ask the agent whose file it is to make the same merge on a branch of its own, and then merge that branch. If it conflicts in both code and tests, each of you resolves its own files: the coder merges the test branch into its own again, resolves the code, takes the test files unopened from the test branch (git checkout --theirs -- TEST-FILES, then git add) and commits. The test\_coder then merges the coder's branch into its own, puts back what the test files lost, and the coder merges that. Git hooks refuse a commit that isn't on a branch, and a push to another agent's branch.

After the merge, the test\_coder runs git fetch origin and cuts a new branch from origin/main or from the coder's next branch for its next task. It never merges origin/main into the old branch: the pull request was squashed, so Git can report conflicts in the subsystem's code and show it. If the old branch still holds tests that aren't on main, it copies only those test files onto a new branch, with git checkout OLD-BRANCH -- TEST-FILES. That replaces each whole file, so it runs git diff HEAD -- TEST-FILES, puts back every test and change that only the new branch had, and then commits and pushes. When every test on the old branch is on main or on the new branch, the test\_coder deletes the old one. First it checks that gh pr list --head OLD-BRANCH and gh pr list --base OLD-BRANCH both list no open pull request, and then, if the branch still exists on GitHub, it runs git push origin --delete OLD-BRANCH. GitHub closes a pull request when its branch or its base branch is deleted. Whoever merged the pull request has already deleted the test branch there if the pull request held all its commits and no other open one uses it (the merge skill, "After merging").

## Gotchas

- A command's help said that --dry-run only read, but it wrote to a doc. No contract said what it never changes, so no test looked: see step 4 of the manager's steps.
- nn-gdocs create without --beside or --folder puts the new doc in the default NN folder, away from the contract.
