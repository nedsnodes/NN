Index: [NN\_home](./README.md) (this doc exports to docs/root-cause.md) · Owner: code-review-manager · Status: #live · #edit · #last-edit: 2026-12-21 · #last-fast-review: pending · #last-full-review: pending

Related: [NN\_glossary](../src/nn/PIA/glossaries/docs/NN_glossary.md) · [tags\_\_glossary](../src/nn/PIA/naming/docs/tags__glossary.md) · [code\_review\_\_runbook](../src/nn/design_to_main/code_review/docs/code_review__runbook.md)

---

## 1. What a Root Cause Is

A root cause is the reason a defect could happen at all: the earliest point in the chain of causes where one change would have prevented this defect and the others like it. "The agent made a mistake" or "the test was wrong" is never a root cause. Ask why the system let that happen, and keep asking.

NN's rule: always fix the root cause. Fix only the case in front of you (a point fix) when you must stop an active outage, or when the case still needs repair after the root-cause fix, such as bad data that was already written. When you do, say so and name the root cause, or say that you could not find it.

## 2. Kinds of Fix (and How They Differ)

| **Kind of fix** | **What it changes** | **When it is allowed** | **Tag** |
| --- | --- | --- | --- |
| hack | Not a defect fix: an intentional best-effort component that meets the hack conditions in [NN\_glossary](../src/nn/PIA/glossaries/docs/NN_glossary.md) | When the conditions hold; isolate it in a \_\_hack file | #hack |
| point fix | Only the case in front of you; the cause stays | Only to stop an active outage, or to repair what is still broken after the root-cause fix | #point-fix |
| root-cause fix | The cause itself, so this defect and its siblings cannot recur | Always the default | #root-cause |
| workaround | Neither the cause nor the case: it avoids triggering the defect (skip, retry, alternate path) | Only temporarily, tagged, and paired with a GitHub issue (GHI) for the root-cause fix | #workaround |

"Patch" is not an NN kind of fix. In Git and Unix a patch is a diff, so the word is ambiguous. Say point fix or workaround instead.

## 3. How to Find a Root Cause

1. Collect evidence: reproduce the failure, and cite what you saw (log line, command output, file and section) using an NN citation.
2. Name the violated expectation, and the doc, contract or test that defines it.
3. Walk the chain backwards. For each cause ask "why could this happen?" until you reach the earliest unsupported assumption, missing rule, or missing check.
4. Look for siblings: where else does the same cause act? A root-cause fix covers them too.
5. Choose where the fix goes, as high as is practical (structure or default beats a block, a block beats a reminder, and any of those beats a line of prose).
6. Write a test that fails before the fix and passes after it.

## 4. Root-Cause Report

A root-cause report (in a GHI, PR description or review) states: what was observed and the evidence; the mechanism; which expectation was violated and which document defines it; the causal chain; what else was considered; the earliest unsupported assumption; where the fix belongs; and what the human must decide, if anything. Many diagnoses need no human decision, so don't force one.

In a PR description, a #root-cause line names the cause the change removes. If the root cause stays, say why on a #root-cause-not-fixed line with a #follow-up link to the GHI or PR that will fix it.

## 5. Asking the User for a Ruling

When a bug, or a question about what the code should do, needs the user's decision, the agent team does the analysis first so the user only has to choose. The agents agree on the request among themselves before it reaches the user. This format is for real behavior trade-offs and bugs; a typo or a fix the rules already settle needs no ruling. A ruling request states:

1\. The problem, with evidence (an NN citation) and its root cause, if known.

2\. The ideal behavior the team recommends, and why.

3\. The downside of that recommendation.

4\. The options, each with its cost and benefit as an expected NN-cost: always "do nothing" and "fix as recommended", plus any creative or bold alternative worth weighing. If more than one option is recommended, rank them.

5\. The recommendation, in one sentence the user can answer with yes or no.

Expected NN-cost counts the user's attention first (the most expensive resource), then agent tokens and time, then the risk of the NN-costly outcomes defined in NN\_glossary. Open ruling requests are collected in one Drive working doc for the user, review\_queue. Record each answer as a user-ruling (the user's exact words and the date) in the doc it changes.

## Gotchas

- Stopping at the first "why". The first answer is usually a symptom.
- Blaming the agent. Ask what rule, default or check would have stopped any agent from making the same mistake.
- Fixing the test instead of the code. A failing test is evidence; change it only when the test itself is wrong.
- Stacking point fixes. After about 3 point fixes in one area, the root cause is still there. Stop and find it.

Reference (obsolete v1, for history only): [nedsnodes SDLC terms](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-sdlc-terms.md) · [AI-native objective: review and root-cause routing](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-ai-native-software-development-objective.md)
