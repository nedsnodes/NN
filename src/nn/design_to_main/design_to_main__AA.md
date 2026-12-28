Owner: design_to_main_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

Read to change: [design\_to\_main\_\_HLD](./docs/design_to_main__HLD.md) · [merge\_\_HLD](./merge/docs/merge__HLD.md) · design\_to\_main\_\_contract (Drive only) · design\_to\_main\_risky\_cases\_\_list (Drive only) (the test\_manager opens it only after working out its own cases)

---

Takes a design to an implementation on main. Work without a design, such as a bug fix, follows the same steps. In order:

- Branch and write the code and its docs, then open a pull request: the git-and-github skill (.agents/skills/git-and-github/SKILL.md). If the change adds, changes or removes a promise in the subsystem's contract, or makes the code keep a promise it broke, have the subsystem's test\_coder (or its test\_manager, until it has a test\_coder) write the tests before you ask for review, and give that agent your branch's name. Other changes need no new tests. The tests go into the same pull request. The subsystem's coder owns the pull request up to and including the merge; until there is a coder, the manager does. If the subsystem has no test\_coder and no test\_manager, its manager asks test\_systems\_manager, who has the tests written. [test\_systems\_\_runbook](../test_systems/docs/test_systems__runbook.md) has the steps for all this. See also [test\_systems\_\_AA](../test_systems/test_systems__AA.md).
- Get it reviewed. No pull request merges without review. Review is a subsystem of its own inside this one: [code\_review\_\_AA](./code_review/code_review__AA.md), with the steps in [code\_review\_\_runbook](./code_review/docs/code_review__runbook.md).
- Merge it: the merge skill (.agents/skills/merge/SKILL.md). It lists what must hold first: the approvals, green CI (lint and tests), and tests that pass when the pull request is combined with the latest main. It also says what to do when one of them fails.

Agents run the merge tool, pull\_request\_merge, and the review tools only through the `merge gate`, a launcher on ned-box, with the commands in the merge skill.

| **Doc** | **What it covers** |
| --- | --- |
| [git\_and\_github\_\_AA](./git_and_github/git_and_github__AA.md) | An overview of how we use Git and GitHub, and who owns what. For the rules to follow, read [git\_and\_github\_rules](./git_and_github/git_and_github_rules.md) |
| [git\_and\_github\_rules](./git_and_github/git_and_github_rules.md) | The day-to-day rules for branches, worktrees and pull requests |
