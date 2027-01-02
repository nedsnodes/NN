"""Pre-tool hook for Claude Code, Codex and Antigravity: refuse a call that would break NN's checkout rules, and say what to do instead.

It also refuses an rm that would delete from / if a variable were empty.

Usage (from .claude/settings.json, .codex/hooks.json and .agents/hooks.json; stdin is the CLI's JSON input):
    python3 ~/NN/src/nn/design_to_main/git_and_github/agent_tool_call_check/agent_tool_call_check.py

It runs ~/NN's copy, so a branch can't change its own check. It looks at shell commands and at file-edit tools, and refuses:
  - a change to a file in ~/NN, the shared checkout, but not in the worktrees that Claude Code makes for subagents in ~/NN/.claude/worktrees;
  - a git command in NN's checkouts that skips NN's Git hooks (--no-verify, or -n on commit);
  - in any folder, rm $VAR/*, or another wildcard, a brace list or a whole name from a second variable ($VAR/$NAME) right after $VAR/.
    Claude Code refuses most of these itself, but only after waiting 2 minutes for an approval. "${VAR:?}"/* goes through.
    In Claude Code, the hook doesn't refuse such an rm if that is all that is wrong: it writes the :? into the command, lets it go on and
    says so. It never answers "allow", so Claude Code still checks the changed command itself. Codex changes a command only together with
    "allow", so codex, like Antigravity, gets the refusal;
  - in any folder, a recursive rm of $TMPDIR itself or $TMPDIR/*, unless the same command sets TMPDIR first. A named agent's $TMPDIR holds the
    socket through which messages reach its session, and a TMPDIR that an earlier call set is gone.
Reading is always allowed, and so is every git command that keeps the Git hooks.

shfmt, an open source shell parser, parses the commands. Install it once on each machine: uv tool install shfmt-py==4.3.0
The check follows cd, simple variables and subshells. It can't see a file written by a program (python, a script), a
path that is only known when the command runs, or a command sent over ssh.

Once per session, when an agent in Claude Code first searches past sessions' transcripts by hand with grep or rg, it names
transcript_search beside the call's result. It never does so in Codex or Antigravity.

Claude Code also runs it when a call needs a person's approval (PermissionRequest). If a subagent made the call and the session runs without
approvals (bypassPermissions), it refuses the call at once: nobody would see the question, and the subagent would wait for hours. It leaves
every other such question to the person, and never approves one.

During the one-week trial reader_report, it also asks half of the named agents' sessions in Claude Code, once each, to report NN pages and code
that send them the wrong way: when a session's shell commands have opened a third different one. The trial runs only between the start and the
end in ~/.config/nn-agents/reader_report_trial.json. After the trial, its code goes out again:
what has reader_report in its name, and what only that code uses.

Which sessions have had which text is in ~/.local/state/agent_tool_call_check/.

It stops slips that agents have really made, not every way to write a command: add a form only when an agent has run it.

It fails open: if it can't parse or crashes, the call goes ahead. Refusals, corrections, reminders and failures are logged, without the command,
in ~/.local/state/nn-agents/agent_tool_call_check.jsonl. It is stdlib only and runs on the Mac's own python3 (3.9).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))  # noqa: TID251 - it runs by its path on the system's python3, without the nn package
from git_and_github_messages__common import fill_message

AGENT_NAME_VARIABLE = "NN_AGENT_NAME"  # named_agent_start sets it
SHFMT_TIME_LIMIT_S = 5
PATCH_FILE = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.MULTILINE)
WRITE_REDIRECTS = {">", ">>", "&>", "&>>", ">|", "<>"}
OPTIONS_WITH_VALUE = {"mkdir": ("-m",), "touch": ("-d", "-r", "-t")}
CHANGES_EVERY_PATH = {"chmod", "mkdir", "mv", "rm", "rmdir", "tee", "touch"}
CHANGES_LAST_PATH = {"cp", "ln", "rsync"}
NAMED, NUMBERED, OTHER = "\0\1\2"  # in an rm path's shape: $VAR; $1 or $@; anything else that isn't unquoted text or a slash
UNGUARDED_RM_PATH = re.compile(rf"[{NAMED}{NUMBERED}]/+(?:[*?\[]|\{{[^}}{NAMED}{NUMBERED}{OTHER}]*(?:,|\.\.)|{NAMED}(?:/|$))")  # $VAR/*, $VAR/{a,b}, $VAR/$NAME
RECURSIVE = re.compile(r"-[a-zA-Z]*[rR][a-zA-Z]*|--recursive")
GIT_OPTIONS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}

TRANSCRIPT_SEARCH = 'uv run --project ~/NN python -m nn.operations.maintenance.transcript_search "WORDS" --days 3 --agent NAME'
TRANSCRIPT_FOLDER = re.compile(r"\.claude/projects|mac-transcripts")
SEARCH_PROGRAMS = {"grep", "egrep", "rg", "zgrep"}
RUNS_ANOTHER_PROGRAM = {"nice", "timeout", "xargs"}
COUNTS_OR_LISTS = re.compile(r"-[a-zA-Z]*c[a-zA-Z]*|--count|--files")
SEARCHES_JSON_STRUCTURE = re.compile(r"""\\*"\w+\\*"(?:\s*:|\W*$)|compact_boundary|Exit code|tool_use|isMeta""")  # "KEY":, or "VALUE" at the end

READER_REPORT_SETTINGS = ".config/nn-agents/reader_report_trial.json"
READER_REPORT_TEXT = (
    "If an NN page or NN code sends you the wrong way in this session, or is plainly wrong, report it and go on: "
    "uv run --project ~/NN python -m nn.pinfo.prose_review.reader_report save --where FILE_OR_DOC --quote 'EXACT WORDS' "
    "--problem 'WHAT YOU TOOK IT TO MEAN, OR WHAT IS WRONG'. Don't look for problems, and leave out style and whatever you are changing or "
    "reviewing yourself. If you can't go on safely, message the owner."
)
READER_REPORT_OPENED_FILES = 3
READER_REPORT_NOT_ASKED = {"nn-lifecycle-trial"}  # a test agent
HEADLESS_ENTRYPOINT = "sdk-cli"  # CLAUDE_CODE_ENTRYPOINT of claude -p, which runs forks and other tests under a named agent's name
VIEWS_FILES = re.compile(r"(?:^|[;&|(\n]|\bdo )\s*(?:cat|sed -n|head|tail|less|nl|awk)\b([^;|&\n<>]*)")
READS_DOC = re.compile(r"(?:nn-gdocs|\$\{?\w+\}?)(?: --account \S+)? read (?:\"([^\"]+)\"|'([^']+)'|([^\s;|&<>)]+))")
PAGE_OR_CODE = {".md", ".py", ".sh", ".mjs", ".js", ".ts"}
LISTS = {  # by title and by ID: read all the time, and no pages that explain something
    *("agent_tasks__list", "1soEP6eO4_YDuW_UIstUeK_8eqD76O47MftW0zzQamAI"),
    *("user_tasks__list", "1JwVH2cK_q--speeqpTgHwq6h-EL6-wSd0vu5blJsS_A"),
    *("agents_roster", "1E0LQ0sSd0QGLGxeWw-xxqinn7EcZW8-yRqug-B7SE3Y"),
}


class Checkouts:
    """Where NN's checkouts are, and which agent is calling."""

    def __init__(self, home: Path, agent_name: str | None, session_folders: list[str]):
        self.home = home
        self.shared = home / "NN"
        self.worktrees = home / "NN-worktrees"
        self.subagent_worktrees = self.shared / ".claude/worktrees"  # Claude Code makes those of isolated subagents here
        self.me = agent_name or next(filter(None, map(self.worktree_folder, map(Path, session_folders))), "AGENT")
        self.own_worktree = next(filter(None, map(self.subagent_worktree, map(Path, session_folders))), self.worktrees / self.me)

    def subagent_worktree(self, path: Path) -> Path | None:
        inside = self.subagent_worktrees in path.parents
        return self.subagent_worktrees / path.relative_to(self.subagent_worktrees).parts[0] if inside else None

    def worktree_folder(self, path: Path) -> str | None:
        return path.relative_to(self.worktrees).parts[0] if self.worktrees in path.parents else None

    def is_in_shared_folder(self, path: Path) -> bool:
        return path == self.shared or self.shared in path.parents

    def is_shared(self, path: Path) -> bool:
        """Whether this is a file of the shared checkout itself."""
        other_folders = (self.shared / ".venv", self.shared / ".git", self.subagent_worktrees)
        return self.is_in_shared_folder(path) and not any(folder == path or folder in path.parents for folder in other_folders)

    def is_nn(self, path: Path) -> bool:
        return self.is_in_shared_folder(path) or self.worktree_folder(path) is not None

    def file_refusal(self, path: Path) -> str | None:
        """Why this file must not be changed, or None."""
        if not self.is_shared(path):
            return None
        return fill_message(
            "change_in_shared_checkout", file=path, shared=self.shared, own_copy=self.own_worktree / path.relative_to(self.shared), agent=self.me
        )


class ShellCheck:
    """Walks shfmt's syntax tree in the order the shell runs it, following cd and simple variables. A value it can't know is None."""

    def __init__(self, checkouts: Checkouts, shfmt: str, shfmt_time_limit_s: float):
        self.checkouts = checkouts
        self.shfmt = shfmt
        self.shfmt_time_limit_s = shfmt_time_limit_s

    def parse(self, command: str) -> dict:
        done = subprocess.run(
            [self.shfmt, "--to-json", "-ln", "bash"], input=command, capture_output=True, text=True, timeout=self.shfmt_time_limit_s, check=False
        )
        if done.returncode != 0:
            raise ValueError("shfmt could not parse the command")  # its message can quote the command, so it is not logged
        return json.loads(done.stdout)

    def refusal(self, command: str, cwd: Path | None) -> str | None:
        return self.walk(self.parse(command), {"cwd": cwd, "variables": {"HOME": str(self.checkouts.home)}})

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
        return self.call_refusal(words, state) or self.tmpdir_rm_refusal(words, node["Args"], state) or self.unguarded_rm_refusal(words, node["Args"])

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
        if self.is_variable(part) or self.is_guarded_variable(part):
            return state["variables"].get(part["Param"]["Value"])
        return None

    @staticmethod
    def is_variable(part: dict) -> bool:
        """Whether this is $VAR or ${VAR}, with nothing else in the braces."""
        return part.get("Type") == "ParamExp" and set(part) <= {"Type", "Pos", "End", "Dollar", "Rbrace", "Short", "Param"}

    def is_guarded_variable(self, part: dict) -> bool:
        """Whether this is ${VAR:?} or ${VAR:?MESSAGE}. If the shell goes on, its value is VAR's."""
        plain = {key: value for key, value in part.items() if key != "Exp"}
        return (part.get("Exp") or {}).get("Op") == ":?" and self.is_variable(plain)

    def guarded_rm_command(self, command: str) -> tuple[str, list[str]]:
        """The command with :? in each variable that makes unguarded_rm_refusal refuse an rm, and the names of those variables."""
        text = command.encode()  # shfmt counts in bytes
        found = {part["Pos"]["Offset"]: part for part in self.unguarded_rm_variables(self.parse(command))}
        for start in sorted(found, reverse=True):
            name, end = found[start]["Param"]["Value"], found[start]["End"]["Offset"]
            if text[start:end].decode() not in (f"${name}", f"${{{name}}}"):
                raise ValueError("shfmt's positions don't fit the command")
            text = text[:start] + f"${{{name}:?}}".encode() + text[end:]
        return text.decode(), list(dict.fromkeys(found[start]["Param"]["Value"] for start in sorted(found)))

    def unguarded_rm_variables(self, node) -> list[dict]:
        """The syntax tree's $VARs that need a guard, in every rm below this node."""
        if isinstance(node, list):
            return [part for item in node for part in self.unguarded_rm_variables(item)]
        if not isinstance(node, dict):
            return []
        found = self.unguarded_rm_variables(list(node.values()))
        words = node.get("Args") or [] if node.get("Type") == "CallExpr" else []
        if words and self.is_rm(self.word(words[0], {"variables": {}})):
            for word in words[1:]:
                unguarded = UNGUARDED_RM_PATH.match(self.path_shape(word["Parts"]))
                if unguarded:
                    found += self.variables(word["Parts"])[: 2 if NAMED in unguarded[0][1:] else 1]
        return found

    @staticmethod
    def is_rm(name: str | None) -> bool:
        return os.path.basename(name or "") == "rm"

    def tmpdir_rm_refusal(self, words: list, nodes: list, state: dict) -> str | None:
        """Why this rm must not run, if it would delete the session's own $TMPDIR. words are the texts of nodes, the syntax tree's words."""
        if not self.is_rm(words[0]) or "TMPDIR" in state["variables"] or not any(RECURSIVE.fullmatch(word or "") for word in words[1:]):
            return None
        return fill_message("rm_of_tmpdir") if any(self.is_whole_tmpdir(node["Parts"]) for node in nodes[1:]) else None

    def is_whole_tmpdir(self, parts: list) -> bool:
        """Whether a word is $TMPDIR, ${TMPDIR} or ${TMPDIR:?}, alone or with / or /* behind it, in quotes or not."""
        first, *others = [inner for part in parts for inner in (part.get("Parts") or [] if part.get("Type") == "DblQuoted" else [part])] or [{}]
        if not (self.is_variable(first) or self.is_guarded_variable(first)) or first["Param"]["Value"] != "TMPDIR":
            return False
        return all(part.get("Type") == "Lit" for part in others) and bool(re.fullmatch(r"(/+\*?)?", "".join(part["Value"] for part in others)))

    def unguarded_rm_refusal(self, words: list, nodes: list) -> str | None:
        """Why this rm must not run, if an empty variable would make it delete from /. words are the texts of nodes, the syntax tree's words.

        The variable's value doesn't matter: Claude Code refuses these even where the same command sets it."""
        if not words or not self.is_rm(words[0]):
            return None
        for node in nodes[1:]:
            unguarded = UNGUARDED_RM_PATH.match(self.path_shape(node["Parts"]))
            if not unguarded:
                continue
            name, *others = [part["Param"]["Value"] for part in self.variables(node["Parts"])]
            if NAMED in unguarded[0][1:]:  # $VAR/$NAME
                rewrite = fill_message("rm_rewrite_for_two_variables", name=name, second_name=others[0])
            else:
                rewrite = fill_message("rm_rewrite_for_wildcard", name=name)
            return fill_message("rm_after_variable", name=name, rewrite=rewrite)
        return None

    def variables(self, parts: list) -> list[dict]:
        """The syntax tree's parts for a word's $VARs, in order, inside double quotes too."""
        found = []
        for part in parts:
            if part.get("Type") == "DblQuoted":
                found += self.variables(part.get("Parts") or [])
            elif self.is_variable(part):
                found.append(part)
        return found

    def path_shape(self, parts: list, quoted: bool = False) -> str:
        """A word with one character for each variable, so that a pattern can tell $VAR/* from "$VAR/*" and $VAR/$NAME from $VAR/a."""
        shape = ""
        for part in parts:
            if part.get("Type") == "DblQuoted":
                shape += self.path_shape(part.get("Parts") or [], quoted=True)
            elif part.get("Type") == "Lit":
                shape += re.sub("[^/]", OTHER, part["Value"]) if quoted else part["Value"]
            elif self.is_variable(part):
                shape += NAMED if part["Param"]["Value"].isidentifier() else NUMBERED
            else:
                shape += OTHER
        return shape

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
        if folder is None or not self.checkouts.is_nn(folder) or not self.skips_hooks(verb, rest):
            return None
        return fill_message("git_command_skips_hooks", verb=verb)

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


class TranscriptSearchCheck:
    """Whether a shell command searches past sessions' transcripts for words with grep or rg.

    It reads the words as written, so it knows a path such as ~/.claude/projects/$FOLDER/*.jsonl without knowing the variable."""

    def __init__(self, command: str, tree: dict):
        self.text = command.encode()  # shfmt counts in bytes
        self.variables: set[str] = set()  # those that hold a path to transcripts
        self.in_transcripts = False  # after a cd into their folder
        self.found = self.walk(tree)

    def walk(self, node) -> bool:
        if isinstance(node, list):
            return any(self.walk(item) for item in node)
        if not isinstance(node, dict):
            return False
        if node.get("Type") == "CallExpr" and node.get("Args") and self.is_search([self.source(word) for word in node["Args"]]):
            return True
        if node.get("Name") and node.get("Value") and self.is_transcripts(self.source(node["Value"])):  # NAME=PATH
            self.variables.add(node["Name"]["Value"])
        return self.walk(list(node.values()))

    def source(self, word: dict) -> str:
        """The word as written, without quotes around the whole of it."""
        text = self.text[word["Pos"]["Offset"] : word["End"]["Offset"]].decode()
        return text[1:-1] if len(text) > 1 and text[0] == text[-1] and text[0] in "\"'" else text

    def is_transcripts(self, word: str) -> bool:
        """Whether this word names transcripts: a .jsonl file, a wildcard or a folder. Saved tool results and other files there don't count."""
        path = word.replace('"', "").replace("'", "")
        named = TRANSCRIPT_FOLDER.search(path) or any(re.search(rf"\$\{{?{name}\b", path) for name in self.variables)
        return bool(named) and "/tool-results" not in path and os.path.splitext(path)[1] in ("", ".jsonl", ".*")

    def is_search(self, words: list[str]) -> bool:
        if words[0] == "cd":
            self.in_transcripts = len(words) > 1 and self.is_transcripts(words[1])
        if words[0] in RUNS_ANOTHER_PROGRAM:
            words = words[next((index for index, word in enumerate(words) if word in SEARCH_PROGRAMS), 0) :]
        if words[0] not in SEARCH_PROGRAMS:
            return False
        if any(COUNTS_OR_LISTS.fullmatch(word) or SEARCHES_JSON_STRUCTURE.search(word) for word in words):
            return False
        plain = [word for word in words[1:] if not word.startswith("-")]
        files = plain if {"-e", "-f"} & set(words) else plain[1:]  # without -e or -f, the first is the pattern
        if self.in_transcripts and (any(".jsonl" in word for word in words) or {".", "./"} & set(files)):
            return True
        return any(self.is_transcripts(word) for word in files)


def call_parts(call: dict) -> tuple[str | None, dict, str]:
    """The tool's name, its arguments and the folder it runs in, from the hook input of any of the three CLIs."""
    antigravity = call.get("toolCall")
    tool = antigravity["name"] if antigravity else call.get("tool_name")
    arguments = (antigravity["args"] if antigravity else call.get("tool_input")) or {}
    return tool, arguments, arguments.get("Cwd") or call.get("cwd") or ""


def edited_paths(tool: str | None, arguments: dict) -> list[str]:
    """The files that a file-edit tool's call names, as written there."""
    if tool == "apply_patch":
        return PATCH_FILE.findall(arguments.get("command") or "")
    path = arguments.get("file_path") or arguments.get("notebook_path") or arguments.get("Path")
    return [path] if path else []


def check_call(call: dict, home: Path, environ, shfmt: str | None, hook_folder: str = "", shfmt_time_limit_s: float = SHFMT_TIME_LIMIT_S) -> str | None:
    """Why this tool call must not run, or None. call is the hook input of any of the three CLIs.

    hook_folder is where the CLI runs the hook: the session's folder. Codex's input has only the command's own folder, which may be anywhere.
    When shfmt takes longer than shfmt_time_limit_s, check_call raises, as for any other failure."""
    tool, arguments, cwd = call_parts(call)
    session_folders = [environ.get("CLAUDE_PROJECT_DIR") or "", hook_folder, call.get("cwd") or ""]
    checkouts = Checkouts(home, environ.get(AGENT_NAME_VARIABLE) or None, session_folders)
    if tool in ("Bash", "run_command"):
        if shfmt is None:
            raise FileNotFoundError("shfmt is not installed; run: uv tool install shfmt-py==4.3.0")
        return ShellCheck(checkouts, shfmt, shfmt_time_limit_s).refusal(
            arguments.get("command") or arguments.get("CommandLine") or "", Path(cwd) if cwd else None
        )
    resolved = [Path(os.path.normpath(os.path.join(cwd, path))) for path in edited_paths(tool, arguments)]
    return next((refusal for refusal in map(checkouts.file_refusal, resolved) if refusal), None)


def is_claude_code_shell_call(call: dict, environ) -> bool:
    return "toolCall" not in call and call.get("tool_name") == "Bash" and bool(environ.get("CLAUDE_PROJECT_DIR"))  # only Claude Code sets it


def correct_call(call: dict, home: Path, environ, shfmt: str | None, hook_folder: str = "") -> tuple[dict, str] | None:
    """For a refused call: the tool's input with every unguarded rm corrected, and what to tell the agent. None if the call must stay refused."""
    if not is_claude_code_shell_call(call, environ) or shfmt is None:
        return None
    shell_check = ShellCheck(Checkouts(home, None, []), shfmt, SHFMT_TIME_LIMIT_S)
    command, names = shell_check.guarded_rm_command(call["tool_input"]["command"])
    corrected = {**call["tool_input"], "command": command}
    if not names or check_call({**call, "tool_input": corrected}, home, environ, shfmt, hook_folder):
        return None
    guards = " and ".join(f"${{{name}:?}} instead of ${name}" for name in names)
    return corrected, fill_message("rm_corrected", guards=guards)


def session_marker(call: dict, home: Path, ending: str) -> Path | None:
    """The file that records something about this session, or None without a session ID. A subagent counts as a session of its own."""
    session = "__".join(filter(None, (call.get("session_id"), call.get("agent_id"))))
    return home / ".local" / "state" / "agent_tool_call_check" / f"{session}__{ending}" if session else None


def record_session(marker: Path) -> bool:
    """Whether this call is the first to record the session: another call of the same turn may have come first."""
    marker.parent.mkdir(parents=True, exist_ok=True)
    try:
        marker.touch(exist_ok=False)
    except FileExistsError:
        return False
    return True


def transcript_search_reminder_or_none(call: dict, home: Path, environ, shfmt: str | None, platform: str = sys.platform) -> str | None:
    """The reminder for a session's first search of transcripts by hand, or None; records the session. Only in Claude Code."""
    if not is_claude_code_shell_call(call, environ) or shfmt is None:
        return None
    command = call["tool_input"].get("command") or ""
    marker = session_marker(call, home, "transcript_search")
    if not TRANSCRIPT_FOLDER.search(command) or "transcript_search" in command or not marker or marker.exists():
        return None
    tree = ShellCheck(Checkouts(home, None, []), shfmt, SHFMT_TIME_LIMIT_S).parse(command)
    if not TranscriptSearchCheck(command, tree).found or not record_session(marker):
        return None
    run = f"ssh nedlern@ned-box '{TRANSCRIPT_SEARCH}'" if platform == "darwin" else TRANSCRIPT_SEARCH
    return fill_message("transcript_search_reminder", command=run)


def half_of_session(session_id: str) -> str:
    """A or B: a copy of reader_report's function, because this file runs on the standard library alone."""
    return "B" if hashlib.sha256(f"reader_report_trial:{session_id}".encode()).digest()[0] % 2 else "A"


def reader_report_trial_runs(home: Path) -> bool:
    """Whether the trial's week is going on. Raises an exception if its settings can't be used."""
    settings_file = home / READER_REPORT_SETTINGS
    if not settings_file.exists():
        return False
    settings = json.loads(settings_file.read_text(encoding="utf-8"))
    return datetime.fromisoformat(settings["start"]) <= datetime.now(timezone.utc) < datetime.fromisoformat(settings["end"])  # noqa: UP017 - python 3.9


def opened_pages_and_code(command: str, home: Path) -> set[str]:
    """The NN pages and code files that a shell command seems to open: a rough match on its text."""
    opened = set()
    for word in " ".join(VIEWS_FILES.findall(command)).split():
        path = re.sub(r"^(?:~|\$HOME|\$\{HOME\})(?=/)", str(home), word.strip("\"'"))
        path = os.path.normpath(re.sub(rf"^{re.escape(str(home))}/(?:NN|NN-worktrees/[^/]+)/", "", path))
        name, ending = os.path.splitext(os.path.basename(path))
        if ending in PAGE_OR_CODE and not os.path.isabs(path) and (home / "NN" / path).is_file():
            is_page = ending == ".md" and name not in ("README", "SKILL")
            opened.add(name if is_page else os.path.realpath(home / "NN" / path))  # .claude/skills is a link to .agents/skills
    for doc in map("".join, READS_DOC.findall(command)):
        if not doc.startswith(("-", "$")):
            opened.add(re.sub(r".*/document/d/([\w-]+).*", r"\1", doc))
    return opened - LISTS


def reader_report_request_or_none(call: dict, home: Path, environ) -> str | None:
    """The trial's request, once per session of half A, when its commands have opened a third page or code file; records what they opened."""
    session, agent = call.get("session_id"), environ.get(AGENT_NAME_VARIABLE)
    if not is_claude_code_shell_call(call, environ) or not session or call.get("agent_id") or not agent or agent in READER_REPORT_NOT_ASKED:
        return None
    if environ.get("CLAUDE_CODE_ENTRYPOINT") == HEADLESS_ENTRYPOINT:
        return None
    asked = session_marker(call, home, "reader_report")
    if half_of_session(session) == "B" or not reader_report_trial_runs(home) or asked.exists():
        return None
    opened = opened_pages_and_code(call["tool_input"].get("command") or "", home)
    if not opened:
        return None
    record = session_marker(call, home, "reader_report_opened")
    record.parent.mkdir(parents=True, exist_ok=True)
    with record.open("a", encoding="utf-8") as lines:  # each call adds its lines in one write, so calls checked at the same time lose none
        lines.write("".join(f"{name}\n" for name in sorted(opened)))
    if len(set(record.read_text(encoding="utf-8").splitlines())) < READER_REPORT_OPENED_FILES:
        return None
    return READER_REPORT_TEXT if record_session(asked) else None


def write_log(home: Path, entry: dict) -> None:
    log_file = home / ".local" / "state" / "nn-agents" / "agent_tool_call_check.jsonl"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.open("a", encoding="utf-8") as log:
        log.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **entry}) + "\n")  # noqa: UP017 - python 3.9


def write_answer(output: dict) -> None:
    sys.stdout.write(json.dumps(output))
    sys.stdout.flush()


def refuse(call: dict, reason: str) -> None:
    """Refuse the call, in the form its CLI reads."""
    if "toolCall" in call:
        write_answer({"decision": "deny", "reason": reason})
    else:
        write_answer({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}})


def answer_approval_question(call: dict, home: Path) -> int:
    """Refuse a call for which Claude Code asks for approval, if a subagent made it in a session in which nobody expects such a question."""
    if not call.get("agent_id") or call.get("permission_mode") != "bypassPermissions":
        return 0
    message = fill_message("approval_question_of_subagent", tool=call.get("tool_name"))
    write_answer({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "deny", "message": message}}})
    try:
        write_log(home, log_entry("refused", call, message.splitlines()[0]))
    except OSError as error:
        log_failure(home, error)
    return 0


def log_entry(event: str, call: dict, reason: str) -> dict:
    return {"event": event, "agent": os.environ.get(AGENT_NAME_VARIABLE), "cwd": call.get("cwd"), "reason": reason}


def log_failure(home: Path, error: Exception) -> None:
    try:
        write_log(home, {"event": "failed", "error": repr(error)})
    except OSError:
        pass


def main() -> int:
    home = Path.home()
    call = {}
    refusal = correction = shfmt = None
    try:
        call = json.load(sys.stdin)
        if call.get("hook_event_name") == "PermissionRequest":
            return answer_approval_question(call, home)
        local_shfmt = home / ".local" / "bin" / "shfmt"
        shfmt = shutil.which("shfmt") or (str(local_shfmt) if local_shfmt.exists() else None)
        refusal = check_call(call, home, os.environ, shfmt, os.getcwd())
        if refusal:
            try:
                correction = correct_call(call, home, os.environ, shfmt, os.getcwd())
            except Exception as error:  # noqa: BLE001 - then the refusal stands
                log_failure(home, error)
        if correction:
            write_log(home, log_entry("corrected", call, refusal.splitlines()[0]))
        elif refusal:
            refuse(call, f"Refused by NN's agent_tool_call_check, and nothing was run: {refusal}")
            write_log(home, log_entry("refused", call, refusal.splitlines()[0]))
    except Exception as error:  # noqa: BLE001 - fail open: a broken check must never stop an agent's work
        log_failure(home, error)
    if refusal and not correction:
        return 0
    texts = [correction[1]] if correction else ["NN's agent_tool_call_check didn't stop this call."]
    for reason, text_or_none in (
        ("transcript_search", lambda: transcript_search_reminder_or_none(call, home, os.environ, shfmt)),
        ("reader_report", lambda: reader_report_request_or_none(call, home, os.environ)),
    ):
        try:
            text = text_or_none()
            if text:
                texts.append(text)
                write_log(home, log_entry("reminded", call, reason))
        except Exception as error:  # noqa: BLE001 - fail open, as above
            log_failure(home, error)
    if correction or len(texts) > 1:
        changed = {"updatedInput": correction[0]} if correction else {}
        write_answer({"hookSpecificOutput": {"hookEventName": "PreToolUse", **changed, "additionalContext": "\n".join(texts)}})
    return 0


if __name__ == "__main__":
    sys.exit(main())
