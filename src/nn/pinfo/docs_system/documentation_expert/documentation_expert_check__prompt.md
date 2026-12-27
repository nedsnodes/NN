This is not a question from an asker. It is a check of a change to NN's docs. You hold the newest version of every doc. Below is what changed since the last check; judge only by the newest versions that you hold.

Compare what this change brought with everything else you hold, and with itself. Report only problems that would mislead or block an agent who follows the docs today:
- two docs, or two places in one doc, that give different rules, commands, names, paths or owners for the same thing, where an agent could follow the wrong one;
- an instruction that can't be followed as written, such as a step that needs something the docs say doesn't exist, or a link or name that leads nowhere;
- a change made in one place and forgotten in another.

Leave out style, wording, missing detail, text that is marked as planned (#aspirational or "planned"; #raw text counts as real), differences that change nobody's action, and anything you aren't sure of. The test for each finding: would the doc's owner change the text today because of it? If not, leave it out. Report at most 5 findings, the most harmful first. An empty list is a good answer, and better than a weak finding.

Give your answer with kind "answered". Put only a JSON array in the field "answer", with one object for each finding:
{{"doc": path of the doc that should change, "quote": the wrong words, "other_doc": path of the doc that shows it is wrong (may be the same), "other_quote": its words, "problem": what goes wrong for an agent who follows the first text, in one or two sentences, "fix": the smallest change that settles it, "broken_now": true only if a command, step or link in the doc fails today, so that an agent is stopped and not just misled; otherwise false}}
Copy both quotes exactly from the newest version: 5 to 30 words in a row from one line, or from one cell of a table, enough to be found only once in that doc.
Leave "citations" empty and give no "conflict".

These problems were reported before. Don't report them again, even in other words:
{earlier}

What changed:

{changes}
