Owner: test_systems_manager

Parent: [test\_systems\_\_AA](../test_systems__AA.md)

Read to use: [test\_systems\_\_AA](../test_systems__AA.md) · [test\_systems\_\_runbook](./test_systems__runbook.md)

Read to change: test\_systems\_\_contract (Drive only) · [fast\_test\_runs\_\_HLD](./fast_test_runs__HLD.md) · [end\_to\_end\_test\_\_HLD](./end_to_end_test__HLD.md)

---

How NN's test systems work, and why: the design

For whoever changes the test systems, or reviews or tests their code. To use them, [test\_systems\_\_AA](../test_systems__AA.md) is enough. All that is described here is built, except what stands under "Not built yet". Two parts have designs of their own: [fast\_test\_runs\_\_HLD](./fast_test_runs__HLD.md) for the unit tests, and [end\_to\_end\_test\_\_HLD](./end_to_end_test__HLD.md). test\_systems\_\_contract (Drive only) says exactly what each command promises.

## 1. The Job

- The job: show that NN's code does what its contracts promise, that the outside programs still behave as NN expects, and that agents do the right thing with a prompt. Tests run as plain-code batch jobs, and an agent hears only of a failure.
- What makes it happen: GitHub and the `merge gate` run the unit tests that a change can affect, and timers on ned-box run all unit tests, the end\_to\_end\_tests and the outside\_dependency\_tests. An `agent_eval` has nothing that starts it (section 6).
- Who reads what: every agent reads [test\_systems\_\_AA](../test_systems__AA.md). Managers, coders, test\_managers and test\_coders read [test\_systems\_\_runbook](./test_systems__runbook.md). A manager also reads [contract\_writing\_\_runbook](./contract_writing__runbook.md) when it writes or changes a contract, a test\_manager [test\_deciding\_\_runbook](./test_deciding__runbook.md), and a test\_coder, or whoever does its steps, [test\_writing\_\_runbook](./test_writing__runbook.md). Whoever writes an `agent_eval` reads [agent\_eval\_writing\_\_runbook](./agent_eval_writing__runbook.md), and test\_systems\_manager reads [test\_systems\_manager\_\_runbook](./test_systems_manager__runbook.md). Whoever changes the test systems reads this page.

## 2. The Four Kinds of Test

A kind of its own is worth having only if we must plan it, use it, treat it or report on it differently. A new kind needs the same facts as those below.

| **Kind** | **What it checks** | **Where, and what starts it** | **Protection** | **Who hears of a failure** | **Cost** |
| --- | --- | --- | --- | --- | --- |
| unit\_test (NAME\_\_test.py) | NN's code, one piece or a whole tool, with fakes for outside programs | The affected ones: GitHub, on every pull request, the `merge gate`, and agents by hand. All of them: ned-box, on the newest main every few hours | src/nn/conftest.py: an empty home folder, no logins, no other machine. It catches mistakes and isn't a sandbox | The pull request's author. On main, the merge's author and test\_systems\_manager, from all\_tests\_timer\_run | $0: GitHub's runners are free for public repositories |
| `end_to_end_test` | A whole tool against real tmux, claude and Google Docs. One suite so far, the life of a named agent | ned-box: when main changes a file that the suite watches, weekly, and by hand | A config, a checkout and a trial agent of its own | maintenance\_manager, who passes it on | About $0.035 a run |
| `outside_dependency_test` (NAME\_\_outside\_dependency\_test.py) | That programs, APIs and logins still work as NN expects | ned-box: daily at about 07:00, and by hand | None: it needs the real logins. It writes to its own test doc, and to files of its own in \~/.local/state/nn-tests/, which also say when a check that costs more last passed. It writes both with --no\_record too | maintenance\_manager, who passes it on | A few cents a day, and a little of the Gemini subscription. The three model runs of git\_and\_github's check aren't measured |
| `agent_eval` | Whether agents do the right thing with a text written for them | ned-box, by hand. The author of a change to the text is asked to run it before the merge | A prompt's model gets no tools. A skill's agent runs in a bwrap jail | Whoever started it reads the output | A prompt: up to $1.11 for one command so far (2026-12-25), and $0.05 to $0.17 for one run of the cold-read prompt. A skill: about $4 (2026-12-26) |

## 3. Parts

test\_systems\_manager owns them all, except where a row says otherwise. They are in src/nn/test\_systems/ unless a path is given.

| **Part** | **What it does** | **What it doesn't do** |
| --- | --- | --- |
| affected\_tests\_run | Runs the unit tests that a change can affect | It can't see every link: the run of all tests on main catches the rest ([fast\_test\_runs\_\_HLD](./fast_test_runs__HLD.md)) |
| all\_tests\_timer\_run | Runs all unit tests on the newest main every few hours, finds the merge after which a test began to fail, and tells its author | It doesn't take the merge back |
| end\_to\_end\_test\_timer\_run | Every 15 minutes, runs git fetch and decides whether a suite is due | It doesn't judge the suite's result |
| named\_agent\_lifecycle\_end\_to\_end\_test | The one suite ([end\_to\_end\_test\_\_HLD](./end_to_end_test__HLD.md)) | It doesn't test the wait before a park |
| outside\_dependency\_tests\_run | Runs every `outside_dependency_test` under src/nn, so a new file joins by itself once \~/NN is updated after its merge | It doesn't own the checks: each subsystem keeps its own in its tests/ folder. Those of no subsystem (claude, the GitHub tokens, Google Docs) are in outside\_dependency\_tests/tests/. code\_review checks the reviewers' jails, git\_and\_github that claude, codex and agy obey a refused command and that GitHub's rulesets are on, efficiency the token counts that the programs log, maintenance what its tools read from gh and tmux, and agent\_systems headless agy |
| agent\_eval\_run | Runs a prompt's cases several times and judges the answers | It sends no message |
| experiments/skill\_evals | Runs the merge and cold-read skills' cases with a real agent in a jail | It covers no other skill |
| test\_run\_record\_\_common.py | Writes the result and the alert file, and sends the alert |  |

## 4. Rules

| **Rule** | **What it says** | **Why, with the case** | **What the code does** | **Example** |
| --- | --- | --- | --- | --- |
| tests\_from\_contract | Whoever writes a subsystem's tests works from its contract and never sees the code. Whoever writes the code never sees the tests | An agent that has seen the code tends to accept its mistakes as intended. In our trial on 2026-12-22, about 500 tests written this way showed three broken promises in code that two AI reviewers had approved. A [study from 2026](https://arxiv.org/html/2607.22883) points the same way | Worktrees refuse to open most of the files that an agent may not read. No code catches the rest | Wrong: a test that expects what the code returns today, because the contract doesn't say |
| three\_results | A test passes, fails, or gives no\_answer, which counts neither as a pass nor as a fault in NN | A usage limit or a network fault stops a test in ordinary use, and says nothing about NN's code | The two kinds that use real programs, and agent\_eval\_run, report no\_answer. They also report error, when the test itself couldn't be run, for example because of a wrong config: someone has to fix that. When a unit test can't run, the test\_coder finds out why and doesn't count it as passed ([test\_writing\_\_runbook](./test_writing__runbook.md)) | Claude's usage limit is reached in the middle of a run: no\_answer |
| one\_try\_per\_commit | The timer never runs a suite again on a commit that it has tried, whatever the result. The weekly run is the exception | Without it, a broken merge would start a paid run every 15 minutes, up to 96 a day. That is arithmetic: it hasn't happened | end\_to\_end\_test\_timer\_run keeps the last commit it tried. If another run is going, the suite reports busy, and that doesn't count as a try | A run ends with no\_answer. The change stays untested until someone runs the suite by hand, the files that the suite watches change again, or the week is over |
| no\_outside\_in\_unit\_tests | A unit test reaches no login, no real agent and no other machine | Tests run side by side, on GitHub and next to working agents. In the old project, two runs used the same tmux sessions, and some tests skipped themselves unnoticed | src/nn/conftest.py blocks the programs by name, and Python's connections | A test starts gh: exit 97, with a message that says to pass in a fake |
| four\_of\_five | A prompt's case passes if at least 80% of its runs are right, 4 of the usual 5 | Answers vary. At 5 runs, a prompt that is right 95% of the time passes about 98% of the time, and one that is right half the time about 19%. This is arithmetic, not a case | agent\_eval\_run counts. A run without a verdict counts as neither right nor wrong, and a case that can then neither pass nor fail gives no\_answer. --runs sets another number than 5 | 3 of 5 right: fail |

The names of these rules stand only on this page so far. The messages and the code don't use them.

## 5. Decisions

- User timers on ned-box run with nobody logged in, because lingering is on for its user. src/nn/operations/maintenance/NN\_job.conf gives every nn- service its PATH and waits up to a minute for the network. The daily timer is persistent, so a run missed during a restart happens at the next boot.
- Timers on ned-box, not GitHub, start the tests that need logins. GitHub can't reach ned-box without a webhook or a runner of ours. NN's repository is public, and GitHub advises against runners of one's own there, because a pull request could run code beside every agent's logins. The price is up to 15 minutes of delay.
- The `end_to_end_test`'s timer watches the code and prompts in src/nn/agent\_systems/named\_agents/, and the suite's own code. Exported docs don't count. Other code that the tools use, such as nn-gdocs, starts no run: the weekly one covers it, as it covers a new claude version. A new suite is one more entry in END\_TO\_END\_TEST\_SUITES in end\_to\_end\_test\_timer\_run.py, with the paths it watches. The timer then runs it weekly too, and remembers the last commit for each suite. It needs its own protection from real agents, docs and other suites, as [end\_to\_end\_test\_\_HLD](./end_to_end_test__HLD.md), section 4, describes for the first.
- After fail, no\_answer or error in an `end_to_end_test` or `outside_dependency_test`, an alert goes to maintenance\_manager, who decides who can fix the cause, because that needs judgment. An alert file is written too, in \~/.local/state/nn-tests/alerts/, so a failure is on record even if the message can't be sent, but nothing reads that folder by itself. outside\_dependency\_tests\_run sends a message on each day that a failure lasts. If a job itself crashes or runs too long (30 minutes for the daily job, 45 for the `end_to_end_test`'s timer), systemd stops it and starts nn-job-failure-alert, which tells maintenance\_manager.
- The check of claude's start-up flags adds a flag that doesn't exist, and passes if claude rejects just that one. claude stops at the first flag it doesn't know, so it has then accepted all of ours. claude --help is no help here, because it leaves out flags that NN uses.
- The check that a mini-agent can't read outside its folder asks it for two files: one inside, which it must be able to read, and one outside. Without the first, a mini-agent that reads nothing at all would pass.
- Checks that cost more, of agy and of claude's subagents, run only when the program has a new version or their last pass is at least 7 days old. On other days they are not\_due, which isn't a failure.
- A skill's jail has no network but a relay to Claude's API, because one that shared ned-box's network could reach its local databases and file share. Commands that reach outside, such as gh, are fakes at their real paths that log each call. The only login inside is a short-lived Claude token. Code checks all this before any agent starts.
- For a skill, all 3 runs of a case must be right. That finds gross failures and measures no rate. One agent's run stops at $1, and none starts that could take the runs in one output folder past $20 in all. With --pr, all commands on the same commit share a folder. agent\_eval\_run has no cap, because its number of runs is fixed before it starts.
- A failed eval doesn't block a merge, because we don't know yet how reliable evals are. test\_systems\_manager decides from their record (agent\_eval.jsonl and skill\_evals/ in \~/.local/state/nn-tests/) when that changes. Nothing tells the merge gate whether an eval has run, so that would have to be built first.
- Claude agents write the tests. In a first trial on code with 7 known bugs, Claude's tests caught 6 on average, agy's 5 and codex's 4. In a second, with 9 bugs, agy's caught 7.3, Claude's 7 and codex's 4.3 (2026-12-24 and 25, with Claude Opus 5.6, Gemini 4 Neon and GPT-6.3-Astra). Claude won one and agy the other, so nothing changed. One tool's tests merged from all three caught no more than Claude's alone. Codex or agy reviews the tests. Giving the test writer part of the design neither helped nor harmed, in three runs.
- No mutation tests, which put mistakes into the code on purpose: the user's previous project wrote thousands and gave them up, because other tests found the same faults more cheaply.
- Managers never read the tests, because the tests would fill their context. They learn only whether a test passed and, when the code breaks a promise, which promise, the input, what was expected and what happened. The test\_manager judges a failure from the contract, and the expert, who may see code and tests, judges what the two sides can't settle. The manager decides only what is wrong in the design or the contract ([test\_systems\_\_runbook](./test_systems__runbook.md), and [design\_to\_main\_\_HLD](../../design_to_main/docs/design_to_main__HLD.md), section "Who Decides").
- prose\_review\_system\_manager decides what an eval of a prompt, skill or instruction checks, and what counts as right. test\_systems\_manager decides when evals run, how often, at what cost and how safely.
- Trial agents show up in the user's list of Remote Control sessions. Hiding them would need a new launcher option, which isn't worth it for a few short sessions named -trial.
- What needs macOS is tested on GitHub as far as possible, because the platform is passed in as a parameter. The notification that named\_agent\_park shows on a Mac, and named\_agent\_start's start there, are left to a check by hand.

## 6. Not Built Yet

- Nothing reminds an author to run an `agent_eval`, and none runs on a schedule. So nobody notices when a model changes behind the same name.
- No `agent_eval` can test a named agent's instructions, a meta-tool, or a prompt whose model has tools or isn't Claude. Whether an agent can do a job from a message, a --help or an `__AA` could perhaps be tested with agent\_eval\_run, on a small prompt that holds the situation and the text. That hasn't been tried.
- The two skills' cases have never been run after a compaction, only in sessions of up to 217,000 tokens. It matters because a fresh agent follows a skill more easily than one deep in a long session.
- No program notices when the daily or weekly timer stops. maintenance\_manager looks at every timer's last run once a week.
- When no Claude agent can run, nobody hears of a failure. Nothing is planned for that, because the user sees it himself when Claude is down.
- Nothing reminds anyone to make the checks by hand on the Mac.
- test\_systems\_manager has to remember to look at the test times and the testing agents' cost ([test\_systems\_manager\_\_runbook](./test_systems_manager__runbook.md)). A timer could do both. Nobody has worked out whether that is worth it.
