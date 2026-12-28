Owner: operations_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

---

Setting NN up, keeping it running, and making it efficient.

When something breaks or costs too much, message the agent that owns it:

- Setting up, upgrading or removing NN on a machine, or a setup that later breaks: setup\_manager.
- An agent session that crashes or doesn't restart: agent\_systems\_manager.
- A tool that fails during a task: follow its error message first. If there is none, it doesn't help, or the tool needs a fix, message the tool's owner (operations\_manager if none is listed). Owners are in [tools\_\_list](../tools/tools__list.md).
- Any other mistake or stale state that no running task is fixing, or that a task tried to fix and couldn't, including one that wastes tokens: maintenance\_manager, who fixes it or passes it to the owner of what needs fixing.
- Work that costs too much with no mistake behind it: efficiency\_manager. If you don't know why it costs too much: operations\_manager.
- A machine that goes down, along with any agent sessions that crash with it, or anything not listed here: operations\_manager. If ned-box itself is down, tell nn-leader on the Mac instead, because operations\_manager runs on ned-box.
- ned-box's operating system settings (systemd, /etc, updates and restarts), even when NN's setup made the setting that broke: operations\_manager, until there is an ubuntu-manager, which the agents roster plans. Only operations\_manager restarts ned-box, so message it if you want a restart. It follows the steps in [ned\_box\_restart\_\_runbook](./docs/ned_box_restart__runbook.md).

| **Doc** | **What it covers** |
| --- | --- |
| [setup\_\_AA](./setup/setup__AA.md) | Our two machines and how to set them up |
| [maintenance\_\_AA](./maintenance/maintenance__AA.md) | Regular checks that find and fix what goes wrong between tasks, such as repeated mistakes, stale state and drifted copies |
| [efficiency\_\_AA](./efficiency/efficiency__AA.md) | Measuring and lowering what agents cost in tokens, context and time |

## Pages about Our Machines

On a page that describes our machines, such as [setup\_\_AA](./setup/setup__AA.md), keep the designed system apart from what is running now:

- Most sections describe the design: what each machine is for and how it is meant to be set up.
- One section at the end, What Is Running Now, says what hardware and software each machine has now, and when that was checked. The page's owner updates it, with its date, when a machine changes. For anything that updates often, such as a program's version, it gives the command that shows it, not the value.

A runbook needs no such section, because it holds steps, not a description.

## Notes

- The user: keep the designed system apart from the hardware and software now running (logical and physical architecture).
