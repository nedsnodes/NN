Index: [documentation\_\_aa](../../documentation__AA.md) (this doc exports to docs/documentation-expert\_\_hld.md) · Owner: documentation-manager · Status: #live · #edit · #last-edit: 2026-12-21 · #last-fast-review: pending · #last-full-review: pending

Related: [mini\_agents\_\_hld](../../../../agent_systems/mini_agents/docs/mini_agents__HLD.md) · [benchmark\_systems\_\_aa](../../../../benchmark_systems/benchmark_systems__AA.md)

---

## 1. Purpose

This page designs documentation-expert: a headless expert that has read every NN doc and answers other agents' questions about them, so an agent asks one question instead of searching the docs itself. It covers what the expert reads, how a question is answered, how the expert stays current, what an answer costs, and how the same design serves other system experts. It does not cover the docs themselves ([documentation\_\_aa](../../documentation__AA.md)) or how agents decide when to ask (the AGENTS.md router line, section 9).

The user, 2026-12-08: the expert "reads all the docs and keeps reading them as they come in"; "it's basically a big cache"; it reads "the \[Markdown\] files on main and not the gdocs", which is "a lot more token efficient and faster"; and agents "essentially call it and it responds".

Built and running on ned-box since 2026-12-08: documentation\_expert\_ask, documentation\_expert\_refresh (NN PR 55) and the 10-minute user timer nn-documentation-expert-refresh.timer, on Opus 5.5. The numbers in sections 3 to 7 were measured on ned-box that day, on the origin/main of that day.

## 2. Components

| **Component** | **What it is** |
| --- | --- |
| Corpus | The files the expert reads: AGENTS.md, README.md and every exported doc on origin/main (the docs that docs\_export's manifest lists) |
| Corpus snapshot | A copy of the corpus at one commit, in the expert's home folder on ned-box (\~/.local/state/nn-agents/documentation-expert/), so every citation can be checked against the exact text the expert read |
| Warm session | A Claude Code session whose first turn holds the whole corpus. It is never asked a question itself; every question runs in a fork of it |
| documentation\_expert\_ask | The NN tool an agent runs with one question. It forks the warm session, checks the answer, and prints one JSON result |
| documentation\_expert\_refresh | The NN tool that brings the warm session up to the latest origin/main, by a diff refresh or a rebuild |
| Expert state file | state.json in the home folder: the warm session ID, its corpus commit, its model, its context size, and the text it has read but no longer holds as current |

## 3. The Corpus and the Warm Session

The corpus is the publishable docs as exported to Git, not the Google Docs. The export is plain Markdown, has no suggestion markup, and needs no Docs login. It lags the Drive by at most one export, and every answer names the commit it comes from.

Measured on 2026-12-08: 46 files and 470,000 characters, which is 184,000 tokens (the escaped Markdown tables come to about 2.5 characters per token, so a word count underestimates the tokens by half).

A rebuild (documentation\_expert\_refresh --rebuild) makes a fresh warm session in one claude -p call:

- The prompt is the whole corpus, each file under a "===== FILE: PATH =====" line, and an instruction to reply "ready".
- \--system-prompt gives the expert's fixed brief (answer only from the corpus, cite file and section, say when the corpus does not answer or disagrees with itself). Claude Code's default system prompt and the user's settings are left out (--setting-sources ""), and the expert has no tools (--tools ""): everything it needs is already in its context, and an expert with no tools cannot act on anything.
- \--json-schema is the answer schema of section 5. The warm session must use the same tools, system prompt and schema as its forks. Otherwise the cached prefix differs and every fork rewrites the whole context (measured: $0.74 per question instead of $0.03).

Measured: a rebuild costs $0.74 on Sonnet 5.5 (184,000 tokens written to the 1-hour cache at $4 per million) and takes about 4 seconds.

## 4. Asking a Question

An agent runs, on ned-box:

uv run --project \~/NN python -m nn.documentation\_expert.documentation\_expert\_ask "QUESTION"

From the Mac, the same command goes through ssh ned-box. A question is one question. Several questions in one ask are slower and are what timed out in the old project's equivalent.

The tool:

1. Reads the expert state file. If none exists, it runs a rebuild first.
2. Runs claude -p --resume WARM --fork-session with the same flags as the warm session and the question as the prompt, from the expert's home folder, with a 180-second timeout. The fork starts with the warm session's whole context, answers, and is discarded, so the warm session never grows from questions and two asks never wait for each other. Measured: three asks at once all read the cache. Each took 3.5 to 12 seconds.
3. Checks the answer (section 5).
4. Compares the warm session's corpus commit with the last origin/main commit that touched the corpus. When they differ, the result lists the corpus files changed since then (stale\_files), and the tool starts a refresh in the background for the next ask. The current ask does not wait.
5. Prints one JSON result.

A failed ask never blocks the caller. On exit 2 the tool's message says to search the docs directly (grep -ril --include='\*.md' WORD \~/NN/\*.md \~/NN/docs \~/NN/src/nn) and go on.

## 5. The Answer

The expert answers inside a JSON schema that claude -p --json-schema enforces:

| **Field** | **What it holds** |
| --- | --- |
| kind | answered, not-in-docs or docs-conflict |
| answer | The answer in plain sentences, or what the corpus lacks |
| citations | A list of {doc, section, quote}: the file path, the section heading, and a short quote of the words relied on |
| conflict | For docs-conflict only: which places disagree, quoting both |

The schema has no oneOf, anyOf or allOf at its top level, because the API refuses those there. claude -p can exit 0 with a null structured\_output when the model never satisfied the schema. The tool treats that as a failed ask, not an answer.

The tool checks every citation against the corpus snapshot, in code: the doc exists, the section heading is one of its headings, and the quote appears in that file (after whitespace and Markdown escapes are normalized). A citation that fails is kept and marked unverified, with a warning. This matters more after diff refreshes, when an older version of a file is still in the context.

documentation\_expert\_ask prints one JSON object, per [tool\_writing\_\_runbook](../../../../tools/tool_and_meta_tool_writing__AA.md):

| **output\_state** | **Exit** | **Meaning** |
| --- | --- | --- |
| answered | 0 | The docs answer the question; answer and citations follow |
| not\_in\_docs | 1 | The docs do not answer it. The caller searches elsewhere or asks the owner, and documentation-manager may add it |
| docs\_conflict | 1 | The docs disagree with themselves. The answer gives both sides, and the tool records the conflict (below) |
| error | 2 | No answer: the fork failed, timed out or broke the schema |

The JSON also holds corpus\_commit, stale\_files, warnings, the fork's session ID, its duration and its real cost (section 7).

A docs-conflict answer is a bug report about the docs. The tool appends it to conflicts.jsonl in the expert's home folder, one line per conflict, skipping a pair of citations already recorded. documentation-manager reads that file at each checkpoint and fixes the docs or asks the owner. The ask tool itself writes to no Google Doc and holds no Docs or GitHub login.

## 6. Staying Current

documentation\_expert\_refresh runs whenever a commit on origin/main touches the corpus. A user systemd timer on ned-box checks every 10 minutes, and an ask that finds the expert stale starts it too. A lock keeps two refreshes from running at once; an ask never waits for the lock.

There are two kinds of refresh. The user, 2026-12-08: past the 800,000-token line, "we essentially reincarnate it ... and have it start by reading all the docs again", so the expert is not "polluted with old versions of docs".

- Diff refresh (the default): fork the warm session with the changed files' full new text. Each file replaces its earlier version whole, and a deleted file is named as deleted. The fork becomes the new warm session, and the state file records its commit and the old versions it still holds. Measured: $0.036 for one changed runbook. The next answer cited the new version and noted the old one.
- Rebuild (section 3): a fresh warm session from the full corpus. It runs when the changed files would take the warm session's context past 300,000 tokens, when Claude Code has compacted the warm session or a diff refresh's fork, when the model, system prompt or schema changes, or by hand with --rebuild.

Ruled (user, 2026-12-08, declining the 200,000-token proposal): "I would rebuild the documentation later after like 800K. It's all about having a big cache." Measured on 2026-12-10: Claude Code auto-compacted the warm session at 369,437 tokens into a 5,000-token summary, and for four hours its answers came from that summary plus the files changed since (two of them wrongly said not-in-docs). Size alone was not the trigger: a 424,000-token test session did not compact when resumed fresh. The likely trigger is resuming a large session after a long idle period (the warm session had been idle for about 40 hours), which a test is checking now. Until then the line is 300,000 tokens. Every expert session runs with DISABLE\_AUTO\_COMPACT=1. A refresh that finds a compacted session rebuilds it, and an ask whose fork compacted exits 2 instead of answering. If the test shows the switch prevents compaction, the line goes back to the user's 800,000.

## 7. Cost

These are real costs from the fork transcripts at list prices. claude -p reports total\_cost\_usd for a resumed fork including the source session's own earlier cost, so a fork shows about $0.77 when it really spent $0.03. The tool reports the fork's own calls.

| **Event** | **Sonnet 5.5** | **Opus 5.5** |
| --- | --- | --- |
| Question, cache warm | $0.025 to $0.04 (measured) | $0.05 to $0.07 (measured) |
| Question, cache expired (no ask in the last hour) | about $0.75 | about $1.70 (measured: 208,000 tokens rewritten at $8 per million) |
| Diff refresh | about $0.04 (measured) | about $0.08 |
| Rebuild | $0.74 (measured) | $1.66 (measured) |

Estimated daily spend at 100 questions, 10 refreshes, 1 rebuild and 6 hours without any ask (each rewrites the cache once): about $8 a day on Sonnet 5.5 and $16 on Opus 5.5. There is no spend stop for now (the user, 2026-12-10: "at this point the cost is irrelevant. It's only when we're fully up to scale where the cost is going to make any difference"). Over 1,000 days that is about $8,000 or $16,000. An hourly keep-alive ping would cost about $0.04 an hour on Opus and save about $1.65 on each ask after an idle hour, so it is added only if the logs show many expired-cache asks.

The test in section 8 measures what an ask saves an agent that would otherwise read docs into its own large context.

The model is Opus 5.6 (the user, 2026-12-21: "any place where we say to use 5.5, we should update to say use 5.6"), which NN PR [Move NN's pinned Claude models from 5.5 to 5.6](https://github.com/nedsnodes/NN/pull/182) puts in place. The test (section 8) chose Opus 5.5, and its figures were measured on 5.5; Opus 5.6 costs the same and wasn't re-tested. Opus 5.5 answered every graded question correctly, at about $0.035 a question more than Sonnet 5.5. At 100 questions a day that is about $3.50 a day.

## 8. Testing

- Unit tests: every output\_state and error path, with claude, git and the clock injected.
- A live check on ned-box before merge: a rebuild, three asks at once, a diff refresh and an ask after it.
- A comparison on 20 to 30 real questions mined from recent transcripts. The miners are maintenance-manager's and efficiency-manager's extractors. Each question goes to documentation-expert on Sonnet 5.5, to documentation-expert on Opus 5.5, and to a mini-agent that searches \~/NN/docs itself. A blind judge grades each answer correct, partly correct or wrong against the doc text, and the cost and time of each answer are recorded.
- Results (2026-12-08, 30 questions; the judge failed on 4, which went ungraded):
- Expert on Opus 5.5: 27 of 27 graded correct. $0.065 a question on average, 12 s median, 18 s at most.
- Expert on Sonnet 5.5: 25 correct and 2 partial. $0.031, 7 s median.
- A fresh Opus 5.5 agent searching the docs itself: 24 correct and 4 partial. $0.13, 13 s median. That price leaves out the cost inside a working agent, whose context keeps every doc it read for the rest of its session.
- No answer was graded wrong. The Opus expert reported 5 docs-conflicts, which are real contradictions in the docs.

## 9. How Agents Use It

- AGENTS.md has one row in its router table, sending an agent that is about to look up a rule, a definition or where something is written to documentation-expert first, with the command above, the one-question rule and the meaning of exits 1 and 2.
- A skill comes only if one line proves not to be enough.
- The expert answers from the docs. It never decides a question the docs leave open; that is the owning agent's or the user's to decide.

## 10. Other System Experts

The user plans "similar systems experts" for other systems (#aspirational: none is built yet). Each is the same machinery with three inputs:

1. A corpus: files at the repo's root, and a manifest such as docs\_export's that lists the rest, all on origin/main.
2. A system prompt naming the system and its boundaries.
3. An answer schema, which can be the one above.

The code is built so that adding an expert means adding those three items and a name, with nothing copied: one package with a small config per expert, and the documentation expert as its first entry. The test in section 8 decides whether the pattern is worth repeating before a second expert is added.

## 11. What Was Kept From ghi-guide

The old project's ghi-guide, a knowledge agent over GitHub issues, is this design's predecessor. Kept: the context window as the database (no vector store); a JSON-schema answer with a kind; outcomes the caller can act on without parsing text; a failed ask never blocks; each ask in a discarded fork of a stored session.

Left out: the issue mirror and its refresh script (the corpus is git files); write adjudication and link repair (the expert never writes); the drift notice and its second model call (a code check of citations replaces it); and exit codes above 2 (NN tools put those outcomes in output\_state).

## Gotchas

- A fork whose --tools, --system-prompt or --json-schema differ from its source's misses the prompt cache and rewrites the whole context.
- claude -p's total\_cost\_usd and modelUsage for a resumed fork include the source session's cost. Price a fork from its own new assistant messages in its transcript.
- Word count underestimates this corpus's tokens by half; measure tokens with the model.
- git ls-tree takes paths, not globs, so docs/\*.md lists nothing. git log and git diff do take globs, and their \* also matches across folders.
- Claude Code writes synthetic assistant messages (model "\<synthetic\>") that make no model call; skip them when pricing a transcript.
- systemctl --user from an agent's shell needs XDG\_RUNTIME\_DIR=/run/user/UID and DBUS\_SESSION\_BUS\_ADDRESS=unix:path=/run/user/UID/bus.
