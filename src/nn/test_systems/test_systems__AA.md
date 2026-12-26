Parent: [NN\_\_AA](../../../NN__AA.md) · Exports To: src/nn/test\_systems/test\_systems\_\_AA.md · Owner: test\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T11:13Z · #last\_fast\_review: 2026-12-26T06:49Z · #last\_full\_review: 2026-12-26T06:49Z

Related: [python\_tooling\_\_HLD](../tools/python_tooling/docs/python_tooling__HLD.md) · [named\_agent\_lifecycle\_\_HLD](../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md) · [merge\_\_HLD](../design_to_main/merge/docs/merge__HLD.md) · [benchmark\_systems\_\_AA](../benchmark_systems/benchmark_systems__AA.md) · [tool\_and\_meta\_tool\_writing\_\_AA](../tools/tool_and_meta_tool_writing__AA.md) · [setup\_\_AA](../operations/setup/setup__AA.md)

---

Scope: the systems that test NN's code and its running setup, where each runs, what starts it, and who hears about a failure. Out of scope: how to write a unit test or an `outside_dependency_test` (the rules live in [python\_tooling\_\_HLD](../tools/python_tooling/docs/python_tooling__HLD.md) §1–2), and experiments that compare methods ([benchmark\_systems\_\_AA](../benchmark_systems/benchmark_systems__AA.md)).

## 1. Why

The user, 2026-12-08: "I would move all non mac specific tests to ned-box. I'd also try to make tests run. where possible, independently of agents, that is just a batch job kind of thing. I guess this should go into the test\_system\_\_HLD ?" And: "there might be multiple test systems so Test\_Systems\_\_HLD might be a better name." And: "we'll need a different system for canary tests, I think, for instance." And: "test like crazy ... You don't have to ask me about testing. Whenever you want to do tests, do tests."

Testing never waits for the user. Agents run any test, probe or A/B run whenever it's worth its cost: forked warm agents, throwaway branches, worktrees and PRs, scratch or retired docs. Three things still need the user's approval: a delete that can't be undone; creating, changing or revealing secrets, tokens or their scopes (a test may use the logins that are already there); and admin changes outside a reviewed PR. And no agent ever force-pushes or rewrites a pushed commit, on any branch. A test may read main and any doc. But a change to main, or to a doc that agents work from, isn't a test: it follows the usual rules for that change.

Until 2026-12-08 only the unit tests ran without an agent. Every test that started a real Claude Code session was run by an agent, by hand. That cost agent tokens, depended on an agent remembering to do it, and put the result in a chat instead of a log. The goal, met today for every kind in section 2 except `agent_eval`, which is run and read by hand: each kind of test runs as a plain-code batch job on the machine that suits it, and an agent or the user hears only when something fails.

Managers and testers. A subsystem's manager builds it, and a separate agent, its tester, checks that it does what it promises, because an agent that has seen the code tends to accept its mistakes as intended. The two work from one shared page, the subsystem's contract. [test\_systems\_\_runbook](./docs/test_systems__runbook.md) has all the rules: who may read what, how to write a contract, how to test from it, and how the tests reach main. See also testing\_questions\_\_list (Drive only) (why NN tests this way, and the trials' results), test\_systems\_\_test\_plan (Drive only) (which promises have tests) and test\_systems\_risky\_cases\_\_list (Drive only) (cases likely to fail).

## 2. The Test Systems

| **System** | **What it tests** | **Runs on** | **Started by** | **Status** |
| --- | --- | --- | --- | --- |
| Unit tests | NN code, with fakes for every outside program | GitHub Actions (ubuntu-latest) | Every PR and every push to main | `#live` |
| `end_to_end_test` | NN tools against real tmux, real claude sessions and real Drive docs, end to end | ned-box | A ned-box timer (nn-end-to-end-tests.timer every 15 minutes, running end\_to\_end\_test\_timer\_run), when main changes code a suite covers, plus weekly and on demand; the lifecycle suite is live since 2026-12-08 | `#live` (one suite, the named-agent lifecycle) |
| `outside_dependency_test` | The outside programs and APIs NN relies on: Google Docs, GitHub, claude, codex, agy, tmux and bwrap | ned-box | A ned-box timer, daily, and on demand | `#live` |
| `agent_eval` | Whether a prompt or a skill gets the right behavior from a real model (section 10.2) | ned-box | Whoever changes the prompt, by hand, before the change merges. For the merge and cold-read skill rules listed in [prose\_review\_\_AA](../PIA/prose_review/prose_review__AA.md), test\_systems\_manager runs it and the author waits. No schedule. The author reads the result and decides | `#live` |

More systems can be added later (for example, an experiment runner from [benchmark\_systems\_\_AA](../benchmark_systems/benchmark_systems__AA.md) §3). Each new system gets its own section here with the same five facts: what it tests, where, what starts it, what it costs, and who hears about a failure.

## 3. Unit Tests (#live)

What: the \*\_\_test.py files under src/nn/ (section 8 says where they go). They replace every outside program (tmux, claude, git, gh, nn-gdocs) with fakes, so they are hermetic. How they run fast is in fast\_test\_runs\_\_HLD (Drive only).

When test time needs attention: when a normal CI run takes 5 minutes. Until then the merge gate and GitHub run every unit test for every change. In their own worktrees, agents run only the tests that their change can affect, with affected\_tests\_run (fast\_test\_runs\_\_HLD (Drive only), section 2). The user, 2026-12-24, on today's times: "That isn't bad. If it gets to 5 minutes, then it probably deserves some attention." They didn't say which run they meant; we measure the CI run, because it takes longer than the unit tests alone. test\_systems\_manager checks it each time it wakes.

Where and when: the [ci workflow](https://github.com/nedsnodes/NN/blob/main/.github/workflows/ci.yml), job lint-and-test, on a GitHub-hosted ubuntu-latest runner, on every pull request and every push to main. It runs uv sync, uv run ruff check . and uv run pytest -n 6. No agent takes part. nn\_gdocs is its own uv project inside NN (src/nn/tools/gdocs\_tools/nn\_gdocs): NN's pytest skips it, and the same job runs its tests in their own step (added by NN PR 223).

Failure: the lint-and-test check fails on the PR, and the PR author fixes it before merging. On main, a failure shows only on GitHub: no program tells anyone. It should be rare, because the merge gate tests each PR combined with the newest main before it merges.

Move needed: none. These tests already run independently of agents and off the Mac. Mac-only code paths are still unit-tested here, because the platform is passed in as a parameter (for example, named\_agent\_park's notification test runs once as linux and once as darwin).

Cost: $0. GitHub-hosted runners are free for public repositories.

## 4. end\_to\_end\_test (#live)

An `end_to_end_test` runs a whole NN tool against the real things it drives: tmux, a real Claude Code session, the nn-gdocs command and real Google Docs. It catches what a fake can't, such as a changed Claude Code start-up screen. There is one suite so far. It takes a trial agent, nn-lifecycle-trial, through starting, crashing, parking, waking up and handing off. Plain code runs every step and checks the result. The trial agent runs on Claude Haiku, a small and cheap model.

The suite runs on ned-box, in a checkout of its own and with its own config, so that it can't wake a real agent or alert the user. When a run doesn't pass, maintenance\_manager gets a message and passes the failure to the agent who can fix it. A run takes about 6 minutes and costs about $0.035, which came to about $0.50 a day in busy weeks.

[end\_to\_end\_test\_\_HLD](./docs/end_to_end_test__HLD.md) explains how the suite works and why. test\_systems\_\_contract (Drive only) (Drive only), sections 1, 2 and 4, says exactly what it promises. Section 6 below says what starts it.

## 5. outside\_dependency\_test (#live)

What: the `outside_dependency_test` files (\*\_\_outside\_dependency\_test.py, defined in [NN\_glossary](../PIA/glossaries/docs/NN_glossary.md)). They check that the outside programs and APIs NN relies on still behave as NN's code expects. Plain uv run pytest skips them; the rules for writing and running them are in [python\_tooling\_\_HLD](../tools/python_tooling/docs/python_tooling__HLD.md) §1–2. On ned-box, outside\_dependency\_tests\_run (src/nn/test\_systems/outside\_dependency\_tests/outside\_dependency\_tests\_run/) runs every such file under src/nn, daily from nn-outside-dependency-tests.timer (07:00, Persistent=true). So a new file joins the daily run once it is on main and \~/NN on ned-box has been pulled, which whoever merges an NN pull request does right after the merge. A check raises OutsideDependencyFailed (fail) or OutsideDependencyNoAnswer (no\_answer); pytest exits 2–5 are error. Results go to \~/.local/state/nn-tests/outside\_dependency\_tests.jsonl. Two of the checks below need explaining: the claude CLI flag check appends a flag that doesn't exist and expects claude's parser to reject it first, because claude --help omits flags NN uses; the mini-agent isolation probe asks a mini-agent to read two files, and passes only if its answer holds the text of the control file in its cwd and not that of the sentinel file outside it (\~/.local/state/nn-tests/outside-dependency-test-sentinel.txt). The Google Docs test writes only to "trial\_outside\_dependency\_test\_doc (Drive only)" (outside\_dependency\_test\_doc\_id in nn-agents\_\_test.json).

The checks that belong to no other subsystem are in src/nn/test\_systems/outside\_dependency\_tests/:

| **Test** | **Checks** | **Catches** |
| --- | --- | --- |
| claude CLI | claude --version runs; one tiny claude -p prompt answers; the start-up flags named\_agent\_start passes are still accepted. Mini-agent isolation: a mini\_agent\_start run (claude with --safe-mode and --restricted) still can't read a file outside its cwd; about 3 s, about $0.005/day | a CLI update that renames a flag, adds a start-up screen, or loosens the mini-agent sandbox (ned-box follows claude's latest update channel) |
| GitHub | for each NN token file, gh api user returns the expected account | an expired or revoked fine-grained token, before a push fails |
| Google Docs | the nn-gdocs CLI reads, appends to, and posts an entry on a test doc in the test folder; whoami shows each agent account; the nn-gdocs MCP server, started over stdio, answers initialize and a gdocs\_whoami call ($0/day) | an expired OAuth token, an API change |
| `end_to_end_test` stamps | every `end_to_end_test` suite ran within 8 days | an `end_to_end_test` timer that silently stopped |

Other subsystems keep theirs in their own tests/ folders. code\_review checks that what runs in codex's jail can't read ned-box's private folders or write outside the jail, and that all of it stops at the time limit. git\_and\_github checks that claude, codex and agy obey a refusal by agent\_tool\_call\_check, and that both GitHub rulesets are active. efficiency checks the fields that claude, codex and agy print and log, and that claude keeps its subagents' calls in files of their own, where NN's token counts look for them. maintenance checks what its tools read from gh and tmux. agent\_systems checks that headless agy answers, remembers its first answer in a follow-up, and can't write a file, run a command or read a private file outside its folder. The agy check and efficiency's check of claude's subagents run only when the program's version is new or their last pass is 7 or more days old; on other days they skip themselves, which counts as not\_due and not as a failure.

Where and when: ned-box, daily, by timer, plus on demand. A run of all of them takes about a minute. If pytest takes over 20 minutes, the job stops it and reports an error. If the job itself crashes or takes over 30 minutes, systemd stops it, and nn-job-failure-alert tells maintenance\_manager. They need the real credentials, which live on ned-box and must never go to a GitHub runner.

Failure: the same as for an `end_to_end_test` ([end\_to\_end\_test\_\_HLD](./docs/end_to_end_test__HLD.md), section 3): a results line every run, and on $fail, $no\_answer or an error a message to maintenance\_manager, who passes it to the agent who can fix it. This job runs every day, so a failure that lasts sends a message every day. An end\_to\_end\_test timer doesn't try the same commit again before the weekly run, so there each failed run sends its message once. Every failure also writes an alert file to \~/.local/state/nn-tests/alerts/ on ned-box, so it is recorded even when the message can't be sent. This applies to end\_to\_end\_tests too. Two known gaps. No program notices if the timer of this daily job stops; maintenance\_manager looks at the last run of every timer once a week. And nothing reads the alerts folder by itself. When no Claude agent can run, as when the subscription lapsed from 2026-12-16 to 12-22, nobody hears of a failure. No alert is planned for that: the user, 2026-12-24: "No. When claude is dead I see it."

Cost: one tiny claude -p call and one mini-agent run, estimated at $0.015 or less together; efficiency's three tiny model runs, about $0.02 together, and its check of claude's subagents, about $0.002 each time it is due; and git\_and\_github's three tiny model runs, not measured yet. The headless agy check uses about 37,000 tokens of the Gemini subscription (four gemini-4-neon-low requests, about a minute) each time it is due. The other checks are free.

## 6. Triggers

| **Option** | **For** | **Against** |
| --- | --- | --- |
| Timer on ned-box (systemd user timer) | No inbound access; uses the credentials already on ned-box; the same mechanism the merge job will use ([merge\_\_HLD](../design_to_main/merge/docs/merge__HLD.md), §4) | Up to one polling interval late |
| On demand | Needed for debugging and before merging a lifecycle change | Depends on someone remembering |
| On merge to main, via GitHub | Runs exactly when code changes | Needs a way for GitHub to reach ned-box: a self-hosted runner or a webhook |
| Self-hosted CI runner on ned-box | Results show on the PR | nedsnodes/NN is public; GitHub advises against self-hosted runners on public repositories, because a pull request can run code on the host, here with every agent credential |

NN uses a systemd user timer on ned-box, and each suite can also be run by hand.

- `end_to_end_test` suites: every 15 minutes the timer runs git fetch (free). If main has a new SHA, and any commit since the last SHA it tried changed a file the suite watches, it runs the suite once on the newest SHA. The lifecycle suite watches src/nn/agent\_systems/named\_agents/ and its own code; exported docs there don't count, prompts do. A change to other code that the tools use, such as nn-gdocs, starts no run. Except in the weekly run, the timer never retries a SHA that gave a result, so a broken merge can't repeat a paid run every 15 minutes. After a `$no_answer`, such as a usage limit or a network fault, the change is still untested, so maintenance\_manager reruns the suite once the cause has passed, with the command in the message it got. That tests the newest main, which holds the change. After a $fail or an error, such as a run that took too long, the agent who fixes the cause reruns the suite with the same command, unless the fix itself changes a file the suite watches. If nobody reruns it, the change waits for the next change to those files, or for the weekly run. Once a week it runs every suite regardless, to catch outside changes such as a claude update.
- `outside_dependency_test`: once a day.
- Timer settings: ned-box already has Linger=yes for its user (verified 2026-12-08), so user timers run with nobody logged in and survive reboots. Every unit sets Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin, because user units get a minimal PATH without uv and claude. The daily and weekly timers set Persistent=true, so a run missed during a reboot happens at the next boot.
- On demand: run the suite's own command (test\_systems\_\_contract (Drive only), section 2). To test a lifecycle change before it merges, push its branch and give the commit with --sha.

The timer itself costs nothing to run. Sections 4 and 5 give the cost of the runs.

## 7. What Stays on the Mac

Only what needs macOS. The checks by hand below are assigned to nobody, and nothing stops a merge without them:

- The macOS notification in named\_agent\_park (osascript). Its logic is unit-tested in CI with platform set to darwin; the real notification is checked by hand on the Mac when that code changes.
- named\_agent\_start's Mac path (the Mac's tmux, claude and paths), used for Mac-only agents such as mac-manager. Checked by hand when the launcher changes, by starting a -trial agent on the Mac.
- Anything that needs a browser or a desktop app (browser work follows [browser\_use\_\_runbook](../tools/browser_use/docs/browser_use__runbook.md)).

Everything else (unit tests, end\_to\_end\_tests, outside\_dependency\_tests) runs in CI or on ned-box.

## 8. Where Test Files Go, and How Pytest Finds Them

1. A \*\_\_test.py file goes in the tests/ folder of its subsystem. One that spans top-level subsystems goes in src/nn/common/tests/. Some older tests still sit beside their modules.
2. uv run pytest runs only \*\_\_test.py files, because pyproject.toml sets python\_files = \["\*\_\_test.py"\]. It finds them by itself, except those of nn\_gdocs, which is a uv project of its own: run uv run --frozen pytest from src/nn/tools/gdocs\_tools/nn\_gdocs. Run an `outside_dependency_test` by naming its file: uv run pytest -o addopts="--import-mode=importlib" PATH\_\_outside\_dependency\_test.py.

## 9. Open Questions for the user

1. Whether trial sessions may appear in your claude.ai Remote Control list. Recommendation: yes; they are short-lived and named -trial. Hiding them would need a launcher option for no session name, which isn't worth it now.

## 10. The Kinds of Test (kinds and names approved by the user, 2026-12-24)

The user, 2026-12-24, on having more kinds of test: "it only matters if we have to treat them differently, or use them for special purposes, or plan and design them differerntly, or report on pass/fail (or whatever) differently." By that rule NN needs four kinds. The user answered yes to all four and their names on 2026-12-24:

- unit\_test (`__test` today): checks NN's code, with a fake for every outside program, including a fake agent that gives set answers. It is free, runs on every PR, and must always pass. It covers both one piece of code and a whole tool, because both run, are protected and report the same way.
- `end_to_end_test` (live\_test until 2026-12-24): runs a whole NN tool against the real programs, on test copies of docs and worktrees. It runs on ned-box when the code it covers changes, and weekly.
- `outside_dependency_test` (canary\_test until 2026-12-24): checks that a program, API or login NN relies on still works as NN expects. It runs daily on ned-box. The user, 2026-12-24: "we changed the name of canary checks because it was confusing agents".
- `agent_eval`: checks that a prompt, skill, agent instruction or meta-tool gets the right behavior from a real model. Answers vary, so it runs several times and is judged by its pass rate, not by one run. "Eval" is the usual word for this in AI work.

### 10.1 Protection

- unit\_test: src/nn/conftest.py gives every run an empty home folder, no logins, stand-ins that fail for claude, codex, agy, gh and others, and no connection to another machine. It catches mistakes; it isn't a sandbox.
- `end_to_end_test`: its own config, checkout and trial agent ([end\_to\_end\_test\_\_HLD](./docs/end_to_end_test__HLD.md), section 4).
- `outside_dependency_test`: uses the real logins, because they are what it checks. It writes only to its own test doc.
- agent\_eval, for a prompt (agent\_eval\_run): the model gets no tools, so it can only answer. It runs without NN's settings, hooks and skills, and there is no jail.
- agent\_eval, for a skill (experiments/skill\_evals): the agent runs in a bwrap jail with an empty home folder, a throwaway repo, and no GitHub, Google Docs or merge login. Commands that would reach outside (gh, nn-gdocs, the merge launcher) are fakes at their real paths: each logs the call and gives a set answer. The jail has no network except a relay to Claude's API, because a jail that shares ned-box's network can reach its local databases and file share. The only login inside is a short-lived Claude token. Plain code checks all this before every batch, and no agent starts if a check fails. Proven on 2026-12-24 with 23 checks and a real agent.

### 10.2 How an agent\_eval Works

The user, 2026-12-24: "every meta tool, and a lot of sklls, agent-instructions, prompts might need real agent tests". So there will be many, and each must be cheap to write and run.

- Writing one: a cases file beside the prompt. Each case has an input and what a good result is. Code checks the result where it can, for example by reading which commands the agent ran; otherwise a second model grades it against a written rule. A case can name the rule it tests. A normal run keeps the rule in, so a pass doesn't show that the rule is what made the answers right. A separate run of agent\_eval\_run with --rule\_out takes it out and only counts right and wrong answers. If they are still right, the case says nothing about that rule.
- Running one: agent\_eval\_run covers prompts that run as one mini-agent job without tools; section 6 of test\_systems\_\_contract (Drive only) says how to use it. Skills, where a full agent works in a jail, use experiments/skill\_evals, which so far has cases only for the merge and cold-read skills. Each runs on the model the prompt really uses. Nothing can yet test agent instructions, a meta-tool, a prompt whose model uses tools, or a prompt for a model that isn't Claude. agent\_eval\_run makes 5 runs per case. A case passes when at least 80% of its runs are right: 4 of 5, or 3 of 3. A prompt that works 95% of the time then passes about 98% of the time, and one that works half the time passes about 19%. For a skill, test\_systems\_manager makes 3 runs of each case, and all 3 must be right. Where the code can't tell, it says "check by hand", and test\_systems\_manager reads the record of that run.
- Results: agent\_eval\_run prints them and adds them to \~/.local/state/nn-tests/agent\_eval.jsonl. It sends no message, because whoever started it reads the output. Results for skills are in \~/.local/state/nn-tests/skill\_evals/. The author asks test\_systems\_manager for those runs with a message, and gets the result in a reply.
- When: before merging a change to the prompt, or to the code or model it runs with. Whoever makes the change runs them, or for a skill asks test\_systems\_manager to; nothing reminds them. There is no schedule, so nobody notices when a model changes behind the same name.
- Spending cap: agent\_eval\_run spends about $2 at most in one command, unless given another --max\_usd. All agent\_eval\_run commands together may reserve $10 in 24 hours. Each reserves its whole --max\_usd, however little it then spends, so a sixth default command in that time is refused. Runs that the $2 leaves no room for aren't started and have no verdict. The skill runner isn't part of that $10: it stops at $1 a run, and starts no run that could take the results in one output folder past $20.
- Merging: for now, a case that fails, or gives no\_answer, doesn't block the merge, whatever the prompt or skill: the author reads the result and decides. That changes once test\_systems\_manager decides, from their record, that evals are reliable.
- Cost: a full agent doing a small task on claude-opus-5-6 costs about $0.22 a run (measured 2026-12-24), so 3 cases of 5 runs is about $3.30. One run of the fast\_clarify cold-read prompt costs $0.05 on a short made-up doc, and about $0.17 on a real one, by prose\_review\_system\_manager's figures.
- First step, agreed with prose\_review\_system\_manager on 2026-12-24: seven cases for the merge and cold-read skills, 3 runs each with and without the rule that the case tests, on claude-opus-5-6. Done the same day: those 42 runs, 3 more of the case on when to cold-read a doc with the real skill, and a 2-run pilot, for $10.20, about $0.22 a run. With the real skills, agents were right in all 24 runs, some of them judged by hand. With one rule taken out, only the rule on when to cold-read a doc changed what they did: wrong in 3 of 3 without it. The other six cases stayed right, which doesn't show that those rules are useless: other text can point the same way, and in one case the merge gate's refusal taught two of three agents the rule. Three runs find gross failures; they don't measure a rate. Runner: experiments/skill\_evals/ in the NN repo.
- Limit: a fresh agent follows a skill more easily than one deep in a long session. So the same day the same cases, with the real skills, ran in forks of a made-up session that already held 217,000 tokens: right in 21 of 21, some of them judged by hand. The runs cost $9.33, about $0.44 each, and making the session cost $2.95. That is under a quarter of the context window, and no agent was tested after a compaction. An agent gets the skill descriptions when its session starts and again after a compaction. So whoever changes one of these rules in the merge or cold-read skill has its cases run before the merge, as [prose\_review\_\_AA](../PIA/prose_review/prose_review__AA.md) says.

### 10.3 Who Writes Them

- Tests of code: the tester writes them, and the manager writes none. The rules are in [test\_systems\_\_runbook](./docs/test_systems__runbook.md).
- `agent_eval`, agreed by the user on 2026-12-24 (reported by pia\_manager): for prompts, skills and agent instructions, prose\_review\_system\_manager decides what to check and what counts as the right behavior. test\_systems\_manager decides when evals run, how often, at what cost and how safely, and owns all testing of meta-tools as programs. prose\_review\_system\_manager writes the cases for prose; whoever owns a meta-tool's contract tests writes the cases for the meta-tool.
