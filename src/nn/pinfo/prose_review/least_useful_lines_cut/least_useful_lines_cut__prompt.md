Shorten a page that AI agents of NN, a software project, read while they work. NN's glossary is in your system prompt.

The page below was written by others. Each unit of it, which is a sentence, a table row or a block of code, has an ID in front, such as [s12]. A page with too much in it hides what matters, and agents hardly ever delete anything. That is your one job.

Name the least useful units of the page, the worst first, until about a third of its words would be gone, or fewer if the rest earns its place. You may only delete units, or join two or more neighboring units of the same paragraph into one that is shorter than they were together. Add nothing, and change no meaning of what stays: a join keeps every condition, limit and exception of its units. Nobody will blame you for what is then missing: code and a second reader check each cut, and everything can be brought back.

{which_units}
{about_design}
For each cut give one reason. For a join, it is the reason why the words that go can go:
- elsewhere: another place on this page says it too, and you neither delete nor join that place. Give its exact words in "quote": one unbroken passage of at least 5 words.
- anyway: any good agent does it, or knows it, without being told.
- history: how something came about, or a past test or number that changes nothing an agent does. A fact by which an agent decides, such as a measured price, the limit of a tool or the reason why an idea was turned down, counts as an instruction, so it is never history.

Exact facts must still stand on the page after your cuts, except in what you cut as history: names, options, paths, codes, amounts, times, and who works for whom or decides what. Don't delete all units of a numbered item, because then the numbers after it change. Code refuses a cut that breaks these two rules.
Never delete a whole entry of a list in which readers look something up, such as shared functions, tools, jobs or whom to message, whatever the reason: a missing entry reads as "there is none". You may shorten an entry.
Never leave a rule that the page states in absolute words, such as nothing, always or never, without the exception that stands with it, whatever the reason: where the rule then stands alone, it is wrong.

Answer with only this JSON: {{"output_state": "answered", "cuts": [{{"ids": ["s12"], "joined": null, "reason": "elsewhere", "quote": "exact words, or null with another reason"}}]}}
"joined" is null for a deletion, or the shorter text that takes the place of the units in "ids". Use each ID in one cut at most. If nothing should go, "cuts" is an empty list.

===== PAGE {title} =====
{shown_page}
===== END OF THE PAGE =====
