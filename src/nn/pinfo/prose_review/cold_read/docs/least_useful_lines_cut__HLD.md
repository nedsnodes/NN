Owner: prose_review_system_manager

Parent: [cold\_read\_\_HLD](./cold_read__HLD.md)

To use or change least\_useful\_lines\_cut, read: prose\_review\_\_contract (Drive only), section 9

To change how least\_useful\_lines\_cut itself works (its rules, code or tests), also read: [cold\_read\_\_HLD](./cold_read__HLD.md) · [mini\_agents\_\_HLD](../../../../agent_systems/mini_agents/docs/mini_agents__HLD.md)

---

# How the least useful lines of pages are cut

For whoever changes the job that shortens long pages, or reviews or tests such a change. It is built, but its timer has been off since 2026-12-30: the first pass cut lines that agents need. Until the timer, nn-least-useful-lines-cut, is on again, use the command run only with --dry\_run. The code is in src/nn/pinfo/prose\_review/least\_useful\_lines\_cut/.

## Its job

Agents add to pages and hardly ever delete. The job takes out what is least useful, and must, the most important first:

1. Lose nothing that an agent needs in ordinary work.
2. Respect the pages that the `user` works on.
3. Save words.

It may join neighboring sentences into a shorter one, but otherwise doesn't reword or reorder, and it leaves out contracts, test plans, lists, glossaries, prompts, messages, instructions and skills, pages with kept cases, and some more (prose\_review\_\_contract (Drive only), section 9).

**Entrance:** the command, prose\_review\_\_contract (Drive only), section 9.

## One pass over a page

| **Step** | **Who** | **What it does** | **Why** |
| --- | --- | --- | --- |
| 1. Name cuts | A fresh Opus agent, not the owner | Names the least useful sentences, each with a reason | An owner is biased toward its own words |
| 2. Look for exact facts | Code | Refuses a cut that would lose an exact fact, such as an option, a path or an exit code, that stands nowhere else. It doesn't know every kind of fact, so step 3 has to watch for them too. Cuts for the reason "history" are exempt, except on a page where the job only suggests | What was lost in the tests were such facts. The numbers of a past test are what "history" is for |
| 3. Prove each cut | A second Opus agent | Gives a quote that shows that the line is said elsewhere, says that it is needless, or stops the cut because something would be lost | Asked only what to put back, it stopped 3 of about 210 cuts. Asked for proof of each, it stopped 46 |
| 4. Make up a job | An Opus agent | Writes, for each cut, a job in which the old words matter, if it can | Jobs about the whole page miss small losses |
| 5. Do the job | A fresh Opus agent | Does it with the shortened page, once. Another agent judges | In 147 of 152 misses, three more tries missed it again, so repeats aren't worth their price |
| 6. Sort | Sol, not for designs | Says whether a missed job comes up in ordinary work | 39 of 147 missed lines mattered only in an odd job |
| 7. Cut | Code | Cuts what is left, and tells the owner | Any line can be put back, and a line put back is never cut again |

If an agent fails or the page has changed meanwhile, nothing is cut and the page stays due, after a failure for a next try in 20 hours. Only if the sorter fails are the other cuts made, without those that it should have judged.

## Rules

- **On a page that the `user` has edited, or with the `#suggest` tag, it only suggests,** at most 10 cuts at a time, and only what the page says a second time. The `user` wants no page shortened under their hands (nn-leader, 2026-12-30). Agents get the short text at once all the same, because nn-gdocs read applies suggestions. Code can't tell which words are the `user`'s, so the rule holds for the whole page. Drive names one editor for each version, so an edit of the `user` right before an agent's can be missed.
- **On all other pages it cuts at once,** without asking. If it can't tell whether the `user` has edited a page, the page waits. It cuts at once also on one that the `user` only reads, because code can't see that.
- **A page is due again when a tenth of it is new.** What a pass can take out grows with the share that is new. The tenth is a guess. prose\_review\_system\_manager sets it after 20 later passes, by passes.jsonl.

## Decisions, with the ways not taken

- **Shortening is worth it:** the `user` finds shorter prose better. With a third of five pages cut, agents missed 3.3% of the points in 25 real jobs, and 1.2% with the full pages (result: \~/.local/state/nn-agents/prose\_review\_system\_manager/cut\_lines\_test\_2026-12-30/RESULT.md).
- **"Never comes up" isn't offered as a reason:** all 8 cuts that did harm in that test had been made for it, and none of the 62 made for another reason did harm. Allowing it only when old sessions show no such case doesn't help: that would have let only 3 of 54 such cuts through.
- **One pass, not rounds of 10%:** the rounds never stopped by themselves. Passes that stop as soon as one line is missed lost nothing, but left 94% of the words, for $7 a page (result: \~/.local/state/nn-agents/prose\_review\_system\_manager/shrink\_in\_passes\_2026-12-30/RESULT.md).
- **Each cut is tested before it is made,** because of the first pass: of its 808 cuts of at least 6 words, 108 had to go back. The second agent had called half of them needless, and had proved the other half with a quote that said only a part.
- **The job is done only with the shortened page:** with the old page, only 1 of 319 jobs was missed. These runs and the repeated tries together cost over half of the money and decided almost nothing.
- **One sorter, and on Sol:** of the 108 lines that Sol or Opus wanted back, Sol wanted 107 and Opus 47.
- **No sorter for designs:** they had the most harmful cuts in the first pass (62 of 324, other pages 46 of 484), and nn-leader wants more care there (2026-12-30). About 9% of the cuts there aren't made, though they could be.

## Not built yet, and open

- The timer goes on again once prose\_review\_system\_manager has seen, in a --dry\_run of three pages, one of them a design, that no cut takes out what an agent needs.
- The test shows that somebody could miss a line, not how often. For 489 of 808 cuts no job could be made up, so these rest on the second agent alone.
