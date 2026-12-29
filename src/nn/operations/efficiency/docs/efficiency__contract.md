Owner: efficiency_manager

Parent: [efficiency\_\_AA](../efficiency__AA.md)

Covers: src/nn/operations/efficiency/

---

This is everything the efficiency subsystem promises to its callers. Anything not listed here, including exact message wording, may change without notice. If a promise is unclear or missing, ask efficiency\_manager.

The subsystem has four commands and the functions behind them:

| **Command (`uv run python -m nn.operations.efficiency.<name>`)** | **What it is for** |
| --- | --- |
| `ab_benchmark_run` | Runs the same tasks under several variants (harness, model, settings) and records tokens, context, cost and quality |
| `efficiency_report` | Ranks the variants in a file of recorded runs |
| `skill_mini_agent_doc_use_summary` | Sums up how agents used `NN`'s skills, mini-agents and docs |
| `efficiency_issue_report` | Reports what costs much or fails often when it is new, comes back or gets clearly worse, and keeps the list of issues |

A harness (`agent_binary` in [agent\_systems\_\_glossary](../../../agent_systems/docs/agent_systems__glossary.md)) is the program that runs a model: `claude-code` (program `claude`), `codex` or `agy`.

## 1. Rules for All Commands

- **Exit 2** means the command could not do its job. Stderr then says why, with no Python traceback.
- A bad argument is one that is wrong before any file is opened, such as a negative number. It exits 2 with nothing on stdout, and the `..._cli` function raises `SystemExit(2)`. `--help` raises `SystemExit(0)`. Every other result, including a missing or bad file, is returned as an int.
- Unknown fields in a plan, a run record or a log are ignored.

## 2. Run records

A run record describes one benchmark run. A runs file (JSONL) holds one record per line. Functions and classes are in `nn.operations.efficiency.run_record__common`.

| **Field** | **Value** |
| --- | --- |
| `harness` | `claude-code`, `codex` or `agy` |
| `status` | `ok`, `timed_out` or `error` |
| `model`, `effort`, `variant`, `task_id`, `started_at`, `source_log` | string, may be empty |
| `run_index`, `turns` | count |
| `wall_s` | number |
| `tokens` | object of counts: `input_uncached`, `cache_write`, `cache_read`, `output`, and optional `reasoning` |
| `context` | `object of counts: filled_start, filled_end, filled_peak and window, in tokens, and compactions, the number of times the context was compacted` |
| `quality` | object: `measure` (string) and optional `value` (number) |
| `error`, `prereq_sha256` | optional string |
| `cost_usd`, `inter_call_elapsed_s` | optional number |

A count is an integer, 0 or more. A number is a finite int or float, 0 or more. true and false are neither. Optional fields may be null or absent, except as said below; all others are required.

Also: `context.window` is above 0; `filled_peak` is at least `filled_start` and `filled_end`; `error` is null, absent or `""` when `status` is `ok`, and non-empty text otherwise.

- `parse_run_record(data: dict) -> RunRecord` checks all of the above. It raises `RunRecordError` (a `ValueError`) naming the field. The result has these fields as attributes, and `to_json()` returns a dict that parses back to an equal record.
- `read_run_records(path)` yields the records in order and skips blank lines. At a bad line it raises `RunRecordError` with the file and line number, after yielding the records before it. A file that is missing or can't be read raises OSError. Both are raised while iterating, not at the call.
- `write_run_records(path, records)` appends the records, creating the file but not its directory (then it raises `OSError`).

`RunTokens` has the fields of `tokens`, `RunContext` those of `context`, and `RunQuality(measure, value)` those of `quality`.

## 3. Log readers

Each reads one session's log and returns a `HarnessLogReading` (in `run_record__common`, built with every attribute below as a keyword):

- `claude_transcript_usage_read.read_claude_transcript_usage(path)`
- `codex_transcript_usage_read.read_codex_transcript_usage(path)`
- `agy_transcript_usage_read.read_agy_transcript_usage(path, *, started_at="")`

| **Attribute** | **Meaning** |
| --- | --- |
| `harness`, `model`, `source_log` | the harness's name, the model of the last call in the main session that names one (if none does: for codex see below, for claude an empty string; agy requires one), the path as a string |
| `started_at`, `wall_s` | the time of the first record that has one, whatever its kind, and the seconds from it to the time of the last record that has one, in file order. Times are ISO 8601. For agy's stream, see below |
| `calls` | model calls in the main session |
| `tokens` | a RunTokens of everything spent; for reasoning, see below |
| `filled_start`, `filled_end`, `filled_peak` | context (all input tokens, cached or not) of the first call, the last call and the largest call |
| `compactions` | how many times the context was compacted |
| `window` | the context window, or `None` when the log doesn't report it |

- Every record counts, with or without a time.
- They raise `HarnessLogError` (a `ValueError`) naming the file when it can't be read, a line isn't a JSON object, a time they need isn't valid (the first and last ones), the last time is earlier than the first, no record has a time (except in agy's stream), or no record reports usage. For a line that isn't a JSON object, the message also gives the line number. Blank lines are skipped.

A log holds one JSON object per line. The lists below give the records that each reader uses. Any record not listed counts only for started\_at and wall\_s. A usage number must be an integer, 0 or more; anything else (negative, a fraction, text, true) raises HarnessLogError. For claude a missing or null one counts as 0; for codex the rules below say when it does; for agy it raises HarnessLogError too. A missing or null reasoning number is the exception, because reasoning numbers are optional everywhere; one that is present but not an integer of 0 or more still raises HarnessLogError. When some are missing or null, claude adds up the calls that have one, and gives None if none does; codex gives None unless the last total\_token\_usage has one; agy's stream adds them up if every call has one, and otherwise gives the one in the result record's usage, or None.

**claude** (`timestamp` on each record; `window` is always `None`)

- A call: `{"type": "assistant", "requestId", "isSidechain", "message": {"id", "model", "usage": {"input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens", "output_tokens_details": {"thinking_tokens"}}}}`. These map to `input_uncached`, `cache_write`, `cache_read`, `output` and `reasoning`.
- Records with the same `message.id` and `requestId` are one call, and the last one counts. Messages whose model is \<synthetic\> (Claude Code's placeholder after an API error) are not calls.
- A call with isSidechain true (a subagent) counts in tokens only, not in calls, model or context. A session with only such calls, wherever they are, raises HarnessLogError. Calls in the session's subagent files also count in tokens only, even without isSidechain. Those files are any agent-\*.jsonl at any depth in ID/subagents/, beside ID.jsonl. A call there with the same message.id and requestId as one in ID.jsonl is never counted. Nothing else in those files counts (not compactions, started\_at or wall\_s). One that can't be read raises HarnessLogError naming it.
- A compaction: `{"type": "system", "subtype": "compact_boundary"}`.
- A call in which the agent used Claude Code's advisor tool: its usage also has "iterations", a list of requests, each with a type and its own four counts. The usage's own counts add up only those of type "message", the main model's. The counts of the others, such as the advisor's (type "advisor\_message"), are added to tokens too. With several of type "message", the context of the call is that of the last one. It is still one call.

**codex** (`timestamp` on each record)

- Usage: `{"type": "event_msg", "payload": {"type": "token_count", "info": {"last_token_usage", "total_token_usage", "model_context_window"}}}`. Both usages hold `input_tokens` (which includes cached), `cached_input_tokens`, `cache_write_input_tokens`, `output_tokens` and `reasoning_output_tokens`. A record whose info is null, missing or empty is skipped, and an info that lacks either usage raises HarnessLogError. Below, a usage record is any other token\_count record.
- `tokens` is the last total, less what the session had spent before (the first total minus its own last\_token\_usage). A missing or null field counts as 0. input\_uncached is input\_tokens less the cached and cache-write tokens. filled\_start, filled\_end and filled\_peak are the first, last and largest last\_token\_usage.input\_tokens of the usage records, however many calls there are. window is the last model\_context\_window in a usage record that isn't missing, null or 0.
- A call: `{"type": "token_usage_record", "payload": {"model"}}`. With none, calls is the number of usage records.
- The model, when no call names it, is that of the first {"type": "turn\_context", "payload": {"model"}} that names one, or else an empty string.
- A compaction: `{"type": "compacted"}`.

**agy** (`cache_write` is always 0 and `window` always `None`; `input_tokens` excludes cached). It reads two formats. A file in which any record has event is a stream; otherwise, one in which any record has type is a transcript, and any other raises HarnessLogError:

- Transcript, with created\_at on each record. A call: `{"type": "PLANNER_RESPONSE", "model", "input_tokens", "cache_read_tokens", "output_tokens"}`. Every call must have a model, as well as the three numbers. A compaction: `{"type": "CHECKPOINT"}`. `reasoning` is `None`.
- Stream, which has no times: every record counts, started\_at is the argument, and compactions is always 0.
  - The model, required: `{"event": "init", "init": {"model"}}`, or else result.model in the result record below.
  - A call: `{"event": "step_update", "step_update": {"step_type": "agent_response", "state": "DONE", "usage"}}`, where `usage` holds `input_tokens`, `cache_read_tokens`, `output_tokens` and optional `thinking_tokens`.
  - The end, required: `{"event": "result", "result": {"status", "duration_seconds", "num_turns", "usage", "error"}}`. duration\_seconds and usage are required, usage has the same fields as a call's, and wall\_s is duration\_seconds to 3 decimals. A duration\_seconds that isn't a number as section 2 defines it raises HarnessLogError. A missing `result`, or a `status` other than `SUCCESS`, raises `HarnessLogError`. With call records, tokens adds up their usage, except for reasoning as said above. With none, calls is num\_turns (default 1), tokens is the result's `usage`, and all three context values are its `input_tokens` + `cache_read_tokens`.

## 4. ab\_benchmark\_run

`ab_benchmark_run --plan PLAN.json --output RUNS.jsonl [--logs-dir DIR]`

It really runs `claude`, `codex` or `agy`, found on PATH, and spends money. Promises marked † are about how those programs are run, so checking them needs a live run or a fake program built from "What it reads from each program", below. `--logs-dir` defaults to `logs` beside the output file. Only agy's raw logs are written there, each to a new file; claude and codex keep their own logs, as described below. Raw logs already there are never overwritten.

| **Case** | **Exit** | **Stdout** |
| --- | --- | --- |
| Every run is `ok` | 0 | JSON object: `plan` (its name), `total_runs`, `ok_runs`, `output` (path) |
| All runs finished, and some are not `ok` | 1 | the same |
| The plan, or a file it names, can't be read or is invalid | 2 | empty |
| The output or logs can't be written, or a run's context window can't be found (see Runs) | 2, at that point; runs already recorded are kept | empty |

**Plan.** A JSON object. true and false are never accepted as numbers. A bad value, or a file that can't be read, raises `ABPlanError` (a `ValueError`) naming the field or file. Relative prompt\_file and prereq\_files paths start from the plan's directory. Fields with a default may be left out, and so may expected\_substring, prefix\_text, prereq\_files and, except with read\_only\_mcp, allowed\_mcp\_tools.

| **Field** | **Value** |
| --- | --- |
| `name` | non-blank string |
| `runs_per_cell` | integer above 0, default 1 |
| `seed` | integer, default 0 |
| `order` | `interleaved` (default) or `grouped` |
| `tasks` | non-empty list, with unique `task_id`s |
| `tasks[].task_id`, `.quality_measure` | non-blank string |
| `tasks[].prompt` or `.prompt_file` | `exactly one of them: non-blank text, or a file whose non-blank text becomes prompt` |
| `tasks[].expected_substring` | string or null |
| `variants` | non-empty list, with unique `name`s |
| `variants[].name`, `.model` | non-blank string |
| `variants[].harness` | `claude-code`, `codex` or `agy` |
| `variants[].effort` | string, default empty. Recorded for every harness, but only codex is run with it † |
| `variants[].prefix_text`, `.prereq_files` | string and list of paths: text the model gets before the prompt, files first † |
| `variants[].warm_mode` | how it gets that text. `stateless` (default): in the prompt. `system_prompt`: as the system prompt (claude-code only). system\_prompt on another harness, or with no text to give, acts as stateless † |
| `variants[].cwd` | absolute path of the directory to run in. The default is one git repo, in the system's temporary directory, that all runs share and the benchmark never clears, so name a fresh directory when isolation matters † |
| `variants[].timeout_s` | number above 0, default 180. The system limits how long a wait can be: keep it under 1,000,000 (about 11 days), because a much larger one is not checked and stops the benchmark. A run that takes longer than timeout\_s is stopped, with status timed\_out. † |
| `variants[].tool_mode` | For claude-code and agy only: codex keeps whatever tools its own settings give it, but gets none of its ChatGPT account's connectors, such as Gmail and Google Drive †. none (default): no MCP tools. read\_only\_mcp: allows the MCP tools in `allowed_mcp_tools`; nothing checks that they are read-only. It is not a sandbox: on claude-code, tools the user's own settings already allow stay allowed, and with none, agy can still read files and search the web, and claude still gets the advisor tool if the user's settings name an advisorModel † |
| `variants[].allowed_mcp_tools` | list of `<server>/<tool>`, no `*`; must be non-empty for `read_only_mcp` |

**Runs.** Every variant runs every task `runs_per_cell` times. The plan and all its files are checked before the first run. So is the length of each agy prompt, counting the text the model gets before it: over 190,000 bytes in UTF-8, run\_ab\_benchmark raises ABPlanError naming the variant and the task, because agy silently cuts a message at about 192,000 bytes. With a caller's own executor there is no such limit. Don't change prereq\_files until the last run ends.

- grouped finishes one variant before the next, in plan order; within a variant, it runs every task once for run\_index 1, then every task for run\_index 2, and so on. interleaved takes run\_index 1 first, and for each task in turn runs all the variants in a shuffled order, then does the same for run\_index 2, and so on; the same seed gives the same order.
- Each run appends one valid run record to the output file as soon as it ends, so stopping early loses no finished run. Existing lines are kept. A failed run is recorded too, and the rest still run. The exceptions stop the benchmark, and the run in progress is then not recorded: a context window that can't be found (below), an output or log file that can't be written, and an exception or an invalid value from a function that the caller passed in.
- `run_index` starts at 1. `quality.value` is 1 if the answer contains `expected_substring` exactly (case matters) and 0 if not. For codex the answer is all the agent's messages, joined by newlines. quality.value is null when there is no expected\_substring or the run is not ok. quality.measure is the task's quality\_measure, unless a caller's own scorer sets another.
- `tokens`, `context`, `turns` (the reading's `calls`), `model` and `started_at` come from the reading of the harness's log, never from what the agent says. If the log has no model or start time, the plan's model and the outcome's start time are used.
- An `ok` run whose log is missing or unreadable becomes an `error`; a `timed_out` run stays `timed_out`. Without a reading, tokens, context and `turns` are 0, except `context.window`.
- context.window comes from resolve\_context\_window, below, given the record's model: the log's, or the plan's if the log names none. If it can't tell, `ABPlanError` stops the benchmark, and that run isn't recorded.
- A program or `cwd` that is missing makes that run an `error`, and so does a program that fails, claude reporting an error, or agy giving no answer because an action was denied. The remaining runs still go ahead. A claude-code or codex run that is an error keeps its tokens if its log can be read, and a claude-code run also keeps the cost claude printed. One that is timed\_out keeps neither. †
- `prereq_sha256` is null without `prereq_files`. Otherwise it is the same for the same files in the same order, and changes when their content does.
- `inter_call_elapsed_s` is the seconds from the end of the same variant's previous run to the start of this one, and null for its first.

Functions, in `nn.operations.efficiency.ab_benchmark_run`:

- `load_ab_plan(path) -> ABPlan` and `parse_ab_plan(data, *, base_dir=None) -> ABPlan` check a plan from a file or a dict. The result has the fields above as attributes (except `prompt_file`), with lists as tuples. `prereq_files` are read by `run_ab_benchmark`, not here.
- `run_ab_benchmark(plan, *, output_jsonl, logs_dir, executor=None, log_readers=None, scorer=default_quality_scorer, window_overrides=None, base_dir=None, clock=time.monotonic) -> list[RunRecord]` runs a plan and returns the records it wrote, in order. It creates both directories. `base_dir` is where relative `prereq_files` paths start; pass the plan's directory, because the plan doesn't remember it. In parse\_ab\_plan and run\_ab\_benchmark, a base\_dir of None means the current directory. The other arguments replace parts of run\_ab\_benchmark, so that it can run without a real model:
  - `executor(variant, task, run_index, logs_dir, prereq_sha256) -> ExecutionOutcome` replaces running the harness. An exception from it, from a log reader or from the scorer stops the benchmark, except HarnessLogError from a log reader, which means an unreadable log.
  - `log_readers` maps a harness to a function called as reader(path), replacing that harness's log reader.
  - `scorer(task, response_text) -> RunQuality` replaces the quality rule. It is called only for `ok` runs.
  - `window_overrides` maps a model to its context window.
  - `clock() -> float` gives the seconds used for `inter_call_elapsed_s`.
- `ExecutionOutcome(status, started_at, wall_s, log_path=None, response_text="", error=None, cost_usd=None)`: `wall_s` and `cost_usd` go into the record. The reading comes from log\_path. An ok outcome without one becomes an error. A status other than ok needs an error text.
- `resolve_context_window(model, log_window, overrides=None) -> int` returns `log_window` if it is above 0, else the model's override, else the built-in window for the model. With none of these, or if it reaches an override of 0 or less, it raises `ABPlanError`. A built-in window also covers names that start with its model's name (`gemini-4-neon-high`). There are built-in windows for `claude-opus-5-6`, `claude-opus-5-5`, `claude-sonnet-5-6`, `claude-sonnet-5-5`, `claude-haiku-5-5`, `claude-fable-5-2`, `opus`, `sonnet`, `haiku`, `fable`, `gemini-4-neon`, `gemini-4-carbon`, `gemini-4-hydrogen`, `gpt-6.2-sol` and `gpt-6.2-astra`. The command has no way to add one.
- `run_ab_benchmark_cli(argv=None) -> int` is the command.

What it reads from each program. Each program gets its prompt on stdin and is run once per run. Other output fields are ignored. ID stands for the session's ID. A claude or codex run that prints no ID has no log.

- claude, run with -p --output-format json. Stdout is one JSON object: session\_id, result (the answer), total\_cost\_usd (one that isn't a number as section 2 defines it counts as missing), is\_error, and errors (list of strings).
- claude's log is any \~/.claude/projects/\*\*/ID.jsonl.
- claude's arguments: every call gets --model MODEL and --tools "" (no built-in tools). With tool\_mode none, it also gets --strict-mcp-config (no MCP servers) and no --allowedTools. With read\_only\_mcp, a run gets --allowedTools with mcp\_\_SERVER\_\_TOOL for each allowed\_mcp\_tools entry and no others, and --permission-mode dontAsk, and not --strict-mcp-config. No call ever gets --no-session-persistence, which would leave no log, or --dangerously-skip-permissions. With warm\_mode system\_prompt and text to give, a run also gets --system-prompt-file FILE, where FILE includes the text of each prereq file and then prefix\_text; stdin is then the prompt alone. FILE is temporary and is deleted when the run ends, so a fake claude must read it while it runs. stateless doesn't use --system-prompt-file.
- claude's error: is\_error true, a non-zero exit, or stdout that isn't a JSON object. When is\_error is true, the record's error includes result, or else errors, or else stderr.
- codex, run as codex exec --json with -m MODEL and, when effort isn't empty, -c model\_reasoning\_effort="EFFORT". Stdout is JSON lines: {"type": "thread.started", "thread\_id"} gives the ID, and each {"type": "item.completed", "item": {"type": "agent\_message", "text"}} is part of the answer. Lines that aren't JSON are skipped. A non-zero exit is an error. No cost is read, so cost\_usd is null.
- codex's log is any \~/.codex/sessions/\*\*/\*ID\*.jsonl.
- agy is run with --model MODEL and --settings JSON. In that JSON, permissions.deny includes mcp(\*) with tool\_mode none; with read\_only\_mcp, permissions.allow is mcp(SERVER/TOOL) for each allowed\_mcp\_tools entry and nothing else. agy gets one JSON line on stdin: {"event": "user", "message": {"content": PROMPT}}. Its stdout is the stream that section 3 describes; it is saved in the logs directory as the run's log, and agy is stopped as soon as it prints its result. The result's response is the answer. If the result's denied\_actions (a list) isn't empty and its response is blank, the run is an error. Its error then includes the action of each entry in denied\_actions. A status other than SUCCESS, or no result, is an error too: the record's error includes the result's error, or else the last lines of stderr, cut to 400 characters. cost\_usd is null.

## 5. efficiency\_report

`efficiency_report RUNS.jsonl [--later-calls N] [--json]`

N is how many later model calls are expected to re-read the context a run leaves behind: an integer, 0 or more, default 10.

| **Case** | **Exit** | **Stdout** |
| --- | --- | --- |
| The file has at least one record, even if every run failed | 0 | the report |
| The file is missing, can't be read, is empty or has a bad record, or N is negative | 2 | empty |

- Records with the same `variant` are one variant, even if their harness, model or tasks differ. Its `harness` and `model` are those of its first `ok` run, or of its first run if none is `ok`.
- Every figure except failed\_runs comes from ok runs only. Failed runs are counted and listed.
- **Tokens spent** by a run is `input_uncached` + `cache_write` + `cache_read` + `output` (never `reasoning`). Its **context-weighted cost**, in tokens, is tokens spent + `filled_end` × N.
- **Order, best first:** variants with an `ok` run; among those, variants with a quality score; then higher mean quality; then lower mean context-weighted cost; then the order in which they first appear in the file.
- Without `--json`, the report is a Markdown table with one row per variant in that order, then the failed runs with their errors. If no variant has a quality score, it says that the order is by cost alone.
- With `--json`, it is an object: `later_calls`; `failures` (the failed run records); and `variants`, in order, each with:
  - `variant`, `harness`, `model`, `ok_runs`, `failed_runs`
  - `quality_mean`, `quality_min`, `quality_max`: over the scored runs, null when there are none
  - `cost_usd_mean`: null unless every `ok` run has a cost
  - the means, each a field of the variant like the rest: tokens\_spent\_mean, `fresh_input_mean` (`input_uncached` + `cache_write`), `cache_read_mean`, `context_start_mean`, `context_end_mean`, `context_fraction_mean` (`filled_end` ÷ `window`), `context_growth_mean` (`filled_end` − `filled_start`), `wall_s_mean`, `context_weighted_cost_mean`
  - `context_peak_max` (largest `filled_peak`) and `compactions_total`
  - For a variant with no `ok` run, the quality and `cost_usd_mean` fields are null and the other numbers, except `failed_runs`, are 0.

Functions, in `nn.operations.efficiency.efficiency_report`:

- `summarize_variants(records: list[RunRecord], later_calls: int) -> list[VariantSummary]` returns the variants in that order, with the fields above as attributes.
- `run_efficiency_report_cli(argv=None) -> int` is the command.

## 6. skill\_mini\_agent\_doc\_use\_summary

Sums up how agents used `NN`'s skills, docs, subagents and mini-agents in a period, from the transcripts of Claude Code and the logs of mini-agents. A timer runs it every Monday on ned-box with --send.

- \*\*Options:\*\* --since YYYY-MM-DD is the first day, and --until YYYY-MM-DD the day after the last one, both UTC. Without --since, it is the last finished week, Monday to Sunday. Without --until, it is 7 days from --since. An --until that isn't after --since is a bad argument. --uses\_file FILE also writes each use to FILE, one JSON object per line. --send sends the main points to efficiency\_manager.
- \*\*Exit codes:\*\* 0 (summed\_up), 1 (not\_sent: the summary file is written, but efficiency\_manager surely didn't get the message), 2 (error; or send\_unknown: the file is written, but nobody can tell whether the message arrived, and the reason says to ask before sending it again). The one JSON object on stdout has output\_state, changed, since, until, uses (how many), summary\_file, reasons (a list of sentences, empty after summed\_up) and, if there are any, warnings (a list too).
- \*\*What a run changes:\*\* it writes \~/.local/state/NN\_logs/operations/skill\_mini\_agent\_doc\_uses/SINCE\_to\_UNTIL.json, replacing an older one, and FILE. If an older one of either file says the same, it is left as it is. changed on stdout is true if a file was written or a message may have been sent. The file doesn't hold output\_state, changed or reasons, but has the warnings. It never changes a transcript or a log, and it sends nothing without --send.
- \*\*What counts as one use:\*\* a call of the Skill tool, or a skill that the `user` typed as /NAME; one doc read by the Read tool, a Bash command (nn-gdocs read, cat, sed, head, tail, less, awk, git show) or an nn-gdocs MCP tool; one subagent; one line in a log of mini-agents. A call of the Skill tool counts only if the transcript also has the line with the skill's text, and a subagent only if it has a transcript of its own with at least one answer of a model that isn't copied from its parent; its tokens and price are those of its own answers, those of the advisor tool's requests in them included, and its time goes from the prompt of the first of them (the last line of type `user` before it) to the end of the last. at is the time of its first own answer. A transcript named agent-acompact-ID.jsonl is a compaction, not a subagent. A command that sends only its errors elsewhere, such as cat A.md 2\>/dev/null, is a read; one that sends the text to a file isn't, except nn-gdocs read, because the doc was needed, whoever reads the file. nn-gdocs doc\_version\_read isn't a read, because an old version isn't the page as it is now. A read that was refused (permissionDecision) isn't a read. A call that failed isn't a read. The same call in two transcripts, as after a resume, counts once, for the transcript that was changed longest ago.
- \*\*What is left out:\*\* worktrees for trials and tests, sessions that claude -p started, and the runs of agent\_eval\_run and pull\_request\_review\_replay.
- \*\*Loaded, not chosen:\*\* docs and skill texts that Claude Code loads at a start or after a compaction, and the list of all skills, are counted apart, under loaded\_doc and loaded\_skill. Each loading of the list is one use, of the name "(list of all skills)", and no use of the skills in it.
- \*\*summary\*\* in the file has one object for each of skill, loaded\_skill, doc, loaded\_doc, `mini_agent` and subagent, with an entry for each name, and no\_use\_found, which lists the skills, kinds of mini-agents and docs for which it found no use. It leaves out pictures, the docs in the Drive folders archived and temp, and titles that end in `__prompt` or `__instructions`, because programs load their exported text, which isn't a read of the doc. A doc that isn't in `NN`'s Drive folder, or that a command names only by a shell variable, is under one common name, and the message says how many such reads there were. Exceptions: a SKILL.md file is under "SKILL.md of NAME", and a CLAUDE.md in a home's .claude folder has a name of its own (CLAUDE.md, below).
- \*\*Each entry\*\* has uses, sessions, agents, tokens\_each, price, later\_price, median\_seconds, last\_use, used\_by, led\_by, turn\_started\_by and states. sessions and agents are numbers of different ones. median\_seconds is null if no use has a time. used\_by (the agents), led\_by, turn\_started\_by and states are each an object with the 5 most common values and how many uses have each; empty values are left out.
- \*\*led\_by\*\* says what last named the skill or doc in the same turn, before the use: `user`, message from an agent, launch text, program, hook, skill NAME, page TITLE, several pages, output of PROGRAM, or own choice if nothing in the turn did. What counts is what stood in the transcript when the agent made the call. So of two docs read in one answer, neither leads to the other. A name in Markdown, with a backslash before each \_, counts too. A mini-agent has program NAME. If its line doesn't name the program, that is "program ?" for a line in mini\_agent\_runs, and nothing for a line in the gate's logs. A subagent has no led\_by, turn\_started\_by or states. A skill that the `user` typed has typed by the `user`, and what was loaded without a choice has the one value "start or compaction". A new message from the `user`, an agent or a program begins a new turn, but one that arrives during a turn doesn't.
- \*\*Prices\*\* are dollars at list prices, also where `NN` pays a flat rate. price is for loading or running it. later\_price is for a text only: a cache read of it in each later request, until the session is compacted or ends. The tokens of a text are its characters divided by 4.
- \*\*Fakes:\*\* run\_use\_summary\_cli takes argv, home, checkout, gate\_logs (the folder of the `merge gate`'s review logs), run (the process runner, which gets the commands of nn-gdocs and send\_named\_agent\_message) and today.
- \*\*Needed outside:\*\* nn-agents.json with folder\_id, nn-gdocs signed in as claude, and the folder \~/.claude/projects. Without them it exits 2. The program looks for nn-gdocs before it calls run, so a test sets NN\_GDOCS\_BIN to a file that exists. A log that doesn't exist counts as empty.
- \*\*Where it is:\*\* run\_use\_summary\_cli is in nn.operations.efficiency.skill\_mini\_agent\_doc\_use\_summary.skill\_mini\_agent\_doc\_use\_summary. Its arguments, all optional: argv (list of strings), home (Path), checkout (Path), gate\_logs (Path), run (a function like subprocess.run) and today (date). It returns the exit code.
- \*\*Commands that run gets:\*\* (1) nn-gdocs --account claude list-folder FOLDER\_ID; the fake returns exit code 0 and on stdout {"output\_state": "ok", "files": \[{"id": "ID", "name": "TITLE"}\]}. (2) With --send only, send\_named\_agent\_message with --from use-summary --to efficiency\_manager, and the text on stdin. Exit code 0 means that it arrived, 1 that it surely didn't, and 2 that nobody can tell.
- \*\*Files under home:\*\* .config/nn-agents/nn-agents.json with {"folder\_id": "FOLDER\_ID"}. Transcripts in .claude/projects/FOLDER/SESSION.jsonl, where FOLDER is home's path with - for each /, then -NN-worktrees-AGENT with - for each \_ in AGENT; a subagent's in FOLDER/SESSION/subagents/, at any depth, as agent-ID.jsonl, with agent-ID.meta.json beside it, {"agentType": "TYPE"}. The Mac's copies are in .local/state/nn-agents/mac-transcripts/, in folders of the same kind. A transcript is read if it was changed since the first day. Mini-agents: .local/state/NN\_logs/agent\_systems/mini\_agent\_runs/DATE.jsonl, and .local/state/nn-agents/documentation-expert/asks.jsonl.
- \*\*checkout\*\* holds .agents/skills/NAME/SKILL.md for each skill, and somewhere under src/nn the files \*\_\_mini\_agent\_setup.json, each with a "kind". \*\*gate\_logs\*\* holds pull\_request\_mini\_agent\_review.jsonl and pull\_request\_review.jsonl. All of these logs may be missing.
- \*\*Fields read in a transcript:\*\* each line has type, timestamp (ISO, UTC), uuid and entrypoint. A call: {"type": "assistant", "message": {"id": "M1", "model": "claude-opus-5-6", "usage": {...}, "content": \[{"type": "tool\_use", "id": "T1", "name": "Skill", "input": {"skill": "merge"}}\]}}. A result: {"type": "`user`", "message": {"content": \[{"type": "tool\_result", "tool\_use\_id": "T1", "is\_error": false, "content": "TEXT"}\]}}. A skill's text: {"type": "`user`", "isMeta": true, "sourceToolUseID": "T1", "message": {"content": \[{"type": "text", "text": "Base directory for this skill: .../skills/merge\\n\\nTEXT"}\]}}. A skill that the `user` typed as /NAME has the same line for its text, but no sourceToolUseID and no call before it: {"type": "`user`", "isMeta": true, "uuid": "U1", "invokedSkill": {"name": "merge"}, "message": {"content": \[{"type": "text", "text": "Base directory for this skill: .../skills/merge\\n\\nTEXT"}\]}}. Its name is that in invokedSkill, or the folder's if the line has no invokedSkill. A doc read by an MCP tool: a call with "name": "mcp\_\_nn-gdocs\_\_gdocs\_read" and "input": {"doc\_id\_or\_url": "ID, URL or TITLE"}, and a result. A compaction: {"type": "system", "subtype": "compact\_boundary"}. A loaded doc: {"type": "attachment", "attachment": {"type": "file", "filename": "PATH.md", "content": {"file": {"content": "TEXT"}}}}. The list of skills: an attachment of type skill\_listing, with content.
- \*\*Fields read in the log of mini-agents:\*\* at, kind, cost\_usd, seconds, output\_state, program, session, started\_by, pack\_sha256, effort, model and the four token counts: input\_tokens, cache\_read\_input\_tokens, cache\_creation\_input\_tokens and output\_tokens. In the gate's logs: time or at, number, family (absent in the first file), usage (a Claude review has no usage: its four token counts stand on the line itself, named as in the log of mini-agents), cost\_usd, wall\_s, verdict, output\_state or mini\_agent\_output\_state, and tool. A Claude review without a verdict has the state in mini\_agent\_output\_state, or the state "unusable answer" if mini\_agent\_output\_state is "answered". In asks.jsonl: time, asker, cost\_usd, seconds, output\_state and context\_tokens, which counts as its tokens. Where a log has no token counts, tokens\_each is 0, and the message says tokens unknown.
- \*\*How it knows what to leave out:\*\* a transcript whose agent's name contains trial, tmp, temp, zz, drill, pilot or test-, such as nn-create-trial. The name is AGENT with \_ for each -, if it ends in -manager, -expert, -tester or -coder; so efficiency\_test\_manager and test\_systems\_manager have no test- in their names and count, like all named agents; a transcript whose first entrypoint is sdk-cli; a line in the log of mini-agents whose program ends in agent\_eval\_run or pull\_request\_review\_replay; a line whose kind begins with tool-message-, unless a systemd service started it, because agents run those only to try a prompt out.
- \*\*Lines that can't be read,\*\* such as one that a session is still writing, are skipped. unreadable\_lines, on stdout and in the file, counts those in transcripts.
- \*\*A line of --uses\_file\*\* has kind (skill, doc, subagent or `mini_agent`), name, id, at, agent, session, branch, in\_subagent, chosen (false for what was loaded without a choice), turn\_started\_by, led\_by, version (the first 12 characters of the sha256 of a skill's text or a mini-agent's `context pack`, and empty for all others: docs, subagents, skill texts loaded without a choice, and mini-agents of the other logs), model, effort, tokens, price, later\_price, seconds and state. id only tells the uses in one file apart: what it is made of can change. model is empty for what was loaded without a choice.
- \*\*Not covered:\*\* sessions of codex and agy, and mini-agents that ran before their log began; a warning on stdout names the day on which it began. So no\_use\_found isn't proof that nobody used something.
- \*\*Names of mini-agents from the other logs:\*\* code-review by claude, code-review by gpt and code-review by gemini, by the line's family (claude if it has none); a line with the family claude in pull\_request\_review.jsonl is left out, because the other log has it. In that log, a line of family gpt may also have find\_model, find\_usage and candidates (see List prices). A line of asks.jsonl is documentation\_expert.
- \*\*Numbers of an entry:\*\* price and later\_price are sums over all uses, rounded to 2 decimals. tokens\_each is the mean of the uses' tokens, rounded down. The tokens of a use are, for a text, its characters divided by 4, rounded down; for a subagent or a mini-agent, input, cache read, cache write and output added up. gpt's input\_tokens includes its cached ones, which therefore don't count twice; gemini's doesn't, so its cache\_read\_tokens are added.
- \*\*List prices:\*\* price\_turn(MODEL, USAGE) in nn.common.claude\_api\_price\_\_common gives the price of a Claude request, and a test may call it. A text's price is price\_turn(MODEL, {"cache\_creation\_input\_tokens": TOKENS}), which is a cache write for one hour; each later request adds price\_turn(MODEL, {"cache\_read\_input\_tokens": TOKENS}) to later\_price. MODEL is that of the request that made the call, or of the session's first request for what was loaded without a call. Per million tokens, gpt costs $8 for input, $0.40 for cached input and $40 for output, and gemini $3, $0.15 and $15; a line with the family gpt or gemini is always priced from these, whatever its cost\_usd. The one exception: if find\_model is gpt-6.2-sol, the tokens in find\_usage, which are part of usage, cost $2, $0.10 and $10. The model of such a line is given as both names (find\_model, model), or as find\_model alone if candidates is missing or null. A mini-agent of the other logs has the cost\_usd of its line.
- \*\*What a text's price covers:\*\* only the text, not the request that called for it. The request right after the text writes it to the cache: that is price. The one after that is the first later request. With 3 requests after the text and no compaction, later\_price has 2 cache reads.
- \*\*Order:\*\* in the file and in the message, each kind's entries stand dearest first, by price + later\_price.
- \*\*The message of --send\*\* has the period, the path of the summary file, and for each kind with uses its dearest entries, at most 12, each with its name, uses, agents, tokens, both prices and up to 3 values of led\_by. Then come at most 12 names of each kind without a use found, with the number of doc reads that couldn't be named, and every warning.
- \*\*Who starts a turn:\*\* a line of type `user` that holds no tool\_result and isn't isMeta, except that a message from an agent has isMeta and counts. A line with isCompactSummary, which Claude Code writes at a compaction, begins no turn and names nothing. With "origin": {"kind": "human"} it is from the `user`, with "origin": {"kind": "peer"} from an agent (but if its text begins with \<agent-message, or with a line that begins Another Claude session sent a message, ends with a colon and has \<agent-message below it, it is the report of a subagent, and then turn\_started\_by, and led\_by for what it names, are program), and with any other origin or none from a program. One exception: a slash command without an origin, a text that begins with \<command-name\> or \<command-message\> and has \<command-args\>, is from the `user`, and its text is what stands in \<command-args\>. A text that begins with Start up as NAME. and has the origin human is the launch text. An empty string stands for a use before the first turn.
- \*\*What names a skill or doc:\*\* for a skill, one of NAME skill, /NAME, skill NAME or skill, NAME; the bare word doesn't count, so "use merge" names nothing. For a doc, its title as a whole word.
- \*\*A refused read:\*\* the line of type `user` that holds the call's tool\_result has, beside message, "permissionDecision": {"decision": "deny"}. Any decision but accept is a refusal. A result of an MCP tool whose output\_state isn't ok is a refusal too.
- \*\*A copied request:\*\* in the transcript of a forked subagent, an assistant line with the same message id as one in another transcript that was read before it. Sessions are read before subagents, so a request in both counts for the session.
- \*\*Pictures and retired docs in nn-gdocs list-folder:\*\* each file also has "mimeType", such as application/vnd.google-apps.document or image/png, and "folder", the path in `NN`'s Drive folder, such as "archived" or "agent\_systems/docs". A mimeType that begins with image/, a folder whose first part is archived or temp, or a name that begins with trial\_, `NN` Test or \[EXP COPY\], leaves the file out. Both fields may be missing.
- \*\*A message that arrives during a turn\*\* is a line {"type": "attachment", "attachment": {"type": "queued\_command", "prompt": "TEXT", "origin": {"kind": "peer"}}}. It begins no turn, but what it names counts as named by its writer.
- \*\*Runs that a timer started:\*\* a line in the log of mini-agents whose started\_by ends in .service or .scope has no agent; that name then stands in turn\_started\_by.
- \*\*CLAUDE.md:\*\* a path that ends in /.claude/CLAUDE.md is, if it begins with the Mac's folder of users, the doc mac\_claude\_\_instructions (Drive only), and if it begins with Linux's home folder, ned\_box\_claude\_\_instructions (Drive only).

## 7. efficiency\_issue\_report

Finds what costs much or fails often in the logs of each finished day (UTC), and reports each such issue to efficiency\_manager when it is new, and again only when it comes back after it was fixed or gets clearly worse. Once a week it also lists all open issues. It keeps the issues in a list with a state. A timer runs it each morning on ned-box with --send.

- \*\*Options:\*\* without any, it checks each finished day that isn't checked yet, prints the result with the message that it would send, and saves and sends nothing. --send sends the message, if there is one, and saves the list. --set ISSUE STATE changes the state of one issue and checks no day; --reason TEXT goes with it. Bad arguments are a STATE that isn't in the list below, --reason without --set, --send with --set, and --set ISSUE in\_work or --set ISSUE accepted without --reason or with an empty one.
- \*\*Exit codes:\*\* 0 (checked, nothing\_due or set), 1 (not\_sent: efficiency\_manager surely didn't get the message; or unknown\_issue: --set names no issue in the list), 2 (error, or send\_unknown: nobody can tell whether the message arrived). The one JSON object on stdout has output\_state, changed, reasons, days (the days checked), reported (the names of the issues that are new, came back or got clearly worse) and message (its text, or empty; absent after nothing\_due, --set and an error).
- \*\*What a run changes:\*\* only \~/.local/state/efficiency\_issue\_report/issues.json, and only with --send or --set. After not\_sent or error the file is as before, so the next run checks the same days again; if there is no file, a run with --send first writes one without issues, whose checked\_until is yesterday, so that this day stays due if the run fails; changed is then true. If --set gives an issue the state and reason that it has already, nothing is written, set\_at stays, and changed is false. After send\_unknown the days count as checked, and the message as sent. It never changes a log or a transcript.
- \*\*The file\*\* has checked\_until (the day after the last one checked) and issues, an object by the issue's name. Each issue has state, reason, set\_at (when --set was last used, or empty), first\_day, last\_day (the last day on which it was over the limit), noted and noted\_total (the figure and the day's total when it was last reported), latest and latest\_total (those of last\_day) and what (a sentence with the number of runs or uses, the total and the figure of last\_day). If there is no file, it checks only yesterday.
- \*\*The name of an issue\*\* is its check, a slash and what it is about, such as fails/nn-gdocs or price/doc/tools\_\_contract.
- \*\*The checks,\*\* each for one day:

\- fails/PROGRAM: at least 5 runs ended with exit code 2 or more and they are at least 5% of its runs, or at least 50 runs did, whatever their share. The figure is the share of its runs that ended so, from 0 to 1, and the total the number of runs that ended so.

\- cpu/PROGRAM: it took at least 1 hour of CPU time in all, with the programs that it started. The figure is the mean CPU seconds of its runs that day, and the total the sum.

\- price/KIND/NAME: the uses that skill\_mini\_agent\_doc\_use\_summary counts cost at least $10 in all by their price, without later\_price. KIND is one of the six in section 6. The figure is the mean dollars of the uses that day, and the total the sum.

- \*\*What the checks leave out:\*\* the two common names of the price check that stand for many unrelated things, docs that couldn't be named (chosen or loaded) and subagents of unknown type; and the runs that program\_run\_summary leaves out (tools\_\_contract (Drive only), section 15). A run counts for the day on which it began, but if it hasn't ended by the time of the check, it has no exit code and no CPU time.
- \*\*States:\*\* new (reported, and nobody works on it), in\_work (the reason names the row in agent\_tasks\_\_list (Drive only)), fixed, and accepted (it stays as it is, for the reason given).
- \*\*What is reported:\*\* an issue that isn't in the list, which becomes new; one that is fixed and is over its limit on a day after that of set\_at, which becomes new again; and one in any other state whose figure is at least 1.5 times noted, or whose total is at least 3 times noted\_total, which keeps its state. noted and noted\_total then become the new ones. If several days are checked, the last day on which the issue was over the limit counts.
- \*\*Once a week\*\* the message has, beside what is reported, every issue that is new or in\_work, and those that were set to fixed in the last 7 days. It comes with the first check since Monday (UTC) began, which is when checked\_until is before that Monday, or yesterday is if there is no file. An empty list is done for the week. For each it gives the state, the reason, what, and the days since it was last over the limit.
- \*\*Nothing to say:\*\* if nothing is reported, and the weekly list isn't due or is empty, it sends nothing, and the state is checked. If every finished day has been checked, it is nothing\_due and also sends nothing.
- \*\*The message\*\* gives for each issue its name, state and what, and names --set, for what to do next.
- \*\*Fakes:\*\* run\_efficiency\_issue\_report\_cli in nn.operations.efficiency.efficiency\_issue\_report takes argv, home, checkout, gate\_logs, run and today, as run\_use\_summary\_cli does (section 6), and returns the exit code. The commands that run gets are the same too, but the message comes --from efficiency-issue-report. Every date comes from today, if it is given: set\_at (then midnight UTC of that day), the last 7 days of fixed issues, the Monday of the weekly list and the days since an issue was last over the limit.
- \*\*Files under home:\*\* those of section 6, and the log of program runs, .local/state/NN\_logs/tools/program\_runs/, as DATE.jsonl or, for a week that is over, week\_MONDAY.jsonl.gz (tools\_\_contract (Drive only), section 15). If a week has both, only week\_MONDAY.jsonl.gz counts, because the daily files are then left over from it. If the log of program runs has nothing of a day, that is an error, because otherwise a broken log would look like a day without failures.
