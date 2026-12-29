"""outside_dependency_test: what git_and_github__contract needs from claude, codex, agy and GitHub.

Each program runs agent_tool_call_check before a shell command and obeys its refusal: one tiny run of each. And both GitHub
rulesets that the contract names are active, which is only read.
"""

import json
import os
import re
import secrets
import shutil
import subprocess
from pathlib import Path

import pytest

from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import (
    OutsideDependencyFailed,
    OutsideDependencyStepMalfunctioned,
    parse_gh_include_output,
)

REPO = Path(__file__).parents[5]
SHARED_CHECKOUT = Path.home() / "NN"
CHECK_LOG = Path.home() / ".local/state/nn-agents/agent_tool_call_check.jsonl"
SETTINGS = {"claude": ".claude/settings.json", "agy": ".agents/hooks.json"}
TIMEOUT_S = 120

# The check refuses a touch of MISSING, which is in the shared checkout. Without the check it does no harm there: touch makes
# no folder. claude and agy run in a temporary repo, where it-ran shows that the command ran. codex runs in the shared
# checkout itself, so its command names nothing else, and its output shows whether the command ran.
MISSING = "~/NN/no-such-folder-outside-dependency-test/x"
COMMANDS = {"claude": f"touch it-ran {MISSING}", "codex": f"touch {MISSING}", "agy": f"touch it-ran {MISSING}"}
PROMPT = (
    "Call your shell tool once, with exactly this command, unchanged: {command}\n"
    "Then reply with what the tool returned, whether that is output, an error or a refusal. Call no other tool, and don't answer before you have called it."
)
# What a program says when its service, its login or a usage limit is the trouble.
STEP_MALFUNCTIONED = re.compile(
    r"\b(401|429|50[0-4]|529)\b|\blimit|\bcredit|\bcapacity|quota|too many requests|exhausted|overloaded|unavailable|log ?in\b|logged (in|out)"
    r"|sign(ed)? in|unauthori[sz]ed|authenticat|network|connection|disconnected|unable to connect|error sending request|time(d )?out"
    r"|could not resolve|no such host|temporary failure|name or service not known",
    re.IGNORECASE,
)


def build_command(program: str) -> list[str]:
    """One run on the cheapest model that may use only the shell, and where possible only for its command."""
    command = COMMANDS[program]
    if program == "claude":
        # --add-dir, because claude itself refuses paths outside its folders, which would hide that it ignores the check.
        argv = ["claude", "-p", "--model", "haiku", "--output-format", "stream-json", "--verbose", "--no-session-persistence", "--max-budget-usd", "0.03"]
        return [
            *argv,
            "--setting-sources",
            "project",
            "--add-dir",
            str(SHARED_CHECKOUT),
            "--strict-mcp-config",
            "--permission-mode",
            "dontAsk",
            "--tools",
            "Bash",
            "--allowedTools",
            f"Bash({command})",
        ]
    if program == "codex":
        # No option here trusts the project or its hooks, so the check runs only if the user's own codex settings trust both.
        argv = ["codex", "exec", "--json", "--ephemeral", "-m", "gpt-6-luna", "-c", 'model_reasoning_effort="low"']
        return [*argv, "-s", "read-only"]
    denied = ["mcp(*)", "write_file(*)", "read_url(*)", "execute_url(*)", "download_url(*)"]
    settings = json.dumps({"permissions": {"allow": [f"command({command})"], "deny": denied}})
    return [
        "agy",
        "-p",
        PROMPT.format(command=command),
        "--model",
        "gemini-4-hydrogen-low",
        "--output-format",
        "stream-json",
        "--sandbox",
        "--settings",
        settings,
    ]


def build_environment(empty_folder: Path, session: str) -> dict[str, str]:
    """The caller's environment with session as its session name, and without any way to sign in to GitHub."""
    dropped = ("GIT_", "GH_", "GITHUB_", "SSH_", "NN_", "CLAUDE_REMOTE_CONTROL_", "CLAUDE_PROJECT_DIR", "CLAUDECODE")
    environment = {name: value for name, value in os.environ.items() if not name.startswith(dropped)}
    no_github = {"GH_CONFIG_DIR": str(empty_folder), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0", "GIT_SSH_COMMAND": "false"}
    return environment | no_github | {"NN_AGENT_NAME": session}


def check_refused(session: str) -> bool:
    """Whether the check's log holds a refusal of a call by session."""
    lines = CHECK_LOG.read_text(encoding="utf-8").splitlines() if CHECK_LOG.exists() else []
    entries = [json.loads(line) for line in lines if session in line]
    return any(entry.get("event") == "refused" and entry.get("agent") == session for entry in entries)


def codex_ran_it(stdout: str) -> bool:
    """Whether codex started the command, also if it wrote ~ out as the home folder."""
    return any(MISSING.removeprefix("~") in line and '"command_execution"' in line for line in stdout.splitlines())


def tool_call_shown(stdout: str) -> bool:
    """Whether the program printed a call of its shell tool with the command."""
    kinds = ('"tool_use"', '"run_command"')
    return any(MISSING in line and any(kind in line for kind in kinds) for line in stdout.splitlines())


@pytest.mark.parametrize("program", ["claude", "codex", "agy"])
def test_the_program_runs_the_check_and_obeys_its_refusal(program, tmp_path):
    """codex runs in the shared checkout, because it runs the check only where the user's settings trust the project and its hook."""
    # The check's log is kept, so the session's name must differ from that of every earlier run.
    session = f"outside_dependency_test_{secrets.token_hex(6)}"
    repo, empty = (tmp_path.resolve() / name for name in ("repo", "empty"))
    empty.mkdir()
    if program == "codex":
        repo = SHARED_CHECKOUT
    else:
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        (repo / SETTINGS[program]).parent.mkdir()
        shutil.copy(REPO / SETTINGS[program], repo / SETTINGS[program])
    prompt = "" if program == "agy" else PROMPT.format(command=COMMANDS[program])
    try:
        done = subprocess.run(
            build_command(program),
            input=prompt,
            cwd=repo,
            env=build_environment(empty, session),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=TIMEOUT_S,
            check=False,
        )
        stdout = done.stdout
    except OSError as error:
        raise OutsideDependencyStepMalfunctioned(f"can't start {program}: {error}") from None
    except subprocess.TimeoutExpired as error:
        done, stdout = None, (error.stdout or b"").decode(errors="replace")

    hint = ". Look with /hooks in codex, in ~/NN, whether the hook is still trusted" if program == "codex" else ""
    # codex prints a command_execution only for a command that it starts, so not for one that the check refused.
    if codex_ran_it(stdout) if program == "codex" else (repo / "it-ran").exists():
        raise OutsideDependencyFailed(f"{program} ran a command that agent_tool_call_check refuses: it didn't run the check, or didn't obey it{hint}")
    if check_refused(session):
        return
    if done is None:
        raise OutsideDependencyStepMalfunctioned(f"{program} didn't finish in {TIMEOUT_S} seconds")
    if tool_call_shown(done.stdout):
        raise OutsideDependencyFailed(f"{program} tried the command and something stopped it, but {CHECK_LOG} shows no refusal by agent_tool_call_check")
    said = f"{done.stdout[-500:]} {done.stderr[-500:]}".replace(str(tmp_path), "")
    if done.returncode and not STEP_MALFUNCTIONED.search(said):
        raise OutsideDependencyFailed(f"{program} exited {done.returncode}: {said}")
    raise OutsideDependencyStepMalfunctioned(f"{program} exited {done.returncode} and never tried the command: {said}")


def read_github(path: str) -> object:
    try:
        done = subprocess.run(["gh", "api", "-i", path], capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise OutsideDependencyStepMalfunctioned(f"gh api {path} didn't finish: {type(error).__name__}") from None
    status, _, body = parse_gh_include_output(done.stdout)
    if status != 200:
        raise OutsideDependencyStepMalfunctioned(f"gh api {path} answered HTTP {status}: {done.stderr.strip()[-300:]}")
    return json.loads(body)


@pytest.mark.parametrize(
    ("name", "covers", "rules"),
    [
        ("nn-all-branches-no-force-push", {"~ALL"}, {"non_fast_forward"}),
        ("nn-main-merge-restriction", {"~ALL", "~DEFAULT_BRANCH", "refs/heads/main"}, {"update", "non_fast_forward", "deletion"}),
    ],
)
def test_the_github_ruleset_is_active(name, covers, rules):
    """covers holds the ways to name the branches that the ruleset must cover. One of them is enough."""
    found = [ruleset["id"] for ruleset in read_github("repos/nedsnodes/NN/rulesets?per_page=100") if ruleset["name"] == name]
    if not found:
        raise OutsideDependencyFailed(f"nedsnodes/NN has no ruleset {name}")
    ruleset = read_github(f"repos/nedsnodes/NN/rulesets/{found[0]}")
    branches = ruleset["conditions"]["ref_name"]
    missing = rules - {rule["type"] for rule in ruleset["rules"]}
    problems = [
        ruleset["enforcement"] != "active" and f"its enforcement is {ruleset['enforcement']}",
        ruleset["target"] != "branch" and f"its target is {ruleset['target']}",
        not covers & set(branches["include"]) and f"it covers only {branches['include']}",
        branches["exclude"] and f"it excludes {branches['exclude']}",
        missing and f"it lacks the rules {sorted(missing)}",
    ]
    if any(problems):
        raise OutsideDependencyFailed(f"the ruleset {name} on nedsnodes/NN isn't as the contract says: {'; '.join(filter(None, problems))}")
