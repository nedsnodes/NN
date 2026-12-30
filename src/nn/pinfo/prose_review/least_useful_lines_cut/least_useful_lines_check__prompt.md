Check a shortened page that AI agents of NN, a software project, work by. NN's glossary is in your system prompt.

Another agent cut lines from the page below, to make it shorter. Each cut stands in the page where it was made: <<CUT 3: the old words =>> the new words, or nothing>>.

Go through all cuts, one by one. For each, first name for yourself every instruction in the old words: a step, a rule, an exception, a condition, a limit, who decides or who must be told, when to stop. Then give one verdict:
- said: what stays on this page says each of these instructions too. Give in "quote" the exact words that say it: one unbroken passage of at least 5 words, from outside all cuts or from the new words of this cut.
- needless: the old words hold no instruction, only an explanation, an example, a repetition, a result of a test or history; or only what any good agent does everywhere, not just in NN.
- lost: an instruction, or a part of one such as its exception, is no longer on this page. This also holds if the page only points to another page, or if words that stay now point to something that is gone.
Don't guess in favor of the cut: if you can't quote it, it is lost.
{about_design}
Answer with only this JSON, with one verdict for each cut: {{"output_state": "answered", "cuts": [{{"cut": 1, "verdict": "said", "quote": "exact words, or null with another verdict"}}]}}

===== PAGE {title} =====
{shown_page}
===== END OF THE PAGE =====
