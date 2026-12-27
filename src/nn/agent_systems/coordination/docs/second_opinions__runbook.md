Parent: [coordination\_\_AA](../coordination__AA.md) · Exports To: src/nn/agent\_systems/coordination/docs/second\_opinions\_\_runbook.md · Owner: coordination\_manager · Status: `#raw` · `#edit` · `#last_edit`: 2026-12-26T16:00Z · `#last_fast_review`: 2026-12-25T22:51Z · `#last_full_review`: 2026-12-25T22:51Z

Related: [peer\_agents\_\_HLD](../peer_agents/docs/peer_agents__HLD.md) · [mini\_agents\_\_HLD](../../mini_agents/docs/mini_agents__HLD.md)

# NN Second Opinions

How a named agent asks another model for advice on a plan, a design or a doc before acting. A second opinion is read-only: the advisor reads and answers, and the asking agent decides and does the work.

## 1. When to Ask

- Before a large or hard-to-undo change: a doc restructure, a new subsystem, a migration plan.
- When the user asks for a specific model's view, such as "run it by neon" (Google's Gemini Neon).
- Ask another company's model when you want a view that isn't anchored on your own. Models from different companies often see different problems; models\_\_AA (Drive only), section 1, says what we have measured.

## 2. Prepare the Folder

1. Make an empty folder inside your session's own temporary folder: D=$(mktemp -d -p SCRATCHPAD), where SCRATCHPAD is the path of that folder ([directory\_structure\_\_AA](../../../pinfo/directory_structure/directory_structure__AA.md), "Temporary files", says where it is). Delete D when you have the answers and no more follow-ups to ask.
2. Put everything the advisor needs into it as files: your plan, if there is one, as plan.md, and each Google Doc it should read as JSON from nn-gdocs --account ACCOUNT read DOC\_ID \> "$D/NAME.json", where ACCOUNT is your Google Docs account: claude, agy or codex.
3. Write brief.md. It states the goal, what is already decided, the questions you want answered, and a word limit. It also says "read and advise only".

Write for an advisor who knows only what is in this folder, so leave nothing out.

## 3. The Commands

- To choose a model, and for the command to run it and to follow up, see models\_\_AA (Drive only). The folder it calls D is the one you made in section 2. One advisor is enough for most questions; for a design, a hard question or an important doc, ask two companies' models, as section 1 there says.
- Claude, when a program or a script needs the answer as JSON: uv run python -m nn.agent\_systems.mini\_agents.mini\_agent\_start SETUP --cwd "$D" --brief-file "$D/brief.md" --answer-file ANSWER.json, run from your worktree, starts a read-only, isolated claude ([mini\_agents\_\_HLD](../../mini_agents/docs/mini_agents__HLD.md)). Without --cwd it can't read the folder. The files that SETUP lists are read from your worktree, unless you add --base-dir "$D". SETUP is a JSON settings file. Before you write the brief, read the call-agent skill: it says what goes in SETUP, whose tools must include Read, and how the brief must ask for its answer.
- For a review of a pull request, follow the merge skill instead.

Run these commands in the background, and work on something else until each one finishes. If one fails or gives no usable answer, do as models\_\_AA (Drive only), section 3, says: run it once more, or ask another model.

## 4. Using the Answers

- Read each answer in full. Where the advisors agree on something worth doing, do it. Where they disagree, or you asked only one, decide on each finding yourself, and say why.
- Weigh how likely each problem is, and how much harm it would do, against what the fix costs. Codex in particular raises unlikely or nearly impossible edge cases that would bloat the code; decline those in one line.
- What the user or the `PIA` says beats any advisor.
- Tell the user, in a few lines, what each advisor changed in your work, and which advice you declined and why.
