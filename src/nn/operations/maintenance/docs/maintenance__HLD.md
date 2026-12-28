Owner: maintenance_manager

Parent: [maintenance\_\_AA](../maintenance__AA.md)

Related: maintenance\_\_contract (Drive only) · [root\_cause](../../../common/docs/root_cause.md) · [tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md)

---

# How NN's Maintenance Is Designed

Read this page to change maintenance, or to review or test its code. So far it says only how jobs are found, chosen, paced and ended, and why their files are copied. What each job must do is in maintenance\_\_contract (Drive only). To use maintenance, [maintenance\_\_AA](../maintenance__AA.md) is enough.

## 1. How Maintenance Jobs Are Found, Chosen, Paced and Ended

What had to be swept once probably has to be swept regularly. So the set of maintenance jobs needs upkeep of its own.

**Find.** A one-time sweep or cleanup is the best sign that a job is missing. Whoever does one says at its end what it becomes, in its pull request or, if there is none, in a message to maintenance\_manager:

- a rule in changed\_files\_check, the program that checks agents' files as they make them and commit them. changed\_files\_check\_\_HLD (Drive only) says which files it checks, and when. Of the three, this is the first choice, because it catches the problem when it is made.
- a regular job, or a line in the weekly or monthly checks that maintenance\_manager does itself. This is only a proposal, so send it to maintenance\_manager even if it is in a pull request.
- nothing, with the reason, such as that the cause is gone

Maintenance also looks for unused things: programs that nobody runs, old files, names that were replaced. maintenance\_manager asks their owner, and nothing is deleted until the owner says that it may go. A design in progress isn't unused, because it is a plan.

**Choose.** First try to end the problem at its source. Only a problem that has happened, or whose triggering case you can show, gets a job. [maintenance\_\_AA](../maintenance__AA.md), section 3, has the full rule and says who approves a job.

**Pace.** maintenance\_manager sets each job's pace. It follows from what one sweep costs and how fast the problem comes back. A cheap sweep can run every hour, and an expensive one perhaps every 100 hours. These two are examples, not limits.

**Trickle.** Maintenance runs a little at a time, and never as one big batch. While ned-box has CPU and memory to spare, no job has to wait for a quiet time. [maintenance\_\_AA](../maintenance__AA.md), section 2, says how to spread out a job that has many items.

**End.** Each job says what would end it, such as four weeks in a row in which it runs without an error and finds nothing. In its weekly check, maintenance\_manager looks at how much each job has found. It makes a job that finds nothing run less often, and removes it once what would end it has come. But it keeps a job whose problem is rare and would cost much, such as a full disk, however long it finds nothing.

An example: a one-time count found that agents write thousands of throwaway scripts a week, and that most do one of five things. The count became a weekly check. When at least 10 agents together write 100 scripts or more of a new kind in a week, one that no earlier count found, maintenance\_manager asks the owner of the tool that should do that work to add it to the tool. The check ends after four weeks without such a kind.

## 2. Why Job Files Are Copied

The job files in \~/.config/systemd/user on ned-box are copies, not links to the repo: if a linked file were moved, its job would stop without a word. Nothing updates a copy by itself. So once a change to a job file is merged, install the file again: the comment at the top of each .service file says how. If the change removes a job, disable its timer and delete its copies. maintenance\_manager's weekly check compares the copies with the repo, and finds those that someone forgot.
