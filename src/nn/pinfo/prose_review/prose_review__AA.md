Owner: prose_review_system_manager

**Parent:** [pinfo\_\_AA](../pinfo__AA.md)

*To use or change prose\_review, read:* [*gdocs\_tools\_\_runbook*](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) *·* [*coordination\_\_AA*](../../agent_systems/coordination/coordination__AA.md) *(how to call another AI model) ·* *bad\_names\_\_list* (Drive only) *·* *names\_called\_bad\_by\_cold\_readers\_\_list* (Drive only)

*To change how prose\_review itself works (its rules, code or tests), also read:* [*cold\_read\_\_HLD*](./cold_read/docs/cold_read__HLD.md) *·* *prose\_review\_\_contract* (Drive only) *·* *doc\_writing\_\_HLD* (Drive only) *·* *full\_cold\_read\_\_HLD* (Drive only) *·* [*tool\_message\_cold\_read\_\_HLD*](./tool_message_cold_read/docs/tool_message_cold_read__HLD.md)

---

Prose must be prose reviewed, except `#writers_own_notes` prose, the docs that step 2 says need no cold read, and a doc that the `user` says needs no review. `PAC` (pre-approved changes) need no prose review of their own, but the words they change count toward the more than 30 changed words that make a new cold read due. Before a PR is merged, its prose should have had the read that step 2 asks for now; a full read that waits until the doc has settled doesn't hold up the merge. If a PR changes the merge or cold-read skill in one of the rules listed next, rerun that skill's tests with real agents before you merge, with the command in [test\_systems\_\_AA](../../test_systems/test_systems__AA.md). A failed case doesn't block the merge for now: read the result and decide, as [test\_systems\_\_AA](../../test_systems/test_systems__AA.md) says. The merge skill's rules: never ask the user for merge approval; fix or decline each finding; get a new review after a new commit; and get codex's or agy's approval besides `nn-review1`'s. The cold-read skill's rules: when to run a cold read, and whether a fast or a full one, as step 2 says; and fix every finding, unless one of the skill's reasons to drop it holds. Cold reads, by bespoke mini-agents, are the primary method of prose reviews.

## Steps

1\. Match the reviewer’s context to the intended reader’s context. A doc's tag says which reader it is written for: `#normal_context`, `#minimal_context` or `#zero_context`. Most documents have none of these tags, which means `#normal_context`. Once the right documents are intended-reader tagged, we will need a tool to gather the list of documents for the various intended readers/reviewers.

- Zero-context is used for documents written so that people and agents outside `NN` can understand them clearly and completely.
- Normal-context is used for documents written so that the `user` and `NN`'s named agents can understand them clearly and completely.
- Minimal context for mini-agents. Documents tagged with one or more #mini-agent \<mini-agent-name\> are intended for those agents. A bare #mini-agent tag applies to all mini-agents. A #no-mini-agent \<mini-agent-name\> excludes those agents from documents with a bare #mini-agent tag.
- We’ll need to do a quick pass to set up these initial tags and add these to the #tags glossary.

2\. Decide which cold reads the doc needs, and when. Its subtype, what follows the last \_\_ in its name (without .md), says which:

- A fast read now, and a full read once the doc has settled: `__AA`, `__best_practices`, `__contract`, `__glossary`, `__HLD`, `__runbook` and `__test_plan`.
- A full read before the text is used: `__instructions`, \_\_messages, `__path_scoped_rules`, `__prompt` and `__skills`, because agents act on these texts from the first minute. "Used" means that the text is merged, or that an agent or a model gets it.
- None: `__candidate`, `__cold_read`, and every doc whose header has `#dynamic`, whatever its subtype.
- A fast read only: every other doc, with a subtype or without.

A read is due once more than 30 words have changed since the last one of its kind, or if there was none. A full read counts as a fast one too. Make the read that is due now when you have finished your change, not after each edit. Once you have dealt with the findings of the read that is due now, the doc is ready: use it, merge it and show it to the `user`, and don't wait for a full read that comes later.

Some files hold several messages of which an agent gets only one at a time, such as path\_rules\_\_prompt.md, where each section is the message for one broken rule. A read of the whole file doesn't show what one message lacks, because the others give it away. So also have each new or changed message read alone, before it is used, and exactly as the agent gets it, with the text that the program puts around it: else the reader misses what that text says. Put it in a file of its own, below one sentence that says when an agent gets it, and run changed\_paragraphs\_cold\_read --file on that file. It takes seconds. Messages in Python code need nothing from you: the daily job tool\_message\_cold\_read reads them after the merge.

A doc has settled when at most 30 of its words differ from its text of 24 hours ago. A doc of the first group gets no full read until then, because the next change would soon make another one due. If you know that you won't change the doc again soon, you needn't wait for the day: make the full read at once, in place of the fast one. Otherwise the daily job changed\_docs\_cold\_read makes the full read once the doc has settled, and sends you the findings. So you needn't keep a list of the full reads that are due. That includes full reads that are overdue, but not one that waits for codex (step 3). The job reads only Google Docs: if a doc of the first group is kept only as a file, as in a private project, make its full read yourself once it has settled. The job never reads the docs that src/nn/pinfo/prose\_review/changed\_docs\_cold\_read/changed\_docs\_cold\_read\_left\_out.json names: there, the owner makes the full read when the work on the doc is finished.

A fast read has one reader, defect\_hunt. A full read runs defect\_hunt twice and adds sentence\_restater, on another company's model. Both add writing\_guide if the page's kind has a writing guide. On ned-box, the tool logs every reader's report in \~/.local/state/nn-agents/cold\_read\_reports.

For both kinds of read, use the /cold-read skill, with --full for a full one. In a doc with several tabs, run it on each tab that needs a read. The skill runs fresh, tools-off reader mini-agents and writes their findings as a `doc_change_list`, which you triage and apply in step 4. For a `#zero_context` doc, or one that every agent applies, also run the skill a second time, with --zero\_context and without --full, as it says.

3\. For a full read, check that both companies' models have read the doc in the same run, because all readers of a run get the same text: defect\_hunt runs on a GPT model and sentence\_restater on a Claude model. defect\_hunt runs twice, and one of its two runs is enough. If sentence\_restater, writing\_guide or both runs of defect\_hunt failed, the command exits 2, and the doc has had no full read. Run the whole command once more: answers from the failed run don't count, because the doc may have changed. If it fails again because codex has no credits left, the full read waits: make a fast read now, which works without codex. Once you have dealt with its findings, the doc may be used and merged, whatever its subtype. Put the full read in agent\_tasks\_\_list (Drive only), with the date of your next try in `#blocked_by`. If it fails again for another reason, tell prose\_review\_system\_manager. Record no full read before models of both companies have answered. If a fast read exits 2, do what its reasons say. If it fails again, tell prose\_review\_system\_manager.

4\. Triage findings, and read a Google Doc again just before you edit it. Steps 2 and 3 of the /cold-read skill say what to drop and how to apply the rest. If a finding says that a link is missing, look in the doc first, because readers see links as plain words. Fix every real contradiction, undefined term, broken command/path, broken navigation link, repeated text that should be a link, and private data or path on one of our machines that is headed for public Git. Edit `#edit` pages directly; on `#suggest` pages, make `PAC` and header edits directly, and submit every other change as a Suggested Edit or an anchored comment (see [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md)). Why: then you hardly ever overwrite what someone else, above all the `user`, has just changed.

5\. Record a full read, and watch for patchwork. Record it once every read that step 2 asks for has ended with exit 0 or 1, and your fixes are applied (on `#suggest` pages, submitted as Suggested Edits or comments): run nn-gdocs check\_cold\_read DOC, and give the fingerprint that it prints to nn-gdocs doc\_full\_review\_record DOC --fingerprint F. Do this after your fixes, because a read covers the fixes made from it, however many words they change. A fast read needs no record from you: run\_cold\_read keeps one on ned-box. A read of a local file, fast or full, needs none either. Never type `#last_fast_review` or `#last_full_review` in a header. When your third read in a row of a doc still finds problems, not counting reads of a text that hasn't changed since the read before, use the root-cause skill before you edit again: ask whether one cause lies behind the findings of these reads, and if so, fix it, so that neither your next edits nor a rewrite repeat it. For a Google Doc, run\_cold\_read reminds you of this; for a local file, count the reads yourself. After 3 rounds of real edits, commission a fresh clean rewrite per `three_round_rewrite` in [NN\_glossary](../glossaries/docs/NN_glossary.md), then cold-read the rewrite. Why: a record of a read that wasn't finished misleads readers, and clean rewrites beat patchwork.

## Cold-Read Commands

The /cold-read skill starts all the readers that a read needs, those of the other company too. To ask another company's model anything else, use the commands in the doc on calling other agents ([coordination\_\_AA](../../agent_systems/coordination/coordination__AA.md)).

## Reader Prompts

How the readers work, and where their prompts are: [cold\_read\_\_HLD](./cold_read/docs/cold_read__HLD.md).

Notes: Words to Avoid

Some words mean several different things, so a reader has to guess which one the writer meant. "Land" is the classic: it can mean merge, save, publish or make sense. A prose review should flag words like these and suggest the exact word. It should also check that the writer uses our glossary terms where they fit. Weak words belong here, in prose review, not in the glossary or the naming rules.

The old project's list has 37 of them, each with what to write instead: [Words to avoid, in the Nedsnodes style guide](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-style-guide.md). Useful ones to start from: land, home, draft, head, gate, issue, check, run, live, session, long, shape. Some of its rows only fit the old project.
