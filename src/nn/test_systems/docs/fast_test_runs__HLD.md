Owner: test_systems_manager

Parent: [test\_systems\_\_AA](../test_systems__AA.md)

Read to use: [test\_systems\_\_AA](../test_systems__AA.md)

Read to change: [test\_systems\_\_HLD](./test_systems__HLD.md) · test\_systems\_\_contract (Drive only) · [merge\_\_HLD](../../design_to_main/merge/docs/merge__HLD.md)

\---

How NN runs its unit tests fast, and why it does it this way: the design

All of this is built.

## 1. What Runs Where

- An agent in its own worktree: affected\_tests\_run, only the tests that its change can affect. One that has passed there is left out until something that it depends on changes. The agent has to remember this one. The others start by themselves.
- GitHub, on a pull request: affected\_tests\_run --base HEAD^. GitHub tests the pull request merged into its base as it was when the run was triggered. The base is main, or the branch that a stacked pull request or a test\_coder's draft goes into. A merge into main waits for the run to pass.
- The `merge gate`, on the newest main plus one commit with the change, or with those of a group (section 4): affected\_tests\_run --base HEAD^.
- ned-box, on the newest main: all tests, `NN`'s and those of nn\_gdocs, with all\_tests\_timer\_run. It runs them when main has new merges and at least 3 hours have passed since the last start, or 20 times as long as the last run took, if that is more. If a test fails twice, it looks by halves for the merge that broke it, and tells its author and test\_systems\_manager.

The commands before a merge stand in .github/workflows/ci.yml, and in pull\_request\_combined\_test\_commands.json for the merge gate. nn\_gdocs is a uv project of its own, so its tests run separately, and before a merge only if a file in it, or one linked into it, changed.

## 2. Rules and Their Reasons

- Before a change reaches main, test it together with the newest main. In the old project, two changes that each passed alone broke main together.
- Six test processes at most in one pytest run (-n 6), and four for nn\_gdocs. ned-box has 16 CPUs, which the agents need too. All tests took 223 seconds in 1 process, 44 in 6 and 35 in 14 (2026-12-25). The number is AFFECTED\_TESTS\_MAX\_PROCESSES in affected\_tests\_run.py, and all\_tests\_timer\_run uses it too. nn\_gdocs sets its number in its pyproject.toml. Its tests took 32.6 seconds in 1 process, 9.8 in 4 and 8.1 in 6 (2026-12-26), so 4 save nearly as much and leave more CPUs to others.
- A process that has finished takes over tests that the others haven't started (--dist=worksteal). A full run took 46 and 51 seconds with it, and 59 and 60 without (2026-12-26).
- Temporary files go into memory (/dev/shm) if at least 1 GB is free there. A full run makes about 260,000 small files, and on 2026-12-26 runs that shared the disk waited for its file system's locks: full runs took up to 429 seconds, with CPUs free. During one such spell, 216 tests were timed twice each way, by turns: 37 and 11 seconds on disk, 8 and 6 in memory. A run needed at most 50 MB. src/conftest.py makes the choice, on GitHub too.
- Tests that run at the same time share nothing that a test changes or occupies: no such file, port or tmux session. src/nn/conftest.py gives each of `NN`'s test processes an empty home folder and blocks tmux. No code checks for shared ports or other files.
- When a test ends, nothing that it started still runs. On GitHub, git was once still tidying a test's repository, and the test failed, so git's automatic maintenance is off in tests.
- A test must not fail because the machine is busy: it gives up only after many times the time needed on an idle machine. No code checks this.
- A test that fails only sometimes is a bug: its subsystem's manager has the cause fixed. all\_tests\_timer\_run reports those that it sees.

## 3. How Far to Trust affected\_tests\_run

test\_systems\_\_contract (Drive only), section 7, says which changes it counts, how it finds their tests, and when it leaves out one that has passed. It can miss a test that lists a folder's files or puts a file name together while it runs. In 60 failed GitHub runs of all tests, it left out no failure that the change had caused (2026-12-25 and 26). What it misses shows as a rule only in the run of all tests on main, after the merge. That is enough, because the time for all tests keeps growing.

Replayed on 150 merges, the affected tests held 27% of the test time in the median (2026-12-26). In 21 of 1,349 replayed commits, it ran all of `NN`'s tests, because it couldn't connect one of the changed files to any (2026-12-27).

## 4. Decisions

- The merge gate tests up to 8 waiting pull requests together. If that fails, each is tested and merged alone, on the newest main. In a simulated day with 10 times as many merges, this kept 9 of 10 under 5 minutes, and testing one at a time left half waiting for over an hour. [merge\_\_HLD](../../design_to_main/merge/docs/merge__HLD.md), section 2.5, has the design and the time limits.
- No waiting for free CPU or memory. The old project did that, and its tests mostly waited, because the agents' own work kept the machine above the limit. In `NN`, only one test command was running for 69% of the testing time, and a full run took 48 seconds alone, 47 beside one other and 70 beside two (2026-12-24 to 26). Memory never ran short.
- No low priority for tests that somebody waits for. (The scheduled run of all tests has it.) With every CPU busy, low priority for the busy programs saved another, short one at most a few seconds.
- No limit on the number of runs at once. It was tried when runs waited for the disk (section 2), and would only have hidden that.
- Agents' own test runs stay on ned-box, though GitHub's machines are free for our public code: since tests that have passed are left out, too little test time is left to be worth moving (an estimate, 2026-12-28). Look again if tests overload ned-box once more.
- Test runs keep their temporary files in memory, because that pays for many small files: writing and deleting 20,000 took 0.6 seconds there and 2.4 on ned-box's disk, while reading a 512 MB file took about the same (2026-12-28). /tmp stays on the disk, because it holds only about 0.1 GB, and so do agents' own temporary files, which they may need after a restart. /dev/shm is limited to 8 GB, so that temporary files can't use up the memory.
- An agent's worktree remembers which test files have passed, to save CPU time: 55% of that of `NN`'s tests, in a replay of 30 pull requests.
- An affected test that has passed also runs again when any file was added, deleted or renamed. Not doing so would save up to 63%, but miss a test that lists a folder, and one that uses a JSON file which names the added or deleted file.
- The passes are kept in the worktree's own Git folder. GitHub and the `merge gate` keep none, so they run every affected test, also one that an agent's run wrongly left out.

## 5. What to Do When You Change This

- For the number of processes, or how tests are shared out: run all tests 20 times with your change on ned-box (affected\_tests\_run --then-others) while no merge is testing. After the merge, watch GitHub's runs on the first 5 pull requests that run more than 6 test files. Both are needed: all 20 runs on ned-box had passed when GitHub's first run showed the fault with git. If even one test fails that the pull request itself didn't break, fix the cause and start again with the 20 runs.
- For where temporary files go: time full runs before and after, alone and with two others beside them. Keep the change only if they aren't slower.
- For how affected\_tests\_run chooses tests: replay it on failed GitHub runs and recent merges. It must still choose every test that the pull request's change had broken. GitHub's runs since 2026-12-27 can't show what it misses: they hold only the tests that it chose. The scripts and notes of the last replay are in \~/.local/state/nn-agents/test\_systems\_manager\_work/unchanged\_tests/ on ned-box.
- For the merge gate's command: run a merge with --dry-run, as the merge skill says, on the pull request that makes the change, which is tested with its own commands, and, once that is merged, on another approved one.
- Tests check that the merge gate and GitHub run the commands of section 1, and that each of `NN`'s test processes is cut off from the real home folder, tmux, GitHub and the network. The cut-off isn't a sandbox: test\_systems\_\_contract (Drive only), section 5, says what it doesn't stop.
- How we notice that runs become slow: affected\_tests\_run warns at its end if the tests took over 2 minutes, and the merge gate's message says so when its tests run out of time. Both ask the agent to tell test\_systems\_manager.
