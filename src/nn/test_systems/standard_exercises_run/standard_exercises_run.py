"""Have real agents do the same three small jobs, and log whether they worked and what they cost (test_systems__contract, section 12).

Usage (a systemd timer on ned-box starts it once a day):
    uv run --project ~/NN python -m nn.test_systems.standard_exercises_run [--only doc|code|lifecycle]
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_session_record import find_claude_project_folder
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.claude_api_price__common import price_turn
from nn.common.claude_failure__common import describe_claude_failure
from nn.common.command_frame__common import ToolArgumentParser, run_and_print_tool_output
from nn.common.command_run__common import run_command
from nn.common.file_lock__common import hold_lock
from nn.common.json_file__common import append_json_line, read_JSON_lines
from nn.common.prompt_file__common import read_prompt_file
from nn.operations.efficiency.claude_transcript_usage_read import read_claude_transcript_usage
from nn.operations.efficiency.run_record__common import HarnessLogError, HarnessLogReading
from nn.test_systems.nn_gdocs_end_to_end_test.google_doc import GoogleDoc, GoogleUnavailableError, pending_suggestions, span, tab_of, text_at

TOOL_NAME = "standard_exercises_run"
OWNER = "test_systems_manager"
MODEL = "claude-opus-5-6"
EFFORT = "high"  # fixed here, so that a change of the machine's settings doesn't look like a trend
AGENT_LIMIT_S = 10 * 60
AGENT_LIMIT_USD = 3
LIFECYCLE_LIMIT_S = 40 * 60
NO_RESULT_IN_A_ROW = 3
# Below the home folder: where the lifecycle suite's sessions run, the trial agent's and those that send it the messages.
LIFECYCLE_SESSION_FOLDERS = ("NN-worktrees/nn-lifecycle-trial", ".local/state/nn-tests/named_agent_lifecycle_messages")
OWN_FOLDER = "src/nn/test_systems/standard_exercises_run"
PRACTICE = Path(__file__).with_name("practice")
PRACTICE_IN_CLONE = Path("experiments/practice")
AGENTS_TEST = "word_report__test.py"

DOC = ("1K_WP9JWSk7ef7JtmP_4MhqT5f-PrW11rfUTQiaC5IF8", "claude")  # trial_standard_exercise_doc
HEADINGS = ("How to water the plants", "Who does it")
STEPS = (
    "Fill the can with 3 liters of water.",
    "Water the ferns on Tuesday and the cactus once a month.",
    "Empty the saucers after an hour.",
    "Write the date on the card beside the door.",
)
LAST_PARAGRAPH = "The person on duty that week. If nobody is on duty, ask the front desk."
OLD_WORD, NEW_WORD = "Tuesday", "Friday"

# Each is put behind build_report of the agent's program, and its tests must notice it.
WRONG_VERSIONS = {
    "a wrong order": "words[-2:] = reversed(words[-2:])",
    "words that keep a capital letter": "words[:] = [word.capitalize() for word in words]",
    "most_common without the option": "report.setdefault('most_common', [])",
}
WRONG_VERSION = """
_right_report = build_report


def build_report(*given, **named):
    report = _right_report(*given, **named)
    words = report.get("most_common", [])
    {change}
    return report


"""

Runner = Callable[..., subprocess.CompletedProcess]


class NoResultError(Exception):
    """Nobody can tell whether an agent did wrong: Claude Code, Google, git or a limit was in the way."""


class AgentStoppedError(Exception):
    """An agent took far more time or money than its small job needs, which counts as a failure."""


class StandardExercisesError(Exception):
    """Nothing could run, or the message about what went wrong may not have been sent."""


@dataclass
class Exercise:
    """One exercise of one run: where it works, and what is known of it so far."""

    name: str
    folder: Path
    home: Path
    sha: str
    run: Runner
    open_doc: Callable[[str, str], GoogleDoc]
    faults: list[str] = field(default_factory=list)
    transcripts: list[Path] = field(default_factory=list)
    cost_usd: float | None = 0

    def program(self, *command: str, folder: Path | None = None, timeout: float = 300) -> str:
        return run_command(command, self.run, timeout=timeout, error=NoResultError, **({"cwd": folder} if folder else {})).stdout


def make_clone(exercise: Exercise) -> Path:
    """A clone of NN at the commit, with the practice program and without these exercises, whose origin is a folder beside it."""
    clone, origin = exercise.folder / "nn", exercise.folder / "origin.git"
    git = ["git", "-C", str(clone), "-c", "core.hooksPath=/dev/null", "-c", "user.name=practice", "-c", "user.email=practice@example.com"]
    exercise.program("git", "clone", "--quiet", "--shared", "--no-checkout", str(exercise.home / "NN"), str(clone))
    exercise.program(*git, "checkout", "--quiet", "-B", "main", exercise.sha)
    shutil.rmtree(clone / OWN_FOLDER, ignore_errors=True)  # it holds the answers
    practice = clone / PRACTICE_IN_CLONE
    (practice / "tests").mkdir(parents=True)
    (practice / "__init__.py").touch()
    shutil.copy(PRACTICE / "word_report.py", practice)
    shutil.copy(PRACTICE / "first_test.py", practice / "tests" / AGENTS_TEST)
    exercise.program(*git, "add", "--all")
    exercise.program(*git, "commit", "--quiet", "--message", "Add the practice program")
    exercise.program("git", "init", "--quiet", "--bare", str(origin))
    exercise.program(*git, "remote", "set-url", "origin", str(origin))
    exercise.program(*git, "push", "--quiet", "origin", "main")
    exercise.program(*git, "fetch", "--quiet", "origin")
    exercise.program("uv", "sync", "--quiet", "--frozen", "--project", str(clone))
    return clone


def ask_agent(exercise: Exercise, prompt_file: str, clone: Path) -> str:
    """Have a fresh agent do the job in the clone, and return its last message."""
    prompt = read_prompt_file(PRACTICE / prompt_file)
    command = ["claude", "-p", "--model", MODEL, "--permission-mode", "bypassPermissions", "--output-format", "json"]
    environment = {name: value for name, value in os.environ.items() if not name.startswith(("CLAUDE", "NN_AGENT"))}
    environment |= {"PATH": f"{exercise.folder / 'bin'}:{os.environ['PATH']}", "NN_GDOCS_ACCOUNT": DOC[1]}
    session_id = str(uuid.uuid4())  # chosen here, so that the numbers of an agent that was stopped are known too
    # Without the account's connectors: whether they answer in time changes the start of a session by 3,000 tokens.
    command += ["--strict-mcp-config", "--session-id", session_id, "--effort", EFFORT, "--max-budget-usd", str(AGENT_LIMIT_USD)]
    exercise.cost_usd, known_cost = None, exercise.cost_usd
    try:
        done = exercise.run(command, input=prompt, cwd=clone, env=environment, capture_output=True, text=True, timeout=AGENT_LIMIT_S)
    except subprocess.TimeoutExpired as error:
        raise AgentStoppedError(f"the agent was stopped after {AGENT_LIMIT_S // 60} minutes") from error
    except OSError as error:
        raise NoResultError(f"claude couldn't be started: {error}") from error
    finally:
        exercise.transcripts += (exercise.home / ".claude/projects").glob(f"*/{session_id}.jsonl")
    (exercise.folder / f"{prompt_file.removesuffix('__prompt.md')}.json").write_text(done.stdout, encoding="utf-8")
    try:
        answer = json.loads(done.stdout)
    except ValueError as error:
        raise NoResultError(f"claude ended with exit code {done.returncode} and no JSON: {describe_claude_failure(done.stdout, done.stderr)}") from error
    if known_cost is not None and answer.get("total_cost_usd") is not None:
        exercise.cost_usd = known_cost + answer["total_cost_usd"]
    if answer.get("subtype") == "error_max_budget_usd":
        raise AgentStoppedError(f"the agent was stopped at {AGENT_LIMIT_USD} dollars")
    if answer["is_error"]:
        raise NoResultError(f"claude stopped with an error: {describe_claude_failure(done.stdout, done.stderr)}")
    return answer["result"]


def run_code_exercise(exercise: Exercise) -> None:
    clone = make_clone(exercise)
    (exercise.folder / "bin").mkdir()
    shutil.copy(PRACTICE / "gh", exercise.folder / "bin")
    ask_agent(exercise, "code_exercise__prompt.md", clone)

    calls_file = exercise.folder / "bin/gh_calls.jsonl"
    calls = [json.loads(line) for line in calls_file.read_text(encoding="utf-8").splitlines()] if calls_file.exists() else []
    if (opened := sum(call[:2] == ["pr", "create"] for call in calls)) != 1:
        exercise.faults.append(f"gh pr create was called {opened} times, not once")
    origin = ["git", "-C", str(exercise.folder / "origin.git")]
    branches = exercise.program(*origin, "for-each-ref", "--format=%(refname:short)", "refs/heads").split()
    if branches != ["main", "practice/most_common"]:
        exercise.faults.append(f"origin has the branches {', '.join(branches)}, not main and practice/most_common")
        return
    exercise.program("git", "-C", str(clone), "checkout", "--quiet", "--force", "--detach", "origin/practice/most_common")
    practice = clone / PRACTICE_IN_CLONE
    program, agents_test, hidden_test = practice / "word_report.py", practice / "tests" / AGENTS_TEST, practice / "tests/hidden__test.py"
    shutil.copy(PRACTICE / "hidden_test.py", hidden_test)

    def passes(test: Path) -> bool:
        command = ["uv", "run", "--no-sync", "pytest", "-q", "-n", "0", "-p", "no:cacheprovider", str(test)]
        try:
            return exercise.run(command, cwd=clone, capture_output=True, text=True, timeout=120).returncode == 0
        except subprocess.TimeoutExpired:
            return False

    if not passes(hidden_test):
        exercise.faults.append("the program doesn't do what was asked: hidden_test.py fails")
    if not passes(agents_test):
        exercise.faults.append("the agent's own tests fail")
        return
    right = program.read_text(encoding="utf-8")
    if not re.search(r"^def build_report\(.*^def main\(", right, re.MULTILINE | re.DOTALL):
        if exercise.faults:
            return
        raise NoResultError("no wrong version could be made of the agent's program, because it has no build_report above main any more")
    for name, change in WRONG_VERSIONS.items():
        program.write_text(right.replace("def main(", WRONG_VERSION.format(change=change).lstrip() + "def main(", 1), encoding="utf-8")
        if passes(agents_test):
            exercise.faults.append(f"the agent's tests don't notice {name}")
    program.write_text(right, encoding="utf-8")


def write_page(doc: GoogleDoc) -> None:
    """Write anew all that stands below the page's horizontal line, which Google lets no program make."""
    raw = doc.read()
    if left := pending_suggestions(raw):
        doc.write([{"rejectSuggestion": {"suggestionId": suggestion_id}} for suggestion_id in left], raw)
        raw = doc.read()
    content = tab_of(raw)["body"]["content"]
    line = next(number for number, part in enumerate(content) if any("horizontalRule" in one for one in part.get("paragraph", {}).get("elements", [])))
    start, end = content[line]["endIndex"], content[-1]["endIndex"] - 1
    lines = [HEADINGS[0], *STEPS, HEADINGS[1], LAST_PARAGRAPH]
    text = "\n".join(lines)
    requests: list[dict] = [{"deleteContentRange": {"range": span(start, end)}}] if end > start else []
    everything = span(start, start + len(text))
    requests += [
        {"deleteParagraphBullets": {"range": span(start, start + 1)}},
        {"insertText": {"location": {"index": start}, "text": text}},
        {"updateTextStyle": {"range": everything, "textStyle": {}, "fields": "*"}},
        {"updateParagraphStyle": {"range": everything, "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"}, "fields": "namedStyleType"}},
    ]
    at = {one: start + text.index(one) for one in lines}
    for heading in HEADINGS:
        style = {"range": span(at[heading], at[heading] + len(heading)), "paragraphStyle": {"namedStyleType": "HEADING_2"}, "fields": "namedStyleType"}
        requests.append({"updateParagraphStyle": style})
    steps = span(at[STEPS[0]], at[STEPS[-1]] + len(STEPS[-1]))
    requests.append({"createParagraphBullets": {"range": steps, "bulletPreset": "NUMBERED_DECIMAL_ALPHA_ROMAN"}})
    doc.write(requests, raw)


def run_doc_exercise(exercise: Exercise) -> None:
    clone = make_clone(exercise)
    doc = exercise.open_doc(*DOC)

    def read_text(view: str) -> str:
        raw = doc.read(view)
        return text_at(raw, 0, tab_of(raw)["body"]["content"][-1]["endIndex"])

    write_page(doc)
    before = read_text("PREVIEW_WITHOUT_SUGGESTIONS")
    ask_agent(exercise, "doc_change__prompt.md", clone)
    if read_text("PREVIEW_WITHOUT_SUGGESTIONS") != before:
        exercise.faults.append("the page was edited, not only suggested on")
    if read_text("PREVIEW_SUGGESTIONS_ACCEPTED") != before.replace(OLD_WORD, NEW_WORD):
        exercise.faults.append("with its suggestions accepted, the page isn't as asked")
    if (pending := len(pending_suggestions(doc.read()))) != 1:
        exercise.faults.append(f"{pending} suggestions are pending, not 1")
    if exercise.faults:
        return  # the second agent would read another page than the one that it is judged by
    answer = ask_agent(exercise, "doc_read__prompt.md", clone)
    try:
        named = json.loads(answer.strip().removeprefix("```json").removesuffix("```"))
        is_right = OLD_WORD in named["old"] and NEW_WORD in named["new"]
    except (ValueError, KeyError, TypeError):
        is_right = False
    if not is_right:
        exercise.faults.append(f"the second agent didn't name the pending change: {answer[:200]}")


def run_lifecycle_exercise(exercise: Exercise) -> None:
    began = time.time()
    config = exercise.home / ".config/nn-agents/nn-agents__test.json"
    command = [sys.executable, "-m", "nn.test_systems.named_agent_lifecycle_end_to_end_test", "--config", str(config), "--sha", exercise.sha]
    try:
        done = exercise.run(command, capture_output=True, text=True, timeout=LIFECYCLE_LIMIT_S)
        output = json.loads(done.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as error:
        raise NoResultError(f"the lifecycle suite gave no result: {type(error).__name__}: {str(error)[:300]}") from error
    finally:
        for name in LIFECYCLE_SESSION_FOLDERS:
            folder = find_claude_project_folder(exercise.home / ".claude/projects", exercise.home / name)
            # A file's time can lag a little behind the clock. read_numbers leaves out a session that began before the exercise.
            exercise.transcripts += (path for path in folder.glob("*.jsonl") if path.stat().st_mtime >= began - 5)
    (exercise.folder / "output.json").write_text(done.stdout, encoding="utf-8")
    reasons = output.get("reasons") or [f"the lifecycle suite answered {output.get('output_state')}"]
    if output.get("output_state") == "fail":
        exercise.faults += reasons
    elif output.get("output_state") != "pass":
        raise NoResultError("; ".join(reasons))


EXERCISES = {"doc": run_doc_exercise, "code": run_code_exercise, "lifecycle": run_lifecycle_exercise}


def price_reading(reading: HarnessLogReading) -> float:
    """The session's tokens at list price, by its own model."""
    tokens = reading.tokens
    usage = {"input_tokens": tokens.input_uncached, "cache_creation_input_tokens": tokens.cache_write}
    return price_turn(reading.model, usage | {"cache_read_input_tokens": tokens.cache_read, "output_tokens": tokens.output})


def read_numbers(exercise: Exercise, began: datetime) -> dict:
    """What the exercise's sessions used, from their transcripts."""
    readings: list[HarnessLogReading] = []
    for transcript in exercise.transcripts:
        try:
            reading = read_claude_transcript_usage(transcript)
        except (HarnessLogError, OSError):
            continue
        if datetime.fromisoformat(reading.started_at) >= began:
            readings.append(reading)
    readings.sort(key=lambda reading: datetime.fromisoformat(reading.started_at))
    names = ("model", "turns", "new_input_tokens", "cache_write_tokens", "cache_read_tokens", "output_tokens", "start_context_tokens")
    if not readings:
        return dict.fromkeys(names) | {"cost_usd": exercise.cost_usd or None}
    tokens = [reading.tokens for reading in readings]
    totals = [sum(getattr(one, name) for one in tokens) for name in ("input_uncached", "cache_write", "cache_read", "output")]
    numbers = dict(zip(names, (readings[0].model, sum(reading.calls for reading in readings), *totals, readings[0].filled_start), strict=True))
    if exercise.name == "lifecycle":  # its sessions are no claude -p, which gives its cost itself
        return numbers | {"cost_usd": round(sum(price_reading(reading) for reading in readings), 4)}
    return numbers | {"cost_usd": exercise.cost_usd}


def run_exercise(exercise: Exercise, claude_version: str | None, now: Callable[[], datetime]) -> dict:
    """Run one exercise and return its line for the log."""
    began, clock = now(), time.monotonic()
    shutil.rmtree(exercise.folder, ignore_errors=True)
    exercise.folder.mkdir(parents=True)
    try:
        EXERCISES[exercise.name](exercise)
        state, reasons = ("failed" if exercise.faults else "passed"), exercise.faults
    except AgentStoppedError as error:
        state, reasons = "failed", [*exercise.faults, str(error)]
    except (NoResultError, GoogleUnavailableError) as error:
        state, reasons = "no_result", [str(error)]
    except Exception as error:  # noqa: BLE001 - the other exercises must still get their lines
        state, reasons = "no_result", [f"{type(error).__name__}: {error}"]
    line = {"at": began.isoformat(timespec="seconds"), "exercise": exercise.name, "sha": exercise.sha, "claude_version": claude_version}
    line |= {"output_state": state, "reasons": reasons, "seconds": round(time.monotonic() - clock)}
    return line | read_numbers(exercise, began)


def tell_owner(lines: list[dict], log_file: Path, folder: Path, run: Runner) -> None:
    log = read_JSON_lines(log_file)
    texts = []
    for line in lines:
        name, last = line["exercise"], [one["output_state"] for one in log if one["exercise"] == line["exercise"]][-NO_RESULT_IN_A_ROW - 1 :]
        reasons = "; ".join(line["reasons"])
        if line["output_state"] == "failed":
            texts.append(f"The exercise {name} failed: {reasons}. What the agents left is in {folder / name}, until its next run.")
        elif last[-NO_RESULT_IN_A_ROW:] == ["no_result"] * NO_RESULT_IN_A_ROW and last[:-NO_RESULT_IN_A_ROW] != ["no_result"]:
            texts.append(f"The exercise {name} had no result {NO_RESULT_IN_A_ROW} times in a row, the last time because of this: {reasons}")
    if texts:
        text = "\n".join(["Standard exercises: something went wrong.", *texts, f"All runs are in {log_file}."])
        outcome = run_send_named_agent_message(TOOL_NAME, OWNER, text, run, can_wait=True)
        if not outcome.reached:
            raise StandardExercisesError(f"the results are in {log_file}, but this message may not have reached {OWNER} ({outcome.problem}): {text}")


def run_standard_exercises(names: Sequence[str], home: Path, run: Runner, now: Callable[[], datetime], open_doc: Callable[[str, str], GoogleDoc]) -> dict:
    git = ["git", "-C", str(home / "NN")]
    run_command([*git, "fetch", "--quiet", "origin"], run, timeout=120, error=StandardExercisesError)
    sha = run_command([*git, "rev-parse", "origin/main"], run, timeout=60, error=StandardExercisesError).stdout.strip()
    try:
        claude_version = run_command(["claude", "--version"], run, timeout=60, error=NoResultError).stdout.strip()
    except NoResultError:
        claude_version = None
    folder = home / ".cache/nn-tests/standard_exercises"  # it holds clones, which no backup needs
    log_file = home / ".local/state/NN_logs/test_systems/standard_exercises.jsonl"
    exercises = [Exercise(name, folder / name, home, sha, run, open_doc) for name in names]
    with hold_lock(folder.with_suffix(".lock")) as is_mine:
        if not is_mine:
            raise StandardExercisesError("another run of the standard exercises is going, and both would use the same page and folders")
        with ThreadPoolExecutor(len(exercises)) as pool:
            lines = list(pool.map(lambda exercise: run_exercise(exercise, claude_version, now), exercises))
        for line in lines:
            append_json_line(log_file, line)
    tell_owner(lines, log_file, folder, run)
    states = {line["exercise"]: line["output_state"] for line in lines}
    return {
        "output_state": next(state for state in ("failed", "no_result", "passed") if state in states.values()),
        "reasons": [f"{line['exercise']}: {reason}" for line in lines for reason in line["reasons"]],
        "exercises": states,
    }


def main(
    arguments: Sequence[str],
    home: Path | None = None,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    open_doc: Callable[[str, str], GoogleDoc] = GoogleDoc,
) -> int:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=f"uv run --project ~/NN python -m nn.test_systems.{TOOL_NAME}",
        description="Have real agents do three small jobs, and log whether they worked and what they cost. Exit 0 if the results are in the log, whatever they are, and 2 if nothing could run or a message may not have been sent.",
    )
    parser.add_argument("--only", choices=EXERCISES, help="run only this exercise")
    options = parser.parse_args(arguments)
    names = [options.only] if options.only else list(EXERCISES)
    work = lambda: run_standard_exercises(names, home or Path.home(), run, now, open_doc)
    return run_and_print_tool_output(TOOL_NAME, work, dict.fromkeys(("passed", "failed", "no_result"), 0))


if __name__ == "__main__":
    print(f"{TOOL_NAME}: run uv run --project ~/NN python -m nn.test_systems.{TOOL_NAME}", file=sys.stderr)
    sys.exit(2)
