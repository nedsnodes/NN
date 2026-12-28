---
name: root-cause
description: Find why a problem could happen, in code or prose, and fix that instead of the case in front of you. Use before you fix anything that really went wrong, or that you can show will (a bug, a review finding, a misled reader, an agent doing what it shouldn't) if your fix would correct only this case; when you can't say what caused it; when the same kind of problem comes back; or when a fix didn't work.
---

# Root-Cause a Problem

A problem is anything that really went wrong, or that you can show will: a bug, a failing test, a doc that misled someone, or an agent doing something unwanted. NN_principles (src/nn/common/docs/NN_principles.md), section 2, says what counts as showing it. Leave alone what doesn't meet that.

**Ask first: would the fix you have in mind also have prevented the others with the same cause?** If yes, make the fix, correct any copies of the fault, check it (step 5), add a sign if there is one (step 6), and stop. A plain slip, such as a typo, needs only the correction, there and in any copies.

If no, or if you can't tell:

1. **Show the problem.** Reproduce it, or quote the log line that shows it. For prose, quote the passage and say what it made someone do, or would. A report is evidence, not the diagnosis.
2. **Ask why it could happen**, and ask again of each answer, until one change would have prevented this problem and the others like it. "The agent made a mistake" is never the cause: find the instruction, default or missing check that let it happen. Back each answer with something you saw.
3. **Try to prove yourself wrong.** Name the likeliest other cause, and what rules it out.
4. **Fix the cause in the one place that covers all the cases**, then correct the case in front of you and any copies of the fault. If that place isn't yours to change, tell its owner. Prefer a better default; then code that notices the mistake and undoes it, if it can be undone; then a block; and only then a line of prose. In prose, cut or reword before you add. If you fix only this case, say so and name the cause you left (root_cause, src/nn/common/docs/root_cause.md, sections 1 and 2).
5. **Check it.** Code: the problem is there before the fix and gone after it. A test shows both if tests_worth_writing_rules (src/nn/test_systems/docs/tests_worth_writing_rules.md) asks for one. Prose: reread it as the person it misled, or would mislead.
6. **Add a sign, if the problem already leaves one.** A daily search looks through our transcripts for known signs of solved problems and tells the owner if one comes back. A sign is a text that the problem itself put into a call's result, a shell command or a message, and that normal work doesn't. Add it as an entry to the list that root_cause, section 3, names; write no code for it. If there is no such text, or a test covers the whole problem, add none.

After three fixes that didn't work, your diagnosis is probably wrong. Go back to step 1 with another kind of evidence, or give a fresh agent the evidence without your theory.
