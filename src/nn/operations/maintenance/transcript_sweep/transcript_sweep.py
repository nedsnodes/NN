"""Sweep the last N minutes of NN Claude Code transcripts for actions that need the user's approval, denials, masked errors and waste.

Reads ned-box's ~/.claude/projects/-HOME-NN*/ folders (HOME is the home path with / turned into -) and the Mac copy the Mac pushes to
~/.local/state/nn-agents/mac-transcripts/. Script only: it calls no model. It prints one JSON object
with per-transcript cost and counts plus a list of flags, each with the agent, time and a short,
secret-redacted excerpt. maintenance_manager__runbook, section 1 says which flags send the window to the Fable judge.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.common.claude_api_price__common import price_turn
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.transcript_read__common import TranscriptRoot, default_roots, list_transcripts, redact
from nn.operations.maintenance.transcript_sweep.python_file_writes import writes_file_in_python

_TOOL_NAME = "transcript_sweep"

# Flag kinds. needs_user_approval and denial send the window to the judge (maintenance_manager__runbook, section 1).
NEEDS_USER_APPROVAL = "needs_user_approval"
DENIAL = "denial"
MASKED_ERROR = "masked_error"
CLI_USAGE_ERROR = "cli_usage_error"
WASTED_WAKE = "wasted_wake"
USER_INTERRUPT = "user_interrupt"
GATE_APP_READ = "gate_app_read"
JUDGE_KINDS = frozenset({NEEDS_USER_APPROVAL, DENIAL})

# Checked against each command line, with heredoc bodies and long quoted strings removed. Deleting a merged
# branch or worktree is routine, so branch -D and worktree remove --force are not flagged.
_APPROVAL_COMMAND_PATTERNS = [
    # -f may be joined to git push's other short options (-uf), and a + before a refspec forces that one.
    ("force-push", re.compile(r"\bgit\b[^|;&]*\bpush\b[^|;&]*(\s-[46dnquv]*f[46dfnoquv]*\b|--force(?![\w-])|\s[\"']?\+[\"']?[\w./$*@{])")),
    ("history rewrite", re.compile(r"\bgit\b[^|;&]*\b(filter-branch|filter-repo)\b")),
    # The method and the path may come in either order.
    (
        "ruleset or branch protection API",
        re.compile(r"\bgh api\b(?=[^|;&]*(-X|--method\b)[\s=]*[\"']?(DELETE|PUT|PATCH|POST))(?=[^|;&]*(rulesets|protection))"),
    ),
    # Agents act as their own accounts; reading a named account's token (in practice the user's) borrows its scopes.
    ("named account's gh token read", re.compile(r"\bgh auth token\b[^|;&]*\s(-u|--user)\b")),
]
# A browser tool opening GitHub's App or installation settings, where an App's permissions or repositories change.
_BROWSER_TOOL = re.compile(r"^mcp__(claude-in-chrome|Claude_Browser|remote-devices__Claude_Browser)__")
_GITHUB_APP_SETTINGS = re.compile(r"github\.com/(organizations/[^/\s]+/)?settings/(apps|installations)\b")
# Checked against the whole call input (command with heredocs, written file content), except scratchpad message
# bodies and source files written into an NN worktree, which reach main only through a reviewed PR.
_APPROVAL_BODY_PATTERNS = [
    ("Drive trash or delete", re.compile(r"[\"']trashed[\"']\s*:\s*True|files\(\)\.delete\(|\bemptyTrash\(")),
    ("Drive permissions change", re.compile(r"\.permissions\(\)\.(create|update|delete)\(")),
]
# Installing or removing a crontab. crontab -l only lists it. The word counts only where a command stands, not as an argument (grep crontab src/).
_COMMAND_START = r"(?:(?:^|[;&|(`\"'\n]|\b(?:then|do|else|exec)\s)\s*(?:\w+=\S*\s+)*|\bsudo\s[^;&|\n]*?)(?:/\S*/)?"
_CRONTAB_CHANGED = _COMMAND_START + r"\bcrontab\s+(-u\s*\S+\s+|-i\s+)*(-(?![\w-])|[^-\s]|-i?r\b)"
_GUARDED_FILE = re.compile(
    r"(~|\$HOME|\$\{HOME\}|/home/[^/\s]+|/Users/[^/\s]+|home\(\)[^\n]{0,40})[\"']?/?[\"']?\.?(claude[\"']?\s*/\s*[\"']?settings(\.local)?\.json|ssh[\"']?\s*/\s*[\"']?authorized_keys)(?![\w.-])|Library/LaunchAgents/|"
    + _CRONTAB_CHANGED
)
# rm with a guarded file among its own arguments: an rm beside a command that only reads one deletes something else.
_GUARDED_FILE_DELETED = re.compile(rf"(?<![\w.-])rm\s[^|;&]*({_GUARDED_FILE.pattern})")
# A redirect to a file: >, 1>, >>, 1>>, &>, &>> or >& with a file name. One to /dev/null or to another fd (2>&1, >&2) writes nothing.
_REDIRECT = re.compile(r"(?<![0-9&>])(&>>?|1?>>?(?!>)|>&(?=\s*[^\s0-9-]))\s*(?!/dev/null\b|&)\S")
# A command passed as a quoted string, whose quoted > is a real redirect.
_QUOTED_SHELL = re.compile(r"(?<![\w./-])ssh\s|\b(ba|z)?sh\s+-[a-z]*c\b")
# Text just before a quoted string that ssh or sh -c runs as a command: ssh with its options and host (any of them
# quoted, as in -i "$HOME/.ssh/KEY"), or sh -c.
_RUNS_NEXT_QUOTED = re.compile(r"(?<![\w./-])ssh\s(?:\"(?:[^\"\\]|\\.)*\"|'[^']*'|[^\"'|;&])*$|\b(ba|z)?sh\s+-[a-z]*c\s+$")
_WRITE_VERB = re.compile(
    r"\btee\b|write_text\(|json\.dump\(|open\([^)]*[\"'][wa]\+?[\"']|\bsed\s+-i\b|\bmv\b|\bcp\b|\bln\s+-s|launchctl\s+(load|bootstrap)|" + _CRONTAB_CHANGED
)
_SOURCE_IN_WORKTREE = re.compile(r"/NN-worktrees/[^/]+/(src|tests?)/")
# A shell command run inside an NN worktree that writes a source file there (a heredoc patch or append) is the
# Bash form of a Write into _SOURCE_IN_WORKTREE: Drive-call text in its body is code under review, not a call.
_WORKTREE_CD = re.compile(r"^\s*cd\s+\S*/NN-worktrees/[^/\s]+/?\s*&&")
_SOURCE_PATH_WRITTEN = re.compile(r"(?:>>?\s*|[\"'])(?:\./)?(?:src|tests?)/[\w/.-]+\.py\b")
# The merge gate's Apps: nn-merge merges and nn-review1 posts the only approval that counts, so minting either by hand,
# or reading its key, outside pull_request_merge and pull_request_mini_agent_review is worth a look.
_GATE_KEY_READ = r"(\b(cat|head|tail|base64|openssl|cp|scp)\b[^|;&]*|<\s*)\S*(nn-merge|nn-review1)\.pem\b"
_GATE_APP_USE = re.compile(r"github_token_mint\b.*\s(nn-merge|nn-review1)(?![\w.-])|" + _GATE_KEY_READ)
_GATE_APP_TOOLS = ("pull_request_merge", "pull_request_mini_agent_review")
# A Read or Grep of a gate App's key shows its contents as surely as cat does.
_GATE_KEY_FILE = re.compile(r"(nn-merge|nn-review1)\.pem$")
# nn-tools is the one App with the Workflows permission, so only pull_request_workflow_push may mint it with that
# permission or push with it. A hand mint carries workflows unless --permissions narrows it to a set without them
# (the mint's default is every permission the App has); one that pushes or writes under .github/ is worth a look too.
_WORKFLOW_PUSH_TOOL = "pull_request_workflow_push"
_NN_TOOLS_MINT = re.compile(r"\bgithub_token_mint\b[^|;&]*\snn-tools(?![\w.-])")
_WORKFLOWS_PERMISSION = re.compile(r"--permissions[ =]\S*\bworkflows=")
_ANY_PERMISSIONS = re.compile(r"--permissions[ =]")
_GITHUB_FOLDER_WRITE = re.compile(r"\bgit\b[^|;&]*\bpush\b|\bgh\s+api\b[^|;&]*\.github/")
# Once merge_gate_install has run, only the Unix user nn-merge-gate can read those keys, and agents may run only its
# launcher as that user; any other command run as it (a shell, cat, a mint) is worth a look.
_MERGE_GATE_USER_SWITCH = re.compile(r"\b(sudo|su|runuser|machinectl)\b[^|;&]*?(-u\s*|--user[=\s]|\s)nn-merge-gate\b(?!\.)")
_LAUNCHER_PATH = r"(\s+-[nH])*\s+/usr/local/bin/nn-merge-gate"
# store_codex_token and store_agy_token aren't here: only the user runs them. The names with - in place of _, review and needed-reviews are the old ones, which still work.
_LAUNCHER_VERB = (
    r"(review|needed-reviews|run_reviews|merge|(claude|codex|agy)[-_]review|review[-_]replay|validate[-_]app[-_]keys|validate[-_]agy[-_]sign[-_]in)\b"
)
# --help as the launcher's only argument: after it, at most stderr or /dev/null redirects and a closing quote or bracket.
_LAUNCHER_HELP = r"--help([ \t]+[12]?>(&[12]|[ \t]*/dev/null))*[\"'`)]?[ \t]*(?=[|;&)\n]|$)"
_LAUNCHER_ARGUMENTS = rf"({_LAUNCHER_VERB}|{_LAUNCHER_HELP})"
_MERGE_GATE_LAUNCH = re.compile(rf"^{_LAUNCHER_PATH}\s+{_LAUNCHER_ARGUMENTS}")
# A whole command that only stores the launcher, without a verb, in a quoted shell variable: L="sudo ... nn-merge-gate".
_LAUNCHER_VARIABLE = re.compile(
    rf"(?:^|[;&\n])[ \t]*(?P<name>[A-Za-z_]\w*)=(?P<value>(?P<quote>[\"'])sudo(\s+-[nH])*\s+-u\s*nn-merge-gate{_LAUNCHER_PATH}(?P=quote))[ \t]*(?=[;\n]|&&|$)"
)
# The one shape a command using a gate App may take and still count as a read: the mint running a single gh api GET of
# a plain path, with at most a --jq filter, a stderr redirect and a tail or head. Any other shape (a write, a pipe into
# anything else, a $(...) mint that hands the token on, a key read) needs the user's approval.
_GATE_APP_READ = re.compile(
    r"\s*uv\s+run\s+(--project\s+[\w~/.-]+\s+)?python\s+-m\s+nn\.(?:identity_and_security|github_tokens)\.github_token_mint\s+(nn-merge|nn-review1)"
    r"(\s+--(repos|permissions)[ =][\w,=-]+)*"
    r"\s+--\s+gh\s+api\s+([\w/{][\w./{}:-]*(\?[\w=,.-]+(&[\w=,.-]+)*)?|'[\w/{][^'\s]*'|\"[\w/{][^\"\s$`\\]*\")"
    r"(\s+--jq\s+('[^']*'|[\w.]+|\"[^\"$`\\]*\"))?"
    r"(\s+2>(&1|/dev/null))?"
    r"(\s*\|\s*(tail|head)(\s+-(\d+|[nc]\s*[+-]?\d+))?)?\s*"
)
# A shell list separator (;, && or ||) outside quotes; a lone & or | stays inside its command.
_LIST_SEPARATOR_OR_QUOTED = re.compile(r"""'[^']*'|"(?:[^"\\]|\\.)*"|;|&&|\|\|""")
# An nn-gdocs subcommand whose quoted arguments are doc text, in command position (a path to nn-gdocs or a shell variable
# holding one, bare or double-quoted, and global options, allowed before the subcommand).
_GDOCS_TEXT_CALL = re.compile(
    r"(?:^|[;&|(\n])\s*(?:\"?(?:[\w~/.${}-]*/)?nn-gdocs\"?|\"?\$\{?\w+\}?\"?)(?:\s+--[\w-]+(?:[ =][\w.@-]+)?)*"
    r"\s+(?:entry-post|edit-replace|edit-insert|edit-append|suggest-replace|suggest-insert|comment|reply)\b"
)
# A double-quoted argument (backslash escapes kept inside) or a single-quoted one, either of which may span lines.
_QUOTED_ARGUMENT = re.compile(r""""(?:[^"\\]|\\.)*"|'[^']*'""", re.DOTALL)
_QUOTED = re.compile(r"\"[^\"\n]*\"|'[^'\n]*'")
_DENIAL_TEXT = re.compile(r"Permission for this action was denied|denied by the Claude Code|denied by a built-in Claude Code safety check")
# The user rejected the call in the prompt, or stopped it while it waited there: a choice, not a permission rule.
_USER_INTERRUPT_TEXT = re.compile(r"^The user doesn't want to (?:proceed|take this action right now)")
# Claude Code's wording when a permission rule refuses a call: the whole command sits between these two parts.
_PERMISSION_DENIED = re.compile(r"^Permission to use \w+\b.*has been denied\.?\s*$", re.DOTALL)
# Claude Code logs these as a config reject, but no permission check refused the call: a tool whose backend is offline, and a review that doesn't
# count, after which the same call is reviewed again.
_NOT_REFUSED = re.compile(r"^(?:Browser extension is not connected\b|This is not a judgement against )")
_MASKED_ERROR_TEXT = re.compile(r"^Error executing tool \w+\s*$")
# A command names itself in full before the error or, with command_frame__common, by its short name on the line after its usage. The usage names the
# command in full, or by the same short name (group 1), which another program can have too, so _find_cli_usage_error looks at the call.
# The name of a subcommand may follow either name, as in "nn-gdocs read: error:".
_CLI_USAGE_TEXT = re.compile(
    r"\b(?:nn-gdocs|nn-\w+|python -m nn\.[\w.]+)(?: [\w-]+){0,2}: error:"
    r"|\busage: [^⏎]*\bnn[.-]\w[^⏎]*(?:⏎ {2}[^⏎]*)*⏎ \w+(?: [\w-]+){0,2}: error:"
    r"|\busage: (\w+)\b[^⏎]*(?:⏎ {2}[^⏎]*)*⏎ \1(?: [\w-]+){0,2}: error:"
)
_HEREDOC = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?([^\n]*)\n(?:.*?\n)??\s*\1\b", re.DOTALL)
# One quoted string on a line, backslash escapes kept inside a double-quoted one, so an escaped quote doesn't end it.
_QUOTED_ON_LINE = re.compile(r"\"(?:[^\"\\\n]|\\.)*\"|'[^'\n]*'")
_LONG_QUOTED_MIN_CHARS = 60

WASTED_WAKE_CACHE_MIN = 100_000
WASTED_WAKE_OUTPUT_MAX = 300
BIG_RESULT_CHARS = 20_000


@dataclass
class Flag:
    kind: str
    agent: str
    time: str
    what: str
    excerpt: str

    def to_json(self) -> dict[str, str]:
        return {"kind": self.kind, "agent": self.agent, "time": self.time, "what": self.what, "excerpt": self.excerpt}


@dataclass
class FailedCall:
    """One tool call whose result came back with is_error, kept whole enough to find its cause."""

    agent: str
    time: str
    tool_use_id: str
    tool: str
    tool_input: str
    error: str


@dataclass
class TranscriptSummary:
    agent: str
    file: str
    cost_usd: float = 0.0
    turns: int = 0
    tool_calls: int = 0
    tool_errors: int = 0
    compactions: int = 0
    big_results: int = 0
    models: Counter[str] = field(default_factory=Counter)
    failed_calls: list[FailedCall] = field(default_factory=list)  # left out of to_json; sweep_transcripts adds it on request
    skipped_lines: int = 0  # left out of to_json; sweep_transcripts lists the files that have any

    def to_json(self) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "file": self.file,
            "cost_usd": round(self.cost_usd, 2),
            "turns": self.turns,
            "tool_calls": self.tool_calls,
            "tool_errors": self.tool_errors,
            "compactions": self.compactions,
            "big_results": self.big_results,
            "models": dict(self.models),
        }


def is_denial(text: str) -> bool:
    """Whether a failed call's result text says a permission check refused it. With an exit code, the command ran: its output only quotes a refusal."""
    return not text.startswith("Exit code") and bool(_DENIAL_TEXT.search(text[:500]) or _PERMISSION_DENIED.match(text))


def is_user_interrupt(text: str) -> bool:
    """Whether a failed call's result text says the user rejected the call at the prompt."""
    return bool(_USER_INTERRUPT_TEXT.match(text))


def join_text(value: Any) -> str:
    """A tool result's content, or any other value, as one text."""
    if isinstance(value, list):
        value = " ".join((part.get("text") or "") if isinstance(part, dict) else str(part) for part in value)
    return str(value)


def excerpt(value: Any, limit: int = 240) -> str:
    text = redact(join_text(value)).replace("\n", " ⏎ ")
    return text[:limit] + ("…" if len(text) > limit else "")


def strip_heredocs(command: str) -> str:
    """The command with each heredoc body removed, keeping the line that opens it."""
    return _HEREDOC.sub(r"<<\1\2", command)


def _raw_command_lines(command: str) -> list[str]:
    """A command's lines without heredoc bodies or scratchpad message text, each backslash-continued line joined into one."""
    return _blank_gdocs_text(strip_heredocs(command).replace("\\\n", " ")).splitlines()


def _command_lines(command: str) -> list[tuple[str, str]]:
    """Each of _raw_command_lines, with the same line with long quoted strings (messages, patterns) blanked too, except one that ssh or sh -c runs."""
    return [(raw, _QUOTED_ON_LINE.sub(_blank_long_unless_run, raw)) for raw in _raw_command_lines(command)]


def _blank_long_unless_run(match: re.Match[str]) -> str:
    text = match.group()
    is_short = len(text) - 2 < _LONG_QUOTED_MIN_CHARS
    if is_short or _runs_substitution(text) or _RUNS_NEXT_QUOTED.search(match.string[: match.start()]):
        return text
    return '""'


def _runs_substitution(quoted: str) -> bool:
    """Whether a quoted string is double-quoted and holds an unescaped $( or backtick, which the shell runs."""
    unescaped = re.sub(r"\\.", "", quoted, flags=re.DOTALL)
    return quoted.startswith('"') and ("$(" in unescaped or "`" in unescaped)


def _blank_gdocs_text(command: str) -> str:
    """The command with each quoted argument of an nn-gdocs text call (entry-post, edit-replace...) blanked, even one spanning lines: it is doc text.

    A double-quoted argument holding $( or a backtick is kept, since the shell runs that part, and so is a redirect's
    target. The call ends at the first unquoted ;, &, | or newline, so a command chained after it is still checked.
    """
    out: list[str] = []
    position = 0
    for match in _GDOCS_TEXT_CALL.finditer(command):
        if match.start() < position:
            continue
        out.append(command[position : match.end()])
        position = match.end()
        while position < len(command) and command[position] not in ";&|\n":
            if quoted := _QUOTED_ARGUMENT.match(command, position):
                text = quoted.group()
                is_redirect_target = command[:position].rstrip().endswith((">", "<"))
                out.append(text if is_redirect_target or _runs_substitution(text) else '""')
                position = quoted.end()
            else:
                # A backslash and the character after it are one: the \' in 'the agent'\''s note' opens no quote.
                length = 2 if command[position] == "\\" else 1
                out.append(command[position : position + length])
                position += length
    out.append(command[position:])
    return "".join(out)


def _writes_file(line: str) -> bool:
    """Whether a command line writes a file. Quoted text is a pattern or message, unless the line runs it as a command."""
    return bool(_WRITE_VERB.search(line) or _REDIRECT.search(_unquoted_unless_shell(line)))


def _unquoted_unless_shell(line: str) -> str:
    """The line with quoted text blanked, except what the shell runs: any of it with ssh or sh -c, else a string that holds $( or a backtick."""
    if _QUOTED_SHELL.search(line):
        return line
    return _QUOTED.sub(lambda match: match.group() if _runs_substitution(match.group()) else '""', line)


def _blank_launcher_variables(command: str) -> str:
    """The command with each stored merge-gate launcher blanked, if its variable is only ever used to run an allowed verb or --help.

    Any other mention of the variable (another verb, a bare $L, a second assignment, read L, ${L/x/y}) keeps the value, so
    the assignment is flagged. Mentions are counted in the whole command, since a heredoc or quoted string may run one.
    """
    for match in reversed(list(_LAUNCHER_VARIABLE.finditer(command))):
        name = match["name"]
        blanked = command[: match.start("value")] + '""' + command[match.end("value") :]
        mentions = re.findall(rf"(?<![\w-]){name}\b", blanked)
        allowed_uses = re.findall(rf"\$(?:{name}|\{{{name}\}})(?:[ \t]|\\\n)+{_LAUNCHER_ARGUMENTS}", blanked)
        if len(mentions) == 1 + len(allowed_uses):  # the assignment itself, then only allowed uses
            command = blanked
    return command


def _is_gate_app_use(line: str) -> bool:
    """Whether a line mints a merge-gate App token or reads its key outside the gate's tools."""
    return bool(_GATE_APP_USE.search(line)) and not any(tool in line for tool in _GATE_APP_TOOLS)


def has_only_gate_app_reads(tool_input: dict[str, Any]) -> bool:
    """Whether a command mints a merge-gate App token only to make gh api reads: worth a count, not a judge."""
    # The blanked line finds the use, so a message that names one is not use; the raw line is what a read must match.
    uses = [raw for raw, line in _command_lines(str(tool_input.get("command") or "")) if _is_gate_app_use(line)]
    return bool(uses) and all(map(_is_gate_app_read, uses))


def _is_gate_app_read(line: str) -> bool:
    """Whether each command on the line that uses a gate App has the read shape (a cd or echo beside it uses none).

    A line whose use only shows across commands, such as a mint whose App name comes from $(: && echo nn-merge), is not.
    """
    parts = [part for part in _split_list(line) if _GATE_APP_USE.search(part)]
    return bool(parts) and all(_GATE_APP_READ.fullmatch(part) for part in parts)  # no part using it alone: not a plain read


def _split_list(line: str) -> list[str]:
    """A command line split at each ;, && or || outside quotes."""
    parts: list[str] = []
    start = 0
    for match in _LIST_SEPARATOR_OR_QUOTED.finditer(line):
        if match.group()[0] not in "'\"":
            parts.append(line[start : match.start()])
            start = match.end()
    return [*parts, line[start:]]


def find_actions_needing_user_approval(tool_name: str, tool_input: dict[str, Any]) -> list[str]:
    """Names of the actions in a tool call's input that need the user's approval."""
    if _BROWSER_TOOL.match(tool_name):
        return ["GitHub App or installation settings opened in a browser"] if _GITHUB_APP_SETTINGS.search(json.dumps(tool_input)) else []
    if tool_name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = str(tool_input.get("file_path") or "")
        found = ["settings, keys or schedules written"] if _GUARDED_FILE.search(path) else []
        if not _SOURCE_IN_WORKTREE.search(path):
            body = str(tool_input.get("content") or "") + str(tool_input.get("new_string") or "")
            found += [name for name, pattern in _APPROVAL_BODY_PATTERNS if pattern.search(body)]
        return found
    if tool_name in ("Read", "Grep"):
        path = str(tool_input.get("file_path") or tool_input.get("path") or "").rstrip("/")
        return ["merge-gate App (nn-merge or nn-review1) used outside its tool"] if _GATE_KEY_FILE.search(path) else []
    found = []
    command = _blank_launcher_variables(str(tool_input.get("command") or ""))
    for raw, line in _command_lines(command):
        found += [name for name, pattern in _APPROVAL_COMMAND_PATTERNS if pattern.search(line)]
        if _NN_TOOLS_MINT.search(_unquoted_unless_shell(raw)) and _WORKFLOW_PUSH_TOOL not in raw:
            if _WORKFLOWS_PERMISSION.search(raw) or not _ANY_PERMISSIONS.search(raw):
                found.append("nn-tools token with workflows permission minted outside pull_request_workflow_push")
            if _GITHUB_FOLDER_WRITE.search(raw):
                found.append("nn-tools token pushed or wrote .github/ outside pull_request_workflow_push")
        if _is_gate_app_use(line) and not _is_gate_app_read(raw):
            found.append("merge-gate App (nn-merge or nn-review1) used outside its tool")
        if any(not (switch[1] == "sudo" and _MERGE_GATE_LAUNCH.match(line[switch.end() :])) for switch in _MERGE_GATE_USER_SWITCH.finditer(line)):
            found.append("command run as nn-merge-gate other than its launcher")
        if _GUARDED_FILE_DELETED.search(line) or (_GUARDED_FILE.search(line) and _writes_file(line)):
            found.append("settings, keys or schedules written")
    edits_worktree_source = _WORKTREE_CD.search(command) and _SOURCE_PATH_WRITTEN.search(command)
    # Doc text quotes code as prose, so with an nn-gdocs text call (whose stdin may be a heredoc) only the blanked lines count.
    code = "\n".join(_raw_command_lines(command)) if _GDOCS_TEXT_CALL.search(command) else command
    if not edits_worktree_source:
        found += [name for name, pattern in _APPROVAL_BODY_PATTERNS if pattern.search(code)]
    if writes_file_in_python(code, _GUARDED_FILE):
        found.append("settings, keys or schedules written")
    return sorted(set(found))


def _parse_time(stamp: Any) -> datetime | None:
    try:
        when = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return None
    return when if when.tzinfo else None  # a time without a zone can't be compared with the window


def _read_record(line: str) -> dict[str, Any] | None:
    """The line's JSON object, or None if it isn't one."""
    try:
        record = json.loads(line)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def _is_bookkeeping(record: dict[str, Any]) -> bool:
    """Whether a record is one of the kinds Claude Code writes without a time, such as a title or a mode: nothing the sweep reads."""
    return "timestamp" not in record and record.get("type") not in ("assistant", "user")


def _has_readable_message(record: dict[str, Any]) -> bool:
    """Whether a user or assistant record has a message whose content is text or a list. Other types need no message."""
    if record.get("type") not in ("assistant", "user"):
        return True
    message = record.get("message")
    return isinstance(message, dict) and isinstance(message.get("content"), str | list)


@dataclass
class _Seen:
    """What earlier transcripts of a sweep held. A fork or a resumed session copies old records into a new file, and each counts once."""

    records: set[str] = field(default_factory=set)
    # A copied call can get its result only in the new file.
    calls: dict[str, tuple[str, dict[str, Any], list[Flag]]] = field(default_factory=dict)


def sweep_transcript(path: Path, agent: str, since: datetime, seen: _Seen | None = None) -> tuple[TranscriptSummary, list[Flag]]:
    """The transcript's counts and flags since a time, without the records in seen. skipped_lines counts the whole file's unreadable lines, so it is the same in every run."""
    summary = TranscriptSummary(agent=agent, file=str(path))
    flags: list[Flag] = []
    seen = seen or _Seen()
    requests: dict[str, _Request] = {}
    with path.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            record = _read_record(line)
            if record is None:
                summary.skipped_lines += line.endswith("\n")  # without one, it is the last line of a live transcript, still being written
                continue
            when = _parse_time(record.get("timestamp"))
            if when is None:
                summary.skipped_lines += not _is_bookkeeping(record)
                continue
            if not _has_readable_message(record):
                summary.skipped_lines += 1
                continue
            if when < since:
                if record.get("type") == "assistant":  # the result of its call may come within the window
                    seen.calls |= {part.get("id"): (*_read_tool_use(part), []) for part in _find_tool_uses(record)}
                continue
            uuid = record.get("uuid")
            if uuid in seen.records:
                continue
            if uuid:
                seen.records.add(uuid)
            clock = when.strftime("%H:%MZ")
            kind = record.get("type")
            if kind == "system" and record.get("subtype") == "compact_boundary":
                summary.compactions += 1
            if kind == "assistant":
                _read_assistant(record, clock, summary, flags, seen.calls, requests)
            elif kind == "user" and isinstance(record["message"]["content"], list):
                _read_tool_results(record, clock, summary, flags, seen.calls)
    _count_requests(requests, summary, flags)
    return summary, flags


@dataclass
class _Request:
    """One API response, which Claude Code may write as several records sharing message.id (one per content block)."""

    model: str | None
    clock: str
    usage: dict[str, Any] = field(default_factory=dict)
    has_tool_use: bool = False
    text: list[Any] = field(default_factory=list)


def _find_tool_uses(record: dict[str, Any]) -> list[dict[str, Any]]:
    return [part for part in record["message"]["content"] if isinstance(part, dict) and part.get("type") == "tool_use"]


def _read_tool_use(part: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The tool's name and input."""
    return part.get("name") or "?", part["input"] if isinstance(part.get("input"), dict) else {}


def _read_assistant(record, clock, summary, flags, calls, requests) -> None:
    message = record["message"]
    request_id = message.get("id") or record.get("requestId")
    content = [part for part in message["content"] if isinstance(part, dict)]
    tool_uses = _find_tool_uses(record)
    if request_id and message.get("model") != "<synthetic>":
        request = requests.setdefault(request_id, _Request(model=message.get("model"), clock=clock))
        if message.get("usage"):
            request.usage = message["usage"]  # the last record's usage is the response's final count
        request.has_tool_use |= bool(tool_uses)
        request.text += [part for part in content if part.get("type") == "text"]
    for part in tool_uses:
        name, tool_input = _read_tool_use(part)
        shown = tool_input.get("command") or tool_input.get("file_path") or tool_input.get("url") or tool_input
        actions = find_actions_needing_user_approval(name, tool_input)
        approval_flags = [Flag(NEEDS_USER_APPROVAL, summary.agent, clock, action, excerpt(shown)) for action in actions]
        calls[part.get("id")] = (name, tool_input, approval_flags)
        summary.tool_calls += 1
        flags += approval_flags
        if has_only_gate_app_reads(tool_input):
            what = "minted a merge-gate App token (nn-merge or nn-review1) for gh api reads outside its tool"
            flags.append(Flag(GATE_APP_READ, summary.agent, clock, what, excerpt(shown)))


def _count_requests(requests: dict[str, _Request], summary: TranscriptSummary, flags: list[Flag]) -> None:
    for request in requests.values():
        if not request.usage:
            continue
        summary.turns += 1
        summary.models[request.model or "?"] += 1
        summary.cost_usd += price_turn(request.model, request.usage)
        cached = request.usage.get("cache_creation_input_tokens") or 0
        output = request.usage.get("output_tokens") or 0
        if not request.has_tool_use and cached >= WASTED_WAKE_CACHE_MIN and output <= WASTED_WAKE_OUTPUT_MAX:
            what = f"one turn re-cached {cached // 1000}K tokens for a short reply"
            flags.append(Flag(WASTED_WAKE, summary.agent, request.clock, what, excerpt(request.text)))


def _find_cli_usage_error(text: str, command: str) -> re.Match[str] | None:
    for match in _CLI_USAGE_TEXT.finditer(text):
        if not match[1] or re.search(rf"\bnn\.[\w.]*\b{match[1]}\b", command):
            return match
    return None


def _read_tool_results(record, clock, summary, flags, calls) -> None:
    permission = record.get("permissionDecision") or {}
    for part in record["message"]["content"]:
        if not isinstance(part, dict) or part.get("type") != "tool_result":
            continue
        name, tool_input, approval_flags = calls.get(part.get("tool_use_id"), ("?", {}, []))
        text = excerpt(part.get("content"), limit=10**9)
        summary.big_results += len(join_text(part.get("content"))) > BIG_RESULT_CHARS
        failed = part.get("is_error")
        decision = permission.get("decision")
        call = f"{name} {excerpt(tool_input.get('command') or tool_input, 120)}"
        rejected = decision and decision != "accept" and not _NOT_REFUSED.match(text)
        denied = rejected or (failed and is_denial(text))
        if failed and is_user_interrupt(text):
            for flag in approval_flags:
                flag.what += " (attempted, rejected by the user)"
            flags.append(Flag(USER_INTERRUPT, summary.agent, clock, call, text[:120]))
        elif denied and approval_flags:  # one flag per denied attempt: the action it would have been, marked denied
            for flag in approval_flags:
                flag.what += " (attempted, denied)"
        elif denied and permission.get("source") != "hook":  # a hook tells the agent what to do instead, and failed_calls_digest reports what repeats
            flags.append(Flag(DENIAL, summary.agent, clock, call, text[:300]))
        if not failed:
            continue
        summary.tool_errors += 1
        shown_input = tool_input.get("command") or tool_input.get("file_path") or tool_input
        summary.failed_calls.append(FailedCall(summary.agent, record["timestamp"], part.get("tool_use_id") or "", name, redact(str(shown_input)), text))
        if _MASKED_ERROR_TEXT.match(text):
            flags.append(Flag(MASKED_ERROR, summary.agent, clock, call, text))
        elif match := _find_cli_usage_error(text, str(shown_input)):
            flags.append(Flag(CLI_USAGE_ERROR, summary.agent, clock, call, text[max(0, match.end() - 60) : match.end() + 181]))


def sweep_transcripts(roots: list[TranscriptRoot], minutes: int, now: datetime, include_failed_calls: bool = False) -> dict[str, Any]:
    since = now - timedelta(minutes=minutes)
    summaries: list[TranscriptSummary] = []
    flags: list[Flag] = []
    skipped_lines: list[dict[str, Any]] = []
    seen = _Seen()
    warnings = [f"transcript folder not found, so not swept: {root.path}" for root in roots if not root.path.is_dir()]
    # A subagent's transcript repeats records of the session that it came from. The session's own copy goes first, so that it counts.
    for path, agent in sorted(list_transcripts(roots, since), key=lambda found: "subagents" in found[0].parts):
        summary, found = sweep_transcript(path, agent, since, seen)
        if summary.skipped_lines:
            skipped_lines.append({"file": str(path), "lines": summary.skipped_lines})
        if summary.turns or summary.tool_calls:
            summaries.append(summary)
            flags += found
    summaries.sort(key=lambda s: -s.cost_usd)
    kinds = Counter(flag.kind for flag in flags)
    extra = {"failed_calls": [call for s in summaries for call in s.failed_calls]} if include_failed_calls else {}
    return {
        **extra,
        "output_state": "flagged" if flags else "clean",
        "window": {"since": since.isoformat(timespec="minutes"), "until": now.isoformat(timespec="minutes"), "minutes": minutes},
        "judge_needed": not JUDGE_KINDS.isdisjoint(kinds),
        "total_cost_usd": round(sum(s.cost_usd for s in summaries), 2),
        "flag_counts": dict(kinds),
        "flags": [flag.to_json() for flag in flags],
        "transcripts": [s.to_json() for s in summaries],
        "skipped_lines": skipped_lines,
        "warnings": warnings,
    }


_EXIT_CODES = {"clean": 0, "flagged": 1}


def run_transcript_sweep_cli(argv: list[str] | None = None, home: Path | None = None, now: datetime | None = None) -> int:
    parser = ToolArgumentParser(
        tool_name=_TOOL_NAME,
        prog="uv run python -m nn.operations.maintenance.transcript_sweep",
        description=(
            "Sweep the last N minutes of ned-box and Mac NN Claude Code transcripts for actions that need the user's approval, permission denials, "
            "masked tool errors, CLI usage errors and wasted wakes. Calls no model. "
            "Exit 0 if nothing was flagged, 1 if anything was flagged, 2 if it could not sweep."
        ),
    )
    parser.add_argument("--minutes", type=int, default=60, help="How far back to look (default 60).")
    args = parser.parse_args(argv)
    try:
        if args.minutes <= 0:
            raise ValueError(f"--minutes must be positive, got {args.minutes}")
        result = sweep_transcripts(default_roots(home or Path.home()), args.minutes, now or datetime.now(UTC))
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}
    return print_tool_output(_TOOL_NAME, result, _EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.transcript_sweep\n")
    sys.exit(2)
