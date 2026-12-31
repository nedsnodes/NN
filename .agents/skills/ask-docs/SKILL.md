---
name: ask-docs
description: Ask NN's docs a question in plain words, such as "May I trash a doc I made?", and get an answer that cites them. Use before you search the docs yourself, whenever you need a rule, a definition, who owns something, or where something is written or belongs, and before you ask the user or another agent something that the docs may settle.
---

# Ask NN's Docs a Question

Run `ask_docs "QUESTION"`, on ned-box or on the Mac. documentation-expert, a saved Claude session that has read NN's pages, answers in about 10 seconds. ask_docs is the short command for documentation_expert_ask.

- Ask one question per call, as a full sentence. The expert knows nothing of your task, so name the doc, tool or agent you mean.
- If the question has a $, a backtick or a double quote, the shell would change it. Write the question to a file and run `ask_docs - < FILE`.
- The expert has read NN's pages in ~/NN-pages, also AGENTS.md and the merge skill (merge_skill__instructions.md). It reads what changed before it answers; if that fails, stale_files lists what it missed. It hasn't read contracts, task lists, prompts, agents' instructions, the other skills or code: read those yourself.

The command prints one JSON object. Before you rely on its answer, open the cited doc if a mistake would be costly, if the citation has "verified": false (its quote or section wasn't found in that doc), or if stale_files lists that doc (it has changed since the expert read it). The citation gives the file's name in ~/NN-pages. If the doc says something else than the answer, go by the doc. Then act on output_state:

- **answered** (exit 0). Use the answer. If it has no citations, first look in the docs for what it says, and don't use it if you can't find that.
- **docs_conflict** (exit 1). The docs contradict each other. Follow the answer, which names the version it trusts, and tell whoever gets your work that the docs conflict.
- **not_in_docs** (exit 1). The docs don't settle it. The answer says what the expert did find. Use your own judgment, or look in the code or in the pages that the expert hasn't read.
- **error** (exit 2). There is no answer. Search the docs yourself with `grep -ril --include='*.md' -e WORD ~/NN-pages`, and go on. Do the same if the command isn't found, if it ends without printing JSON, or if your sandbox blocks it, as Codex's does on ned-box ("Read-only file system").

If passed_on is true, as it is after nearly every exit 1, the question was sent to docs_manager, who settles it and gets the docs corrected. Don't wait for that: go on with your work. The last entry in the output's reasons list says whether you will get a message with the answer, or what to do if the question wasn't passed on. Message docs_manager yourself only if you can't go on without the answer.
