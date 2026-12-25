---
name: cold-read
description: Cold-read an NN doc (a Google Doc or a local file) with fresh reader mini-agents and turn their findings into a change list, triaged and then applied in bulk. Use as soon as you finish writing a doc, or a rewrite that changes more than 30 words; before you ask the user to read or review a doc whose current draft hasn't had the cold read it needs (fast or full, as NN_glossary says for its subtype); when someone asks for a cold read or prose review; and before sending an opening brief to another agent.
---

# Cold-Read a Doc

Policy (tiers, when a Full cross-family read is required, review stamps) is in prose_review__AA (src/nn/PIA/prose_review/prose_review__AA.md). This skill is the fast cold read.

1. Run the readers. From your worktree:
   `uv run python -m nn.PIA.prose_review.cold_read.cold_read_change_list_write --doc DOC-ID --change-list-file CHANGES.json`
   For a local file, pass `--file PATH` instead of `--doc`, and add `--title TITLE` when the file's name isn't the doc's title: each reader is told the doc's title, what its subtype means, its header line and what each tag in it means. The default reader is fast-clarify. For a core spec or a doc going to the user, add `--reader fast-clarify --reader defect-hunt`. A second reader on the same model is not a cross-family pass, so a Full read still needs one, as the runbook says: give the other company's model CHANGES__READER__brief.md, which holds everything this run's reader was given.
   For a doc every agent applies (naming_rules, NN_glossary, AGENTS.md, NN_principles) or a newcomer doc, also run it with `--zero-context` and a change-list file with another stem, such as CHANGES_zero.json, since the first run's briefs and reports are named after its stem. Triage and apply both runs' change lists before step 4. In this mode the readers then get only the doc's text and that metadata, with no AGENTS.md, glossary or naming rules. Expect many more findings, because a zero-context reader flags every term the doc leaves undefined.
   - Whatever the exit code, each reader's whole report is in CHANGES__READER__report.md next to CHANGES.json (the output's readers list gives each report_file). fast-clarify's report opens with the doc's sentences, numbered, and its restatement of each one. Read the restatement: where it differs from what the doc means to say, the doc is unclear there, so fix it or add a comment, even when no finding flagged it.
   - Whatever the exit code, the output's undefined list names the doc's tags and subtype that the glossary doesn't define. Replace each with one it defines, or ask the glossary's owner, named in its header, to define it.
   - Exit 0 means the doc read clean. Check the restatement, then go to step 4.
   - Exit 1 means the findings are in CHANGES.json. The output's unplaced list holds findings whose anchors could not be placed; read them too.
   - Exit 2 means an error. Follow the instruction in the output's reasons.
2. Triage CHANGES.json. It is raw: about half of a reader's findings are minor, and about 1 in 10 is wrong.
   - Read the doc's open comment threads (`nn-gdocs --account ACCOUNT read DOC-ID`), and drop findings they already raise.
   - Drop wrong and minor findings. Keep a finding only if a reader could be misled, blocked or left guessing.
   - A finding that begins "Bad name:" gives what a newcomer would guess the name means. If this doc introduces the name and nothing else uses it yet (check with `git grep`), rename it now to a name that follows naming__AA and isn't taken. If other docs or code already use it, don't rename it: send pia_manager the name, the guess, a better name and how many files use it. Drop the finding if the user chose that name.
   - On an #edit doc, turn each clear fix into a `{"op": "replace", "find": OLD, "text": NEW}` change. Keep a finding as a comment only when its fix needs the author's or the user's judgment.
   - Write each fix to be correct, clear, concise and direct, in plain English. When a finding says that a statement is too general or too strong, make the statement more specific: say exactly what the writer meant. Don't soften it with words such as "can", "usually" or "mostly". If you can't tell what the writer meant, keep the finding as a comment that asks.
   - On a #suggest doc, everything stays a comment (or becomes a Suggested Edit, which the applier makes from a replace change).
3. Apply the triaged change list: first `nn-gdocs --account ACCOUNT change-list-apply DOC-ID --changes CHANGES.json --dry-run`, then the same command without `--dry-run`. A refused change comes back with its reason: fix its anchor and send only that change again. If `nn-gdocs change-list-apply --help` fails, your nn-gdocs is older than the applier. Until it is updated, apply each change by hand with `nn-gdocs comment` or `nn-gdocs edit-replace`.
4. Stamp the time in the doc's header, in UTC and to the minute, like this: `#last_fast_review: 2026-12-24T15:36Z`. Use the time when you applied the fixes, or when the read ended if nothing needed fixing (see the runbook, step 5). `date -u +%Y-%m-%dT%H:%MZ` prints the time now. Replace the header's old value, including `pending` and the old spelling `#last-fast-review`, so that the tag is there only once. Edit the header directly, on a #suggest doc too.
