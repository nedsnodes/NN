Owner: prose_review_system_manager

Parent: [prose\_review\_\_AA](../../prose_review__AA.md)

Related: [mini\_agents\_\_HLD](../../../../agent_systems/mini_agents/docs/mini_agents__HLD.md) · [coordination\_\_AA](../../../../agent_systems/coordination/coordination__AA.md)

---

# How the Fast Cold Read Is Built

A cold read is a review of a text by a reader who sees it for the first time. This page says how NN's fast cold read is built, which rules its design follows, and how to test a change to it. To run one, use the /cold-read skill. The policy, such as which docs need a fast or a full read, is in [prose\_review\_\_AA](../../prose_review__AA.md), and what the tool promises is in prose\_review\_\_contract (Drive only). A new design for the full read, not approved yet, is in full\_cold\_read\_\_HLD (Drive only).

## 1. How It Works

The command run\_cold\_read (its code, the reader prompts and the hook are in src/nn/pinfo/prose\_review/cold\_read/) reads one local file, or one tab of a Google Doc (the tab that the URL names, or else the first), and starts one mini-agent for each cold-read prompt it is told to use. If it is told none, it uses fast-clarify, and also writing-guide if the page's kind has a writing guide and --zero-context isn't given; defect-hunt is an extra, which the agent that runs the command asks for on the kinds of docs that the skill names. Any --reader option replaces the default, so name every reader you want. This page calls such a mini-agent a reader (`cold_read_cell` in [NN\_glossary](../../../glossaries/docs/NN_glossary.md)), and each prompt has its own way of looking for problems: fast-clarify restates the text sentence by sentence and reports what is unclear or missing, defect-hunt looks for contradictions, instructions that can't be followed and cases that aren't covered, and writing-guide checks the page against the writing guide for its kind. Each reader is a new session with no tools, and gets, in this order (writing-guide gets no context pack):

- The `context pack`: [NN\_glossary](../../../glossaries/docs/NN_glossary.md) and nothing else, read from its Google Doc when the command starts, with its pending suggestions in it. It is the same bytes for every doc until the glossary changes. If the Google Doc can't be read, the readers get the exported NN\_glossary.md in the Git checkout where the command runs, and the output has a warning. With --zero-context the reader gets no pack.
- The brief: the reader's prompt, the doc's title, subtype, header and tag meanings, the doc's text, and the answer format. writing-guide also gets the writing guide itself, right after its prompt.

The command turns the readers' findings into a `doc_change_list` of comments, each tied to an exact quote from the text. A finding whose quote isn't in the text exactly once is listed separately in the command's output, and the agent goes through that list too. A reader that fails or gives no usable answer makes the whole read a failure, never a clean one. If another reader answered, its findings are still in the `doc_change_list`, but the doc doesn't count as read. Each reader's whole report, and everything it was given, is saved next to the `doc_change_list`. The command itself changes nothing in the doc. The agent that ran it drops the wrong and minor findings, turns the rest into fixes or comments, and applies them, as the skill says.

When the doc is a Google Doc, every reader has given a usable answer, one of them was fast-clarify or defect-hunt, and the command runs on ned-box, NN's Ubuntu machine, it also saves a snapshot of the doc's text, unless the doc is of a kind that needs no cold read. The snapshot holds every tab, so after a read of one tab the hook described next counts the whole doc as read, and won't ask about the other tabs. In a doc with several tabs, run the command on each tab that needs a read. Each time a named agent on ned-box asks the user to read a Google Doc, the hook cold\_read\_linked\_docs\_hook checks that doc. It takes a link as such a request only if the link's own line says read, reread, ready or "please review", as in "ready to read" but not "no need to read it", and doesn't hold the word suggestion (prose\_review\_\_contract (Drive only), section 2, has the exact rule): agents link most docs for other reasons. If the doc has no snapshot, or more than 30 words in all have been added, removed or replaced since the snapshot, the hook asks the agent for a cold read. It never asks about a `__list` or a doc that needs no cold read, and it asks an agent only once about the same version of a doc. So if the hook says nothing, that doesn't prove that the doc was read. The fixes that the agent makes from a read don't count as changes: when that agent next ends a reply, the hook puts the doc's text as it is then into the snapshot. Edits that others made in the meantime go in too, because the hook can't tell them apart.

## 2. Design Rules

- Give the reader [NN\_glossary](../../../glossaries/docs/NN_glossary.md) and nothing else about `NN`. Readers who know little also show where the glossary falls short. Without AGENTS.md and [naming\_\_AA](../../../naming__AA.md), which readers used to get too, Sonnet 5.6 caught as many of the serious problems that owners later fixed (70% without the two files, 64% with them), with about as many findings (22 a page without, 25 with; 20 pages, checked 2026-12-27, one Opus judge). An older test found that the three files together help a reader (checked 2026-12-07 with gemini-4-neon-high and gpt-6.2-sol, on the docs with planted defects that section 3 names), above all to see contradictions with AGENTS.md and breaks of the naming rules. Readers no longer look for those.
- Add a second read without the pack (--zero-context) for a doc that must work for someone who knows nothing about NN, and for a doc that every agent applies, such as AGENTS.md and the glossary. It finds other real defects, but also more false ones (checked 2026-12-07, in that older test).
- Have no level between a fast and a full read. When a fast read isn't enough, do a full one.
- Start a new session for each read, so that nothing from an earlier doc can leak into it.
- Put the pack first, as the system prompt, and keep it byte-identical, so that the provider's cache can reuse it from one read to the next (section 4).
- Run the readers on Sonnet 5.6. It found more known defects than Opus 5.6, GPT-6.3 Astra and Gemini 4 Neon (checked 2026-12-24; results on ned-box in \~/.local/state/nn-agents/prose\_review\_system\_manager/model\_comparison\_2026-12-24/RESULTS.md).
- Keep the reader prompts long. A three-line prompt finds fewer of the defects (checked 2026-12-08 with Sonnet 5.6).
- For a page whose kind has a writing guide, such as [HLD\_writing\_\_runbook](../../../docs_system/docs/HLD_writing__runbook.md), add one reader, writing-guide, that checks the page against it. It reports at most five findings: text meant for the readers of another kind of page, and what the guide asks for and the page lacks. The other readers don't get the guide, so that they still read as newcomers. In a trial on four pages, 2026-12-26, their owners called 8 of its 10 findings right, and the usual readers had raised none of them. It costs about $0.06 a page. It gets no context pack, because the trial did well without one.

## 3. Testing a Change to the Pack, a Prompt or the Model

Use docs with planted defects: defects that you put in on purpose, so that you know what a reader should find. Run the current version and the new one on the same docs, the same number of times each, at least three. The new version passes if its average run finds at least as many of the planted defects and has no more wrong findings. A real defect that nobody planted isn't a wrong finding.

The code, the list of planted defects and the scorer are in Git at commit c3f6ccbc, in experiments/cold\_read\_prompt\_ab. They are no longer on main, so get them from that commit. That code compares prompts. To compare packs or models, change what its arms vary. Four docs with the defects already planted are on ned-box, in \~/.local/state/nn-agents/cold-read-ab1-2026-12-08/targets.

When you change a reader prompt, make the same change in its zero-context version, which is a whole prompt of its own. After a change to the fast-clarify prompt, also run its cases, cold\_read\_fast\_clarify\_\_agent\_eval.json, with agent\_eval\_run (about $1); all of them should pass. When you test whether readers catch something, first check that the context pack doesn't already name the planted defect.

## 4. Reusing a Fixed Opening Text Between Runs

This holds for any job that starts many runs with the same long opening text, such as the context pack.

- Claude Code: put the text in a file, pass it with --system-prompt-file, and start a new session each time. Later runs cost about a third to a half less than the first one, and take as long as it does. The cache keeps the text for an hour, and a change of one byte makes the next run load it again. Forking a saved session costs about the same, and then someone has to manage that session, so don't.
- Codex: save a session that holds only the text, and fork it for each run (codex exec fork BASE-ID). Each forked run takes about a third to a half of the time of a new session that has to load the text. When the text changes, save a new session. A new session without a fork doesn't reuse the text.
- agy: a new session sometimes reuses an identical opening text, but don't count on it.

Checked 2026-12-07 and 2026-12-08, with gemini-4-neon-high in agy and gpt-6.2-sol in Codex. The Claude model and the CLI versions weren't recorded.

## 5. Running a Full Read by Hand

Until the full read has a command, a script on ned-box does both companies' reads. From an NN worktree, run uv run python \~/.local/state/nn-agents/prose\_review\_system\_manager/full\_reads\_2026-12-25/run.py NAME DOC-ID. NAME is the doc's title. The script runs fast-clarify, then gives GPT-6.3 Astra the brief file that this read saved, which holds everything the first reader got: the context pack and the brief. The findings to triage are in NAME.json and NAME\_\_astra.json, and those whose quote isn't in the text exactly once are in NAME.out and NAME\_\_astra\_unplaced.json, all beside the script. It prints a line for each reader: if one gives a reason instead of its number of findings, that read failed, and the doc hasn't had a full read; run the script again once. The script reads only a Google Doc's first tab. It takes a few minutes, so run it in the background. It runs no defect-hunt or zero-context read: if step 2 of [prose\_review\_\_AA](../../prose_review__AA.md) asks for one, run it before you record the read, as step 5 of that page says. For several docs, start the runs some seconds apart. Before you triage, check in the doc each finding that says a link is missing, because readers see links as plain words.

## 6. The Daily Backstop for Changed Docs

An owner should have a doc cold-read right after changing it, but nothing makes sure of that for docs that nobody links for the user. So once a day, at 05:00 Pacific time, changed\_docs\_cold\_read reads the docs that changed and that nobody had read, and sends each doc's owner one message with the findings and the command to record what it took. Its --help says how it chooses them and which findings it leaves out. What it needs and why:

- It waits a day before it reads a doc, so that the owner can do it first, and reads at most 10 docs a day, those with the most changed words first. That keeps it under about $2.50 a day.
- changed\_docs\_cold\_read\_left\_out.json, beside its code, names the docs that it never reads. When pinfo\_manager says that the rewrite of a system's pages is finished (use\_and\_change\_pages\_\_HLD (Drive only)), take that system's pages out of the list.
- It leaves out findings on text that hasn't changed, "Bad name" findings, and those that say a link is missing. In December 2026, owners dropped nearly all of these.
- Each owner records with record\_taken how many findings it took, and how many of those were real faults. This also moves the doc's snapshot (section 1) on to the text after the fixes. Without that, the fixes themselves would often make the doc due again: they did for 6 of 10 docs. Until the owner records it, the job doesn't read the doc again.
- The job stays only if it pays. prose\_review\_system\_manager looks at taken\_report after the first 14 days, on the date in the row docs-cold-read-trickle of agent\_tasks\_\_list (Drive only). If owners took under a third of the findings, or hardly any was a real fault, it switches the job off and tells nn-leader.
