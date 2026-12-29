Owner: design_to_main_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

To use or change design\_to\_main, read: [code\_review\_\_runbook](./code_review/docs/code_review__runbook.md) · [test\_systems\_\_runbook](../test_systems/docs/test_systems__runbook.md)

To change how design\_to\_main itself works (its rules, code or tests), also read: [design\_to\_main\_\_HLD](./docs/design_to_main__HLD.md) (also before you do your part of a job as manager, coder, test\_manager or test\_coder: who reads what, who may object, who decides, and what to do when a test keeps failing) · [merge\_\_HLD](./merge/docs/merge__HLD.md) · design\_to\_main\_\_contract (Drive only) · design\_to\_main\_risky\_cases\_\_list (Drive only) (the test\_manager opens it only after working out its own cases)

---

Takes a design to an implementation on main. Work without a design, such as a bug fix, follows the same steps. In order:

- Branch and write the code and its docs, then open a pull request: the git-and-github skill (.agents/skills/git-and-github/SKILL.md). For a new program, or a large new section of a contract, run uv run python -m nn.code\_to\_design.design\_code\_differences\_find compare PROGRAM once, from the top of the worktree that has the code (PROGRAM is the name of the program's folder below src/nn, or of its file without .py), as soon as the code is complete and pushed, and before the reviews. It lists where code and contract disagree. The coder gives the list to the program's manager, who decides each finding: the coder corrects the code, the manager corrects the contract, or the manager declines the finding. The contract changes only where it is wrong about what the program should do, never just because the code does something else. The manager records each decision with the same program's record\_answer command, because only a finding recorded as declined is left out of later runs. Never show the list to the test\_manager or the test\_coder. The tests don't wait for the comparison: if contract sentences changed, the manager tells the test\_manager which (or the test\_coder, if there is no test\_manager). If the change adds, changes or removes a promise in the subsystem's contract, fixes a bug that broke a promise whose breaking does harm (the first rule of [tests\_worth\_writing\_rules](../test_systems/docs/tests_worth_writing_rules.md)), or changes code that has no tests yet, have the subsystem's test\_coder (or its test\_manager, until it has a test\_coder) write the tests before you ask for review, and give that agent your branch's name. Other changes need no new tests. [tests\_worth\_writing\_rules](../test_systems/docs/tests_worth_writing_rules.md) says which tests are worth writing. The tests go into the same pull request. The subsystem's coder owns the pull request up to and including the merge; until there is a coder, the manager does. If the subsystem has no test\_coder and no test\_manager, its manager asks test\_systems\_manager, who has the tests written. [test\_systems\_\_runbook](../test_systems/docs/test_systems__runbook.md) has the steps for all this. See also [test\_systems\_\_AA](../test_systems/test_systems__AA.md).
- Get it reviewed. No pull request merges without review. Review is a subsystem of its own inside this one: [code\_review\_\_AA](./code_review/code_review__AA.md), with the steps in [code\_review\_\_runbook](./code_review/docs/code_review__runbook.md).
- Merge it: the merge skill (.agents/skills/merge/SKILL.md). It lists what must hold first: the approvals, green CI (lint and tests), and tests that pass when the pull request is combined with the latest main. It also says what to do when one of them fails.

Agents run the merge tool, pull\_request\_merge, and the review tools only through the `merge gate`, a launcher on ned-box, with the commands in the merge skill.

| **Doc** | **What it covers** |
| --- | --- |
| [git\_and\_github\_\_AA](./git_and_github/git_and_github__AA.md) | An overview of how we use Git and GitHub, and who owns what. For the rules to follow, read [git\_and\_github\_rules](./git_and_github/git_and_github_rules.md) |
| [git\_and\_github\_rules](./git_and_github/git_and_github_rules.md) | The day-to-day rules for branches, worktrees and pull requests |
