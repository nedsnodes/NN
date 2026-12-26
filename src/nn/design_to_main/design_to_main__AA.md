Parent: [NN\_\_AA](../../../NN__AA.md) · Exports To: src/nn/design\_to\_main/design\_to\_main\_\_AA.md · Owner: design\_to\_main\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T20:59Z · #last\_fast\_review: 2026-12-26T11:50Z · #last\_full\_review: 2026-12-25T23:51Z

---

Takes a design to an implementation on main. Work without a design, such as a bug fix, follows the same steps. In order:

- Branch and write the code and its docs, then open a pull request: the git-and-github skill (.agents/skills/git-and-github/SKILL.md). If the change adds, changes or removes a promise in the subsystem's contract, or makes the code keep a promise it broke, have the subsystem's test\_coder (or its tester, until it has a test\_coder) write the tests before you ask for review: push the branch, or give that agent its local name. The tests go into the same pull request. The subsystem's coder owns the pull request up to and including the merge; until there is a coder, the manager does. The steps are in [test\_systems\_\_runbook](../test_systems/docs/test_systems__runbook.md). If the subsystem has no test\_coder and no tester, its manager asks test\_systems\_manager for one. See [test\_systems\_\_AA](../test_systems/test_systems__AA.md).
- Get it reviewed. No pull request merges without review. Review is a subsystem of its own inside this one: [code\_review\_\_AA](./code_review/code_review__AA.md), with the steps in [code\_review\_\_runbook](./code_review/docs/code_review__runbook.md).
- Merge it: the merge skill (.agents/skills/merge/SKILL.md). It lists what must hold first: the approvals, green CI (lint and tests), and tests that pass when the pull request is combined with the latest main. It also says what to do when one of them fails.

The merge tools are pull\_request\_merge, which checks a pull request and merges it, and the merge gate. The merge gate is a launcher on ned-box that runs the merge tool and the review tools as a Unix user of its own, so that no agent holds the GitHub App keys and tokens they use. Agents run those tools only through it, with the commands in the merge skill.

| **Doc** | **What it covers** |
| --- | --- |
| [merge\_\_HLD](./merge/docs/merge__HLD.md) | How merging works and why: the states of a pull request, the merge gate, and the GitHub accounts that approve and merge |
| design\_to\_main\_\_HLD (Drive only) (Drive only) | Who reads what, who may object, and who decides, between a design and main. A proposal until the user approves it |
| design\_to\_main\_\_contract (Drive only) | Everything the merge tools promise, for their callers and the agents that test them |
| [git\_and\_github\_\_AA](./git_and_github/git_and_github__AA.md) | An overview of how we use Git and GitHub, and who owns what. For the rules to follow, read [git\_and\_github\_rules](./git_and_github/git_and_github_rules.md) |
| design\_to\_main\_risky\_cases\_\_list (Drive only) | The cases most likely to go wrong in the merge tools. The tester reads it only after working out its own cases |
| design\_to\_main\_\_test\_plan (Drive only) (Drive only) | How the tester tests the merge tools, with all of its test cases. The tools' author doesn't read it |
| [git\_and\_github\_rules](./git_and_github/git_and_github_rules.md) | The day-to-day rules for branches, worktrees and pull requests |
