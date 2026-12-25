Parent: [NN\_\_AA](../../../NN__AA.md) · Exports To: src/nn/test\_systems/test\_systems\_\_AA.md · Owner: test\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T22:35Z · #last\_fast\_review: 2026-12-25T22:34Z · #last\_full\_review: pending

Related: [python\_tooling\_\_HLD](../tools/python_tooling/docs/python_tooling__HLD.md) · [named\_agent\_lifecycle\_\_HLD](../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md) · [merge\_\_HLD](../design_to_main/merge/docs/merge__HLD.md) · [benchmark\_systems\_\_AA](../benchmark_systems/benchmark_systems__AA.md) · [tool\_and\_meta\_tool\_writing\_\_AA](../tools/tool_and_meta_tool_writing__AA.md) · [setup\_\_AA](../operations/setup/setup__AA.md)

---

Scope: the systems that test NN's code and its running setup, where each runs, what starts it, and who hears about a failure. Out of scope: how to write a unit test or an outside\_dependency\_test (the rules live in [python\_tooling\_\_HLD](../tools/python_tooling/docs/python_tooling__HLD.md) §1–2), and experiments that compare methods ([benchmark\_systems\_\_AA](../benchmark_systems/benchmark_systems__AA.md)).

## 1. Why

The user, 2026-12-08: "I would move all non mac specific tests to ned-box. I'd also try to make tests run. where possible, independently of agents, that is just a batch job kind of thing. I guess this should go into the test\_system\_\_HLD ?" And: "there might be multiple test systems so Test\_Systems\_\_HLD might be a better name." And: "we'll need a different system for canary tests, I think, for instance." And: "test like crazy ... You don't have to ask me about testing. Whenever you want to do tests, do tests."

Testing never waits for the user. Agents run any test, probe or A/B run whenever it's worth its cost: forked warm agents, throwaway branches, worktrees and PRs, scratch or retired docs. Four things still need the user's approval: a delete that can't be undone; a force-push or a history rewrite on a shared branch; secrets, tokens and their scopes; and admin changes outside a reviewed PR. And a test that touches main or a master doc is no longer a test.

Until 2026-12-08 only the unit tests ran without an agent. Every test that started a real Claude Code session was run by an agent, by hand. That cost agent tokens, depended on an agent remembering to do it, and put the result in a chat instead of a log. The goal, met today for every kind in section 2 except agent\_eval, which is run and read by hand: each kind of test runs as a plain-code batch job on the machine that suits it, and an agent or the user hears only when something fails.

Managers and testers. A subsystem's manager builds it, and a separate agent, its tester, checks that it does what it promises, because an agent that has seen the code tends to accept its mistakes as intended. The two work from one shared page, the subsystem's contract. [test\_systems\_\_runbook](./docs/test_systems__runbook.md) has all the rules: who may read what, how to write a contract, how to test from it, and how the tests reach main.

## 2. The Test Systems

| **System** | **What it tests** | **Runs on** | **Started by** | **Status** |
| --- | --- | --- | --- | --- |
| Unit tests | NN code, with fakes for every outside program | GitHub Actions (ubuntu-latest) | Every PR and every push to main | #live |
| end\_to\_end\_test | NN tools against real tmux, real claude sessions and real Drive docs, end to end | ned-box | A ned-box timer (nn-end-to-end-tests.timer every 15 minutes, running end\_to\_end\_test\_timer\_run), when main changes code a suite covers, plus weekly and on demand; the lifecycle suite is live since 2026-12-08 | #live (one suite, the named-agent lifecycle) |
| outside\_dependency\_test | The outside programs and APIs NN relies on: Google Docs, GitHub, claude, codex, agy, tmux and bwrap | ned-box | A ned-box timer, daily, and on demand | #live |
| agent\_eval | Whether a prompt or a skill gets the right behavior from a real model (section 10.2) | ned-box | Whoever changes the prompt, by hand, before the change merges. No schedule. The one who ran it reads the result | #live |

More systems can be added later (for example, an experiment runner from [benchmark\_systems\_\_AA](../benchmark_systems/benchmark_systems__AA.md) §3). Each new system gets its own section here with the same five facts: what it tests, where, what starts it, what it costs, and who hears about a failure.

## 3. Unit Tests (#live)

What: the \*\_\_test.py files under src/nn/ (section 8 says where they go). They replace every outside program (tmux, claude, git, gh, nn-gdocs) with fakes, so they are hermetic. On 2026-12-24 there were 3,110 tests, and a whole CI run took 61 to 85 seconds, including setup and lint.

When test time needs attention: when a normal CI run takes 5 minutes. Until then every run runs every test, and nobody matches tests to changes. The user, 2026-12-24, on today's times: "That isn't bad. If it gets to 5 minutes, then it probably deserves some attention." They didn't say which run they meant; we measure the CI run, because it takes longer than the unit tests alone. test\_systems\_manager checks it each time it wakes.

Where and when: the [ci workflow](https://github.com/nedsnodes/NN/blob/main/.github/workflows/ci.yml), job lint-and-test, on a GitHub-hosted ubuntu-latest runner, on every pull request and every push to main. It runs uv sync, uv run ruff check . and uv run pytest. No agent takes part. nn\_gdocs is its own uv project inside NN (src/nn/tools/gdocs\_tools/nn\_gdocs): NN's pytest skips it, and the same job runs its tests in their own step (added by NN PR 223).

Failure: the lint-and-test check fails on the PR, and the PR author fixes it before merging.

Move needed: none. These tests already run independently of agents and off the Mac. Mac-only code paths are still unit-tested here, because the platform is passed in as a parameter (for example, named\_agent\_park's notification test runs once as linux and once as darwin).

Cost: $0. GitHub-hosted runners are free for public repositories.

## 4. end\_to\_end\_test (#live for the lifecycle suite since 2026-12-08)

### 4.1 What an end\_to\_end\_test Is

An end\_to\_end\_test runs an NN tool end to end against the real things it drives: tmux, a real claude session, the nn-gdocs CLI and real Drive docs. It catches what fakes can't: a changed claude start-up screen, a tmux quirk on Ubuntu, a timing that is too short.

The driver and the judge are plain code. The subject is still a real agent session, so each run costs money (§4.5). Every test is plain Python, run by a batch job with no agent: no model runs the steps, checks the results or writes the report. An agent comes in only after a run, to read the report of a failure or a test error and act on it. That is maintenance\_manager on its normal model, because triage needs judgment. A model runs during a test only when the thing being tested is itself an agent session, as in this suite. Then the session is just the subject, and it can be the cheapest model that still exercises the code (§4.5).

### 4.2 First Suite: Named Agent Lifecycle

The steps the tools take (from src/nn/agent\_systems/named\_agents/named\_agent\_start.py and named\_agent\_park.py):

1. Start: named\_agent\_start NAME ACCOUNT checks the worktree, instructions file and token file, pre-answers Claude Code's start-up screens in the claude.json file, and starts a detached tmux session NAME running claude with the first prompt "Start up as NAME." The agent finishes a first turn, which its transcript records.
2. Park: the agent runs named\_agent\_park NAME ACCOUNT as its last act. It refuses unless the tmux session is running, the worktree is clean and pushed, and the agent's state doc says Status: parked with a cursor. It then starts a helper tmux session. In the suite, whose test config turns the quiet wait off, the helper is called NAME-park, waits at least 20 s for the agent's turn to end, kills session NAME (waiting up to 60 s for it to go), and rereads the scratchpad. If an entry addressed to NAME arrived after the cursor, it starts NAME again. An ordinary park first waits, as NAME-quiet-park, until the session has been quiet for 10 minutes. Then the helper takes the name NAME-park and watches for 20 s more. A new turn in either wait cancels the park. The suite doesn't test this wait.
3. Hand off: named\_agent\_park NAME ACCOUNT --hand-off does the same, with the state doc saying Status: active, and always starts NAME again.
4. Resume: named\_agent\_resume\_daemon (in PR [named\_agent\_resume\_daemon: wake parked named agents from scratchpad under safety](https://github.com/nedsnodes/NN/pull/28) caps, merged 2026-12-09) starts a parked agent when an entry addressed to it arrives, under caps on starts per hour and per day and a cooldown. The suite runs it once per check, as named\_agent\_resume\_daemon --once with --config pointing at the test config and its own --state-file, so its state, lock file and failure alerts stay apart from the live daemon's.
5. If a restart fails, the helper logs to its park log, posts an entry addressed to nn-leader, and on macOS shows a notification.

Measured so far:

| **Step** | **Mac (earlier run)** | **ned-box (2026-12-08)** |
| --- | --- | --- |
| Start to first finished turn | 90 s | under 60 s |
| Park: session ended | +20 s | +20 s |
| Late entry: session restarted | +27 s | not yet run |
| Hand off: new session up | +25 s | +25 s |
| Memory per session | 244–550 MB | about 300 MB just after start (claude 200 MB, nn-gdocs MCP 100 MB) |

A driver script runs the trial with no agent in the loop. It plays nn-leader's part. Before each park or hand-off it posts a scratchpad entry that only serves as the cursor, writes the trial state doc's status line and cursor itself, then types the exact named\_agent\_park command into the agent's tmux session, so the trial agent only runs what it is given. It checks each step through things it can observe. Order: start, crash and resume, park with a late entry, park, wake through the resume daemon, hand off, park.

| **Check** | **Pass condition** |
| --- | --- |
| Start | named\_agent\_start prints output\_state "started"; tmux session NAME exists and its claude process is alive; the session's transcript shows a finished model turn within 120 s (stop\_reason end\_turn, from a model other than \<synthetic\>, which marks lines Claude Code writes itself) |
| Crash and resume | the driver kills claude outright and session NAME ends; named\_agent\_start then prints output\_state "started" with resumed true and the same session ID, and the session finishes a turn within 120 s |
| Park | the agent's named\_agent\_park prints "parking"; session NAME is gone within 20 s + 60 s + 30 s slack; the park log shows no error |
| Late entry | an entry addressed to NAME, posted after the cursor but before the kill, brings NAME back in a new session, which finishes a turn within 120 s. Resume: after a clean park, an entry addressed to NAME plus one named\_agent\_resume\_daemon --once run does the same |
| Hand off | "handing\_off"; the old session ends and a new one finishes a turn within 120 s |
| Cleanup | session NAME and NAME-park are gone at the end and stay gone (the final park step checks this; the driver writes the state doc itself, so checking it proves nothing) |

The pass limits come from the tools' own constants (20 s helper delay, 60 s kill wait, 30 s command timeout) plus the start budget of about 2 minutes in [named\_agent\_lifecycle\_\_HLD](../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md), not from a single measured run. The driver records every timing, so trends show up before a limit is hit.

### 4.3 Outputs and Failure Reports

Each run appends one JSON line to a results file in ned-box's local state folder (\~/.local/state/nn-tests/): suite, commit, start time, output\_state ($pass, $fail or $no\_answer, per [tags\_\_glossary](../PIA/naming/docs/tags__glossary.md)), each step's timing and the failing step's reason. $fail means NN's code or setup is wrong. $no\_answer means the test couldn't reach a verdict because something outside was unavailable: a claude usage limit, a Google API quota, the network. Both are reported, but a $no\_answer is labelled as such and never reads as a code regression. A step that isn't done within its limit, or within the run's 30 minutes, is a $fail. The state is error when the driver's own inputs are broken or it crashes.

On $pass, nobody is told. On $fail, $no\_answer or an error, the driver sends one message to maintenance\_manager, naming the suite, the step, what it expected, what it saw, the log path and the rerun command. maintenance\_manager passes it to the agent who can fix it, or to nn-leader, who adds an item to user\_tasks\_\_list, if only the user can act (per [user\_tasks\_\_runbook](../user_experience/docs/user_tasks__runbook.md)). The driver never alerts the user directly.

A job that silently stops running looks the same as one that always passes. So each suite also writes a last-run stamp, and the daily outside\_dependency\_test run (§5) fails if any end\_to\_end\_test suite's last run is more than 8 days old. Two known gaps: a run by hand refreshes the stamp too, so a stopped timer can stay hidden for 8 days after it; and nothing notices if the daily timer itself stops.

### 4.4 Isolation

An end\_to\_end\_test must not wake a real agent, write to a real agent's state, or send the user an alert. Three things in today's tools stand in the way:

- named\_agent\_park reads its Drive IDs from one fixed file, \~/.config/nn-agents/nn-agents.json (the NN folder and the shared scratchpad). It finds the state doc by title in that folder and posts its restart-failure alert, addressed to nn-leader, on that scratchpad.
- A start writes the shared claude.json file when the agent's folder-trust or onboarding presets are missing; real agents' starts and Claude Code itself also write it.
- On macOS, a failed restart shows a notification on the user's screen.

Decision (#live):

1. A test config: a second config file, nn-agents\_\_test.json, in the same folder, holding the ID of a test Drive folder and of a test scratchpad, both Drive-only. Which tools read it: named\_agent\_start reads no config file, so it needs no change. named\_agent\_park takes --config, and passes it on to its --inside-helper run, so the detached NAME-park session uses the test config too. named\_agent\_resume\_daemon already takes --config and --state-file. The test config holds: folder\_id and scratchpad\_id (the test folder and the test scratchpad); agents, mapping nn-lifecycle-trial to its github\_account and harness (claude); and resume\_daemon caps: cooldown\_seconds 0 (the default 300 s cooldown would block a wake right after a park), max\_starts\_per\_hour\_per\_agent 10, max\_starts\_per\_hour\_total 10 max\_starts\_per\_day\_total 20; and park\_quiet\_wait\_s 0, because the driver waits only 180 s for a park to begin and would fail every one with the usual 10-minute wait. With it, the trial agent's state doc lives in the test folder, out of the NN folder and the Git export, and the helper's failure alert lands on the test scratchpad, which the driver reads and no real agent watches.
2. Test-only names ending in -trial (nn-lifecycle-trial today). They never appear in agents\_roster. The driver refuses any name without the suffix. The trial agent runs no watcher and posts nothing: the driver types each park request into its tmux session, and the driver refuses an instructions file that names the shared scratchpad.
3. ned-box only. The tmux session name blocks a second session only on one machine, so a test name must run on one machine. end\_to\_end\_test suites run only on ned-box, which also rules out the macOS notification.
4. One run at a time: the driver holds a lock file, so a timer run and an on-demand run never overlap: the second one reports busy and does nothing, and the timer tries again at its next tick. Each run has a hard timeout of 30 minutes, and teardown runs in a finally block: whatever step fails or hangs, the driver kills tmux sessions NAME and NAME-park, so no orphaned claude session keeps spending. If the driver itself is killed, the next run finds the leftover session, stops with an error and names the command that kills it.
5. Its own checkout: the driver tests from a dedicated checkout, \~/NN-test, which it moves to the SHA under test with git fetch and a detached checkout. Every start, park and resume-daemon command in a run comes from that checkout. It never pulls \~/NN, which live agents run their tools from.

claude.json: the write already replaces the file atomically (temporary file, then rename), so a test start can't corrupt it. After the trial agent's first start its presets exist, so later starts write nothing (named\_agent\_start --dry-run reports presets\_needed false; checked on ned-box 2026-12-08). The driver runs that dry run before each run. If presets are needed, it stops with an error that says to start the trial agent once by hand, so unattended runs never write the file. So claude.json needs no lock of its own. Remaining shared state, accepted for now: the claude Google Docs account's write quota; and trial sessions showing up in the user's claude.ai Remote Control list.

The ground rules for unattended runs in [benchmark\_systems\_\_AA](../benchmark_systems/benchmark_systems__AA.md) §2 apply here too: never touch live state, cap each run's time and spend, and report rather than act.

### 4.5 Cost

About $0.05 per run, measured on 2026-12-08 with every trial session on claude-haiku-5-5: about 1.6M cache-read, 210K cache-write and 8K output tokens. From 2026-12-08 to 12-24 there were 66 runs, about 4 a day, so about $0.20/day. The driver itself costs nothing.

Trial sessions run on Haiku because the trial worktree's .claude/settings.local.json (gitignored) holds {"model": "haiku"}. Every start reads that file, including the park helper's and the resume daemon's restarts, which a --model flag on named\_agent\_start would miss. A small model is enough: the suite tests tmux, claude's start-up, the MCP connection and named\_agent\_park, not the model's judgment. On 2026-12-08 the whole run took about 9 minutes; start to hello 6 s; park helper started 40 s after the request; session ended 20 s later; late-entry restart to hello 12 s; resume-daemon wake to hello 6 s; hand-off new session to hello 12 s.

## 5. outside\_dependency\_test (#live)

What: the outside\_dependency\_test files (\*\_\_outside\_dependency\_test.py, defined in [NN\_glossary](../PIA/glossaries/docs/NN_glossary.md)). They check that the outside programs and APIs NN relies on still behave as NN's code expects. Plain uv run pytest skips them; the rules for writing and running them are in [python\_tooling\_\_HLD](../tools/python_tooling/docs/python_tooling__HLD.md) §1–2. On ned-box, outside\_dependency\_tests\_run (src/nn/test\_systems/outside\_dependency\_tests/outside\_dependency\_tests\_run/) runs every such file under src/nn, daily from nn-outside-dependency-tests.timer (07:00, Persistent=true). So a new file joins the daily run once it is on main and \~/NN on ned-box has been pulled, which whoever merges an NN pull request does right after the merge. A check raises OutsideDependencyFailed (fail) or OutsideDependencyNoAnswer (no\_answer); pytest exits 2–5 are error. Results go to \~/.local/state/nn-tests/outside\_dependency\_tests.jsonl. Two of the checks below need explaining: the claude CLI flag check appends a flag that doesn't exist and expects claude's parser to reject it first, because claude --help omits flags NN uses; the mini-agent isolation probe asks a mini-agent to read two files, and passes only if it can read the control file in its cwd and can't read the sentinel file outside it (\~/.local/state/nn-tests/outside-dependency-test-sentinel.txt). The Google Docs test writes only to "NN Test — Outside Dependency Test Doc" (outside\_dependency\_test\_doc\_id in nn-agents\_\_test.json).

The checks that belong to no other subsystem are in src/nn/test\_systems/outside\_dependency\_tests/:

| **Test** | **Checks** | **Catches** |
| --- | --- | --- |
| claude CLI | claude --version runs; one tiny claude -p prompt answers; the start-up flags named\_agent\_start passes are still accepted. Mini-agent isolation: a mini\_agent\_start run (claude with --safe-mode and --restricted) still can't read a file outside its cwd; about 3 s, about $0.005/day | a CLI update that renames a flag, adds a start-up screen, or loosens the mini-agent sandbox (ned-box follows claude's latest update channel) |
| GitHub | for each NN token file, gh api user returns the expected account | an expired or revoked fine-grained token, before a push fails |
| Google Docs | the nn-gdocs CLI reads, appends to, and posts an entry on a test doc in the test folder; whoami shows each agent account; the nn-gdocs MCP server, started over stdio, answers initialize and a gdocs\_whoami call ($0/day) | an expired OAuth token, an API change |
| end\_to\_end\_test stamps | every end\_to\_end\_test suite ran within 8 days | an end\_to\_end\_test timer that silently stopped |

Other subsystems keep theirs in their own tests/ folders. code\_review checks that what runs in codex's jail can't read ned-box's private folders or write outside the jail, and that all of it stops at the time limit. git\_and\_github checks that claude, codex and agy obey a refusal by agent\_tool\_call\_check, and that both GitHub rulesets are active. efficiency checks the fields that claude, codex and agy print and log. maintenance checks what its tools read from gh and tmux.

Where and when: ned-box, daily, by timer, plus on demand. A run of all of them takes about a minute. If pytest takes over 20 minutes, the job stops it and reports an error. If the job itself crashes or takes over 30 minutes, systemd stops it, and nn-job-failure-alert tells maintenance\_manager. They need the real credentials, which live on ned-box and must never go to a GitHub runner.

Failure: the same as end\_to\_end\_tests (§4.3): a results line every run; on $fail, $no\_answer or an error, one message to maintenance\_manager, so a failure that lasts sends one message a day. Every failure also writes an alert file to \~/.local/state/nn-tests/alerts/ on ned-box, so it is recorded even when the message can't be sent. This applies to end\_to\_end\_tests too. Known gap: nothing reads that folder by itself. When no Claude agent can run, as when the subscription lapsed from 2026-12-16 to 12-22, nobody hears of a failure. No alert is planned for that: the user, 2026-12-24: "No. When claude is dead I see it."

Cost: one tiny claude -p call and one mini-agent run, estimated at $0.015 or less together; efficiency's three tiny model runs, about $0.02 together; and git\_and\_github's three tiny model runs, not measured yet. The other checks are free.

## 6. Triggers

| **Option** | **For** | **Against** |
| --- | --- | --- |
| Timer on ned-box (systemd user timer) | No inbound access; uses the credentials already on ned-box; the same mechanism the merge job will use ([merge\_\_HLD](../design_to_main/merge/docs/merge__HLD.md), §4) | Up to one polling interval late |
| On demand | Needed for debugging and before merging a lifecycle change | Depends on someone remembering |
| On merge to main, via GitHub | Runs exactly when code changes | Needs a way for GitHub to reach ned-box: a self-hosted runner or a webhook |
| Self-hosted CI runner on ned-box | Results show on the PR | nedsnodes/NN is public; GitHub advises against self-hosted runners on public repositories, because a pull request can run code on the host, here with every agent credential |

NN uses a systemd user timer on ned-box, plus a single on-demand command.

- end\_to\_end\_test suites: every 15 minutes the timer runs git fetch (free). If main has a new SHA, and any commit since the last SHA it tried changed a file the suite watches, it runs the suite once on the newest SHA. The lifecycle suite watches src/nn/agent\_systems/named\_agents/ and its own code; exported docs there don't count, prompts do. A change to other code that the tools use, such as nn-gdocs, starts no run. The timer never retries a SHA, whatever its outcome, so a broken merge can't repeat a paid run every 15 minutes. After a $no\_answer, such as a usage limit or a network fault, the change is still untested, so maintenance\_manager reruns the suite once the cause has passed, with the command in the message it got. That tests the newest main, which holds the change. Otherwise the change waits for the next change to those files, or for the weekly run. Once a week it runs every suite regardless, to catch outside changes such as a claude update.
- outside\_dependency\_test: once a day.
- Timer settings: ned-box already has Linger=yes for its user (verified 2026-12-08), so user timers run with nobody logged in and survive reboots. Every unit sets Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin, because user units get a minimal PATH without uv and claude. The daily and weekly timers set Persistent=true, so a run missed during a reboot happens at the next boot.
- On demand: the same entry point, run by hand with a suite name, for example before merging a lifecycle change.

The timer itself costs nothing to run. Sections 4.5 and 5 give the cost of the runs.

## 7. What Stays on the Mac

Only what needs macOS:

- The macOS notification in named\_agent\_park (osascript). Its logic is unit-tested in CI with platform set to darwin; the real notification is checked by hand on the Mac when that code changes.
- named\_agent\_start's Mac path (the Mac's tmux, claude and paths), used for Mac-only agents such as mac-manager. Checked by hand when the launcher changes, by starting a -trial agent on the Mac.
- Anything that needs a browser or a desktop app (browser work follows [browser\_use\_\_runbook](../tools/browser_use/docs/browser_use__runbook.md)).

Everything else (unit tests, end\_to\_end\_tests, outside\_dependency\_tests) runs in CI or on ned-box. This replaces the older line in [named\_agent\_lifecycle\_\_HLD](../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md) that places test agents on the Mac.

## 8. Where Test Files Go, and How Pytest Finds Them

1. A \*\_\_test.py file goes in the tests/ folder of its subsystem. One that spans top-level subsystems goes in src/nn/common/tests/. Some older tests still sit beside their modules.
2. uv run pytest runs only \*\_\_test.py files, because pyproject.toml sets python\_files = \["\*\_\_test.py"\]. It finds them by itself, except those of nn\_gdocs, which is a uv project of its own: run uv run --frozen pytest from src/nn/tools/gdocs\_tools/nn\_gdocs. Run an outside\_dependency\_test by naming its file: uv run pytest -o addopts="--import-mode=importlib" PATH\_\_outside\_dependency\_test.py.

## 9. Open Questions for the user

1. Whether trial sessions may appear in your claude.ai Remote Control list. Recommendation: yes; they are short-lived and named -trial. Hiding them would need a launcher option for no session name, which isn't worth it now.

## 10. The Kinds of Test (kinds and names approved by the user, 2026-12-24)

The user, 2026-12-24, on having more kinds of test: "it only matters if we have to treat them differently, or use them for special purposes, or plan and design them differerntly, or report on pass/fail (or whatever) differently." By that rule NN needs four kinds. The user answered yes to all four and their names on 2026-12-24:

- unit\_test (\_\_test today): checks NN's code, with a fake for every outside program, including a fake agent that gives set answers. It is free, runs on every PR, and must always pass. It covers both one piece of code and a whole tool, because both run, are protected and report the same way.
- end\_to\_end\_test (live\_test until 2026-12-24): runs a whole NN tool against the real programs, on test copies of docs and worktrees. It runs on ned-box when the code it covers changes, and weekly.
- outside\_dependency\_test (canary\_test until 2026-12-24): checks that a program, API or login NN relies on still works as NN expects. It runs daily on ned-box. The user, 2026-12-24: "we changed the name of canary checks because it was confusing agents".
- agent\_eval (new): checks that a prompt, skill, agent instruction or meta-tool gets the right behavior from a real model. Answers vary, so it runs several times and is judged by its pass rate, not by one run. "Eval" is the usual word for this in AI work.

### 10.1 Protection

- unit\_test: src/nn/conftest.py gives every run an empty home folder, no logins, stand-ins that fail for claude, codex, agy, gh and others, and no connection to another machine. It catches mistakes; it isn't a sandbox.
- end\_to\_end\_test: the isolation in section 4.4.
- outside\_dependency\_test: uses the real logins, because they are what it checks. It writes only to its own test doc.
- agent\_eval: the agent runs in a bwrap jail with an empty home folder, a throwaway repo, and no GitHub, Google Docs or merge login. Commands that would reach outside (gh, nn-gdocs, the merge launcher) are fakes at their real paths: each logs the call and gives a set answer. The jail has no network except a relay to Claude's API, because a jail that shares ned-box's network can reach its local databases and file share. The only login inside is a short-lived Claude token. Plain code checks all this before every batch, and no eval runs if a check fails. Proven on 2026-12-24 with 23 checks and a real agent.

### 10.2 How an agent\_eval Would Work

The user, 2026-12-24: "every meta tool, and a lot of sklls, agent-instructions, prompts might need real agent tests". So there will be many, and each must be cheap to write and run.

- Writing one: a cases file beside the prompt. Each case has an input and what a good result is. Code checks the result where it can, for example by reading which commands the agent ran; otherwise a second model grades it against a written rule. A case can name the rule it tests. A normal run keeps the rule in, so a pass doesn't show that the rule is what made the answers right. A separate run of agent\_eval\_run with --rule\_out takes it out and only counts right and wrong answers. If they are still right, the case says nothing about that rule.
- Running one: agent\_eval\_run covers prompts that run as one mini-agent job without tools; section 6 of test\_systems\_\_contract says how to use it. Skills, where a full agent works in a jail, use experiments/skill\_evals. Each runs on the model the prompt really uses. agent\_eval\_run makes 5 runs per case. A case passes when at least 80% of its runs are right: 4 of 5, or 3 of 3. A prompt that works 95% of the time then passes about 98% of the time, and one that works half the time passes about 19%.
- When: before merging a change to the prompt, or to the code or model it runs with. No schedule at first; if a model changes behind the same name, only a scheduled run would notice, so revisit this once we know what an eval costs.
- Spending cap: agent\_eval\_run spends about $2 at most in one command, unless given another --max\_usd. All of them together may reserve $10 in 24 hours. Each reserves its whole --max\_usd, however little it then spends, so a sixth default command in that time is refused. Runs that the $2 leaves no room for aren't started and have no verdict. For now, a case that fails, or gives no\_answer, doesn't block the merge: the author reads the result and decides. That changes once test\_systems\_manager decides, from their record, that evals are reliable.
- Cost: a full agent doing a small task on claude-opus-5-6 costs about $0.22 a run (measured 2026-12-24), so 3 cases of 5 runs is about $3.30. One run of the fast\_clarify cold-read prompt costs $0.05 on a short made-up doc, and about $0.17 on a real one, by prose\_review\_manager's figures.
- First step, agreed with prose\_review\_manager on 2026-12-24: seven cases for the merge and cold-read skills, 3 runs each with and without the rule that the case tests, on claude-opus-5-6. Done the same day: 45 runs and a 2-run pilot for $10.20, about $0.22 a run. With the real skills, agents were right in all 24 runs. With one rule taken out, only the rule on when to cold-read a doc changed what they did: wrong in 3 of 3 without it. The other six cases stayed right, which doesn't show that those rules are useless: other text can point the same way, and in one case the merge gate's refusal taught two of three agents the rule. Three runs find gross failures; they don't measure a rate. Runner: experiments/skill\_evals/ in the NN repo.
- Limit: a fresh agent follows a skill more easily than one deep in a long session. So the same day the same cases, with the real skills, ran in forks of a made-up session that already held 217,000 tokens: right in 21 of 21, for $12.28 with the session, about $0.44 a run. That is under a quarter of the context window, and no agent was tested after a compaction. An agent gets the skill descriptions when its session starts and again after a compaction. Next: whoever changes one of these rules in the merge or cold-read skill has its cases run first (proposed to pia\_manager).

### 10.3 Who Writes Them

- Tests of code: the tester writes them, and the manager writes none. The rules are in [test\_systems\_\_runbook](./docs/test_systems__runbook.md).
- agent\_eval, agreed by the user on 2026-12-24 (reported by pia\_manager): for prompts, skills and agent instructions, prose\_review\_manager decides what to check and what counts as the right behavior. test\_systems\_manager decides when evals run, how often, at what cost and how safely, and owns all testing of meta-tools as programs. prose\_review\_manager writes the cases for prose; whoever owns a meta-tool's contract tests writes the cases for the meta-tool.
