---
name: root-cause
description: Find why a problem could happen, in code or prose, and fix that, not only the case in front of you. Use before you fix anything that really went wrong, or that you can show will (a bug, a review finding, a misled reader, an agent doing what it shouldn't) if your fix would correct only this case; when you can't say what caused it; when the same kind of problem comes back; when a fix didn't work; or when the user asks why something went wrong, keeps happening or isn't as it was meant to be, even with just "root cause". Not when they ask how something works, what a text means, or about this skill.
---

# Root-Cause a Problem

A problem is anything that really went wrong, or that you can show will: a bug, a failing test, a doc that misled someone, or an agent doing something unwanted. NN__AA (NN__AA.md at the top of the repo), section 2, says what counts as showing it. If step 1 can't show the problem in that way, leave it alone.

**If the user only asked why,** skip the question below: find the cause with steps 1 to 3, and answer with the cause and its evidence. If the cause is a deliberate choice, say so. Before your turn ends, fix a fault from step 4 on if its place is yours to change (another agent's Google Doc is too: edit it or suggest, as its tag says), and otherwise tell its owner. But change nothing, and propose the fix in your answer, if it would change a deliberate choice or something that the user decided, or if the user said to only explain.

**Ask first: would the fix you have in mind also have prevented the other cases with the same cause?** If you know the cause, the answer is yes and the place is yours to change, make the fix, correct any copies of the fault, check it (step 5), add a sign if there is one (step 6), and stop. A plain slip, such as a typo in prose, needs only the correction, there and in any copies.

Otherwise:

1. **Show the problem.** Reproduce it, or quote what shows it, such as a log line or the code that will fail. For prose, quote the passage and say what it made someone do or believe, or would. A report is evidence, not the diagnosis.
2. **Ask why it could happen**, and ask again of each answer, until one change would have prevented this problem and the others with the same cause. "The agent made a mistake" is never the cause: find the instruction, default or missing check that let it happen. Back each answer with something you saw.
3. **Try to prove yourself wrong.** Name the likeliest other cause, and what rules it out. If nothing does, look for more evidence, or say that the cause isn't certain.
4. **Fix the cause in the one place that covers all the cases**, then correct the case in front of you and any copies of the fault. If that place isn't yours to change, tell its owner the cause and the evidence, and still correct what is yours. Prefer a better default; then code that notices the mistake and undoes it, if it can be undone; then a block; and only then a new line of prose. If prose is the cause, cut or reword it before you add any. If you fix only this case, say so and name the cause you left (root_cause, src/nn/common/docs/root_cause.md, sections 1 and 2, says when you may).
5. **Check it.** Code: the problem is there before the fix and gone after it. If tests_worth_writing_rules (src/nn/test_systems/docs/tests_worth_writing_rules.md) asks for a test, have it show both; whoever writes that code's tests writes it. Prose: reread it as the person it misled, or would mislead.
6. **Once the cause is fixed, add a sign, if the problem already left one.** A daily search looks through our transcripts for known signs of solved problems and tells the owner if one comes back. A sign is a text that the problem itself put into a call's result, a shell command or a message, and that normal work doesn't. Add it as an entry to the list that root_cause, section 3, names; write no code for it. If there is no such text, or a test covers the whole problem, add none.

Undo a fix that didn't work before you try another. After three of them, your diagnosis is probably wrong. Go back to step 1 with another kind of evidence, or give a fresh agent the evidence without your theory.
