**Parent:** [PIA\_prose\_information\_architecture\_\_AA](../PIA_prose_information_architecture__AA.md) · Exports To: src/nn/PIA/prose\_review/prose\_review\_\_AA.md · Owner: prose\_review\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T09:07Z · #last\_fast\_review: 2026-12-25T09:07Z · #last\_full\_review: 2026-12-25T09:07Z Related: [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md) · [coordination\_\_AA](../../agent_systems/coordination/coordination__AA.md) · [prose\_code\_data\_\_HLD](../prose_info/docs/prose_code_data__HLD.md) · [tags\_\_glossary](../naming/docs/tags__glossary.md) *(Pure prose playbook for now; convert to a meta-tool once settled.)*

---

Prose must be prose reviewed, excepting #writers\_own\_notes prose. PAC (pre-approved changes) do not trigger prose reviews. When prose is included in a PR, it should be reviewed, unless the current draft has already been reviewed. If a PR changes one of these rules in the merge or cold-read skill, ask test\_systems\_manager to rerun that skill's tests with real agents, and merge it only when they pass. The merge skill's rules: never ask the user for merge approval, except for a change to AGENTS.md that they haven't already accepted, fix or decline each finding, get a new review after a new commit, and get the extra approval that protected files need (the skill lists those files). The cold-read skill's rules: when to run a cold read, none for an edit of 30 words or fewer, and drop wrong findings. Users may edit #last\_fast\_review or #last\_full\_review if they want to skip a review. Cold reads, by bespoke mini-agents, are the primary method of prose reviews.

## Steps

1\. Match the reviewer’s context to the intended reader’s context. Every doc that an intended reader should read should be tagged with either #normal\_context, #minimal\_context or #zero\_context. Most documents will have none of these tags, which means #normal\_context. Once the right documents are intended-reader tagged, we will need a tool to gather the list of documents for the various intended readers/reviewers.

- Zero-context is used for documents written so that non NN agents can understand them clearly and completely.
- Normal-context is used for documents written so that NN named agents can understand them clearly and completely.
- Minimal context for mini-agents. Documents tagged with one or more #mini-agent \<mini-agent-name\> are intended for those agents. A bare #mini-agent tag applies to all mini-agents. A #no-mini-agent\<mini-agent name\> excludes those agents from a documents with a bare #mini-agent tag.
- We’ll need to do a quick pass to set up these initial tags and add these to the #tags glossary.

2\. Decide whether the doc needs a fast cold read, a full one or none: its subtype's row in [NN\_glossary](../glossaries/docs/NN_glossary.md) says which, and a doc with no such row gets a fast one. A full read is the fast readers (below, in this step) plus the cross-family pass (step 3). It has no command of its own yet.

To run the fast readers, use the /cold-read skill. For a \_\_contract or a doc going to the user, add --reader fast-clarify --reader defect-hunt. The skill runs fresh, tools-off reader mini-agents and writes their findings as a change list, which you triage and apply in step 4. For a #zero\_context doc, or one that every agent applies, also run the skill with --zero-context, as it says.

3\. Run the cross-family pass (Full tier only): a read by another company's model. The fast readers are Claude, so use Gemini or Codex. If the fast read's fixes are already in the doc, run the fast read once more first, so that its brief holds the new text. Triage that run's findings together with the other company's: one round of fixes covers both. Use the commands linked under Cold-Read Commands below, and give the reader the brief that step 2's fast read kept next to its change list (CHANGES\_\_fast-clarify\_\_brief.md). It holds all the reader needs: AGENTS.md, NN\_glossary and naming\_\_AA, the prompt, the doc's title, subtype, header and tag meanings, the doc's text and the answer format. Always start a new session (never --resume), and bound every call with a timeout. A call that times out, or a report without the findings list that the brief asks for, is a failed cold read, never a pass. (A list with nothing in it is a clean read.) Run a failed read once more, and if it fails again, tell prose\_review\_manager and leave #last\_full\_review as it was. Why: reusing a session leaks author context and defeats blind verification.

4\. Triage findings, and re-read live Google Docs before editing. Steps 2 and 3 of the /cold-read skill say what to drop and how to apply the rest. Fix every real contradiction, undefined term, broken command/path, broken navigation link, bloat that should be a link, and PII/local path headed for public Git. Edit #edit pages directly; submit Suggested Edits + anchored comments on #suggest pages (see [gdocs\_tools\_\_runbook](../../tools/gdocs_tools/docs/gdocs_tools__runbook.md)). Why: re-reading prevents clobbering concurrent edits and keeps human prose protected.

5\. Stamp review times honestly and watch for patchwork. Update #last\_fast\_review after the fast readers have run and fixes are applied, and both #last\_fast\_review and #last\_full\_review after readers from at least two companies (the fast readers' company counts as one) have finished and fixes are applied (or submitted together as Suggested Edits on #suggest pages). Write the time in UTC, to the minute, like this: #last\_fast\_review: 2026-12-24T15:36Z. It is the time when the read's fixes were applied, or when the read ended if nothing needed fixing. After 3 rounds of real edits, commission a fresh clean rewrite per three\_round\_rewrite in [NN\_glossary](../glossaries/docs/NN_glossary.md), then cold-read the rewrite. Why: stale stamps mislead readers and clean rewrites beat patchwork.

## Cold-Read Commands

To call Gemini or Codex for the cross-family pass, use the commands and gotchas in the doc on calling other agents ([coordination\_\_AA](../../agent_systems/coordination/coordination__AA.md)).

## Reader Prompts

The reader prompts are in src/nn/PIA/prose\_review/cold\_read/ in nedsnodes/NN. cold\_read\_\_fast\_clarify\_\_prompt.md is the default reader, and cold\_read\_\_defect\_hunt\_\_prompt.md is the second reader. Every reader ends with cold\_read\_\_answer\_format\_\_prompt.md, the JSON answer.

Notes: Words to Avoid

Some words mean several different things, so a reader has to guess which one the writer meant. "Land" is the classic: it can mean merge, save, publish or make sense. A prose review should flag words like these and suggest the exact word. It should also check that the writer uses our glossary terms where they fit. Weak words belong here, in prose review, not in the glossary or the naming rules.

The old project's list has 37 of them, each with what to write instead: [Words to avoid, in the Nedsnodes style guide](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-style-guide.md). Useful ones to start from: land, home, draft, head, gate, issue, check, run, live, session, long, shape. Some of its rows only fit the old project.
