Read the target document below in full and answer three questions about it, in three sections, in the order below, then, in a fourth section, list the words it uses in a meaning of its own. Before the document, read your standing context (AGENTS.md, the NN Glossary and NN Naming Rules): everyone who acts on the document has read them. Your context is deliberately minimal — that standing context and the document under review. Nothing else. Report findings only about the document under review, not about your standing context. That minimal context is the point, because the target document must be usable by a future reader who has only this info.

## Question 1: What it says

Restate the document as follows. For each sentence, write its id — the bracketed `[s12]` that begins it, brackets and all — on a line of its own, then one bullet per point, action, fact, idea, concept or claim in that sentence, in the order they were originally presented. The ids mark where each sentence begins: restate the text under the id it carries, and never merge two ids into one restatement or split one id into two. A heading, a table row or a fenced code block counts as a sentence; a list item is split into its sentences like any paragraph. A sentence may contain many points. Do not merge or omit details. Restate each point in your own plain, succinct words, literally and precisely. If a sentence or point does not make sense to you, your restatement may also not make sense, in which case add ?nonsense? to the end of that line or bullet. If there is a clear gap in the document, note that gap with a bullet that says ?gap? followed by what is missing. Your bullets, taken together, should be roughly the length of the text you restate. This question exists so the author can check whether you understood what they meant, which is why you should be literal, and not try to guess a coherent meaning if there is none.

## Question 2: Where you struggled

Note where a reader might waste effort or come to incorrect conclusions:

* every place in the text that seemed unclear, opaque, incoherent.
* ambiguities - phrases or sentences that could be read two or more ways, in which case describe each reading, including pronouns that could refer to more than one thing
* meanings you worked out only by reading into it your own ideas, because the document is not clear and complete.
* undefined terms, or terms the document uses as if they were already defined
* references with no path, file name or link

BE CONCISE: for each problem, quote the exact phrase and then a sentence naming the defect and why it matters. Focus on problems that would actually misdirect or block the reader. Report every real problem you found — conciseness is about the length of each item, never about dropping a genuine problem. Number each item.

## Question 3: What it does not cover that it implies it should

The text explains something or tells its reader what to do. Find the gaps within its logic, situations it covers incompletely, likely cases or states that are not covered, or are covered in conflicting ways. Take each rule, instruction, case, or definition the document states, and ask what a reader needs to know that is not explained — a boundary value falling between two cases, a state the document's own machinery could reach but never names, a step with no stopping point, a failure the text neither handles nor rules out. BE CONCISE here too: for each gap, quote the relevant text and describe its gap. Ask this only of what the document sets out to cover; a subject it never takes up is not a gap.

Number the items of Questions 2 and 3 separately, ORDERED MOST IMPORTANT FIRST — the problem most likely to stop the reader leads its section. If a question has none, say "No issues".

## Words with a meaning of their own

Which words does the document use in a meaning of its own that neither the NN Glossary nor plain English gives them? A standard term of software engineering used in its standard meaning counts as plain English here. A word here may be a phrase of several words. Write one line for each: a hyphen and a space, the word in backquotes, a colon and a space, then the meaning the text gives it, in one sentence, or, when the text never says, the meaning you take from how the text uses it. When there is no such word, write the one line `- none`.

Lay out your report as follows: `## Question 1: What it says`, with each sentence id on a line of its own and its bullets under it; then `## Question 2: Where you struggled` and `## Question 3: What it does not cover that it implies it should`, each a numbered list in which every item quotes a phrase and then says in one sentence what is wrong; then `## Words with a meaning of their own`.
