Owner: meta_tools_manager

Parent: [tools\_\_AA](../tools__AA.md)

To use or change meta\_tools, read: [tools\_\_list](../tools__list.md) · [technique\_choice\_\_runbook](../docs/technique_choice__runbook.md) · [NN\_glossary](../../pinfo/glossaries/docs/NN_glossary.md)

To change how meta\_tools itself works (its rules, code or tests), also read: [meta\_tools\_\_HLD](./docs/meta_tools__HLD.md) · [meta\_tool\_adoption\_\_HLD](./docs/meta_tool_adoption__HLD.md) · [tool\_and\_meta\_tool\_writing\_\_AA](../tool_and_meta_tool_writing__AA.md) · meta\_tools\_manager\_\_runbook (Drive only)

---

# Meta-tools: find one, run one, or decide whether NN needs one

For agents that use meta-tools, or wonder whether `NN` should get one.

## 1. You are about to make several tool calls for one job

Look in [tools\_\_list](../tools__list.md) for a row that says "Meta-tool" or "Smart meta-tool" and covers the job. The row says how to run it. You can't find them by a file name's ending: the files don't carry the subtypes `__meta_tool` and `__smart_meta_tool` yet.

Examples:

- pull\_request\_merge checks a pull request's CI, approval and tests, then merges it.
- doc\_change\_list\_apply makes Google Docs edits.
- pull\_request\_mini\_agent\_review collects a pull request's changes, has a mini-agent review them, and posts the review. To get your own pull request reviewed, run pull\_request\_needed\_reviews.
- run\_cold\_read does cold reads.
- agent\_eval\_run runs prompt tests.

Call it as you would any tool. You get back one short result, and the steps in between stay out of your context.

## 2. It returns a problem

If a meta-tool of either kind can't finish, its result says so: output\_state names the outcome, and reasons says what failed and why, and what was and wasn't done. Don't make again the changes that were already made. If the result doesn't say what was changed, look before you run it again. What else a tool returns is in its --help or its contract.

For doc\_change\_list\_apply: do with each refused change what its reason says, and never resend one that is applied. A change with the status unverified may have been written, and reasons doesn't name it. So unless output\_state is applied, look at the status of each change. Look at warnings in every result, also when it is applied: a change can be made while something beside it failed, such as the note that a suggestion answers a comment. If a change is unverified, or the call ends without a result, read the doc before you resend anything.

## 3. You wonder whether NN should get a new one

A meta-tool doesn't pay for:

- open exploration
- short chains
- results with so little detail that the calling agent has to read the original files or docs again.

If your idea is none of these, ask meta\_tools\_manager, who works out whether it pays and knows which ideas were already judged. The jobs that agents do, which are the candidates for new meta-tools, are in agent\_jobs\_\_list (Drive only).

Then choose the form. These four differ in what they replace and in whether they need a model:

- Plain tool: has no AI step. It does a job that an agent would do in one call, or that no agent does by hand, such as a cleanup run by a timer.
- `meta_tool`: one command that replaces several tool calls an agent would otherwise make itself. It doesn't need an AI step. Examples: pull\_request\_merge, doc\_change\_list\_apply.
- `smart_meta_tool`: a `meta_tool` in which at least one step asks an AI model for a judgment. Examples: pull\_request\_mini\_agent\_review, run\_cold\_read, agent\_eval\_run.
- `CPC` (code-prompt-code): a prompt or skill turned into code plus focused prompts. It can be built just like a `smart_meta_tool`, but it replaces instructions that an agent would follow, not tool calls. So it is tested against those instructions on the same cases.

Every `smart_meta_tool` is also a `meta_tool`, so "meta-tool" on this page means both.

To choose between these forms and others, such as a skill or a runbook, follow [technique\_choice\_\_runbook](../docs/technique_choice__runbook.md).

## 4. You want to run one with full permissions

Full permissions means that its agents act without asking for confirmation. A headless meta-tool or `CPC` may have them only on an isolated machine with no production access. `NN`'s pre-tool hooks run there too, but never replace the isolation. If a hook of any kind blocks a step of such a run, the run must stop and return the problem to the agent that called it.

No machine counts as isolated yet, so no headless meta-tool or `CPC` runs with full permissions. If one needs to, ask identity\_and\_security\_manager, who decides what the machine must pass.

## 5. You are going to write one

Follow [tool\_and\_meta\_tool\_writing\_\_AA](../tool_and_meta_tool_writing__AA.md).

## Child Pages

Open only the page that your job needs.

- agent\_jobs\_\_list (Drive only): the kinds of job that agents do, with the steps of each
