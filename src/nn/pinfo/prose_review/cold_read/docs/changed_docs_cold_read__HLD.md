Owner: prose_review_system_manager

Parent: [cold\_read\_\_HLD](./cold_read__HLD.md)

To use or change changed\_docs\_cold\_read, read: [prose\_review\_\_AA](../../prose_review__AA.md)

To change how changed\_docs\_cold\_read itself works (its rules, code or tests), also read: [cold\_read\_\_HLD](./cold_read__HLD.md) · prose\_review\_\_contract (Drive only)

---

# How the jobs read what owners forgot

For whoever changes the two timer jobs that cold-read Google Docs by themselves, or reviews or tests such a change. They are built and run on ned-box. The code is in src/nn/pinfo/prose\_review/changed\_docs\_cold\_read/.

## Their job

They find the docs that are due for a read and didn't get one, have them read, and send each owner one message with the findings. They don't cold-read pages that are only files, or the docs that changed\_docs\_cold\_read\_left\_out.json names, and they don't check whether an owner fixed anything.

**Entrance:** the commands run, run\_changed\_paragraphs\_cold\_reads, record\_findings\_taken and findings\_taken\_report (prose\_review\_\_contract (Drive only), section 6), and two timers.

| **Job** | **Starts** | **Reads** | **How much** |
| --- | --- | --- | --- |
| run | Every hour | Whole docs, fast or full, with run\_cold\_read | One, or two while the queue is long and growing |
| run\_changed\_paragraphs\_cold\_reads | Every 15 minutes | What changed, with changed\_paragraphs\_cold\_read | All that are due, at most 100 in 24 hours |

Both hold one lock. While run makes its reads, a start of the other job does nothing, and the next one tries again.

## When a doc is due

- **A fast read:** more than 100 words have changed since the last read of the whole doc, or nobody has ever read it, and this has been so for 20 hours, so that the owner can make the read first.
- **A full read:** the doc's kind gets one, it has settled, and more than 100 words have changed since the last one, or FULL\_READ\_CHECK\_VERSION was raised ([run\_cold\_read\_\_HLD](./run_cold_read__HLD.md)). Settled means that the text that the job keeps is at least 20 hours old. It keeps a new one whenever more than 100 words differ. Drive's time of the last change is no use, because our own programs change docs: on 2026-12-28 it was under a day old for 239 of 240 docs.
- **Both:** it gets only the full one. If it hasn't settled, it gets the fast one first, because a changed text can mislead while the full read waits for days. But a doc of such a kind that nobody has ever read waits for its full one.
- **Changed paragraphs:** at most 100 changed words since the last read of the whole doc, more than 10 of them seen by no reader, and an hour of quiet.
- **A contract** that has been read before gets that read after 20 minutes of quiet, and also after more than 100 words, because coders and testers start from it soon. run leaves it alone until that read is made: a whole read would count its changed promises as read, and only contract\_promise\_checker looks at those. For one that nobody has ever read, [prose\_review\_\_AA](../../prose_review__AA.md), step 2, asks the owner for the first read.

To see that a doc has settled, each run looks at all docs, also when it reads only one.

## Which doc comes first

run takes the doc that has waited longest. How often agents read a doc decides only between docs that became due on the same day, because otherwise a seldom read one could wait for ever. The `user` asked for this, and for small steady work in place of a daily batch, on 2026-12-30. If an owner has two docs with findings of a whole read that aren't recorded, the owner's other docs wait, and the queue goes on with other owners'.

## Findings, and what the owner records

- From a read of the whole doc, findings that say that a link is missing are left out, because readers see no links. So are findings on the header and on text that hasn't changed since the last read of the whole doc (for a full read, the last full one), because owners fix only 8% to 10% of these. Two kinds are sent on the header and unchanged text too: those of writing\_guide\_checker, which looks at the page as a whole, and "Bad name", because the name goes on names\_called\_bad\_by\_cold\_readers\_\_list (Drive only).
- The owner fixes, then runs record\_findings\_taken. If any finding was taken, this moves the cold\_read\_snapshot on to the text as it is then. Without it, the fixes made 6 of 10 docs due again.
- **What can go wrong here:** it takes in everything that anyone has changed since the read. In a contract, a promise changed in between would then never be checked. So the message and [prose\_review\_\_AA](../../prose_review__AA.md), step 2, tell the owner to have such promises read first. No code checks this.
- Once a read has given findings, neither job reads the doc again until the owner has recorded them, because until then the owner's own fixes look like new changes. No program reminds the owner.
- After a full read, recording also puts the doc's fingerprint into Drive. codex, agy and sessions that ended early record theirs only there, so a fingerprint of the present text in Drive counts too, except for a full read under an older FULL\_READ\_CHECK\_VERSION.

## When something fails

- In run, a doc whose read failed waits 4 hours. After two failed reads in a row, all reads of run pause for 4 hours, and then another doc is tried first. So one doc whose read always fails can't stop the queue. run reports a failing doc at once, but only once in 24 hours.
- In the 15-minute job, a doc's first two failures are only warnings, because Google often refuses a single request. From the third in a row on, the doc is reported once in 24 hours, and read again only 4 hours after its last failed read.
- For 20 hours after a full read in which both runs of defect\_hunt failed, and until --without\_codex\_until, which run's service sets, run makes only fast reads. In the second case they go without codex, and a doc that waits for its first read, a full one, gets none.

## Decisions

- **The jobs' fast reads stay:** owners took 158 of 292 findings, 65 of them real faults (2026-12-29). They would have ended if owners had taken under a third, or if hardly any had been a real fault.
- **One job for fast and full reads,** because it already looks at every doc.
- **Prompts and agents' instructions are in the queue too,** although their writers must read them before use: 40 of 158 had no read on record (2026-12-30).
- **Owners do their own reads of all kinds but contracts.** [cold\_read\_\_HLD](./cold_read__HLD.md), section 7, says why. So no contract may stand in changed\_docs\_cold\_read\_left\_out.json unless its owner is told to read it. No code checks this.
- **A system's pages stay in that file only while they are being rewritten.** prose\_review\_system\_manager takes them out when pinfo\_manager says that the rewrite is finished.

## Not built yet, and open

- Nobody has measured the waiting times and failure limits. Known reasons: 20 hours stand for a day, a little less, so that a doc is ready at about the same time of the next day; 20 minutes, because coders and testers start from a contract soon; 100 reads a day, because of the price (about $4 to $8). For the hour of quiet, the 4 hours and the three failures, the reason is unknown.
