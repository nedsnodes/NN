Parent: [meta\_tools\_\_AA](../meta_tools__AA.md) · Exports To: src/nn/tools/meta\_tools/docs/meta\_tool\_plans\_\_HLD.md · Related: [meta\_tools\_\_HLD](./meta_tools__HLD.md) · Owner: meta\_tools\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T07:08Z · #last\_fast\_review: 2026-12-25T06:49Z · #last\_full\_review: pending

---

Scope: how an agent comes to use a meta-tool at the moment of need. Mining scripts and tables: \~/.local/state/nn-agents/efficiency-manager/meta-tool-plans/ on ned-box.

## 1. The Question and the Short Answer

The user's hypothesis: prime agents to write an action list before multi-step work, shaped like a small state machine, and run that list as the meta-tool. The logs support part of it.

- Supported: a plan written for one task fits better than a meta-tool built from mined chains. Chain shapes do not repeat: 6,245 occurred once, and the top 34 hold 33% of chain cost.
- Supported: for read-only steps a plan pays even when usually wrong.
- Limited: only 30% of later steps used arguments the agent already held.
- Untested by old logs: whether agents plan well. Their task lists were work queues, and thinking text is 99% redacted.
- Missing: agents do not reliably pick a saved meta-tool. With change-list-apply live, NN's agents still made 246 single Docs writes a day, 61% in bursts.
- Measured: code that starts the sequence works. Since named\_agent\_start preloads the start checks, the read-only opening fell from 4.4 turns ($0.32) to 0.1 ($0.01) a session. The net saving is smaller and not yet measured: the larger first prompt makes each later turn dearer.

So: have code start the sequences it can, teach agents one batching rule, and keep agent-written plans read-only at first. No runner exists yet (§7); §2 and §4 describe the design for when one is needed.

## 2. Plan Format

A plan is a JSON list of typed steps. A saved, tested plan is a meta-tool. Runner features: meta\_tools\_\_HLD §3; version 1 needs only typed steps, named values, guards, for-each, the error classifier, the one return shape and the trace (items 1 to 3, the for-each half of 4, 7, 9 and 10). The example writes the start checks as a plan; NN ships them as plain code.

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

Later steps read a step's output as $id. A guard stops the run and returns to the calling agent. Writes come last, each behind a guard.

## 3. When Planning Pays and How an Agent Learns It

A removed calling-agent turn is priced at $0.045 throughout: NN's measured follow-up turn on ned-box (scripts/breakeven.py).

Break-even: a read-only chain of 2 to 4 steps pays when each step goes as planned 11 to 24% of the time. A chain that writes, where a wrong step costs a $0.40 redo, needs 90%. Guarded so it stops before the write, it is back at 11 to 24%.

Three triggers, in order of trust:

1. Code starts the sequence. The start preload is the shipped case, as plain code with no runner. The agent chooses nothing. A pre-tool hook is the next best: it detects the moment, instructs the agent, and the agent corrects its action (detect, instruct, correct).
2. A prompt rule, best placed where it applies: "If you already know the next steps' arguments, send them in one turn. If they only read, send them even when unsure. Put writes last, behind a guard."
3. A saved meta-tool picked by name. Each always-loaded 100-token meta-tool line costs $0.05/day now, $0.25/day at projected volume.

Unlike Code Mode (meta\_tools\_\_HLD §6), a plan is data, not fresh JavaScript: it runs headless, is saved unchanged as a meta-tool, and can do only what its step types allow.

## 4. How a Plan Executes

The runner runs the steps in order, in one call, and stops at the first guard that fires or the first error. It returns ok with the named outputs, or a problem: {kind, step, last output, trace path}. Kinds: meta\_tools\_\_HLD §3 item 7.

- A for-each step applies the items it can and returns the rest. The calling agent continues by hand from the failed step.
- The trace marks each finished step done, so a finished write is not repeated. A write that timed out or gave no clear answer may have landed: the run stops and says so, and the calling agent checks the target before sending it again.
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

Floor: known arguments. Middle adds new ones. Ceiling adds values copied from the previous result. After an error the commonest next step occurs 10% of the time, against 29% after success.

Did agents plan? The old fleet made no TodoWrite or plan-mode calls. Its task lists were work queues: 16 tool calls per completed item, and 89% grew after the first batch. Only 75 numbered text plans (3 a day) came before the work; a named target showed up later 21% of the time against 6% by chance. Too few to settle it (plans.py).

The start preload (start\_split.py): all 48 sessions before it ran the checks by hand; the 68 after it ran none. Its own prompt tokens are not netted: the first five tool turns cost $0.41 a session after it, against $0.34 before, though sessions fell from a median of 20 tool turns to 12.

Top NN sequences after the preload, priced as the follow-up turns' cost, a ceiling (families.py, start\_writes.py, burst\_hook.py, each through after\_run.py).

| **Sequence** | **Uses/day** | **NN $/day now** | **At 5× volume** | **Old fleet $/day** |
| --- | --- | --- | --- | --- |
| Docs read-then-edit, all | 195 | 14.4 | 72 | 0.1 |
| of which: start steps (Status, watcher, hello) | 56 | 7.1 | 36 | — |
| of which: bursts of single edits | 54 | 2.8 | 14 | — |
| git-ship (PR-bound, not scaled) | 33 | 2.5 | 2.5 | 28.5 |
| branch-read | 37 | 2.4 | 12 | 45.8 |
| Docs read, then more reads | 29 | 1.8 | 9 | 0.1 |

The burst row is change-list-apply's adoption gap. 71% of bursts are two write turns, so a hook firing on the second write captures 26% of the row ($0.73/day), or 52% if agents keep the habit.

## 6. Pilot: the Start Steps in One Turn

After the preload, sessions still set Status (97%), arm the watcher (96%) and post a hello (82%) by hand, over a median of 3 turns; 18% of sessions already do it in one turn. The arguments are fixed, code knows the moment, and no runner is needed.

Benefit: about $2.1 to $10.7/day (60% capture of 1.4 removed turns at $0.045, at 56 to 280 starts a day) · Cost: about $0.2 to $0.7/day (about 10 lines at $0.005 per line per day; a failed write redone in one turn, 5% of starts) · Ratio: about 10 to 15.

By the 2-condition guard rule (the failure has happened or is predictable, and its harm outweighs the guard's complexity; tool\_and\_meta\_tool\_writing\_\_AA §6):

- Decline (#not\_worth\_checking): a check that all three steps ran. Each write returns its own error in the same turn. A missed error costs one $0.045 turn: at 1% of 56 to 280 starts a day, $25 to $126 over 1,000 days, against $100 for 20 lines, so it pays only at the top of that range.
- Guard, if code posts the hello: never before the identity check passes. Posting from the wrong account needs the user's approval, so code must never do it by accident; the guard is 2 lines.

A/B (src/nn/operations/efficiency/ab\_benchmark\_run.py), fresh starts: arm A today; arm B one line in the first prompt, "do the start steps in one turn"; arm C named\_agent\_start sets Status and posts the hello in code. Measure cost and turns to the first task action. Promotion bar: cost 25% below arm A, no lost step, cost-benefit ratio at least 3.

Next, the change-list hook: $0.7 to $1.5/day now against about $0.6/day (60 lines, false fires).

## 7. What Not to Build

- No runner yet: no measured sequence needs one.
- No plan compiler and no standing trace miner.
- Version 1 has none of these: parallel steps, until-loops, retries, a plan approval step.
- No meta-tool for exploration, or for writes without a guard.

## 8. Open Questions for the User

1. Run the prompt-rule arm before any runner? Recommend yes; it costs about $0.05/day.
2. meta\_tools\_\_HLD §1 prices a turn at $0.127 to $0.158; ned-box data gives $0.045. Recommend pricing both the Mac and ned-box with one script.
3. Add the change-list hook now? Its ratio reaches 3 only at projected volume. Recommend after the pilot.
