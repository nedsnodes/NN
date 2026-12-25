Parent: [NN\_\_AA](../../../NN__AA.md) · Exports To: src/nn/user\_experience/user\_experience\_\_AA.md · Owner: user\_experience\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T07:02Z · #last\_fast\_review: 2026-12-25T07:02Z · #last\_full\_review: pending

---

How the user and the agents work together. So far this system covers one thing: asking the user for what only they can do or decide. Two short pages hold those requests, so that the user can see what matters most in about a minute, without reading anything else.

- What goes where: user\_tasks\_\_list holds jobs that only the user can do, most important first. Questions and decisions go on a separate questions page, linked in the first line of user\_tasks\_\_list. Neither page records what agents did.
- Who keeps them: only nn-leader edits the two pages, apart from the user. Other agents send nn-leader their jobs and questions with SendMessage.
- How the user answers a question: by typing after the word "Answer:" below it on the questions page, by replying to the comment about it in a linked doc, or in chat with nn-leader.
- How the user closes a job: by telling nn-leader that it's done, or by typing that under the job on user\_tasks\_\_list. nn-leader checks where it can that it's done, then deletes the job.
- How an agent learns of the answer: nn-leader sends it to the agents it affects, then removes the question. If an agent needs the user's approval, a message from nn-leader isn't enough: the agent waits until the user tells it directly.

Limit: nn-leader is told automatically when the user edits user\_tasks\_\_list, but not when the user replies in a linked doc. It finds those replies only when it checks the linked docs.

| **Doc** | **What it covers** |
| --- | --- |
| user\_tasks\_\_list (Drive only) | Jobs that only the user can do, and a link to the questions page |
| [user\_tasks\_\_runbook](./docs/user_tasks__runbook.md) | How agents add items, handle the user's answers and keep the list short |
