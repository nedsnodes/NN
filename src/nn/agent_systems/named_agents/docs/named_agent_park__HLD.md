Owner: agent_systems_manager

Parent: [named\_agent\_lifecycle\_\_HLD](./named_agent_lifecycle__HLD.md)

To use or change named\_agent\_park, read: [agent\_systems\_\_AA](../../agent_systems__AA.md)

To change how named\_agent\_park itself works (its rules, code or tests), also read: [named\_agent\_lifecycle\_\_HLD](./named_agent_lifecycle__HLD.md) · agent\_systems\_\_contract (Drive only) · [session\_handoff\_\_HLD](./session_handoff__HLD.md) · coders\_and\_test\_managers\_\_HLD (Drive only)

---

# How a named agent's session ends: parking and handing off

For whoever changes named\_agent\_park, its helper, the limits of the context, or the hooks that end a turn. All of it is built. One part is a trial, and is marked so. Where agent\_systems\_\_contract (Drive only) (sections 3, 11, 21 and 23 to 25) says more exactly what happens in a case, it holds.

## Its job

An agent runs named\_agent\_park NAME ACCOUNT --note - and ends its turn. With --hand-off, a fresh session follows at once. Without it, the agent parks: its session ends after a quiet wait, and the next message starts a fresh one, or for some coders the old one. The command checks, starts a helper in a tmux session of its own, and returns. The helper does the rest.

The command doesn't judge the note. And nothing forces an agent to end at its limit: a hook only reminds it, because an end in the middle of a task would lose more than a longer session costs.

## When an agent hands off

This table is the one place that explains the limits. Other pages link here and give no number, except the contract, which promises them. The percentages are of a window of 1,000,000 tokens.

| **Kind of agent** | **Limit** | **What it does then** | **Why** |
| --- | --- | --- | --- |
| Manager, test\_manager and every agent not named below | 45% | Finishes the task in hand, then hands off, or parks if no work is left | See below |
| Coder, test\_coder | 45% | Once past the limit: finishes its job, and starts the next one in a fresh session. If no job waits, it parks | A coder needs little from one job for the next, so the end of a job is a good moment |
| Expert (NAME\_expert, which knows a body of docs or code). None runs today | 50% | Finishes the task in hand, then hands off. The new session reads the whole body again | Each restart costs that reading |
| nn-leader | 45% | Finishes the task in hand, then hands off, also when it has no work left, because it never parks. In the Claude desktop app it writes its note and opens its next session itself. If the app refuses, it goes on working, and tries again at a later message that the `user` typed | As for a manager, though none of its own sessions was in the tests. The `user` also wants no saving that may lose details |

Why 45%: efficiency\_manager chooses the limits, for quality first and cost second.

- Each hand-off loses details. Right after one, a session lost about twice as many as a session that went on: 0.31 against 0.13 in each stretch of 60 requests. Sessions that went on to 384,000 to 472,000 tokens showed no harm (managers, coders and test agents, 2026-12-29).
- A long session works as well as a short one, as far as the tests went. Copies of our sessions found as many known faults at 739,000 tokens as at 59,000. They used all of 36 facts from earlier work at every size up to 631,000, a fresh session with its note, dialog and last messages 58% of them, and one right after a compaction 46% (2026-12-30).
- By cost alone, managers would end at about 400,000 to 475,000 tokens, coders at 450,000 or later, test agents at 250,000 to 400,000 and nn-leader at 200,000 to 250,000. But the curves are flat, so the longer session wins, because it forgets less (estimate, 2026-12-30).
- The limit isn't higher, because agents go on past it to finish their task: by about 60,000 tokens at the median, and by 170,000 to 200,000 for one in twenty. So nearly all of them end before the compaction at about 650,000, which we set ourselves ([named\_agent\_compaction\_\_HLD](./named_agent_compaction__HLD.md)). A higher limit moves more of them past it.

The reports are in \~/.local/state/nn-agents/efficiency\_manager on ned-box: sweet-spot-2026-12-29, memory-test-2026-12-30 and handoff-quality-2026-12-29.

named\_agent\_context\_handoff\_hook reminds the agent once, and again if its context passes the limit once more after a compaction, because nn-leader passed over its only reminder on 2026-12-31 and was then compacted five times without another. All kinds but experts share one constant in its code, which named\_agent\_park also uses for the question whether a coder's session is kept. So to give one kind another number, split that constant first, and change this table and the contract too. The `user` or nn-leader may ask for a hand-off at any time, and the agent needs nobody's permission for one of its own.

## What the command checks

Nothing may be uncommitted or unpushed, and the files for the next start must be there. If a check fails, the session goes on, and the output says what to fix. With --note -, the note comes with the command. Without it, the agent has to write the note in a further step, which costs a read of its whole context.

## What the helper does

1. It waits until the agent's turn has ended, for up to 30 minutes. After that it leaves the session running and alerts a manager.
2. For a park, it waits until the session has been quiet for 10 minutes (park\_quiet\_wait\_s in nn-agents.json, the same for all kinds of agents), or for an hour if the `user` has just been writing to it. In the trial long\_park\_wait, below, it is longer for some managers. The next message often comes within minutes, and would otherwise cost a new start.
3. If the agent had another turn in that time, it checks again that all work is saved. If it isn't, the park is cancelled, and the agent is told.
4. It deletes the session record, or marks it as parked if a coder's session is to be opened again (see below), and ends the session. The worktree stays.
5. For a hand-off, it starts the next session, from tmux's clean environment.
- **The helper is the lock:** at a hand-off, its tmux session is called NAME-park from the start, and while that runs, a second park or hand-off is refused. At a park, it gets that name only when it closes the session. Until then it is called NAME-quiet-park, or NAME-automatic-park in a coder's session that was opened again, and a new park or hand-off takes its place.
- **Messages during the quiet wait** go to the open session, and the wait begins anew after that turn. If the turn changes what the next session must know, the agent corrects the note's file, which the command's output names.
- **Messages while a session closes or restarts** wait for the new session for up to 3 minutes. After that they are refused, and the sender sends them again. So the agent tells no other agent that it hands off.
- **A park waits for background commands and subagents** that the agent starts in such a later turn, but it can't see timers. If a background command was still running when the turn of the park ended, it waits for no command, old or new, only for subagents. If the agent still needs such a timer or command, it has to cancel the park, by ending the helper's tmux session, as the command's output says.
- **A hand-off doesn't wait for background commands,** because the next session takes the work over from the note. But a background subagent keeps the session busy, and after 30 minutes the helper gives up.
- **If the next session doesn't start,** a manager gets an alert, and for nn-leader the Mac also shows a notification.

## Coders and test\_coders

A coder that parks below the limit, or in the middle of a job, gets its old session back at the next message. It is in the middle of a job if it has an open pull request of its own, or if GitHub can't be asked. Such a session parks again by itself: its start also starts the waiting helper, without the command and without a note, because the same session comes back. In three test\_coders, parking again and again had taken 13% of what their turns cost. This waiting park also waits for background commands and subagents, so the agent cancels it only for a timer. In a session that was opened again, the agent parks by command, with a note, only if the waiting park was cancelled, after a crash, or if the next start would be a fresh session, because the context is past the limit and no pull request is open.

## The chime at nn-leader's hand-off

At a hand-off of nn-leader from tmux, the Mac plays one chime just before the old chat closes, because the `user` may be writing in it.

- The helper plays it, because only it knows the moment. It then waits 20 seconds more, so that a message that the `user` is just finishing still gets its answer.
- There is no second sound for the new session: the `user` couldn't tell the two apart, and the new session reports in its chat anyway.
- A low volume is raised, but only on the Mac's own speakers, not in headphones. A muted Mac plays no chime.
- On the phone, the chime doesn't help. So an agent to which the `user` has been writing says in its last message that the chat closes, also as a push notification. This holds for every agent's hand-off.
- Text that stands unsent in the input box is lost. The `user` writes in the Claude app, whose box the helper can't see.

## Hooks that end the turn

A closing line such as "I'm waiting for the reviews" costs a request that reads the whole context. On 2026-12-31, agents sent 745 of these by 14:45 PST. Three hooks save them:

- **named\_agent\_park\_turn\_end\_hook** ends the turn once a park with a saved note has begun. The turn goes on at a hand-off, if the command's output has a warning, if the `user` wrote lately, if another command in the same shell call reports a failure, or if another tool call stands beside the park. The agent must see a failure at once, because its next turn may never come. So agents make the park the only tool call of their message.
- **named\_agent\_turn\_end\_hook** ends the turn of an agent that only waits, when it makes the Bash call echo named\_agent\_turn\_end beside its last calls. The turn goes on if the `user` wrote lately, if a park stands beside the marker, or if one of the calls failed, because a refused message would otherwise hold up its receiver. The marker is an echo, because a program of ours would take time to start and do nothing. No Stop hook runs after such a turn, so cold\_read\_linked\_docs\_hook doesn't check its docs.
- **named\_agent\_turn\_end\_reminder\_hook** tells an agent of the marker beside its next prompt, at most three times in a session, if its last turn ended with a short closing message that the marker would have saved. It works for all agents that nn-agents.json names under agents, which means all named agents on ned-box.

Ways not taken:

- A PostToolUse hook for the marker: in 9 of 26 tries it couldn't see the other calls, because Claude Code wrote them to the transcript later. PostToolBatch runs when all calls of a message have ended.
- A paragraph on the marker in the agents' instructions: 9 of 10 waiting turns still ended with a closing request. After a first reminder, it was 7 of 20 (2027-01-01).

## Trial: long\_park\_wait

Half of the managers' and test\_managers' sessions with less than 200,000 tokens stay open until 55 minutes after their last request. From December 28 to 30, more than half of these agents' new sessions began within 55 minutes after the old one ended, when the prompt cache, which lives for an hour, would still have held. Above 200,000 tokens, going on would cost more than a fresh session.

- The price is the computer's memory: about 5 more open sessions on average, and 17 at most, if all managers did it. And an open session gets no newer worktree or instructions.
- If the `user` signs the machine in to another Claude account, the session closes early. It would otherwise stop at the account question at its next message.
- Way not taken: to close the session and open it again. That saves as much, but needs a prompt of its own, and changed instructions would lose the cache.

efficiency\_manager compares the halves by dollars for each finished job, after about 150 cases in each. The share is long\_park\_wait under trial\_percentages in nn-agents.json.

## The check of Pinfo pages

When the turn of a park or hand-off has ended, the helper can start a program of pinfo\_manager's. The program is nn.pinfo.session\_end\_page\_corrections (session\_end\_page\_corrections\_\_HLD (Drive only)). It asks a copy of the session which sentences on `NN`'s pages are wrong, and what it found out that no page says, because that knowledge is otherwise lost.

- It starts at once and not after the quiet wait, because the copy is cheap only while the session's prompt cache is warm. What the agent learns in a later turn is missed.
- Coders, test\_coders and resumed sessions are left out, because their copies can't use the cache.
- It runs apart from the helper, so that it can't delay or fail a park.
- It is on while session\_end\_page\_corrections\_on in nn-agents.json is true. It runs on without an end date, as long as it stays under the $200 a day above which a recurring job needs the `user`'s yes. Only sessions with at least session\_end\_page\_corrections\_min\_context\_tokens get it.

## What no program does

[agent\_systems\_\_AA](../../agent_systems__AA.md) tells the agents what to do about these gaps:

- Reviews and CI wake nobody, except a late review by agy that asks for changes. So an agent that waits for one stays open, with a background command whose end continues its session.
- An answer of the `user`'s wakes an agent only if it stands on a page that the agent owns, or on which it asked or suggested something. Otherwise nn-leader has to pass it on.
- Background commands report only to the session that started them. After a hand-off, the next session has to look at their output files itself, so the note names them.
