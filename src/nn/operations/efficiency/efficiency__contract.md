# efficiency__contract

Owner: efficiency_manager · Covers: `src/nn/operations/efficiency/` and its `daily_spend_cap/`

This is everything the efficiency system promises to its callers. Anything not listed here, including exact message wording, may change without notice. If a promise is unclear or missing, ask efficiency_manager.

The system has three commands and the functions behind them:

| Command (`uv run python -m nn.operations.efficiency.<name>`) | What it is for |
| --- | --- |
| `daily_spend_cap` | Refuses a run that would take its job's 24-hour spend over a cap, to stop runaway loops |
| `ab_benchmark_run` | Runs the same tasks under several variants (harness, model, settings) and records tokens, context, cost and quality |
| `efficiency_report` | Ranks the variants in a file of recorded runs |

A **harness** is the program that runs a model: `claude-code` (program `claude`), `codex` or `agy`.

For all three commands:

- **Exit 2** means the command could not do its job. Stderr then says why, with no Python traceback.
- A bad argument is one that is wrong before any file is opened, such as a blank job or a negative number. It exits 2 with nothing on stdout, and the `..._cli` function raises `SystemExit(2)`. `--help` raises `SystemExit(0)`. Every other result, including a missing or bad file, is returned as an int.
- Unknown fields in a plan, a run record or a log are ignored.

## 1. daily_spend_cap

    daily_spend_cap JOB COST_USD [--cap-usd USD]

Call it before each run, with the run's estimated cost. The default cap is 100. Costs and caps are finite numbers, 0 or more. JOB must not be blank.

| Case | Exit | `output_state` | Is the run recorded? | Stderr |
| --- | --- | --- | --- | --- |
| Total is at or under the cap | 0 | `recorded` | yes | empty |
| Total is over the cap | 1 | `over_cap` | no | one line: the reason |
| Ledger is invalid, or can't be read or written | 2 | `error` | no | one line: the reason |
| Bad argument | 2 | (no JSON) | no | usage and the reason |

- The **total** is this run's cost plus the recorded costs of the same job in the last 24 hours. A run recorded exactly 24 hours ago, or with a time in the future, doesn't count. Other jobs never count.
- Stdout is one JSON object: `output_state`, `reasons` (list of strings, empty when recorded) and `warnings` (always empty). Exits 0 and 1 also have `total_usd` and `cap_usd`, as decimal strings; `total_usd` includes this run even when it is refused. Compare them as numbers: `"1"` and `"1.00"` are equal.
- Amounts are added exactly, as decimals of up to 28 digits: 0.1 + 0.2 is within a cap of 0.3.
- Calls made at the same moment, from any number of processes, can't together pass the cap, if they use the same ledger and cap.
- **Ledger:** `~/.local/state/nn-agents/spend/runs.jsonl`, created when missing. Each recorded run adds one line, a JSON object with `job` (string), `timestamp` (Unix seconds) and `cost_usd` (decimal string). The command never changes existing lines.
- Every line must hold those three fields with valid values and end with a newline; a blank line is invalid. If any line is invalid, for any job, every call exits 2 and the reason gives the file and line number, until a person or agent repairs the file.

Functions, in `nn.operations.efficiency.daily_spend_cap.daily_spend_cap`:

- `reserve_daily_spend(job, cost_usd, cap_usd=Decimal(100), *, ledger_dir=None, now=None) -> dict` does the same and returns the same object for `recorded` and `over_cap`. `cost_usd` and `cap_usd` are `Decimal`. `ledger_dir` replaces the ledger's directory, and `now` (Unix seconds) replaces the clock. It raises `ValueError` for a bad argument or an invalid ledger, and `OSError` when the ledger can't be read or written.
- `run_daily_spend_cap_cli(argv=None, *, ledger_dir=None) -> int` is the command.

## 2. Run records

A run record describes one benchmark run. A runs file (JSONL) holds one record per line. Functions and classes are in `nn.operations.efficiency.run_record__shared`.

| Field | Value |
| --- | --- |
| `harness` | `claude-code`, `codex` or `agy` |
| `status` | `ok`, `timed_out` or `error` |
| `model`, `effort`, `variant`, `task_id`, `started_at`, `source_log` | string, may be empty |
| `run_index`, `turns` | count |
| `wall_s` | number |
| `tokens` | object of counts: `input_uncached`, `cache_write`, `cache_read`, `output`, and optional `reasoning` |
| `context` | object of counts, in tokens: `filled_start`, `filled_end`, `filled_peak`, `window`, `compactions` |
| `quality` | object: `measure` (string) and optional `value` (number) |
| `error`, `prereq_sha256` | optional string |
| `cost_usd`, `inter_call_elapsed_s` | optional number |

A count is an integer, 0 or more. A number is a finite int or float, 0 or more. `true` and `false` are neither. Optional fields may be null or absent, except as said below; all others are required.

Also: `context.window` is above 0; `filled_peak` is at least `filled_start` and `filled_end`; `error` is null, absent or `""` when `status` is `ok`, and non-empty text otherwise.

- `parse_run_record(data: dict) -> RunRecord` checks all of the above. It raises `RunRecordError` (a `ValueError`) naming the field. The result has these fields as attributes, and `to_json()` returns a dict that parses back to an equal record.
- `read_run_records(path)` yields the records in order and skips blank lines. At a bad line it raises `RunRecordError` with the file and line number, after yielding the records before it. A missing file raises `OSError`. Both are raised while iterating, not at the call.
- `write_run_records(path, records)` appends the records, creating the file but not its directory (then it raises `OSError`).

`RunTokens` has the fields of `tokens`, `RunContext` those of `context`, and `RunQuality(measure, value)` those of `quality`.

## 3. Log readers

Each reads one session's log and returns a `HarnessLogReading` (in `run_record__shared`, built with every attribute below as a keyword):

- `claude_log_read.read_claude_log(path, since=None)`
- `codex_log_read.read_codex_log(path, since=None)`
- `agy_log_read.read_agy_log(path, since=None, *, started_at="")`

| Attribute | Meaning |
| --- | --- |
| `harness`, `model`, `source_log` | the harness's name, the model of the last call in the main session that names one, the path as a string |
| `started_at`, `wall_s` | the time of the first record of any kind, and the seconds from it to the last one |
| `calls` | model calls in the main session |
| `tokens` | a `RunTokens` of everything spent; `reasoning` is `None` when the log doesn't report it |
| `filled_start`, `filled_end`, `filled_peak` | context (all input tokens, cached or not) of the first call, the last call and the largest call |
| `compactions` | how many times the context was compacted |
| `window` | the context window, or `None` when the log doesn't report it |

- `since` (ISO 8601 with a time zone) counts only records at or after that time and ignores records with no time. Without `since`, every record counts, with or without a time, but the log must have at least one time.
- They raise `HarnessLogError` (a `ValueError`) naming the file when it can't be read, a line isn't a JSON object, a time they need isn't valid, or nothing in it reports usage. For a line that isn't a JSON object, the message also gives the line number. Blank lines are skipped.

What each reads, one JSON object per line. Any other record counts only for `started_at` and `wall_s`. For claude and codex, a missing usage number counts as 0; for agy it raises `HarnessLogError`.

**claude** (`timestamp` on each record; `window` is always `None`)

- A call: `{"type": "assistant", "requestId", "isSidechain", "message": {"id", "model", "usage": {"input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens", "output_tokens_details": {"thinking_tokens"}}}}`. These map to `input_uncached`, `cache_write`, `cache_read`, `output` and `reasoning`.
- Records with the same `message.id` and `requestId` are one call, and the last one counts.
- A call with `isSidechain` true (a subagent) counts in `tokens` only, not in `calls`, `model` or context. A log with only such calls raises `HarnessLogError`.
- A compaction: `{"type": "system", "subtype": "compact_boundary"}`.

**codex** (`timestamp` on each record)

- Usage: `{"type": "event_msg", "payload": {"type": "token_count", "info": {"last_token_usage", "total_token_usage", "model_context_window"}}}`. Both usages hold `input_tokens` (which includes cached), `cached_input_tokens`, `cache_write_input_tokens`, `output_tokens` and `reasoning_output_tokens`. A null, missing or empty `info` is skipped, and an `info` without both usages raises `HarnessLogError`.
- `tokens` is the last total, less what the session had spent before (the first counted total minus its own `last_token_usage`). `input_uncached` excludes cached and cache-write tokens. A call's context is `last_token_usage.input_tokens`.
- A call: `{"type": "token_usage_record", "payload": {"model"}}`. With none, `calls` is the number of `token_count` records.
- The model, when no call names it, is that of the first `{"type": "turn_context", "payload": {"model"}}`.
- A compaction: `{"type": "compacted"}`.

**agy** (`cache_write` is always 0 and `window` always `None`; `input_tokens` excludes cached). It reads two formats, and a file that mixes them raises `HarnessLogError`:

- Transcript, with `created_at` on each record. A call: `{"type": "PLANNER_RESPONSE", "model", "input_tokens", "cache_read_tokens", "output_tokens"}`. `model` is required too. A compaction: `{"type": "CHECKPOINT"}`. `reasoning` is `None`.
- Stream, which has no times: every record counts, whatever `since` is, and `started_at` is the argument.
  - The model, required: `{"event": "init", "init": {"model"}}`, or else `model` in the result.
  - A call: `{"event": "step_update", "step_update": {"step_type": "agent_response", "state": "DONE", "usage"}}`, where `usage` holds `input_tokens`, `cache_read_tokens`, `output_tokens` and optional `thinking_tokens`.
  - The end, required: `{"event": "result", "result": {"status", "duration_seconds", "num_turns", "usage", "error"}}`. `duration_seconds` and `usage` are required, and `wall_s` is `duration_seconds` to 3 decimals. A missing `result`, or a `status` other than `SUCCESS`, raises `HarnessLogError`. With no call records, `calls` is `num_turns` (default 1), `tokens` is the result's `usage`, and all three context values are its `input_tokens` + `cache_read_tokens`.

## 4. ab_benchmark_run

    ab_benchmark_run --plan PLAN.json --output RUNS.jsonl [--logs-dir DIR]

It really runs `claude`, `codex` or `agy`, found on `PATH`, and spends money. Promises marked † are about how those programs are run, so only a live run can check them. `--logs-dir` defaults to `logs` beside the output file. Use a fresh one for each benchmark: agy's raw logs there are overwritten by a run with the same variant, task and run index.

| Case | Exit | Stdout |
| --- | --- | --- |
| Every run is `ok` | 0 | JSON object: `plan` (its name), `total_runs`, `ok_runs`, `output` (path) |
| All runs finished, and some are not `ok` | 1 | the same |
| The plan, or a file it names, can't be read or is invalid | 2 | empty |
| The output or logs can't be written, or a run's context window is unknown | 2, at that point; runs already recorded are kept | empty |

**Plan.** A JSON object. A bad value, or a file that can't be read, raises `ABPlanError` (a `ValueError`) naming the field or file. Relative `prompt_file` and `prereq_files` paths start from the plan's directory.

| Field | Value |
| --- | --- |
| `name` | non-blank string |
| `runs_per_cell` | integer above 0, default 1 |
| `seed` | integer, default 0 |
| `order` | `interleaved` (default) or `grouped` |
| `tasks` | non-empty list, with unique `task_id`s |
| `tasks[].task_id`, `.quality_measure` | non-blank string |
| `tasks[].prompt` or `.prompt_file` | exactly one of them: non-blank text, or a file whose text becomes `prompt` |
| `tasks[].expected_substring` | string or null |
| `variants` | non-empty list, with unique `name`s |
| `variants[].name`, `.model` | non-blank string |
| `variants[].harness` | `claude-code`, `codex` or `agy` |
| `variants[].effort` | string, default empty. Recorded for every harness, but only codex is run with it † |
| `variants[].prefix_text`, `.prereq_files` | string and list of paths: text the model gets before the prompt, files first † |
| `variants[].warm_mode` | how it gets that text. `stateless` (default): in the prompt. `system_prompt`: as the system prompt (claude-code only). `fork`: in a base session that each run forks (claude-code and codex only); making the base session gets no record of its own, its tokens are not counted, but on claude-code each fork's `cost_usd` includes the base session's cost. A mode the harness doesn't support, or any mode with no text to give, acts as `stateless` † |
| `variants[].cwd` | absolute path of the directory to run in. The default is one git repo that all runs share and nothing clears, so name a fresh directory when isolation matters † |
| `variants[].timeout_s` | number above 0, default 180. A longer run is stopped, with status `timed_out`. Making a `fork` base session has its own limit of the same length, and a claude-code one that runs over makes the run an `error` † |
| `variants[].tool_mode` | `none` (default): no MCP tools. `read_only_mcp`: allows the MCP tools in `allowed_mcp_tools`; nothing checks that they are read-only. It is not a sandbox: on claude-code, tools the user's own settings already allow stay allowed. Has no effect on codex † |
| `variants[].allowed_mcp_tools` | list of `<server>/<tool>`, no `*`; must be non-empty for `read_only_mcp` |

**Runs.** Every variant runs every task `runs_per_cell` times. The plan and all its files are checked before the first run. Don't change `prereq_files` until the last one ends.

- `grouped` finishes one variant before the next, in plan order, and within it goes through the run indexes, then the tasks. `interleaved` goes through the run indexes, then the tasks, and runs all variants of each task in a shuffled order; the same `seed` gives the same order.
- Each run appends one valid run record to the output file as soon as it ends, so stopping early loses no finished run. Existing lines are kept. A failed run is recorded too, and the rest still run.
- `run_index` starts at 1. `quality.value` is 1 if the answer contains `expected_substring` exactly (case matters) and 0 if not. For codex the answer is all the agent's messages, joined by newlines. It is null when there is no `expected_substring` or the run is not `ok`.
- `tokens`, `context`, `turns` (the reading's `calls`), `model` and `started_at` come from the reading of the harness's log, never from what the agent says. If the log has no model or start time, the plan's model and the outcome's start time are used.
- An `ok` run whose log is missing or unreadable becomes an `error`, except that a claude-code run of one turn with no log file uses the usage `claude` itself printed; a `timed_out` run stays `timed_out`. Without a reading, tokens, context and `turns` are 0, except `context.window`.
- `context.window` comes from `resolve_context_window`, below. If it can't tell, `ABPlanError` stops the benchmark, and that run isn't recorded.
- A program or `cwd` that is missing makes that run an `error`, and so does a program that fails, claude reporting an error, or agy giving no answer because an action was denied. †
- `prereq_sha256` is null without `prereq_files`. Otherwise it is the same for the same files in the same order, and changes when their content does.
- `inter_call_elapsed_s` is the seconds from the end of the same variant's previous run to the start of this one, and null for its first.

Functions, in `nn.operations.efficiency.ab_benchmark_run`:

- `load_ab_plan(path) -> ABPlan` and `parse_ab_plan(data, *, base_dir=None) -> ABPlan` check a plan from a file or a dict. The result has the fields above as attributes (except `prompt_file`), with lists as tuples. `prereq_files` are read by `run_ab_benchmark`, not here.
- `run_ab_benchmark(plan, *, output_jsonl, logs_dir, executor=None, log_readers=None, scorer=default_quality_scorer, window_overrides=None, base_dir=None, clock=time.monotonic) -> list[RunRecord]` runs a plan and returns the records it wrote, in order. It creates both directories. `base_dir` is where relative `prereq_files` paths start; pass the plan's directory, because the plan doesn't remember it. In both functions `None` means the current directory. The other arguments replace parts of it, so it can run without a real model:
  - `executor(variant, task, run_index, logs_dir, prereq_sha256) -> ExecutionOutcome` replaces running the harness. An exception from it, or from the two below, stops the benchmark, except `HarnessLogError` from a log reader, which means an unreadable log.
  - `log_readers` maps a harness to a function called as `reader(path, since=...)`, replacing that harness's log reader. `since` is the outcome's `started_at` for a claude-code outcome with a `parent_session_id` (a fork), and otherwise `None`.
  - `scorer(task, response_text) -> RunQuality` replaces the quality rule. It is called only for `ok` runs.
  - `window_overrides` maps a model to its context window.
  - `clock() -> float` gives the seconds used for `inter_call_elapsed_s`.
- `ExecutionOutcome(status, started_at, wall_s, log_path=None, response_text="", error=None, cost_usd=None, session_id=None, parent_session_id=None, fallback_reading=None)`: `wall_s` and `cost_usd` go into the record. The reading comes from `log_path`, or from `fallback_reading` (a `HarnessLogReading`) when `log_path` is `None`. An `ok` outcome with neither becomes an `error`. A status other than `ok` needs an `error` text. `session_id` is not used.
- `resolve_context_window(model, log_window, overrides=None) -> int` returns `log_window` if it is above 0, else the model's override, else the built-in window for the model. With none of these, or if it reaches an override of 0 or less, it raises `ABPlanError`. A built-in window also covers names that start with its model's name (`gemini-4-neon-high`). There are built-in windows for `claude-opus-5-6`, `claude-opus-5-5`, `claude-sonnet-5-6`, `claude-sonnet-5-5`, `claude-haiku-5-5`, `claude-fable-5-2`, `opus`, `sonnet`, `haiku`, `fable`, `gemini-4-neon`, `gemini-4-carbon`, `gemini-4-hydrogen`, `gpt-6.2-sol` and `gpt-6.2-astra`. The command has no way to add one.
- `run_ab_benchmark_cli(argv=None) -> int` is the command.

## 5. efficiency_report

    efficiency_report RUNS.jsonl [--later-calls N] [--json]

N is how many later model calls are expected to re-read the context a run leaves behind: an integer, 0 or more, default 10.

| Case | Exit | Stdout |
| --- | --- | --- |
| The file has at least one record, even if every run failed | 0 | the report |
| The file is missing, empty or has a bad record, or N is negative | 2 | empty |

- Records with the same `variant` are one variant, even if their harness, model or tasks differ. Its `harness` and `model` are those of its first `ok` run, or of its first run if none is `ok`.
- All figures come from `ok` runs only. Failed runs are counted and listed.
- **Tokens spent** by a run is `input_uncached` + `cache_write` + `cache_read` + `output` (never `reasoning`). Its **context-weighted cost**, in tokens, is tokens spent + `filled_end` × N.
- **Order, best first:** variants with an `ok` run; among those, variants with a quality score; then higher mean quality; then lower mean context-weighted cost; then the order in which they first appear in the file.
- Without `--json`, the report is a Markdown table with one row per variant in that order, then the failed runs with their errors. If no variant has a quality score, it says that the order is by cost alone.
- With `--json`, it is an object: `later_calls`; `failures` (the failed run records); and `variants`, in order, each with:
  - `variant`, `harness`, `model`, `ok_runs`, `failed_runs`
  - `quality_mean`, `quality_min`, `quality_max`: over the scored runs, null when there are none
  - `cost_usd_mean`: null unless every `ok` run has a cost
  - means: `tokens_spent_mean`, `fresh_input_mean` (`input_uncached` + `cache_write`), `cache_read_mean`, `context_start_mean`, `context_end_mean`, `context_fraction_mean` (`filled_end` ÷ `window`), `context_growth_mean` (`filled_end` − `filled_start`), `wall_s_mean`, `context_weighted_cost_mean`
  - `context_peak_max` (largest `filled_peak`) and `compactions_total`
  - For a variant with no `ok` run, the quality and `cost_usd_mean` fields are null and the other numbers, except `failed_runs`, are 0.

Functions, in `nn.operations.efficiency.efficiency_report`:

- `summarize_variants(records: list[RunRecord], later_calls: int) -> list[VariantSummary]` returns the variants in that order, with the fields above as attributes.
- `run_efficiency_report_cli(argv=None) -> int` is the command.
