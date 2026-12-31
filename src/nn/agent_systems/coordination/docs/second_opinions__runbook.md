Owner: coordination_manager

Parent: [coordination\_\_AA](../coordination__AA.md)

Read to use: models\_\_AA (Drive only) (which model to ask)

Read to change: [peer\_agents\_\_HLD](../peer_agents/docs/peer_agents__HLD.md) · [mini\_agents\_\_HLD](../../mini_agents/docs/mini_agents__HLD.md)

# NN Second Opinions

How a named agent asks another model for advice on a plan, a design, a doc or finished work. A second opinion is read-only: the advisor reads and answers, and the asking agent decides and does the work. Done when: you have acted on the answers, told the user what section 4 says, and deleted the folder D.

## 1. When to Ask

- Before a large or hard-to-undo change: a doc restructure, a new subsystem, a migration plan.
- When the user asks for a specific model's view, such as "run it by neon" (Google's Gemini Neon).
- Just before you report a large job as done. In our trial of Claude Code's advisor tool, advice from a stronger model at that point improved the work in 31 of 42 cases and found a real error in 9. Before the start it improved 7 of 37, but many of these 37 couldn't be judged (checked 2026-12-28).
- Ask another company's model when you want a view that isn't anchored on your own. Models from different companies often see different problems; models\_\_AA (Drive only), section 1, says what we have measured.

## 2. Prepare the Folder

1. Make an empty folder inside your session's own temporary folder: D=$(mktemp -d -p SCRATCHPAD), where SCRATCHPAD is the path of that folder ([directory\_structure\_\_AA](../../../pinfo/directory_structure/directory_structure__AA.md), "Temporary files", says where it is). Delete D when you have acted on the answers and have no more follow-ups to ask. Note its path, because a later shell may not keep the variable.
2. Put everything the advisor needs into it as files: your plan, if there is one, as plan.md, and each Google Doc it should read as JSON from nn-gdocs --account ACCOUNT read DOC\_ID \> "$D/NAME.json", where ACCOUNT is your Google Docs account: claude, agy or codex.
3. Write brief.md. If you will use the Claude command that gives JSON (section 3), first read the call-agent skill: it says how the brief must ask for its answer. The brief states the goal, what is already decided, the questions you want answered, and a word limit. It also says "read and advise only".

Write for an advisor who knows only what is in this folder, so leave nothing out.

## 3. The Commands

- To choose a model, and for the command to run it and to follow up, see models\_\_AA (Drive only). The folder it calls D is the one you made in section 2. One advisor is enough for most questions; for a design, a hard question or an important doc, ask the models of the two companies other than your own, as section 1 there says.
- Claude, when a program or a script needs the answer as JSON: uv run python -m nn.agent\_systems.mini\_agents.mini\_agent\_start SETUP --cwd "$D" --brief-file "$D/brief.md" --answer-file "$OUT/answer.json", run from your worktree, starts a read-only, isolated claude. OUT is a folder outside D. Without --cwd it can't read D. The files that SETUP lists are read from your worktree, unless you add --base-dir "$D". SETUP is a JSON settings file. The call-agent skill says what goes in SETUP, whose tools must include Read.
- For a review of a pull request, follow the merge skill instead.

Run these commands in the background, and work on something else until each one finishes. If one fails or gives no usable answer, do as models\_\_AA (Drive only), section 3, says: run it once more, then try another model of the same company once. If you still have no answer from it, stop trying that company, and report which company's view is missing.

## 4. Using the Answers

- Read each answer in full. Where the advisors agree on something worth doing, do it. Where they disagree, or only one raised it, decide on each finding yourself, and say why.
- Weigh how likely each problem is, and how much harm it would do, against what the fix costs. Codex in particular raises unlikely or nearly impossible edge cases that would bloat the code; decline those in one line. If the advice adds a limit, an approval or a guard, look for the `user`'s words or the real case behind it before you adopt it: reviewers add such things unasked.
- What the user or `Pinfo` says beats any advisor. If an advisor convinces you that `Pinfo` is wrong, suggest a better text there.
- Tell the user, in a few lines, what each advisor changed in your work, and which advice you declined and why. If they had named a model and another one answered, say so.
