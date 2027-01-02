Owner: test_systems_manager

Parent: [test\_systems\_\_AA](../test_systems__AA.md)

Read to use: [test\_systems\_\_AA](../test_systems__AA.md)

Read to change: [test\_systems\_\_HLD](./test_systems__HLD.md) · test\_systems\_\_contract (Drive only) · [merge\_\_HLD](../../design_to_main/merge/docs/merge__HLD.md)

\---

How NN runs its unit tests fast, and why it does it this way: the design

All of this is built.

## 1. What Runs Where

- An agent in its own worktree: affected\_tests\_run, only the tests that its change can affect. One that has passed there is left out until something that it depends on changes. The agent has to remember this one. The others start by themselves.
- GitHub, on a pull request: affected\_tests\_run --base HEAD^. GitHub tests the pull request merged into its base as it was when the run was triggered. Re-running a check tests that old base again; a new commit, or closing and reopening the pull request, takes the newest one. The base is main, or the branch that a stacked pull request or a test\_coder's draft goes into. A merge into main waits for the run to pass. With the label short\_way (the merge skill says which pull requests may have it), a second check, all-tests, must pass too. It runs all tests, the affected ones first: affected\_tests\_run --base HEAD^ --then-others. Its first run took 3 minutes 18 seconds (2027-01-01).
- The `merge gate`, on the newest main plus one commit with the change, or with those of a group (section 4): affected\_tests\_run --base HEAD^.
- ned-box, on the newest main: all tests, `NN`'s and those of nn\_gdocs, with all\_tests\_timer\_run. It runs them when main has new merges and at least 3 hours have passed since the last start, or 20 times as long as the last run took, if that is more. If a test fails twice, it looks by halves for the merge that broke it, and tells its author and test\_systems\_manager. Once a day, when no such run is due, it tests the files with random input (random\_input\_\*\_\_test.py) for an hour (test\_systems\_\_contract (Drive only), section 9).

The commands before a merge stand in .github/workflows/ci.yml, in .github/workflows/all\_tests.yml (only the check all-tests), and in project\_settings.json at the top of the repo for the `merge gate`. nn\_gdocs is a uv project of its own, so its tests run separately, and before a merge only if a file in it, or one that a symlink in it leads to, changed, or in the check all-tests.

## 2. Rules and Their Reasons

- Before a change reaches main, test it together with the newest main. In the old project, two changes that each passed alone broke main together.
- Six test processes at most in one pytest run (-n 6), and four for nn\_gdocs. ned-box has 16 CPUs, which the agents need too. All tests took 223 seconds in 1 process, 44 in 6 and 35 in 14 (2026-12-25). The number is AFFECTED\_TESTS\_MAX\_PROCESSES in affected\_tests\_run.py, and all\_tests\_timer\_run uses it too. nn\_gdocs sets its number in its pyproject.toml. Its tests took 32.6 seconds in 1 process, 9.8 in 4 and 8.1 in 6 (2026-12-26), so 4 save nearly as much and leave more CPUs to others.
- A process that has finished takes over tests that the others haven't started (--dist=worksteal). A full run took 46 and 51 seconds with it, and 59 and 60 without (2026-12-26).
- Temporary files go into memory (/dev/shm) if at least 1 GB is free there. A full run makes about 260,000 small files, and on 2026-12-26 runs that shared the disk waited for its file system's locks: full runs took up to 429 seconds, with CPUs free. During one such spell, 216 tests were timed twice each way, by turns: 37 and 11 seconds on disk, 8 and 6 in memory. A run needed at most 50 MB. src/conftest.py makes the choice, on GitHub too.
- Tests that run at the same time share nothing that a test changes or occupies: no such file, port or tmux session. src/nn/conftest.py gives each of `NN`'s test processes an empty home folder and blocks tmux. No code checks for shared ports or other files.
- When a test ends, nothing that it started still runs. On GitHub, git was once still tidying a test's repository, and the test failed, so git's automatic maintenance is off in tests.
- A test must not fail because the machine is busy: it gives up only after many times the time needed on an idle machine. A 60-second limit failed 3 of 3 full runs (2026-12-31). No code checks this.
- A test that fails only sometimes is a bug: tell its subsystem's manager, who has the cause fixed. all\_tests\_timer\_run tells only test\_systems\_manager of such a test, who passes it on.

## 3. How Far to Trust affected\_tests\_run

test\_systems\_\_contract (Drive only), section 7, says which changes it counts, how it finds their tests, and when it leaves out one that has passed. It can miss a test that lists a folder's files or puts a file name together while it runs. In 60 failed GitHub runs of all tests, it left out no failure that the change had caused (2026-12-25 and 26). What it misses shows as a rule only in the run of all tests on main, after the merge, or before it in the check all-tests: in the JSON that it prints, results.nn\_others, and results.nn\_gdocs when nn\_gdocs\_tests is false, are of tests that weren't chosen, so a failure in them that the change caused is one that the choice missed. That is enough, because the time for all tests keeps growing.

Replayed on 150 merges, the affected tests held 27% of the test time in the median (2026-12-26). In 21 of 1,349 replayed commits, it ran all of `NN`'s tests, because it couldn't connect one of the changed files to any (2026-12-27).

## 4. Decisions

- The merge gate tests up to 8 waiting pull requests together. If that fails, each is tested and merged alone, on the newest main. In a simulated day with 10 times as many merges, this kept 9 of 10 under 5 minutes, and testing one at a time left half waiting for over an hour. [merge\_\_HLD](../../design_to_main/merge/docs/merge__HLD.md), section 2.5, has the design and the time limits.
- No waiting for free CPU or memory. The old project did that, and its tests mostly waited, because the agents' own work kept the machine above the limit. In `NN`, only one test command was running for 69% of the testing time, and a full run took 48 seconds alone, 47 beside one other and 70 beside two (2026-12-24 to 26). Memory never ran short.
- The tests of a merge go first: all programs of the `merge gate`'s test `user` run at high priority (nice -10, set by merge\_gate\_install), and affected\_tests\_run at low priority (nice 10) unless the `merge gate` starts it, and the scheduled run of all tests runs at nice 10 too. On 2026-12-31, with every CPU busy, the combined test of one pull request ran out of its 480 seconds twice, though the same tests had taken 188 before. A merge holds up others and has a time limit; an agent that waits for its own tests has neither. In a trial, programs at nice 0 got 6 to 7 times the processor time of those at nice 10. That holds only among the programs of one slice: the timers' jobs are in user.slice, agents and the `merge gate` in system.slice, and each slice gets its share of a full machine whatever the nice values. So the timers' jobs that run tests have a CPUQuota: 2 processors for all\_tests\_timer\_run, 3 for plain\_tester\_timer\_run, whose agents try out pull requests.
- At most 2 runs of affected\_tests\_run test at once on a computer, and none starts while the `merge gate` tests (test\_systems\_\_contract (Drive only), section 7). A run that the `merge gate` starts never waits. Two exceptions: a run that has waited 20 minutes starts all the same, even while the `merge gate` tests, and one that can't use the folder of the locks starts at once. Priority alone didn't help on 2026-12-31: with 13 test runs at once, about 1,400 to 2,000 programs started each second, and the `merge gate`'s programs, then still at nice 0, stood waiting for locks of the file system more often than they ran. The limit doesn't cover pytest that an agent starts directly, which [test\_systems\_\_AA](../test_systems__AA.md) asks agents not to do to get around the wait.
- Agents' own test runs stay on ned-box, though GitHub's machines are free for our public code: since tests that have passed are left out, too little test time is left to be worth moving (an estimate, 2026-12-28). Look again if they make a merge run out of time.
- Test runs keep their temporary files in memory, because that pays for many small files: writing and deleting 20,000 took 0.6 seconds there and 2.4 on ned-box's disk, while reading a 512 MB file took about the same (2026-12-28). Agents' own temporary files stay on the disk, because they may need them after a restart. So does /tmp: only about 0.1 GB was in it. /dev/shm is limited to 8 GB, so that temporary files can't use up the memory.
- An agent's worktree remembers which test files have passed, to save CPU time: 55% of that of `NN`'s tests, in a replay of 30 pull requests.
- An affected test that has passed also runs again when any file was added, deleted or renamed. Not doing so would save up to 63%, but miss a test that lists a folder, and one that uses a JSON file which names the added or deleted file.
- The passes are kept in the worktree's own Git folder. GitHub and the `merge gate` keep none, so they run every affected test, also one that an agent's run wrongly left out.

## 5. What to Do When You Change This

- For the number of processes, or how tests are shared out: run all tests 20 times with your change on ned-box (affected\_tests\_run --then-others --passed\_too) while no merge is testing. After the merge, watch GitHub's runs on the first 5 pull requests that run more than 6 test files. Both are needed: all 20 runs on ned-box had passed when GitHub's first run showed the fault with git. If even one test fails that the pull request itself didn't break, fix the cause and start again with the 20 runs.
- For where temporary files go: while no merge is testing, time full runs (uv run pytest -n 6) five times before and after, by turns, alone and with two others beside them (start those with nice -n 10 uv run pytest -n 6, because affected\_tests\_run lets only 2 run at once). Keep the change only if the median isn't higher.
- For how affected\_tests\_run chooses tests: replay it on failed GitHub runs and recent merges. It must still choose every test that the pull request's change had broken. Of GitHub's runs since 2026-12-27, only those of the check all-tests can show what it misses: the others hold only the tests that it chose. The scripts and notes of the last replay are in \~/.local/state/nn-agents/test\_systems\_manager\_work/unchanged\_tests/ on ned-box.
- For the merge gate's command: run a merge with --dry-run, as the merge skill says, on the pull request that makes the change, which is tested with its own commands, and, once that is merged, on another approved one.
- Tests check that the merge gate and GitHub run the commands of section 1, and that each of `NN`'s test processes is cut off from the real home folder, tmux, GitHub and the network. The cut-off isn't a sandbox: test\_systems\_\_contract (Drive only), section 5, says what it doesn't stop.
- How we notice that runs become slow: affected\_tests\_run warns at its end if the tests took over 2 minutes, and the merge gate's message says so when its tests run out of time. Both ask the agent to tell test\_systems\_manager.
