Parent: [prose\_review\_\_AA](../../prose_review__AA.md) · Exports To: src/nn/PIA/prose\_review/cold\_read/docs/cold\_read\_\_HLD.md · Owner: prose\_review\_system\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T11:09Z · #last\_fast\_review: 2026-12-25T22:50Z · #last\_full\_review: 2026-12-25T09:07Z

Related: [mini\_agents\_\_HLD](../../../../agent_systems/mini_agents/docs/mini_agents__HLD.md) · [coordination\_\_AA](../../../../agent_systems/coordination/coordination__AA.md)

---

# How the Fast Cold Read Is Built, and Why

A cold read is a review of a text by a reader who sees it for the first time. This page says how NN's fast cold read is built and why, with the measurements behind it. To run one, use the /cold-read skill. The policy, such as which docs need a fast or a full read, is in [prose\_review\_\_AA](../../prose_review__AA.md), and what the tool promises is in prose\_review\_\_contract (Drive only). A new design for the full read, not approved yet, is in full\_cold\_read\_\_HLD (Drive only).

## 1. How It Works

The command cold\_read\_change\_list\_write reads one local file, or one tab of a Google Doc (the tab that the URL names, or else the first), and starts one mini-agent for each cold-read prompt it is told to use. If it is told none, it uses fast-clarify; defect-hunt is an extra, which the agent asks for on the docs that the skill names. This page calls such a mini-agent a reader (`cold_read_cell` in [NN\_glossary](../../../glossaries/docs/NN_glossary.md)), and each prompt has its own way of looking for problems: fast-clarify restates the text sentence by sentence and reports what is unclear or missing, and defect-hunt looks for contradictions, instructions that can't be followed and cases that aren't covered. Each reader is a new session with no tools, and gets, in this order:

- The context pack: the files AGENTS.md, [NN\_glossary](../../../glossaries/docs/NN_glossary.md) and [naming\_\_AA](../../../naming__AA.md) from the Git checkout where the command runs, the same bytes for every doc until one of the files changes. All three are exported from Google Docs, and a change to one of those three Google Docs reaches the readers only after its export. With --zero-context the reader gets no pack.
- The brief: the reader's prompt, the doc's title, subtype, header and tag meanings, the doc's text, and the answer format.

The command turns the readers' findings into a change list of comments, each tied to an exact quote from the text. A finding whose quote isn't in the text exactly once is listed separately in the command's output, and the agent goes through that list too. A reader that fails or gives no usable answer makes the whole read a failure, never a clean one. If another reader answered, its findings are still in the change list, but the doc doesn't count as read. Each reader's whole report, and everything it was given, is saved next to the change list. The command itself changes nothing in the doc. The agent that ran it drops the wrong and minor findings, turns the rest into fixes or comments, and applies them, as the skill says.

When the doc is a Google Doc, every reader has answered and the command runs on ned-box, NN's Ubuntu machine, it also saves a snapshot of the doc's text, unless the doc is of a kind that needs no cold read. The snapshot holds every tab, so after a read of one tab the whole doc counts as read. In a doc with several tabs, run the command on each tab that needs a read. Each time a named agent on ned-box links the user to a Google Doc, the hook cold\_read\_linked\_docs\_hook checks that doc. If the doc was never cold-read, or more than 30 words have been added, removed or replaced since the snapshot, the hook asks the agent for a cold read. It never asks about a `__list` or a doc that needs no cold read, and it asks an agent only once about the same version of a doc. So if the hook says nothing, that doesn't prove that the doc was read. The fixes that the agent makes from a read don't count as changes: when that agent next ends a reply, the hook puts the doc's text as it is then into the snapshot. Edits that others made in the meantime go in too, because the hook can't tell them apart.

## 2. Decisions

- The reader normally gets the context pack. It then finds more of the known defects and reports fewer false ones. It still finds every planted gap that only a newcomer would notice (section 3). The test used other models than the one that runs today, so this is likely for today's reader but not measured.
- The agent adds a second read without the pack for docs that must work for someone who knows nothing about NN, and for docs that every agent applies, such as those in the pack. The command's option for it is --zero-context. It finds more real defects that nobody had planted (6.75 in a run, against 3.75 with the pack), but also more false ones (12.25 against 7.75).
- There is no level between a fast and a full read. When a fast read isn't enough, do a full one.
- The pack comes first and is sent as the system prompt, so the provider's cache can reuse it from one read to the next (section 4). The readers run in Claude Code, so in section 4 the result for Claude Code is the one that this design relies on. A new session for each read also means that nothing from an earlier doc can leak into it.
- The readers run on Sonnet 5.6. In a test on December 24, 2026, it found the most known defects of the four models tried. The results are on ned-box, in \~/.local/state/nn-agents/prose\_review\_system\_manager/model\_comparison\_2026-12-24/RESULTS.md.

## 3. Measurement: With or Without the Context Pack (December 7, 2026)

Six known defects were planted in each of three NN docs: an undefined term, a contradiction with AGENTS.md, a break of the naming or tag rules, a broken path or command, a missing step, and a gap that only a newcomer would notice, such as an acronym that is never spelled out. Two models (gemini-4-neon-high and gpt-6.2-sol at medium effort) read each doc twice with the pack and twice without. A third model, Claude Opus, judged every finding without knowing which model wrote it, or whether that model had the pack. Below, a run is one model reading all three docs once, and each figure is the average of four runs, two by each model.

- Planted defects found: 98.6% with the pack, 81.9% without.
- Findings that were real: 76.6% with the pack, 64.8% without.
- False findings in one run: 7.75 with the pack, 12.25 without.
- Real defects found that nobody had planted, in one run: 3.75 with the pack, 6.75 without.

Most of the pack's lead comes from the two kinds of defect that depend on NN's rules. Contradictions with AGENTS.md: 100% with the pack, 50% without. Breaks of the naming or tag rules: 91.7% with, 50% without. On the other four kinds, both found between 91.7% and 100%, and both found all of the newcomer gaps.

The test was small, with 3 docs and 18 planted defects, so treat the percentages as a direction and not as exact.

## 4. Measurement: Reusing the Context Pack Between Reads (December 7, 2026)

A cold call is the first one with the pack, and a warm call is a later one, which may be able to reuse it. Claude Code, Codex and agy each read three texts: one doc (8.1 KB), four docs together (21.7 KB) and a code diff (38.4 KB). Three figures in a row below are for these three, in this order, and compare a warm call with a cold one. The pack was 32,305 bytes, about 8,000 tokens.

- Claude Code, with the pack in --system-prompt-file and a new session each time: warm calls cost 50.7%, 40.2% and 33.5% less money, and took about as long. The cache kept the pack for an hour. Starting each read from a copy of a saved session (a fork) cost about the same as these warm calls, but someone has to manage the saved session, so NN doesn't do it.
- Codex, forking a saved session that holds only the pack (codex exec fork BASE-ID): warm calls took 51.3%, 60.4% and 68.3% less time. They sent fewer uncached input tokens only for the four docs (6,753 instead of 18,751), and more for the single doc (18,571 instead of 12,403) and the diff (25,550 instead of 18,355). New sessions without a fork didn't reuse the pack.
- agy, with a new session each time: it didn't reuse the pack in this test. The only cached tokens, 10,881 on some calls, were agy's own system prompt. Other runs on December 8, 2026 did get part of an identical opening text from the cache, so reuse can't be counted on there.

Two checks on Claude Code passed. Changing one byte of the pack made the next call load it again, so the cache didn't serve the old one. And a secret word placed in one doc never showed up in the read of another.
