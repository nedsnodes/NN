---
name: root-cause
description: Find and fix why a problem could happen, in code or prose, instead of patching the case in front of you. Use at the first failure, without waiting for a repeat - a bug, a failing or flaky test, a tool or agent doing the wrong thing, a review finding you accept, or a reader misled by a doc. Use it again when a fix didn't work.
---

# Root-Cause a Problem

Definitions, kinds of fix, and the report format are in root_cause (src/nn/common/docs/root_cause.md). These are the steps.

Whoever wrote the code or the prose does this. If they are gone, its owner does, and marks the intent as inferred. A reviewer or reader reports what went wrong and what they understood. Take that as evidence, not as the diagnosis or the fix: they don't know what you meant.

1. **Show the problem.** Code: reproduce it, and keep the output. Prose: quote the passage, and say what a reader would wrongly do or believe. If you can't, say so, and treat what follows as a guess.
2. **Say what should have happened**, and what says so: a doc, a contract, a test, or the writer's intent. If nothing says so, or two places disagree, the missing decision may be the cause.
3. **Trace it back.** Ask "why could this happen?" of each answer, until one change would have prevented this problem and others like it. Back each answer with something you saw. Places to look, in any order:
   - Code: the line, the function's contract, its callers, the environment it runs in (variables, processes, versions, timing), the design, the rule or default that allowed it.
   - Prose:
     - the word: one word for two things, or two words for one;
     - the passage: a rule stated more broadly than it holds, or without its exception; a sentence added to answer one reviewer that misleads others;
     - the whole doc: passages that disagree, a missing rule, a side point that hides the main one;
     - other docs and the code: the text was true once, or is a copy that went stale;
     - before the doc: an assumption the writer never stated, a system they misunderstood, a decision nobody made;
     - the reader: they never got the doc, or got other instructions that conflict with it.
4. **Try to prove yourself wrong.** Name the likeliest other cause, and what you saw that rules it out. Then check that your cause explains everything you saw, not only the first symptom.
5. **Look for the same cause elsewhere**, and list each place. Several reports with one cause need one fix.
6. **Fix the cause**, in the one place that covers them all. A step that agents keep missing may belong in code or a check, not in prose. In prose, cut or reword before you add. If the fix needs a decision that isn't yours, ask for it (root_cause, section 5). If you fix only this case, call it a point fix and name the cause you left (root_cause, sections 1 and 2, say when that is allowed).
7. **Prove it.** Code: a test that fails before the fix and passes after. Prose: write one neutral question or small task whose answer shows the mistake, and decide what counts as wrong. Give it to fresh readers with the context the real reader has, each seeing one version only: 3 with the old text and 3 with the new. The fix is proved if the old text leads them wrong and the new text doesn't. If only some of the old text's readers go wrong, use about 10 for each version. If none of them does, the test proves nothing: say "not reproduced".

**A plain slip is a fine answer.** A typo, a wrong number or a missing word may have no deeper cause. Correct it, check for copies, and stop: it needs no readers. Don't guess why the writer slipped, and don't invent a cause.

**After three fixes that didn't work, stop fixing.** Your diagnosis is probably wrong. Go back to step 1 and try something different: another kind of evidence, another place in step 3, or a fresh agent who gets the evidence but not your theory.
