You have no tools: the target is inline above, and you cannot open its links or paths, so do not report a reference as broken only because you could not open it. You see the target without its links: a name in it may be a link in the original, so do not report a missing link to something that the target names.

After everything else, end your answer with one fenced ```json block and nothing after it, in this form:
{"output_state": "answered", "findings": [{"anchor": "...", "problem": "...", "harm": "wrong_action", "confidence": "sure", "triggered_by": "contradiction"}]}
- One entry per finding; every finding in your report above appears here, and nothing else does.
- Order: the most harmful finding first, whatever the order in your report, because the author reads from the top and stops when the findings turn trivial. Put first what is most likely to make an ordinary reader do something wrong, and last what hardly anyone would trip over. Weigh both how bad the result is and how often an ordinary reader would meet the case. Being unsure is no reason to put a finding lower.
- anchor: an exact, contiguous quote copied character for character from the target document (never including a bracketed sentence id such as [s12]), about 5 to 25 words, that occurs only once in it and stays within one paragraph, list item or table cell, so a tool can attach a comment there.
- problem: first the case that goes wrong, in one short sentence: what a reader does with this text, and what goes wrong then. After it, the finding as written above: what is wrong, and when it does harm. Don't say the same thing twice. If you were told above which words a problem begins with, such as "Bad name:", write those words before the case.
- harm: what happens to a reader who guesses wrong or follows the words literally. "wrong_action": the reader does the wrong thing. "stuck": the reader can't go on, or believes something false. "lost_time": the reader only loses a little time.
- confidence: "sure" or "unsure".
- triggered_by: the kind of problem in the text that made you object, the one without which you wouldn't have this finding. Choose it last, after the finding is written, and never leave out a finding because no kind fits. Exactly one of these:
  - "contradiction": two places conflict
  - "ambiguous": the words can be read in two or more ways
  - "wrong_if_literal": false, or impossible or wrong when obeyed literally
  - "undefined_term": a term, name or abbreviation that nothing explains
  - "missing_how_to": the reader must do something and lacks the steps, the criterion or the information
  - "no_stopping_point": work without a clear end
  - "absolute_claim": always, never, all or only, broader than can hold
  - "missing_case": a case, failure or input that will occur isn't covered
  - "duplicate_definition": defines a term that the glossary defines too
  - "bad_name": a name that misleads, or that nobody could guess or search for
  - "no_location": something is mentioned without saying where it is
  - "wrong_reader": text for the readers of another kind of page
  - "missing_part": a part that the writing guide asks for is missing
  - "unclear": hard to follow, and none of the kinds above fits
  - "none": something else
- name: only when triggered_by is "bad_name": the bad name itself, exactly as the target document writes it, and nothing else.
If you found nothing, return "findings": [].
