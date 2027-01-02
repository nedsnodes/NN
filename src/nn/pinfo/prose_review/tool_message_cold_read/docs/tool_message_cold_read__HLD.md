Owner: prose_review_system_manager

Parent: [prose\_review\_\_AA](../../prose_review__AA.md)

To use or change tool\_message\_cold\_read, read: [prose\_review\_\_AA](../../prose_review__AA.md) · [tool\_and\_meta\_tool\_writing\_\_AA](../../../../tools/tool_and_meta_tool_writing__AA.md)

To change how tool\_message\_cold\_read itself works (its rules, code or tests), also read: prose\_review\_\_contract (Drive only) · [cold\_read\_\_HLD](../../cold_read/docs/cold_read__HLD.md) · [mini\_agents\_\_HLD](../../../../agent_systems/mini_agents/docs/mini_agents__HLD.md)

---

# A Cold Read of the Messages That Programs Give Agents

For whoever tests or changes tool\_message\_cold\_read. This page gives its rules in short. The exact ones, such as for a failed call or for the end of a wait, are in prose\_review\_\_contract (Drive only), section 3.

An error, a refusal or a warning of a few words is below the size that asks for a cold read (more than 10 changed words, [prose\_review\_\_AA](../../prose_review__AA.md)), so these messages never become due for a cold read of their own. This `maintenance_job` gives new messages, and some old ones, to a reader who hasn't seen the code: it gets the message and the situation, and says what it would do next. If the message misleads the reader, or often leaves agents guessing, the program's owner gets the message, the reason and a better wording.

## 1. What It Reads

- Programs: every Python file under src/nn/ on origin/main, libraries too, without tests and test helpers.
- Message pieces: the texts in such a file that an agent could get: string constants and f-strings of four words or more, without docstrings, --help texts and regular expressions. Code finds them, with Python's ast module. A value that the program fills in is written {..}.
- Whole messages: what an agent really sees. A program often puts one together from several pieces while it runs, so code can't list them all. The first model call does (section 3). In the trial (section 7), judging single pieces gave only false alarms.

## 2. What It Reads First

The job keeps a list of the pieces that it has read, by their text and not by their file, so a program that is only moved isn't read again. This list, the findings and the owners' decisions are in \~/.local/state/tool\_message\_cold\_read/records.json on ned-box. A piece is on the list once every call for its batch gave a usable answer, or once call 1 found that none of the batch's pieces ever reaches an agent. Failures are counted for each piece. After three, the piece is set aside, so that it doesn't take the place of others, and each run's output warns of it. From then on only a trial of its program (run --program) reads it. An outage, when no model call of the run gives an answer, usable or not, doesn't count. Failed batches make the run fail, which raises the alert, only in an outage. Otherwise each is a warning, because the next runs try it again by themselves. The first real run also saves which pieces are on main then: these are the old pieces, and every other piece is new. In each run the job takes, in this order:

1. unread new pieces, at most 8 batches a run. The rest goes first in the next run.
2. unread old pieces, at most 2 batches a run: first those that agents got most often in the last 7 days, then the rest.

A batch is up to 40 unread pieces, from one large program or several small ones. A program with more than 40 is read in several batches, in the order of its lines, so that the pieces of one message mostly stay together. Small programs go together only up to 4,000 lines of code. Old pieces are taken program by program: the program with the most frequent unread piece comes first. When there is nothing to read, the job calls no model.

How often agents got a piece: code searches the transcripts of the last 7 days, of ned-box and the Mac, with transcript\_read\_\_common. A piece counts in the result of a command that ran an NN program (python -m nn..., nn-gdocs, nn-merge-gate, or a script under src/nn/) or of an nn-gdocs MCP tool, and in what a hook told the agent, if all its parts without filled-in values are there word for word, in their order, with at most 1,500 characters between one part and the next. The longest part alone isn't enough, because a more common message can hold it too. A piece can't be counted if its longest part has under 18 characters or fewer than four words made of letters only: the start of a link or a command is everywhere. Commands with --help, tests, the programs in nn.test\_systems, commands that print files or Git history, this job's own runs, and the programs that search or sum up transcripts (transcript\_search, transcript\_part\_read, user\_dialog\_search, transcript\_sweep, recurrence\_patterns and failed\_calls\_digest) don't count, because they only show or quote the text. A record that a resumed session copied into a second file has the same uuid, and counts once. If the Mac's transcripts are missing, the job goes on and says so.

## 3. The Three Steps

Of each batch's three steps, 1 and 3 are one call of a Sonnet mini-agent each, and step 2 is one call for each message. At most 10 calls of a run go at the same time, because each is a claude program on ned-box, where the other agents work too. Every call has AGENTS.md, all of `NN`'s glossaries and [naming\_\_AA](../../../naming__AA.md) as its `context_pack`, read from origin/main. An ordinary cold read of a doc gives its readers only [NN\_glossary](../../../glossaries/docs/NN_glossary.md) and the glossary of the owner's subsystem, if there is one ([run\_cold\_read\_\_HLD](../../cold_read/docs/run_cold_read__HLD.md), "What a reader gets"). This job keeps AGENTS.md, although [mini\_agents\_\_HLD](../../../../agent_systems/mini_agents/docs/mini_agents__HLD.md) leaves it out of new kinds: the reader stands in for an agent that gets the message, and such an agent has read AGENTS.md. The other two calls could do without AGENTS.md, and all three perhaps without [naming\_\_AA](../../../naming__AA.md), but the trials ran with both, and leaving one out would need a new trial.

1. List the messages: gets the whole code of the batch's programs, and their unread pieces with numbers. For each whole message that holds one of these pieces, it gives the numbers of its pieces, the text, when an agent gets it, and the right next step for the agent, judged from the code: "nothing" if there is nothing to do, or "unclear from the code". It also names the pieces that no agent gets. If a piece is in neither list, or in both, the answer isn't usable. Code then adds the message's pieces from other batches: those of the batch's programs that can be counted and whose parts without filled-in values all stand in the message, by the same rule as in a transcript (section 2), but not only inside a longer piece.
2. Read them cold, each message by a reader of its own: an agent gets one message at a time, so the reader must not see the others. The reader gets the message and when it is sent, but no code. If it has pieces that can be counted and all of these came in the transcripts, it also gets the newest case of the rarest one, because the others can also be in other messages: the command that the agent had run, or that the message came from a hook, and what the agent saw, after transcript\_read\_\_common has removed what looks like a secret. It gives the next step that it would take, and what it had to guess or look up.
3. Compare the steps: gets the message, the right step, the reader's step and the reader's guesses. Its verdict is ok, misled (the reader would do harm, waste work or leave out what is needed) or guessed (the step is right, but the reader had to guess or look up something that the program could have said). For misled and guessed, it gives the reason and a better wording. A harmless extra step is ok.

Don't give one reader several messages, although it costs less: one message then gives away what another lacks. On 114 messages (checked 2026-12-28), with three runs each way, a reader for the whole batch showed only 1 misleading message a run, and readers for each message 4 to 6.

Call 1 can be mistaken about the right step, because it sees only the programs of its batch. That is why a finding shows the right step too, and the owner decides.

The job reports a misled finding once an agent has got the message at least once in the last 7 days, because owners declined such findings on messages that nobody had got. If a misled finding's pieces can't be counted, it is reported at once. The job reports guessed only for a message that came 5 times or more in the last 7 days. A message came at most as often as its rarest piece, so the lowest count among its pieces that can be counted decides. If none can be counted, the count is 0, and a guessed finding is never sent. Until then it keeps the finding, and each run looks again whether the message now comes that often. In the trial on pull\_request\_merge, 32 of 47 messages were guessed, and most weren't worth a change. If any piece of a finding, misled or guessed, is gone from main before the finding is sent, the finding is dropped.

## 4. What the Owner Gets

- The owner is the one in the header of the nearest `__AA` page at or above the program's folder, but not above src/nn/. If there is none, prose\_review\_system\_manager gets the findings. If a piece stands in several programs, the finding names them all, and goes to the owner of the one that call 1 read. If call 1 read several of them, the first by path decides.
- Each owner gets at most one notice a run, with all their findings. Each has an ID, the program and the first line there with one of its pieces, the message, when it is sent, the right step, the reader's step, the reason and the better wording.
- The owner decides, and records each finding with one command, which the notice gives: accepted (the message is or will be changed), declined (the finding is right, but not worth a change) or mistaken (the finding is wrong). A finding is sent once, without a reminder, also if a later batch gives the same message again: two messages are the same if each holds all parts without filled-in values of the other's pieces. If two findings that are due share a piece, only one is sent: misled goes before guessed, and otherwise the one found first is sent. Once the notice has gone out, every other unsent finding that shares a piece with the one sent is deleted, also a guessed one that isn't due yet. Only a misled finding that isn't due yet, because no agent has got its message, stays: it can still be right when the other one isn't. A changed piece counts as a new one, unless its new text is already on the list of pieces read.

## 5. When It Runs

A timer starts it every 4 hours. It reads only if a piece is unread and the wait after the end of its last round is over: 20 hours at first, twice as long after each empty round, up to 30 days, and half as long after one in which an owner accepted a finding, but never under 20 hours. Without an accepted finding, a round leaves the wait as it is if it was cut off or while a sent finding has no decision, and otherwise it is empty. A later decision changes how the round counts, and the wait is worked out anew from all rounds on record. That is the rule of [maintenance\_\_AA](../../../../operations/maintenance/maintenance__AA.md), section 6. The 20 hours keep the cost near that of a daily run. The other starts only send kept findings that have become due (section 3). They don't wait for a round, because the wait can grow to 30 days. A start every 4 hours, and not every hour, is often enough for that, and each start searches the transcripts of 7 days. If the limit on batches or a failure left unread pieces out of a round, the next one comes after 20 hours, however long the wait is, and this exception doesn't change the length of the wait: about 310 new pieces came a day in December 2026, and a round takes at most 320 new ones, besides at most 80 old ones.

Why it doesn't read each change at once:

- Not in changed\_files\_check: that check runs after every call of an agent, asks no model and has 5 seconds.
- Not in the code review: of the 553 merges in the five days before December 27, 2026, 231 changed a message. With these calls for each, at about $0.20 for a few messages, that would be about $9 a day, against at most about $6 for daily batches, and merges would wait for it. The drawback: a bad message is on main before this job reads it.

## 6. Cost, and What Ends or Slows It

A batch costs about $0.50 to $0.80 (Sonnet 5.6, December 2026), the most for large programs, because call 1 gets their whole code. About $0.25 of it is for the readers of about 28 messages. New ones cost at most about $6 a day. The limits in section 2 keep a run under about $8.

- The old pieces end by themselves.
- The job stays: by 2026-12-29 owners had accepted 36 of the first 57 findings that they decided on. Had it been under one in three, or over half left undecided, the job would have been changed, slowed or ended.
- If the output of a run warns about pieces that are set aside, prose\_review\_system\_manager runs a trial of their programs (section 2) and sends the owners the real faults itself.

## 7. The Trial, and How to Try a Change

The trial of December 26, 2026 gave the numbers on this page that have no other date. Its scripts, prompts and results are on ned-box, in \~/.local/state/nn-agents/prose\_review\_system\_manager/message\_cold\_read\_pilot\_2026-12-26. The prompts in use are beside the job's code. No test of the limits of 40 pieces, 4,000 lines, 1,500 and 18 characters and 5 times is known.

Before a change to the prompts, model or `context_pack` merges, run the trial, from the worktree that has the changed prompts and without --project \~/NN, which would load the old prompts from main: uv run python -m nn.pinfo.prose\_review.tool\_message\_cold\_read run --program PATH, which sends nothing and marks nothing as read, on the Python files of pull\_request\_merge, doc\_change\_list\_apply of nn-gdocs and named\_agent\_park. prose\_review\_system\_manager judges each finding against the code. There must be misled verdicts, and at least half of them, over all these programs, must be real faults. If not, it changes the prompts and tries again. After three tries without success, it asks nn-leader whether to drop the change.

## 8. What It Leaves Out

- \--help texts and the docstrings at the top of programs. They come after the old pieces, as a change to this design.
- Messages in shell scripts, workflow files and prompts. Prompts are docs, and get the ordinary cold read.
- Messages put together only from pieces under four words. A change only in such pieces doesn't make a message due again either. Messages whose pieces are too short to be counted are read, but only a misled verdict on them is sent.
