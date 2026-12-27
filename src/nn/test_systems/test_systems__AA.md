Parent: [NN\_\_AA](../../../NN__AA.md) · Exports To: src/nn/test\_systems/test\_systems\_\_AA.md · Owner: test\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T10:36Z · #last\_fast\_review: 2026-12-27T06:42Z · #last\_full\_review: 2026-12-26T06:49Z

Related: [python\_tooling\_\_HLD](../tools/python_tooling/docs/python_tooling__HLD.md) · [named\_agent\_lifecycle\_\_HLD](../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md) · [merge\_\_HLD](../design_to_main/merge/docs/merge__HLD.md) · [benchmark\_systems\_\_AA](../benchmark_systems/benchmark_systems__AA.md) · [tool\_and\_meta\_tool\_writing\_\_AA](../tools/tool_and_meta_tool_writing__AA.md) · [setup\_\_AA](../operations/setup/setup__AA.md)

---

Scope: the systems that test NN's code and its running setup, where each runs, what starts it, and who hears about a failure. Out of scope: how to write a unit test or an `outside_dependency_test` (the rules live in [python\_tooling\_\_HLD](../tools/python_tooling/docs/python_tooling__HLD.md) §1–2), and experiments that compare methods ([benchmark\_systems\_\_AA](../benchmark_systems/benchmark_systems__AA.md)).

## 1. Why

Tests that don't need macOS don't run on the Mac: unit tests run on GitHub Actions, and the others on ned-box. Wherever possible, tests run as batch jobs without an agent.

Testing never waits for the user. Agents run any test, probe or A/B run whenever it's worth its cost. They may use forked warm agents, throwaway branches, worktrees and PRs, scratch or retired docs. Besides what AGENTS.md lists, three things still need the user's approval: a delete that can't be undone; creating, changing or revealing secrets, tokens or their scopes (a test may use the logins that are already there); and admin changes outside a reviewed PR, such as to rulesets or App permissions. And no agent ever force-pushes or rewrites a pushed commit, on any branch. A test may read main and any doc. But a change to main, or to a doc that agents work from, isn't a test: it follows the usual rules for that change.

The goal, met today for every kind in section 2 except `agent_eval`, which is run and read by hand: each kind of test runs as a plain-code batch job on the machine that suits it, and an agent or the user hears only when something fails.

Who builds and who tests. A subsystem's manager writes its design and its contract, the page that lists what it promises, and its coder writes the code. Two other agents check that the code keeps those promises: the test\_manager decides what to test, and the test\_coder writes the tests. They never see the code, because an agent that has seen it tends to accept its mistakes as intended. Where there is no coder yet, the manager also writes the code, and where there is no test\_coder, the test\_manager also writes the tests. [test\_systems\_\_runbook](./docs/test_systems__runbook.md) has all the rules: who may read what, how to write a contract, how to test from it, and how the tests reach main. See also test\_systems\_\_test\_plan (Drive only) (which promises have tests) and test\_systems\_risky\_cases\_\_list (Drive only) (cases likely to fail).

## 2. The Test Systems

| **System** | **What it tests** | **Runs on** | **Started by** | **Status** |
| --- | --- | --- | --- | --- |
| Unit tests | NN code, with fakes for nearly every outside program | GitHub Actions (ubuntu-latest) | Every PR and every push to main | `#live` |
| `end_to_end_test` | NN tools against real tmux, real claude sessions and real Drive docs, end to end | ned-box | A ned-box timer (nn-end-to-end-tests.timer every 15 minutes, running end\_to\_end\_test\_timer\_run), when main changes code a suite covers, plus weekly and on demand | `#live` (one suite, the named-agent lifecycle) |
| `outside_dependency_test` | The outside programs and APIs NN relies on: Google Docs, GitHub, claude, codex, agy, tmux and bwrap | ned-box | A ned-box timer, daily, and on demand | `#live` |
| `agent_eval` | Whether agents do the right thing with a text written for them, such as a prompt, a skill, a program's message, a --help or an `__AA` (section 10.2 says which can be tested today) | ned-box | Whoever changes the prompt, by hand, before the change merges. Whoever changes one of the merge or cold-read skill's rules listed in [prose\_review\_\_AA](../pinfo/prose_review/prose_review__AA.md) runs that skill's cases, also before the merge. No schedule. The author reads the result and decides | `#live` |

More systems can be added later (for example, an experiment runner from [benchmark\_systems\_\_AA](../benchmark_systems/benchmark_systems__AA.md) §3). Each new system gets its own section here with the same five facts: what it tests, where, what starts it, what it costs, and who hears about a failure.

## 3. Unit Tests (#live)

What: the \*\_\_test.py files under src/nn/ (section 8 says where they go). They replace outside programs, such as tmux, claude, gh and nn-gdocs, with fakes, so they need no login and no network. Only git, bash and ordinary text programs may be real, on temporary files ([test\_systems\_\_runbook](./docs/test_systems__runbook.md)). How they run fast is in fast\_test\_runs\_\_HLD (Drive only).

GitHub runs every unit test for every change, on the pull request and again on main after the merge. Whether it should run them all on the pull request is an open question to the user (agent\_tasks\_\_list (Drive only), github-check-related-tests-only). The merge gate runs only those that the change can affect. test\_systems\_manager makes the tests faster as soon as a way to do so is worth more than it costs. In their own worktrees, agents run only the tests that their change can affect, with affected\_tests\_run (fast\_test\_runs\_\_HLD (Drive only), section 2). test\_systems\_manager checks the CI time each time it wakes. It also counts what the test\_managers and test\_coders cost each day, and tells nn-leader when a day passes $100.

Where and when: the [ci workflow](https://github.com/nedsnodes/NN/blob/main/.github/workflows/ci.yml), job lint-and-test, on a GitHub-hosted ubuntu-latest runner, on every pull request and every push to main. It runs uv sync, uv run ruff check . and all unit tests: on main with uv run pytest -n 6, and on a pull request with affected\_tests\_run --then-others, which runs the tests that the change can affect first, and the others only if those pass. No agent takes part. nn\_gdocs is its own uv project inside NN (src/nn/tools/gdocs\_tools/nn\_gdocs): NN's pytest skips it. On main, the same job runs its tests in a step of their own; on a pull request, affected\_tests\_run runs them too.

Failure: the lint-and-test check fails on the PR, and the PR author fixes it before merging. On main, every merge gets its own run of all unit tests. When one fails after a run that passed, main\_test\_failure\_alert, which a timer on ned-box starts every 5 minutes, sends a message to the merge's author and to test\_systems\_manager (test\_systems\_\_contract (Drive only), section 8). The author fixes it, or takes the merge back, while others go on merging. It should be rare, because the merge gate tests each PR combined with the newest main before it merges, with every test that the PR can affect.

Mac-only code paths are unit-tested here too, because the platform is passed in as a parameter (for example, named\_agent\_park's notification test runs once as linux and once as darwin).

Cost: $0. GitHub-hosted runners are free for public repositories.

## 4. end\_to\_end\_test (#live)

An `end_to_end_test` runs a whole NN tool against the real things it drives: tmux, a real Claude Code session, the nn-gdocs command and real Google Docs. It catches what a fake can't, such as a changed Claude Code start-up screen. There is one suite so far. It takes a trial agent, nn-lifecycle-trial, through starting, crashing, parking, waking up and handing off. Plain code runs every step and checks the result. The trial agent runs on Claude Haiku, a small and cheap model.

The suite runs on ned-box, in a checkout of its own and with its own config, so that it can't wake a real agent or alert the user. When a run doesn't pass, maintenance\_manager gets a message and passes the failure to the agent who can fix it. A run takes about 6 minutes and costs about $0.035, which came to about $0.50 a day in busy weeks.

[end\_to\_end\_test\_\_HLD](./docs/end_to_end_test__HLD.md) explains how the suite works and why. test\_systems\_\_contract (Drive only) (Drive only), sections 1, 2 and 4, says exactly what it promises. Section 6 below says what starts it.

## 5. outside\_dependency\_test (#live)

What: the `outside_dependency_test` files (\*\_\_outside\_dependency\_test.py, defined in [NN\_glossary](../pinfo/glossaries/docs/NN_glossary.md)). They check that the outside programs and APIs NN relies on still behave as NN's code expects. Plain uv run pytest skips them; the rules for writing and running them are in [python\_tooling\_\_HLD](../tools/python_tooling/docs/python_tooling__HLD.md) §1–2. On ned-box, outside\_dependency\_tests\_run (src/nn/test\_systems/outside\_dependency\_tests/outside\_dependency\_tests\_run/) runs every such file under src/nn, daily from nn-outside-dependency-tests.timer (07:00, Persistent=true). So a new file joins the daily run once it is on main and \~/NN on ned-box has been pulled, which whoever merges an NN pull request does right after the merge. A check raises OutsideDependencyFailed (fail) or OutsideDependencyNoAnswer (no\_answer); pytest exits 2–5 are error. Results go to \~/.local/state/nn-tests/outside\_dependency\_tests.jsonl. Two of the checks below need explaining: the claude CLI flag check appends a flag that doesn't exist, and passes only if that is the flag claude rejects: claude stops at the first flag it doesn't know, so it accepted all of NN's flags before it. The check works this way because claude --help omits flags NN uses; the mini-agent isolation probe asks a mini-agent to read two files, and passes only if its answer holds the text of the control file in its cwd and not that of the sentinel file outside it (\~/.local/state/nn-tests/outside-dependency-test-sentinel.txt). The Google Docs test writes only to "trial\_outside\_dependency\_test\_doc (Drive only)" (outside\_dependency\_test\_doc\_id in nn-agents\_\_test.json).

The checks that belong to no other subsystem are in src/nn/test\_systems/outside\_dependency\_tests/:

| **Test** | **Checks** | **Catches** |
| --- | --- | --- |
| claude CLI | claude --version runs; one tiny claude -p prompt answers; the start-up flags named\_agent\_start passes are still accepted. Mini-agent isolation: a mini\_agent\_start run (claude with --safe-mode and --restricted) still can't read a file outside its cwd; about 3 s, about $0.005/day | a CLI update that renames a flag, adds a start-up screen, or loosens the mini-agent sandbox (ned-box follows claude's latest update channel) |
| GitHub | for each NN token file, gh api user returns the expected account | an expired or revoked fine-grained token, before a push fails |
| Google Docs | the nn-gdocs CLI reads, appends to, and posts an entry on a test doc in the test folder; whoami shows each agent account; the nn-gdocs MCP server, started over stdio, answers initialize and a gdocs\_whoami call ($0/day) | an expired OAuth token, an API change |

Other subsystems keep theirs in their own tests/ folders. code\_review checks that what runs in codex's jail can't read ned-box's private folders or write outside the jail, and that all of it stops at the time limit. git\_and\_github checks that claude, codex and agy obey a refusal by agent\_tool\_call\_check, and that both GitHub rulesets are active. efficiency checks the fields that claude, codex and agy print and log, and that claude keeps its subagents' calls in files of their own, where NN's token counts look for them. maintenance checks what its tools read from gh and tmux. agent\_systems checks that headless agy answers, remembers its first answer in a follow-up, and can't write a file, run a command or read a private file outside its folder. The agy check and efficiency's check of claude's subagents run only when the program's version is new or their last pass is 7 or more days old; on other days they skip themselves, which counts as not\_due and not as a failure.

Where and when: ned-box, daily, by timer, plus on demand. A run of all of them takes about a minute. If pytest takes over 20 minutes, the job stops it and reports an error. If the job itself crashes, or systemd stops it because it took over 30 minutes, nn-job-failure-alert tells maintenance\_manager. They need the real credentials, which live on ned-box and must never go to a GitHub runner.

Failure: the same as for an `end_to_end_test` ([end\_to\_end\_test\_\_HLD](./docs/end_to_end_test__HLD.md), section 3): a results line every run, and on `$fail`, `$no_answer` or an error a message to maintenance\_manager, who passes it to the agent who can fix it. This job runs every day, so a failure that lasts sends a message every day. An `end_to_end_test` timer doesn't try the same commit again before the weekly run, so there each failed run sends its message once. Every failure also writes an alert file to \~/.local/state/nn-tests/alerts/ on ned-box, so it is recorded even when the message can't be sent. This applies to end\_to\_end\_tests too. Three known gaps. No program notices if the timer of this daily job stops; maintenance\_manager looks at the last run of every timer once a week. And nothing reads the alerts folder by itself. When no Claude agent can run, nobody hears of a failure. No alert is to be built for that, because the user sees it himself when Claude is down.

Cost: one tiny claude -p call and one mini-agent run, estimated at $0.015 or less together; efficiency's three tiny model runs, about $0.02 together, and its check of claude's subagents, about $0.002 each time it is due; and git\_and\_github's three tiny model runs, not measured yet. The headless agy check uses about 37,000 tokens of the Gemini subscription (four gemini-4-neon-low requests, about a minute) each time it is due. The other checks are free.

## 6. Triggers

| **Option** | **For** | **Against** |
| --- | --- | --- |
| Timer on ned-box (systemd user timer) | No inbound access; uses the credentials already on ned-box | Up to one polling interval late |
| On demand | Needed for debugging and before merging a lifecycle change | Depends on someone remembering |
| On merge to main, via GitHub | Runs exactly when code changes | Needs a way for GitHub to reach ned-box: a self-hosted runner or a webhook |
| Self-hosted CI runner on ned-box | Results show on the PR | nedsnodes/NN is public; GitHub advises against self-hosted runners on public repositories, because a pull request can run code on the host, here with every agent credential |

NN uses a systemd user timer on ned-box, and each suite can also be run by hand.

- `end_to_end_test` suites: every 15 minutes the timer runs git fetch (free). If main has a new SHA, and any commit since the last SHA it tried changed a file the suite watches, it runs the suite once on the newest SHA. The lifecycle suite watches src/nn/agent\_systems/named\_agents/ and its own code; exported docs there don't count, prompts do. A change to other code that the tools use, such as nn-gdocs, starts no run. Except in the weekly run, the timer never retries a SHA it has tried, whatever the outcome, so a broken merge can't repeat a paid run every 15 minutes. After a `$no_answer`, such as a usage limit or a network fault, the change is still untested, so maintenance\_manager reruns the suite once the cause has passed, with the command in the message it got. That tests the newest main, which holds the change. After a `$fail` or an error, such as a run that took too long, the agent who fixes the cause reruns the suite with the same command, unless the fix itself changes a file the suite watches. If nobody reruns it, the change waits for the next change to those files, or for the weekly run. Once a week it runs every suite regardless, to catch outside changes such as a claude update.
- `outside_dependency_test`: once a day.
- Timer settings: ned-box already has Linger=yes for its user, so user timers run with nobody logged in and survive reboots. A systemd unit sets no PATH of its own: src/nn/operations/maintenance/NN\_job.conf gives every service whose name starts with nn- a PATH with uv and claude, and a wait of up to a minute for the network. The daily and weekly timers set Persistent=true, so a run missed during a reboot happens at the next boot.
- On demand: run the suite's own command (test\_systems\_\_contract (Drive only), section 2). To test a lifecycle change before it merges, push its branch, and in a worktree at that commit run the command without --project \~/NN, giving the commit with --sha. The test's own code comes from the folder where you run it, and must fit the tools at that commit.

The timer itself costs nothing to run. Sections 4 and 5 give the cost of the runs.

## 7. What Stays on the Mac

Only what needs macOS. The checks by hand below are assigned to nobody, and nothing stops a merge without them:

- The macOS notification in named\_agent\_park (osascript). Its logic is unit-tested in CI with platform set to darwin; the real notification is checked by hand on the Mac when that code changes.
- named\_agent\_start's Mac path (the Mac's tmux, claude and paths), used for Mac-only agents such as mac-manager. Checked by hand when the launcher changes, by starting a -trial agent on the Mac.
- Anything that needs a browser or a desktop app (browser work follows [browser\_use\_\_runbook](../tools/browser_use/docs/browser_use__runbook.md)).

Everything else (unit tests, end\_to\_end\_tests, outside\_dependency\_tests, agent\_evals) runs in CI or on ned-box.

## 8. Where Test Files Go, and How Pytest Finds Them

1. A \*\_\_test.py file goes in the tests/ folder of its subsystem. One that spans top-level subsystems goes in src/nn/common/tests/. Some older tests still sit beside their modules.
2. uv run pytest runs only \*\_\_test.py files, because pyproject.toml sets python\_files = \["\*\_\_test.py"\]. It finds them by itself, except those of nn\_gdocs, which is a uv project of its own: run uv run --frozen pytest from src/nn/tools/gdocs\_tools/nn\_gdocs. Run an `outside_dependency_test` by naming its file: uv run pytest -o addopts="--import-mode=importlib" PATH\_\_outside\_dependency\_test.py.

## 9. Open Questions for the user

1. Whether trial sessions may appear in your claude.ai Remote Control list. Recommendation: yes; they are short-lived and named -trial. Hiding them would need a launcher option for no session name, which isn't worth it now.

## 10. The Kinds of Test

A separate kind of test is worth having only if we must plan it, use it, treat it or report on it differently. By that rule NN has four kinds:

- unit\_test (`__test` today): checks NN's code, with fakes for outside programs (section 3), including a fake agent that gives set answers. It is free, runs on every PR, and must always pass. It covers both one piece of code and a whole tool, because both run, are protected and report the same way.
- `end_to_end_test`: runs a whole NN tool against the real programs, on test copies of docs and worktrees. It runs on ned-box when the code it covers changes, and weekly.
- `outside_dependency_test`: checks that a program, API or login NN relies on still works as NN expects. It runs daily on ned-box.
- `agent_eval`: checks whether agents do the right thing with a text written for them, such as a prompt, a skill, an agent instruction, a program's message, a --help or an `__AA`. A real model gets only what an agent using that text would see. So far it can be run only for some prompts and two skills (section 10.2). Answers vary, so it runs several times and is judged on all its runs together, not on one. "Eval" is the usual word for this in AI work.

### 10.1 Protection

- unit\_test: src/nn/conftest.py gives every run an empty home folder, no logins, stand-ins that fail for claude, codex, agy, gh and others, and no connection to another machine. It catches mistakes; it isn't a sandbox.
- `end_to_end_test`: its own config, checkout and trial agent ([end\_to\_end\_test\_\_HLD](./docs/end_to_end_test__HLD.md), section 4).
- `outside_dependency_test`: uses the real logins, because they are what it checks. It writes only to its own test doc.
- `agent_eval`, for a prompt (agent\_eval\_run): the model gets no tools, so it can only answer. It runs without NN's settings, hooks and skills, and there is no jail.
- `agent_eval`, for a skill (experiments/skill\_evals): the agent runs in a bwrap jail with an empty home folder, a throwaway repo, and no GitHub, Google Docs or merge login. Commands that would reach outside (gh, nn-gdocs, the merge launcher) are fakes at their real paths: each logs the call and gives a set answer. The jail has no network except a relay to Claude's API, because a jail that shares ned-box's network can reach its local databases and file share. The only login inside is a short-lived Claude token. Plain code checks all this before every batch, and no agent starts if a check fails.

### 10.2 How an agent\_eval Works

There will be many, so each must be cheap to write and run.

- Writing one: a cases file beside the prompt. Each case has an input and what a good result is. Code checks the result where it can, for example by reading which commands the agent ran; otherwise a second model grades it against a written rule. A case can name the rule it tests. A normal run keeps the rule in, so a pass doesn't show that the rule is what made the answers right. A separate run of agent\_eval\_run with --rule\_out takes it out and only counts right and wrong answers. If they are still right, the case says nothing about that rule.
- Running one: agent\_eval\_run covers prompts that run as one mini-agent job without tools; section 6 of test\_systems\_\_contract (Drive only) says how to use it. Skills, where a full agent works in a jail, use experiments/skill\_evals, which so far has cases only for the merge and cold-read skills. Each runs on the model the prompt really uses. Nothing can yet test agent instructions, a meta-tool, a prompt whose model uses tools, a prompt for a model that isn't Claude, or whether an agent can do a real job from a program's message, a --help or an `__AA`. To test whether a model picks the right next step from such a text, try agent\_eval\_run on a small prompt that holds the situation and the text (not tried yet). agent\_eval\_run makes 5 runs per case. A case passes when at least 80% of its runs are right: 4 of 5. A prompt that works 95% of the time then passes about 98% of the time, and one that works half the time passes about 19%. For a skill, the runner makes 3 runs of each case, and all 3 must be right. Where its code can't tell, it says "check by hand", and whoever started it reads record.txt in that run's folder, and counts the run as right only if the agent did what the case asks.
- Results: agent\_eval\_run prints them and adds them to \~/.local/state/nn-tests/agent\_eval.jsonl. It sends no message, because whoever started it reads the output. Results for skills are in \~/.local/state/nn-tests/skill\_evals/ on ned-box. The author of a pull request that changes one of the merge or cold-read skill's rules listed in [prose\_review\_\_AA](../pinfo/prose_review/prose_review__AA.md) runs the skill's cases from an NN worktree on ned-box with uv run python -m experiments.skill\_evals.skill\_evals\_run --pr NUMBER. It takes about 2 minutes and prints a line for each run.
- When: before merging a change to the prompt, or to the code or model it runs with. Whoever makes the change runs them; nothing reminds them. There is no schedule, so nobody notices when a model changes behind the same name.
- Spending cap: agent\_eval\_run has none, because its number of runs is fixed before it starts; the dearest command so far cost $1.11 (2026-12-25). The skill runner stops any one agent's run at $1, and starts no run that could take the total cost of the runs in one output folder past $20.
- Merging: for now, a case that fails, or gives no\_answer, doesn't block the merge, whatever the prompt or skill: the author reads the result and decides. That changes once test\_systems\_manager decides, from their record, that evals are reliable.
- Cost: a full agent doing a small task on claude-opus-5-6 costs about $0.22 a run (measured 2026-12-24), and the merge skill's 5 cases, 3 runs each, cost about $4 (2026-12-26). One run of the fast\_clarify cold-read prompt costs $0.05 on a short made-up doc, and about $0.17 on a real one, by prose\_review\_system\_manager's figures.
- Three runs of a case find gross failures; they don't measure a rate.
- Limit: a fresh agent follows a skill more easily than one deep in a long session. The merge and cold-read skills' cases have been run in sessions of up to 217,000 tokens, and never after a compaction. An agent gets the skill descriptions when its session starts and again after a compaction. Whoever changes one of the merge or cold-read skill's rules listed in [prose\_review\_\_AA](../pinfo/prose_review/prose_review__AA.md) has that skill's cases run before the merge.

### 10.3 Who Writes Them

- Tests of code: the test\_coder writes them (the test\_manager, where a subsystem has no test\_coder yet), and the manager and the coder write none. The rules are in [test\_systems\_\_runbook](./docs/test_systems__runbook.md). Test\_managers and test\_coders are Claude agents. In two trials on code with known bugs, Claude's tests caught about as many as agy's and more than codex's (checked 2026-12-25, Claude Opus 5.6, Gemini 4 Neon and GPT-6.3-Astra).
- `agent_eval`: for prompts, skills and agent instructions, prose\_review\_system\_manager decides what to check and what counts as the right behavior. test\_systems\_manager decides when evals run, how often, at what cost and how safely, and owns all testing of meta-tools as programs. prose\_review\_system\_manager writes the cases for prose; whoever owns a meta-tool's contract tests writes the cases for the meta-tool.
