Parent: [docs\_system\_\_AA](../../docs_system__AA.md) · Exports To: src/nn/pinfo/docs\_system/documentation\_expert/docs/documentation\_expert\_\_HLD.md · Owner: docs\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T13:03Z · #last\_fast\_review: 2026-12-27T13:03Z · #last\_full\_review: 2026-12-26T10:36Z

Related: [mini\_agents\_\_HLD](../../../../agent_systems/mini_agents/docs/mini_agents__HLD.md) · [benchmark\_systems\_\_AA](../../../../benchmark_systems/benchmark_systems__AA.md)

---

## 1. Purpose

This page is for whoever changes documentation-expert; to ask it a question, the ask-docs skill is enough. documentation-expert is a headless expert that has read every NN doc exported to Git and answers other agents' questions about them, so an agent asks one question instead of searching the docs itself. It covers what the expert reads, how a question is answered, how the expert stays current, what an answer costs, and why NN has no experts for single subsystems. It does not cover the docs themselves ([docs\_system\_\_AA](../../docs_system__AA.md)) or how agents decide when to ask (the ask-docs skill, section 9).

It runs on ned-box, on Opus 5.6: documentation\_expert\_ask, documentation\_expert\_refresh and the 10-minute user timer nn-documentation-expert-refresh.timer. Unless a number in sections 3 to 7 has its own date or is called an estimate, it was measured on ned-box on 2026-12-08.

## 2. Components

| **Component** | **What it is** |
| --- | --- |
| Corpus | The files the expert reads: AGENTS.md, README.md, the merge skill and every exported doc on origin/main (the docs that docs\_export's manifest lists) |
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

An agent runs, on ned-box or on the Mac:

ask\_docs "QUESTION"

ask\_docs is a shell script (ask\_docs.sh) that runs documentation\_expert\_ask on ned-box, from the Mac through ssh. The ask-docs skill tells agents when to ask and what to do with each result (ask\_docs\_skill\_\_instructions (Drive only) is its master). In Codex's default sandbox on ned-box no ask can work, because it has no network and can't write in the home folder. A question is one question. Several questions in one ask are slower and can time out.

The tool:

1. Reads the expert state file. If none exists, it runs a rebuild first.
2. Runs claude -p --resume WARM --fork-session with the same flags as the warm session and the question as the prompt, from the expert's home folder, with a 180-second timeout. The fork starts with the warm session's whole context, answers, and is discarded, so the warm session never grows from questions and two asks never wait for each other. Measured: three asks at once all read the cache. Each took 3.5 to 12 seconds.
3. Checks the answer (section 5).
4. Compares the warm session's corpus commit with the last origin/main commit that touched the corpus. When they differ, the result lists the corpus files changed since then (stale\_files), and the tool starts a refresh in the background for the next ask. The current ask does not wait.
5. Prints one JSON result.

A failed ask never blocks the caller. On exit 2 the tool's message says to search the docs directly (grep -ril --include='\*.md' WORD \~/NN/\*.md \~/NN/src/nn \~/NN/.agents/skills/merge) and go on.

## 5. The Answer

The expert answers inside a JSON schema that claude -p --json-schema enforces:

| **Field** | **What it holds** |
| --- | --- |
| kind | answered, not-in-docs or docs-conflict |
| answer | The answer in plain sentences, or what the corpus lacks |
| citations | A list of {doc, section, quote}: the file path, the section heading, and a short quote of the words relied on |
| conflict | For docs-conflict only: which places disagree, quoting both |

The schema has no oneOf, anyOf or allOf at its top level, because the API refuses those there. claude -p can exit 0 with a null structured\_output when the model never satisfied the schema. The tool treats that as a failed ask, not an answer.

The tool checks every citation against the corpus snapshot, in code. The file must be in the snapshot. If the citation has a quote, the quote must appear in that file (after whitespace and Markdown escapes are normalized), and the section isn't checked, so a verified citation can name the wrong section. Without a quote, the section must match one of the file's headings, or be a part of one or contain one; a code file has none, so a citation of one needs a quote. An answer with no citations at all is accepted, without a warning. A citation that fails is kept and marked unverified, with a warning. The exit code doesn't change, even if every citation fails, so before relying on an answer whose citations are unverified, read the places it cites. If it has none, look for the text yourself. This matters more after diff refreshes, when an older version of a file is still in the context.

documentation\_expert\_ask turns the expert's kind into output\_state, spelled with underscores, and prints one JSON object, per [tool\_and\_meta\_tool\_writing\_\_AA](../../../../tools/tool_and_meta_tool_writing__AA.md):

| **output\_state** | **Exit** | **Meaning** |
| --- | --- | --- |
| answered | 0 | The docs answer the question; answer and citations follow |
| not\_in\_docs | 1 | The docs do not answer it. The tool passes the question on (below) |
| docs\_conflict | 1 | The docs disagree with themselves. The answer gives both sides, and the tool records the conflict and passes the question on (below) |
| error | 2 | No answer: the fork failed, timed out or broke the schema |

The JSON also holds corpus\_commit, stale\_files, warnings, the fork's session ID, its duration and its real cost (section 7).

A docs-conflict answer is a bug report about the docs. The tool appends it to conflicts.jsonl in the expert's home folder, one line per conflict, skipping a pair of citations already recorded. The ask tool itself writes to no Google Doc and holds no Docs or GitHub login.

When the docs don't answer a question, or conflict on it, the tool passes it on to the expert's manager, docs\_manager. It sends a message in the background with the question, what the expert found and who asked, which starts the manager if it is parked. The asker gets the expert's result at once and carries on. The manager messages the answer to an asker that is a named agent, and has the docs fixed, so that the expert knows it after the next docs export and its own refresh. A question about where something belongs that the manager can't settle goes to pinfo\_manager. The tool doesn't pass on the manager's own questions, or a test question asked with --no-pass-on. It finds the asker's name from the tmux session it runs in. An ask from the Mac comes through ssh, without that session, so its asker counts as unnamed. An asker that isn't a named agent, such as a mini-agent, is told that no message will come, and to look in the code or message the manager if it needs the answer. A named agent is told to message the manager if it hears nothing, since a failed send shows only in pass\_on.log in the expert's home folder.

## 6. Staying Current

A user systemd timer on ned-box runs documentation\_expert\_refresh every 10 minutes. It acts if a commit on origin/main has touched the corpus, or if Claude Code has compacted the warm session. An ask that finds the expert stale starts it too. A lock keeps two refreshes from running at once; an ask never waits for the lock. An ask builds a session itself only when there is none, or when the expert's prompt, answer schema or reading list has changed since it was built. The reading list is the files, folders and manifest that the expert's config (DOCUMENTATION\_EXPERT\_CONFIG in documentation\_expert\_shared.py) names; a newly exported doc doesn't change it, and comes in with a diff refresh. If the config names another manifest, the next refresh or ask builds a new session too. Any other ask made during that build exits 2. If a refresh fails, the old warm session stays in use, and the timer tries again within 10 minutes. Two cases differ: if that session was compacted, asks exit 2, and if it was built with another prompt, schema or reading list, the next ask builds a new one. maintenance\_manager is told when the timer's run fails (exit 2), by nn-job-failure-alert, and passes the failure on to docs\_manager. The reason is in refresh.log in the expert's home folder. Until a refresh succeeds, answers keep listing stale\_files. A run that finds another refresh running (exit 1) isn't a failure.

There are two kinds of refresh. Past a set size, the expert is rebuilt from the docs instead of handed off, so that no old versions of docs stay in its context.

- Diff refresh (the default): fork the warm session with the changed files' full new text. Each file replaces its earlier version whole, and a deleted file is named as deleted. The fork becomes the new warm session, and the state file records its commit and the old versions it still holds. Measured: $0.036 for one changed runbook. The next answer cited the new version and noted the old one.
- Rebuild (section 3): a fresh warm session from the full corpus. It runs when the changed files would take the warm session's context past 400,000 tokens, when Claude Code has compacted the warm session or a diff refresh's fork, when the model, system prompt or schema changes, or by hand with --rebuild.

If the corpus alone passes 400,000 tokens, a rebuild still succeeds, with a warning (for the timer's runs, only in refresh.log), but from then on every changed doc forces another one. docs\_manager then raises the line or shortens the reading list.

The line is 400,000 tokens. It is a guess, not a tested best size, and is one number in the code; asks.jsonl, the log of asks in the expert's home folder, records how full the expert was at each question, to compare with any wrong answers. By default, Claude Code compacts a headless session on a 1M-token model at about 367,000 tokens, and the answers after that come from a short summary (checked 2026-12-10). Every expert session therefore runs with DISABLE\_AUTO\_COMPACT=1 (it held at 376,000 tokens; checked 2026-12-26). A refresh that finds a compacted session rebuilds it, and an ask whose fork compacted exits 2 instead of answering.

## 7. Cost

These are real costs from the fork transcripts at list prices. claude -p reports total\_cost\_usd for a resumed fork including the source session's own earlier cost, so a fork shows about $0.77 when it really spent $0.03. The tool reports the fork's own calls.

| **Event** | **Sonnet 5.5** | **Opus 5.5** |
| --- | --- | --- |
| Question, cache warm | $0.025 to $0.04 (measured) | $0.05 to $0.07 (measured) |
| Question, cache expired (no ask in the last hour) | about $0.75 | about $1.70 (measured: 208,000 tokens rewritten at $8 per million) |
| Diff refresh | about $0.04 (measured) | about $0.08 |
| Rebuild | $0.74 (measured) | $1.66 (measured) |

Estimated daily spend at 100 questions, 10 refreshes, 1 rebuild and 6 idle hours, each followed by an ask that rewrites the cache: about $9 a day on Sonnet 5.5 and $19 on Opus 5.5. No spend stop until NN is at full scale. Over 1,000 days that is about $9,000 or $19,000. An hourly keep-alive ping would cost about $0.04 an hour on Opus and save about $1.65 on each ask after an idle hour, so it is added only if the logs show many expired-cache asks.

An ask also saves an agent from reading docs into its own large context.

The model is Opus 5.6. Figures that don't name a model version were measured on Opus 5.5, which costs the same.

## 8. Testing

- Unit tests: every output\_state and error path, with claude, git and the clock injected.
- A live check on ned-box before merge: a rebuild, three asks at once, a diff refresh and an ask after it.
- A comparison on 20 to 30 real questions mined from recent transcripts. Half came from efficiency\_manager's extractor and half from maintenance\_manager's; both lists are on ned-box, in those agents' folders in \~/.local/state/nn-agents (doc-questions). Each question goes to documentation-expert on Sonnet 5.5, to documentation-expert on Opus 5.5, and to a mini-agent that searches the docs itself. A blind judge grades each answer correct, partly correct or wrong against the doc text, and the cost and time of each answer are recorded. Result on 30 questions (2026-12-08; 2 or 3 answers of each weren't graded): Opus had 27 correct of 27 graded, Sonnet 25 of 27 and the searching mini-agent, on Opus 5.5, 24 of 28; the others were partly correct and none was wrong. The median cost was $0.07, $0.03 and $0.13. So the expert beats a search on cost and is at least as good, while the gap between Opus and Sonnet is too small to be sure of.

## 9. How Agents Use It

- The ask-docs skill alone sends agents to documentation-expert. Its description, which every agent sees, says to ask before searching the docs for a rule, a definition, an owner or where something is written.
- The skill's text gives the command, the one-question rule and what to do on each result (section 4).
- The expert answers from the docs. It never decides a question the docs leave open; that is the owning agent's or the user's to decide.

## 10. No Experts for Single Subsystems

documentation-expert answers the questions on every subsystem. Build no expert for a single one (pinfo\_manager, 2026-12-26).

Why: code\_review\_system\_expert, which had read the code and docs on reviewing and merging, was compared with documentation-expert on 18 logged questions (checked 2026-12-26, Opus 5.6; the grader didn't know which expert had answered). It had 17 right and 1 wrong; documentation-expert had 13 right, 2 wrong and 3 dangerous (wrong in a way that would make an agent break a rule). But on the 8 questions that agents had really asked, the difference was small: code\_review\_system\_expert had 8 right and documentation-expert 7. The 3 dangerous answers repeated an old rule that was still in the docs, and correcting the docs fixes that. Agents ask about two such questions a day, too few for a second expert with refreshes of its own.

## 11. The Regular Check

The expert also looks for problems without being asked. It reports them as comments on the docs rather than as messages, with the exceptions below.

documentation\_expert\_check asks a fork of the warm session what in the docs that changed since the last check would mislead an agent. It compares two commits: the one it last checked, which it records, and the one the warm session holds. The first run with --apply only records the commit. It doesn't refresh the session. The findings come as a JSON list in the answer field, since a fork must use the schema of section 5. The model finds the problems and says whether each one stops an agent today; plain code decides which are posted. It drops a finding whose quotes aren't in the files the expert read, one that was reported before, and one whose quote has changed in the live Google Doc, since the exported files can be days old. The live doc is read as if all its pending suggestions had been accepted, as in the export. The rest become comments that start with the name of the doc's owner, from its header. A finding that the model marked as stopping an agent today, such as a command or a link that fails, goes to that owner as a message instead. A finding in a file with no Google Doc goes to docs\_manager as a message. The check never changes a doc's text, because a program shouldn't edit other agents' docs on a model's word. Its promises are in docs\_system\_\_contract (Drive only), section 11.

Status: built, but not running regularly. That waits for the user's yes; it is then to run after each refresh of the expert. Without --apply, the tool only lists its findings and records nothing, neither them nor the commit. If the expert's answer can't be used, the next run with --apply tries the same changes again, up to three times in all.

A check costs $0.14 to $0.90, depending on how much changed (checked 2026-12-25, Opus 5.6).

It takes at most 5 findings a check, the most harmful first. The cut comes before stale findings and repeats are dropped, and the commit then counts as checked. So the rest are never reported, even if all 5 were dropped, and the output doesn't show that there were more.

## Gotchas

- A fork whose --tools, --system-prompt or --json-schema differ from its source's misses the prompt cache and rewrites the whole context. So do several questions asked at once after an hour without any: at 376,000 tokens on Opus 5.6, each then costs $3 instead of $0.10 (checked 2026-12-25; section 7's figures are from a smaller session). An agent with several questions asks one first, and the others when it has answered.
- claude -p's total\_cost\_usd and modelUsage for a resumed fork include the source session's cost. Price a fork from its own new assistant messages in its transcript.
- Word count underestimates this corpus's tokens by half; measure tokens with the model.
- Don't add a rule about `#raw` or planned text to the expert's prompt: it doesn't improve the answers.
- git ls-tree takes paths, not globs, so docs/\*.md lists nothing. git log and git diff do take globs, and their \* also matches across folders.
- Claude Code writes synthetic assistant messages (model "\<synthetic\>") that make no model call; skip them when pricing a transcript.
- systemctl --user from an agent's shell needs XDG\_RUNTIME\_DIR=/run/user/UID and DBUS\_SESSION\_BUS\_ADDRESS=unix:path=/run/user/UID/bus.
