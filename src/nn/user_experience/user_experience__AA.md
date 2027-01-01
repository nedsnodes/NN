Owner: user_experience_manager

Parent: [NN\_\_AA](../../../NN__AA.md)

---

How the user and the agents work together. This system covers two things. The first is how the shared document editor behaves for a person: doc\_editor\_behavior\_\_HLD (Drive only). The second, described here, is asking the `user` for what only they can do or decide. One page holds those requests, most important first, each explained so that the user understands it without reading anything else.

- What goes on it: user\_tasks\_\_list (Drive only) holds questions, reviews, concerns, and jobs that only the user can do, all in one format ([user\_tasks\_list\_updating\_\_runbook](./docs/user_tasks_list_updating__runbook.md), section 2). It doesn't record what agents did.
- Who keeps it: nn-leader. Any agent adds its own items, without asking nn-leader first; nn-leader orders them and removes them.
- How the `user` answers an item, or comments on it: by typing anywhere in the item, such as after the word "Answer:" at its end, or adding a comment there, on user\_tasks\_\_list (Drive only), by replying to the comment about it in a linked doc, or in chat with nn-leader.
- How the user closes a job: by telling nn-leader that it's done, or by typing that anywhere in the job on user\_tasks\_\_list (Drive only). nn-leader checks where it can that it's done. If it is, it tells the agents that were waiting for it and deletes the job ([user\_tasks\_list\_updating\_\_runbook](./docs/user_tasks_list_updating__runbook.md), section 4).
- How an agent learns of the answer: nn-leader sends the agents it affects the user's exact words and what they were answering, then removes the question, once all of it is answered, and tells the `user` so in chat. What the `user` typed on an item that stays keeps its place there, with a reply below it ([user\_tasks\_list\_updating\_\_runbook](./docs/user_tasks_list_updating__runbook.md), section 4, point 4). A yes that any agent passes on counts as the user's approval only once the receiving agent has checked the quoted words with the citation\_check tool. For words typed into a doc's text, such as after "Answer:", but not for a comment, it must also find the report of them in nn-leader's chat record, because a doc's text doesn't show who typed it. If a check fails, the agent has no approval. It first asks the agent that passed on the yes for a better quote, and asks nn-leader only if there is none, as the call-agent skill and citation\_check --help say.

Limit: nn-leader is told automatically when the user edits user\_tasks\_\_list (Drive only), but not when the user replies in a linked doc. It reads the linked docs each time it is told of an edit to that page, at the end of each round of its work, when a hook says that its context is past its limit, and before a compaction. When the `user` comments, or accepts or rejects a suggestion, in any other `NN` doc, linked or not, doc\_change\_watcher tells the doc's owner and the agents that asked there, usually within minutes. What the `user` types into such a doc's text, pages\_folder\_update tells only the doc's owner.

## Child Pages

Open only the page that your job needs.

- user\_tasks\_\_list (Drive only): everything that needs the `user`, most important first
- [user\_tasks\_list\_updating\_\_runbook](./docs/user_tasks_list_updating__runbook.md): how agents add items to it, and how nn-leader keeps it and handles the answers
- doc\_editor\_behavior\_\_HLD (Drive only): what each tap, key, menu and card of the shared document editor does, on a Mac, an iPad and an iPhone
