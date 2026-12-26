Parent: [documentation\_\_AA](../../documentation__AA.md) · Exports To: src/nn/PIA/prose\_info/documentation\_expert/docs/documentation\_expert\_\_HLD.md · Owner: prose\_info\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T10:36Z · #last\_fast\_review: 2026-12-26T10:36Z · #last\_full\_review: 2026-12-26T10:36Z

Related: [mini\_agents\_\_HLD](../../../../agent_systems/mini_agents/docs/mini_agents__HLD.md) · [benchmark\_systems\_\_AA](../../../../benchmark_systems/benchmark_systems__AA.md)

---

## 1. Purpose

This page designs documentation-expert: a headless expert that has read every NN doc exported to Git and answers other agents' questions about them, so an agent asks one question instead of searching the docs itself. It covers what the expert reads, how a question is answered, how the expert stays current, what an answer costs, and how the same design serves other subsystem experts. It does not cover the docs themselves ([documentation\_\_AA](../../documentation__AA.md)) or how agents decide when to ask (the AGENTS.md router line, section 9).

The user, 2026-12-08: the expert "reads all the docs and keeps reading them as they come in"; "it's basically a big cache"; it reads "the \[Markdown\] files on main and not the gdocs", which is "a lot more token efficient and faster"; and agents "essentially call it and it responds".

Built and running on ned-box since 2026-12-08: documentation\_expert\_ask, documentation\_expert\_refresh (NN PR 55) and the 10-minute user timer nn-documentation-expert-refresh.timer, now on Opus 5.6. Unless a number in sections 3 to 7 has its own date or is called an estimate, it was measured on ned-box that day.

## 2. Components

| **Component** | **What it is** |
| --- | --- |
| Corpus | The files the expert reads: AGENTS.md, README.md and every exported doc on origin/main (the docs that docs\_export's manifest lists) |
| Corpus snapshot | A copy of the corpus at one commit, in the expert's home folder on ned-box (\~/.local/state/nn-agents/documentation-expert/), so every citation can be checked against the exact text the expert read |
| Warm session | A Claude Code session whose first turn holds the whole corpus. It is never asked a question itself; every question runs in a fork of it |
| documentation\_expert\_ask | The NN tool an agent runs with one question. It forks the warm session, checks the answer, and prints one JSON result |
| documentation\_expert\_refresh | The NN tool that brings the warm session up to the latest origin/main, by a diff refresh or a rebuild |
| documentation\_expert\_check | The NN tool that asks a fork of the warm session what is wrong in the docs that changed, and posts its findings as comments (section 11) |
| Expert state file | state.json in the home folder: the warm session ID, its corpus commit, its model, its context size, and the text it has read but no longer holds as current |

## 3. The Corpus and the Warm Session

The corpus (section 2) is read as exported to Git, not from the Google Docs. The export is plain Markdown, has no suggestion markup, and needs no Docs login. The export lags the Drive until the next docs export, and the expert lags longer if its refreshes fail. Every answer names the commit it comes from. It hasn't read docs that stay in Drive, such as handoffs, so not\_in\_docs doesn't mean that no Drive doc has the answer.

Measured on 2026-12-08: 46 files and 470,000 characters, which is 184,000 tokens (the escaped Markdown tables come to about 2.5 characters per token, so a word count underestimates the tokens by half).

A rebuild (documentation\_expert\_refresh --rebuild) makes a fresh warm session in one claude -p call:

- The prompt is the whole corpus, each file under a "===== FILE: PATH =====" line, and an instruction to answer "ready" in the schema of section 5, with kind answered and no citations.
- \--system-prompt gives the expert's fixed brief (answer only from the corpus, cite file and section, say when the corpus does not answer or disagrees with itself). Claude Code's default system prompt and the user's settings are left out (--setting-sources ""), and the expert has no tools (--tools ""): everything it needs is already in its context, and an expert with no tools cannot act on anything.
- \--json-schema is the answer schema of section 5. The warm session must use the same tools, system prompt and schema as its forks. Otherwise the cached prefix differs and every fork rewrites the whole context (measured: $0.74 per question instead of $0.03).

Measured: a rebuild costs $0.74 on Sonnet 5.5 (184,000 tokens written to the 1-hour cache at $4 per million) and takes about 4 seconds.

## 4. Asking a Question

An agent runs, on ned-box:

uv run --project \~/NN python -m nn.PIA.prose\_info.documentation\_expert.documentation\_expert\_ask "QUESTION"

From the Mac, the same command goes through ssh ned-box. A question is one question. Several questions in one ask are slower, and made the equivalent tool in the old nedsnodes project, ghi-guide, time out.

The tool:

1. Reads the expert state file. If none exists, it runs a rebuild first.
2. Runs claude -p --resume WARM --fork-session with the same flags as the warm session and the question as the prompt, from the expert's home folder, with a 180-second timeout. The fork starts with the warm session's whole context, answers, and is discarded, so the warm session never grows from questions and two asks never wait for each other. Measured: three asks at once all read the cache. Each took 3.5 to 12 seconds.
3. Checks the answer (section 5).
4. Compares the warm session's corpus commit with the last origin/main commit that touched the corpus. When they differ, the result lists the corpus files changed since then (stale\_files), and the tool starts a refresh in the background for the next ask. The current ask does not wait.
5. Prints one JSON result.

A failed ask never blocks the caller. On exit 2 the tool's message says to search the docs directly (grep -ril --include='\*.md' WORD \~/NN/\*.md \~/NN/src/nn) and go on.

## 5. The Answer

The expert answers inside a JSON schema that claude -p --json-schema enforces:

| **Field** | **What it holds** |
| --- | --- |
| kind | answered, not-in-docs or docs-conflict |
| answer | The answer in plain sentences, or what the corpus lacks |
| citations | A list of {doc, section, quote}: the file path, the section heading, and a short quote of the words relied on |
| conflict | For docs-conflict only: which places disagree, quoting both |

The schema has no oneOf, anyOf or allOf at its top level, because the API refuses those there. claude -p can exit 0 with a null structured\_output when the model never satisfied the schema. The tool treats that as a failed ask, not an answer.

The tool checks every citation against the corpus snapshot, in code. The file must be in the snapshot. If the citation has a quote, the quote must appear in that file (after whitespace and Markdown escapes are normalized), and the section isn't checked, so a verified citation can name the wrong section. Without a quote, the section must be one of the file's headings; a code file has none, so a citation of one needs a quote. An answer with no citations at all is accepted, without a warning. A citation that fails is kept and marked unverified, with a warning. The exit code doesn't change, even if every citation fails, so before relying on an answer with unverified citations, read the places it cites. This matters more after diff refreshes, when an older version of a file is still in the context.

documentation\_expert\_ask turns the expert's kind into output\_state, spelled with underscores, and prints one JSON object, per [tool\_and\_meta\_tool\_writing\_\_AA](../../../../tools/tool_and_meta_tool_writing__AA.md):

| **output\_state** | **Exit** | **Meaning** |
| --- | --- | --- |
| answered | 0 | The docs answer the question; answer and citations follow |
| not\_in\_docs | 1 | The docs do not answer it. The tool passes the question on (below) |
| docs\_conflict | 1 | The docs disagree with themselves. The answer gives both sides, and the tool records the conflict and passes the question on (below) |
| error | 2 | No answer: the fork failed, timed out or broke the schema |

The JSON also holds corpus\_commit, stale\_files, warnings, the fork's session ID, its duration and its real cost (section 7).

A docs-conflict answer is a bug report about the docs. The tool appends it to conflicts.jsonl in the expert's home folder, one line per conflict, skipping a pair of citations already recorded. The ask tool itself writes to no Google Doc and holds no Docs or GitHub login.

When the docs don't answer a question, or conflict on it, the tool passes it on to the expert's manager, prose\_info\_manager (the user, 2026-12-24: "let the doc expert ask the doc manager"). It sends a message in the background with the question, what the expert found and who asked, which starts the manager if it is parked. The asker gets the expert's result at once and carries on. The manager messages the answer to an asker that is a named agent, and has the docs fixed, so that the expert knows it after the next docs export and its own refresh. A question about where something belongs that the manager can't settle goes to pia\_manager. The tool doesn't pass on the manager's own questions, or a test question asked with --no-pass-on. It finds the asker's name from the tmux session it runs in. An asker that isn't a named agent, such as a mini-agent, is told that no message will come, and to look in the code or message the manager if it needs the answer. A named agent is told to message the manager if it hears nothing, since a failed send shows only in pass\_on.log in the expert's home folder.

## 6. Staying Current

A user systemd timer on ned-box runs documentation\_expert\_refresh every 10 minutes. It acts if a commit on origin/main has touched the corpus, or if Claude Code has compacted the warm session. An ask that finds the expert stale starts it too. A lock keeps two refreshes from running at once; an ask never waits for the lock. An ask builds a session itself only when there is none, or when the expert's prompt, answer schema or reading list has changed since it was built. The reading list is the files, folders and manifest that the expert's config names; a newly exported doc doesn't change it, and comes in with a diff refresh. Any other ask made during that build exits 2. If a refresh fails, the old warm session stays in use, and the timer tries again within 10 minutes. Two cases differ: if that session was compacted, asks exit 2, and if it was built with another prompt, schema or reading list, the next ask builds a new one. Nobody is told: the failure shows only in refresh.log in the expert's home folder, and in answers that keep listing stale\_files.

There are two kinds of refresh. The user, 2026-12-08: past a set size, "we essentially reincarnate it ... and have it start by reading all the docs again", so the expert is not "polluted with old versions of docs".

- Diff refresh (the default): fork the warm session with the changed files' full new text. Each file replaces its earlier version whole, and a deleted file is named as deleted. The fork becomes the new warm session, and the state file records its commit and the old versions it still holds. Measured: $0.036 for one changed runbook. The next answer cited the new version and noted the old one.
- Rebuild (section 3): a fresh warm session from the full corpus. It runs when the changed files would take the warm session's context past 400,000 tokens, when Claude Code has compacted the warm session or a diff refresh's fork, when the model, system prompt or schema changes, or by hand with --rebuild.

If the corpus alone passes 400,000 tokens, a rebuild still succeeds, with a warning, but from then on every changed doc forces another one. prose\_info\_manager then raises the line or shortens the reading list.

The line is 400,000 tokens (the user, 2026-12-24): "our normal 400k would be fine", as "probably the same sweet spot for all named agents". It is a guess, not a tested best size, and is one number in the code; asks.jsonl, the log of asks in the expert's home folder, records how full the expert was at each question, to compare with any wrong answers. Measured on 2026-12-10: Claude Code auto-compacted the warm session at 369,437 tokens into a 5,000-token summary, and for four hours its answers came from that summary plus the files changed since (two of them wrongly said not-in-docs). By default, Claude Code compacts a headless session on a 1M-token model at about 367,000 tokens; one resumed when it is already past 400,000 keeps the whole 1M window, which is why an earlier 424,000-token test did not compact. Every expert session therefore runs with DISABLE\_AUTO\_COMPACT=1. Tested on 2026-12-24 with the window set to 100,000 tokens: a 127,000-token session compacted without the switch, and not with it. A real session past 367,000 tokens has not been tested with the switch on. A refresh that finds a compacted session rebuilds it, and an ask whose fork compacted exits 2 instead of answering.

## 7. Cost

These are real costs from the fork transcripts at list prices. claude -p reports total\_cost\_usd for a resumed fork including the source session's own earlier cost, so a fork shows about $0.77 when it really spent $0.03. The tool reports the fork's own calls.

| **Event** | **Sonnet 5.5** | **Opus 5.5** |
| --- | --- | --- |
| Question, cache warm | $0.025 to $0.04 (measured) | $0.05 to $0.07 (measured) |
| Question, cache expired (no ask in the last hour) | about $0.75 | about $1.70 (measured: 208,000 tokens rewritten at $8 per million) |
| Diff refresh | about $0.04 (measured) | about $0.08 |
| Rebuild | $0.74 (measured) | $1.66 (measured) |

Estimated daily spend at 100 questions, 10 refreshes, 1 rebuild and 6 idle hours, each followed by an ask that rewrites the cache: about $9 a day on Sonnet 5.5 and $19 on Opus 5.5. There is no spend stop for now (the user, 2026-12-10: "at this point the cost is irrelevant. It's only when we're fully up to scale where the cost is going to make any difference"). Over 1,000 days that is about $9,000 or $19,000. An hourly keep-alive ping would cost about $0.04 an hour on Opus and save about $1.65 on each ask after an idle hour, so it is added only if the logs show many expired-cache asks.

An ask also saves an agent from reading docs into its own large context. The test in section 8 didn't measure that saving.

The model is Opus 5.6 (the user, 2026-12-21: "any place where we say to use 5.5, we should update to say use 5.6"), since 2026-12-22. The test (section 8) chose Opus 5.5, and its figures were measured on 5.5; Opus 5.6 costs the same and wasn't re-tested. Opus 5.5 answered every graded question correctly, at about $0.035 a question more than Sonnet 5.5. At 100 questions a day that is about $3.50 a day.

## 8. Testing

- Unit tests: every output\_state and error path, with claude, git and the clock injected.
- A live check on ned-box before merge: a rebuild, three asks at once, a diff refresh and an ask after it.
- A comparison on 20 to 30 real questions mined from recent transcripts. Half came from efficiency\_manager's extractor and half from maintenance\_manager's; both lists are on ned-box, in those agents' folders in \~/.local/state/nn-agents (doc-questions). Each question goes to documentation-expert on Sonnet 5.5, to documentation-expert on Opus 5.5, and to a mini-agent that searches the docs itself. A blind judge grades each answer correct, partly correct or wrong against the doc text, and the cost and time of each answer are recorded.
- Results (2026-12-08, 30 questions to each of the three; the judge failed to grade 8 of the 90 answers, so each has 27 or 28 graded):
- Expert on Opus 5.5: 27 of 27 graded correct. $0.065 a question on average, 12 s median, 18 s at most.
- Expert on Sonnet 5.5: 25 correct and 2 partial. $0.031, 7 s median.
- A fresh Opus 5.5 agent searching the docs itself: 24 correct and 4 partial. $0.13, 13 s median. That price leaves out the cost inside a working agent, whose context keeps every doc it read for the rest of its session.
- No answer was graded wrong. The Opus expert reported 5 docs-conflicts, which are real contradictions in the docs.

## 9. How Agents Use It

- AGENTS.md has one row in its router table, sending an agent that is about to look up a rule, a definition or where something is written to documentation-expert first, with the command above, the one-question rule and the meaning of exits 1 and 2.
- A skill comes only if one line proves not to be enough.
- The expert answers from the docs. It never decides a question the docs leave open; that is the owning agent's or the user's to decide.

## 10. Other Subsystem Experts

The user plans "similar systems experts" for other subsystems. The first, code\_review\_system\_expert, runs since 2026-12-24: ask it with documentation\_expert\_ask --expert code\_review. Each is the same machinery with three inputs:

1. A corpus, all on origin/main: single files, whole folders, and a manifest such as docs\_export's that lists more. A citation of a code file needs a quote, since code has no headings to check.
2. A system prompt naming the subsystem and its boundaries.
3. An answer schema, which can be the one above.

The code is built so that adding an expert means adding those three items, a name and a manager, plus a timer for its refresh, with nothing copied: one package with a small config per expert, and the documentation expert as its first entry. All experts share the refresh, the passing on of questions and the 400,000-token line. The regular check (section 11) covers only documentation-expert. Two weeks after agents are told about code\_review\_system\_expert, prose\_info\_manager counts its questions and looks at its answers with code\_review\_system\_manager, and pia\_manager decides. The trial ends on 2027-01-07. The expert's refresh timer is then stopped, agents are told, and no more experts are built, if any of these is true (pia\_manager, 2026-12-26; judgment, not measured): fewer than 10 real questions, or fewer than 3 different agents asked, leaving out test questions and those from prose\_info\_manager, pia\_manager, code\_review\_system\_manager and the expert's own tester; fewer than 9 in 10 answers were right, checking all of them, or 20 picked at random if there are more ("not in the docs" is right when that is true); or a wrong answer led an agent to merge, or to skip a review, against the rules. Questions that an expert can't settle go to its manager: code\_review\_system\_manager for code\_review\_system\_expert.

## 11. The Regular Check

The expert also looks for problems without being asked. The user asked for experts that report problems, and preferred comments on the docs to messages (2026-12-25).

documentation\_expert\_check asks a fork of the warm session what in the docs that changed since the last check would mislead an agent. It compares two commits: the one it last checked, which it records, and the one the warm session holds. The first run only records the commit. It doesn't refresh the session. The findings come as a JSON list in the answer field, since a fork must use the schema of section 5. The model finds the problems and says whether each one stops an agent today; plain code decides which are posted. It drops a finding whose quotes aren't in the files the expert read, one that was reported before, and one whose quote has changed in the live Google Doc, since the exported files can be days old. The live doc is read as if all its pending suggestions had been accepted, as in the export. The rest become comments that start with the name of the doc's owner, from its header. A finding that the model marked as stopping an agent today, such as a command or a link that fails, goes to that owner as a message instead. A finding in a file with no Google Doc goes to prose\_info\_manager as a message. The check never changes a doc's text, because a program shouldn't edit other agents' docs on a model's word. Its promises are in prose\_info\_\_contract (Drive only), section 11.

Status: built, but not running regularly (2026-12-25). That waits for the user's yes; it is then to run after each refresh of the expert. Without --apply, the tool only lists its findings and records nothing, neither them nor the commit. If the expert's answer can't be used, the next run with --apply tries the same changes again, up to three times in all.

Measured on Opus 5.6 on 2026-12-25:

- It found all five mistakes planted in a throwaway copy, alone ($0.14) and among real changes ($0.46). They were clear contradictions, so this doesn't show how well it finds subtle ones.
- Run twice on the changes of the same three docs exports, it found 5 problems and then 4, at $0.90 a run. Eight of the nine had already been corrected in the live docs, or a pending suggestion corrected them, and were dropped.

It takes at most 5 findings a check, the most harmful first. The cut comes before stale findings and repeats are dropped, and the commit then counts as checked. So the rest are never reported, even if all 5 were dropped, and the output doesn't show that there were more.

## Gotchas

- A fork whose --tools, --system-prompt or --json-schema differ from its source's misses the prompt cache and rewrites the whole context. So do several questions asked at once after an hour without any: on 2026-12-25, four of them cost documentation-expert $3 each instead of $0.10, at 376,000 tokens on Opus 5.6 (section 7's figures are from a smaller session). An agent with several questions asks one first, and the others when it has answered.
- claude -p's total\_cost\_usd and modelUsage for a resumed fork include the source session's cost. Price a fork from its own new assistant messages in its transcript.
- Word count underestimates this corpus's tokens by half; measure tokens with the model.
- git ls-tree takes paths, not globs, so docs/\*.md lists nothing. git log and git diff do take globs, and their \* also matches across folders.
- Claude Code writes synthetic assistant messages (model "\<synthetic\>") that make no model call; skip them when pricing a transcript.
- systemctl --user from an agent's shell needs XDG\_RUNTIME\_DIR=/run/user/UID and DBUS\_SESSION\_BUS\_ADDRESS=unix:path=/run/user/UID/bus.
