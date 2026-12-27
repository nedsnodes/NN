Parent: [NN\_\_AA](../../../NN__AA.md) · Exports To: src/nn/code\_to\_design/code\_to\_design\_\_AA.md · Owner: code\_to\_design\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T21:18Z · #last\_fast\_review: 2026-12-27T21:18Z · #last\_full\_review: 2026-12-27T21:18Z

Read to change: [code\_to\_design\_\_HLD](./docs/code_to_design__HLD.md)

---

# code\_to\_design: what it is for, how to get a design of existing code, and its limits

Writes an up-to-date design from code that exists. It is a lasting part of `NN`, with two uses:

- Before a new feature. Once code exists, it is the main source of truth, and its old design may be out of date. So `code_to_design` writes the design anew from the code, and the feature is added to that design. Then agents change the existing code to match, through `design_to_main`. They don't build the program again.
- Before a rewrite of a whole project, ours or someone else's, that we want to improve. Agents build it again from its design, also through `design_to_main`.

## Get a Design

No tool for it exists yet, and no rule asks you to use it before a feature. If you want a design of existing code, message code\_to\_design\_manager, who makes it by hand. Say:

- where the code is
- whether it is for a new feature or a rewrite, and which feature, or what the rewrite should make better
- if there are any: its old design, its other records, such as issues and pull requests, and people who know the code

You get links to a set of docs that say what the project does, with every public interface, what its parts are, and why it is built that way.

- Each statement says where it comes from, such as lines of the code, a record or a guess. Before you build on a guess, ask code\_to\_design\_manager. If nobody knows, build so that the guess doesn't matter, or tell your user or manager about the risk.
- Each behavior is marked as meant, accident or not known. Someone may depend on an accident too, so in a rewrite too, keep every behavior, unless your feature needs it changed or a change to it has been approved.
- The design may propose changes, such as a fix for a bug. Don't build these until they are approved. Who approves them isn't decided yet, so ask code\_to\_design\_manager.
- For a feature, add it to the design. Then go on with [design\_to\_main\_\_AA](../design_to_main/design_to_main__AA.md).
- If the design turns out to be wrong, or misses something that you need, tell code\_to\_design\_manager, and don't build that part until it is corrected.

## How Far to Trust It

We have tested it once, on one small and easy program of `NN`, on 2026-12-27. Three agents rebuilt the program from its design alone, and the copies passed 345, 350 and 350 of its 352 tests. But the design left out a reason that stood in the program's docs, and agents who later changed the program with this design got one of three changes wrong. So before you change something that looks odd, search its docs, commits and pull requests for the reason yourself.
