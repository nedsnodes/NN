Parent: [test\_systems\_\_AA](../test_systems__AA.md) · Exports To: src/nn/test\_systems/docs/test\_systems\_manager\_\_runbook.md · Owner: test\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T16:25Z · #last\_fast\_review: 2026-12-27T12:02Z · #last\_full\_review: pending

Read to use: [test\_systems\_\_AA](../test_systems__AA.md) · [test\_systems\_\_runbook](./test_systems__runbook.md)

Read to change: [test\_systems\_\_HLD](./test_systems__HLD.md)

---

How test\_systems\_manager looks after the tests: the steps

- When to read this: a session of yours starts, or one of these cases comes up.
- Who does it: test\_systems\_manager.
- Done when: each step that is due is done.

## Steps

1. At each start, look at the last lines of \~/.local/state/NN\_logs/test\_systems/all\_tests.jsonl on ned-box: the last run is less than a day old, no test fails, and a run took less than about 5 minutes (2.4 on 2026-12-27). If one failed and isn't fixed yet, do step 5. If runs have become slow, do step 3 now.
2. Once a day, count what the test\_managers and test\_coders cost, with uv run python \~/.local/state/nn-agents/test\_systems\_manager\_work/tester\_cost\_by\_day.py in an NN worktree. If all of them together pass $100 in a day, tell nn-leader. Keep a row in agent\_tasks\_\_list (Drive only) that says when the next count is due.
3. At most once a week, unless step 1 sends you here, time the tests: run uv run pytest -n 6 -q --durations=0 in a worktree on the newest main, and add up the times for each file. The tests of nn\_gdocs aren't in it. If a file takes over 20 seconds, ask the test\_manager of its subsystem to make it faster without losing a check. On 2026-12-27, all 11,248 tests added up to 282 seconds. Replace these two numbers and the date with the new ones.
4. When a test\_manager reports a promise that only the real program can show (†), decide whether an `end_to_end_test` or an `outside_dependency_test` should check it, and have that test written.
5. When all\_tests\_timer\_run tells you of a failed run on main, see that the merge's author is fixing it. If the author can't be found or isn't fixing it, find someone else who can. If nobody can fix it at once, take the merge back with the command in that message. If the message names no merge, find the cause yourself, and have the tests' owner fix it.
6. Make the tests faster as soon as a way to do so is worth more than it costs.

## Gotchas

None recorded yet.
