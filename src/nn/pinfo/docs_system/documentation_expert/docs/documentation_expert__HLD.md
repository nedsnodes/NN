Owner: docs_manager

Parent: [docs\_system\_\_AA](../../docs_system__AA.md)

To use or change documentation\_expert, read: [docs\_system\_\_AA](../../docs_system__AA.md) (the rules for the docs that it answers from)

To change how documentation\_expert itself works (its rules, code or tests), also read: docs\_system\_\_contract (Drive only) · [mini\_agents\_\_HLD](../../../../agent_systems/mini_agents/docs/mini_agents__HLD.md)

---

## 1. Purpose

This page is for whoever changes documentation-expert; to ask it a question, the ask-docs skill is enough. documentation-expert is a headless expert that has read most of `NN`'s pages and answers other agents' questions about them, so an agent asks one question instead of searching the docs itself.

It runs on ned-box, on Opus 5.6: documentation\_expert\_ask, documentation\_expert\_refresh and the 10-minute user timer nn-documentation-expert-refresh.timer. Unless a number in sections 3 to 7 has its own date or is called an estimate, it was measured on ned-box on 2026-12-08.

## 2. Components

| **Component** | **What it is** |
| --- | --- |
| Corpus | The files the expert reads: `NN`'s pages in \~/NN-pages, without contracts, prompts, agents' instructions, task lists and a few texts for the public. The list of what is left out is in DOCUMENTATION\_EXPERT\_CONFIG in documentation\_expert\_shared.py |
| Corpus snapshot | A copy of the corpus at one commit, in the expert's home folder on ned-box (\~/.local/state/nn-agents/documentation-expert/), so every citation can be checked against the exact text the expert read |
| Warm session | A Claude Code session whose first turn holds the whole corpus. It is never asked a question itself; every question runs in a fork of it |
| documentation\_expert\_ask | The NN tool an agent runs with one question. It forks the warm session, checks the answer, and prints one JSON result |
| documentation\_expert\_refresh | The `NN` tool that brings the warm session up to the newest pages, by a diff refresh or a rebuild |
| Expert state file | state.json in the home folder: the warm session ID, its corpus commit, its model, its context size, and the text it has read but no longer holds as current |

## 3. The Corpus and the Warm Session

The corpus (section 2) is read from \~/NN-pages, a Git repository on ned-box that pages\_folder\_update keeps the same as the Google Docs, with pending suggestions as if accepted. An ask gives the expert the newest changes first (section 6), so its answer is seconds to minutes behind the page, or older if that refresh fails; stale\_files then lists what it missed. Contracts are left out because they alone are longer than the whole corpus, and task lists because they change all day. So not\_in\_docs doesn't mean that no page has the answer.

Measured on 2026-12-08: 46 files and 470,000 characters, which is 184,000 tokens (the escaped Markdown tables come to about 2.5 characters per token, so a word count underestimates the tokens by half).

A rebuild (documentation\_expert\_refresh --rebuild) makes a fresh warm session in one claude -p call:

- The prompt is the whole corpus, each file under a "===== FILE: PATH =====" line, and an instruction to answer "ready" in the schema of section 5, with kind answered and no citations.
- \--system-prompt gives the expert's fixed brief (answer only from the corpus, cite file and section, say when the corpus does not answer or disagrees with itself). Claude Code's default system prompt and the user's settings are left out (--setting-sources ""), and the expert has no tools (--tools "" for the built-in ones, and --strict-mcp-config, without which a call may load the `user`'s claude.ai connectors): everything it needs is already in its context, and an expert with no tools cannot act on anything.
- \--json-schema is the answer schema of section 5. The warm session must use the same tools, system prompt and schema as its forks. Otherwise the cached prefix differs and every fork rewrites the whole context (measured: $0.74 per question instead of $0.03).

Measured: a rebuild costs $0.74 on Sonnet 5.5 (184,000 tokens written to the 1-hour cache at $4 per million) and takes about 4 seconds.

## 4. Asking a Question

An agent runs, on ned-box or on the Mac:

ask\_docs "QUESTION"

ask\_docs is a shell script (ask\_docs.sh) that runs documentation\_expert\_ask on ned-box, from the Mac through ssh. The ask-docs skill tells agents when to ask and what to do with each result (ask\_docs\_skill\_\_instructions (Drive only) is its master). In Codex's default sandbox on ned-box no ask can work, because it has no network and can't write in the home folder. A question is one question. Several questions in one ask are slower and can time out.

The tool:

1. Reads the expert state file and, if needed, refreshes the expert first (section 6).
2. Runs claude -p --resume WARM --fork-session with the same flags as the warm session and the question as the prompt, from the expert's home folder, with a 180-second timeout. The fork starts with the warm session's whole context, answers, and is discarded, so the warm session never grows from questions, and two asks can run at the same time, unless one waits for the other's refresh (section 6). Measured: three asks at once all read the cache. Each took 3.5 to 12 seconds.
3. Checks the answer (section 5).
4. Compares the corpus that the warm session has read with the newest pages. When they differ, because the refresh failed or was left out, the result lists the corpus files changed since then (stale\_files).
5. Prints one JSON result.

A failed ask never blocks the caller. On exit 2 the tool's message says to search the docs directly (grep -ril --include='\*.md' -e WORD \~/NN-pages) and go on.

## 5. The Answer

The expert answers inside a JSON schema that claude -p --json-schema enforces:

| **Field** | **What it holds** |
| --- | --- |
| kind | answered, not-in-docs or docs-conflict |
| answer | The answer in plain sentences, or what the corpus lacks |
| citations | A list of {doc, section, quote}: the file path, the section heading, and a short quote of the words relied on |
| conflict | For docs-conflict only: which places disagree, quoting both |

The schema has no oneOf, anyOf or allOf at its top level, because the API refuses those there. claude -p can exit 0 with a null structured\_output when the model never satisfied the schema. The tool treats that as a failed ask, not an answer.

The tool checks every citation against the corpus snapshot, in code. The file must be in the snapshot. If the citation has a quote, the quote must appear in that file (after whitespace and Markdown escapes are normalized), and the section isn't checked, so a verified citation can name the wrong section. Without a quote, the section must match one of the file's headings, or be a part of one or contain one. An answer with no citations at all is accepted, without a warning. A citation that fails is kept and marked unverified, with a warning. The exit code doesn't change, even if every citation fails, so before relying on an answer whose citations are unverified, read the places it cites. If it has none, look for the text yourself. This matters more after diff refreshes, when an older version of a file is still in the context.

documentation\_expert\_ask turns the expert's kind into output\_state, spelled with underscores, and prints one JSON object, per [tool\_and\_meta\_tool\_writing\_\_AA](../../../../tools/tool_and_meta_tool_writing__AA.md):

| **output\_state** | **Exit** | **Meaning** |
| --- | --- | --- |
| answered | 0 | The docs answer the question; answer and citations follow |
| not\_in\_docs | 1 | The docs do not answer it. The tool passes the question on (below) |
| docs\_conflict | 1 | The docs disagree with themselves. The answer gives both sides, and the tool records the conflict and passes the question on (below) |
| error | 2 | No answer: the fork failed, timed out or broke the schema |

The JSON also holds corpus\_commit, stale\_files, warnings, the fork's session ID, its duration and its real cost (section 7).

A docs-conflict answer is a bug report about the docs. The tool appends it to conflicts.jsonl in the expert's home folder, one line per conflict, skipping a pair of citations already recorded. The ask tool itself writes to no Google Doc and holds no Docs or GitHub login.

When the docs don't answer a question, or conflict on it, the tool passes it on to the expert's manager, docs\_manager. It sends a message in the background with the question, what the expert found and who asked, which starts the manager if it is parked. The asker gets the expert's result at once and carries on. The manager messages the answer to an asker that is a named agent, and has the docs fixed, so that the expert knows it at the next question. A question about where something belongs that the manager can't settle goes to pinfo\_manager. The tool doesn't pass on the manager's own questions, or a test question asked with --no-pass-on. It finds the asker's name from the tmux session it runs in. An ask from the Mac comes through ssh, without that session, so ask\_docs passes the name along: NN\_AGENT\_NAME or, without it, the agent whose worktree the ask is started in. An asker that isn't a named agent, such as a mini-agent, is told that no message will come, and to look in the code or message the manager if it needs the answer. A named agent is told to message the manager if it hears nothing, since a failed send shows only in pass\_on.log in the expert's home folder.

## 6. Staying Current

The expert is refreshed only when someone asks. Before it answers, an ask refreshes the expert if a page of the corpus has a new text in \~/NN-pages, if the provider's cache of the warm session has expired, if Claude Code has compacted the session, if there is no session, or if the expert's prompt, answer schema, reading list or default model has changed since it was built. That takes about 10 seconds. Refreshing after each merge instead cost more than all the questions, because most refreshes were replaced before anyone asked. A lock lets only one ask refresh. Asks that arrive meanwhile wait for it, up to 60 seconds, so that they don't each pay for the whole context.

A `user` systemd timer on ned-box runs documentation\_expert\_refresh --keep\_warm every 10 minutes. For two hours after the last ask, it sends a short prompt to a throwaway fork of the session whenever the cache is about to expire, which renews it. It never refreshes. The reading list is the rule in the expert's config on which pages are left out; a new page doesn't change it, and comes in with a diff refresh. If a refresh fails, the ask answers from the old warm session, with a warning, and the next ask tries again. There are four exceptions, in which the ask exits 2 and the next ask tries again: there is no old session, that session was compacted, it was built with another prompt, schema, reading list or default model, or the commit that it has read is no longer in the history of \~/NN-pages. maintenance\_manager is told when the timer's run fails (exit 2), by nn-job-failure-alert, and passes the failure on to docs\_manager. The reason is in refresh.log in the expert's home folder. A refresh that an ask ran is in asks.jsonl, with its cost; if it failed, only the ask's own output says so. A run that finds another refresh running (exit 1) isn't a failure.

There are two kinds of refresh. Past a set size, the expert is rebuilt from the docs instead of handed off, so that no old versions of docs stay in its context.

- Diff refresh (the default while the cache is warm): fork the warm session with the changed passages: the beginning of each old line, so that the expert finds it, and the new text, or that the line was taken out. A new file comes whole, and a deleted one is named as deleted. Whole pages would fill the session within hours, because some pages change several times an hour: on 2026-12-30, the changes of one hour had 28,000 tokens as passages and 215,000 as whole pages. In a trial after 75 minutes of changes, 6 of 6 answers went by the new text, and the refresh cost $0.33. The fork becomes the new warm session, and the state file records its commit and the old versions it still holds.
- Rebuild (section 3): a fresh warm session from the full corpus. It runs when the changes would take the warm session's context past 600,000 tokens, when Claude Code has compacted the warm session or a diff refresh's fork, when there is no session, when the model, system prompt, schema or reading list changes, when the cache has expired (a diff then costs as much), when the commit that the session has read has left the history of \~/NN-pages (such as after a secret was taken out, which the old session would still hold), or by hand with --rebuild.

If the corpus alone passes 600,000 tokens, a rebuild still succeeds, with a warning but from then on every changed doc forces another one. docs\_manager then raises the line or shortens the reading list.

The line is 600,000 tokens, because it must stay well above the size of the corpus, which was 497,000 tokens on December 30, 2026. It is a guess, not a tested best size, and is one number in the code; asks.jsonl, the log of asks in the expert's home folder, records how full the expert was at each question, to compare with any wrong answers. By default, Claude Code compacts a headless session on a 1M-token model at about 367,000 tokens, and the answers after that come from a short summary (checked 2026-12-10). Every expert session therefore runs with DISABLE\_AUTO\_COMPACT=1 (it held at 376,000 tokens; checked 2026-12-26). A refresh that finds a compacted session rebuilds it, and an ask whose fork compacted exits 2 instead of answering.

## 7. Cost

These are real costs from the fork transcripts at list prices. claude -p reports total\_cost\_usd for a resumed fork including the source session's own earlier cost, so a fork shows about $0.77 when it really spent $0.03. The tool reports the fork's own calls.

| **Event** | **Sonnet 5.5** | **Opus 5.5** |
| --- | --- | --- |
| Question, cache warm | $0.025 to $0.04 (measured) | $0.05 to $0.07 (measured) |
| Question, cache expired | about $0.75 | about $1.70 (measured: 208,000 tokens rewritten at $8 per million) |
| Diff refresh | about $0.04 (measured) | about $0.08 |
| Rebuild | $0.74 (measured) | $1.66 (measured) |

At 377,000 tokens on Opus 5.6 (checked 2026-12-28), a question costs about $0.09, a rebuild or an ask with an expired cache $3, a diff refresh of one file $0.11 and a call that keeps the cache warm $0.08. A replay of the 151 questions of 2026-12-25 to 2026-12-28 gives about $20 a day (an estimate). No spend stop until `NN` is at full scale.

An ask also saves an agent from reading docs into its own large context.

The model is Opus 5.6. Figures that don't name a model version were measured on Opus 5.5, which costs the same.

## 8. Testing

- Unit tests: those that [tests\_worth\_writing\_rules](../../../../test_systems/docs/tests_worth_writing_rules.md) asks for, with claude, git and the clock injected.
- A live check on ned-box before merge: a rebuild, three asks at once, a diff refresh and an ask after it.
- A comparison on 20 to 30 real questions mined from recent transcripts. Half came from efficiency\_manager's extractor and half from maintenance\_manager's; both lists are on ned-box, in those agents' folders in \~/.local/state/nn-agents (doc-questions). Each question goes to documentation-expert on Sonnet 5.5, to documentation-expert on Opus 5.5, and to a mini-agent that searches the docs itself. A blind judge grades each answer correct, partly correct or wrong against the doc text, and the cost and time of each answer are recorded. Result on 30 questions (2026-12-08; 2 or 3 answers of each weren't graded): Opus had 27 correct of 27 graded, Sonnet 25 of 27 and the searching mini-agent, on Opus 5.5, 24 of 28; the others were partly correct and none was wrong. The median cost was $0.07, $0.03 and $0.13. The gap between Opus and Sonnet is too small to be sure of. A later test on 20 real questions (2026-12-29): the expert was about as good as an agent's own search (18 right against 16) and faster (11 seconds against 26), but cost more, about $1.49 a question against $0.43 to $0.87, because it is asked too seldom to stay in the cache. So we keep it, and AGENTS gets no line that sends agents to it.

## 9. How Agents Use It

- The ask-docs skill alone sends agents to documentation-expert. Its description, which every agent sees, says to ask before searching the docs for a rule, a definition, an owner or where something is written.
- The expert never decides a question the docs leave open; that is the owning agent's or the `user`'s to decide.

## 10. No Experts for Single Subsystems

Build no expert for a single subsystem.

Why: on 18 logged questions, graded blind (checked 2026-12-26, Opus 5.6), code\_review\_system\_expert, which had read the code and docs on reviewing and merging, had 17 right and documentation-expert 13. But on the 8 that agents had really asked, it was 8 to 7. Of documentation-expert's 5 wrong answers, 3 repeated an old rule that was still in the docs; correcting the docs fixes that. Agents ask about two such questions a day, too few for a second expert with refreshes of its own.

## 11. No Check of Each Change Against All Docs

No program looks for contradictions between docs by itself; the expert only records those that it meets while it answers a question (section 5). documentation\_expert\_check compared each change of the docs with everything else that the expert had read, for $0.40 to $0.90 a run. All 14 problems that it found in its first run were real, and it found 5 of 5 planted contradictions, all of them clear ones. It was deleted all the same, before it was ever switched on, because the ordinary reviews of the docs had flagged about 75 possible mistakes without it, and it had about 1,850 lines with its tests. If contradictions between pages turn out to do harm that the cold reads miss, bring it back from `NN` PR 972 instead of building it anew.

## Gotchas

- claude -p's total\_cost\_usd and modelUsage for a resumed fork include the source session's cost. Price a fork from its own new assistant messages in its transcript.
- Word count underestimates this corpus's tokens by half; measure tokens with the model.
- Don't add a rule about `#not_user_approved` or planned text to the expert's prompt: it doesn't improve the answers.
- git ls-tree takes paths, not globs, so docs/\*.md lists nothing. git log and git diff do take globs, and their \* also matches across folders.
- Claude Code writes synthetic assistant messages (model "\<synthetic\>") that make no model call; skip them when pricing a transcript.
- systemctl --user from an agent's shell needs XDG\_RUNTIME\_DIR=/run/user/UID and DBUS\_SESSION\_BUS\_ADDRESS=unix:path=/run/user/UID/bus.
