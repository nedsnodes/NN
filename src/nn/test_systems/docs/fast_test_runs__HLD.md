Owner: test_systems_manager

Parent: [test\_systems\_\_AA](../test_systems__AA.md)

Read to use: [test\_systems\_\_AA](../test_systems__AA.md)

Read to change: [test\_systems\_\_HLD](./test_systems__HLD.md) · test\_systems\_\_contract (Drive only) · [merge\_\_HLD](../../design_to_main/merge/docs/merge__HLD.md)

\---

How NN runs its unit tests fast, and why it does it this way: the design

For whoever changes how the unit tests run. If you only run them, [test\_systems\_\_AA](../test_systems__AA.md) is enough. All of this is built.

## 1. What Runs Where

- An agent in its own worktree: affected\_tests\_run, only the tests that its change can affect, with those of nn\_gdocs if a file there changed. It leaves out those that have passed in this worktree if nothing that they depend on has changed since. The agent has to remember this one. The others start by themselves.
- GitHub, on a pull request: affected\_tests\_run --base HEAD^. GitHub tests the pull request merged into its base as it was when the run began. The base is main, except for a stacked pull request or a test\_coder's draft. A merge into main waits for the run to pass. A coder merges a test\_coder's draft into its own branch without waiting.
- The merge gate, on the change combined with the newest main: affected\_tests\_run --base HEAD^.
- ned-box, on the newest main: all tests, `NN`'s and those of nn\_gdocs, with all\_tests\_timer\_run. It runs them when main has new merges, and at least 3 hours, or 20 times as long as the last run took, have passed. When a test fails, it tries it again, and then looks by halves for the merge that broke it and tells its author.

The commands before a merge stand in .github/workflows/ci.yml, and in pull\_request\_combined\_test\_commands.json for the merge gate. nn\_gdocs is a uv project of its own, so its tests always run as a run of their own.

## 2. Rules and Their Reasons

- Test each change together with the newest main. In the old project, two changes that each passed alone broke main together.
- Six processes at most (pytest -n 6), and four for nn\_gdocs. ned-box has 16 CPUs, which the agents need too. All tests took 223 seconds in 1 process, 44 in 6 and 35 in 14 (2026-12-25). The number is AFFECTED\_TESTS\_MAX\_PROCESSES in affected\_tests\_run.py, and all\_tests\_timer\_run uses it too. nn\_gdocs sets its number in its pyproject.toml. Its tests took 32.6 seconds in 1 process, 9.8 in 4 and 8.1 in 6 (2026-12-26), so 4 save nearly as much and leave more CPUs to others.
- A process that has finished takes over tests from the others (--dist=worksteal). A full run took 46 and 51 seconds with it, and 59 and 60 without (2026-12-26).
- Temporary files go into memory (/dev/shm) if at least 1 GB is free there. A full run makes about 260,000 small files, and on 2026-12-26 runs that shared the disk waited for its file system's locks: full runs took up to 429 seconds, with CPUs free. During one such spell, 216 tests were timed twice each way, by turns: 37 and 11 seconds on disk, 8 and 6 in memory. A run needs at most 50 MB. src/conftest.py makes the choice, on GitHub too.
- Tests that run at the same time share nothing: no file, port or tmux session. src/nn/conftest.py gives each process an empty home folder and blocks tmux. No code checks for shared ports or other files.
- A program that a test starts leaves nothing running. On the first GitHub run with 6 processes, git was still tidying a test's repository, and the test failed. So git's tidying is off in tests.
- A test never fails because the machine is busy. It waits until the thing has happened, and gives up only after many times the usual time. No code checks this.
- A test that fails only sometimes is a bug, in the test or in the code. Its subsystem's manager has the cause fixed. No code checks this.

## 3. How Far to Trust affected\_tests\_run

test\_systems\_\_contract (Drive only), section 7, lists the links by which it finds tests. It can miss a test that lists a folder's files or puts a file name together while it runs. In 60 failed GitHub runs, it left out no failure that the change had caused (2026-12-25 and 26). What it misses shows only in the run of all tests on main, after the merge. That is enough, because the time for all tests keeps growing.

Replayed on 150 merges, the affected tests held 27% of the test time in the median (2026-12-26). When it can't connect a changed file to any test, it runs all of them. It did so in 21 of 1,349 replayed commits (2026-12-27). The exception is a file that needs no test, such as a new page: if only such files changed, it may run none.

## 4. Decisions

- The merge gate tests up to 8 waiting pull requests together. If the run fails, takes over 240 seconds, or two of them conflict, each pull request in it is tested alone. One that takes over 480 seconds alone isn't merged. In a simulated day with 10 times as many merges, only this kept 9 of 10 merges under 5 minutes. [merge\_\_HLD](../../design_to_main/merge/docs/merge__HLD.md), section 2.5, has the design.
- No waiting for free CPU or memory. The old project did that, and its tests mostly waited, because the agents' own work kept the machine above the limit. In NN, one test command ran alone for 69% of the testing time, and a full run took 48 seconds alone, 47 beside one other and 70 beside two (2026-12-24 to 26). Memory never ran short.
- No low priority for tests that somebody waits for. (The scheduled run of all tests has Nice=10, as other jobs do.) On a machine with every CPU busy, it saved a short program at most a few seconds.
- No limit on the number of runs at once. It was tried, and would only have hidden the trouble with the disk.
- An agent's worktree remembers which test files have passed, to save CPU time. An agent tests its branch several times, and each time most of the affected tests depend on nothing that is new. Replayed on 30 pull requests with 222 commits, with one passed run at each commit, the memory saved 55% of the CPU time of `NN`'s tests (2026-12-28; nn\_gdocs left out).
- A test also runs again when any file was added, deleted or renamed. Without that, the memory would save up to 63%, but would miss a test that lists a folder, and one that leads to a JSON file which names the added or deleted file.
- The memory is a file in the worktree's own Git folder. So it goes when the worktree goes, and GitHub and the `merge gate`, which test in a clone, have none. They run every affected test, and catch what the memory wrongly leaves out.

## 5. What to Do When You Change This

- For the number of processes, or how tests are shared out: run all tests 20 times on ned-box while no merge is testing. Then watch GitHub's runs on the first 5 pull requests after it that run more than 6 test files. Both are needed: all 20 runs on ned-box had passed when GitHub's first run showed the fault with git. If a test fails even once, fix the cause and start again.
- For where temporary files go: time full runs before and after, alone and with two others beside them. Keep the change only if they aren't slower.
- For how affected\_tests\_run chooses tests: replay it on failed GitHub runs and recent merges. It must still choose every test that failed because of the change. The scripts and notes of the last replay are in \~/.local/state/nn-agents/test\_systems\_manager\_work/unchanged\_tests/ on ned-box.
- For the merge gate's command: run a merge with --dry-run, as the merge skill says, on the pull request that makes the change, and, once that is merged, on another approved one.
- Tests check that the merge gate and GitHub run the commands of section 1, and that every test process is cut off from the real home folder, tmux, GitHub and the network. The cut-off catches mistakes and isn't a sandbox: a full path still reaches the real file or program, and a program that a test starts can still connect to the network. The merge gate refuses a change that leaves its commands file with neither uv run pytest nor affected\_tests\_run.
- How we notice that runs become slow: affected\_tests\_run warns after 2 minutes, and the merge gate's message says so when its tests run out of time. Both ask the agent to tell test\_systems\_manager.
