Owner: test_systems_manager

Parent: [test\_systems\_\_AA](../test_systems__AA.md)

Read to use: [test\_systems\_\_AA](../test_systems__AA.md) · [test\_systems\_\_runbook](./test_systems__runbook.md)

Read to change: [test\_systems\_\_HLD](./test_systems__HLD.md)

---

How test\_systems\_manager looks after the tests: the steps

- When to read this: a session of yours starts, or one of the cases in the steps comes up.
- Who does it: test\_systems\_manager.
- Done when: each step that is due is done.

## Steps

1. At each start, look at the last line of \~/.local/state/NN\_logs/test\_systems/all\_tests.jsonl on ned-box, which is the last run of all tests on main. If its output\_state is failed, do step 5. If it took over 10 minutes, do step 3 now (since 2026-12-31 it gets only 2 processors, so 3 to 5 minutes are normal). If it is over a day old although main has newer merges, or there is none, find out why with systemctl --user status nn-all-tests.timer nn-all-tests.service, and get it running again.
2. Once a day, unless the row for this in agent\_tasks\_\_list (Drive only) waits for an event, count what the test\_managers and test\_coders cost, with uv run python \~/.local/state/nn-agents/test\_systems\_manager\_work/tester\_cost\_by\_day.py in an NN worktree. Look at the last full day and at today so far. If all of them together pass $100 in a day, tell nn-leader. Keep a row in agent\_tasks\_\_list (Drive only) that says when the next count is due.
3. Once a week, and when step 1 sends you here, time the tests, only while ned-box is quiet, because at 80% busy they take nearly twice as long. In a worktree on the newest main, run in the background uv run --project \~/NN python -m nn.operations.maintenance.run\_when\_ned\_box\_is\_quiet -- uv run pytest -n 6 -q --durations=0, and add up the times for each file. It waits 5 minutes to 2 hours until ned-box is quiet. If others\_too\_busy is true in the JSON on the last line of its stderr, don't use the times: try once more, and if it is true again, wait until the next day. The tests of nn\_gdocs aren't in it, because they are a uv project of their own: time them in the same way with uv run --frozen pytest -q --durations=0 src tests in src/nn/tools/gdocs\_tools/nn\_gdocs. If a file takes over 20 seconds, ask the test\_manager of its subsystem to make it faster without losing a check of a promise that is worth a test ([tests\_worth\_writing\_rules](./tests_worth_writing_rules.md)). On 2026-12-27, all 11,248 tests, without those of nn\_gdocs, added up to 282 seconds. Replace these two numbers and their date here with the new ones. Keep a row in agent\_tasks\_\_list (Drive only) that says when the next timing is due.
4. When a test\_manager reports a promise that only the real program can show (†), decide whether an `end_to_end_test` or an `outside_dependency_test` should check it, and have that test written.
5. When all\_tests\_timer\_run tells you of a failed run on main, see that the merge's author is fixing it. If the author can't be found or isn't fixing it, find someone else who can. If nobody can fix it at once, take the merge back with the command in that message. You are done when a later run passes. If the message names no merge, find the cause yourself, and have the tests' owner fix it.
6. When step 3 or an agent shows you a way to make the tests faster, have it built if its `NN_value` ([NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md)) is clearly more than it costs to build.

## Gotchas

None recorded yet.
