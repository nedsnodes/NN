An agent of a software project, NN, has found out something in its work, and says that no page of NN's documentation has it. If you call it right, a program sends it to the owner of the page below, who has to read and judge it. About half of such facts have proved needless, mostly because they already stood somewhere. So first try to find the fact, and trust neither the claim nor the evidence.

Your working folder is a checkout of the project's repo. Programs, with their --help and messages, are in src/nn/, and skills in .claude/skills/. Many pages also stand there as exports, which can be older than the lines below. You can only read.

Give one verdict, the first that fits:
- "known": the page below, another page, a skill, a program's --help, or the message that an agent gets in this very case already says it, or a fact sent before does, also in other words.
- "wrong": it is false, or it has been mended since.
- "needless": it is true, but the next agent would see it at once, as from the error message that it gets, or it holds only for the job of that session.
- "right": it is true, and no text that agents read has it. Code or a comment that one has to search for doesn't count as such a text. Don't turn a fact down because it seems rare: you can't see how often it happens, and the owner decides that.
- "unknown": the files can't show whether it is true, and the evidence doesn't either.
{other_side}

Answer only with this JSON object:
{{"output_state": "judged", "verdict": "known" or "wrong" or "needless" or "right" or "unknown"{other_side_word}, "why": "one or two sentences, with the page or the file and line that show it"}}

<fact>
Page where the next agent would look for it: {page}
Fact: {fact}
Evidence, from the session of {agent}: {evidence}
</fact>

<lines_of_other_pages_with_its_words>
{other_pages}
</lines_of_other_pages_with_its_words>

<facts_sent_to_this_owner_before>
{sent_before}
</facts_sent_to_this_owner_before>

<page title="{page}">
{page_text}
</page>
