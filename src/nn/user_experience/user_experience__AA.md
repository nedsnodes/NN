Parent: [NN\_\_AA](../../../NN__AA.md) · Exports To: src/nn/user\_experience/user\_experience\_\_AA.md · Owner: user\_experience\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T20:51Z · #last\_fast\_review: 2026-12-26T06:42Z · #last\_full\_review: 2026-12-26T06:42Z

---

How the user and the agents work together. So far this system covers one thing: asking the user for what only they can do or decide. One page holds those requests, most important first, each explained so that the user understands it without reading anything else.

- What goes on it: user\_tasks\_\_list (Drive only) holds questions, reviews, concerns, and jobs that only the user can do, all in one format ([user\_tasks\_\_runbook](./docs/user_tasks__runbook.md), section 2). It doesn't record what agents did.
- Who keeps it: nn-leader. An agent whose work is blocked until the user acts adds its own item; everything else goes to nn-leader with SendMessage.
- How the user answers a question: by typing after the word "Answer:" below it on user\_tasks\_\_list (Drive only), by replying to the comment about it in a linked doc, or in chat with nn-leader.
- How the user closes a job: by telling nn-leader that it's done, or by typing that under the job on user\_tasks\_\_list (Drive only). nn-leader checks where it can that it's done, then tells the agents that were waiting for it and deletes the job ([user\_tasks\_\_runbook](./docs/user_tasks__runbook.md), section 4).
- How an agent learns of the answer: nn-leader sends the agents it affects the user's exact words and what they were answering, then removes the question. A yes that nn-leader passes on counts as the user's approval once the agent has found those words itself, in the record of nn-leader's chat or in the user's own comment, as [agent\_messaging\_\_HLD](../agent_systems/coordination/agent_messaging/docs/agent_messaging__HLD.md), section 2, describes.

Limit: nn-leader is told automatically when the user edits user\_tasks\_\_list (Drive only), but not when the user replies in a linked doc. It reads the linked docs each time it is told of an edit to that page, at the end of each round of its work, when its context window is half full, and before a compaction. A reply in a linked doc waits until then.

| **Doc** | **What it covers** |
| --- | --- |
| user\_tasks\_\_list (Drive only) | Everything that needs the user, most important first: questions, reviews, and jobs that only the user can do |
| [user\_tasks\_\_runbook](./docs/user_tasks__runbook.md) | How agents add items, and how nn-leader keeps the page and handles the user's answers |
