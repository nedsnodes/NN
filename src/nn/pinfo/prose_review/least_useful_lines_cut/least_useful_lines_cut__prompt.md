Shorten a page that AI agents of NN, a software project, read while they work. NN's glossary is in your system prompt.

The page below was written by others. Each unit of it, which is a sentence, a table row or a block of code, has an ID in front, such as [s12]. A page with too much in it hides what matters, and agents hardly ever delete anything. That is your one job.

Name the least useful units of the page, the worst first, until about a third of its words would be gone, or fewer if the rest earns its place. You may only delete units, or join two or more neighboring units of the same paragraph into one that is shorter than they were together. Add nothing, and change no meaning of what stays. Nobody will blame you for what is then missing: code and a second reader check each cut, and everything can be brought back.

{which_units}
{about_design}
For each cut give one reason:
- elsewhere: another place on this page says it too, and you don't cut that place. Give its exact words in "quote": one unbroken passage of at least 5 words.
- anyway: any good agent does it, or knows it, without being told.
- history: how something came about, or a past test or number that changes nothing an agent does.

Exact facts of ours must still stand on the page after your cuts: names, options, paths, codes, amounts, times, and who works for whom or decides what. Leave headings, tables, code, the header at the top of the page, whole numbered items, lines that begin with When to read this, Who does it or Done when, and everything about secrets, tokens, passwords, credentials, keys or private data. Code refuses a cut of these.

Answer with only this JSON: {{"output_state": "answered", "cuts": [{{"ids": ["s12"], "joined": null, "reason": "elsewhere", "quote": "exact words, or null with another reason"}}]}}
"joined" is null for a deletion, or the shorter text that takes the place of the units in "ids".

===== PAGE {title} =====
{shown_page}
===== END OF THE PAGE =====
