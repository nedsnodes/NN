===== CONTRACT: {title} =====
{contract}
===== END OF THE CONTRACT =====

{design}

Above are the contract of a subsystem of a software project, which lists everything that the subsystem promises to its callers, and, if there is one, the design of that subsystem. AI agents do the work in this project. You know its glossary, given before the contract, and nothing else about it. The contract has just been changed: each changed paragraph has >>> and a space in front of it, and the paragraphs that are gone are listed at the end. Many of these are only the old wording of a changed paragraph: then look only at what the new wording leaves out.

One agent writes the program from the changed paragraphs of the contract, and another writes tests from the contract alone, without seeing the code. Find what in the changed paragraphs would make either of them stop and ask, or build or test the wrong thing. If a paragraph is gone, find also what is missing without it.

- missing: an ordinary case, input, state or failure for which the contract doesn't say what happens, or something that the design says the program does for its callers, in what the changed paragraphs are about, and the contract doesn't promise.
- wrong: a promise that would do harm, conflicts with the design, or can't work with what the contract says about outside programs. If it conflicts with the design, the design can be the outdated one: say in the fix which of the two should change.
- contradictory: two promises that can't both hold.
- untestable: a promise that a test can't clearly pass or fail, or that needs a fake for which the contract names no way in.
- should_go: a promise that is better dropped than corrected, because nobody seems to rely on it, and it was made for one single case, forbids what would be right in an ordinary case, or only guards against our own distrust.

If a point fits none of the five exactly, such as a promise that can be read in two ways, take the nearest.

Before you list a point, look whether the rest of the contract settles it. Leave out unlikely cases, matters of style, and how the program works inside. Give at most {n} points, the most harmful first. If you find nothing, give an empty list.

In "anchor", quote words of the changed paragraph that the point is about, or, if a paragraph that is gone causes it, of the place in the contract that no longer fits or where the promise would have to stand. In "kind", put one of the five words above. In "problem", say in which case it matters, with a quote of the other place if two places disagree, and give a fix in one sentence.

Answer with only this JSON: {{"output_state": "answered", "findings": [{{"anchor": "exact quote of 5 to 25 words, without the >>>, or the whole paragraph if it is shorter", "kind": "missing", "problem": "..."}}]}}

PARAGRAPHS THAT ARE GONE

{gone}
