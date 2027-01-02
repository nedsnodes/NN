Owner: tools_manager

Parent: [tools\_\_AA](./tools__AA.md)

Read to use: [tools\_\_list](./tools__list.md) · [naming\_\_AA](../pinfo/naming__AA.md) · [code\_review\_\_runbook](../design_to_main/code_review/docs/code_review__runbook.md)

Read to change: [python\_tooling\_\_HLD](./python_tooling/docs/python_tooling__HLD.md)

---

Scope: how to write any NN tool: a meta-tool, a plain tool or a script. A shell script (section 2 says when one is allowed) has no argparse, \_\_main\_\_.py or catch of Exception, but the rest holds: exit codes, messages, writes, secrets and tests. Read it before writing or changing any tool or meta-tool, and look in section 10 before you write a helper.

Agents may build any new tool or skill they judge useful once nn-leader agrees to the plan. A script that only you run, for the job in hand, needs no plan, and of this page only what sections 5 and 6 say about others' changes, secrets and private information holds for it. Before you plan something new, go through the decision tree in [technique\_choice\_\_runbook](./docs/technique_choice__runbook.md): it may end at a tool that exists already, or at a page instead of a tool. Send nn-leader the plan with SendMessage, in a few lines: what it does, who will use it and how often, and its `NN_savings` and `NN_cost` ([NN\_glossary](../pinfo/glossaries/docs/NN_glossary.md)). Write the yes, with its date, in the "Next step" cell of the job's row in agent\_tasks\_\_list (Drive only). If nn-leader or the `user` asked for this very tool, you have the yes already. A change to an existing tool, a new subcommand or node included, needs no plan, but [tools\_\_HLD](./docs/tools__HLD.md) says which changes need tools\_manager's yes first.

## 1. Tool or meta-tool

Write plain code unless a step needs judgment. A plain tool does one job that an agent would do in one call. In a `CPC` or mini-agent step, the model does only what a model must do, and its answer is checked against a schema before code acts on it (if the answer still fails that check after as many tries as the tool allows, the result is step\_malfunctioned, exit 2) (a whole prompt or skill turned into code plus focused prompts is a `CPC`; see `meta_tool`, `smart_meta_tool` and `CPC` in [NN\_glossary](../pinfo/glossaries/docs/NN_glossary.md)). Counting, parsing, git, I/O, clocks, retries and branching are code. nn-gdocs edit-append, which adds text at the end of a doc, is a plain tool. nn-gdocs doc\_change\_list\_apply, which reads a doc, makes many edits and checks them, is a meta-tool. A command that also decides whether each comment thread was really answered would be a smart meta-tool.

## 2. One Entry Point

Each tool has one command that runs it: uv run --project \~/NN python -m nn.FOLDERS.TOOL (a package with a \_\_main\_\_.py file; FOLDERS is its path below src/nn, with dots), or, for a tool that only reads or writes Google Docs, a subcommand of nn-gdocs. Messages and --help give the command in this form, which works from any folder. To run your worktree's own code, leave out --project \~/NN there. Exception: a script that must still work when uv or Python is what's broken, such as job\_failure\_alert, may be a shell script. A tool that agents run often may also have a short command: a shell script linked into \~/.local/bin that only passes its arguments on to the entry point, if need be over ssh from the user's Mac to ned-box, and returns its output and exit code. Every other module in the tool's package ends with a guard that, when the module is run directly, prints the right command on stderr and exits 2, so that running the wrong one never looks like success.

\--help (or -h) prints the help on stdout and exits 0. A call with missing or bad arguments prints the error and the usage line on stderr and exits 2. The argparse description states the question the exit code answers (section 3), for example "Exit 0 if merged, 1 if blocked, 2 if it could not tell."

An argument that takes a long text, or a file to read, also accepts "-", which means "read it from stdin", and --help says so. Without "-" the tool never reads stdin: when a required argument is missing, that is a usage error, so a tool never hangs waiting for input that nobody sends.

Every run of a Python tool is logged by itself: when, with which options, who started it, how long it took and its exit code (program\_run\_log\_\_HLD (Drive only)). For that, end the entry point with sys.exit(...), not raise SystemExit(...), or the log has no exit code. Never take a secret as an argument, however long it is: the log keeps short values, and other programs on the machine can see a running command's arguments.

That log lacks what a tool found and what became of it. So when you build a tool, or change what it finds or does, ask which question about its use or its results we will want to answer later, such as "How many of its findings were false alarms?", and have the tool itself log what the answer takes. A log costs almost nothing, and old ones often answer questions that nobody had thought of. Keep it in one place, a file of JSON lines in the tool's folder in \~/.local/state/NN\_logs/ ([directory\_structure\_\_AA](../pinfo/directory_structure/directory_structure__AA.md)), and give each finding an ID that stays the same when a later run finds it again, so that a later line can say what became of it. Give agents no duty to log anything: code sees by itself whether a finding was still there when the tool next checked the same file, and for what it can't see, such as a false alarm, give the owner of the check a command, like mark\_false\_alarm of changed\_files\_check. Log no secrets and no long texts. Form the IDs and choose the fields as src/nn/tools/changed\_files\_check/findings\_log.py does, but write the lines with append\_json\_line (section 10).

A tool runs in the foreground and exits when its work is done. Whether to wait for it or run it in the background is the caller's choice, so give a tool no background option. There are two exceptions to exiting when the work is done: a tool whose job is to start something, such as named\_agent\_start, exits once that has started, and a watcher or daemon runs until it is stopped. One that systemd runs and that imports nn uses daemon\_loop\_\_common (section 10). If a tool leaves any other process running after it exits, its --help says so.

## 3. Output and Exit Codes

A tool prints its result on stdout as one JSON object, whose output\_state field names the outcome: the tool's $state (a named result, defined in [NN\_glossary](../pinfo/glossaries/docs/NN_glossary.md)), without the $ (for example "merged", "blocked", "error"). The exceptions: --help prints text, so does a command whose whole result is text to read, such as nn-gdocs read --lines\_with (its reasons go to stderr, and run\_nn\_gdocs can't call it), and a usage error and the wrong-module guard (section 2) print nothing on stdout. Messages for the caller (section 4) go inside that JSON, in a reasons list and a warnings list, with what was and wasn't done, so a caller reads stdout alone. Stderr carries progress and a one-line summary of any failure for people and logs; each line the tool itself writes there starts with its name as listed in [tools\_\_list](./tools__list.md) (for example "pull\_request\_merge: "). Argparse's own usage line is exempt. A tool that streams events while it runs, such as nn-gdocs human-edits-watch, prints each event as it arrives instead of a single object, and a failure that ends it as a last line of JSON with output\_state and reasons, and may exit 130 when stopped with Ctrl-C. A tool that runs a command for its caller, such as github\_token\_mint ROLE -- COMMAND, follows these rules until the command starts, then hands that command its stdout and exit code: if it can't start the command, it prints its JSON object and exits 2. An exit 2 may then be the command's own or the tool's, so here the caller reads stderr. An MCP tool has no stdout or exit code: it returns the same dict, with output\_state, for an answer that would exit 0 or 1, and raises where a command would exit 2. A new subcommand of nn-gdocs uses that package's own build\_cli\_parser.py and print\_cli\_result\_\_common.py for this. Any other new Python tool uses src/nn/common/command\_frame\_\_common.py: ToolArgumentParser for its arguments and usage errors, and run\_and\_print\_tool\_output for the JSON, the failure line, the exit code and the catch of Exception below. Move an old tool to it when you change that tool anyway, unless that would change what its callers read: then leave it until all commands of its CLI are moved together.

The exit code answers one yes-or-no question about the call, the same convention as grep and diff:

| **Exit code** | **Meaning** | **Examples** |
| --- | --- | --- |
| 0 | Yes: the check passed, the thing was found, or all the work was done | merged; started; nothing wrong found |
| 1 | No: the tool finished, and the answer is no or it refused on purpose: the thing that the question is about (the doc to read, the PR to merge) doesn't exist, the check found problems, or some items were refused | blocked; not found; findings listed |
| 2 | The tool could not answer: wrong usage, what it needs to find the answer (arguments, token, config, a file of instructions) missing or unusable, an unreachable service, a time limit reached, a crash, or it stopped partway because it could not go on | bad arguments; API error; unexpected exception |

The JSON and the exit code always agree. No tool uses a code of its own above 2 (130 after Ctrl-C, and the code of a command it ran for its caller, aren't its own); more outcomes go in output\_state. For the common ones: needs\_human is 1, because the tool finished and hands the rest over; step\_malfunctioned and timed\_out are 2, because the question stays open.

A new `external_tool_wrapper` (an `NN_tool` that runs an outside program with our own settings and checks) uses src/nn/common/external\_tool\_wrapper\_\_common.py. It declares its JSON input and the fields it uses of the program's JSON output as two dataclasses, reads them with read\_external\_tool\_input and read\_external\_tool\_output, and adds a field, state, beside output\_state. output\_state keeps the tool's own word, such as unparsed\_answer. state holds the standard state that it belongs to (pass, fail, blocked, needs\_human, step\_malfunctioned or timed\_out), and alone decides the exit code: EXTERNAL\_TOOL\_EXIT\_CODES\[state\]. If the program ran and its answer is no, that is fail. If a rule or a condition stopped the wrapper before it changed anything, that is blocked, or needs\_human if a person has to decide. A crash, a stop after it changed something, or an input that it can't read or that lacks a field is step\_malfunctioned. mini\_agent\_start is the example to follow. Convert an existing wrapper when you change how it works (a one-line fix or a rename doesn't count), or when a state machine needs it. Before you do, check what its callers do with its exit codes, because the conversion can change them.

An entry point without run\_and\_print\_tool\_output does itself what that function does: it catches any Exception nothing else caught (Exception, not BaseException, so that --help and argparse's own exits pass through; mark the line # noqa: BLE001 for ruff), prints its one-line cause on stderr, prints {"output\_state": "error", ...} on stdout (a wrapper of an outside program adds "state": "step\_malfunctioned"), and exits 2. An uncaught Python exception exits 1, which a caller reads as "no".

## 4. Messages to Agents

An error, a refusal or a warning is usually the agent's only account of what happened (a `tool_message_to_agent` in [tools\_\_glossary](./docs/tools__glossary.md)). Write it so that a mini-agent who never saw the code does the right thing next:

1. What happened: name the command, file, branch, PR or value involved.
2. Why it matters: the rule, or the cause of the error, so the agent can handle a case the message did not foresee.
3. What to do now: the exact command, with every value the tool knows filled in; write a placeholder in capitals (BRANCH-NAME) for a value only the agent knows. Before the tool's PR merges, follow each instruction yourself in the situation that triggers it, on a throwaway target if it changes anything.
4. When there is more than one instruction, put each on its own line, with the condition for it.
5. When the agent could make the same mistake again, one line on what to do from now on.

Who acts: the agent, with a limit ("run it again once; if it fails the same way, ..."), and before retrying a write, how to check whether the first try already happened; another named agent, by name and channel; nobody, saying so; or the user, only for a decision only they can make or a fact they must know, with the agent's recommendation.

Every claim must hold in every situation the message fires in. After a partial failure, say what may already have happened and how to resume. Never put a secret in a message, not even inside a command to run or a cause that you pass on: name the secret and the file that holds it ("the token in PATH"), and cut it out of the cause. Leave out history (who decided what, and when), apology, and words a fresh reader would have to guess.

## 5. Tools That Write

A tool that changes anything outside itself (a doc, a repo, a file another program owns) follows these points:

- Offers --dry-run if its callers look at the changes before the tool makes them, as with bulk edits of docs. A dry run writes nothing except to logs (section 2), and its lines in the tool's own log say that it was a dry run; its JSON adds "dry\_run": true, lists the planned actions, and sets "changed" to whether a real run would change anything. Its exit code is the one that the real run would give, as far as it can tell without writing. A daemon, which runs until it is stopped, needs no --dry-run.
- Doesn't write over a change it did not see: pin the version it read (a doc's revision ID, a PR's head SHA) and make the write fail if the target moved (exit 1, a state such as conflict, and nothing written to that target). When a run finishes with several targets, at least one written and at least one refused because it had moved, the state is partly\_applied, the exit code is 1, and the JSON gives each target's result. A tool that only appends, such as nn-gdocs edit-append, tries again by itself when the target has moved, and gives up with conflict only after a few tries.
- Writes nothing when there is nothing to change, reports "changed": false, and exits 0 with the output\_state a successful run would give.
- Deletes its temporary files as soon as it no longer needs them, even after a failure ([directory\_structure\_\_AA](../pinfo/directory_structure/directory_structure__AA.md), section "Temporary files", says where they go).
- Promises a right result only for cases that come up. Before you promise another case, in a contract or in code, count it in the logs or the files. If it is rare, refuse it with a message that names a plain way to do it; if only looks are at stake, the result may come out plain. Whatever the case, nothing that others wrote is lost unless the caller asked to remove or replace it, and the result says what was done. The pull request lists the cases that it doesn't handle.
- Any other guard goes in only if it passes the guard\_worth\_adding\_rule (section 6): the failure has happened, to this tool or to one that works the same way, or you can show the case that triggers it, and its harm outweighs the added complexity. Examples: a cap on how much one run changes, a check for a damaged state file, replacing files atomically, a key that stops a second post, a dry run as the default. A reviewer who asks for one names that case.

## 6. Guards and Secrets

Add a check, retry or fallback only when it passes the guard\_worth\_adding\_rule: (1) the failure, or a similar one, has happened (search past commands and sessions to check), or you can show the case that triggers it ([NN\_\_AA](../../../NN__AA.md), section 2, says what counts), and (2) its harm, priced as `NN_cost` (over 1000 days), outweighs the complexity the guard adds. In the PR that adds the guard, not in a doc or a code comment, name that case. Decline the rest as `#guard_not_worth_adding`. Never hide a missing or corrupt input behind a silent default.

Call log\_unusual\_event (section 10) where the code goes on without telling its caller, in two cases: it catches an error that isn't an ordinary case and drops it, or it is in a branch that you believe never runs. A branch that raises an error or returns a failure needs no call, and neither does an ordinary case, such as a file that isn't there yet. Add no check only to log it. Never pass a secret: a short value is logged as it is.

Never put a secret on a command line, in an argument list another process can see, in a shell or tmux environment shared with other programs, or in output or logs. Read a token from its file in the process that uses it. To hand it to a child process, put it in that child's own environment (for example GH\_TOKEN in the env argument of subprocess.run or os.execvpe), never in argv or a shared shell or tmux environment. Keep private information out of the repo: personal email addresses, people's names, names of private projects, private document IDs, and local paths with the `user`'s account name.

## 7. Tests

- [tests\_worth\_writing\_rules](../test_systems/docs/tests_worth_writing_rules.md) says which tests to write, also for error paths, for the text of messages and for tools that read each other's output.
- Inject the tool's paths, process runner, clock and API client, so that no test touches real state: never the real \~/.claude.json, a live Google Doc, GitHub, tmux or a model. Three things are not tests in this sense and do use the real ones: the trial run below; an agent eval, which runs a prompt on its real model; and an `end_to_end_test` or `outside_dependency_test` ([NN\_glossary](../pinfo/glossaries/docs/NN_glossary.md)).
- Before calling the tool done, run it once for real on a throwaway target (a trial agent, a copy of a doc, a test PR) and clean up after.

## 8. Before It Merges

Name it by [naming\_\_AA](../pinfo/naming__AA.md), place it by [directory\_structure\_\_AA](../pinfo/directory_structure/directory_structure__AA.md), run the commands in [python\_tooling\_\_HLD](./python_tooling/docs/python_tooling__HLD.md), add or update its row in [tools\_\_list](./tools__list.md), and get it reviewed by [code\_review\_\_runbook](../design_to_main/code_review/docs/code_review__runbook.md).

If a change takes a command, option, module or MCP tool away and nothing takes its place, add its name to src/nn/operations/maintenance/recurrence\_patterns/cut\_names.json in the same pull request; the top of cut\_names.py, beside it, explains the fields. maintenance\_manager then hears for 60 days if an agent still calls it. For the time of the merge, write the time when you add it.

## 9. Hooks

A hook follows the exit codes and output channels its host defines, not section 3. For Claude Code hooks, see the [Claude Code hooks reference](https://code.claude.com/docs/en/hooks). Of the rest of this doc, these hold for a hook: what section 2 says about a tool's own log, section 4 (messages), section 5 if it writes, section 6 (guards and secrets), section 7 (tests), section 8 (before it merges), section 10 (what `NN` already shares), which says when a hook may keep its own copy, and section 11 (length of a program file).

## 10. What NN Already Shares

Use these, and don't write one again: the reviewer of a pull request that adds a second version names the shared one. A fix often reaches only some of the copies, and copies needn't look alike, so a search for similar code can miss them. So ask of each decision that a program takes, such as "was this a double tap?", which one function takes it, and let all others ask that function. Code that only looks alike, but would change for different reasons, stays apart. Coders work narrowly, and tools and meta-tools look broadly: a coder needs only the files of its job, so a tool has to bring the coder what those files don't show, such as a function that exists already or a place that still has the old name. For functions that answer the same question, maintenance\_manager has an AI reader look each week, so your tool needn't. If the shared one doesn't fit, extend it, or say in the pull request's description why you can't use it. Whoever adds a shared piece to NN adds its line here, in this shape.

- Add a record to a log of JSON lines, whatever text it holds and whoever else writes there: append\_json\_line, in src/nn/common/json\_file\_\_common.py
- Check the files that agents have just made, and move them or tell the agent: add a rule set to RULE\_SETS, in src/nn/tools/changed\_files\_check/rule\_sets.py
- Count how many words have changed between two texts, up to a limit: count\_words\_changed, in src/nn/common/changed\_words\_count\_\_common.py. nn\_gdocs has a link to it.
- Choose who gets a program's message that is meant for the owner of a task row or a page, and whether it has to wait for that agent's next prompt, as for nn-leader (run\_send\_named\_agent\_message, in the same file, then sends it): choose\_message\_recipient, in src/nn/agent\_systems/named\_agents/send\_named\_agent\_message.py
- Fetch from a repo on GitHub, private ones too, into a clone that several programs share: fetch\_with\_token, in src/nn/design\_to\_main/git\_and\_github/fetch\_with\_token\_\_common.py
- Find the agent that owns a file, from the nearest `__AA` page: find\_owner, in src/nn/common/page\_owner\_find\_\_common.py
- Find the JSON objects in a text that holds other things too, such as a model's reply: find\_JSON\_objects, in src/nn/common/json\_file\_\_common.py
- Give a command its usage errors, JSON output, failure line and exit code (section 3): ToolArgumentParser and run\_and\_print\_tool\_output, in src/nn/common/command\_frame\_\_common.py. A command whose error output depends on how far it got, or that does more after an error, catches every Exception itself and ends with print\_tool\_output.
- Give a wrapper of an outside program typed input and output (section 3): read\_external\_tool\_input and read\_external\_tool\_output, in src/nn/common/external\_tool\_wrapper\_\_common.py
- Get a doc's text without its pending suggestions: remove\_suggestion\_markers, in src/nn/tools/gdocs\_tools/remove\_suggestion\_markers.py
- Get a doc’s text with its pending suggestions accepted: accept\_suggestions, or split\_at\_suggestions to know also where they stand, in src/nn/pinfo/prose\_review/suggestions\_accept\_\_common.py
- Give Claude one small job from a program, with a brief and a JSON answer: run\_mini\_agent\_job, in src/nn/agent\_systems/mini\_agents/mini\_agent\_start/mini\_agent\_start.py
- Give a job on ned-box a PATH with uv and claude, and a wait for the network: start its service's name with nn-, and src/nn/operations/maintenance/NN\_job.conf applies by itself
- Let systemd notice when a daemon hangs, and let the daemon load its new code by itself: tell\_systemd\_alive, with\_sign\_of\_life, LoadedCode and replace\_this\_program, in src/nn/common/daemon\_loop\_\_common.py. maintenance\_\_contract (Drive only), section 23, says what its .service file needs.
- Log each run of a function that runs a mini-agent: the decorator log\_mini\_agent\_run, in src/nn/agent\_systems/mini\_agents/mini\_agent\_run\_log\_\_common.py
- Log that code reached a place that it shouldn't, or dropped an error (section 6): log\_unusual\_event, in src/nn/common/program\_run\_log\_\_common.py. Import it with from nn import log\_unusual\_event, or in nn-gdocs with from nn\_gdocs import log\_unusual\_event.
- Log what a review found, what each reader cost, and what became of the findings: log\_review\_run and log\_review\_outcome, in src/nn/common/review\_results\_log\_\_common.py. No other code writes to that log.
- Look at many items, such as docs or functions, only when they are new or changed, and less often while nothing is found: ReviewedItems, in src/nn/common/reviewed\_items\_\_common.py
- Name the variables that can hold a GitHub token: GITHUB\_CREDENTIAL\_VARIABLES, in src/nn/identity\_and\_security/github\_tokens\_\_common.py
- Price a Claude call: price\_turn, in src/nn/common/claude\_api\_price\_\_common.py. To price a whole session with its subagents, see [efficiency\_manager\_\_runbook](../operations/efficiency/docs/efficiency_manager__runbook.md), section 3.
- Put a new version, such as of a prompt or a check, into a growing share of the sessions: is\_session\_in\_trial, in src/nn/common/trial\_share\_\_common.py. The percentage is in nn-agents.json.
- Read a JSON file that must hold a list or an object, with an error that names the file and what to do: read\_JSON\_file, in src/nn/common/json\_file\_\_common.py
- Read a log of JSON lines, with an error that names a damaged line: read\_JSON\_lines, in src/nn/common/json\_file\_\_common.py
- Read a \_\_prompt.md file: read\_prompt\_file, in src/nn/common/prompt\_file\_\_common.py
- Read Claude's transcripts, and tell who said what in them: list\_transcripts, read\_records and list\_record\_events, in src/nn/common/transcript\_read\_\_common.py. To search them yourself, run transcript\_search ([tools\_\_list](./tools__list.md)).
- Read [NN\_glossary](../pinfo/glossaries/docs/NN_glossary.md) and the glossaries of single subsystems live from their Google Docs, with their pending suggestions accepted, or from the checkout if that fails: read\_all\_glossaries, in src/nn/pinfo/prose\_review/glossary\_read\_\_common.py
- Read nn-agents.json, which lists the named agents and holds private Drive IDs, or find the agent that a branch AGENT/TASK is named for: read\_nn\_agents\_config, nn\_agents\_config\_path and find\_branch\_agent, in src/nn/common/nn\_agents\_config\_\_common.py
- Recognize a secret token by its shape: TOKEN\_SHAPES, in src/nn/design\_to\_main/git\_and\_github/git\_hooks\_install/git\_hook\_check.py
- Replace a small text file in one step, so that no reader or crash meets half of it: write\_file\_atomically, in src/nn/common/atomic\_file\_write\_\_common.py
- Run an outside command that must succeed, such as git or gh, with a time limit, and raise your own error if it fails: run\_command, in src/nn/common/command\_run\_\_common.py. Not for a command that is given a secret, because the error names the whole command.
- See that only one run at a time does something, or wait for the other: hold\_lock, in src/nn/common/file\_lock\_\_common.py
- Run a mini-agent job that needs no files, in an empty temporary folder: run\_job\_in\_empty\_folder, in src/nn/agent\_systems/mini\_agents/mini\_agent\_start/mini\_agent\_start.py. Give it run\_mini\_agent\_job, or another function that takes the same arguments. If the folder can't be made or that function raises an OSError, it returns an error record. Any other exception reaches your program
- Run nn-gdocs from a program and get its JSON: run\_nn\_gdocs, in src/nn/common/nn\_gdocs\_run\_\_common.py
- Save what a program must remember between runs, as JSON, and only if it changed: write\_state\_file, in src/nn/common/json\_file\_\_common.py
- Say why a headless claude failed, in its own words and not a mere note on stderr: describe\_claude\_failure or, for output that is already read, find\_claude\_own\_words, in src/nn/common/claude\_failure\_\_common.py
- Send a named agent a message from a program: run\_send\_named\_agent\_message, in src/nn/agent\_systems/named\_agents/send\_named\_agent\_message.py
- Tell someone that a job on ned-box failed: the line OnFailure=nn-job-failure-alert@%N.service in the job's unit file, explained in src/nn/operations/maintenance/job\_failure\_alert/

These may keep their own copy: a hook, the merge gate's launcher and installer, and job\_failure\_alert.sh, because they must run without the rest of NN; nn\_gdocs, a package that can't import nn; and a test that spells out the values it expects.

## 11. Length of a Program File

This section holds for every program file below src/, tool or not, except tests. Aim for under 500 lines. When a file has over 800, split it where a part has a job of its own and a name that says it, never at a line count. In longer files, changes cost more and have more serious faults. Split a new file of that length before it is merged. If the file is on main already, split it in a separate pull request that only moves code, so that no change hides in it, and give in its description a command that shows this. The manager who owns the file has that done. If you only change the file, go on with your job, but tell that manager, unless a row in agent\_tasks\_\_list (Drive only) plans the split already or a file in kept\_files/ says why the file stays whole. The numbers are a target, not a law: if the parts of a long file belong together, its manager leaves it whole and says why with changed\_files\_check keep\_file, which also stops the reminder for that file.

changed\_files\_check reminds a Claude agent, once in a session, of each program file over 800 lines that its branch adds or changes.

A reviewer reports length only as Minor, and only when the pull request adds a new file of over 800 lines that isn't a part split off from a longer one, and no file in kept\_files/ says why it belongs together.
