Owner: agent_systems_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

Read to use: [agent\_systems\_manager\_\_runbook](./docs/agent_systems_manager__runbook.md) · [mini\_agent\_kind\_change\_\_runbook](./mini_agents/docs/mini_agent_kind_change__runbook.md) · [agent\_instructions\_\_AA](./agent_instructions/agent_instructions__AA.md) · [coordination\_\_AA](./coordination/coordination__AA.md) · [agents\_roster](./named_agents/agents_roster.md) · agent\_tasks\_\_list (Drive only) · [agent\_tasks\_\_runbook](./agent_tasks/docs/agent_tasks__runbook.md) · claude\_down\_\_runbook (Drive only)

Read to change: [named\_agent\_lifecycle\_\_HLD](./named_agents/docs/named_agent_lifecycle__HLD.md) · coders\_and\_test\_managers\_\_HLD (Drive only) · [mini\_agents\_\_HLD](./mini_agents/docs/mini_agents__HLD.md) · [agent\_tasks\_\_HLD](./agent_tasks/docs/agent_tasks__HLD.md) · agent\_waits\_\_HLD (Drive only) · agent\_systems\_\_contract (Drive only)

---

# NN's agents: which kinds there are, and what you do with them

NN's work is done by AI agents. A named agent is long-lived: it has a name, an area that it owns, and a session handoff note that carries its work from session to session. Use one for work that goes on for weeks and needs an owner; [agents\_roster](./named_agents/agents_roster.md) says which agent owns what. A mini-agent does one small job with little context, for the tool or agent that started it, and then ends. Any agent can also work as another's peer: it does its part in its own session, with its own GitHub and Google accounts. Its briefs and findings then don't fill the context of the agent that it helps, as a subagent's would. The terms of this subsystem are in [agent\_systems\_\_glossary](./docs/agent_systems__glossary.md).

## What You Do

- You learned something that should last: write it on the page where a reader would look for it ([pinfo\_\_runbook](../pinfo/docs/pinfo__runbook.md), "Put Something in Its Place", and if agents must follow it, "Get Agents to Follow a Rule"). Do it as soon as it is settled, not when your session ends. If that page is `#suggest`, suggest it there, and keep no copy. Never save it in your AI tool's own memory, not even as a pointer to a page.
- A job of yours starts to wait for someone, a merge or a date, or you find a task for another agent or for whoever is free (Owner: unclaimed): add a row to agent\_tasks\_\_list (Drive only) then. If you give the row to another agent, message that agent too. If the job waits for a date, the merge of a pull request or the end of another task, write 2027-01-02, PR-700 or the task's ID in the row's `#blocked_by`: a program then messages you when it has come, also if you are parked, so set no timer ([coordination\_\_AA](./coordination/coordination__AA.md), "Messages from Programs, and Reminders"). Nothing else in a row starts a parked agent, so if you wait for another agent, write event there and ask that agent to message you. A new session of yours gets your rows in its first prompt, but a session that is opened again with its old conversation doesn't, so look at the list yourself then. Your AI tool's own task list is scratch work for one session.
- You have no work left: if your instructions say that you pick tasks, choose one from agent\_tasks\_\_list (Drive only), as [agent\_tasks\_\_runbook](./agent_tasks/docs/agent_tasks__runbook.md) says in "Picking a Task". If its row is unclaimed, first claim it: nn-gdocs doc\_change\_list\_apply with {"op": "table\_cell\_set", "row\_key": ID, "column": "Owner", "text": YOUR\_NAME, "expect": "unclaimed"}. If that is refused, another agent was faster, so choose again. If there is none, or you don't pick tasks, park, with the command in your instructions: that ends your session until a message starts you again. (Only nn-leader, which coordinates the others, never parks.) Don't park while a review or CI run of yours goes on: wait for it with a background command, whose end continues your session. If you wait for the user's answer, put the question on user\_tasks\_\_list (Drive only), as [user\_tasks\_list\_updating\_\_runbook](../user_experience/docs/user_tasks_list_updating__runbook.md) says, ask nn-leader to message you the answer, and then park.
- A hook says that your context is past its limit, or the user or nn-leader asks you to hand off: finish the task in hand, then run the command that the hook or your instructions give, and do what its output says. You need nobody's permission. If a subagent or background command of yours still runs, wait for it first. If somebody wants the hand-off at once, don't wait: name it and its output file in your session handoff note. Don't wait for a watcher either, a command that only waits for something to happen: name it in the note, with the command that starts it again.
- You need another agent, or another AI model: [coordination\_\_AA](./coordination/coordination__AA.md) and the call-agent skill.
- One step of your work needs judgment but little context: give it to a mini-agent, if everything it needs can be written down beforehand, and its answer is short and in a form that code can check. If the step needs no judgment, write plain code. In any other case, do it yourself. The call-agent skill has the command.
- An agent hangs, crashed or doesn't answer: tell agent\_systems\_manager, or coordination\_manager if it is agent\_systems\_manager. If its tmux session is gone, it parked or crashed, and a message starts it. You may also start a crashed one yourself, as [agent\_systems\_manager\_\_runbook](./docs/agent_systems_manager__runbook.md) says.
- NN needs a new named agent, or no longer needs one: tell agent\_systems\_manager. The `user` approves both.
- You need a skill or plugin of the `user`'s claude.ai account that your session doesn't have, such as docx, pdf, Figma or Slack: ask agent\_systems\_manager, who can turn them all on for you from your next start. They are off for the named agents on ned-box, because their lists make every start dearer.
- You write or change an agent's instructions: [agent\_instructions\_\_AA](./agent_instructions/agent_instructions__AA.md).

## Limits

- Nothing notices an agent that crashed or hangs. So if you wait for an agent's answer and it is overdue, look yourself, and do what "An agent hangs, crashed or doesn't answer" above says.
- Starting, parking and waking work only for Claude Code agents, not for codex and agy.

## Child Pages

Open only the page that your job needs.

- agent\_tasks\_\_list (Drive only): the tasks of the named agents, one row each
- [agent\_tasks\_\_runbook](./agent_tasks/docs/agent_tasks__runbook.md): how to propose, pick, test and finish a larger task
- [coordination\_\_AA](./coordination/coordination__AA.md): messages from programs, reminders, and calling other companies' AI models
- [agent\_instructions\_\_AA](./agent_instructions/agent_instructions__AA.md): where an agent's instruction belongs, and how to add or change one
- [mini\_agent\_kind\_change\_\_runbook](./mini_agents/docs/mini_agent_kind_change__runbook.md): how to add, change and test a kind of mini-agent
- [agent\_systems\_manager\_\_runbook](./docs/agent_systems_manager__runbook.md): how to create, retire and rescue a named agent
- claude\_down\_\_runbook (Drive only): what to do when our Claude agents can't work
- [agent\_systems\_\_glossary](./docs/agent_systems__glossary.md): the terms of this subsystem
