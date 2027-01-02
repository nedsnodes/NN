Owner: tools_manager

Parent: [agent\_instructions\_\_AA](../agent_instructions__AA.md)

To use or change agent\_instructions, read: [NN\_\_AA](../../../../../NN__AA.md) · [pinfo\_\_runbook](../../../pinfo/docs/pinfo__runbook.md) · [agent\_context\_loading\_\_best\_practices](./agent_context_loading__best_practices.md)

To change how agent\_instructions itself works (its rules, code or tests), also read: [agent\_instructions\_\_HLD](./agent_instructions__HLD.md) · [changed\_files\_check\_\_HLD](../../../tools/changed_files_check/docs/changed_files_check__HLD.md)

- Why `undo_and_fix` comes first is in [NN\_\_AA](../../../../../NN__AA.md), section 7.

---

For whoever designs or changes a check that gets agents to follow a rule, with `undo_and_fix` or `block_and_retry`.

- Whether the rule needs code at all, or a message, a command's --help or a page will do, is in [pinfo\_\_runbook](../../../pinfo/docs/pinfo__runbook.md), "Get Agents to Follow a Rule".
- Whether a check is worth its cost is decided by the guard\_worth\_adding\_rule, in [tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md), section 6. If no such mistake has happened and you can't show the case that would cause one ([NN\_\_AA](../../../../../NN__AA.md), section 2), build nothing.
- If code can't see the mistake but can see that the agent hasn't opened the page that it needs, stop the agent before its first change until it has read the page (`block_until_agent_complies`): that is cheaper than a redo. If the agent had read the page and broke the rule anyway, show it the exact words that break the rule and what to write instead, not the page again: for 23 of 27 broken rules, a session working on that change had already loaded the rule (checked 2026-12-28).

## 1. Which one to build

| **The mistake** | **Build** |
| --- | --- |
| It can be undone, as almost everything inside NN can | `undo_and_fix`. Add `block_and_retry` only where a block is easy to build: it saves the agent the detour, and `undo_and_fix` catches what the block misses |
| It leaves NN and can't be taken back, such as a message, a payment or a secret on GitHub | `block_and_retry`, at the point where it would leave NN |
| It can't be undone for another reason, such as deleting something for good | `block_and_retry`, if it has happened or you can show the case, such as a command in which an agent picks what to delete by a pattern or a list |
| It changes a live Google Doc | `undo_and_fix`. The old text can be restored, but readers see the wrong text until then, so detect it within minutes |

## 2. How to build undo\_and\_fix

Detect. Look at the result, not at the command that made it: at which files are new or changed, for example, by asking Git, comparing with a list from the last look, or watching the folder. Look soon after the action, while the agent still knows what it did; a hook after each tool call is the best moment. For an agent whose program has no such hook, check at the commit and before the merge, where its files must pass too. An edit of a live Google Doc passes neither: doc\_change\_watcher ([doc\_change\_watcher\_\_HLD](../../../tools/gdocs_tools/docs/doc_change_watcher__HLD.md)) sees it within minutes, whoever made it, and runs our checks on the doc. Judge only what this agent has just made: old mistakes, and files that came with a merge, aren't its doing.

**Undo.** Put back or move away what breaks the rule. Never lose anything:

- Never overwrite or delete the only copy of anything. Before you restore an old text, save the agent's version, and say where it is.
- Don't undo what someone else has changed since, or what is still in use, such as a file that a running command writes. Then only tell. So does a check that can't tell who made the change.
- If the undo fails, leave everything as it is, and tell the agent what is wrong and what to do. If the agent can't put it right, it tells the owner of the file or doc.

Fix. If only one result is right, code makes it: it moves the file to its right path. If only the agent can know what is right, put the thing in a holding place, a folder made for that, where it does no harm and nothing is lost, and say what the agent has to decide.

Undo the same mistake in the same place only once in a session, or the check and the agent would fight. If it is back, only tell the agent the rule, and how to give a reason for an exception (next point).

**Exceptions.** Give the agent a command that takes a reason, in one sentence, and brings its version back if the check has undone it. The check saves with the reason which rules may be broken, and in which one place, such as a file or a sentence. From then on those rules leave that place alone. Nobody judges the reason: having to write it makes the agent think about the rule. Keep the reasons where the rule's owner reads them.

**Tell.** Every undo, fix or move to a holding place sends the agent a message: what was done, by which rule, what to do now, and how to reverse it. How to write one: [tool\_and\_meta\_tool\_writing\_\_AA](../../../tools/tool_and_meta_tool_writing__AA.md), section 4.

When the check itself fails or takes too long, let the work go on, also at the commit and the merge, and say so in one line, so that nobody takes silence for a pass. The one exception: log it and say nothing if nothing was lost and a later check is sure to do the same work before it matters, such as the one at the commit.

## 3. Who detects it: code or a mini\_agent

- **Plain code,** whenever the rule can be put as a test with a clear yes or no: a path, a name, a missing tag, a date. If code needs a fact that only the agent knows, such as which subsystem a file belongs to, have the agent state it, for example in a tag, and let code work out the rest. If a few such facts can't decide the rule, the rule is too complicated for plain code: simplify it, or go on to the next two points. If what the agent states doesn't fit something else, such as the file's folder, report it: one of the two is wrong. Once the tests of an `undo_and_fix` by plain code pass, switch it on for all agents at once, let it fail visibly, and fix it the same day.
- **A `mini_agent` on a fast, cheap model,** when seeing the mistake takes judgment, such as whether a comment tells the history of a change. Let code choose what it looks at, so that it runs seldom and on little text: only new text, and only where the rule could apply. Give it the one rule, and have it say whether the text breaks the rule: yes, no or unsure, and if yes, with the words that break it.
- **A reviewer,** when even that isn't reliable enough. Or change the rule so that code can see it.

A `mini_agent` is sometimes wrong, so plan for both ways:

- It finds a mistake where there is none. When it is unsure or gives no answer, undo nothing.
- It misses a mistake. So where a mistake can't be undone, use a block by plain code or one that waits for a person's yes (`only_user_can_unblock`), not a `mini_agent` alone.
- Before you switch it on, run it on a week of real cases and read every finding. If more than 1 in 10 is wrong, narrow the rule or the question. Afterwards, count how often agents keep their version.

## 4. How to build block\_and\_retry

`block_and_retry` looks at a tool call before it runs, in a pre-tool hook or in shared code that every caller goes through. If the call breaks the rule, it doesn't run, and the agent gets the rule and what to do next. The block is one of four kinds ([NN\_glossary](../../../pinfo/glossaries/docs/NN_glossary.md) defines them), and the kind decides what the agent does next:

- `hard_block`: it gives up this action, and looks for an allowed way to its goal, if there is one.
- `reminder_block`: it reads the reminder and tries again. The second try goes through, so this kind doesn't stop a mistake that can't be undone.
- **`block_until_agent_complies`:** it does what the message asks, such as running a check or giving a reason, and tries again.
- `only_user_can_unblock`: it adds the question to user\_tasks\_\_list (Drive only), and does other work until the user answers.

`block_and_retry` that reads commands isn't reliable by itself, even with a good parser of command lines: it misses other ways to do the same thing, and sometimes stops a call that the rule isn't about. A block in shared code that every way must pass, such as the function that writes to Google Docs, misses nothing that goes through it, so prefer that place, above all where a mistake can't be undone. If the check behind a block crashes or runs out of time, let the call through if a mistake there could be undone. Otherwise refuse it, and say that the check failed and who owns it.

## 5. Example: changed\_files\_check

changed\_files\_check is live. Its hook after each tool call runs only for Claude agents. Its commit check and its merge check judge the files of every agent, codex and agy included, and refuse the commit or the merge. Its first rule set, path\_rules, owned by directory\_structure\_manager, enforces where a new file in the repo goes and what it is called.

- Undo and fix: if one path alone is right, it moves the file there: live-trial.py becomes live\_trial.py.

If a file is surely in the wrong place but code can't tell the right one, the check sets it aside in temp/wrong\_place/. If Git tracks the file, or a command that may be using it still runs, it does neither and only tells the agent. keep\_file PATH --reason TEXT --rule RULE keeps a file against one rule: PATH is where the agent made it, and the command brings it back there if the check moved it. Without --rule, the reason counts for every rule about its path that the file breaks, or, if it breaks none, for the reminder about its text, such as its length. Don't build a hook of your own for a rule about new or changed files in the repo: add a rule set to this one. [changed\_files\_check\_\_HLD](../../../tools/changed_files_check/docs/changed_files_check__HLD.md) says how.
