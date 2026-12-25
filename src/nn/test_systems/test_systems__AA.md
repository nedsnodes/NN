Index: [NN\_home](../../../docs/README.md) · (this doc exports to docs/test-systems\_\_hld.md) · Owner: nn-leader · Status: #aspirational · #edit · #last-edit: 2026-12-21 · #last-fast-review: pending · #last-full-review: pending

Related: [python\_tooling\_\_hld](../tools/python_tooling/docs/python_tooling__HLD.md) · [named\_agent\_lifecycle\_\_hld](../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md) · [merge\_\_hld](../design_to_main/merge/docs/merge__HLD.md) · [benchmark\_systems\_\_aa](../benchmark_systems/benchmark_systems__AA.md) · [tool\_writing\_\_runbook](../tools/tool_and_meta_tool_writing__AA.md) · [setup\_\_aa](../operations/setup/setup__AA.md)

---

Scope: the systems that test NN's code and its running setup, where each runs, what starts it, and who hears about a failure. Out of scope: how to write a unit test or a canary test (the rules live in [python\_tooling\_\_hld](../tools/python_tooling/docs/python_tooling__HLD.md) §1–2), and experiments that compare methods ([benchmark\_systems\_\_aa](../benchmark_systems/benchmark_systems__AA.md)).

## 1. Why

The user, 2026-12-08: "I would move all non mac specific tests to ned-box. I'd also try to make tests run. where possible, independently of agents, that is just a batch job kind of thing. I guess this should go into the test\_system\_\_HLD ?" And: "there might be multiple test systems so Test\_Systems\_\_HLD might be a better name." And: "we'll need a different system for canary tests, I think, for instance." And: "test like crazy ... You don't have to ask me about testing. Whenever you want to do tests, do tests."

Testing never waits for the user. Agents run any test, probe or A/B run whenever it's worth its cost: forked warm agents, throwaway branches, worktrees and PRs, scratch or retired docs. Only the hard stops apply, and a test that touches main or a master doc is no longer a test.

Today only the unit tests run without an agent. Every test that starts a real Claude Code session is run by an agent, by hand, and the agent reads the results. That costs agent tokens, depends on an agent remembering to do it, and puts the result in a chat instead of a log. The goal: each kind of test runs as a plain-code batch job on the machine that suits it, and an agent or the user hears only when something fails.

## 2. The Test Systems

| **System** | **What it tests** | **Runs on** | **Started by** | **Status** |
| --- | --- | --- | --- | --- |
| Unit tests | NN code, with fakes for every outside program | GitHub Actions (ubuntu-latest) | Every PR and every push to main | #live |
| Live tests | NN tools against real tmux, real claude sessions and real Drive docs, end to end | ned-box | A ned-box timer (nn-live-tests.timer every 15 minutes, running live\_test\_timer\_run), when main changes code a suite covers, plus weekly and on demand; the lifecycle suite is live since 2026-12-08 | #aspirational |
| Canary tests | The outside programs and APIs NN relies on: Google Docs, GitHub, the claude CLI | ned-box | A ned-box timer, daily, and on demand | #aspirational |

More systems can be added later (for example, an experiment runner from [benchmark\_systems\_\_aa](../benchmark_systems/benchmark_systems__AA.md) §3). Each new system gets its own section here with the same five facts: what it tests, where, what starts it, what it costs, and who hears about a failure.

## 3. Unit Tests (#live)

What: the co-located `*__test.py` files under src/nn/. They replace every outside program (tmux, claude, git, gh, nn-gdocs) with fakes, so they are hermetic and the whole suite runs in under one second.

Where and when: the [ci workflow](https://github.com/nedsnodes/NN/blob/main/.github/workflows/ci.yml), job lint-and-test, on a GitHub-hosted ubuntu-latest runner, on every pull request and every push to main. It runs uv sync, uv run ruff check . and uv run pytest. No agent takes part. nedsnodes/nn-gdocs gets the same kind of CI job once its ci.yml lands; until then its tests run by hand.

Failure: the lint-and-test check fails on the PR, and the PR author fixes it before merging.

Move needed: none. These tests already run independently of agents and off the Mac. Mac-only code paths are still unit-tested here, because the platform is passed in as a parameter (for example, named\_agent\_park's notification test runs once as linux and once as darwin).

Cost: $0. GitHub-hosted runners are free for public repositories.

## 4. Live Tests (#live for the lifecycle suite since 2026-12-08)

### 4.1 What a Live Test Is

A live test runs an NN tool end to end against the real things it drives: tmux, a real claude session, the nn-gdocs CLI and real Drive docs. It catches what fakes can't: a changed claude start-up screen, a tmux quirk on Ubuntu, a timing that is too short. "Live test" is a working name; see Open Questions.

The driver and the judge are plain code. The subject is still a real agent session, so each run costs money (§4.5). Every test is plain Python, run by a batch job with no agent: no model runs the steps, checks the results or writes the report. An agent comes in only after a run, to read the report of a failure or a test error and act on it. That is nn-leader on its normal model, because triage needs judgment. A model runs during a test only when the thing being tested is itself an agent session, as in this suite. Then the session is just the subject, and it can be the cheapest model that still exercises the code (§4.5).

### 4.2 First Suite: Named Agent Lifecycle

Today (#live, by hand): nn-leader starts a throwaway named agent, nn-lifecycle-trial, with named\_agent\_start, then asks it through the scratchpad to park and to hand off, and watches the results. The steps the tools take (from src/nn/named\_agents/named\_agent\_start.py and named\_agent\_park.py):

1. Start: named\_agent\_start NAME ACCOUNT checks the worktree, instructions file and token file, pre-answers Claude Code's start-up screens in the claude.json file, and starts a detached tmux session NAME running claude with the first prompt "Start up as NAME." The agent posts a hello entry on the scratchpad.
2. Park: the agent runs named\_agent\_park NAME ACCOUNT as its last act. It refuses unless the tmux session is running, the worktree is clean and pushed, and the agent's state doc says Status: parked with a cursor. It then starts a helper tmux session NAME-park, which waits 20 s, kills session NAME (waiting up to 60 s for it to go), and rereads the scratchpad. If an entry addressed to NAME arrived after the cursor, it starts NAME again.
3. Hand off: named\_agent\_park NAME ACCOUNT --hand-off does the same, with the state doc saying Status: active, and always starts NAME again.
4. Resume: named\_agent\_resume\_daemon (in PR [named\_agent\_resume\_daemon: wake parked named agents from scratchpad under safety caps](https://github.com/nedsnodes/NN/pull/28), not yet merged) starts a parked agent when an entry addressed to it arrives, under caps on starts per hour and per day and a cooldown. The suite runs it once per check, as named\_agent\_resume\_daemon --once with --config pointing at the test config and its own --state-file, so its state, lock file and failure alerts stay apart from the live daemon's.
5. If a restart fails, the helper logs to its park log, posts an entry addressed to nn-leader, and on macOS shows a notification.

Measured so far:

| **Step** | **Mac (earlier run)** | **ned-box (2026-12-08)** |
| --- | --- | --- |
| Start to hello | 90 s | under 60 s |
| Park: session ended | +20 s | +20 s |
| Late entry: session restarted | +27 s | not yet run |
| Hand off: new session up | +25 s | +25 s |
| Memory per session | 244–550 MB | about 300 MB just after start (claude 200 MB, nn-gdocs MCP 100 MB) |

Target (#aspirational): a driver script runs the same trial with no agent in the loop. It plays nn-leader's part by posting scratchpad entries with nn-gdocs entry-post. Before each park or hand-off it writes the trial state doc's status line and cursor itself, then posts the exact named\_agent\_park command for the agent to run, so the trial agent only runs what it is given. It checks each step through things it can observe. Order: start, park with a late entry, park, wake through the resume daemon, hand off, park.

| **Check** | **Pass condition** |
| --- | --- |
| Start | named\_agent\_start prints output\_state "started"; tmux session NAME exists and its claude process is alive; a hello entry from NAME appears within 120 s |
| Park | the agent's named\_agent\_park prints "parking"; session NAME is gone within 20 s + 60 s + 30 s slack; the park log shows no error |
| Late entry | an entry addressed to NAME, posted after the cursor but before the kill, brings session NAME back and a new hello within 120 s. Resume: after a clean park, an entry addressed to NAME plus one named\_agent\_resume\_daemon --once run does the same |
| Hand off | "handing\_off"; the old session ends and a new hello appears within 120 s |
| Cleanup | session NAME and NAME-park are gone at the end and stay gone (the final park step checks this; the driver writes the state doc itself, so checking it proves nothing) |

The pass limits come from the tools' own constants (20 s helper delay, 60 s kill wait, 30 s command timeout) plus the start budget of about 2 minutes in [named\_agent\_lifecycle\_\_hld](../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md), not from a single measured run. The driver records every timing, so trends show up before a limit is hit.

### 4.3 Outputs and Failure Reports

Each run appends one JSON line to a results file in ned-box's local state folder (\~/.local/state/nn-tests/): suite, commit, start time, output\_state ($pass, $fail or $no\_answer, per [tags\_\_glossary](../PIA/naming/docs/tags__glossary.md)), each step's timing and the failing step's reason. $fail means NN's code or setup is wrong. $no\_answer means the test couldn't reach a verdict because something outside was unavailable: a claude usage limit, a Google API quota, the network. Both are reported, but a $no\_answer is labelled as such and never reads as a code regression.

On $pass, nobody is told. On $fail, $no\_answer or an error (the driver's own inputs broken, or a crash), the driver posts one entry on the shared agent scratchpad addressed to nn-leader, naming the suite, the step, what it expected, what it saw, and the log path. nn-leader triages: fixes it, assigns it, or adds an item to user\_tasks\_\_list if only the user can act (per [user\_tasks\_\_runbook](../user_experience/docs/user_tasks__runbook.md)). The driver never alerts the user directly.

A job that silently stops running looks the same as one that always passes. So each suite also writes a last-run stamp, and the daily canary run (§5) fails if any live suite's last run is more than 8 days old.

### 4.4 Isolation

A live test must not wake a real agent, write to a real agent's state, or send the user an alert. Three things in today's tools stand in the way:

- named\_agent\_park reads its Drive IDs from one fixed file, \~/.config/nn-agents/nn-agents.json (the NN folder and the shared scratchpad). It finds the state doc by title in that folder and posts its restart-failure alert, addressed to nn-leader, on that scratchpad.
- A start writes the shared claude.json file when the agent's folder-trust or onboarding presets are missing; real agents' starts and Claude Code itself also write it.
- On macOS, a failed restart shows a notification on the user's screen.

Decision (#aspirational):

1. A test config: a second config file, nn-agents\_\_test.json, in the same folder, holding the ID of a test Drive folder and of a test scratchpad, both Drive-only. Which tools read it: named\_agent\_start reads no config file, so it needs no change. named\_agent\_park needs a --config flag, and must pass it on to its --inside-helper run, so the detached NAME-park session uses the test config too. named\_agent\_resume\_daemon already takes --config and --state-file. The test config holds: folder\_id and scratchpad\_id (the test folder and the test scratchpad); agents, mapping nn-lifecycle-trial to its github\_account and harness (claude); and resume\_daemon caps: cooldown\_seconds 0 (the default 300 s cooldown would block a wake right after a park), max\_starts\_per\_hour\_per\_agent 10, max\_starts\_per\_hour\_total 10 and max\_starts\_per\_day\_total 20. With it, the trial agent's state doc lives in the test folder, out of the NN folder and the Git export, and the helper's failure alert lands on the test scratchpad, which the driver reads and no real agent watches.
2. Test-only names ending in -trial (nn-lifecycle-trial today). They never appear in NN Agents Roster. The driver refuses any name without the suffix. The trial agent's instructions file names the test scratchpad, so its watcher and hello stay there too.
3. ned-box only. The tmux session name blocks a second session only on one machine, so a test name must run on one machine. Live suites run only on ned-box, which also rules out the macOS notification.
4. One run at a time: the driver holds a lock file, so a timer run and an on-demand run never overlap. Each run has a hard timeout of 30 minutes, and teardown runs in a finally block: whatever step fails or hangs, the driver kills tmux sessions NAME and NAME-park, so no orphaned claude session keeps spending.
5. Its own checkout: the driver tests from a dedicated checkout, \~/NN-test, which it moves to the SHA under test with git fetch and a detached checkout. It never pulls \~/NN, which live agents run their tools from.

claude.json: the write already replaces the file atomically (temporary file, then rename), so a test start can't corrupt it. After the trial agent's first start its presets exist, so later starts write nothing (named\_agent\_start --dry-run reports presets\_needed false; checked on ned-box 2026-12-08). The driver runs that dry run before each run and stops if presets are needed, so unattended runs never write the file. No lock is needed for the suite. Remaining shared state, accepted for now: the claude Google Docs account's write quota; and trial sessions showing up in the user's claude.ai Remote Control list.

The ground rules for unattended runs in [benchmark\_systems\_\_aa](../benchmark_systems/benchmark_systems__AA.md) §2 apply here too: never touch live state, cap each run's time and spend, and report rather than act.

### 4.5 Cost

Estimate, not measured: one lifecycle run starts four claude sessions (the first start, the restart on a late entry, the resume-daemon wake, and the hand-off). A start to hello cost $0.12 when nn-trial was measured on 2026-12-08. Each session here also handles one request (rewrite its state doc, run named\_agent\_park), so allow about $0.30 per session, or about $1.20 per run. The driver itself costs nothing.

At the recommended trigger (§6), about 2 runs a week from merges that touch src/nn/named\_agents/ plus 1 weekly run: about 3 runs a week, or about $0.50/day averaged over 1,000 days. Running daily instead would cost about $1.20/day. Cheaper option, recommended: run -trial sessions on Haiku by putting {"model": "haiku"} in the trial worktree's .claude/settings.local.json (gitignored). Every start reads it, including the park helper's and the resume daemon's restarts, which a --model flag on named\_agent\_start would miss; verified 2026-12-08 with claude -p (claude-haiku-5-5, $0.003). The suite tests tmux, claude start-up, the MCP connection and named\_agent\_park, not the model's judgment. agy estimates this cuts the cost 5–10×, to about $0.05/day at 3 runs a week, or about $0.15/day run daily. Measured 2026-12-08 on ned-box (first passing run, all four sessions on claude-haiku-5-5): about 1.6M cache-read, 210K cache-write and 8K output tokens, about $0.05 per run, so about $0.02/day at 3 runs a week. Whole run about 9 minutes; start to hello 6 s; park helper started 40 s after the request; session ended 20 s later; late-entry restart to hello 12 s; resume-daemon wake to hello 6 s; hand-off new session to hello 12 s.

## 5. Canary Tests (#live)

What: the NN-canary-test files (`*__canary_test.py`, defined in [NN\_glossary](../PIA/glossaries/docs/NN_glossary.md)). They check that the outside programs and APIs NN relies on still behave as NN's code expects. Plain uv run pytest skips them; the rules for writing and running them are in [python\_tooling\_\_hld](../tools/python_tooling/docs/python_tooling__HLD.md) §1–2. Live on ned-box (NN PR 59): canary\_tests\_run (src/nn/canaries/canary\_tests\_run/) runs the files in its CANARY\_TEST\_FILES daily from nn-canary-tests.timer (07:00, Persistent=true). A validation raises CanaryFailed (fail) or CanaryNoAnswer (no\_answer); pytest exits 2–5 are error. Results go to \~/.local/state/nn-tests/canaries.jsonl. All four canaries below are live (NN PRs 59–61). Two differ from the table: the claude CLI flag check appends a flag that doesn't exist and expects claude's parser to reject it first, because claude --help omits flags NN uses; the mini-agent isolation probe reads a planted sentinel file (\~/.config/nn-tests/canary-sentinel.txt) with a control file in its cwd. The Google Docs canary writes only to "NN Test — Canary Doc" (canary\_doc\_id in the test config).

First canaries to write:

| **Canary** | **Checks** | **Catches** |
| --- | --- | --- |
| claude CLI | claude --version runs; one tiny claude -p prompt answers; the start-up flags named\_agent\_start passes are still accepted. Mini-agent isolation: a mini\_agent\_start run (claude with --safe-mode and --restricted) still can't read \~/.config; about 3 s, about $0.005/day | a CLI update that renames a flag, adds a start-up screen, or loosens the mini-agent sandbox (ned-box follows claude's latest update channel) |
| GitHub | for each NN token file, gh api user returns the expected account | an expired or revoked fine-grained token, before a push fails |
| Google Docs | the nn-gdocs CLI reads, appends to, and posts an entry on a canary doc in the test folder; whoami shows each agent account; the nn-gdocs MCP server, started over stdio, answers initialize and a gdocs\_whoami call ($0/day) | an expired OAuth token, an API change |
| Live suite stamps | every live suite ran within 8 days | a live-test timer that silently stopped |

Where and when: ned-box, daily, by timer, plus on demand. They need the real credentials, which live on ned-box and must never go to a GitHub runner.

Failure: the same as live tests (§4.3): a results line every run; on $fail or $no\_answer, one scratchpad entry addressed to nn-leader. Every failure also writes an alert file to \~/.local/state/nn-tests/alerts/ on ned-box, so it is recorded even when Drive is down and the entry can't be posted. nn-leader's start-up reality check reads that folder: directly on ned-box, or from the Mac through its network mount of ned-box's home folder. This applies to live tests too.

Cost: one tiny claude -p call and one mini-agent run, estimated at $0.015 or less together; the GitHub and Google Docs checks are free. About $0.01–0.02/day.

## 6. Triggers

| **Option** | **For** | **Against** |
| --- | --- | --- |
| Timer on ned-box (systemd user timer) | No inbound access; uses the credentials already on ned-box; the same mechanism the merge job will use ([merge\_\_hld](../design_to_main/merge/docs/merge__HLD.md), §4) | Up to one polling interval late |
| On demand | Needed for debugging and before merging a lifecycle change | Depends on someone remembering |
| On merge to main, via GitHub | Runs exactly when code changes | Needs a way for GitHub to reach ned-box: a self-hosted runner or a webhook |
| Self-hosted CI runner on ned-box | Results show on the PR | nedsnodes/NN is public; GitHub advises against self-hosted runners on public repositories, because a pull request can run code on the host, here with every agent credential |

Recommendation: a systemd user timer on ned-box, plus a single on-demand command.

- Live suites: every 15 minutes the timer runs git fetch (free). If main's newest SHA hasn't been attempted and changed a file the suite watches since last\_tested\_sha (for the lifecycle suite, src/nn/named\_agents/), it runs the suite once on that SHA. Per suite it keeps last\_tested\_sha, last\_passed\_sha and last\_outcome, and it alerts once per failing SHA. A SHA is never retried by the timer, whatever its outcome, so a broken merge can't repeat a $1.20 run every 15 minutes; the weekly run or an on-demand rerun tries again. Once a week it runs every suite regardless, to catch outside changes such as a claude update.
- Canaries: once a day.
- Timer settings: ned-box already has Linger=yes for its user (verified 2026-12-08), so user timers run with nobody logged in and survive reboots. Every unit sets Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin, because user units get a minimal PATH without uv and claude. The daily and weekly timers set Persistent=true, so a run missed during a reboot happens at the next boot.
- On demand: the same entry point, run by hand with a suite name, for example before merging a lifecycle change.

NN-cost: the timer itself costs nothing to run. The spend is the runs: about $0.50/day for live suites on today's model (about $0.05/day on Haiku) and $0.01–0.02/day for canaries (§4.5, §5), against an agent running the same lifecycle trial by hand, which also spends nn-leader's tokens and attention on every run.

## 7. What Stays on the Mac

Only what needs macOS:

- The macOS notification in named\_agent\_park (osascript). Its logic is unit-tested in CI with platform set to darwin; the real notification is checked by hand on the Mac when that code changes.
- named\_agent\_start's Mac path (the Mac's tmux, claude and paths), used for Mac-only agents such as mac-manager. Checked by hand when the launcher changes, by starting a -trial agent on the Mac.
- Anything that needs a browser or a desktop app (browser work follows [browser\_use\_\_runbook](../tools/browser_use/docs/browser_use__runbook.md)).

Everything else (unit tests, live suites, canaries) runs in CI or on ned-box. This replaces the older line in [named\_agent\_lifecycle\_\_hld](../agent_systems/named_agents/docs/named_agent_lifecycle__HLD.md) that places test agents on the Mac.

## 8. Building It

1. Prerequisites in code: --config on named\_agent\_park, passed on to --inside-helper (PR [named\_agent\_park: add --config, passed on to the park helper](https://github.com/nedsnodes/NN/pull/37)); and named\_agent\_resume\_daemon merged. Unit tests cover each (CI).
2. Create the test Drive folder, the test scratchpad, nn-agents\_\_test.json, the \~/NN-test checkout and the trial worktree's Haiku setting on ned-box; the user or nn-leader records the IDs in working\_docs.
3. Write the lifecycle driver as an NN tool under src/nn/, following [tool\_writing\_\_runbook](../tools/tool_and_meta_tool_writing__AA.md): one entry point, JSON output, exit codes, a dry run.
4. Run it by hand on ned-box until it passes three times in a row; then install the timer.
5. Write the first canaries and add them to the daily timer.

## 9. Open Questions for the user

1. Name for the second system. "Live test" isn't in [NN\_glossary](../PIA/glossaries/docs/NN_glossary.md). Recommendation: "NN-live-test", meaning a test that drives NN's own tools end to end against real programs, as distinct from an NN-canary-test, which checks an outside program by itself.
2. How often to run the lifecycle suite. Recommendation: on relevant merges plus weekly, with -trial sessions on Haiku: about $0.05/day (about $0.50/day on today's model). Daily would be about $0.15/day on Haiku ($1.20/day on today's model) and would catch an outside change (such as a claude update) within a day instead of a week; the daily claude canary already covers most of that for $0.01/day.
3. Who hears about failures. Recommendation: nn-leader only, by scratchpad entry; nn-leader adds a User Tasks item when only you can act. You never get raw test alerts.
4. Whether trial sessions may appear in your claude.ai Remote Control list. Recommendation: yes; they are short-lived and named -trial. Hiding them would need a launcher option for no session name, which isn't worth it now.
