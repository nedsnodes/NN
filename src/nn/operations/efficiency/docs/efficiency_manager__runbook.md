Owner: efficiency_manager

Parent: [efficiency\_\_AA](../efficiency__AA.md)

Read to use: [efficiency\_\_AA](../efficiency__AA.md)

Read to change: [efficiency\_\_contract](./efficiency__contract.md) (what the tools promise) · program\_run\_log\_\_HLD (Drive only)

---

# What efficiency\_manager Does Each Day and Each Week

For efficiency\_manager (each Monday sections 1 and 2, and the check in section 6), and for whoever changes the tools that measure cost.

## 1. Read the Weekly Summary of Uses

skill\_mini\_agent\_doc\_use\_summary sums up each week how agents used `NN`'s skills, mini-agents, subagents and docs. [efficiency\_\_AA](../efficiency__AA.md), section 12, says what it doesn't cover and where the records are.

The job nn-use-summary writes the summary on Mondays at 06:30 Pacific time, and sends efficiency\_manager its main points. The whole summary is on ned-box, in \~/.local/state/NN\_logs/operations/skill\_mini\_agent\_doc\_uses/, in a file named for the first day of the week and the day after its last, such as 2026-12-21\_to\_2026-12-28.json: take the parts you need from its field summary. To sum up other days, run uv run python -m nn.operations.efficiency.skill\_mini\_agent\_doc\_use\_summary with --since and --until, the day after the last one.

Done when you have read it and decided:

- What to make shorter or load less often: tokens\_each (the mean of one use), uses, price and later\_price (both sums over all uses) show what costs most.
- Whether a skill, page or hook brings agents to a skill or doc: led\_by and turn\_started\_by. agent\_instructions\_manager uses these to improve the skills' descriptions.
- Which mini-agents to make faster, or to look at because they fail: median\_seconds, price and states.
- What to ask an owner about: no\_use\_found and last\_use. Seldom used isn't useless, and a use can be missing, so it is a question and no reason to trash anything.
- Whom to ask what a use was for: used\_by, sessions and agents.

The summary's dollars are list prices, not money paid ([efficiency\_\_AA](../efficiency__AA.md), Notes).

## 2. Settle the Issues, and Send the Weekly Text

efficiency\_issue\_report sends efficiency\_manager each day only the issues that are new or clearly worse, and on Mondays all open ones. efficiency\_manager gives each one a state with uv run python -m nn.operations.efficiency.efficiency\_issue\_report --set ISSUE STATE --reason REASON. ISSUE is written as in the message. STATE is fixed, without --reason; in\_work, once its owner or efficiency\_manager works on it, with its row in agent\_tasks\_\_list (Drive only) as the REASON; or accepted, if it stays as it is, with why. An issue is settled once it is fixed or accepted. On other days than Monday, efficiency\_manager sends nn-leader only what the `user` would want to know at once.

Every Monday efficiency\_manager sends nn-leader one text for the `user`, of at most ten lines, made from the list of issues, the summary of section 1 and program\_run\_summary:

- What was changed because of the logs since the last text, and what efficiency\_manager proposes to change, marked as a proposal. This matters most, so look for it first. In a week with neither, send no text.
- What took the most time or tokens, and what changed since the week before.
- What no use was found of, and what its owner says about whether it is still needed.
- What failed often.
- Not for the text: its first sources come from three jobs of Monday morning: nn-program-run-summary (06:00 Pacific time), nn-use-summary (06:30) and nn-efficiency-issue-report (07:00). If one has sent nothing by 07:10, see why with journalctl --user -u JOB on ned-box, have the cause fixed, and run it again with systemctl --user start JOB. One exception: if nn-program-run-summary ended with partly\_sent, another run sends nothing, so read the summary file that its journal names. The issue report rightly sends nothing, and ends without an error, if no issue is open and none is new. If a source is still missing at the end of the day, send the text without it, and say in it what is missing.
- Whether `NN` gets cheaper: \~/.local/state/NN\_logs/operations/cost\_per\_merged\_lines/days.jsonl on ned-box has a line for each day with the dollars for each 100 merged lines and for each pull request, without the dollars of most studies ([efficiency\_\_contract](./efficiency__contract.md), section 8). Compare the last three days, as one group, with the three before the last text, because one day is noisy, and changes such as renames add lines that cost little.

## 3. Where the Numbers Come From (Verified 2026-12-08)

For whoever changes a program that reads the logs.

| **Harness** | **Source** | **Fields** |
| --- | --- | --- |
| Claude Code | Session transcript JSONL under \~/.claude/projects/ | Each assistant message's usage: input\_tokens, cache\_creation\_input\_tokens, cache\_read\_input\_tokens, output\_tokens. Lines with the same message id repeat one usage: count only the last. Context filled = the sum of the three input fields on the last call. If its usage has iterations, take the last one of type message for this, because usage adds up all requests of that type. Requests of type advisor\_message are only in iterations, so add their tokens to what the call used. Dollars of a session with its subagents: add up price\_turn (src/nn/common/claude\_api\_price\_\_common.py) over its requests in SESSION-ID.jsonl and SESSION-ID/subagents/\*\*/agent-\*.jsonl, each message id once over all these files. price\_turn already includes the requests of type advisor\_message. Mini-agents, such as cold reads, aren't in there: add cost\_usd of the lines with SESSION-ID in the field session, in \~/.local/state/NN\_logs/agent\_systems/mini\_agent\_runs/. In what claude -p --output-format json prints, usage has the totals, but its iterations only the last request: take the advisor\_message tokens and the context at the start (filled\_start) from the transcript, with read\_claude\_transcript\_usage (claude\_transcript\_usage\_read.py) |
| Codex | Session rollout JSONL under \~/.codex/sessions/ | token\_count events: last\_token\_usage (input, cached input, output, reasoning) and model\_context\_window. Context filled = the last response's input\_tokens, which already include cached input |
| agy | \~/.gemini/antigravity/brain/\<conv-id\>/.system\_generated/logs/transcript.jsonl (interactive) and agy --output-format stream-json (headless) | transcript.jsonl PLANNER\_RESPONSE events: model, input\_tokens (UNCACHED ONLY), cache\_read\_tokens, output\_tokens; stream-json result.usage adds thinking\_tokens and duration\_seconds. Context filled = input\_tokens + cache\_read\_tokens on the last step. |

## 4. Still to Measure

- Warm-start choices per harness (system-prompt file, fork, stateless).
- How long an idea waits before its author starts on it, and how long test writing takes by itself.

## 5. Scripts Kept on ned-box

- The critical path from design to main ([efficiency\_\_AA](../efficiency__AA.md), section 11): \~/.local/state/nn-agents/efficiency\_manager/critical-path-2026-12-25/

## 6. Keep the Limits on Session Length Right

When to read this: every Monday, for the check; the rest when it says DUE. Who does it: efficiency\_manager. Done when: nn-leader has the result, any changed limit is live in \~/NN on ned-box, and the check has then been run with --round\_done (earlier, it would report your own change).

The question is at how many tokens of context a session should hand off or be compacted. Quality decides, and no saving pays for more forgotten details. Cost decides only between limits whose quality the round shows no clear difference in.

- Check every Monday, at no cost: in \~/.local/state/nn-agents/efficiency\_manager/session-length on ned-box, run uv run --project \~/NN python due.py. It says DUE, and why, when one of these has changed since the last round: the model that most sessions use, our file of Claude prices, the hand-off reminder, the program that passes on the session handoff note (named\_agent\_session\_handoff\_note.py), the compaction setting, or the median size of a session's first request by more than 25%. It also says DUE after 2,000 new sessions of over 200,000 tokens, about two weeks at the pace of December 2026.
- If only the wording or the layout of a hand-off file or of the price file changed, no round is needed: run uv run --project \~/NN python due.py --round\_done.
- Otherwise wait until about 60 sessions that started after the change have handed off, then run SINCE=TIME ./round.sh in the same folder. TIME is the moment of the latest such change in UTC, such as 2027-01-12T00:00. If the check says DUE only for the number of sessions or the size of the first request, nothing changed at one moment: then don't wait, and take the time in last\_round.json as TIME. A round's budget is $200. round.sh stops after six sessions if it would cost over $180. Six sessions are no result, so run SINCE=TIME SAMPLE=40 ./round.sh, or fewer: the number of sessions read after a hand-off, and as many that went on (60 is the default).
- size.txt then has the price per useful request at each size, for managers, coders, test\_managers and test\_coders; quality.txt the confirmed lost details, their causes and other mistakes per 60 requests, after a hand-off and in sessions that went on. Check the serious ones by hand with show.py.
- Change a limit yourself if the evidence is clear and no trial in agent\_tasks\_\_list (Drive only) is disturbed, and tell nn-leader in a line. In src/nn/agent\_systems/named\_agents, they are HANDOFF\_THRESHOLD in named\_agent\_context\_handoff\_hook.py, and AUTOCOMPACT\_WINDOW\_TOKENS in named\_agent\_start\_inside\_tmux.py. One exception: if the limit with the better quality costs over 10% more, ask nn-leader, who then decides. Send the most frequent causes of lost details to whoever can remove them; for hand-offs that is agent\_systems\_manager.
- The first round, of 2026-12-29, is in handoff-size-2026-12-29 and handoff-quality-2026-12-29, in \~/.local/state/nn-agents/efficiency\_manager. Their NOTES.md files have the results.
