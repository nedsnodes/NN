Parent: [NN\_\_AA](../../../NN__AA.md) · Exports To: src/nn/operations/operations\_\_AA.md · Owner: operations\_manager, with setup\_manager, maintenance\_manager and efficiency\_manager for their parts · Status: #raw · #edit · #last\_edit: 2026-12-25T07:02Z · #last\_fast\_review: 2026-12-25T07:02Z · #last\_full\_review: pending

---

Setting NN up, keeping it running, and making it efficient.

When something breaks or costs too much, message the agent that owns it:

- Setting up, upgrading or removing NN on a machine, or a setup that later breaks: setup\_manager.
- An agent session that crashes or doesn't restart: agent\_systems\_manager.
- A tool that fails during a task: follow its error message first. If the tool needs a fix, message its owner, listed in tools\_\_list.
- A mistake or stale state that no running task is handling, including one that wastes tokens: maintenance\_manager, who fixes it or passes it to the owner of what needs fixing.
- Work that costs too much with no mistake behind it: efficiency\_manager.
- A machine that goes down, along with any agent sessions that crash with it, or anything not listed here: operations\_manager.

| **Doc** | **What it covers** |
| --- | --- |
| [setup\_\_AA](./setup/setup__AA.md) | Our two machines and how to set them up |
| [maintenance\_\_AA](./maintenance/maintenance__AA.md) | Regular checks that find and fix what goes wrong between tasks, such as repeated mistakes, stale state and drifted copies |
| [efficiency\_\_AA](./efficiency/efficiency__AA.md) | Measuring and lowering what agents cost in tokens, context and time |

## Notes

- The user: keep the designed system apart from the hardware and software now running (logical and physical architecture).
