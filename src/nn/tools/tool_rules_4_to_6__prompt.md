# tool_and_meta_tool_writing__AA, sections 4 to 6

## 4. Messages to Agents

An error, a refusal or a warning is usually the agent's only account of what happened (a `tool_message_to_agent` in [tools\_\_glossary](./docs/tools__glossary.md)). Write it so that a mini-agent who never saw the code does the right thing next:

1. What happened: name the command, file, branch, PR or value involved.
2. Why it matters: the rule, or the cause of the error, so the agent can handle a case the message did not foresee.
3. What to do now: the exact command, with every value the tool knows filled in; write a placeholder in capitals (BRANCH-NAME) for a value only the agent knows. Before the tool's PR merges, follow each instruction yourself in the situation that triggers it, on a throwaway target if it changes anything.
4. When there is more than one instruction, put each on its own line, with the condition for it.
5. When the agent could make the same mistake again, one line on what to do from now on.

Who acts: the agent, with a limit ("run it again once; if it fails the same way, ..."), and before retrying a write, how to check whether the first try already happened; another named agent, by name and channel; nobody, saying so; or the user, only for a decision only they can make or a fact they must know, with the agent's recommendation.

Every claim must hold in every situation the message fires in. After a partial failure, say what may already have happened and how to resume. Pass on the underlying cause when a called program fails. Never put a secret in a message, not even inside a command to run or a cause that you pass on: name the secret and the file that holds it ("the token in PATH"), and cut it out of the cause. Leave out history (who decided what, and when), apology, and words a fresh reader would have to guess.

## 5. Tools That Write

A tool that changes anything outside itself (a doc, a repo, a file another program owns) follows these points:

- Offers --dry-run if its callers look at the changes before the tool makes them, as with bulk edits of docs. A dry run writes nothing except to logs (section 2), and its lines in the tool's own log say that it was a dry run; its JSON adds "dry\_run": true, lists the planned actions, and sets "changed" to whether a real run would change anything. Its exit code is the one that the real run would give, as far as it can tell without writing. A daemon, which runs until it is stopped, needs no --dry-run.
- Doesn't write over a change it did not see: pin the version it read (a doc's revision ID, a PR's head SHA) and make the write fail if the target moved (exit 1, a state such as conflict, and nothing written to that target). When a run finishes with several targets, some written and others refused because they had moved, the state is partly\_applied, the exit code is 1, and the JSON gives each target's result. A tool that only appends, such as nn-gdocs edit-append, tries again by itself when the target has moved, and gives up with conflict only after a few tries.
- Writes nothing when there is nothing to change, reports "changed": false, and exits 0 with the output\_state a successful run would give. Timers run many tools again and again.
- Deletes its temporary files as soon as it no longer needs them, even after a failure ([directory\_structure\_\_AA](../pinfo/directory_structure/directory_structure__AA.md), section "Temporary files", says where they go).
- Promises a right result only for cases that come up. Before you promise another case, in a contract or in code, count it in the logs or the files. If it is rare, refuse it with a message that names a plain way to do it; if only looks are at stake, the result may come out plain. Whatever the case, nothing that others wrote is lost unless the caller asked to remove or replace it, and the result says what was done. The pull request lists the cases that it doesn't handle. Why: in six pull requests of nn-gdocs, about 250 of 361 serious review findings were rare combinations of cases, and cutting the scope ended the rounds.
- Any other guard goes in only if it passes the guard\_worth\_adding\_rule (section 6): the failure has happened, to this tool or to one that works the same way, or you can show the case that triggers it, and its harm outweighs the added complexity. Examples: a cap on how much one run changes, a check for a damaged state file, replacing files atomically, a key that stops a second post, a dry run as the default. A reviewer who asks for one names that case.

## 6. Guards and Secrets

Add a check, retry or fallback only when it passes the guard\_worth\_adding\_rule: (1) the failure, or a similar one, has happened (search past commands and sessions to check), or you can show the case that triggers it ([NN\_\_AA](../../../NN__AA.md), section 2, says what counts), and (2) its harm, priced as `NN_cost` (over 1000 days), outweighs the complexity the guard adds. In the PR that adds the guard, not in a doc or a code comment, name that case. Decline the rest as `#guard_not_worth_adding`. Never hide a missing or corrupt input behind a silent default.

Call log\_unusual\_event (section 10) where the code goes on without telling its caller, in two cases: it catches an error that isn't an ordinary case and drops it, or it is in a branch that you believe never runs. Otherwise nobody learns that it happened. A branch that raises an error or returns a failure needs no call, and neither does an ordinary case, such as a file that isn't there yet. Add no check only to log it. The function's docstring says what to pass. Never pass a secret: a short value is logged as it is.

Never put a secret on a command line, in an argument list another process can see, in a shell or tmux environment shared with other programs, or in output or logs. Read a token from its file in the process that uses it. To hand it to a child process, put it in that child's own environment (for example GH\_TOKEN in the env argument of subprocess.run or os.execvpe), never in argv or a shared shell or tmux environment. Keep personal email addresses, local paths with the user's account name and private document IDs out of the repo.
