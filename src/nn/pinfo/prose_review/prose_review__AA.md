Owner: prose_review_system_manager

**Parent:** [pinfo\_\_AA](../pinfo__AA.md) Related: [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) · [coordination\_\_AA](../../agent_systems/coordination/coordination__AA.md) · [prose\_code\_data\_\_HLD](../docs_system/docs/prose_code_data__HLD.md) · [NN\_glossary](../glossaries/docs/NN_glossary.md) *· Children:* *doc\_writing\_\_HLD* (Drive only) *·* *prose\_review\_\_contract* (Drive only) *·* *prose\_review\_risky\_cases\_\_list* (Drive only) *·* *prose\_review\_\_test\_plan* (Drive only) *·* [*cold\_read\_\_HLD*](./cold_read/docs/cold_read__HLD.md) *·* *full\_cold\_read\_\_HLD* (Drive only) *·* [*tool\_message\_cold\_read\_\_HLD*](./tool_message_cold_read/docs/tool_message_cold_read__HLD.md) *·* *bad\_names\_\_list* (Drive only) *(Pure prose playbook for now; convert to a meta-tool once settled.)*

---

Prose must be prose reviewed, excepting `#writers_own_notes` prose. `PAC` (pre-approved changes) do not trigger prose reviews. When prose is included in a PR, it should be reviewed, unless the current draft has already been reviewed. If a PR changes one of the rules listed next in the merge or cold-read skill, rerun that skill's tests with real agents before you merge, with the command in [test\_systems\_\_AA](../../test_systems/test_systems__AA.md). A failed case doesn't block the merge for now: read the result and decide, as [test\_systems\_\_AA](../../test_systems/test_systems__AA.md) says. The merge skill's rules: never ask the user for merge approval; fix or decline each finding; get a new review after a new commit; and get codex's or agy's approval besides `nn-review1`'s. The cold-read skill's rules: when to run a cold read; run none until more than 30 words have changed since the last one; and drop wrong findings. If the user says that a doc needs no review, skip it. Cold reads, by bespoke mini-agents, are the primary method of prose reviews.

## Steps

1\. Match the reviewer’s context to the intended reader’s context. Every doc that an intended reader should read should be tagged with either `#normal_context`, `#minimal_context` or `#zero_context`. Most documents will have none of these tags, which means `#normal_context`. Once the right documents are intended-reader tagged, we will need a tool to gather the list of documents for the various intended readers/reviewers.

- Zero-context is used for documents written so that non NN agents can understand them clearly and completely.
- Normal-context is used for documents written so that NN named agents can understand them clearly and completely.
- Minimal context for mini-agents. Documents tagged with one or more #mini-agent \<mini-agent-name\> are intended for those agents. A bare #mini-agent tag applies to all mini-agents. A #no-mini-agent \<mini-agent-name\> excludes those agents from documents with a bare #mini-agent tag.
- We’ll need to do a quick pass to set up these initial tags and add these to the #tags glossary.

2\. Decide whether the doc needs a fast cold read, a full one or none. Its subtype, the ending of its name, says which. Full: `__AA`, `__best_practices`, `__contract`, `__glossary`, `__HLD`, `__instructions`, `__path_scoped_rules`, `__prompt`, `__runbook`, `__skills` and `__test_plan`. None: `__candidate` and `__cold_read`. Every other doc, with a subtype or without, gets a fast one. A doc whose header has `#dynamic` needs none, whatever its subtype. A fast read has one reader, defect-hunt. A full read adds fast-clarify, on another company's model. Both add writing-guide if the page's kind has a writing guide. On ned-box, the tool logs every reader's report in \~/.local/state/nn-agents/cold\_read\_reports.

For both kinds of read, use the /cold-read skill, with --full for a full one. The skill runs fresh, tools-off reader mini-agents and writes their findings as a `doc_change_list`, which you triage and apply in step 4. For a `#zero_context` doc, or one that every agent applies, also run the skill a second time, with --zero\_context, as it says.

3\. For a full read, check that both companies' models have read the doc: defect-hunt runs on a GPT model and fast-clarify on a Claude model. If one of them failed, the command exits 2, and the doc has had no full read. Run it once more. If it fails again because codex has no credits left, the full read waits: make a fast read now, which works without codex, and put the full one in agent\_tasks\_\_list (Drive only) until codex works again. If it fails again for another reason, tell prose\_review\_system\_manager. Record no full read before both have answered.

4\. Triage findings, and re-read live Google Docs before editing. Steps 2 and 3 of the /cold-read skill say what to drop and how to apply the rest. Fix every real contradiction, undefined term, broken command/path, broken navigation link, bloat that should be a link, and PII/local path headed for public Git. Edit `#edit` pages directly; on `#suggest` pages, make `PAC` and header edits directly, and submit every other change as a Suggested Edit or an anchored comment (see [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md)). Why: re-reading prevents clobbering concurrent edits and keeps human prose protected.

5\. Record a full read, and watch for patchwork. Record it once defect-hunt and fast-clarify have both finished and the fixes are applied (or submitted together as Suggested Edits on `#suggest` pages): run nn-gdocs check\_cold\_read DOC, and give the fingerprint that it prints to nn-gdocs doc\_full\_review\_record DOC --fingerprint F. Do this after your fixes, because a read covers the fixes made from it. A fast read needs no record from you: run\_cold\_read keeps one on ned-box. Never type `#last_fast_review` or `#last_full_review` in a header. After 3 rounds of real edits, commission a fresh clean rewrite per `three_round_rewrite` in [NN\_glossary](../glossaries/docs/NN_glossary.md), then cold-read the rewrite. Why: a record of a read that wasn't finished misleads readers, and clean rewrites beat patchwork.

## Cold-Read Commands

The /cold-read skill runs every reader, those of the other company too. To ask another company's model anything else, use the commands in the doc on calling other agents ([coordination\_\_AA](../../agent_systems/coordination/coordination__AA.md)).

## Reader Prompts

The reader prompts are in src/nn/pinfo/prose\_review/cold\_read/ in nedsnodes/NN. cold\_read\_defect\_hunt\_\_prompt.md is the reader of a fast read, on GPT-6.2 Sol, and cold\_read\_fast\_clarify\_\_prompt.md is the second reader of a full read, on Claude Sonnet 5.6. It also reads in place of defect-hunt when that fails in a fast read. cold\_read\_writing\_guide\_\_prompt.md also runs by default, on a page whose kind has a writing guide. Every reader's brief ends with cold\_read\_answer\_format\_\_prompt.md, which asks for the answer as JSON.

Notes: Words to Avoid

Some words mean several different things, so a reader has to guess which one the writer meant. "Land" is the classic: it can mean merge, save, publish or make sense. A prose review should flag words like these and suggest the exact word. It should also check that the writer uses our glossary terms where they fit. Weak words belong here, in prose review, not in the glossary or the naming rules.

The old project's list has 37 of them, each with what to write instead: [Words to avoid, in the Nedsnodes style guide](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-style-guide.md). Useful ones to start from: land, home, draft, head, gate, issue, check, run, live, session, long, shape. Some of its rows only fit the old project.
