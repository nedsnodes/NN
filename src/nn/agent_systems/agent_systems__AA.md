Parent: [NN\_\_AA](../../../NN__AA.md) · Exports To: src/nn/agent\_systems/agent\_systems\_\_AA.md · Owner: agent\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T09:57Z · #last\_fast\_review: 2026-12-25T06:48Z · #last\_full\_review: pending

---

How we create, instruct, run and coordinate AI agents. The agents themselves, and each one's own files, are in the Drive folder agents/. Which agent owns what is in agents\_roster.

| **Doc** | **What it covers** |
| --- | --- |
| [named\_agent\_lifecycle\_\_HLD](./named_agents/docs/named_agent_lifecycle__HLD.md) | Creating, starting, parking and retiring a long-lived named agent |
| [agent\_reincarnation\_\_runbook](./named_agents/docs/agent_reincarnation__runbook.md) | How an agent hands off to a fresh session of itself |
| [mini\_agents\_\_HLD](./mini_agents/docs/mini_agents__HLD.md) | Small, single-job agents and how they are started |
| [agent\_instructions\_\_AA](./agent_instructions/agent_instructions__AA.md) | Where each kind of agent instruction belongs |
| [agent\_context\_loading\_\_best\_practices](./agent_instructions/docs/agent_context_loading__best_practices.md) | What each coding agent loads into its context, and when |
| [agent\_memory\_to\_docs\_\_HLD](./agent_memory/docs/agent_memory_to_docs__HLD.md) | Moving rules out of agents' private memory into the docs |
| [agent\_session\_continuity\_\_HLD](./agent_memory/docs/agent_session_continuity__HLD.md) | What an agent saves so that its next session can carry on |
| [agent\_tasks\_\_HLD](./agent_tasks/docs/agent_tasks__HLD.md) | The shared list of work agents pick from |
| [coordination\_\_AA](./coordination/coordination__AA.md) | How agents work together and call each other |
| [agent\_messaging\_\_HLD](./coordination/agent_messaging/docs/agent_messaging__HLD.md) | How agents send messages and learn that one has arrived |
| [peer\_agents\_\_HLD](./coordination/peer_agents/docs/peer_agents__HLD.md) | Agents that work as independent peers |
| [second\_opinions\_\_runbook](./coordination/docs/second_opinions__runbook.md) | Asking another model for advice |
| models\_\_AA (Drive only) | Which AI model to use for a job, and the command that runs it |
| agent\_systems\_\_contract (Drive only) | Everything the tools that start, park, resume and wake named agents promise |

## Notes

- The user: hooks, path-scoped rules and other ways of interrupting an agent may belong together in one design, such as an Interrupting Agents HLD.
