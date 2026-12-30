Owner: efficiency_manager

Parent: [efficiency\_\_AA](../efficiency__AA.md)

Read to use: [efficiency\_\_AA](../efficiency__AA.md)

Read to change: [efficiency\_\_contract](./efficiency__contract.md) (what the tools promise) · program\_run\_log\_\_HLD (Drive only)

---

# What efficiency\_manager Does Each Day and Each Week

For efficiency\_manager, and for whoever changes the tools that measure cost. An agent that wants to spend less, or to compare two ways of working, reads [efficiency\_\_AA](../efficiency__AA.md).

## 1. Read the Weekly Summary of Uses

skill\_mini\_agent\_doc\_use\_summary sums up each week how agents used `NN`'s skills, mini-agents, subagents and docs. [efficiency\_\_AA](../efficiency__AA.md), section 12, says what it doesn't cover and where the records are.

The job nn-use-summary writes the summary on Mondays at 06:30 Pacific time, and sends efficiency\_manager its main points. The whole summary is on ned-box, in \~/.local/state/NN\_logs/operations/skill\_mini\_agent\_doc\_uses/, in a file named for the first day of the week and the day after its last, such as 2026-12-21\_to\_2026-12-28.json. It is long, so take the parts you need from its field summary with a short script. To sum up other days, run uv run python -m nn.operations.efficiency.skill\_mini\_agent\_doc\_use\_summary with --since and --until.

Read it to decide:

- What to make shorter or load less often: tokens\_each (the mean of one use), uses, price and later\_price (both sums over all uses) show what costs most.
- Whether a skill, page or hook brings agents to a skill or doc: led\_by and turn\_started\_by. agent\_instructions\_manager uses these to improve the skills' descriptions.
- Which mini-agents to make faster, or to look at because they fail: median\_seconds, price and states.
- What to ask an owner about: no\_use\_found and last\_use. Seldom used isn't useless, and a use can be missing, so it is a question and no reason to trash anything.
- Whom to ask what a use was for: used\_by, sessions and agents.

The summary's dollars are list prices, not money paid ([efficiency\_\_AA](../efficiency__AA.md), Notes).

## 2. Settle the Issues, and Send the Weekly Text

efficiency\_issue\_report sends efficiency\_manager each day only the issues that are new or clearly worse, and on Mondays all open ones. efficiency\_manager gives each one a state with uv run python -m nn.operations.efficiency.efficiency\_issue\_report --set ISSUE STATE --reason REASON. STATE is fixed; in\_work, once its owner or efficiency\_manager works on it, with the task row as the --reason; or accepted, with why. An issue in work isn't settled until it is fixed or accepted. On other days than Monday, nn-leader gets only what the `user` would want to know at once.

Every Monday efficiency\_manager sends nn-leader one text for the `user`, of at most ten lines, made from the list of issues, the summary of section 1 and program\_run\_summary:

- What was changed because of the logs since the last text, and what efficiency\_manager proposes to change, marked as a proposal. This matters most, so look for it first. In a week with neither, send no text.
- What took the most time or tokens, and what changed since the week before.
- What no use was found of, and what its owner says about whether it is still needed.
- What failed often.
- The three sources come from three jobs of Monday morning: nn-program-run-summary (06:00 Pacific time), nn-use-summary (06:30) and nn-efficiency-issue-report (07:00). If one has sent nothing by 07:10, see why with journalctl --user -u JOB on ned-box, have the cause fixed, and run it again with systemctl --user start JOB. One exception: if nn-program-run-summary ended with partly\_sent, another run sends nothing, so read the summary file that its journal names. The issue report sends nothing if no issue is open and none is new. If a source is still missing at the end of the day, send the text without it, and say in it what is missing.

## 3. Where the Numbers Come From (Verified 2026-12-08)

For whoever changes a program that reads the logs.

| **Harness** | **Source** | **Fields** |
| --- | --- | --- |
| Claude Code | Session transcript JSONL under \~/.claude/projects/ | Each assistant message's usage: input\_tokens, cache\_creation\_input\_tokens, cache\_read\_input\_tokens, output\_tokens. Context filled = the sum of the three input fields on the last call |
| Codex | Session rollout JSONL under \~/.codex/sessions/ | token\_count events: last\_token\_usage (input, cached input, output, reasoning) and model\_context\_window. Context filled = the last response's input\_tokens, which already include cached input |
| agy | \~/.gemini/antigravity/brain/\<conv-id\>/.system\_generated/logs/transcript.jsonl (interactive) and agy --output-format stream-json (headless) | transcript.jsonl PLANNER\_RESPONSE events: model, input\_tokens (UNCACHED ONLY), cache\_read\_tokens, output\_tokens; stream-json result.usage adds thinking\_tokens and duration\_seconds. Context filled = input\_tokens + cache\_read\_tokens on the last step (verified 2026-12-08: step 1 baseline = 14,966 tok; step 2767 = 5,073 uncached + 396,212 cached = 401,285 tok). |

## 4. Still to Measure

- Warm-start choices per harness (system-prompt file, fork, stateless).
- Advisor consults (/advisor-consult) and cold-read tiers.
- How long an idea waits before its author starts on it, and how long test writing takes by itself.

## 5. Scripts Kept on ned-box

- The critical path from design to main ([efficiency\_\_AA](../efficiency__AA.md), section 11): \~/.local/state/nn-agents/efficiency\_manager/critical-path-2026-12-25/

## 6. Keep the Limits on Session Length Right

When to read this: when the check below says DUE. Who does it: efficiency\_manager. Done when: nn-leader has the result, and the check has been run with --round\_done.

The question is at how many tokens of context a session should hand off or be compacted. Quality decides, and no saving pays for more forgotten details. Cost decides only between limits of equal quality.

- Check every Monday, at no cost: in \~/.local/state/nn-agents/efficiency\_manager/session-length on ned-box, run uv run --project \~/NN python due.py. It says DUE, and why, when one of these has changed since the last round: the model that most sessions use, our file of Claude prices, the hand-off reminder, the program that writes the hand-off note, the compaction setting, or the median size of a session's first request by more than 25%. It also says DUE after 2,000 new sessions of over 200,000 tokens, about two weeks at the pace of December 2026.
- If only the wording or the layout of a hand-off file or of the price file changed, no round is needed: run uv run --project \~/NN python due.py --round\_done.
- Otherwise wait until about 60 sessions that started after the change have handed off, then run SINCE=TIME ./round.sh in the same folder. TIME is the moment of the change in UTC, such as 2027-01-12T00:00. If the check says DUE only for the number of sessions or the size of the first request, nothing changed at one moment: then don't wait, and take the time in last\_round.json as TIME. A round may cost $200. round.sh stops after six sessions if it would cost over $180. Six sessions are no result, so run it again with SAMPLE=40 in front, or fewer (60 is the default), which takes that many sessions into each of the two groups.
- size.txt then has the price per useful request at each size, for managers, coders, test\_managers and test\_coders. quality.txt has the confirmed lost details and other mistakes per 60 requests, after a hand-off and in sessions that went on, and what lost each detail. Check the serious ones by hand with show.py.
- Change a limit yourself if the evidence is clear and no trial is disturbed, and tell nn-leader in a line. One exception: if the limit with the better quality costs over 10% more, ask nn-leader before you change it. Send the most frequent causes of lost details to whoever can remove them; for hand-offs that is agent\_systems\_manager.
- The first round, of 2026-12-29, is in the folders handoff-size-2026-12-29 and handoff-quality-2026-12-29 beside it. Their NOTES.md files have the results.
