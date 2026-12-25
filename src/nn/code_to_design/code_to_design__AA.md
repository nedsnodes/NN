Parent: [NN\_\_AA](../../../NN__AA.md) · Exports To: src/nn/code\_to\_design/code\_to\_design\_\_AA.md · Owner: code\_to\_design\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T05:55Z · #last\_fast\_review: pending · #last\_full\_review: pending

---

Takes an implementation, ours or someone else's project that we want to improve, and turns it into a design. The design then goes through design\_to\_main, so that we can rewrite it our way.

## Design

This part belongs to code\_to\_design\_manager. Nothing is built yet. Its main purpose is to let us rewrite almost any project from scratch using our information architecture. A design taken only from the code would be documentation in the old sense: it says again what any agent can read for itself. So the design must hold what the code can't say, and that has to come from the project's records and its people. About our own projects it tells us little that is new. But where a project's original design still exists, the differences between it and the design the code implies are worth reading: each may be a mistake, a design that was never updated, or a decision nobody wrote down. It needs:

- A mini\_agent that reads the code and says what it does, one part at a time, and points to the lines that show it.
- A search for intent in the project's history, issues, comments and docs, because code doesn't say what it was meant to do.
- A label on every statement: seen in the code, found in the project's records, or guessed. Where the code and the records disagree, it says so.
- A glossary for that project, so that its design uses fixed words too.
- The same judges that check NN's own docs.
