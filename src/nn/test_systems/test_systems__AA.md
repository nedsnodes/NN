Owner: test_systems_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

Read to use: [test\_systems\_\_runbook](./docs/test_systems__runbook.md)

Read to change: [test\_systems\_\_HLD](./docs/test_systems__HLD.md) · [fast\_test\_runs\_\_HLD](./docs/fast_test_runs__HLD.md) · [end\_to\_end\_test\_\_HLD](./docs/end_to_end_test__HLD.md)

---

NN's tests: what runs by itself, what you run, and what a test may do

NN tests its code, a few prompts and skills, and the outside programs and logins it relies on: claude, codex, agy, GitHub, Google Docs and tmux. When a scheduled test or main fails, a message goes to the agent who must act. To compare methods or models, see [benchmark\_systems\_\_AA](../benchmark_systems/benchmark_systems__AA.md).

## What Runs by Itself

- Unit tests: before a merge, those that the change can affect, on GitHub and in the `merge gate`. For a pull request with the label short\_way (the merge skill says which may have it), GitHub also runs all unit tests, in the check all-tests, and the merge waits for it to pass. After a merge, all unit tests run on the newest main every few hours, on ned-box. When a test fails there, the author of the merge that broke it gets a message. Once a day, the tests with random input run there for an hour with new input, and test\_systems\_manager gets the message if one fails.
- Three standard exercises with real agents, once a day at 05:33 on the newest main: one suggests a change in a Google Doc and another reads it, one makes a small code change up to its pull request, and a trial agent is started, parked and woken (the `end_to_end_test` of these tools). To see whether they worked, and what they took and cost each day, run on ned-box uv run --project \~/NN python -m nn.test\_systems.standard\_exercises\_run.standard\_exercises\_table.
- The outside\_dependency\_tests of those programs and logins: once a week, within about an hour after an update of claude, codex, agy or gh, and each day while a run doesn't pass.
- Not by itself: a pull request that changes nn-gdocs's code needs a run of nn\_gdocs\_end\_to\_end\_test, which its author starts together with the reviews, and again after each new commit: uv run python -m nn.test\_systems.nn\_gdocs\_end\_to\_end\_test NUMBER, on ned-box, 1 to 4 minutes. It posts the result on the pull request, and pull\_request\_merge asks for it. If it fails, its output has the steps; if you think that the run is wrong, send test\_systems\_manager the output.
- The plain testers, on trial: before a merge, Claude, codex or both try out some of the pull requests that change code. If they find something, the author gets one message that says what to do.

## What You Do

- You changed code: in your worktree's top directory, run uv run python -m nn.test\_systems.affected\_tests\_run -- --tb=no -rN --disable-warnings. It names the tests that failed (failed\_tests in its output), but shows no test code, because whoever writes the code may not see its tests. It leaves out the tests that have passed in your worktree and depend on nothing that has changed since. To run them all the same, for example to look for a test that fails only sometimes, put --passed\_too before the --. The command may first wait up to 20 minutes for its turn, and says so on stderr: run it in the background, and don't start pytest directly to get around the wait. In a project other than `NN` that has a project\_settings.json, run uv run --project \~/NN python -m nn.test\_systems.affected\_tests\_run instead, without options: it runs all the project's test commands.
- You need tests written or changed: [test\_systems\_\_runbook](./docs/test_systems__runbook.md). Which tests are worth writing, and which a reviewer may ask for: [tests\_worth\_writing\_rules](./docs/tests_worth_writing_rules.md). Other agents than the code's writer write them. If the subsystem has no test agents, ask test\_systems\_manager. Unit tests go in the tests/ folder of their subsystem, and in src/nn/common/tests/ if they span several top-level ones.
- A test fails on your pull request: fix the cause before you merge. If your change didn't cause it, tell your subsystem's test\_manager, who passes it on ([test\_systems\_\_runbook](./docs/test_systems__runbook.md), "All Four"). If you have none, tell the test\_manager of the subsystem that the test belongs to, or test\_systems\_manager if that one has none either. Once they know, you may run it again.
- A message says that main fails since your merge: do what it says, before other work.
- You changed code in src/nn/agent\_systems/named\_agents/ that starts, parks or wakes agents: you need no run with a real agent before you merge, except on the Mac for the two parts named under Limits, because the `end_to_end_test` of these tools runs once a day and tells you through maintenance\_manager if it fails. To try your change with a real agent all the same, push the branch, and in a worktree at that commit run uv run python -m nn.test\_systems.named\_agent\_lifecycle\_end\_to\_end\_test --config \~/.config/nn-agents/nn-agents\_\_test.json --sha COMMIT, on ned-box and without --project. It takes about 6 minutes.
- You merged the fix for an `end_to_end_test` that failed in its daily run: run the command in the alert, which tests the newest main, or wait for the next run at 05:33 if nobody is held up.
- You doubt that an outside program or login still works: on ned-box, run uv run --project \~/NN python -m nn.test\_systems.outside\_dependency\_tests.outside\_dependency\_tests\_run --no\_record. A check shown as not\_due was skipped. If one fails, tell maintenance\_manager.
- You changed a prompt that has a NAME\_\_agent\_eval.json beside it, or the code, setup file or model that it runs with: before you merge, run uv run python -m nn.test\_systems.agent\_eval\_run CASES\_FILE. To have a prompt tested that has no such file: [agent\_eval\_writing\_\_runbook](./docs/agent_eval_writing__runbook.md).
- You changed one of the rules in the merge or cold-read skill that are listed in [prose\_review\_\_AA](../pinfo/prose_review/prose_review__AA.md): before you merge, run uv run python -m experiments.skill\_evals.skill\_evals\_run --pr NUMBER in a worktree on ned-box. Where its output says "check by hand", read record.txt in the folder that it names.
- You want to test a `user` interface: user\_interface\_testing\_\_best\_practices (Drive only) says what finds which fault. Slow tests hold you up, or you want something tested that has no test: tell test\_systems\_manager. ([test\_systems\_manager\_\_runbook](./docs/test_systems_manager__runbook.md) says how it looks after the tests.)

step\_malfunctioned is neither a pass nor a fault in NN's code. Usually something outside NN was unavailable: read the reasons, run the test again later, and tell test\_systems\_manager if that doesn't help. If an `agent_eval`'s judge calls the rule unclear, the case needs correcting: propose it to the owner of the cases, whom [agent\_eval\_writing\_\_runbook](./docs/agent_eval_writing__runbook.md) names. An `agent_eval` or skill case that fails or gives step\_malfunctioned doesn't block a merge: read the result, decide, and fix what your change broke.

## What a Test May Do

Run any test or trial that is worth its cost, without asking the user. For it, you may read main and any doc, use the logins that are there, and make throwaway branches, worktrees, pull requests and docs. When you are done, delete your own throwaway branches, worktrees and folders, close your throwaway pull requests, and move your throwaway docs to the Drive trash, all without asking. Only the `user` makes or changes logins, stored tokens and permissions: ask through nn-leader. A test may make one-hour GitHub tokens with github\_token\_mint. To try one process without a network, such as during an outage of Google, start it on ned-box with bwrap --dev-bind / / --unshare-net COMMAND: only this process loses the network, and it sees all files and logins as usual. An agent that you start with claude -p takes its prompt for the `user`'s own words, so if it should act as on an agent's request, say in the prompt who asks, and whether the `user` has approved it. Never force-push, or change main or a doc that agents work from, for a test.

## Limits

- Nothing tests the instructions of named agents, skills other than merge and cold-read, or prompts whose model has tools or isn't Claude. If a text really misled an agent, [prose\_review\_\_AA](../pinfo/prose_review/prose_review__AA.md), "Try Out a Mended Text", shows whether the mended one does better.
- On the Mac, only one check runs, daily: whether codex obeys our hook. If you change named\_agent\_park's notification or named\_agent\_start's Mac part, have it tried there by hand before you merge.

## Child Pages

Open only the page that your job needs.

- [test\_systems\_\_runbook](./docs/test_systems__runbook.md): how to write a subsystem's contract and test the subsystem from it
- [tests\_worth\_writing\_rules](./docs/tests_worth_writing_rules.md): which tests are worth writing
- [agent\_eval\_writing\_\_runbook](./docs/agent_eval_writing__runbook.md): how to test a prompt
- user\_interface\_testing\_\_best\_practices (Drive only): what finds which fault in a `user` interface
- [screen\_checks\_by\_program\_\_best\_practices](./docs/screen_checks_by_program__best_practices.md): which rules a program can check on any screen, and with which tools
- [test\_systems\_manager\_\_runbook](./docs/test_systems_manager__runbook.md): for test\_systems\_manager: how to look after the tests
