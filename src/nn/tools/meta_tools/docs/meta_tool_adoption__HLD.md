Parent: [meta\_tools\_\_AA](../meta_tools__AA.md) · Exports To: src/nn/tools/meta\_tools/docs/meta\_tool\_adoption\_\_HLD.md · Related: [meta\_tools\_\_HLD](./meta_tools__HLD.md) · Owner: meta\_tools\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T10:31Z · #last\_fast\_review: 2026-12-26T10:31Z · #last\_full\_review: 2026-12-26T04:39Z

---

Scope: how an agent comes to use a meta-tool at the moment of need: from a plan it writes, from code or a hook, or by picking a saved one. Section 9 compares an interpreter for agents' own plans with Claude Code's Code Mode. Candidates to build are in [meta\_tools\_\_HLD](./meta_tools__HLD.md) §4. Mining scripts and tables: \~/.local/state/nn-agents/efficiency\_manager/meta-tool-plans/ on ned-box, not in the repo. Script names below, such as scripts/chains.py, are in that folder.

## 1. The Question and the Short Answer

The user's hypothesis: prime agents to write an action list before multi-step work, shaped like a small state machine, and run that list as the meta-tool. The logs support part of it.

- Supported: meta-tools built from mined chains fit badly. Most chain shapes don't repeat: 6,245 occurred only once, and the 34 costliest hold 33% of chain cost. So a plan written for one task should fit better, but the logs can't show that (see Untested, below).
- Supported: for read-only steps a plan pays even when usually wrong.
- Limited: only 30% of later steps used arguments the agent already held.
- Untested by old logs: whether agents plan well. Their task lists were work queues, and thinking text is 99% redacted.
- Missing: agents do not reliably pick a saved meta-tool. With change-list-apply live, NN's agents still made 246 single Docs writes a day, 61% in bursts.
- Measured: code that starts the sequence works. Since named\_agent\_start preloads the start checks, the read-only opening fell from 4.4 turns ($0.32) to 0.1 ($0.01) a session. (Opening turns cost about $0.07 each, more than the $0.045 follow-up turn of §3.) The net saving is smaller and not yet measured: the larger first prompt makes each later turn dearer.

So: have code start the sequences it can, and keep agent-written plans read-only at first. A saved, tested meta-tool may write; a plan an agent has just written may not. A command step can run anything, so the runner must enforce this with a list of the commands and tools that only read, and refuse any other step in such a plan, including a mini-agent step that has other tools. No runner exists yet (§7); §2 and §4 describe the design for when one is needed.

## 2. Plan Format

A plan is a JSON list of typed steps. A saved, tested plan is a meta-tool. Runner features: [meta\_tools\_\_HLD](./meta_tools__HLD.md) §3; version 1 needs only typed steps, named values, guards, for-each, the error classifier, the one return shape and the trace (items 1 to 3, the for-each half of 4, 7, 9 and 10). The example writes the start checks as a plan; NN ships them as plain code.

`{"meta_tool": "named-agent-start-checks",`

`"inputs": ["agent", "gh_login", "agents_folder"],`

`"steps": [`

`{"id": "gh", "command": "gh api user --jq .login",`

`"guard": {"unless_equals": "$gh_login", "return": "wrong_account"}},`

`{"id": "folder", "tool": "nn-gdocs list-folder $agents_folder"},`

`{"id": "state", "tool": "nn-gdocs read $folder[title=$agent].id"},`

`{"id": "prs", "for_each": ["nedsnodes/NN", "nedsnodes/nn-gdocs"],`

`"command": "gh pr list --repo $item"},`

`{"id": "brief", "mini_agent": "List what $agent must act on.",`

`"reads": ["state", "prs"]}],`

`"return": ["gh", "brief"]}`

Later steps read a step's output as $id. A guard checks its own step's result before the next step starts. If it fires, no later step runs, and the calling agent gets a problem of kind guard, with the guard's return word as its last output: here, a wrong GitHub login returns wrong\_account before anything else runs. Writes come last, each right after a guarded step that checks it is safe to make. The example has no write.

## 3. When Planning Pays and How an Agent Learns It

A removed calling-agent turn is priced at $0.045 throughout: NN's follow-up turn on ned-box, measured on 2026-12-10 (scripts/breakeven.py). The same kind of figure was $0.068 on 2026-12-26, so today a chain pays a little sooner than this section says. A follow-up turn is any turn of a chain after its first.

Break-even: a read-only chain pays when each step goes as planned at least 11% of the time for 2 steps, 18% for 3 and 24% for 4. (The saving is $0.045 for each turn removed; the cost is $0.0005 of output for each planned step and $0.0046 for each planned step that never runs.) A chain that writes, where a wrong step costs a $0.40 redo, needs 90%. Guarded so it stops before the write, it is back at the read-only figures.

Four triggers, in order of trust:

1. Code starts the sequence. The start preload (named\_agent\_start runs an agent's start-up reads before its session begins) is the shipped case, as plain code with no runner. The agent chooses nothing.
2. A pre-tool hook. It detects the moment, instructs the agent, and the agent corrects its action (detect, instruct, correct).
3. A prompt rule, best placed where it applies: "If you already know the next steps' arguments, send them in one turn. If they only read, send them even when unsure. Put a write in the same turn only if none of the reads could change it." This is about ordinary tool calls, not plans.
4. A saved meta-tool picked by name. Each always-loaded 100-token meta-tool line costs $0.05/day now, $0.25/day at projected volume (5 times the spend measured in §5).

Unlike Code Mode ([meta\_tools\_\_HLD](./meta_tools__HLD.md) §6), a plan is data, not fresh JavaScript: it runs headless, is saved unchanged as a meta-tool, and can do only what its step types allow.

## 4. How a Plan Executes

The runner runs the steps in order, in one call, and stops at the first guard that fires or the first error (a for-each step first tries all its items). It returns ok with the named outputs, or a problem: {kind, step, last output, trace path}. Kinds: [meta\_tools\_\_HLD](./meta_tools__HLD.md) §3 item 7.

- A for-each step goes on past an item that fails, unless the item is a write that may have landed: that stops the run at once. When all its items have been tried, any failure stops the run, and the problem lists the failed items. The calling agent continues by hand from there.
- The trace marks each finished step done, and each finished item of a for-each step, so a finished write is not repeated. A write that timed out or gave no clear answer may have landed: the run stops and says so, and the calling agent checks the target before sending it again.
- Every step passes the same pre-tool hooks as a direct call. A blocked step stops the run and returns a problem of kind denied.

## 5. What the Mining Found

Method: one pass over 40,898 old-fleet transcripts (2026-11-08 to 12-09, $1,388/day), keeping labels only (scripts/extract\_fine.py). NN figures come from 177 ned-box named-agent transcripts over 2 days ($150/day), so they are directional only. A chain is a run of tool turns whose follow-up turns emit at most 400 output tokens. Scripts, by row: tokens.py; chains.py (four rows); breakeven.py; sequences.py.

| **Measurement** | **Old fleet** | **NN** |
| --- | --- | --- |
| Total tokens | 76.9 billion | 0.75 billion |
| Chains of 2 steps | 56% | 56% |
| Chain matches the commonest sequence for its first step | 17 to 21%; 0% at 4+ steps | too few |
| Chain fits a small machine (top 3 followers per step) | 27 to 37% | too few |
| Later steps: arguments known; from a result; new | 30%; 34%; 36% | 24%; 35%; 41% |
| Spend a step-1 plan could save: floor, middle, ceiling | 3.7%, 10.5%, 16.2% | 4.2%, 13.2%, 18.5% |
| Distinct chain shapes seen once; share held by top 34 | 6,245; 33% | — |

Floor: known arguments. Middle adds new ones: arguments that appear in no earlier result, so the agent made them up as it went and might not have known them at step 1. That makes the middle figure optimistic. Ceiling adds values copied from the previous result. After an error the commonest next step occurs 10% of the time, against 29% after success.

Did agents plan? The old fleet made no TodoWrite or plan-mode calls. Its task lists were work queues: 16 tool calls per completed item, and 89% grew after the first batch. Only 75 numbered text plans (3 a day) came before the work; a file or other name that the plan mentioned showed up in a later call 21% of the time against 6% by chance. Too few to settle it (plans.py).

The start preload (start\_split.py): all 48 sessions before it ran the checks by hand; the 68 after it ran none. Its own prompt tokens are not netted: the first five tool turns cost $0.41 a session after it, against $0.34 before, though sessions fell from a median of 20 tool turns to 12.

Top NN sequences after the preload, priced as the follow-up turns' cost, a ceiling (families.py, start\_writes.py, burst\_hook.py, each through after\_run.py).

| **Sequence** | **Uses/day** | **NN $/day now** | **At 5× volume** | **Old fleet $/day** |
| --- | --- | --- | --- | --- |
| Docs read-then-edit, all | 195 | 14.4 | 72 | 0.1 |
| of which: start steps (Status, watcher, hello; the last two since dropped) | 56 | 7.1 | 36 | — |
| of which: bursts of single edits | 54 | 2.8 | 14 | — |
| git-ship (PR-bound, not scaled) | 33 | 2.5 | 2.5 | 28.5 |
| branch-read | 37 | 2.4 | 12 | 45.8 |
| Docs read, then more reads | 29 | 1.8 | 9 | 0.1 |

A burst is two or more single-change Docs writes, at most 6 tool turns apart, with no human prompt between them. The burst row is change-list-apply's adoption gap. 71% of bursts are two write turns, so a hook firing on the second write captures 26% of the row ($0.73/day), or 52% if agents keep the habit.

## 6. Next Candidate: the Change-List Hook (Not Worth Building Yet)

The first pilot planned here is withdrawn and was never run. It would have joined three start steps (set Status, arm the watcher, post a hello) into one turn. Named agents no longer run a watcher or post a hello, so only Status is left: one write, with nothing to join it to. The start-steps row in §5 is from before that change.

The next candidate is a pre-tool hook that names change-list-apply when an agent makes its second single Docs write in a burst. Benefit: $0.7 to $1.5/day now · Cost: about $0.6/day (60 lines, false fires) · Ratio: about 1 to 2.5 now, and at least 3 only at projected volume. It isn't built. The same script (burst\_hook.py) on ned-box's sessions of 2026-12-21 to 12-26 gives $0.51 to $0.72/day, although NN's spend had more than doubled, so the ratio is still about 1.

## 7. What Not to Build

- No runner yet: no measured sequence needs one. One is needed when a meta-tool worth building can't be written as a short Python program, as today's are, or when agents are to run plans that they write themselves.
- No plan compiler and no standing trace miner.
- Version 1 has none of these: parallel steps, until-loops, retries, a plan approval step.
- No meta-tool for exploration, or for writes without a guard.

## 8. Open Questions for the User

- Try the batching rule of §3 (trigger 3, a sentence in agents' prompts)? Recommend no: a close variant of it saved nothing when tested on 2026-12-26 (section 9).
- Price a turn on the Mac too? ned-box is measured ([meta\_tools\_\_HLD](./meta_tools__HLD.md) §1). Recommend doing it when the Mac's share of the work grows.
- Add the change-list hook now? Recommend no: its saving hasn't grown with NN's spend (§6). Look again if single Docs edits become much more common.
- Use Code Mode for real agents? Not possible for named agents while it can't be used with Remote Control (section 9).

## 9. A Read-Only Interpreter, Compared with Code Mode (Nothing Built)

The idea (the user, 2026-12-25): an agent that knows it will call several tools works out the sequence and hands it over as one meta-tool. An interpreter, which is the runner of [meta\_tools\_\_HLD](./meta_tools__HLD.md) §3 used for agents' own plans, runs the sequence. A compiler turns it into a saved meta-tool for the next time: "it makes huge sense for things that are done repeatedly, because then it's all ready to roll."

Recommendation: don't build an interpreter or a compiler now. NN's named agents can't use Code Mode, and one more instruction to join steps saved nothing in a test. Agents already do well with ordinary calls and shell commands.

Why not build now (ned-box's NN sessions, 2026-12-21 to 12-26):

- Agents already have an interpreter: the shell. They run about 3,100 commands a day that hold three or more steps, 1,100 of them with no sign of a write.
- Those commands hardly ever repeat. With names, numbers and quoted text taken out, only 1% have a shape that came up five times or more. So a compiler would find little to save. When a job does come back, someone writes a tool for it by hand, as today.
- What is left is small. Runs of short tool turns cost $18.90 a day, 5.4% of the spend. An agent could have planned 24% to 57% of that from its first step, which is $4.50 to $10.80 a day at most, or 1.3% to 3.1% of the spend (families.py, the plan floor and middle of §5). In §5's sample of early December those two were 4.2% and 13.2%. An interpreter of 400 lines with its tests would cost about $2 a day to keep, before any failures.

How the three compare:

- Shell command, as today: nothing to build, runs everywhere, and NN's hooks check it. It can call nn-gdocs, gh and git, but not tools that exist only as MCP tools or inside Claude Code. Nothing makes it read-only.
- Code Mode: nothing to build. The agent writes JavaScript that calls its tools, MCP tools included, and gets back only what the code returns. Hooks and permission rules still apply to each call under the tool's usual name. It is experimental, off by default and may be removed. A session with it on can't use Remote Control, which named\_agent\_start switches on for every named agent. It works only in an interactive terminal session, and a session started with it can't be resumed without it. Its page describes no read-only mode, and says nothing about saving code for later ([Code Mode](https://code.claude.com/docs/en/code-mode), read 2026-12-26).
- NN's own interpreter: runs a plan (§2) in any session, headless ones included. It can enforce read-only, keep a trace, and save a plan unchanged. NN would have to write and maintain it.

The test (2026-12-26, approved by nn-leader, $8.54):

- Two arms: ordinary tool calls, and the same with one added instruction, to put read-only steps whose inputs are known into one shell command. Code Mode was left out, because of Remote Control.
- Eight read-only look-up jobs, such as finding what became of a pull request, each run twice in each arm. Every run was a fork of one Opus session that held 200K tokens of NN's docs.
- The jobs, the facts that each answer had to hold and the pass mark (at least 25% cheaper, with no more facts missing) were fixed before the first run.
- Result: it doesn't pass. With the instruction the eight jobs cost 20% more ($1.86 against $1.55; 90% interval 12% to 32% more). No answer in either arm missed a fact.
- Part of that loss came from the test: its read-only filter refused more of the long joined commands, which real agents wouldn't meet. Without the turns that held a refused call, the arms cost the same (2% more; 3% less to 8% more).
- Why nothing was saved: agents already finished these jobs in 2 to 6 turns, joining the steps they could. Limits: look-up jobs only, and one model. Scripts and results: \~/.local/state/nn-agents/meta\_tools\_manager/code\_mode\_test/ on ned-box.

When to look again: if Code Mode comes to work with Remote Control, or if agents come to run long read-only sequences that a shell command can't hold.

If it is built, a list of allowed command names isn't enough to keep it read-only: sed, find and git can all write. So shell steps would run in a sandbox (bwrap) with every folder read-only and no network. Steps that need the network would be a short list of fixed read commands, such as nn-gdocs read and gh pr view, whose arguments the interpreter fills in itself. identity\_and\_security\_manager must approve this before any use.
