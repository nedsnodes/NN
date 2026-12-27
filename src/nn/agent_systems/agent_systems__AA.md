Parent: [NN\_\_AA](../../../NN__AA.md) · Exports To: src/nn/agent\_systems/agent\_systems\_\_AA.md · Owner: agent\_systems\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T02:07Z · #last\_fast\_review: 2026-12-26T04:36Z · #last\_full\_review: 2026-12-26T04:36Z

---

How we create, instruct, run and coordinate AI agents. NN has two kinds of agent. A named agent is long-lived: it has a name, an area that it owns, and a session handoff note that carries its work from session to session ([agent\_session\_continuity\_\_HLD](./agent_memory/docs/agent_session_continuity__HLD.md)). Use one for work that goes on for weeks and needs an owner. A mini-agent does one small job with little context, for the tool or agent that started it, and then ends. Use one when a single step needs judgment. Any agent can also work as another's peer: it does its part in its own session and with its own GitHub and Google accounts, so its work doesn't fill the other agent's context as a subagent's brief and findings do. Each named agent's instructions are in the Drive folder agents/. Only nn-leader still keeps a handoff doc instead of a note. Which agent owns what is in [agents\_roster](./named_agents/agents_roster.md).

| **Doc** | **What it covers** |
| --- | --- |
| [named\_agent\_lifecycle\_\_HLD](./named_agents/docs/named_agent_lifecycle__HLD.md) | Creating, starting, parking, waking and retiring a named agent, and resuming one after a crash |
| [agent\_reincarnation\_\_runbook](./named_agents/docs/agent_reincarnation__runbook.md) | The steps for a named agent to hand off to a fresh session of itself, including its session handoff note |
| [mini\_agents\_\_HLD](./mini_agents/docs/mini_agents__HLD.md) | Small, single-job agents and how they are started |
| [agent\_instructions\_\_AA](./agent_instructions/agent_instructions__AA.md) | Where each kind of agent instruction belongs |
| [agent\_context\_loading\_\_best\_practices](./agent_instructions/docs/agent_context_loading__best_practices.md) | What Claude Code, Codex and Antigravity each load into an agent's context, and when |
| [agent\_memory\_to\_docs\_\_HLD](./agent_memory/docs/agent_memory_to_docs__HLD.md) | Why agents keep no private memory, where their rules go instead, and what is left to move |
| [agent\_session\_continuity\_\_HLD](./agent_memory/docs/agent_session_continuity__HLD.md) | The design behind handing off and resuming: what an agent saves so that its next session can carry on |
| [agent\_tasks\_\_HLD](./agent_tasks/docs/agent_tasks__HLD.md) | The design of the shared task list. The list itself, where agents pick work, is agent\_tasks\_\_list (Drive only) (Drive only) |
| agent\_waits\_\_HLD (Drive only) | A proposal, not decided: how an agent says what it waits for, and is woken when it happens |
| [coordination\_\_AA](./coordination/coordination__AA.md) | How agents work together and call each other |
| [agent\_messaging\_\_HLD](./coordination/agent_messaging/docs/agent_messaging__HLD.md) | How agents send messages and learn that one has arrived |
| [peer\_agents\_\_HLD](./coordination/peer_agents/docs/peer_agents__HLD.md) | When an agent should work as a peer of the agent that needs the work, instead of as its subagent. Codex is the first case |
| [second\_opinions\_\_runbook](./coordination/docs/second_opinions__runbook.md) | Asking another model for advice |
| models\_\_AA (Drive only) | Which AI model to use for a job, and the command that runs it |
| agent\_systems\_\_contract (Drive only) | What the tools that start, park, resume and wake named agents, and the tool that finds an agent's next task, promise. The other agent tools have no contract yet |
| agent\_systems\_risky\_cases\_\_list (Drive only) | Cases in these tools that are likely to go wrong, for agent\_systems\_test\_manager to check its test plan against |
| agent\_systems\_\_test\_plan (Drive only) | Which promises of the contract are tested, and which aren't |
| coders\_and\_test\_managers\_\_HLD (Drive only) | Coders, test managers and test coders: what each does, which subsystems have them, and what they cost |

## Notes

- An idea from the user, not yet decided or assigned: hooks, path-scoped rules and other ways of interrupting an agent may belong together in one design, such as an Interrupting Agents HLD.
