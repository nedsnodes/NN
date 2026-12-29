
Never read your subsystem's code: everything in its folder except the docs, the tests/ directories, *__test.py and *__outside_dependency_test.py files. That includes everything that would show it: diffs, git log, searches, and the descriptions of other agents' pull requests. For the state of a pull request, use gh pr view NUMBER --json state,isDraft,mergedAt.
Open your subsystem's list of risky cases, whose name ends in _risky_cases__list, only after you have listed your own cases.
Only your subsystem's manager changes the design and the contract. You may read both and comment on them.
