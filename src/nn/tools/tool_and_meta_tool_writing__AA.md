Parent: [tools\_\_AA](./tools__AA.md) · Exports To: src/nn/tools/tool\_and\_meta\_tool\_writing\_\_AA.md · Owner: tools\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T09:12Z · #last\_fast\_review: 2026-12-25T09:13Z · #last\_full\_review: pending

Related: [tools\_\_list](./tools__list.md) · [NN\_glossary](../PIA/glossaries/docs/NN_glossary.md) · [python\_tooling\_\_HLD](./python_tooling/docs/python_tooling__HLD.md) · [naming\_\_AA](../PIA/naming/naming__AA.md) · code\_review\_\_runbook

---

Scope: how to write any NN tool: a meta-tool, a plain tool or a script. All the rules hold for scripts too. A tool is a program that an agent, another program or a person runs, so that whoever calls it can act on its result without reading its code. Read it before writing or changing any tool or meta-tool. Out of scope: code layout (directory\_structure\_\_AA), repo commands ([python\_tooling\_\_HLD](./python_tooling/docs/python_tooling__HLD.md)), and names (naming\_\_AA).

Agents may build any tool, skill or node they judge useful once the team agrees on the plan and reviews the PR.

## 1. Tool or meta-tool

Write plain code unless a step needs judgment. A plain tool is code only. A meta-tool runs a sequence of steps (plain code, other tools, CPC steps and mini-agents) in one call, outside the calling agent's context, and returns one compact result: the answer, or a problem the caller must help with. In a CPC or mini-agent step, the model does only what a model must do, and its answer is checked against a schema before code acts on it (if it still fails after the tool's retry limit, the result is error, exit 2) (see meta-tool and CPC in [NN\_glossary](../PIA/glossaries/docs/NN_glossary.md)). Counting, parsing, git, I/O, clocks, retries and branching are code. Posting a scratchpad entry is a tool; deciding whether a comment thread was really answered would be a meta-tool.

## 2. One Entry Point

Each tool has one way to run it: uv run python -m nn.SUBSYSTEM.TOOL (a package with a \_\_main\_\_.py file) for NN, or, for a tool that only reads or writes Google Docs, a subcommand of nn-gdocs. Exception: a script that must still work when uv or Python is what's broken, such as job\_failure\_alert, may be a shell script. Every other module in the tool's package ends with a guard that, when the module is run directly, prints the right command on stderr and exits 2, so that running the wrong one never looks like success.

\--help (or -h) prints the help on stdout and exits 0. A call with missing or bad arguments prints the error and the usage line on stderr and exits 2. The argparse description states the question the exit code answers (section 3), for example "Exit 0 if merged, 1 if blocked, 2 if it could not tell."

## 3. Output and Exit Codes

A tool prints its result on stdout as one JSON object, whose output\_state field names the outcome: the tool's $state (a named result, defined in NN\_glossary), without the $ (for example "merged", "blocked", "error"). The exceptions: --help prints text, and a usage error prints nothing on stdout. Messages for the caller (section 4) go inside that JSON, in a reasons list and a warnings list, with what was and wasn't done, so a caller reads stdout alone. Stderr carries progress and a one-line summary of any failure for people and logs; each line the tool itself writes there starts with its name as listed in tools\_\_list (for example "pull\_request\_merge: "). Argparse's own usage line is exempt. A tool that streams events while it runs, such as nn-gdocs watch, prints each event as it arrives (watch separates entries with a blank line) instead of a single object, and may exit 130 when stopped with Ctrl-C. A tool that runs a command for its caller, such as github\_token\_mint ROLE -- COMMAND, follows these rules until the command starts, then hands that command its stdout and exit code: if it can't start the command, it prints its JSON object and exits 2. An MCP tool has no stdout or exit code: it returns the same dict, with output\_state, for an answer that would exit 0 or 1, and raises where a command would exit 2. Tools written before this guide move to it in one coordinated change per CLI, so that callers parsing their output don't break. A caller decides from the exit code and stdout alone. Only a usage error, exit 2 with an empty stdout, has its reason on stderr.

The exit code answers one yes-or-no question about the call, the same convention as grep and diff:

| **Exit code** | **Meaning** | **Examples** |
| --- | --- | --- |
| 0 | Yes: the check passed, the thing was found, or all the work was done | merged; started; nothing wrong found |
| 1 | No: the tool finished, and the answer is no or it refused on purpose: the thing asked about doesn't exist, the check found problems, or some items were refused | blocked; not found; findings listed |
| 2 | The tool could not answer: wrong usage, its own inputs (arguments, token, config) missing or unusable, an unreachable service, a time limit reached, a crash, or it stopped partway because it could not go on | bad arguments; API error; unexpected exception |

The JSON and the exit code always agree. No tool uses a code of its own above 2 (130 after Ctrl-C, and the code of a command it ran for its caller, aren't its own); more outcomes go in output\_state. A tool that stopped partway because it could not go on exits 2 even if it found or did something, and its JSON says what it did and did not do, so the caller knows what to resume.

Every entry point catches any Exception nothing else caught (Exception, not BaseException, so that --help and argparse's own exits pass through; mark the line # noqa: BLE001 for ruff), prints its one-line cause on stderr, prints {"output\_state": "error", ...} on stdout, and exits 2. An uncaught Python exception exits 1, which a caller reads as "no". This one top-level catch is required; it passes the guard\_worth\_adding\_rule because every tool meets unexpected exceptions. Other guards still need the rule (section 6).

## 4. Messages to Agents

An error, a refusal or a warning is usually the agent's only account of what happened (a tool-message-to-agent in [NN\_glossary](../PIA/glossaries/docs/NN_glossary.md)). Write it so that a mini-agent who never saw the code does the right thing next:

1. What happened: name the command, file, branch, PR or value involved.
2. Why it matters: the rule, or the cause of the error, so the agent can handle a case the message did not foresee.
3. What to do now: the exact command, with every value the tool knows filled in; write a placeholder in capitals (BRANCH-NAME) for a value only the agent knows. Before the tool's PR merges, follow each instruction yourself in the situation that triggers it, on a throwaway target if it changes anything.
4. When there is more than one instruction, the condition for each, one per line.
5. When the agent could make the same mistake again, one line on what to do from now on.

Who acts: the agent, with a limit ("run it again once; if it fails the same way, ..."), and before retrying a write, how to check whether the first try already happened; another named agent, by name and channel; nobody, saying so; or the user, only for a decision only they can make or a fact they must know, with the agent's recommendation.

Every claim must hold in every situation the message fires in. After a partial failure, say what may already have happened and how to resume. Pass on the underlying cause when a called program fails. Leave out history (who decided what, and when), apology, and words a fresh reader would have to guess.

## 5. Tools That Write

Every tool that changes anything outside itself (a doc, a repo, a file another program owns) does all of these; they are not optional guards, and section 6's rule applies only to further ones:

- Offers --dry-run, which reads everything and writes nothing. Its JSON adds "dry\_run": true, lists the planned actions inside the same object, sets "changed" to whether a real run would change anything, and the run exits as the real run would. For a tool whose mistakes are costly, make the dry run the default and require --apply to write.
- Guards against writing over a change it did not see: pin the version it read (a doc's revision ID, a PR's head SHA) and make the write fail if the target moved (exit 1, a state such as conflict, and nothing written). A tool that only appends, such as nn-gdocs entry-post, doesn't pin, so that two agents posting at once don't block each other.
- Is safe to run twice: when there is nothing to change it writes nothing, reports "changed": false, and exits 0 with the output\_state a successful run would give. A tool that adds something (an entry, a comment) treats a second run as a new addition, unless the caller passes a key that identifies the first.
- Never overwrites state it cannot read: it stops and says who restores it.
- Replaces local files atomically (write a temporary file beside the target, then rename), keeping the target's permissions.
- Caps how much one run can change when a mistake would be costly, and processes items in a stable order. Reaching the cap is a normal finish, because the cap is part of what the caller asked for: exit 0, with the items left over listed in the JSON. An error partway through is exit 2.

## 6. Guards and Secrets

Add a check, retry or fallback only when it passes the guard\_worth\_adding\_rule: (1) the failure has happened, or is predictable, during the project's life, and (2) its harm, priced as NN-cost over the days left in the project (NN runs for 1000 days), outweighs the complexity the guard adds. Decline the rest as #not\_worth\_checking. Never hide a missing or corrupt input behind a silent default.

Never put a secret on a command line, in an argument list another process can see, in a shell or tmux environment shared with other programs, or in output or logs. Read a token from its file in the process that uses it. To hand it to a child process, put it in that child's own environment (for example GH\_TOKEN in the env argument of subprocess.run or os.execvpe), never in argv or a shared shell or tmux environment. Keep personal email addresses, local paths and private document IDs out of the repo.

## 7. Tests

- Test every error path and every output\_state, not only the happy path.
- Inject the tool's paths, process runner, clock and API client, so that no test touches real state: never the real \~/.claude.json, a live Google Doc, GitHub, tmux or a model.
- When two tools speak to each other (one writes what the other parses), add a round-trip test through both.
- Assert the lines an agent must act on in each message, so rewording them away fails a test.
- Before calling the tool done, run it once for real on a throwaway target (a trial agent, a copy of a doc, a test PR) and clean up after.

## 8. Before It Merges

Name it by [naming\_\_AA](../PIA/naming/naming__AA.md), place it by [directory\_structure\_\_AA](../PIA/directory_structure/directory_structure__AA.md), run the commands in [python\_tooling\_\_HLD](./python_tooling/docs/python_tooling__HLD.md), add or update its row in [tools\_\_list](./tools__list.md), and get it reviewed by [code\_review\_\_runbook](../design_to_main/code_review/docs/code_review__runbook.md).

## 9. Hooks

A hook follows the exit codes and output channels its host defines, not section 3. For Claude Code hooks, see the [Claude Code hooks reference](https://code.claude.com/docs/en/hooks). The rest of this doc still holds for a hook: its messages to agents, its secrets and its tests.
