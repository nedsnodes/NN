"""Pre-tool hook for Claude Code, Codex and Antigravity: refuse a call that would break NN's checkout rules, and say what to do instead.

It also refuses an rm that would delete from / if a variable were empty.

Usage (from .claude/settings.json, .codex/hooks.json and .agents/hooks.json; stdin is the CLI's JSON input):
    python3 ~/NN/src/nn/design_to_main/git_and_github/agent_tool_call_check/agent_tool_call_check.py

It runs ~/NN's copy, so a branch can't change its own check. It looks at shell commands and at file-edit tools, and refuses:
  - a change to a file in ~/NN, or a git command that would commit there or take it off main;
  - a change to a file in another agent's worktree, or a git command that changes that worktree or removes it by force;
  - a git command in NN's checkouts that skips NN's Git hooks (--no-verify, or -n on commit);
  - in any folder, rm $VAR/*, or another wildcard or a brace list right after $VAR/. Claude Code refuses most of these itself, but only
    after waiting 2 minutes for an approval. "${VAR:?}"/* goes through.
Reading is always allowed, and so is repairing ~/NN: git restore, reset, clean, stash, a switch to main, a fast-forward.

Whose worktree: ~/NN-worktrees/FOLDER belongs to the agent FOLDER is named for: FOLDER is AGENT, or AGENT and a suffix, and
- and _ count as the same. The agent making the call is the one named_agent_start named (Claude Code only), else the one
whose worktree the session is in. In a session that is in neither, only the ~/NN, Git hook and rm rules apply.

shfmt, an open source shell parser, parses the commands. Install it once on each machine: uv tool install shfmt-py==4.3.0
The check follows cd, simple variables and subshells. It can't see a file written by a program (python, a script), a
path that is only known when the command runs, or a command sent over ssh.

It stops slips that agents have really made, not every way to write a command: add a form only when an agent has run it.

It fails open: if it can't parse or crashes, the call goes ahead. Refusals and failures are logged, without the command,
in ~/.local/state/nn-agents/agent_tool_call_check.jsonl. It is stdlib only and runs on the Mac's own python3 (3.9).
"""

from __future__ import annotations

import itertools
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

AGENT_NAME_VARIABLE = "CLAUDE_REMOTE_CONTROL_SESSION_NAME_PREFIX"
SHFMT_TIME_LIMIT_S = 5
PATCH_FILE = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.MULTILINE)
WRITE_REDIRECTS = {">", ">>", "&>", "&>>", ">|", "<>"}
OPTIONS_WITH_VALUE = {"mkdir": ("-m",), "touch": ("-d", "-r", "-t")}
CHANGES_EVERY_PATH = {"chmod", "mkdir", "mv", "rm", "rmdir", "tee", "touch"}
CHANGES_LAST_PATH = {"cp", "ln", "rsync"}
ROOT_WILDCARD = re.compile(r"/+(?:[*?\[]|\{[^}]*(?:,|\.\.))")  # what follows $VAR in rm $VAR/*, $VAR/[ab].txt or $VAR/{a,b}
GIT_OPTIONS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}
GIT_CHANGES_SHARED_CHECKOUT = {"add", "am", "apply", "cherry-pick", "commit", "merge", "mv", "rebase", "revert", "rm"}
GIT_CHANGES_WORKTREE = GIT_CHANGES_SHARED_CHECKOUT | {"checkout", "clean", "pull", "push", "reset", "restore", "stash", "switch"}


def normalize_name(name: str) -> str:
    return name.replace("-", "_")


def folder_belongs_to(folder: str, agent: str) -> bool:
    rest = (normalize_name(folder) + "_").partition(normalize_name(agent) + "_")
    return rest[0] == "" and rest[1] != "" and not re.fullmatch(r"\d+_", rest[2])  # AGENT_2 is another agent; AGENT-86-hook is AGENT's


class Checkouts:
    """Where NN's checkouts are, and which of them the calling agent may change."""

    def __init__(self, home: Path, agent_name: str | None, session_folders: list[str]):
        self.home = home
        self.shared = home / "NN"
        self.worktrees = home / "NN-worktrees"
        self.agent_name = agent_name
        self.session_folder = None
        for folder in session_folders:
            self.session_folder = self.session_folder or self.worktree_folder(Path(folder))
        self.me = agent_name or self.session_folder or "AGENT"

    def worktree_folder(self, path: Path) -> str | None:
        return path.relative_to(self.worktrees).parts[0] if self.worktrees in path.parents else None

    def is_shared(self, path: Path) -> bool:
        if path != self.shared and self.shared not in path.parents:
            return False
        return path.relative_to(self.shared).parts[:1] not in ((".venv",), (".git",))

    def other_agents_folder(self, path: Path) -> str | None:
        folder = self.worktree_folder(path)
        if folder is None:
            return None
        if self.agent_name:
            return None if folder_belongs_to(folder, self.agent_name) else folder
        if self.session_folder is None or folder_belongs_to(folder, self.session_folder) or folder_belongs_to(self.session_folder, folder):
            return None
        return folder

    def is_nn(self, path: Path) -> bool:
        return self.is_shared(path) or self.worktree_folder(path) is not None

    def file_refusal(self, path: Path) -> str | None:
        """Why this file must not be changed, or None."""
        if self.is_shared(path):
            return (
                f"this would change {path}. {self.shared} is the shared checkout, which stays on main and is never edited: other agents and running tools use its files.\n"
                f"Change your own copy, {self.worktrees / self.me / path.relative_to(self.shared)}, on a branch named {self.me}/TASK.\n"
                f"If you are undoing a stray change in {self.shared}, use git -C {self.shared} restore FILE, or git -C {self.shared} clean -f FILE for a new file.\n"
                f"To delete ignored files there, such as a cache: git -C {self.shared} clean -ndX -- PATH lists them, and -fdX instead of -ndX deletes them."
            )
        folder = self.other_agents_folder(path)
        if folder is None or not (self.worktrees / folder).is_dir():  # a loose file beside the worktrees is nobody's
            return None
        return (
            f"this would change {path}, in another agent's worktree ({folder}); you are {self.me}. Its owner may have work there that you can't see.\n"
            f"If its owner should make the change, ask them (the call-agent skill says how). Otherwise make it in your own worktree, {self.worktrees / self.me}."
        )


class ShellCheck:
    """Walks shfmt's syntax tree in the order the shell runs it, following cd and simple variables. A value it can't know is None."""

    def __init__(self, checkouts: Checkouts, shfmt: str, shfmt_time_limit_s: float):
        self.checkouts = checkouts
        self.shfmt = shfmt
        self.shfmt_time_limit_s = shfmt_time_limit_s

    def refusal(self, command: str, cwd: Path | None) -> str | None:
        done = subprocess.run(
            [self.shfmt, "--to-json", "-ln", "bash"], input=command, capture_output=True, text=True, timeout=self.shfmt_time_limit_s, check=False
        )
        if done.returncode != 0:
            raise ValueError("shfmt could not parse the command")  # its message can quote the command, so it is not logged
        state = {"cwd": cwd, "variables": {"HOME": str(self.checkouts.home)}}
        return self.walk(json.loads(done.stdout), state)

    def walk(self, node, state: dict) -> str | None:
        if isinstance(node, list):
            return next((refusal for refusal in (self.walk(item, state) for item in node) if refusal), None)
        if not isinstance(node, dict):
            return None
        kind = node.get("Type")
        if kind in ("Subshell", "CmdSubst", "ProcSubst", "FuncDecl") or node.get("Background") or node.get("Op") in ("|", "|&"):
            state = {"cwd": state["cwd"], "variables": dict(state["variables"])}
        if kind == "WordIter":  # a loop's variable has many values
            state["variables"].pop((node.get("Name") or {}).get("Value"), None)
        for redirect in node.get("Redirs") or []:
            if redirect.get("Op") in WRITE_REDIRECTS:
                refusal = self.path_refusal(self.word(redirect.get("Word"), state), state)
                if refusal:
                    return refusal
        refusal = self.walk(list(node.values()), state)
        if refusal:
            return refusal
        if kind == "DeclClause":  # export, local, declare
            self.assign(node.get("Args"), state)
        if kind != "CallExpr":
            return None
        words = [self.word(word, state) for word in node.get("Args") or []]
        if not words:
            self.assign(node.get("Assigns"), state)
            return None
        return self.call_refusal(words, state) or self.unguarded_rm_refusal(words, node["Args"])

    def assign(self, assigns: list | None, state: dict) -> None:
        for assign in assigns or []:
            if assign.get("Name") and assign.get("Value"):
                state["variables"][assign["Name"]["Value"]] = self.word(assign["Value"], state)

    def word(self, word: dict | None, state: dict) -> str | None:
        """The text of a word, or None if only running the command would tell."""
        parts = (word or {}).get("Parts") or []
        texts = [self.part(part, state) for part in parts]
        if not texts or None in texts:
            return None
        text = "".join(texts)
        if parts[0].get("Type") == "Lit" and (text == "~" or text.startswith("~/")):
            text = str(self.checkouts.home) + text[1:]
        return text

    def part(self, part: dict, state: dict) -> str | None:
        kind = part.get("Type")
        if kind == "Lit":
            return re.sub(r"\\(.)", r"\1", part["Value"])
        if kind == "SglQuoted":
            return part.get("Value", "")
        if kind == "DblQuoted":
            texts = [self.part(inner, state) for inner in part.get("Parts") or []]
            return None if None in texts else "".join(texts)
        if self.is_variable(part):
            return state["variables"].get(part["Param"]["Value"])
        return None

    @staticmethod
    def is_variable(part: dict) -> bool:
        """Whether this is $VAR or ${VAR}, with nothing else in the braces."""
        return part.get("Type") == "ParamExp" and set(part) <= {"Type", "Pos", "End", "Dollar", "Rbrace", "Short", "Param"}

    def unguarded_rm_refusal(self, words: list, nodes: list) -> str | None:
        """Why this rm must not run, if an empty variable would make it delete from /. words are the texts of nodes, the syntax tree's words.

        The variable's value doesn't matter: Claude Code refuses these even where the same command sets it."""
        if not words or os.path.basename(words[0] or "") != "rm":
            return None
        for node in nodes[1:]:
            first, *rest = node["Parts"]
            if first.get("Type") == "DblQuoted" and first.get("Parts"):  # "$VAR"/* or "$VAR/"*
                first, *quoted = first["Parts"]
                if any(part.get("Type") != "Lit" or part["Value"].strip("/") for part in quoted):
                    continue
                rest = quoted + rest
            after = "".join(part["Value"] for part in itertools.takewhile(lambda part: part.get("Type") == "Lit", rest))
            if self.is_variable(first) and ROOT_WILDCARD.match(after):
                name = first["Param"]["Value"]
                return (
                    f"if ${name} were empty, this rm could delete from /. Claude Code refuses most such commands too, but only after 2 minutes.\n"
                    f'Write "${{{name}:?}}"/ instead of ${name}/, with the wildcard outside the quotes, as in "${{{name}:?}}"/*, or write the folder\'s full path.'
                )
        return None

    def resolve(self, text: str | None, cwd: Path | None) -> Path | None:
        if not text or (cwd is None and not text.startswith("/")):
            return None
        return Path(os.path.normpath(text if text.startswith("/") else cwd / text))

    def path_refusal(self, text: str | None, state: dict) -> str | None:
        path = self.resolve(text, state["cwd"])
        return self.checkouts.file_refusal(path) if path else None

    def call_refusal(self, words: list, state: dict) -> str | None:
        if not words or words[0] is None:
            return None
        name, arguments = os.path.basename(words[0]), words[1:]
        with_value = OPTIONS_WITH_VALUE.get(name, ())
        plain = [word for before, word in zip([None, *arguments], arguments) if word and not word.startswith("-") and before not in with_value]
        if name == "cd":
            state["cwd"] = self.resolve(plain[0], state["cwd"]) if plain else (self.checkouts.home if not arguments else None)
            return None
        if name == "git":
            return self.git_refusal(arguments, state)
        if name in CHANGES_EVERY_PATH:
            targets = plain[1:] if name == "chmod" and not any(re.match(r"-[rwxXst]", word or "") for word in arguments) else plain
        elif name in CHANGES_LAST_PATH:
            named = [word for word in arguments if word is None or not word.startswith("-")]  # an unknown word is a path too
            targets = named[-1:] if len(named) > 1 else []
            if name == "rsync" and targets and ":" in (targets[0] or ""):  # on another machine
                return None
        elif name in ("sed", "perl") and any(re.match(r"-(?![MmI])[a-zA-Z0-9]*i|--in-place", word or "") for word in arguments):
            paths = [(word, self.resolve(word, state["cwd"])) for word in plain]
            targets = [word for word, path in paths if path and path.is_file()]  # the script is a word too, but not a file
        else:
            return None
        return next((refusal for refusal in (self.path_refusal(target, state) for target in targets) if refusal), None)

    def git_refusal(self, arguments: list, state: dict) -> str | None:
        folder = state["cwd"]
        while arguments and arguments[0] and arguments[0].startswith("-"):
            if arguments[0] in GIT_OPTIONS_WITH_VALUE and len(arguments) > 1:
                if arguments[0] == "-C":
                    folder = self.resolve(arguments[1], folder)
                arguments = arguments[1:]
            arguments = arguments[1:]
        if not arguments or arguments[0] is None:
            return None
        verb, rest = arguments[0], [word or "" for word in arguments[1:]]
        return self.git_checkout_refusal(verb, rest, folder) if folder else None

    @staticmethod
    def hooks_refusal(verb: str) -> str:
        return (
            f"this git {verb} would skip NN's Git hooks, which stop commits to the wrong branch and pushes that publish a secret.\n"
            "Run it without --no-verify or -n. If a hook then refuses it, do what its message says.\n"
            "If you think the hook is wrong, tell git_and_github_manager (the call-agent skill says how), and don't work around it."
        )

    def git_checkout_refusal(self, verb: str, rest: list, folder: Path) -> str | None:
        """Why git must not run this in the checkout that holds folder, or None."""
        if verb == "worktree" and rest[:1] and rest[0] in ("remove", "move"):
            is_forced = rest[0] == "move" or any(re.fullmatch(r"--force|-f+", word) for word in rest)
            paths = [self.resolve(word, folder) for word in rest[1:] if not word.startswith("-")]
            named = [self.checkouts.worktrees / path.name for path in paths if path and not path.is_dir()]  # git also takes a worktree's folder name alone
            paths += [path for path in named if path.is_dir()]
            others = [other for other in (self.checkouts.other_agents_folder(path / "x") for path in paths if path) if other]
            if others and is_forced:
                return (
                    f"{others[0]} is another agent's worktree; you are {self.checkouts.me}. Its owner may have uncommitted work there.\n"
                    "Ask them (the call-agent skill says how), or run git worktree remove without --force, which refuses if there are uncommitted files."
                )
            return None
        if not self.checkouts.is_nn(folder):
            return None
        if self.skips_hooks(verb, rest):
            return self.hooks_refusal(verb)
        named = [word for word in rest if not word.startswith("-")]
        is_shared = self.checkouts.is_shared(folder)
        if is_shared:
            leaves_main = (verb in ("switch", "checkout") and "--" not in rest and (named != ["main"] or {"--detach", "-d"} & set(rest))) or (
                verb == "pull" and len(named) > 1 and named[1:] != ["main"]
            )
            is_check = verb in ("apply", "add") and {"--check", "--dry-run", "-n", "--stat"} & set(rest)
            if not leaves_main and (
                verb not in GIT_CHANGES_SHARED_CHECKOUT or is_check or {"--abort", "--quit"} & set(rest) or (verb == "merge" and "--ff-only" in rest)
            ):
                return None
            me = self.checkouts.me
            return (
                f"this git {verb} would change {self.checkouts.shared}, the shared checkout, which stays on main: other agents and running tools use its files.\n"
                f"Run it in your own worktree: cd {self.checkouts.worktrees / me}\n"
                f"To start a branch there: git fetch origin && git switch --no-track --create {me}/TASK origin/main\n"
                f"To bring the shared checkout up to date: git -C {self.checkouts.shared} pull --ff-only"
            )
        owner = self.checkouts.other_agents_folder(folder / "x")
        if owner and verb in GIT_CHANGES_WORKTREE and rest[:1] not in (["list"], ["show"]):
            return (
                f"this git {verb} would change another agent's worktree ({owner}); you are {self.checkouts.me}.\n"
                f"Ask its owner to do it (the call-agent skill says how), or work in your own worktree, {self.checkouts.worktrees / self.checkouts.me}.\n"
                f"To read that agent's work: git -C {self.checkouts.worktrees / owner} log, diff or show."
            )
        return None

    @staticmethod
    def skips_hooks(verb: str, rest: list) -> bool:
        options, takes_value = [], False
        for word in rest:
            if word == "--":
                break
            if not takes_value and word.startswith("-"):
                options.append(word)
            takes_value = verb == "commit" and not takes_value and (word in ("--message", "--file") or bool(re.fullmatch(r"-[^-mFCct]*[mFCct]", word)))
        if verb == "commit" and any(re.match(r"-[aqsvepiozS]*n", option) for option in options):
            return True
        return verb in ("commit", "push", "merge", "am", "pull", "rebase") and "--no-verify" in options


def check_call(call: dict, home: Path, environ, shfmt: str | None, hook_folder: str = "", shfmt_time_limit_s: float = SHFMT_TIME_LIMIT_S) -> str | None:
    """Why this tool call must not run, or None. call is the hook input of any of the three CLIs.

    hook_folder is where the CLI runs the hook: the session's folder. Codex's input has only the command's own folder, which may be anywhere.
    When shfmt takes longer than shfmt_time_limit_s, check_call raises, as for any other failure."""
    antigravity = call.get("toolCall")
    tool = antigravity["name"] if antigravity else call.get("tool_name")
    arguments = (antigravity["args"] if antigravity else call.get("tool_input")) or {}
    cwd = arguments.get("Cwd") or call.get("cwd") or ""
    session_folders = [environ.get("CLAUDE_PROJECT_DIR") or "", hook_folder, call.get("cwd") or ""]
    checkouts = Checkouts(home, environ.get(AGENT_NAME_VARIABLE) or None, session_folders)
    if tool in ("Bash", "run_command"):
        if shfmt is None:
            raise FileNotFoundError("shfmt is not installed; run: uv tool install shfmt-py==4.3.0")
        return ShellCheck(checkouts, shfmt, shfmt_time_limit_s).refusal(
            arguments.get("command") or arguments.get("CommandLine") or "", Path(cwd) if cwd else None
        )
    if tool == "apply_patch":
        paths = PATCH_FILE.findall(arguments.get("command") or "")
    else:
        paths = [arguments.get("file_path") or arguments.get("notebook_path") or arguments.get("Path")]
    resolved = [Path(os.path.normpath(os.path.join(cwd, path))) for path in paths if path]
    return next((refusal for refusal in map(checkouts.file_refusal, resolved) if refusal), None)


def write_log(home: Path, entry: dict) -> None:
    log_file = home / ".local" / "state" / "nn-agents" / "agent_tool_call_check.jsonl"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.open("a", encoding="utf-8") as log:
        log.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **entry}) + "\n")  # noqa: UP017 - python 3.9


def main() -> int:
    home = Path.home()
    try:
        call = json.load(sys.stdin)
        local_shfmt = home / ".local" / "bin" / "shfmt"
        refusal = check_call(call, home, os.environ, shutil.which("shfmt") or (str(local_shfmt) if local_shfmt.exists() else None), os.getcwd())
        if refusal is None:
            return 0
        reason = f"Refused by NN's agent_tool_call_check, and nothing was run: {refusal}"
        if "toolCall" in call:
            answer = {"decision": "deny", "reason": reason}
        else:
            answer = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}
        sys.stdout.write(json.dumps(answer))
        sys.stdout.flush()
        write_log(home, {"event": "refused", "agent": os.environ.get(AGENT_NAME_VARIABLE), "cwd": call.get("cwd"), "reason": refusal.splitlines()[0]})
    except Exception as error:  # noqa: BLE001 - fail open: a broken check must never stop an agent's work
        try:
            write_log(home, {"event": "failed", "error": repr(error)})
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
