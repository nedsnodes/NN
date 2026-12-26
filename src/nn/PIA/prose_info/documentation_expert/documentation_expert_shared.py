"""What documentation_expert_ask, documentation_expert_refresh and documentation_expert_check share: each system expert's config, home folder, state,
corpus snapshot, warm-session build, citation check and real-cost pricing. Design: NN Documentation Expert__hld.

Not a tool: run documentation_expert_ask or documentation_expert_refresh instead.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from nn.agent_systems.agent_session_fork import AgentSessionForkPaths, build_fork_environment
from nn.common.prompt_file__common import PromptFileError, read_prompt_file
from nn.PIA.prose_info.citation_check.quote_match import find_quote, show_visible_text
from nn.PIA.prose_info.docs_export.docs_export import MANIFEST_REL_PATH

Runner = Callable[..., subprocess.CompletedProcess]

DOCUMENTATION_EXPERT_ASK_COMMAND = "uv run --project ~/NN python -m nn.PIA.prose_info.documentation_expert.documentation_expert_ask"
DOCUMENTATION_EXPERT_REFRESH_COMMAND = "uv run --project ~/NN python -m nn.PIA.prose_info.documentation_expert.documentation_expert_refresh"
# Opus 5.5 answered 27 of 27 graded test questions correctly (Sonnet 5.5: 25 of 27) for about $0.065 a question.
# Its successor Opus 5.6, at the same price, replaced it untested (the user, 2026-12-21: "any place where we say to use
# 5.5, we should update to say use 5.6").
DOCUMENTATION_EXPERT_DEFAULT_MODEL = "claude-opus-5-6"
# Rebuild from scratch rather than add a diff that would take the warm context past this line. 400,000 is the user's guess at the
# best size for every named agent (2026-12-24, in place of 800,000), not yet tested; to change it, change only this number. It
# holds only with EXPERT_ENVIRONMENT below: by default Claude Code compacts a headless session on a 1M-token model at about 367,000
# tokens, and a compacted session keeps only a summary of the corpus. NN Documentation Expert__hld §6.
DOCUMENTATION_EXPERT_REBUILD_CONTEXT_TOKENS = 400_000
# Measured: the 537,744-byte corpus filled 207,729 tokens (2.59 bytes a token); a lower figure overestimates, safely.
CORPUS_BYTES_PER_TOKEN = 2.5
# A compacted expert answers from a summary, so the expert's sessions turn Claude Code's auto-compaction off (tested 2026-12-24
# on 2.1.358: past the window, a fork compacted without this switch and not with it); a session that compacts anyway is caught by
# has_compact_boundary.
EXPERT_ENVIRONMENT = {"DISABLE_AUTO_COMPACT": "1"}
GIT_TIMEOUT_S = 120
WARM_BUILD_TIMEOUT_S = 600
# List prices in dollars per million tokens: input, output, cache read, 1-hour cache write (Claude pricing page, 2026-12-21).
MODEL_PRICES_PER_MILLION = {
    "claude-sonnet-5-6": (2.0, 10.0, 0.10, 4.0),
    "claude-opus-5-6": (4.0, 20.0, 0.20, 8.0),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10, 4.0),
    "claude-opus-5-5": (4.0, 20.0, 0.20, 8.0),
}

# The expert's instruction text; masters in NN Agent Instructions. The system prompt is one of the shared flags, so
# any change to it rebuilds the warm session (fingerprint_expert).
DOCUMENTATION_EXPERT_SYSTEM_PROMPT_FILE = Path(__file__).with_name("documentation_expert__system__prompt.md")
CODE_REVIEW_SYSTEM_EXPERT_SYSTEM_PROMPT_FILE = Path(__file__).with_name("code_review_system_expert__system__prompt.md")
DOCUMENTATION_EXPERT_WARM_PROMPT_FILE = Path(__file__).with_name("documentation_expert__warm__prompt.md")
DOCUMENTATION_EXPERT_REFRESH_PROMPT_FILE = Path(__file__).with_name("documentation_expert__refresh__prompt.md")
DOCUMENTATION_EXPERT_REFRESH_DELETED_PROMPT_FILE = Path(__file__).with_name("documentation_expert__refresh_deleted__prompt.md")
DOCUMENTATION_EXPERT_CHECK_PROMPT_FILE = Path(__file__).with_name("documentation_expert__check__prompt.md")
DOCUMENTATION_EXPERT_ANSWER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["kind", "answer", "citations"],
    "properties": {
        "kind": {"type": "string", "enum": ["answered", "not-in-docs", "docs-conflict"]},
        "answer": {"type": "string"},
        "citations": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["doc", "section"],
                "properties": {"doc": {"type": "string"}, "section": {"type": "string"}, "quote": {"type": "string"}},
            },
        },
        "conflict": {"type": "string"},
    },
}


@dataclass(frozen=True)
class SystemExpertConfig:
    """One system expert: its name, the files on origin/main it reads, its brief and its answer schema."""

    key: str  # what --expert takes
    name: str  # also its home folder's name
    manager: str  # the named agent that gets the questions it can't answer
    source: str  # what it answers from, in the plural, as messages to askers call it
    search_yourself: str  # how an asker carries on without it
    corpus_description: str  # completes "Below is ... at commit X" in the warm prompt
    corpus_files: tuple[str, ...]  # read as well as the manifest's files and the folders
    system_prompt_file: Path
    corpus_manifest: str | None = None  # docs_export's manifest: the list of exported docs
    corpus_folders: tuple[str, ...] = ()  # read whole, except paths with one of corpus_excluded_parts in them
    corpus_excluded_parts: tuple[str, ...] = ()  # folder and file names
    answer_schema: dict = field(default_factory=lambda: DOCUMENTATION_EXPERT_ANSWER_SCHEMA)

    @property
    def home(self) -> Path:
        return Path.home() / ".local" / "state" / "nn-agents" / self.name

    @property
    def options(self) -> list[str]:
        """What picks this expert on both tools' command lines; documentation-expert is the default."""
        return [] if self.key == DOCUMENTATION_EXPERT_CONFIG.key else ["--expert", self.key]

    @property
    def refresh_command(self) -> str:
        return " ".join([DOCUMENTATION_EXPERT_REFRESH_COMMAND, *self.options])

    @property
    def corpus_too_big(self) -> str:
        return (
            "Claude Code compacted a fresh build of the whole corpus, so the corpus alone passes its auto-compact window and "
            f"{self.name} holds only a summary. prose_info_manager must raise that window for the expert or shrink the corpus; "
            f"until then asks fail. After the fix, run {self.refresh_command} --rebuild."
        )


DOCUMENTATION_EXPERT_CONFIG = SystemExpertConfig(
    key="documentation",
    name="documentation-expert",
    manager="prose_info_manager",
    source="the docs",
    search_yourself="Search the docs yourself instead (grep -ril --include='*.md' WORD ~/NN/*.md ~/NN/src/nn) and carry on; a failed ask never blocks your work.",
    corpus_description="the whole NN documentation corpus: AGENTS.md, README.md and every doc exported from Google Docs to origin/main",
    corpus_files=("AGENTS.md", "README.md"),
    system_prompt_file=DOCUMENTATION_EXPERT_SYSTEM_PROMPT_FILE,
    corpus_manifest=MANIFEST_REL_PATH.as_posix(),
)
# code_review_system_manager owns this reading list and the brief.
CODE_REVIEW_SYSTEM_EXPERT_CONFIG = SystemExpertConfig(
    key="code_review",
    name="code_review_system_expert",
    manager="code_review_system_manager",
    source="the code_review code and docs",
    search_yourself="Search ~/NN/src/nn/design_to_main yourself instead and carry on; a failed ask never blocks your work.",
    corpus_description="NN's code and docs on reviewing and merging pull requests, from origin/main",
    corpus_files=(
        "AGENTS.md",
        ".agents/skills/merge/SKILL.md",
        "src/nn/design_to_main/git_and_github/git_and_github_rules.md",
        "src/nn/design_to_main/git_and_github/pull_request_workflow_push/pull_request_workflow_push.py",
        "src/nn/identity_and_security/docs/github_accounts_and_tokens__HLD.md",
        "src/nn/tools/tool_and_meta_tool_writing__AA.md",
        "src/nn/common/docs/root_cause.md",
        "src/nn/agent_systems/mini_agents/docs/mini_agents__HLD.md",
    ),
    system_prompt_file=CODE_REVIEW_SYSTEM_EXPERT_SYSTEM_PROMPT_FILE,
    corpus_folders=("src/nn/design_to_main/code_review", "src/nn/design_to_main/merge", "src/nn/agent_systems/mini_agents/mini_agent_start"),
    corpus_excluded_parts=("tests", "__init__.py"),
)
SYSTEM_EXPERTS = {config.key: config for config in (DOCUMENTATION_EXPERT_CONFIG, CODE_REVIEW_SYSTEM_EXPERT_CONFIG)}


@dataclass(frozen=True)
class DocumentationExpertPaths:
    """Where an expert lives; tests point these at a temporary folder."""

    home: Path = field(default_factory=lambda: DOCUMENTATION_EXPERT_CONFIG.home)
    repo: Path = field(default_factory=lambda: Path.home() / "NN")
    claude_projects: Path = field(default_factory=lambda: Path.home() / ".claude" / "projects")

    @property
    def corpus(self) -> Path:
        return self.home / "corpus"

    @property
    def state_file(self) -> Path:
        return self.home / "state.json"

    @property
    def lock_file(self) -> Path:
        return self.home / "refresh.lock"

    @property
    def conflicts_file(self) -> Path:
        return self.home / "conflicts.jsonl"

    @property
    def findings_file(self) -> Path:
        return self.home / "findings.json"

    @property
    def checks_file(self) -> Path:
        return self.home / "checks.json"

    @property
    def check_lock_file(self) -> Path:
        return self.home / "check.lock"

    @property
    def asks_log(self) -> Path:
        return self.home / "asks.jsonl"

    @property
    def pass_on_log(self) -> Path:
        return self.home / "pass_on.log"

    @property
    def refresh_log(self) -> Path:
        return self.home / "refresh.log"

    def fork_paths(self) -> AgentSessionForkPaths:
        return AgentSessionForkPaths(repo=self.repo, claude_projects=self.claude_projects)

    def transcript(self, session_id: str) -> Path:
        return self.fork_paths().project_dir(self.home) / f"{session_id}.jsonl"


def has_compact_boundary(transcript: Path) -> bool:
    """True if Claude Code compacted the session: its context then holds a summary, not the corpus."""
    with transcript.open(encoding="utf-8") as lines:
        for line in lines:
            if '"compact_boundary"' not in line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(record, dict) and record.get("subtype") == "compact_boundary":
                return True
    return False


def estimate_corpus_tokens(files: Mapping[str, str]) -> int:
    return int(sum(len(text.encode("utf-8")) for text in files.values()) / CORPUS_BYTES_PER_TOKEN)


class DocumentationExpertError(Exception):
    """An input or a called program was unusable; the message says what to do."""


def read_documentation_expert_prompt(path: Path, **fields: object) -> str:
    try:
        return read_prompt_file(path, **fields)
    except PromptFileError as error:
        raise DocumentationExpertError(str(error)) from error


def build_claude_arguments(config: SystemExpertConfig, model: str) -> list[str]:
    """The flags the warm session and every fork of it share; any difference makes forks miss the prompt cache."""
    return [
        "--model",
        model,
        "--system-prompt",
        read_documentation_expert_prompt(config.system_prompt_file),
        "--tools",
        "",
        "--setting-sources",
        "",
        "--json-schema",
        json.dumps(config.answer_schema, sort_keys=True),
    ]


def fingerprint_expert(config: SystemExpertConfig, model: str) -> str:
    """Changes whenever the shared flags or the reading list change, so a warm session built with others is rebuilt, not forked."""
    # The reading list is written in the config, so an edit to it changes no commit that a refresh would see.
    parts = [*build_claude_arguments(config, model), *config.corpus_files, *config.corpus_folders, *config.corpus_excluded_parts]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:16]


def read_state(paths: DocumentationExpertPaths, config: SystemExpertConfig = DOCUMENTATION_EXPERT_CONFIG) -> dict | None:
    if not paths.state_file.exists():
        return None
    try:
        state = json.loads(paths.state_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise DocumentationExpertError(f"{paths.state_file} is unreadable ({error}); rebuild with {config.refresh_command} --rebuild") from error
    missing = [key for key in ("warm_session_id", "corpus_commit", "model", "fingerprint") if not state.get(key)]
    if missing:
        raise DocumentationExpertError(f"{paths.state_file} lacks {', '.join(missing)}; rebuild with {config.refresh_command} --rebuild")
    return state


def write_file_atomically(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False) as temporary:
        temporary.write(text)
    os.replace(temporary.name, path)


def write_state(paths: DocumentationExpertPaths, state: dict) -> None:
    write_file_atomically(paths.state_file, json.dumps(state, indent=2, sort_keys=True) + "\n")


def append_json_line(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as lines:
        lines.write(json.dumps(record, ensure_ascii=False) + "\n")


@contextmanager
def hold_refresh_lock(paths: DocumentationExpertPaths) -> Iterator[bool]:
    """Yield True while this process holds the refresh lock, False if another refresh holds it (never waits)."""
    with hold_lock(paths.lock_file) as held:
        yield held


@contextmanager
def hold_lock(lock_file: Path) -> Iterator[bool]:
    """Yield True while this process holds the lock, False if another process holds it (never waits)."""
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    with lock_file.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def run_git(paths: DocumentationExpertPaths, arguments: Sequence[str], run: Runner) -> str:
    command = ["git", "-C", str(paths.repo), *arguments]
    try:
        done = run(command, capture_output=True, text=True, timeout=GIT_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise DocumentationExpertError(f"{' '.join(command)} failed to run: {error}") from error
    if done.returncode != 0:
        raise DocumentationExpertError(f"{' '.join(command)} exited {done.returncode}: {done.stderr.strip()[-300:]}")
    return done.stdout


def find_latest_corpus_commit(paths: DocumentationExpertPaths, config: SystemExpertConfig, run: Runner) -> str:
    """The newest commit on the local origin/main ref that touched the corpus (no fetch; refresh fetches)."""
    # The manifest and folders count too: a commit that only deletes a file changes none that is still listed.
    manifest = [config.corpus_manifest] if config.corpus_manifest else []
    files = [*list_corpus_files(paths, config, "origin/main", run), *manifest, *config.corpus_folders]
    return run_git(paths, ["log", "-1", "--format=%H", "origin/main", "--", *files], run).strip()


def list_corpus_files(paths: DocumentationExpertPaths, config: SystemExpertConfig, commit: str, run: Runner) -> list[str]:
    """The config's own files, every doc the manifest lists at commit, and every file in the folders at commit."""
    files = set(config.corpus_files)
    if config.corpus_manifest:
        try:
            files.update(json.loads(read_file_at_commit(paths, commit, config.corpus_manifest, run))["files"])
        except (json.JSONDecodeError, KeyError, TypeError) as error:
            raise DocumentationExpertError(f"{config.corpus_manifest} at {commit[:12]} isn't a docs export manifest: {error!r}") from error
    if config.corpus_folders:
        listed = run_git(paths, ["ls-tree", "-r", "--name-only", "-z", commit, "--", *config.corpus_folders], run).split("\0")
        files.update(path for path in listed if path and not set(Path(path).parts) & set(config.corpus_excluded_parts))
    return sorted(files)


def read_file_at_commit(paths: DocumentationExpertPaths, commit: str, path: str, run: Runner) -> str:
    return run_git(paths, ["show", f"{commit}:{path}"], run)


def list_changed_corpus_files(paths: DocumentationExpertPaths, config: SystemExpertConfig, old: str, new: str, run: Runner) -> list[tuple[str, str]]:
    """(status letter, path) for each corpus file that differs between two commits; a moved doc comes back as a delete and an add."""
    before, after = set(list_corpus_files(paths, config, old, run)), set(list_corpus_files(paths, config, new, run))
    kept = sorted(before & after)
    edited = run_git(paths, ["diff", "--name-only", "--no-renames", old, new, "--", *kept], run).splitlines() if kept else []
    statuses = {**dict.fromkeys(before - after, "D"), **dict.fromkeys(after - before, "A"), **dict.fromkeys(edited, "M")}
    return [(statuses[path], path) for path in sorted(statuses)]


def format_corpus_file(path: str, text: str, note: str = "") -> str:
    return f"\n\n===== FILE: {path}{note} =====\n\n{text}"


def build_warm_prompt(config: SystemExpertConfig, commit: str, files: Mapping[str, str]) -> str:
    header = read_documentation_expert_prompt(DOCUMENTATION_EXPERT_WARM_PROMPT_FILE, corpus=config.corpus_description, commit=commit[:12])
    return header + "".join(format_corpus_file(path, text) for path, text in files.items())


def build_refresh_prompt(commit: str, changed: Mapping[str, str], deleted: Sequence[str]) -> str:
    deleted_note = " " + read_documentation_expert_prompt(DOCUMENTATION_EXPERT_REFRESH_DELETED_PROMPT_FILE, paths=", ".join(deleted)) if deleted else ""
    header = read_documentation_expert_prompt(DOCUMENTATION_EXPERT_REFRESH_PROMPT_FILE, commit=commit[:12], deleted=deleted_note)
    return header + "".join(format_corpus_file(path, text, " (replaces any earlier version)") for path, text in changed.items())


def run_warm_session_build(
    paths: DocumentationExpertPaths, config: SystemExpertConfig, model: str, prompt: str, run: Runner, environment: Mapping[str, str] = os.environ
) -> dict:
    """Start a new session in the expert's home with prompt as its first turn; return claude's JSON result."""
    command = ["claude", "-p", "--output-format", "json", *build_claude_arguments(config, model)]
    with tempfile.TemporaryDirectory() as empty_folder:
        child_environment = build_fork_environment(environment, Path(empty_folder), allow_docs=False)
        try:
            done = run(command, input=prompt, capture_output=True, text=True, cwd=paths.home, env=child_environment, timeout=WARM_BUILD_TIMEOUT_S)
        except subprocess.TimeoutExpired as error:
            raise DocumentationExpertError(
                f"building the warm session ran past {WARM_BUILD_TIMEOUT_S}s and was stopped; run {config.refresh_command} --rebuild again"
            ) from error
        except OSError as error:
            raise DocumentationExpertError(f"claude failed to run: {error}") from error
    try:
        result = json.loads(done.stdout)
    except json.JSONDecodeError:
        result = {}
    if done.returncode != 0 or result.get("is_error") or not result.get("session_id"):
        raise DocumentationExpertError(f"building the warm session failed: claude exited {done.returncode}: {(done.stderr or done.stdout).strip()[-500:]}")
    return result


def price_new_model_calls(transcript: Path, source_transcript: Path | None) -> float | None:
    """Dollars the session's own model calls cost at list prices, leaving out calls it inherited from source_transcript.

    claude -p's total_cost_usd for a resumed fork includes the source session's cost, so it cannot be used.
    Returns None when the transcript is missing or names a model with no price here.
    """

    def usage_by_message(path: Path) -> dict[str, tuple[str, dict]]:
        calls: dict[str, tuple[str, dict]] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            message = entry.get("message") if isinstance(entry, dict) else None
            if entry.get("type") == "assistant" and isinstance(message, dict) and isinstance(message.get("usage"), dict) and message.get("id"):
                calls[message["id"]] = (message.get("model", ""), message["usage"])
        return calls

    if not transcript.is_file():
        return None
    inherited = usage_by_message(source_transcript) if source_transcript and source_transcript.is_file() else {}
    total = 0.0
    for message_id, (model, usage) in usage_by_message(transcript).items():
        if message_id in inherited or model == "<synthetic>":  # Claude Code's placeholder messages make no model call
            continue
        if model not in MODEL_PRICES_PER_MILLION:
            return None
        input_price, output_price, read_price, write_price = MODEL_PRICES_PER_MILLION[model]
        total += (
            int(usage.get("input_tokens") or 0) * input_price
            + int(usage.get("output_tokens") or 0) * output_price
            + int(usage.get("cache_read_input_tokens") or 0) * read_price
            + int(usage.get("cache_creation_input_tokens") or 0) * write_price
        ) / 1_000_000
    return round(total, 4)


def normalize_for_match(text: str) -> str:
    """The text as citation_check compares it."""
    return show_visible_text(text, is_prose=True).text


def file_contains_quote(quote: str, path: str, text: str) -> bool:
    """Whether the file holds the quote as whole words. The dots may stand for what the expert left out at either end."""
    is_prose = path.endswith(".md")
    left_out = r"[\s.…*`\\]+" if is_prose else r"[\s.…]+"
    return bool(find_quote(re.sub(rf"^{left_out}|{left_out}$", "", quote), text, is_prose=is_prose))


def list_headings(text: str) -> list[str]:
    return [line.lstrip("#").strip() for line in text.splitlines() if line.startswith("#")]


def verify_citation(citation: Mapping, corpus: Path) -> list[str]:
    """Problems with one citation against the corpus snapshot; an empty list means it checks out.

    A quote found in the doc verifies the citation; without a quote, the section must match one of the doc's headings.
    Code has no headings, so a citation of it needs a quote.
    (A quote from a page's header has no heading to match.)
    """
    doc = str(citation.get("doc", "")).strip().removeprefix("./")
    path = corpus / doc
    if not doc or ".." in Path(doc).parts or not path.is_file():
        return [f"cites {doc or 'no doc'}, which is not in the corpus"]
    text = path.read_text(encoding="utf-8")
    quote = str(citation.get("quote", ""))
    if (normalize_for_match(quote) if path.suffix == ".md" else quote).strip(".… \n"):
        return [] if file_contains_quote(quote, doc, text) else [f"{doc} does not contain the quote {str(citation.get('quote'))[:80]!r}"]
    if path.suffix != ".md":
        return [f"the citation of {doc} has no quote to check"]
    section = normalize_for_match(str(citation.get("section", "")))
    headings = [heading for heading in (normalize_for_match(line) for line in list_headings(text)) if heading]
    if not any(section and (section in heading or heading in section) for heading in headings):
        return [f"{doc} has no heading matching section {citation.get('section')!r}, and the citation has no quote to check"]
    return []


def refuse_direct_run(module_name: str, command: str) -> None:
    """The guard every non-tool module in a tool's package ends with."""
    print(f"{module_name} is not a tool; run {command} instead", file=sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    refuse_direct_run("documentation_expert_shared", DOCUMENTATION_EXPERT_ASK_COMMAND)
