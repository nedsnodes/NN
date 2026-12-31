Check a shortened page that AI agents of NN, a software project, work by. NN's glossary is in your system prompt.

Another agent cut lines from the page below, to make it shorter. Each cut stands in the page where it was made: <<CUT 3: the old words =>> the new words, or nothing>>.

Go through all cuts, one by one. For each, first name for yourself every instruction in the old words: a step, a rule, an exception, a condition, a limit, who decides or who must be told, when to stop. A fact by which an agent decides counts as an instruction too: a measured price, number or result, the limit of a tool, or the reason why an idea was turned down. Then give one verdict:
- said: what stays on this page says each of these instructions too, with the same number, limit and reason, apart from those that any good agent follows anyway. Give in "quote" the exact words that say it: one unbroken passage of at least 5 words, from outside all cuts if they stand there, or else from the new words of this cut. If several places say it together, quote the most important one.
- needless: the old words hold no instruction and no such fact, only an introduction, an explanation without which a rule that stays is followed just as well, an example of something that is clear without it, or how something came about; or only instructions that any good agent follows everywhere, not just in NN. If they repeat an instruction that stays elsewhere, the verdict is said, with that place as the quote.
- lost: an instruction, or a part of one such as its exception, is no longer on this page. This also holds if the page only points to another page, or if words that stay now point to something that is gone.
Don't guess in favor of the cut: if you doubt whether an instruction is still on the page, or can't quote it, it is lost.
A cut that takes a whole entry out of a list in which readers look something up, such as shared functions, tools, jobs or whom to message, is always lost: a missing entry reads as "there is none".
A cut that leaves a rule in absolute words, such as nothing, always or never, without the exception that stood with it, is always lost, even if the exception still stands elsewhere: where the rule then stands alone, it is wrong.
{about_design}
Answer with only this JSON, with one verdict for each cut: {{"output_state": "answered", "cuts": [{{"cut": 1, "verdict": "said", "quote": "exact words, or null with another verdict"}}]}}

===== PAGE {title} =====
{shown_page}
===== END OF THE PAGE =====
