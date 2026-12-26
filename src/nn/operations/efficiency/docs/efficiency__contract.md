Parent: [efficiency\_\_AA](../efficiency__AA.md) · Exports To: src/nn/operations/efficiency/docs/efficiency\_\_contract.md · Owner: efficiency\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T04:56Z · #last\_fast\_review: 2026-12-25T05:42Z · #last\_full\_review: 2026-12-25T05:42Z

Covers: src/nn/operations/efficiency/ and its daily\_spend\_cap/

---

This is everything the efficiency subsystem promises to its callers. Anything not listed here, including exact message wording, may change without notice. If a promise is unclear or missing, ask efficiency\_manager.

The subsystem has three commands and the functions behind them:

| **Command (`uv run python -m nn.operations.efficiency.<name>`)** | **What it is for** |
| --- | --- |
| `daily_spend_cap` | Refuses a run that would take its job's 24-hour spend over a cap, to stop runaway loops |
| `ab_benchmark_run` | Runs the same tasks under several variants (harness, model, settings) and records tokens, context, cost and quality |
| `efficiency_report` | Ranks the variants in a file of recorded runs |

A harness (`agent_binary` in [NN\_glossary](../../../PIA/glossaries/docs/NN_glossary.md)) is the program that runs a model: `claude-code` (program `claude`), `codex` or `agy`.

For all three commands:

- **Exit 2** means the command could not do its job. Stderr then says why, with no Python traceback.
- A bad argument is one that is wrong before any file is opened, such as a blank job or a negative number. It exits 2 with nothing on stdout, and the `..._cli` function raises `SystemExit(2)`. `--help` raises `SystemExit(0)`. Every other result, including a missing or bad file, is returned as an int.
- Unknown fields in a plan, a run record, a log or a ledger line are ignored.

## 1. daily\_spend\_cap

`daily_spend_cap JOB COST_USD [--cap-usd USD]`

Call it before each run, with the run's estimated cost. The default cap is 100. Costs and caps are finite numbers, 0 or more. JOB must not be blank.

| **Case** | **Exit** | **`output_state`** | **Is the run recorded?** | **Stderr** |
| --- | --- | --- | --- | --- |
| Total is at or under the cap | 0 | `recorded` | yes | empty |
| Total is over the cap | 1 | `over_cap` | no | one line: the reason |
| Ledger is invalid, or can't be read or written | 2 | `error` | no | one line: the reason |
| Bad argument | 2 | (no JSON) | no | usage and the reason |

- The **total** is this run's cost plus the recorded costs of the same job in the last 24 hours. A run recorded exactly 24 hours ago, or with a time in the future, doesn't count. Other jobs never count.
- Stdout is one JSON object: `output_state`, `reasons` (list of strings, empty when recorded) and `warnings` (always empty). Exits 0 and 1 also have `total_usd` and `cap_usd`, as decimal strings; `total_usd` includes this run even when it is refused. Compare them as numbers: "1" and "1.00" are equal. An over\_cap reason holds the job, the total and the cap, the words "Skip this run and message agent\_systems\_manager", and, always, a full command for callers that don't have Claude Code's SendMessage tool: the COMMAND constant of nn.agent\_systems.named\_agents.send\_named\_agent\_message, then --from YOUR-NAME --to agent\_systems\_manager and the message in quotes. The suggested message is in quotes in both places, first right after "message agent\_systems\_manager:" and again at the end of the full command. It is the same in both, and itself holds the job, the total and the cap.
- Amounts are added as decimals, so 0.1 + 0.2 is within a cap of 0.3. An amount may have any number of digits, but each sum is rounded to 28 significant digits (half to even), and it is the rounded total that is compared with the cap.
- Calls made at the same moment, from any number of processes, can't together pass the cap, if they use the same ledger and cap.
- **Ledger:** `~/.local/state/nn-agents/spend/runs.jsonl`, created when missing. Each recorded run adds one line, a JSON object with `job` (string), `timestamp` (Unix seconds) and `cost_usd` (decimal string). The command never changes existing lines.
- Every line must hold those three fields and end with a newline: job a non-blank string, timestamp any finite JSON number (negative is allowed), cost\_usd a string holding a valid amount. A blank line is invalid. If any line is invalid, for any job, every call exits 2 and the reason gives the file and line number, until a person or agent repairs the file.

Functions, in `nn.operations.efficiency.daily_spend_cap.daily_spend_cap`:

- `reserve_daily_spend(job, cost_usd, cap_usd=Decimal(100), *, ledger_dir=None, now=None) -> dict` does the same and returns the same object for `recorded` and `over_cap`. `cost_usd` and `cap_usd` are `Decimal`. `ledger_dir` replaces the ledger's directory, and `now` (Unix seconds) replaces the clock. It raises `ValueError` for a bad argument or an invalid ledger, and `OSError` when the ledger can't be read or written.
- `run_daily_spend_cap_cli(argv=None, *, ledger_dir=None) -> int` is the command.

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

A count is an integer, 0 or more. A number is a finite int or float, 0 or more; an int too large for a float is a bad value. true and false are neither. Optional fields may be null or absent, except as said below; all others are required.

Also: `context.window` is above 0; `filled_peak` is at least `filled_start` and `filled_end`; `error` is null, absent or `""` when `status` is `ok`, and non-empty text otherwise.

- `parse_run_record(data: dict) -> RunRecord` checks all of the above. It raises `RunRecordError` (a `ValueError`) naming the field. The result has these fields as attributes, and `to_json()` returns a dict that parses back to an equal record.
- `read_run_records(path)` yields the records in order and skips blank lines. At a bad line it raises `RunRecordError` with the file and line number, after yielding the records before it. A file that is missing or can't be read raises OSError. Both are raised while iterating, not at the call.
- `write_run_records(path, records)` appends the records, creating the file but not its directory (then it raises `OSError`).

`RunTokens` has the fields of `tokens`, `RunContext` those of `context`, and `RunQuality(measure, value)` those of `quality`.

## 3. Log readers

Each reads one session's log and returns a `HarnessLogReading` (in `run_record__common`, built with every attribute below as a keyword):

- `claude_log_read.read_claude_log(path, since=None)`
- `codex_log_read.read_codex_log(path, since=None)`
- `agy_log_read.read_agy_log(path, since=None, *, started_at="")`

| **Attribute** | **Meaning** |
| --- | --- |
| `harness`, `model`, `source_log` | the harness's name, the model of the last call in the main session that names one (if none does: for codex see below, for claude an empty string; agy requires one), the path as a string |
| `started_at`, `wall_s` | the time of the first counted record that has one, whatever its kind, and the seconds from it to the time of the last counted record that has one, in file order. For agy's stream, see below |
| `calls` | model calls in the main session |
| `tokens` | a RunTokens of everything spent; for reasoning, see below |
| `filled_start`, `filled_end`, `filled_peak` | context (all input tokens, cached or not) of the first call, the last call and the largest call |
| `compactions` | how many times the context was compacted |
| `window` | the context window, or `None` when the log doesn't report it |

- `since` (ISO 8601 with a time zone) counts only records at or after that time and ignores records with no time. Without since, every record counts, with or without a time, but the log must have at least one time (except agy's stream, which has none). If since isn't valid ISO 8601 or has no time zone, they raise ValueError, and not HarnessLogError.
- They raise `HarnessLogError` (a `ValueError`) naming the file when it can't be read, a line isn't a JSON object, a time they need isn't valid (the first and last counted ones and, with since, every one), the last time is earlier than the first, or no counted record reports usage. For a line that isn't a JSON object, the message also gives the line number. Blank lines are skipped.

A log holds one JSON object per line. The lists below give the records that each reader uses. Any record not listed counts only for started\_at and wall\_s. A usage number must be an integer, 0 or more; anything else (negative, a fraction, text, true) raises HarnessLogError. For claude a missing or null one counts as 0; for codex the rules below say when it does; for agy it raises HarnessLogError too. A missing or null reasoning number is the exception, because reasoning numbers are optional everywhere; one that is present but not an integer of 0 or more still raises HarnessLogError. When some are missing or null, claude adds up the calls that have one, and gives None if none does; codex gives None unless every last\_token\_usage and total\_token\_usage it counts has one; agy's stream adds them up if every call has one, and otherwise gives the one in the result record's usage, or None.

**claude** (`timestamp` on each record; `window` is always `None`)

- A call: `{"type": "assistant", "requestId", "isSidechain", "message": {"id", "model", "usage": {"input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens", "output_tokens_details": {"thinking_tokens"}}}}`. These map to `input_uncached`, `cache_write`, `cache_read`, `output` and `reasoning`.
- Records with the same `message.id` and `requestId` are one call, and the last one counts. Messages whose model is \<synthetic\> (Claude Code's placeholder after an API error) are not calls.
- A call with isSidechain true (a subagent) counts in tokens only, not in calls, model or context. A session with only such calls, wherever they are, raises HarnessLogError. Calls in the session's subagent files also count in tokens only, even without isSidechain. Those files are any agent-\*.jsonl at any depth in ID/subagents/, beside ID.jsonl. A call there with the same message.id and requestId as one in ID.jsonl is never counted, even if the one in ID.jsonl is before since. Nothing else in those files counts (not compactions, started\_at or wall\_s). since applies to them, and one that can't be read raises HarnessLogError naming it.
- A compaction: `{"type": "system", "subtype": "compact_boundary"}`.

**codex** (`timestamp` on each record)

- Usage: `{"type": "event_msg", "payload": {"type": "token_count", "info": {"last_token_usage", "total_token_usage", "model_context_window"}}}`. Both usages hold `input_tokens` (which includes cached), `cached_input_tokens`, `cache_write_input_tokens`, `output_tokens` and `reasoning_output_tokens`. A record whose info is null, missing or empty is skipped, and an info that lacks either usage raises HarnessLogError. Below, a usage record is a token\_count record that neither this rule nor since leaves out, and a counted usage is either of its two usages.
- `tokens` is the last total, less what the session had spent before (the first counted total minus its own last\_token\_usage). Reasoning aside, every counted usage must have the same set of fields (their values may differ): a field that only some have raises HarnessLogError, and one that none has counts as 0. A null field counts as missing. A total raises HarnessLogError too when it is below the previous counted total, below its own last\_token\_usage, or below what the session had spent before plus its own last\_token\_usage; for reasoning, only if every counted usage so far reports it. A usage record whose two usages both repeat the previous usage record's is accepted and adds nothing to tokens. The first usage record always adds its own last\_token\_usage, even if it repeats a record from before since. input\_uncached is input\_tokens less the cached and cache-write tokens. filled\_start, filled\_end and filled\_peak are the first, last and largest last\_token\_usage.input\_tokens of the usage records, however many calls there are. window is the last model\_context\_window in a usage record that isn't missing, null or 0.
- A call: `{"type": "token_usage_record", "payload": {"model"}}`. With none, calls is the number of usage records.
- The model, when no call names it, is that of the first {"type": "turn\_context", "payload": {"model"}} that names one, or else an empty string.
- A compaction: `{"type": "compacted"}`.

**agy** (`cache_write` is always 0 and `window` always `None`; `input_tokens` excludes cached). It reads two formats, and a file that mixes them raises `HarnessLogError`:

- Transcript, with created\_at on each record; one that isn't text counts as missing. A call: `{"type": "PLANNER_RESPONSE", "model", "input_tokens", "cache_read_tokens", "output_tokens"}`. Every call must have a model, as well as the three numbers. A compaction: `{"type": "CHECKPOINT"}`. `reasoning` is `None`.
- Stream, which has no times: every record counts, whatever since is (though a bad since still raises ValueError), started\_at is the argument, and compactions is always 0.
  - The model, required: `{"event": "init", "init": {"model"}}`, or else result.model in the result record below.
  - A call: `{"event": "step_update", "step_update": {"step_type": "agent_response", "state": "DONE", "usage"}}`, where `usage` holds `input_tokens`, `cache_read_tokens`, `output_tokens` and optional `thinking_tokens`.
  - The end, required: `{"event": "result", "result": {"status", "duration_seconds", "num_turns", "usage", "error"}}`. duration\_seconds and usage are required, usage has the same fields as a call's, and wall\_s is duration\_seconds to 3 decimals. A duration\_seconds that isn't a number as section 2 defines it raises HarnessLogError. A missing `result`, or a `status` other than `SUCCESS`, raises `HarnessLogError`. With call records, tokens adds up their usage, except for reasoning as said above. With none, calls is num\_turns (default 1), tokens is the result's `usage`, and all three context values are its `input_tokens` + `cache_read_tokens`.

## 4. ab\_benchmark\_run

`ab_benchmark_run --plan PLAN.json --output RUNS.jsonl [--logs-dir DIR]`

It really runs `claude`, `codex` or `agy`, found on PATH, and spends money. It doesn't call daily\_spend\_cap: a caller that wants a cap calls that first. Promises marked † are about how those programs are run, so checking them needs a live run or a fake program built from "What it reads from each program", below. `--logs-dir` defaults to `logs` beside the output file. Only agy's raw logs are written there, each to a new file; claude and codex keep their own logs, as described below. Raw logs already there are never overwritten.

| **Case** | **Exit** | **Stdout** |
| --- | --- | --- |
| Every run is `ok` | 0 | JSON object: `plan` (its name), `total_runs`, `ok_runs`, `output` (path) |
| All runs finished, and some are not `ok` | 1 | the same |
| The plan, or a file it names, can't be read or is invalid | 2 | empty |
| The output or logs can't be written, or a run's context window can't be found (see Runs) | 2, at that point; runs already recorded are kept | empty |

**Plan.** A JSON object. true and false are never accepted as numbers. A bad value, or a file that can't be read, raises `ABPlanError` (a `ValueError`) naming the field or file. Relative prompt\_file and prereq\_files paths start from the plan's directory. Fields with a default may be left out, and so may expected\_substring, prefix\_text, prereq\_files and allowed\_mcp\_tools.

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
| `variants[].warm_mode` | how it gets that text. `stateless` (default): in the prompt. `system_prompt`: as the system prompt (claude-code only). fork: in a base session that each run forks (claude-code and codex only). Each variant has one base session, made at its first run. If making it fails, that run fails and the variant's next run tries again. The base session's own tokens and cost are in no record, except the cost of a claude-code one that fails. One of these three modes that the harness doesn't support, or any of them with no text to give, acts as stateless † |
| `variants[].cwd` | absolute path of the directory to run in. The default is one git repo, in the system's temporary directory, that all runs share and the benchmark never clears, so name a fresh directory when isolation matters † |
| `variants[].timeout_s` | finite number above 0, default 180. An int too large for a float raises ABPlanError. Any other value above 1,000,000 (about 11 days) counts as 1,000,000. A longer run is stopped, with status `timed_out`. Making a `fork` base session has its own limit of the same length, and one that runs over makes the run an error on claude-code and timed\_out on codex † |
| `variants[].tool_mode` | For claude-code and agy only: codex keeps whatever tools its own settings give it. none (default): no MCP tools. read\_only\_mcp: allows the MCP tools in `allowed_mcp_tools`; nothing checks that they are read-only. It is not a sandbox: on claude-code, tools the user's own settings already allow stay allowed, and with none, agy can still read files and search the web † |
| `variants[].allowed_mcp_tools` | list of `<server>/<tool>`, no `*`; must be non-empty for `read_only_mcp` |

**Runs.** Every variant runs every task `runs_per_cell` times. The plan and all its files are checked before the first run. So is the length of each agy prompt, counting the text the model gets before it: over 190,000 bytes in UTF-8, run\_ab\_benchmark raises ABPlanError naming the variant and the task, because agy silently cuts a message at about 192,000 bytes. With a caller's own executor there is no such limit. Don't change `prereq_files` until the last one ends.

- grouped finishes one variant before the next, in plan order; within a variant, it runs every task once for run\_index 1, then every task for run\_index 2, and so on. interleaved takes run\_index 1 first, and for each task in turn runs all the variants in a shuffled order, then does the same for run\_index 2, and so on; the same seed gives the same order.
- Each run appends one valid run record to the output file as soon as it ends, so stopping early loses no finished run. Existing lines are kept. A failed run is recorded too, and the rest still run. The exceptions stop the benchmark, and the run in progress is then not recorded: a context window that can't be found (below), an output or log file that can't be written, and an exception or an invalid value from a function that the caller passed in.
- `run_index` starts at 1. `quality.value` is 1 if the answer contains `expected_substring` exactly (case matters) and 0 if not. For codex the answer is all the agent's messages, joined by newlines. quality.value is null when there is no expected\_substring or the run is not ok. quality.measure is the task's quality\_measure, unless a caller's own scorer sets another.
- `tokens`, `context`, `turns` (the reading's `calls`), `model` and `started_at` come from the reading of the harness's log, never from what the agent says. If the log has no model or start time, the plan's model and the outcome's start time are used.
- An `ok` run whose log is missing or unreadable becomes an `error`, except that a claude-code run of one turn with no log file uses the usage claude itself printed, if that is valid; a `timed_out` run stays `timed_out`. Without a reading, tokens, context and `turns` are 0, except `context.window`.
- context.window comes from resolve\_context\_window, below, given the record's model: the log's, or the plan's if the log names none. If it can't tell, `ABPlanError` stops the benchmark, and that run isn't recorded.
- A program or `cwd` that is missing makes that run an `error`, and so does a program that fails, claude reporting an error, or agy giving no answer because an action was denied. The remaining runs still go ahead. A claude-code run that isn't ok, timed\_out included, keeps the cost claude reported before it ended (unless it is a fork that printed its base's ID), and its tokens if its log can be read; if making its base session failed, it keeps only the cost. †
- `prereq_sha256` is null without `prereq_files`. Otherwise it is the same for the same files in the same order, and changes when their content does.
- `inter_call_elapsed_s` is the seconds from the end of the same variant's previous run to the start of this one, and null for its first.

Functions, in `nn.operations.efficiency.ab_benchmark_run`:

- `load_ab_plan(path) -> ABPlan` and `parse_ab_plan(data, *, base_dir=None) -> ABPlan` check a plan from a file or a dict. The result has the fields above as attributes (except `prompt_file`), with lists as tuples. `prereq_files` are read by `run_ab_benchmark`, not here.
- `run_ab_benchmark(plan, *, output_jsonl, logs_dir, executor=None, log_readers=None, scorer=default_quality_scorer, window_overrides=None, base_dir=None, clock=time.monotonic) -> list[RunRecord]` runs a plan and returns the records it wrote, in order. It creates both directories. `base_dir` is where relative `prereq_files` paths start; pass the plan's directory, because the plan doesn't remember it. In parse\_ab\_plan and run\_ab\_benchmark, a base\_dir of None means the current directory. The other arguments replace parts of run\_ab\_benchmark, so that it can run without a real model:
  - `executor(variant, task, run_index, logs_dir, prereq_sha256) -> ExecutionOutcome` replaces running the harness. An exception from it, from a log reader or from the scorer stops the benchmark, except HarnessLogError from a log reader, which means an unreadable log.
  - `log_readers` maps a harness to a function called as `reader(path, since=...)`, replacing that harness's log reader. `since` is the outcome's `started_at` for a claude-code outcome with a `parent_session_id` (a fork), and otherwise `None`.
  - `scorer(task, response_text) -> RunQuality` replaces the quality rule. It is called only for `ok` runs.
  - `window_overrides` maps a model to its context window.
  - `clock() -> float` gives the seconds used for `inter_call_elapsed_s`.
- `ExecutionOutcome(status, started_at, wall_s, log_path=None, response_text="", error=None, cost_usd=None, session_id=None, parent_session_id=None, fallback_reading=None)`: `wall_s` and `cost_usd` go into the record. The reading comes from `log_path`, or from `fallback_reading` (a `HarnessLogReading`) when `log_path` is `None`. An `ok` outcome with neither becomes an `error`. If the status isn't ok and error is empty, the record's error says that no reason was given. session\_id is not used in the record.
- `resolve_context_window(model, log_window, overrides=None) -> int` returns `log_window` if it is above 0, else the model's override, else the built-in window for the model. With none of these, or if it reaches an override of 0 or less, it raises `ABPlanError`. A built-in window also covers names that start with its model's name (`gemini-4-neon-high`). There are built-in windows for `claude-opus-5-6`, `claude-opus-5-5`, `claude-sonnet-5-6`, `claude-sonnet-5-5`, `claude-haiku-5-5`, `claude-fable-5-2`, `opus`, `sonnet`, `haiku`, `fable`, `gemini-4-neon`, `gemini-4-carbon`, `gemini-4-hydrogen`, `gpt-6.2-sol` and `gpt-6.2-astra`. The command has no way to add one.
- `run_ab_benchmark_cli(argv=None) -> int` is the command.

What it reads from each program. Each program gets its prompt on stdin and is run once per run, plus once to make each fork base session. Other output fields are ignored. ID stands for the session's ID. A run that prints no ID has no log, and a fork base session that prints none fails.

- claude, run with -p --output-format json. Stdout is one JSON object: session\_id, result (the answer), num\_turns, total\_cost\_usd, usage (the fields of a claude log's usage), is\_error, and errors (list of strings).
- claude's log is any \~/.claude/projects/\*\*/ID.jsonl. With no such file, a run that prints a num\_turns of 1 uses usage instead (a missing or null num\_turns doesn't count as 1), and its source\_log is claude-cli-json.
- claude's arguments: every call gets --model MODEL and --tools "" (no built-in tools). With tool\_mode none, it also gets --strict-mcp-config (no MCP servers) and no --allowedTools. With read\_only\_mcp, a run gets --allowedTools with mcp\_\_SERVER\_\_TOOL for each allowed\_mcp\_tools entry and no others, and --permission-mode dontAsk, and not --strict-mcp-config; its fork base session is made as with none. No call ever gets --no-session-persistence, which would leave no log, or --dangerously-skip-permissions. With warm\_mode system\_prompt and text to give, a run also gets --system-prompt-file FILE, where FILE includes the text of each prereq file and then prefix\_text; stdin is then the prompt alone. FILE is temporary and is deleted when the run ends, so a fake claude must read it while it runs. No other mode uses --system-prompt-file.
- claude's error: is\_error true, a non-zero exit, or stdout that isn't a JSON object. When is\_error is true, the record's error includes result, or else errors, or else stderr.
- claude's fork: the base session is made by a run without --resume, and each fork is run with --resume BASE\_ID --fork-session. A fork that prints BASE\_ID as its own session\_id is an error. Only log records from the fork's start onward count. A total\_cost\_usd that isn't a number as section 2 defines it counts as missing. total\_cost\_usd is taken to include the base session's, so the record's cost\_usd is the fork's minus the base's, or null if either is missing. If the fork's is smaller than the base's, it is recorded as it is.
- codex, run as codex exec --json with -m MODEL and, when effort isn't empty, -c model\_reasoning\_effort="EFFORT". Stdout is JSON lines: {"type": "thread.started", "thread\_id"} gives the ID, and each {"type": "item.completed", "item": {"type": "agent\_message", "text"}} is part of the answer. Lines that aren't JSON are skipped. A non-zero exit is an error. No cost is read, so cost\_usd is null.
- codex's log is any \~/.codex/sessions/\*\*/\*ID\*.jsonl.
- codex's fork is run as codex exec fork BASE\_ID, with the same arguments. It must print a thread\_id other than BASE\_ID, and its log must hold {"type": "session\_meta", "payload": {"forked\_from\_id": BASE\_ID}}, or it is an error.
- agy is run with --model MODEL and --settings JSON. In that JSON, permissions.deny includes mcp(\*) with tool\_mode none; with read\_only\_mcp, permissions.allow is mcp(SERVER/TOOL) for each allowed\_mcp\_tools entry and nothing else. agy gets one JSON line on stdin: {"event": "user", "message": {"content": PROMPT}}. Its stdout is the stream that section 3 describes; it is saved in the logs directory as the run's log, and agy is stopped as soon as it prints its result. The result's response is the answer. If the result's denied\_actions (a list) isn't empty and its response is blank, the run is an error. Its error then includes the action of each entry in denied\_actions. A status other than SUCCESS, or no result, is an error too: the record's error includes the result's error, or else the last lines of stderr, cut to 400 characters. cost\_usd is null.

## 5. efficiency\_report

`efficiency_report RUNS.jsonl [--later-calls N] [--json]`

N is how many later model calls are expected to re-read the context a run leaves behind: an integer, 0 or more, default 10. N and the file's counts must fit in a float.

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
