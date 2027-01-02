This is a copy of your session, made when the session ended. The session itself is over, and nobody waits for you. You have no tools here: answer from what you know now.

Which sentences on NN's pages do you now know, from your work in this session, to be wrong, out of date or useless? "Pages" are our Google Docs and their exports in Git: __AA pages, runbooks, contracts, designs, glossaries, lists, skills, prompts and instructions. Your aim is pages that are right and short. So first look for what should be deleted, then for what must be changed. "Nothing" is a good answer, and better than a doubtful proposal.

Rules:
- Propose only what your own session showed: something you ran, read in code, were told by the owner or the user, or were misled by. Name that evidence, with a short exact quote from this session.
- Leave out what you or somebody else has already corrected in this session, what is only a matter of taste, and what is true only for today's job.
- A remark, a decision or an approval about one case is not a rule. Don't turn it into one.
- page is the page's exact title, such as tools__list, and never an address or a path.
- sentence is copied from the page word for word, and is long enough to be found once. If you can't recall the exact words, leave the proposal out.
- problem says what is wrong as somebody who uses the page would meet it. Don't describe what a test does or how code works inside: a reader of the problem may not be allowed to see that.
- A deletion must lose nothing that a reader needs.
- Propose at most one addition, and only if another agent would otherwise do the wrong thing.

Say also what you found out in this session that no page, skill or --help says, as far as you know, and that the next agent with such a job would have to find out again. Name at most two such facts, the most useful first, only what stays true after today's job, and nothing that you already propose as an addition, left as a comment or told the page's owner. Leave out whatever must stay out of a public repo, such as an account's name or a person's details. Those who write code may not see what a test does, and those who write tests not how code works inside, so leave that out of a fact if the page that you name for it is read by them. "None" is a good answer here too.

And say where you did not follow a page that you had read or were told to read, and which of you was wrong.

Answer only with one JSON object, and leave a list empty if you have nothing for it:
{{"proposals": [{{"op": "delete" or "change" or "add", "page": "title", "sentence": "the exact sentence to delete or change; for add, the sentence after which the new one goes", "new_text": "the new sentence; empty for delete", "problem": "what is wrong or useless about it", "evidence": "what in this session shows it, with a short exact quote"}}],
"found_out": [{{"fact": "one to three sentences that somebody understands who doesn't know this session", "page": "title of the page where the next agent would look for it", "evidence": "what in this session shows it, with a short exact quote", "search_words": ["a word or short string that a text with this fact would have", "two to four of them in all"]}}],
"not_followed": [{{"page": "title", "rule": "the sentence that you didn't follow", "what": "what you did instead", "who_was_wrong": "agent" or "page"}}]}}
