Parent: [design\_to\_main\_\_AA](../design_to_main__AA.md) · Owner: design\_to\_main\_manager · Exports To: src/nn/design\_to\_main/docs/design\_to\_main\_\_HLD.md · Status: #raw · #edit · #last\_edit: 2026-12-27T19:56Z · #last\_fast\_review: 2026-12-27T19:55Z · #last\_full\_review: 2026-12-26T01:04Z

Read to use: [test\_systems\_\_runbook](../../test_systems/docs/test_systems__runbook.md) · [code\_review\_\_runbook](../code_review/docs/code_review__runbook.md)

Read to change: coders\_and\_test\_managers\_\_HLD (Drive only) · [merge\_\_HLD](../merge/docs/merge__HLD.md)

---

How agents take a design to main: who reads what, who may object, and who decides (high-level design)

This page is the one place for these rules, and other pages link here. The design is a subsystem's `__AA` and `__HLD` pages. The contract lists everything the subsystem promises to do. The code side is the subsystem's manager, plus its coder if it gets one. The test side is its tester, or its test\_manager and test\_coder if they replace the tester. A subsystem that has no contract or tester yet follows these rules once it has them.

## How a Job Runs

[test\_systems\_\_runbook](../../test_systems/docs/test_systems__runbook.md) has the exact steps, with the commands. It also says who does the coder's or the test\_coder's steps in a subsystem that doesn't have one, and what happens when a test fails.

- The design and the contract come first, then the test plan. The manager writes the design and the contract, with the names of new functions and options that tests must call. The test\_manager then decides what to test.
- The coder writes the code while the test\_coder writes the tests, so neither waits for the other. A job that changes no promise and fixes no fault needs no new tests.
- All tests come before the reviews. The coder runs the old tests that its change can affect. The test\_coder fixes or deletes the old tests that no longer hold, as the test plan says, and runs the new ones on the finished code. Then the coder merges the tests into its branch. Reviews wait for this because each new commit cancels the approvals, so a review before the tests are in is often done twice.
- All reviews start at once, as soon as the pull request is ready, while the coder still knows why it wrote each line. The coder waits for all of them and answers them in one commit. If the findings on the tests need changes, it includes the test\_coder's fixes.
- The coder merges, and then reports to the manager and the test\_manager. The merge gate runs the tests that the change can affect once more on the pull request combined with the newest main ([merge\_\_HLD](../merge/docs/merge__HLD.md)).
- In one subsystem, jobs go one after the other, because each builds on the last. Small changes to the same files go together as one job, up to the size that one review can take. A second coder and test\_coder are added only when an independent job waits: one that changes other files, and no promise that the running job relies on.
- One manager leads each job: the one whose contract the job changes, or, if it changes no contract, the one whose code it changes. If it changes several contracts, the manager with the most to change leads, and the others review the design before the coding starts. If they can't agree on who leads or on the design, nn-leader decides.
- A job sometimes needs a few lines changed in a file that another subsystem owns. Whoever does the job may change them in its own pull request once that file's owner has said yes to the exact change. Without a yes, the owner makes the change. Whoever writes the owner's tests changes the tests, as [test\_systems\_\_runbook](../../test_systems/docs/test_systems__runbook.md) says.

## Who Reads What

- Everyone on both sides reads the design and the contract. Otherwise nobody notices a promise that is missing from the contract.
- The code side never opens the tests or the test plan, and the test side never opens the code. Otherwise the tests repeat the code's mistakes. Their messages name the promise and what happened, not lines of code or tests. Settings block the code for the test side, and the tests for the coders. No setting blocks the test plan for the code side, or the tests for most managers: there, only this rule does.
- Of the agents, only the manager changes the design and the contract, and asks the user before changing what the user decided. Otherwise a design gets bent to fit the code.

## Who May Object

- Anyone may object to the design, the contract, the test plan, the task or the work they are given. They tell whoever wrote it what is wrong, and what will go wrong if it stays. If they can't go on without an answer, they stop and don't guess, and if no answer comes, they tell nn-leader. Otherwise code gets built on a guess.
- An objection that could make the current change wrong is settled before the merge. Otherwise a fault that someone saw reaches main anyway.

## Who Decides

- The two sides first try to settle a dispute themselves, by message. Most should end here: on December 25, one manager and its tester settled about ten that way, and needed nobody else.
- If they can't, either side asks nn-leader for the subsystem's expert. It rules whether the code, the tests or both are wrong, by what the contract and the design say. The expert has read everything, tests included, and has written none of it. Its decision stands, and the side at fault fixes its work. Otherwise two agents who each see only half can argue forever.
- The expert tells both sides which promise was broken and what happened, but shows neither side the other's files.
- If the expert thinks that the design or the contract is wrong, or that they contradict each other or don't cover the point, it tells the manager, who owns both and decides.
- If the expert and the manager disagree about that, nn-leader decides, and asks the user only about what the subsystem's tools should do.
- The manager looks after the expert, which means its instructions, and that it runs and is up to date, but doesn't approve its decisions.

No subsystem has such an expert yet. Today's experts only answer questions: they can't run anything, and haven't read the tests. So we start without a new tool. When a side asks for an expert, nn-leader starts a mini-agent for that one dispute, gives it the files and a throwaway copy of the branch to run tests in, and closes it afterwards. We build more only if such disputes turn out to be common.

Findings from a pull request's reviewers are settled as [code\_review\_\_runbook](../code_review/docs/code_review__runbook.md) says.

## When Something Changes

- If the design or the contract changes during the work, the manager tells both sides what changed, even when the user made the edit. Each side updates its work, and starts over only if little of it can stay. Otherwise the code and the tests follow different versions.
- If a change breaks a promise that other work relies on, whoever wrote the change's pull request finds that work, finished or in another open pull request, and gets it fixed by its owner, before the merge or in the same one. Otherwise something finished breaks, or an approved pull request merges against a promise that is gone. Tests catch part of this, because the tests that a change can affect run just before it merges.

## Where This Comes From

The rules come from the old NedsNodes project's [design-to-main design](https://github.com/nedsnodes/nedsnodes/blob/fcd1adca19/docs/design-to-main/design-to-main-state-machine.system.design.md), and the way disputes go from the expert to the manager, nn-leader and the user comes from the user, on December 25. That design was never used with real agents: only its core was written, and it ran only in its own tests. We leave out its state machine, counters, forms and extra approval steps. The user, December 25: "The old project died because process became too heavy."
