Owner: prose_review_system_manager

Parent: [cold\_read\_\_HLD](./cold_read__HLD.md)

To use or change run\_cold\_read, read: [prose\_review\_\_AA](../../prose_review__AA.md)

To change how run\_cold\_read itself works (its rules, code or tests), also read: [cold\_read\_\_HLD](./cold_read__HLD.md) · prose\_review\_\_contract (Drive only) · [mini\_agents\_\_HLD](../../../../agent_systems/mini_agents/docs/mini_agents__HLD.md) · [mini\_agent\_kind\_change\_\_runbook](../../../../agent_systems/mini_agents/docs/mini_agent_kind_change__runbook.md)

---

# How a whole page is cold-read

For whoever changes run\_cold\_read, its readers or their prompts, or reviews or tests such a change. It is built. The code is in src/nn/pinfo/prose\_review/cold\_read/. In the numbers below, harm is what AI judges thought a page's problems could do, and a known place is one that really misled someone.

## Its job

It gives one page to several readers at once and turns what they find into one list of comments, a `doc_change_list`. It doesn't change the page, decide which findings are right, or say which read a page needs.

**Entrance:** the command run\_cold\_read, and run\_cold\_read\_cli for Python (prose\_review\_\_contract (Drive only), sections 1 and 10). changed\_docs\_cold\_read starts the command too.

## The readers

| **Reader** | **What it looks for** | **Model** | **Fast read** | **Full read** | **If it fails** |
| --- | --- | --- | --- | --- | --- |
| defect\_hunt | Contradictions, instructions that can't be followed, cases that aren't covered | GPT-6.2 Sol, high effort, through codex | once | twice | Fast: sentence\_restater stands in. Full: one run is enough |
| sentence\_restater | Says each sentence in its own words, and reports what is unclear or missing | Claude Sonnet 5.6 | no | once | The read has failed |
| general\_prompt\_reader | "What will a reader do wrong because of this text?", and none of our rules | Claude Opus 5.6, high effort | once | once | The read counts |
| writing\_guide\_checker | At most five places where the page breaks the writing guide for its kind | Claude Sonnet 5.6 | if there is a guide | if there is a guide | The read has failed |
| misused\_terms\_checker, paraphrased\_terms\_checker | Terms used against their definition; places where a term would say more | Claude Opus 5.6, high effort | only with --with\_reader | only with --with\_reader | The read counts |

- \--reader names the readers to use, any but the two for terms. --model gives all readers one model. Neither goes with --full, and with either nobody stands in. --zero\_context takes the glossaries away, for a page that must work for somebody who knows nothing of `NN`, and leaves out writing\_guide\_checker.
- Until CODEX\_SPARED\_UNTIL, a time set in run\_cold\_read.py, sentence\_restater reads in place of defect\_hunt in fast reads, except of an `__AA` or a `__runbook`, because the reviews that merges need use the same weekly limit. To test defect\_hunt meanwhile, name it with --reader.
- A full read takes models of two companies, because one company's models share blind spots. That is why it may lose one run of defect\_hunt but not both, nor sentence\_restater, and why nobody stands in.

## What a reader gets

1. The `context pack`: [NN\_glossary](../../../glossaries/docs/NN_glossary.md), and the glossary of the owner's subsystem if it has one, read live from Google Docs with pending suggestions as if accepted. If that fails, the copies in Git serve, with a warning.
2. The brief: the prompt, the page's title, kind, header and the meanings of its tags, then the text, then the form of the answer. general\_prompt\_reader and the two readers for terms get only their prompt, the title and the text.
- The pack comes first and is the same bytes from page to page, so that Claude's cache reuses it. For Claude it is the system prompt. defect\_hunt gets everything in one message and starts a new, unsaved codex session.
- Nothing else of `NN` goes in. Without AGENTS.md and [naming\_\_AA](../../../naming__AA.md), Sonnet caught as many of the serious problems that owners later fixed (64% with them, 70% without; 20 pages, 2026-12-27).
- Exception: defect\_hunt also gets the contract that belongs to a test plan or a design, because the page leaves the exact promises to it. On two test plans, 135 of 168 findings asked for what the contract or the plan says, and with the contract 52 of 122; the real faults rose from 3 to 22 (result: \~/.local/state/nn-agents/prose\_review\_system\_manager/test\_plan\_with\_contract\_2026-12-29/RESULT.md). On five designs, useless findings fell from 145 of 258 to 56 of 178, and the real faults stayed the same (8 and 9) (result: \~/.local/state/nn-agents/prose\_review\_system\_manager/design\_with\_contract\_2026-12-30/RESULT.md).
- writing\_guide\_checker gets the guide and no pack. The others don't get the guide, so that they still read as newcomers.
- Readers have no tools. A Gemini reader, with --model, may read the one file that holds its brief, because agy drops the end of a long message.
- In a file of messages, each message goes to readers of its own, because an agent never sees the others.

## Reusing the same opening text

This holds for every job that starts many runs with one long opening text (checked 2026-12-07 and 08; codex with gpt-6.2-sol, agy with gemini-4-neon-high).

- **Claude Code:** pass the text as a file with --system-prompt-file, and start a new session each time. Later runs cost a third to a half less, but aren't faster. The cache keeps the text for an hour, and one changed byte loads it again. Forking a saved session costs about the same, and somebody has to look after that session.
- **codex** reused the text only when a saved session that holds it was forked (codex exec fork ID). Each run then took a third to a half of the time. defect\_hunt doesn't do this.
- **agy** sometimes reuses it. Don't count on it.

## From answers to a list

- Each finding needs an exact quote. One whose quote isn't on the page exactly once is listed apart, in unplaced, and isn't lost.
- Each reader puts its own findings in order, at the end. The list goes by the harm that it names, then by its order. The order is rough: defect\_hunt's first 10 findings hold 36% of the harm it finds, in page order 24% (2026-12-28). So nobody should drop the end of the list unread.
- A small AI judge joins findings on the same problem. Code that compared quotes and words recognized only 5 of 14 such pairs.
- A finding that the last read gave too is marked, not left out. Owners fix 5% of these and 16% of the others, but in 2 of 20 pairs the problem was a different one. That a finding stands on unchanged text gives it no mark: owners fix fewer of those too, but they are 43% of all fixes (result: \~/.local/state/nn-agents/prose\_review\_system\_manager/findings\_on\_old\_text\_2026-12-30/RESULT.md).
- The cold\_read\_snapshot is what the hook and the jobs count changes from, so a wrong one hides a page that is due. It is saved only if the read counts, sentence\_restater or defect\_hunt took part, the page is a Google Doc that isn't exempt, and the command runs on ned-box.

## Two reminders in the output

- **The third read in a row that still finds something** points the agent to the root-cause skill. The command says it, because an agent's reads are spread over its sessions. Not counted: reads of the same text, by other agents, of other tabs, with --zero\_context, and of writing\_guide\_checker alone. A read without findings, 24 hours without a read, and the reminder itself start the count again. The number of findings can't decide, because nearly every read finds some.
- **A text that misled an agent before** has kept cases, and the output says to try the new text on them. This comes at every read, because only few texts have cases and the tool can't know whether the text was tried. The cases are found by the text's whole title, with its subtype, because a page and its design often differ only in that.

## Changing a prompt, a model or the pack

1. Follow [mini\_agent\_kind\_change\_\_runbook](../../../../agent_systems/mini_agents/docs/mini_agent_kind_change__runbook.md), on pages with planted defects: real past mistakes where we have them. Check first that the glossaries don't already name the defect.
2. Run the old and the new version at least three times each on the same pages. The new one passes if it finds at least as many planted defects on average, with no more wrong findings on average. A real defect that nobody planted isn't a wrong finding. A pass shows only that it isn't clearly worse, because good readers find 98% to 100% of made-up mistakes.
3. To choose between two models or whole prompts, ask benchmark\_systems\_manager for a run of the cold-read benchmark: 12 real pages and 28 known places (\~/.local/state/nn-benchmark-systems/cold\_read\_benchmark\_2026-12-27). Go by the known places first, because an AI judge can favor its own company's findings.
4. Run blind\_compare ([cold\_read\_\_HLD](./cold_read__HLD.md)) on the two versions too, as the `user` wants, and report its result. It doesn't change whether the new one passes.

What depends on what:

- The prompts of sentence\_restater and defect\_hunt each have a second, whole version for --zero\_context. Make the same change in the reader's other version, unless it is about the pack.
- sentence\_restater has test cases, cold\_read\_sentence\_restater\_\_agent\_eval.json. Each holds a copy of the answer format, so after a change to cold\_read\_answer\_format\_\_prompt.md, copy it into them first. Run them after each change to either file (about $1).
- If the change lets full reads find more in more than one kind of page, raise FULL\_READ\_CHECK\_VERSION. Then each settled page of a kind that gets full reads becomes due for one again.
- The older test with planted defects is in Git at c3f6ccbc, experiments/cold\_read\_prompt\_ab, and its four pages in \~/.local/state/nn-agents/cold-read-ab1-2026-12-08/targets.

## Decisions, with the ways not taken

- **defect\_hunt on Sol at high effort.** One read found 58% of the harm that eight reads found together, and sentence\_restater on Sonnet 25%. On the known places it was 35% and 23% (2026-12-28, benchmark: \~/.local/state/nn-agents/prose\_review\_system\_manager/cold\_read\_benchmark).
- **A full read runs defect\_hunt twice, beside sentence\_restater.** Two runs of defect\_hunt alone found 76% of the harm, and one run with sentence\_restater 68%. Added to one run of each, a second defect\_hunt found another 10% for $0.21 a page, and Gemini 3% for $0.49. Sol with GPT-6.3 Astra would find more known places, 57 to 59% against 43 to 44%, but is on hold, because it uses more of the limit that code reviews need (nn-leader, 2026-12-29).
- **Long prompts.** A prompt of only three lines found fewer defects than the long ones (2026-12-08, Sonnet 5.6).
- **No small fixed limit on the number of findings,** except for writing\_guide\_checker. In texts of over 9,000 words, a reader with a limit of 10 findings named 21 of 38 known mistakes, and with 10 for each 5,000 words 26 or 27 (2026-12-23).
- **general\_prompt\_reader stands beside defect\_hunt and doesn't replace it.** It finds less, but at the top of its list: on 14 known places, its first 10 findings named 4 and all of them 4, those of defect\_hunt 2 and 7. Its prompt stays plain: sixteen other angles, such as "do five real jobs by the text", did no better (result: \~/.local/state/nn-agents/prose\_review\_system\_manager/cold\_read\_angles\_2026-12-30/RESULT.md). Try again when a new model comes out.
- **A reader isn't asked for a real case behind each finding.** With that demand, readers found 8% to 25% of the serious problems, without it 64% (2026-12-27). The owner applies [NN\_\_AA](../../../../../../NN__AA.md), section 2, when sorting.
- **A reader doesn't choose the kind of problem from a list,** except "Bad name", because such names go on names\_called\_bad\_by\_cold\_readers\_\_list (Drive only). Choosing from 15 kinds gave more wrong findings: 7.6 a read, and 6.7 without.
- **No shallow pass that marks places for a deep one.** It found 38% of 16 known places for $0.51, and today's read 46% for $0.20 (2026-12-30).
- **No reader that misreads each rule on purpose.** On rule pages its findings were no better than chance (folder: \~/.local/state/nn-agents/prose\_review\_system\_manager/strict\_read\_test\_2026-12-29).
- **Reviews aren't valued by asking fresh agents one question about a page.** Even on unreviewed pages, only 5% of 146 answers were wrong (2026-12-28).

## Not built yet, and open

- After a rename of a text, somebody has to rename its file of kept cases by hand, or the reminder stays away. Nothing checks this.
- Whether the two readers for terms stay: after 20 pages with them, a reader stays if owners took 30% or more of its findings, and goes if it is below that at two looks. On hold since 2026-12-31 by nn-leader's order of work. [pinfo\_\_HLD](../../../docs/pinfo__HLD.md), "Order of Work", says when it goes on.
