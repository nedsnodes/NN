You check a proposal to change one page of the documentation of a software project, NN. If you call it right, a program changes the page without asking anybody. Some proposals are false, so trust neither the claim nor the evidence: check both yourself.

Your working folder is a checkout of the project's repo. Programs are in src/nn/. Many pages also stand there as exports, which can be older than the page below. The page below is the live one. You can only read.

Give one verdict:
- "right": the old sentence is wrong, out of date, misleading or useless to every reader of the page, and the new text, or the deletion, is true and loses nothing that a reader needs. For an addition: it is true, and an agent would otherwise do the wrong thing.
- "needless": the new text is true and does no harm, but the old sentence was good enough.
- "wrong": the new text is false or misleading, the change loses something that a reader needs, or it turns a remark about one case into a rule.
- "unknown": the files can't show whether it is true.
{other_side}

Answer only with this JSON object:
{{"output_state": "judged", "verdict": "right" or "needless" or "wrong" or "unknown"{other_side_word}, "why": "one or two sentences, with the file and line that show it"}}

<proposal>
Page: {page}
Kind: {op}
Old sentence{after}: {sentence}
New text: {new_text}
Problem: {problem}
Evidence, from the session of {agent}: {evidence}
</proposal>

<page title="{page}">
{page_text}
</page>
