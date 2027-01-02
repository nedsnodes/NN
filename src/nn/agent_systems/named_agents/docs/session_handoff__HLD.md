Owner: agent_systems_manager

Parent: [named\_agent\_lifecycle\_\_HLD](./named_agent_lifecycle__HLD.md)

To use or change session\_handoff, read: [agent\_systems\_\_AA](../../agent_systems__AA.md)

To change how session\_handoff itself works (its rules, code or tests), also read: [named\_agent\_lifecycle\_\_HLD](./named_agent_lifecycle__HLD.md) · agent\_systems\_\_contract (Drive only) · [agent\_tasks\_\_HLD](../../agent_tasks/docs/agent_tasks__HLD.md)

---

# What one session of a named agent leaves to the next

For whoever changes the `session_handoff_note`, previous\_dialog.md or last\_agent\_messages.md, or asks where an agent's knowledge belongs. All of it is built, except what the end of the page lists. Where agent\_systems\_\_contract (Drive only), sections 1 and 2, says more exactly what happens in a case, it holds.

## Its job

All these files are in \~/.local/state/nn-agents/NAME/ ([named\_agent\_lifecycle\_\_HLD](./named_agent_lifecycle__HLD.md), section 4).

A new session, given a few files, should know all the useful things that the ended one knew. It needn't be perfect: a detail may go if a log can give it back. And it must not be much, because what the new session reads fills its context and distracts it.

| **What the next session needs** | **Where it is** |
| --- | --- |
| What the agent was in the middle of, what to do first, who waits for whom, and what it deliberately isn't doing yet | The note |
| What the `user` wants now | The dialog has the `user`'s own words. The note names what is still open |
| A job that waits for someone, a merge or a date | A row in agent\_tasks\_\_list (Drive only), added when the wait starts |
| A decision or a lesson | The page where it belongs |
| An open question for the `user` | user\_tasks\_\_list (Drive only), and a row in agent\_tasks\_\_list (Drive only) if a job waits for the answer |
| Branches and pull requests | Git and GitHub. The first prompt has the state of the agent's own worktree and its open pull requests. Work in another worktree, or on a branch without a pull request, needs a line in the note or a task row |
| Background watchers and scheduled reminders | The note, with what starts each again |
| What was open with other agents | The note, and the last messages |
| Anything else | The old transcript, which the first prompt names |

Whatever lasts moves to its page, to main or to GitHub as soon as it is settled, not at the end of the session.

## The note

At most about ten lines, which named\_agent\_park saves as a file, and which the next new session gets word for word, after a park as after a hand-off. So an agent has no doc on its own state to keep up to date.

- It is a file, not a chat message, where it would be in the `user`'s way, and not a Google Doc, which Drive could refuse.
- What makes an agent write it: its standing text has the park command with --note, and the command asks for a note that is missing. Nothing checks what the note says, or whether the open jobs have rows in agent\_tasks\_\_list (Drive only). If there is none, the next session gets the old one's last text instead. codex and agy keep none.
- A fact that stays true never goes in it, because it would be copied from note to note.

## The dialog

Agents write the note from memory, and can leave out or change what the `user` said. So named\_agent\_start writes the last session's talk with the `user` to previous\_dialog.md, and the first prompt says to read it. Where the two differ, the dialog wins, except on what the `user` said in the question tool or when refusing a tool call, which isn't in it. The new session isn't asked to compare them, which would fill its context with the mechanics of the hand-off. A program writes the file, so the ending agent doesn't choose what its successor sees.

- **What it holds:** what the `user` typed, the agent's answer, and the agent's last report before the `user`'s text, because a "yes" means nothing without the question. If that report asks nothing, the newest earlier one that asks something is there too: reports set off by other agents often come between a question and its answer. Queued messages that the old session never read, also from other agents, stand last, because they are open work.
- **What it leaves out:** the messages between agents that the old session read, and what the agent wrote while it worked. In one session of nn-leader's, these were about three quarters of 558,000 characters (2026-12-27).
- **When it holds more:** if the session left no note, or was opened again after its note was last written, the messages between agents and all of the agent's texts are in it. If there is such an outdated note, the first prompt says so. An agent that only works on during the quiet wait has to correct its note itself: nothing marks it as outdated.
- **When there is none:** only if all three hold: the `user` typed nothing, there is a note that isn't outdated, and no message was left unread.
- **Its size:** the newest 200,000 characters (why this number, nobody has recorded), and it says how many it left out. Only the newest message and the unread ones may make it longer, because they always stay whole.
- Only the last session's dialog is given. So what the `user` said in an earlier one, and what is still open, has to stand in the note, a task row or a page. If it can't be written, the first prompt names the transcript to search, and the start goes on.

Tool calls, summaries of the thinking, the `user`'s answers to the question tool, and the `user`'s reasons for refusing a tool call are only in the transcript. So what the `user` decided there has to stand in the note, a task row or a page.

## The last messages with other agents

If the last session left a note that isn't outdated, last\_agent\_messages.md has the beginnings of the newest 40 messages, also from earlier sessions of the last 24 hours: 800 characters each for the newest 20, and 300 for the others. It is there because notes leave some of this out: of 17 details that were missing from notes and then lost, 7 were a promise, an answer or a date between agents. The file would have shown 6 of the 7, one of them only in part (efficiency\_manager, 2026-12-29). The sizes were chosen to fit these few cases.

- Only the beginnings, because whole texts would distract. The file says where the whole texts are.
- It is a file of its own, because it can have over 20,000 characters, and the first prompt must stay under 48,000 bytes.

## Before the new session acts

It checks what is true now, without changing anything, before it goes on with something that was in flight: another agent may have merged or changed it meanwhile. Code can't do that for it, so the first prompt tells it to.

## No private memory, and no private task list

Claude Code's auto-memory, Codex's memories, Antigravity's Knowledge Items with its rules under \~/.gemini/, and whatever else an `agent_binary` saves by itself between sessions aren't used in `NN`, not even for a pointer to a page. Nearly all such memories would be useful to every agent, but nobody checks them, they soon go out of date, and the `user` can't see or change them. A lasting rule goes on its page, and one on how the `user` likes to work in AGENTS.md. [agent\_instructions\_\_AA](../../agent_instructions/agent_instructions__AA.md), section 3, and [agent\_context\_loading\_\_best\_practices](../../agent_instructions/docs/agent_context_loading__best_practices.md) say what to do where prose isn't enough: a rule that must come up every time needs a hook, and one that must also reach Codex or Antigravity needs AGENTS.md or a check in the `NN` tool that they use.

- Claude Code: off in the repo, by "autoMemoryEnabled": false in .claude/settings.json. The `user`'s other projects still use it, which is the `user`'s choice.
- Codex: off for everything that the `user` does in Codex (codex features list shows memories, false).
- Antigravity: no documented setting turns it off, so only our rule forbids it.

An `agent_binary`'s own task list is scratch work for one session. It isn't made for hand-offs, nobody checks it, and a new session never starts from another session's list. So before an agent parks or hands off, each open job except the one in hand goes into agent\_tasks\_\_list (Drive only), with a link in place of each bare citation such as "PR 12". A GitHub issue is opened only when the work needs one, as for code that a pull request will fix, or for something outside `NN`.

## What was tested, and how to test a change

- In the first test, a fresh session that read 4,509 bytes about the work in flight answered questions on it as well as the original with 530,000 tokens. That covered only recall, in one turn, with the handoff docs of that time.
- Not tested: a new session that goes on with half-done work of several steps.
- To test a change: in ab\_benchmark\_run, a new session with the note, the dialog and the last messages answers questions about the work in flight. Score its answers against those of the original agent yourself, because the program only looks for an expected text. The report compares what the contexts cost.

## Not built yet, and open

- A `meta_tool` that reads the `agent_binary`'s task list when a session ends, and offers its open items as rows for agent\_tasks\_\_list (Drive only). `#aspirational`
- Open: is a second, clean restart worth it once the new session has read the dialog? Its note would then hold what matters, and the next session would start smaller.
