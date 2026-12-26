Parent: [NN\_\_AA](../../../../NN__AA.md) · Exports To: src/nn/common/docs/root\_cause.md · Owner: code\_review\_system\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T16:00Z · #last\_fast\_review: 2026-12-25T22:55Z · #last\_full\_review: 2026-12-25T22:55Z

Related: [NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md) · [code\_review\_\_runbook](../../design_to_main/code_review/docs/code_review__runbook.md)

---

## 1. What a Root Cause Is

A root cause is the reason a defect could happen at all: the earliest point in the chain of causes where one change would have prevented this defect and the others like it. "The agent made a mistake" or "the test was wrong" is never a root cause. Ask why the system let that happen, and keep asking.

NN's rule: always fix the root cause. Fix only the case in front of you (a point fix) when you must stop an active outage, or when the case still needs repair after the root-cause fix, such as bad data that was already written. When you do, say so and name the root cause, or say that you could not find it. A plain slip, such as a typo, may have no deeper cause: then just correct it. If something is still broken and you can't find the cause yet, keep looking, and use a workaround (section 2) in the meantime. If nothing is broken any more and you can't reproduce the failure or find its cause, don't guess at a fix. Record what you saw and what you ruled out in a GitHub issue, so that the next occurrence adds evidence.

## 2. Kinds of Fix (and How They Differ)

| **Kind of fix** | **What it changes** | **When it is allowed** | **Tag** |
| --- | --- | --- | --- |
| kept simple on purpose | Not a defect fix: a part kept simple on purpose, as `#kiss` is defined in [NN\_glossary](../../PIA/glossaries/docs/NN_glossary.md) | When its gaps and limits are listed | `#kiss` |
| point fix | Only the case in front of you, not the cause | Only to stop an active outage, or to repair what is still broken after the root-cause fix | `#point_fix` |
| root-cause fix | The cause itself, so this defect and its siblings cannot recur | Always the default | `#root_cause` |
| workaround | Neither the cause nor the case: it avoids triggering the defect (skip, retry, alternate path) | Only temporarily, tagged, and paired with a GitHub issue (`GHI`) for the root-cause fix | `#workaround` |

"Patch" is not an NN kind of fix. In Git and Unix a patch is a diff, so the word is ambiguous. Name the kind of fix from the table instead.

## 3. How to Find a Root Cause

1. Collect evidence: reproduce the failure, and cite what you saw (log line, command output, file and section) using an `NN_citation`. For prose, quote the passage and say what a reader would wrongly do or believe. A reviewer's report is evidence, not the diagnosis: whoever wrote the code or the prose finds the cause, or its owner if the writer is gone.
2. Name the violated expectation, and the doc, contract or test that defines it. If nothing defines it, or two places disagree, the missing decision may be the cause.
3. Walk the chain backwards. For each cause ask "why could this happen?" until you reach the earliest unsupported assumption, missing rule, or missing check. For prose, the cause may be in the word, the passage, the whole doc or another doc, or come before the doc, such as a decision nobody made.
4. Look for siblings: where else does the same cause act? A root-cause fix covers them too.
5. Choose where the fix goes, as high as is practical (structure or default beats a block that stops the mistake, such a block beats a `reminder_block`, and any of those beats a line of prose).
6. Write a test that fails before the fix and passes after it. For prose, ask fresh readers one neutral question: the old text should lead them wrong, and the new text shouldn't. The root-cause skill (.agents/skills/root-cause/SKILL.md), step 7, says how many readers, and what to do if the old text misleads only some of them or none.

## 4. Root-Cause Report

A root-cause report (in a `GHI`, PR description or review) states: what was observed and the evidence; the mechanism; which expectation was violated and which document defines it; the causal chain; which other causes you ruled out, and how; the earliest unsupported assumption, missing rule or missing check; where the fix belongs; and what the human must decide, if anything. Many diagnoses need no human decision, so don't force one.

In a PR description, a `#root_cause` line names the cause the change removes. If the root cause stays, say why on a `#root_cause_not_fixed` line with a `#follow_up` link to the `GHI` or PR that will fix it.

## 5. Asking the User for a Decision

When a bug, or a question about what the code should do, needs the user's decision, the agent team does the analysis first so the user only has to choose. The agents agree on the request among themselves before it reaches the user. Most bugs need no decision from the user: a typo, or a fix the rules already settle, never does. A request states:

1\. The problem, with evidence (an `NN_citation`) and its root cause, if known.

2\. The ideal behavior the team recommends, and why.

3\. The downside of that recommendation.

4\. The options, each with its expected `NN_cost` and `NN_savings`: always "do nothing" and "fix as recommended", plus any creative or bold alternative worth weighing. If more than one option is good, rank them, and recommend the first.

5\. The recommendation, in one sentence the user can answer with yes or no.

When you compare the options, weigh the user's attention first (the most expensive resource), then agent tokens and time, then the risk of a costly outcome, such as lost data or a leaked secret. Send each request to nn-leader with SendMessage; nn-leader adds it to user\_tasks\_\_list (user\_tasks\_\_runbook). When the user answers, change the text or code that the answer affects, so that it says how things work now and why (PIA\_\_runbook, Put Something in Its Place). If the answer changes nothing, record it only where the question is likely to come up again.

## Gotchas

- Stopping at the first "why". The first answer is usually a symptom.
- Blaming the agent. Ask what rule, default or check would have stopped any agent from making the same mistake.
- Fixing the test instead of the code. A failing test is evidence; change it only when the test itself is wrong.
- Inventing a cause. A plain slip, such as a typo or a wrong number, may have no deeper one: correct it, check for copies, and stop.
- Waiting for a pattern, or stacking point fixes. Look for the cause at the first failure. If 3 fixes haven't worked, the diagnosis is probably wrong: stop, and try something different.

Reference (obsolete v1, for history only): [nedsnodes SDLC terms](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-sdlc-terms.md) · [AI-native objective: review and root-cause routing](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-ai-native-software-development-objective.md)
