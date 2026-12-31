Owner: tools_manager

Parent: [tools\_\_AA](./tools__AA.md)

Read to use: [tools\_\_list](./tools__list.md) · [agent\_instructions\_\_AA](../agent_systems/agent_instructions/agent_instructions__AA.md)

---

The skills NN needs. A skill is a named, reusable procedure an agent invokes as /\<skill-name\>; a meta-tool based skill puts its mechanical steps in code and leaves only judgment to `CPC` steps (code that runs one focused prompt and checks the answer) or mini-agents. The Status column says which ones exist: a `#live` skill can be used now, and an `#aspirational` one can't, because it has no SKILL.md yet. To change a skill, edit its master, a plain-text file in Drive named like ask\_docs\_skill\_\_instructions (Drive only), and not the SKILL.md in Git, which is exported from it.

| **Skill** | **What it does** | **Status** |
| --- | --- | --- |
| **/advisor-consult** | **Lets agy and codex do what Claude Code's advisor tool does: before committing to an approach and again before declaring done, send the task, plan and evidence to the strongest model in the agent's own family (****models\_\_AA** (Drive only) **says which) and act on its advice. The skill builds the context bundle, because unlike Claude's advisor no transcript is forwarded automatically. Worth measuring like** [**cold\_read\_\_HLD**](../pinfo/prose_review/cold_read/docs/cold_read__HLD.md)**: with and without the consult, scored on review findings and cost** | **`#aspirational`** |
| **/ask-docs** | **Asks documentation-expert, which has read most of** `NN`<strong>'s pages in \~/NN-pages (no contracts, prompts, agents' instructions or task lists), a question in plain words with the command ask\_docs, and says what to do with each kind of answer. Used before searching the docs, and before asking the user or another agent something that the docs may settle. File: .agents/skills/ask-docs/SKILL.md (master</strong> **ask\_docs\_skill\_\_instructions** (Drive only)**)** | **`#live`** |
| **/call-agent** | **Before an agent briefs another agent or a mini-agent, picks whom to message, or chooses another AI model: picks the channel (SendMessage, mini\_agent\_start, another model from the shell, the cold-read skill, or the merge skill for code reviews), and gives the rules for writing the brief, choosing the recipient and waiting for an answer. File: .agents/skills/call-agent/SKILL.md (master** **call\_agent\_skill\_\_instructions** (Drive only)**; see** [**coordination\_\_AA**](../agent_systems/coordination/coordination__AA.md)**)** | **`#live`** |
| /cold-read | Cold-reads a doc with fresh reader mini-agents (run\_cold\_read), then triages their findings and applies them as one `doc_change_list` with nn-gdocs doc\_change\_list\_apply. File: .agents/skills/cold-read/SKILL.md (master cold\_read\_skill\_\_instructions (Drive only); see [prose\_review\_\_AA](../pinfo/prose_review/prose_review__AA.md)) | `#live` |
| /explain | Re-explains a message the reader couldn't follow | `#aspirational` |
| /find-info | Meta-tool based skill that finds a file or information in a backup, file, log, transcript or document | `#aspirational` |
| /find-missing-file | Meta-tool based skill an agent runs before it reports that it cannot find a file; searches Git, backups, and so on | `#aspirational` |
| /ghi-write | Runs before any write or edit to a GitHub issue, so the issue follows NN's `GHI` procedures | `#aspirational` |
| /git-and-github | The steps from starting a task's branch to opening its pull request, with task\_to\_pull\_request, and what to do when Git or a hook refuses something. Used before the first edit of a file in the NN repo. File: .agents/skills/git-and-github/SKILL.md (master git\_and\_github\_skill\_\_instructions (Drive only)) | `#live` |
| /handoff | Writes the session-handoff that a successor agent-session reads when it starts | `#aspirational` |
| /hld-from-code | Writes a high-level design (HLD) from existing code; the method will be written the first time we run it | `#aspirational` |
| /hld-write | Meta-tool based skill that writes or updates a high-level design (HLD) | `#aspirational` |
| /merge | Merges an `NN` pull request: says when one may merge, how to get it reviewed, and how to merge it through the merge gate. File: .agents/skills/merge/SKILL.md (master merge\_skill\_\_instructions (Drive only)) | `#live` |
| /pr-review-write | Meta-tool based skill that writes or updates a PR review | `#aspirational` |
| /rename-or-move-everywhere | Renames or moves something everywhere at once, in code, Google Docs, agents and ned-box, with the tool rename\_or\_move\_everywhere: settle the names, plan, change the code, then the docs, and check. File: .agents/skills/rename-or-move-everywhere/SKILL.md (master rename\_or\_move\_everywhere\_skill\_\_instructions (Drive only); see [meta\_tools\_\_HLD](./meta_tools/docs/meta_tools__HLD.md)) | `#live` |
| /root-cause | Finds and fixes why a problem could happen, in code or prose, instead of patching the one case; used when a fix would correct only the one case, when the cause is unclear or the problem comes back, when a fix didn't work, and when the `user` asks why something went wrong. File: .agents/skills/root-cause/SKILL.md (master root\_cause\_skill\_\_instructions (Drive only); see [root\_cause](../common/docs/root_cause.md)) | `#live` |
| /sanity-check | Simplifies, cleans up or stress-tests a design | `#aspirational` |

Skill names follow [naming\_\_AA](../pinfo/naming__AA.md): the name of an action starts with its verb, as in /find-info. /advisor-consult, /ghi-write, /hld-write and /pr-review-write don't follow that rule yet; give each a verb-first name when it is built (for example, /write-ghi).
