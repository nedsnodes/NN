---
name: ask-docs
description: Ask NN's docs a question in plain words, such as "May I trash a doc I made?", and get an answer that cites them. Use before you search the docs yourself, whenever you need a rule, a definition, who owns something, or where something is written or belongs, and before you ask the user or another agent something that the docs may settle.
---

# Ask NN's Docs a Question

Run `ask_docs "QUESTION"`, on ned-box or on the Mac. documentation-expert, a saved Claude session that has read NN's docs in Git, answers in about 10 seconds. ask_docs is the short command for documentation_expert_ask.

- Ask one question per call, as a full sentence. The expert knows nothing of your task, so name the doc, tool or agent you mean.
- If the question has a $, a backtick or a double quote, the shell would change it. Write the question to a file and run `ask_docs - < FILE`.
- The expert has read AGENTS.md, README.md, the merge skill (.agents/skills/merge/SKILL.md) and every doc that is exported to Git. It hasn't read code, the other skills, prompts, or docs that are only in Google Drive, such as task lists and handoff docs: read those yourself.

The command prints one JSON object. Before you rely on its answer, open the cited doc (its Google Doc, if it has one, may be newer) if a mistake would be costly, if the citation has "verified": false (its quote or section wasn't found in that doc), or if stale_files lists that doc (it has changed since the expert read it). If there are no citations, look for the text yourself, and don't rely on the answer if you can't find it. Then act on output_state:

- **answered** (exit 0). Use the answer.
- **docs_conflict** (exit 1). The docs contradict each other. Follow the answer, which names the version it trusts, and tell whoever gets your work that the docs conflict.
- **not_in_docs** (exit 1). The docs don't settle it. The answer says what the expert did find. Use your own judgment, or look in the code or in Google Drive.
- **error** (exit 2). There is no answer. Search the docs yourself with `grep -ril --include='*.md' -e WORD ~/NN/*.md ~/NN/src/nn ~/NN/.agents/skills/merge`, and go on. Do the same if the command isn't found, or if your sandbox blocks it, as Codex's does on ned-box ("Read-only file system").

If passed_on is true, as it is after nearly every exit 1, the question was sent to prose_info_manager, who settles it and gets the docs corrected. Don't wait for that: go on with your work. The last entry in the output's reasons list says whether you will get a message with the answer, or what to do if the question wasn't passed on. Message prose_info_manager yourself only if you can't go on without the answer.
