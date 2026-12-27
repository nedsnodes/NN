Parent: [maintenance\_\_AA](../maintenance__AA.md) · Exports To: src/nn/operations/maintenance/docs/maintenance\_\_HLD.md · Owner: maintenance\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T10:20Z · #last\_fast\_review: 2026-12-27T06:24Z · #last\_full\_review: pending

Related: maintenance\_\_contract (Drive only) · [root\_cause](../../../common/docs/root_cause.md) · [tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md)

---

# How NN's Maintenance Is Designed

Read this page to change maintenance, or to review or test its code. So far it says only how jobs are chosen. What each job must do is in maintenance\_\_contract (Drive only). To use maintenance, [maintenance\_\_AA](../maintenance__AA.md) is enough.

## 1. How Maintenance Jobs Are Found, Chosen, Paced and Ended

What had to be swept once probably has to be swept regularly. So the set of maintenance jobs needs upkeep of its own.

**Find.** A one-time sweep or cleanup is the best sign that a job is missing. Whoever does one says at its end what it becomes, in its pull request or, if there is none, in a message to maintenance\_manager:

- a rule in changed\_files\_check, the program that looks at each new file right after an agent makes it, and at every file that a commit adds or changes, before the commit. In a file that was there before, only a mistake that the commit adds counts. This is the first choice, because it catches the problem when it is made.
- a regular job, or a line in the weekly or monthly checks that maintenance\_manager does itself
- nothing, with the reason, such as that the cause is gone

Maintenance also looks for unused things: programs that nobody runs, old files, names that were replaced. It asks their owner, and deletes nothing without the owner's word. A design in progress isn't unused, because it is a plan.

**Choose.** First try to end the problem at its source. Only a problem that has happened, or whose triggering case you can show, gets a job. [maintenance\_\_AA](../maintenance__AA.md), section 3, has the full rule and says who approves a job.

**Pace.** maintenance\_manager sets each job's pace. It follows from what one sweep costs and how fast the problem comes back. A cheap sweep can run every hour, and a hard one perhaps every 100 hours. These two are examples, not limits.

**Trickle.** Maintenance runs a little at a time, and never as one big batch. While ned-box has CPU and memory to spare, no job has to wait for a quiet time. [maintenance\_\_AA](../maintenance__AA.md), section 2, says how to spread out a job that has many items.

**End.** Each job says what would end it, such as four weeks in a row in which it runs without an error and finds nothing. maintenance\_manager looks at how much each job has found in its weekly check. A job that finds nothing runs less often, or is removed, unless its problem is rare but would cost much, such as a full disk.

An example: a one-time count found that agents write thousands of throwaway scripts a week, and that most do one of five things. The count became a weekly check. When at least 10 agents write 100 scripts of a new kind in a week, maintenance\_manager asks the owner of the tool that should do that work to add it to the tool. The check ends after four weeks without a new kind.
