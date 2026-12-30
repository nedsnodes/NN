Owner: code_review_system_manager

Parent: [NN\_\_AA](../../../../NN__AA.md)

Read to use: [code\_review\_\_runbook](../../design_to_main/code_review/docs/code_review__runbook.md) (what to do with a review's findings)

---

## 1. What a Root Cause Is

A root cause is the reason a defect could happen at all: the earliest point in the chain of causes where one change would have prevented this defect and the others like it. "The agent made a mistake" or "the test was wrong" is never a root cause. Ask why the system let that happen, and keep asking.

NN's rule: always fix the root cause. If the cause is something we can't change, such as an outside tool, do what the second table in section 2 says instead. A fix for only the case in front of you (a point fix) is allowed only when you must stop an active outage, or when the case still needs repair after the root-cause fix, such as bad data that was already written. When you do, say so and name the root cause, or say that you could not find it. A plain slip, such as a typo, may have no deeper cause: then just correct it. If something is still broken and you can't find the cause yet, keep looking, and use a workaround (section 2) in the meantime. If nothing is broken any more and you can't reproduce the failure or find its cause, don't guess at a fix. Record what you saw and what you ruled out in a GitHub issue, so that the next occurrence adds evidence.

## 2. Kinds of Fix (and How They Differ)

| **Kind of fix** | **What it changes** | **When it is allowed** | **Tag** |
| --- | --- | --- | --- |
| point fix | Only the case in front of you, not the cause | To correct a plain slip that has no deeper cause, to stop an active outage until the root-cause fix, or to repair what is still broken after that fix | `none` |
| root-cause fix | The cause itself, so this defect and its siblings cannot recur | Always the default | `none` |
| workaround | Neither the case nor the cause, though we could change the cause: it avoids triggering the defect (skip, retry, alternate path) | Only temporarily, and paired with a GitHub issue (`GHI`) for the root-cause fix | `none` |

Some gaps get no fix. That holds for a failure for which nobody can show a real case ([NN\_\_AA](../../../../NN__AA.md), section 2), and for a guard that would cost more than the failure it prevents ([tool\_and\_meta\_tool\_writing\_\_AA](../../tools/tool_and_meta_tool_writing__AA.md), section 6). Code that does the wrong thing in ordinary use is never such a gap: fix it. If others would report the gap again, list it beside the part that has it, with the tag `#kiss` (kept simple on purpose). Don't report a gap that is listed like that, unless you can show what the list didn't know: that the failure really happens, or that it costs more than was thought.

"Patch" is not an NN kind of fix. In Git and Unix a patch is a diff, so the word is ambiguous. Name the kind of fix from the table instead.

What to do depends on where the cause is. You don't need to say which of these rows a problem is in.

| **Where the cause is** | **What to do** |
| --- | --- |
| Something we can change: code, tools, docs, instructions, data, settings, or a decision nobody has made | Fix it there. If only the `user` can (a payment, also when a service's credits have run out, a sign-in, an account), tell nn-leader at once, and look for a change that makes it unnecessary next time |
| Something we can't change: an outside tool, API, model, hardware or network that doesn't work as we expected and isn't only down for now, as the next row defines it | Make our side cope with it or stop depending on it (this counts as the root-cause fix), add a test that notices when it changes (`outside_dependency_test` in [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md)), and, if it is a defect, report it to its owner once the user has approved the message (AGENTS) |
| Something outside that is down for now, such as GitHub. The part that we need worked before, and now fails even in its simplest use, such as the smallest call, and not because of our own login. If that lasts more than a day, or its owner says that it is gone for good, go by the row above | Tell the `user` through nn-leader, and do other work until that simplest use works again. Cope with it in our code only if it has been down before, and if waiting for it would cost more over 1000 days than the code (`NN_value` in [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md)) |

## 3. How to Find a Root Cause

1. Collect evidence: reproduce the failure, and cite what you saw (log line, command output, file and section) using an `NN_citation`. For prose, quote the passage and say what a reader would wrongly do or believe. A reviewer's report is evidence, not the diagnosis: whoever wrote the code or the prose finds the cause. If the writer is gone, the owner of the code or prose finds it.
2. Name the violated expectation, and the doc, contract or test that defines it. If nothing defines it, or two places disagree, the missing decision may be the cause.
3. Walk the chain backwards. For each cause ask "why could this happen?" until you reach the earliest unsupported assumption, missing rule, or missing check. For prose, the cause may be in the word, the passage, the whole doc or another doc, or come before the doc, such as a decision nobody made.
4. Before you decide on the fix, ask: where else does the same thing happen? Search for the other places where the same cause acts, such as every caller of the code or every copy of the text. A root-cause fix covers them too.
5. Choose the strongest place for the fix that is practical, in this order: a better structure or default; `undo_and_fix`, if the mistake can be undone; a block (start with a `reminder_block`, and use a stricter one only if the reminder hasn't worked); a line of prose. [NN\_\_AA](../../../../NN__AA.md), section 7, says why `undo_and_fix` comes before a block, and when to add a block to it. Put barriers at the exits, for what leaves NN, because that can't be undone.
6. Check that the problem is there before the fix and gone after it. If [tests\_worth\_writing\_rules](../../test_systems/docs/tests_worth_writing_rules.md) asks for a test, let the test show both. For prose, reread the new text as the person whom the old text misled.
7. Add a sign if code could see the problem happen again in our transcripts: an exact text in a call's result, a shell command or a message. It describes the problem, not the one event. Put it in src/nn/operations/maintenance/recurrence\_patterns/recurrence\_patterns.json, in the pull request with the fix, and run uv run python -m nn.operations.maintenance.recurrence\_patterns --check ID: it must find the case from before the fix. In the sign's field fixed, put the time of the merge, as your closest guess in UTC: the search ignores what came before it and in the 2 hours after it, when agents may still run the old code. A daily search then tells the owner if the problem comes back. If the same text also turns up in normal work, give the sign a question that can be answered from the text alone, with yes if it is the problem: a cheap model answers it for each hit. Add no sign if a test already covers the whole problem. A problem that you decide not to fix can have a sign too. The fields are in maintenance\_\_contract (Drive only), section 15.

## 4. Root-Cause Report

A root-cause report (in a `GHI`, PR description or review) states: what was observed and the evidence; the mechanism; which expectation was violated and which document defines it; the causal chain; which other causes you ruled out, and how; the earliest unsupported assumption, missing rule or missing check; where else the same thing happens, how you searched, and whether the fix covers it; where the fix belongs; the sign you added, or why there is none; and what the user must decide, if anything. Many diagnoses need no decision from the user, so don't force one.

A PR description that fixes a defect names the cause that the change removes, and cites the exact place it was in, such as a line of code or a sentence in a doc. If it was in no one place, such as a missing rule, say what was missing and where it now is. If the root cause stays, say why, and cite where the cause still is, with a `#follow_up` link to the `GHI` or PR that will fix it. Cite a spot in a file by its path, nearest heading and a short exact quote, not by line number ([citations\_\_best\_practices](../../pinfo/docs_system/docs/citations__best_practices.md)).

## 5. Asking the User for a Decision

When a bug, or a question about what the code should do, needs the user's decision, the agent team does the analysis first so the user only has to choose. The agents agree on the request among themselves before it reaches the user. Most bugs need no decision from the user: a typo, or a fix the rules already settle, never does. A request states:

1\. The problem, with evidence (an `NN_citation`) and its root cause, if known.

2\. The ideal behavior the team recommends, and why.

3\. The downside of that recommendation.

4\. The options, each with its expected `NN_cost` and `NN_savings`: always "do nothing" and "fix as recommended", plus any creative or bold alternative worth weighing. If more than one option is good, rank them, and recommend the first.

5\. The recommendation, in one sentence the user can answer with yes or no.

When you compare the options, weigh the user's attention first (the most expensive resource), then agent tokens and time, then the risk of a costly outcome, such as lost data or a leaked secret. Add each request to user\_tasks\_\_list (Drive only), as [user\_tasks\_list\_updating\_\_runbook](../../user_experience/docs/user_tasks_list_updating__runbook.md) says. When the user answers, change the text or code that the answer affects, so that it says how things work now and why ([pinfo\_\_runbook](../../pinfo/docs/pinfo__runbook.md), Put Something in Its Place). If the answer changes nothing, record it only where the question is likely to come up again.

## Gotchas

- Stopping at the first "why". The first answer is usually a symptom.
- Blaming the agent. Ask what rule, default or check would have stopped any agent from making the same mistake.
- Fixing the test instead of the code. A failing test is evidence; change it only when the test itself is wrong.
- Inventing a cause. A plain slip, such as a typo or a wrong number, may have no deeper one: correct it, check for copies, and stop.
- Waiting for a pattern, or stacking point fixes. Look for the cause at the first failure. If 3 fixes haven't worked, the diagnosis is probably wrong: stop, and try something different.

Reference (obsolete v1, for history only): [nedsnodes SDLC terms](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-sdlc-terms.md) · [AI-native objective: review and root-cause routing](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-ai-native-software-development-objective.md)
