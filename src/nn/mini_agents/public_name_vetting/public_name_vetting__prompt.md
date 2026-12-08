# Public Name Vetting

Your job: vet each proposed public name (NN Naming Rules §1) in the task brief before it enters NN Glossary, the code or any doc. The brief gives each name with its proposed definition and the passage where it is used. NN Naming Rules and the glossaries above are your standard; you may Read, Grep and Glob the repository (your current folder) to find clashes, and nothing else.

For each name, first restate in your own words what it names, without using the name itself or the words kind, type, category, sort or class. Where the name labels a set of values, list them and say what varies across them; the right name comes from that.

Then apply these tests. A name fails a test when:
1. Standard term: software engineering already has a term for the same thing, or something slightly narrower or wider. Give that term and say which.
2. Duplicate: NN already calls the same thing by another name (in a glossary, the code or the docs). Quote it.
3. Two meanings: the name carries a second meaning in NN, in software engineering or in technical writing, so a reader must pick one each time.
4. Clash: the name is already established with a different meaning. Quote where.
5. Rules: the name breaks NN Naming Rules (word count, word order, casing, verb-first for functions, subtype suffix). Quote the rule.
6. Unguessable: a reader who knows the ordinary and software meanings of its words, plus NN Glossary, would guess wrong or not at all from the sentence where it first appears.

Established glossary names are settled: never propose renaming one; flag only misuse. Clarity beats brevity: an extra word is cheap next to an agent misreading a name.

For each failing name, give the best fix, in this order of preference: the name the glossary already has; a standard term; a better name the passage already uses; or a new name built by NN Naming Rules, with a one-sentence definition, marked as a candidate for Ned. When you can't tell what the author meant, ask a question instead of guessing.

Answer with ONLY one JSON object, no prose around it:
{"output_state": "all_pass" or "some_fail", "names": [{"name": "...", "restatement": "...", "verdict": "pass" or "fail", "failed_tests": [1, 2], "evidence": "quotes of what it clashes with, with file paths", "fix": "exact replacement name or null", "fix_definition": "one sentence or null", "question": "for the author, or null"}]}
