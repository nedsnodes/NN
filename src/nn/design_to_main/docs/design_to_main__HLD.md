Owner: design_to_main_manager

Parent: [design\_to\_main\_\_AA](../design_to_main__AA.md)

To use or change design\_to\_main, read: [design\_to\_main\_\_AA](../design_to_main__AA.md) · [test\_systems\_\_runbook](../../test_systems/docs/test_systems__runbook.md) · [code\_review\_\_runbook](../code_review/docs/code_review__runbook.md)

To change how design\_to\_main itself works (its rules, code or tests), also read: design\_to\_main\_\_contract (Drive only) · coders\_and\_test\_managers\_\_HLD (Drive only) · [merge\_\_HLD](../merge/docs/merge__HLD.md)

---

How agents take a design to main: who reads what, who may object, and who decides (high-level design)

Read this page before you do your part of a job, not only to change how jobs run: it is the one place for these rules, and other pages link here. The design is a subsystem's `__AA` and `__HLD` pages, or, for a small subsystem without an `__HLD`, its section in the `__HLD` above it. The code side is the subsystem's manager, plus its coder if it gets one. The test side is its test\_manager, who also writes the tests, plus a test\_coder for a job that is too big for one session or would have to wait. Below, "the test\_coder" means whoever writes the tests. Where a subsystem has no contract or no test\_manager yet, only the rules that need the missing one wait.

## How a Job Runs

[test\_systems\_\_runbook](../../test_systems/docs/test_systems__runbook.md) has the exact steps, with the commands, and says who does the coder's or the test\_coder's steps in a subsystem that doesn't have one.

- First the manager writes the design and the contract, with the names of new functions and options that tests must call. The manager then has a checker look for what the design says and the contract doesn't promise, and adds what is missing ([contract\_writing\_\_runbook](../../test_systems/docs/contract_writing__runbook.md) has the step). Before any test is planned and before the coder starts, the test\_manager attacks the design: it sends the manager its objections, and the manager answers each one. The test\_manager then decides what to test, has a second checker look for promises that the test plan forgot, and adds what is missing ([test\_deciding\_\_runbook](../../test_systems/docs/test_deciding__runbook.md) has the step). The coder doesn't wait for the test plan or its check. A checker is a fresh subagent, started for one check, that wrote none of what it checks. A fix of the code that changes no promise needs neither the check of the contract nor the test\_manager's objections, though anyone may still object to it. In urgent work that changes a promise, the test\_manager sends its objections while the coder works.
- The coder writes the code while the test\_coder writes the tests, so neither waits for the other. A job needs no new tests if it changes no promise, fixes no broken promise, and neither adds a program nor changes one that has no tests at all yet (the test\_manager can say). A change of only comments, or of messages whose wording isn't promised, needs none either.
- All tests come before the reviews. The coder runs the old tests that its change can affect. If any fail, it gives its branch's name to the test\_manager, who finds out which ones, and whether the code or the test is wrong (When a Test Fails, below). The test\_coder fixes or deletes the old tests that no longer hold, as the test plan says, and runs the new and the changed ones on the finished code. Then the coder merges the tests into its branch. Reviews wait for this because each new commit cancels the approvals, so a review before the tests are in is often done twice.
- The reviews start as soon as the pull request is ready, while the coder still knows why it wrote each line: codex's and agy's at the same time, and Claude's, the most expensive, once codex has approved the commit ([code\_review\_\_HLD](../code_review/docs/code_review__HLD.md), section 2). The coder waits until the run\_reviews command ends, which it normally does without agy's review, and answers the findings in one commit, together with the test\_coder's fixes of the tests. [code\_review\_\_runbook](../code_review/docs/code_review__runbook.md), steps 2 to 6, has the details, also for a late request by agy.
- The coder merges, and then reports to the manager and the test\_manager. The merge gate runs the tests that the change can affect once more on the pull request combined with the newest main ([merge\_\_HLD](../merge/docs/merge__HLD.md)).
- In one subsystem, jobs go one after the other, because each builds on the last. Several tasks in the subsystem, even unrelated ones, go together as one job with one pull request: the git-and-github skill (.agents/skills/git-and-github/SKILL.md) says what size to aim for, how long a small change waits for the next one, and what goes out alone. A second coder and test\_coder are added only when an independent job waits: one that changes other files, where neither job relies on a promise that the other changes.
- One manager leads each job: the one whose contract the job changes, or, if it changes no contract, the one whose code it changes. If it changes several contracts, the manager with the most to change leads, and the others review the design before the coding starts. If they can't agree on who leads or on the design, nn-leader decides.
- Whoever does a job may change a few lines in a code file that another subsystem owns, in the job's own pull request, once that file's owner has said yes to the exact change. Otherwise the owner makes the change. Whoever writes the owner's tests changes the tests, as [test\_systems\_\_runbook](../../test_systems/docs/test_systems__runbook.md) says.

## Who Reads What

- Everyone on both sides reads the design and the contract. Otherwise nobody notices a promise that is missing from the contract.
- The code side never opens the tests or the test plan, and the test side never opens the code. Otherwise whoever writes the tests tends to take the code's mistakes for intended. Their messages name the promise, or say that the contract has none for the case, and what happened, not lines of code or tests. Settings block the code for the test side, and the tests for the coders. These settings stop only Claude Code's own file tools and simple commands such as cat: a search through a whole folder, or a script, still shows the files, so leave the other side's files out of your searches. No setting blocks the test plan for the code side, or the tests for most managers: there, only this rule does. The one exception: an agent that does the steps of another one, because its subsystem doesn't have that agent yet, may also read and write what that one may ([test\_systems\_\_runbook](../../test_systems/docs/test_systems__runbook.md)).
- Of the agents, only a subsystem's manager changes its `__HLD` and `__contract`. Otherwise a design gets bent to fit the code. Agents of other subsystems may correct its `__AA` page; its own coders and testers only comment on it.

## Who May Object

- Before you start your step, check what you were given. If you can't work from it, send it back to whoever wrote it, and say what is missing.
- Anyone may object to the design, the contract, the test plan, the task or the work they are given. They tell whoever wrote it what is wrong, and what will go wrong if it stays. If they can't go on without an answer, they stop and don't guess, and if no answer comes, they tell nn-leader. Otherwise code gets built on a guess.
- An objection that could make the current change wrong is settled before the merge. Otherwise a fault that someone saw reaches main anyway.

## Who Decides

- The two sides first try to settle a dispute themselves, by message.
- If they can't, either side asks nn-leader for the subsystem's expert. It rules whether the code, the tests or both are wrong, by what the contract and the design say. The expert has read everything, tests included, and has written none of it. Its decision stands: otherwise two agents who each see only half can argue forever.
- If the manager and the test\_manager still disagree about the design after the manager has answered an objection once, either asks nn-leader at once, never the `user`. nn-leader names the subsystem's expert or another `arbitrator_agent`. Its answer stands, with one exception: if it agrees with the test\_manager and the manager still doesn't, nn-leader decides ([test\_deciding\_\_runbook](../../test_systems/docs/test_deciding__runbook.md), step 2).
- The expert tells both sides which promise was broken and what happened, but shows neither side the other's files.
- If the expert thinks that the design or the contract is wrong, or that they contradict each other or don't cover the point, it tells the manager, who owns both and decides.
- If the expert and the manager disagree about that, nn-leader decides, and asks the user only about what the subsystem's tools should do.
- The manager looks after the expert, which means its instructions, and that it runs and is up to date, but doesn't approve its decisions.

No subsystem has such an expert yet. Today's experts only answer questions: they can't run anything, and haven't read the tests. So when a side asks for an expert, nn-leader starts a subagent that can run commands for that one dispute (mini\_agent\_start's Claude agents can only read), gives it the design, the contract, the test plan, the code, the tests and a throwaway copy of the branch to run tests in, and closes it afterwards. We build more only if such disputes turn out to be common.

Findings from a pull request's reviewers are settled as [code\_review\_\_runbook](../code_review/docs/code_review__runbook.md) says.

## When a Test Fails

The test\_coder looks for a mistake in the test first, and then the test\_manager judges by the contract who is right. Their steps are in [test\_writing\_\_runbook](../../test_systems/docs/test_writing__runbook.md) and [test\_deciding\_\_runbook](../../test_systems/docs/test_deciding__runbook.md).

- Whoever wrote the faulty part fixes it: the manager the design or the contract, the test\_manager the test plan, the test\_coder the test, and the coder the code. A wrong design is fixed first, then the contract, then the rest.
- A fix has failed if the test of the same promise still fails after it. The test\_manager tells the manager each time, and the manager counts the failed fixes of each promise. The count goes into the manager's session handoff note, so that its next session goes on from it.
- After three failed fixes for the same promise, nobody patches it again. The manager either has the faulty part for that promise, the code or the test, written again from scratch, or makes its design simpler.
- After three failed fixes of what was rewritten or made simpler, work on that promise stops, and the rest of the job goes on and may merge without it. The manager tells nn-leader, who asks the user what to do. Until the user answers, the promise's new code and its failing test stay out of main, and the design and the contract say that it isn't on main yet. If an older form of the promise already holds on main, its code and its test stay as they are there.
- At either point, the manager may drop the promise instead, if the program still does its job without it. The promise is then taken out of the design, the contract, the test plan, the code and the tests, and the manager tells nn-leader, who tells the `user`, and the `user` can bring it back.

## When Something Changes

- If the design or the contract changes during the work, the manager tells both sides what changed, even when the user made the edit. The check of the contract runs again on the sections that the change touches, also when only the design changed. The check of the test plan runs again when a promise changes, or the plan's cases or reasons, but not for what is added to settle that check's own findings. Each side updates its work, and starts over only if little of it can stay. Otherwise the code and the tests follow different versions.
- If a change breaks a promise that other work relies on, whoever wrote the change's pull request finds that work, finished or in another open pull request, and gets it fixed by its owner, before the merge or in the same one. Otherwise something finished breaks, or an approved pull request merges against a promise that is gone.

## Why So Little Process

No program starts these steps: each agent has to remember its own. Code enforces only the settings under Who Reads What and what the `merge gate` checks ([merge\_\_HLD](../merge/docs/merge__HLD.md)). A program that starts the two checks would save little more than the typing of a brief, which is less than its upkeep costs. These rules have no state machine, forms or extra approval steps, and the only thing that anyone counts is failed fixes of the same promise. An earlier project died because its process for code became too heavy. Its plan for the way from design to main, with gates that send bad work back, was never built, so that project's end says nothing against such gates. The rules above are the core of that plan, and we add no gates beyond them and the `merge gate`.
