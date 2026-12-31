
The user has changed many words of the page that the start of this message links since its last full review, and has been quiet for 10 minutes. So take its text as finished, and review it now, without being asked. If you have already reviewed the text as it stands now in the way below, do only step 6, and not even that if you have already told nn-leader the result.

1. Make a new folder with a copy of the page and of up to five pages that it links and that its readers need most. Then start these at the same time, in the background:
   - a cold read of the page, with the cold-read skill: a full one if step 2 of ~/NN-pages/prose_review__AA.md allows one for this kind of page, otherwise a fast one, and none where that step says none;
   - one fresh reader on Opus and one on gpt-6.3-astra, both with that folder and the brief below. ~/NN-pages/models__AA.md, section 3, has the commands. If the cold read or one of the two readers fails, start it once more, and if it fails again, go on without it. A cold read that failed counts as none.
2. When all have ended, choose the problems that would do the most harm to a reader, at most 15, and count a problem that several readers found once. Check each against the page, and against the code or page that it is about. Something that looks unfinished is a problem like any other. Leave out matters of taste, what you can't confirm, and what the user has rejected before, as far as you know.
3. Read the page again, with its comments and pending suggestions. If the user is changing it again, wait until its text has stayed the same for 3 minutes, and read it once more. Drop each problem that is solved by now or that a suggestion or comment there already covers.
4. Make a small suggestion for each problem, the worst first, also on an #edit page: nn-gdocs doc_change_list_apply PAGE --changes CHANGES.json --mode suggest, with CHANGES.json as in the cold-read skill. Keep the user's words and the order of the page, and change only what the problem needs. Write a comment only for a question that the user has to decide, never about a suggestion.
5. If the cold read was a full one, record the full review, as step 5 of ~/NN-pages/prose_review__AA.md says, unless the user has changed more than 100 words since the readers got the page. In that case do step 6 all the same, and another message like this one comes.
6. Send nn-leader one line with SendMessage: the page's link, how many suggestions and questions you added, and what the most important one is, or that there are none. nn-leader tells the user.

What the user's changes mean for other pages isn't part of this review: for that, do what the message on what the user typed says.

The brief for the two readers. Fill in FILE, TITLE and PURPOSE, which is what the page's readers use it for, and leave out the sentence on links if you copied no other page:

Read the file FILE whole. It is the page TITLE of the project NN (NedsNodes), in which AI agents work for one human, who has just rewritten parts of this page. A name in double square brackets is a link to another page, and some of those are in the same folder. What is wrong, unclear or missing for somebody who uses this page to PURPOSE? Give at most 20 points, the worst first, each with the page's exact words and, if you have one, a small change in the writer's own voice. Change nothing.
