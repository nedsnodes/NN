Owner: test_systems_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

Read to use: [test\_systems\_\_runbook](./docs/test_systems__runbook.md)

Read to change: [test\_systems\_\_HLD](./docs/test_systems__HLD.md) · [fast\_test\_runs\_\_HLD](./docs/fast_test_runs__HLD.md) · [end\_to\_end\_test\_\_HLD](./docs/end_to_end_test__HLD.md)

---

NN's tests: what runs by itself, what you run, and what a test may do

NN tests its code, a few prompts and skills, and the outside programs and logins it relies on: claude, codex, agy, GitHub, Google Docs and tmux. When a scheduled test or main fails, a message goes to the agent who must act. To compare methods or models, see [benchmark\_systems\_\_AA](../benchmark_systems/benchmark_systems__AA.md).

## What Runs by Itself

- Unit tests: before a merge, those that the change can affect, on GitHub and in the merge gate. All of them run on the newest main every few hours, on ned-box. When a test fails there, the author of the merge that broke it gets a message.
- The `end_to_end_test` of starting, parking and waking agents, with a real agent: after a merge that changes those tools or the test's own code, and weekly.
- The outside\_dependency\_tests of those programs and logins: once a week, within about an hour after an update of claude, codex, agy or gh, and each day while a run doesn't pass.
- The plain tester, on trial: before a merge, codex tries out some of the pull requests that change code. If it finds something, the author gets a message that says what to do.

## What You Do

- You changed code: in your worktree's top directory, run uv run python -m nn.test\_systems.affected\_tests\_run -- --tb=no -rN --disable-warnings. It shows no test code, because whoever writes the code may not see its tests. It leaves out the tests that have passed in your worktree and depend on nothing that has changed since. To run them all the same, for example to look for a test that fails only sometimes, put --passed\_too before the --.
- You need tests written or changed: [test\_systems\_\_runbook](./docs/test_systems__runbook.md). Which tests are worth writing, and which a reviewer may ask for: [tests\_worth\_writing\_rules](./docs/tests_worth_writing_rules.md). Other agents than the code's writer write them. If the subsystem has no test agents, ask test\_systems\_manager. Unit tests go in the tests/ folder of their subsystem, and in src/nn/common/tests/ if they span several top-level ones.
- A test fails on your pull request: fix the cause before you merge. If your change didn't cause it, tell the test\_manager of the subsystem that the test belongs to, who has it fixed, or test\_systems\_manager if that subsystem has none. Once they know, you may run it again.
- A message says that main fails since your merge: do what it says, before other work.
- You changed code in src/nn/agent\_systems/named\_agents/ that starts, parks or wakes agents: before you merge, push the branch, and in a worktree at that commit run uv run python -m nn.test\_systems.named\_agent\_lifecycle\_end\_to\_end\_test --config \~/.config/nn-agents/nn-agents\_\_test.json --sha COMMIT, on ned-box and without --project. It takes about 6 minutes. Don't merge until it passes.
- You merged the fix for an `end_to_end_test` that failed on its timer: if the fix changed code or prompts in src/nn/agent\_systems/named\_agents/, or the test's own code, the timer tests it by itself. Otherwise run the command in the alert, which tests the newest main.
- You doubt that an outside program or login still works: on ned-box, run uv run --project \~/NN python -m nn.test\_systems.outside\_dependency\_tests.outside\_dependency\_tests\_run --no\_record. A check shown as not\_due was skipped. If one fails, tell maintenance\_manager.
- You changed a prompt that has a NAME\_\_agent\_eval.json beside it, or the code, setup file or model that it runs with: before you merge, run uv run python -m nn.test\_systems.agent\_eval\_run CASES\_FILE. To have a prompt tested that has no such file: [agent\_eval\_writing\_\_runbook](./docs/agent_eval_writing__runbook.md).
- You changed one of the rules in the merge or cold-read skill that are listed in [prose\_review\_\_AA](../pinfo/prose_review/prose_review__AA.md): before you merge, run uv run python -m experiments.skill\_evals.skill\_evals\_run --pr NUMBER in a worktree on ned-box. Where its output says "check by hand", read record.txt in the folder that it names.
- You want to test a `user` interface: user\_interface\_testing\_\_best\_practices (Drive only) says what finds which fault. Slow tests hold you up, or you want something tested that has no test: tell test\_systems\_manager. ([test\_systems\_manager\_\_runbook](./docs/test_systems_manager__runbook.md) says how it looks after the tests.)

step\_malfunctioned is neither a pass nor a fault in NN's code. Usually something outside NN was unavailable: read the reasons, run the test again later, and tell test\_systems\_manager if that doesn't help. If an `agent_eval`'s judge calls the rule unclear, the case needs correcting: propose it to the owner of the cases, whom [agent\_eval\_writing\_\_runbook](./docs/agent_eval_writing__runbook.md) names. After a step\_malfunctioned from the `end_to_end_test`, wait with the merge. An `agent_eval` or skill case that fails or gives step\_malfunctioned doesn't block a merge: read the result, decide, and fix what your change broke.

## What a Test May Do

Run any test or trial that is worth its cost, without asking the user. For it, you may read main and any doc, use the logins that are there, and make throwaway branches, worktrees, pull requests and docs. When you are done, delete your own throwaway branches, worktrees and folders, close your throwaway pull requests, and move your throwaway docs to the Drive trash, all without asking. Only the `user` makes or changes logins, stored tokens and permissions: ask through nn-leader. A test may make one-hour GitHub tokens with github\_token\_mint. Never force-push, or change main or a doc that agents work from, for a test.

## Limits

- Nothing tests the instructions of named agents, skills other than merge and cold-read, or prompts whose model has tools or isn't Claude. If a text really misled an agent, [prose\_review\_\_AA](../pinfo/prose_review/prose_review__AA.md), "Try Out a Mended Text", shows whether the mended one does better.
- On the Mac, only one check runs, daily: whether codex obeys our hook. If you change named\_agent\_park's notification or named\_agent\_start's Mac part, have it tried there by hand before you merge.
