"""Review a pull request with three model families at once, in observe mode. Plain code around the reviewers.

Rollout step 1 of NN Release__hld: Opus High (claude-opus-5-6 at high effort, via
claude), Astra 6.3 (gpt-6.3-astra at high effort, via codex exec) and Gemini Neon High
(gemini-4-neon-high, via agy) each review the PR's head commit in parallel, with the
same brief as pull_request_mini_agent_review (its prompt and the code_review setup's
context pack), except that codex reviews in two passes. The first gets no context pack, and a
prompt that asks for every defect it suspects. The second gets the pack and the brief, checks
each of those findings, and drops the wrong and trivial ones. This tool only observes: it mints no token, posts nothing to GitHub or
the scratchpad, and can't affect a merge. It prints what each family found, which
findings only that family found, and appends one JSON line per reviewer to
~/.local/state/nn-agents/code-review/pull_request_review.jsonl, so the families can be
compared before any of them gates a merge.

Each reviewer reads only the extracted head tree (from GitHub's tarball, never a local
checkout), and the machine's keys and tokens are kept from it, except codex's own login:
claude has only Read, Grep and Glob, and --restricted with dontAsk mode refuses reads
outside its folder; codex runs in bwrap with $HOME, temporary folders, /run, mounted
disks (REVIEWER_JAIL_HIDDEN_FOLDERS), the machine's other processes and the caller's
environment hidden, and a private CODEX_HOME holding only a copy of its auth.json, which it can
read (a login codex refreshes there is saved back to the real file, since a refresh
spends the old one); agy runs headless in the same kind of jail,
where it can read its own program and sign-in but change neither. Its settings also allow reads only
inside the review folder, but don't stop it reading /tmp, so on a Mac, which has no bwrap, it is less
confined. It starts beside the PR's tree, not in it, so it doesn't run the PR's own .agents/hooks.json.

Output is one JSON object on stdout. output_state "observed" (exit 0) when at least
one reviewer answered, "too_large" (exit 1) when the diff is over the brief's cap,
"error" (exit 2) when none answered or the PR couldn't be read.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    MiniAgentStartError,
    build_mini_agent_context_pack,
    build_mini_agent_env,
    parse_mini_agent_answer,
    read_mini_agent_setup,
)
from nn.common.prompt_file__common import PromptFileError, read_prompt_file
from nn.design_to_main.code_review.pull_request_mini_agent_review.pull_request_mini_agent_review import (
    PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES,
    PULL_REQUEST_MINI_AGENT_REVIEW_OPENING_PROMPT_PATH,
    PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_PATH,
    PULL_REQUEST_MINI_AGENT_REVIEW_SETUP_PATH,
    PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES,
    build_check_brief,
    build_code_fence,
    build_find_brief_template,
    validate_pull_request_mini_agent_review_answer,
)

PULL_REQUEST_REVIEW_TOOL_NAME = "pull_request_review"
PULL_REQUEST_REVIEW_COMMAND = "uv run --project ~/NN python -m nn.design_to_main.code_review.pull_request_review"
PULL_REQUEST_REVIEW_LOG_PATH = Path.home() / ".local" / "state" / "nn-agents" / "code-review" / "pull_request_review.jsonl"
PULL_REQUEST_REVIEW_NN_DIR = Path.home() / "NN"
PULL_REQUEST_REVIEW_TIMEOUT_S = 1200
GH_TIMEOUT_S = 120
# Two findings from different families are the same finding when they name the same file and lines this close (or both no line).
SAME_FINDING_LINE_DISTANCE = 5
EXIT_CODES = {"observed": 0, "too_large": 1}
ANSWER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["output_state", "summary", "findings"],
    "properties": {
        "output_state": {"type": "string", "enum": ["approve", "request_changes"]},
        "summary": {"type": "string"},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["severity", "file", "line", "summary"],
                "properties": {
                    "severity": {"type": "string", "enum": list(PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES)},
                    "file": {"type": "string"},
                    "line": {"type": ["integer", "null"]},
                    "summary": {"type": "string"},
                },
            },
        },
    },
}
# agy's one-line prompt (it reads the pack and brief from files); its master is in NN Agent Instructions.
AGY_BRIEF_PROMPT_FILE = Path(__file__).with_name("pull_request_review__agy_brief__prompt.md")
# codex's part in the second pass: it only checks, and its findings other than defects are minor.
CODEX_CHECK_ROLE_PROMPT_FILE = Path(__file__).with_name("pull_request_review__codex_check_role__prompt.md")
# Everything but reading: a tool no rule covers ends agy's run with no answer, and the user's own agy settings may allow some.
AGY_DENIED_TOOLS = ("mcp(*)", "write_file(*)", "command(*)", "read_url(*)", "execute_url(*)", "download_url(*)")
# DNS on ned-box resolves through systemd-resolved's stub file under /run, which the reviewers' jail otherwise hides.
RESOLVER_FOLDER = Path("/run/systemd/resolve")
# Folders outside $HOME that can hold the user's files: temporary folders, /run, and mounted disks such as a backup of $HOME.
REVIEWER_JAIL_HIDDEN_FOLDERS = ("/tmp", "/var/tmp", "/run", "/mnt", "/media")
REVIEWER_JAIL_PATH = "/usr/local/bin:/usr/bin:/bin"
# agy's sign-in, relative to the home folder.
AGY_SIGN_IN_FILE = Path(".gemini") / "antigravity-cli" / "antigravity-oauth-token"

# runner(argv, stdin_text, env, cwd, timeout_s) -> (exit code or None on timeout, stdout, stderr)
ReviewerRunner = Callable[[list[str], str, dict[str, str], Path, float], tuple[int | None, str, str]]
GhRunner = Callable[[list[str]], bytes]


class PullRequestReviewError(RuntimeError):
    """The PR couldn't be read or the review couldn't be set up; the message says what to do."""


@dataclass(frozen=True)
class Reviewer:
    family: str  # claude, gpt or gemini
    label: str
    model: str


REVIEWERS = (
    Reviewer("claude", "Opus High", "claude-opus-5-6"),
    Reviewer("gpt", "Astra 6.3", "gpt-6.3-astra"),
    Reviewer("gemini", "Gemini Neon High", "gemini-4-neon-high"),
)


@dataclass
class ReviewerOutcome:
    family: str
    model: str
    output_state: str = "error"  # approve, request_changes, timeout or error
    wall_s: float = 0.0
    cost_usd: float | None = None  # only claude reports a price; codex and agy run on flat-rate plans
    usage: dict | None = None  # the CLI's own token counts, the quota a flat-rate plan spends
    summary: str | None = None
    findings: list[dict] = field(default_factory=list)
    unique_findings: list[int] = field(default_factory=list)  # indexes into findings that no other family reported
    candidates: int | None = None  # codex only: how many findings its first pass handed to its second
    problems: list[str] = field(default_factory=list)


@dataclass
class PullRequestReviewResult:
    output_state: str
    repo: str
    number: int
    head_sha: str | None = None
    reviewers: list[ReviewerOutcome] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    def to_json(self) -> dict:
        return asdict(self)


def run_gh(args: list[str]) -> bytes:
    """Run gh and return its raw stdout; raise PullRequestReviewError on failure."""
    try:
        done = subprocess.run(["gh", *args], check=False, capture_output=True, timeout=GH_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PullRequestReviewError(f"gh {' '.join(args[:2])} failed: {exc}") from exc
    if done.returncode != 0:
        lines = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise PullRequestReviewError(f"gh {' '.join(args[:2])} failed: {lines[-1] if lines else 'no output'}")
    return done.stdout


def run_reviewer(argv: list[str], stdin_text: str, env: dict[str, str], cwd: Path, timeout_s: float) -> tuple[int | None, str, str]:
    """Run one reviewer in its own process group; on timeout kill the group and return None as the exit code."""
    with subprocess.Popen(
        argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True
    ) as proc:
        try:
            out, err = proc.communicate(stdin_text, timeout=max(timeout_s, 1))
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            out, err = proc.communicate()
            return None, out, err
        return proc.returncode, out, err


def extract_tarball(data: bytes, dest: Path) -> None:
    """Extract GitHub's tarball of a commit into dest, dropping its top-level folder; the data filter refuses links out and absolute paths."""
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        members = []
        for member in archive.getmembers():
            _, _, inner = member.name.partition("/")
            if inner:
                member.name = inner
                members.append(member)
        archive.extractall(dest, members=members, filter="data")


def build_brief(pr: dict, repo: str, diff: str, files: list[dict], *, find: bool = False) -> str:
    """The same brief pull_request_mini_agent_review sends its second pass, or its first with find."""
    template = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_PATH.read_text(encoding="utf-8")
    if find:
        template = build_find_brief_template(template)
    description = (pr.get("body") or "").strip() or "(none)"
    diff_stat = "\n".join(f" {item['filename']} | +{item.get('additions', 0)} -{item.get('deletions', 0)}" for item in files)
    return template.format(
        number=pr["number"],
        repo=repo,
        title=pr["title"],
        description=description,
        description_fence=build_code_fence(description),
        branch=pr["head"]["ref"],
        head_sha=pr["head"]["sha"],
        base_ref=pr["base"]["ref"],
        files_changed=pr.get("changed_files"),
        additions=pr.get("additions"),
        deletions=pr.get("deletions"),
        diff_stat=diff_stat,
        diff=diff.rstrip(),
        diff_fence=build_code_fence(diff),
    )


def find_codex_auth_file(environ: dict[str, str]) -> Path:
    return Path(environ.get("CODEX_HOME") or Path.home() / ".codex") / "auth.json"


def read_codex_login_copy(copy: Path) -> bytes:
    """Read the login a jailed codex left behind. Raises OSError or ValueError unless it is a plain file holding a JSON
    object: codex can write there, so a hijacked one could leave a link to a key that only we can read."""
    with open(os.open(copy, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError("it is not a plain file")
        data = file.read()
    if not isinstance(json.loads(data), dict):
        raise ValueError("it is not a JSON object")  # noqa: TRY004 - bad content, not a wrong argument type
    return data


def save_refreshed_codex_login(before: bytes, copy: Path, auth_file: Path) -> None:
    """Save the login codex refreshed in its copy back to auth_file, unless auth_file changed meanwhile.

    A refresh token works once, so dropping the copy would leave auth_file logged out. codex renames a new file over
    auth.json, which fails on a bind mount, so the jail can't hold the real file itself.
    """
    after = read_codex_login_copy(copy)
    if after == before or auth_file.read_bytes() != before:
        return
    target = auth_file.resolve()
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".auth.json.", delete=False) as staged:  # created 600
        staged.write(after)
    os.replace(staged.name, target)


def read_reviewer_prompt(path: Path) -> str:
    try:
        return read_prompt_file(path)
    except PromptFileError as exc:
        raise PullRequestReviewError(str(exc)) from exc


def build_reviewer_jail(review_dir: Path, start_dir: Path, mounts: list[str], variables: dict[str, str]) -> list[str]:
    """The bwrap command, up to the reviewer's own, that keeps the machine from a reviewer: it can read the system and
    review_dir, and besides them only what mounts (bwrap arguments) adds. variables join PATH and HOME in its environment."""
    home = str(Path.home())
    jail = ["bwrap", "--ro-bind", "/", "/"]
    for folder in (*REVIEWER_JAIL_HIDDEN_FOLDERS, home):
        jail += ["--tmpfs", folder]
    jail += ["--dev", "/dev", "--proc", "/proc"]
    if RESOLVER_FOLDER.is_dir():
        jail += ["--ro-bind", str(RESOLVER_FOLDER), str(RESOLVER_FOLDER)]
    jail += ["--ro-bind", str(review_dir), str(review_dir), *mounts, "--chdir", str(start_dir), "--clearenv"]
    for name, value in {"PATH": REVIEWER_JAIL_PATH, "HOME": home, **variables}.items():
        jail += ["--setenv", name, value]
    # Its own process list hides the machine's other processes. It also makes a timeout work: --new-session puts the reviewer
    # outside the group run_reviewer kills, and the reviewer dies with bwrap only when bwrap owns the process list.
    return [*jail, "--unshare-pid", "--die-with-parent", "--new-session"]


def build_reviewer_command(reviewer: Reviewer, review_dir: Path, environ: dict[str, str]) -> tuple[list[str], str, dict[str, str]]:
    """Return (argv, stdin text, env) for one reviewer. review_dir holds tree/, pack.md, brief.md and schema.json,
    and for codex find-brief.md. codex's stdin is its first pass's; build_codex_check_stdin gives the second's."""
    tree, pack, brief = review_dir / "tree", review_dir / "pack.md", review_dir / "brief.md"
    schema = review_dir / "schema.json"
    env = build_mini_agent_env(environ)
    if reviewer.family == "claude":
        argv = ["claude", "-p", "--safe-mode", "--restricted", "--output-format", "json", "--model", reviewer.model, "--effort", "high"]
        argv += ["--system-prompt-file", str(pack), "--json-schema", schema.read_text(encoding="utf-8")]
        argv += [
            "--tools",
            "Read,Grep,Glob",
            "--allowedTools",
            "Read,Grep,Glob",
            "--strict-mcp-config",
            "--no-session-persistence",
            "--permission-mode",
            "dontAsk",
        ]
        return argv, brief.read_text(encoding="utf-8"), env
    if reviewer.family == "gpt":
        codex_home = review_dir / "codex-home"
        codex_home.mkdir(mode=0o700)
        shutil.copy2(find_codex_auth_file(environ), codex_home / "auth.json")
        jail = build_reviewer_jail(review_dir, tree, ["--bind", str(codex_home), str(codex_home)], {"CODEX_HOME": str(codex_home)})
        argv = jail + ["codex", "exec", "-m", reviewer.model, "-c", "model_reasoning_effort=high", "-c", "approval_policy=never"]
        # The tree is the PR's, so its AGENTS.md is data to review. The setting stops codex loading it as instructions,
        # and the opening prompt stops codex obeying it when it reads the file itself, which the setting alone doesn't.
        argv += ["-c", "project_doc_max_bytes=0"]
        # Both passes share CODEX_HOME, so a first pass that obeyed the PR could leave settings there for the second.
        argv += ["--ignore-user-config"]
        argv += ["-s", "danger-full-access", "--skip-git-repo-check", "--ephemeral", "--json", "--output-schema", str(schema)]
        argv += ["-o", str(codex_home / "answer.json"), "-"]
        opening = read_reviewer_prompt(PULL_REQUEST_MINI_AGENT_REVIEW_OPENING_PROMPT_PATH)
        # --clearenv leaves bwrap's own environment readable in the jail, at /proc/1/environ, so bwrap gets none of the caller's
        # variables but CODEX_HOME, which says where to save a refreshed login.
        bwrap_env = {"PATH": REVIEWER_JAIL_PATH, **{k: v for k, v in env.items() if k == "CODEX_HOME"}}
        return argv, f"{opening}\n\n{(review_dir / 'find-brief.md').read_text(encoding='utf-8')}", bwrap_env
    allowed = str(review_dir)  # it covers the subfolders too; in agy 1.6.4 a rule ending in /** matches no file
    # Headless agy ends the run with no answer when a tool needs a permission no rule covers; an explicit deny
    # instead tells the model the tool is refused, and it goes on reading.
    settings = {"permissions": {"allow": [f"read_file({allowed})", f"list_dir({allowed})", f"grep_search({allowed})"], "deny": list(AGY_DENIED_TOOLS)}}
    jail, agy = [], "agy"
    if sys.platform == "linux":  # macOS has no bwrap; there only agy's settings limit what it reads, and they let it read /tmp
        agy = shutil.which("agy", path=env.get("PATH")) or agy
        # agy renews an expired sign-in in memory and keeps the same refresh token, so it needs no copy that it can write to.
        mounts = [arg for path in (agy, str(Path.home() / AGY_SIGN_IN_FILE)) for arg in ("--ro-bind", path, path)]
        jail, env = build_reviewer_jail(review_dir, review_dir, mounts, {}), {"PATH": REVIEWER_JAIL_PATH}
    argv = [*jail, agy, "-p", read_reviewer_prompt(AGY_BRIEF_PROMPT_FILE), "--model", reviewer.model, "--sandbox", "--settings", json.dumps(settings)]
    argv += ["--output-format", "json", "--json-schema", str(schema)]
    return argv, "", env


def build_codex_check_stdin(review_dir: Path, findings: list[dict]) -> str:
    """codex's second-pass prompt: check the first pass's findings under the pack and the brief."""
    pack, brief = ((review_dir / name).read_text(encoding="utf-8") for name in ("pack.md", "brief.md"))
    return "\n\n".join(
        (
            read_reviewer_prompt(PULL_REQUEST_MINI_AGENT_REVIEW_OPENING_PROMPT_PATH),
            pack,
            build_check_brief(brief, findings, read_reviewer_prompt(CODEX_CHECK_ROLE_PROMPT_FILE)),
        )
    )


def unwrap_json(value: object) -> object:
    """Decode a value that is JSON text, as many times as it is (agy can return its answer double-encoded)."""
    while isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def parse_codex_usage(stdout: str) -> dict | None:
    """Sum the token counts of every turn.completed event in codex exec --json output (None if it reported none)."""
    usage: dict[str, int] = {}
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type") == "turn.completed" and isinstance(event.get("usage"), dict):
            for key, count in event["usage"].items():
                if isinstance(count, int):
                    usage[key] = usage.get(key, 0) + count
    return usage or None


def add_usage(a: dict | None, b: dict | None) -> dict | None:
    """The token counts of two passes, summed; either may be None."""
    if a is None or b is None:
        return a or b
    return {key: a.get(key, 0) + b.get(key, 0) for key in {**a, **b}}


def parse_reviewer_answer(reviewer: Reviewer, stdout: str, review_dir: Path) -> tuple[dict | None, float | None, dict | None]:
    """Return the reviewer's answer object (or None), its cost in USD when the CLI reports one, and its token usage."""
    if reviewer.family == "gpt":
        answer_file = review_dir / "codex-home" / "answer.json"
        text = answer_file.read_text(encoding="utf-8") if answer_file.exists() else ""
        answer = unwrap_json(text)
        return (answer if isinstance(answer, dict) else parse_mini_agent_answer(text)), None, parse_codex_usage(stdout)
    lines = [line for line in stdout.splitlines() if line.startswith("{")]
    if not lines:
        return None, None, None
    try:
        envelope = json.loads(lines[-1])
    except json.JSONDecodeError:
        return None, None, None
    cost = envelope.get("total_cost_usd") if reviewer.family == "claude" else None
    usage = envelope.get("usage") if isinstance(envelope.get("usage"), dict) else None
    answer = unwrap_json(envelope.get("structured_output"))
    if isinstance(answer, dict) and "output_state" not in answer and len(answer) == 1:
        answer = unwrap_json(next(iter(answer.values())))
    if not isinstance(answer, dict):
        answer = parse_mini_agent_answer(str(envelope.get("result") or envelope.get("response") or ""))
    return answer, cost, usage


def mark_unique_findings(outcomes: list[ReviewerOutcome]) -> None:
    """Set each outcome's unique_findings: findings no other family reported on the same file within SAME_FINDING_LINE_DISTANCE lines."""

    def same(a: dict, b: dict) -> bool:
        if a["file"] != b["file"]:
            return False
        if a["line"] is None or b["line"] is None:
            return a["line"] is None and b["line"] is None
        return abs(a["line"] - b["line"]) <= SAME_FINDING_LINE_DISTANCE

    for outcome in outcomes:
        others = [finding for other in outcomes if other is not outcome for finding in other.findings]
        outcome.unique_findings = [i for i, finding in enumerate(outcome.findings) if not any(same(finding, o) for o in others)]


def review_pull_request(
    repo: str,
    number: int,
    *,
    reviewers: tuple[Reviewer, ...] = REVIEWERS,
    nn_dir: Path = PULL_REQUEST_REVIEW_NN_DIR,
    timeout_s: float = PULL_REQUEST_REVIEW_TIMEOUT_S,
    gh: GhRunner = run_gh,
    runner: ReviewerRunner = run_reviewer,
    log_path: Path = PULL_REQUEST_REVIEW_LOG_PATH,
    environ: dict[str, str] | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> PullRequestReviewResult:
    """Run every reviewer on the PR's head commit in parallel and report what each found."""
    result = PullRequestReviewResult(output_state="error", repo=repo, number=number)
    pr = json.loads(gh(["api", f"repos/{repo}/pulls/{number}"]))
    head = result.head_sha = pr["head"]["sha"]
    diff = gh(["api", f"repos/{repo}/pulls/{number}", "-H", "Accept: application/vnd.github.diff"]).decode("utf-8", "replace")
    if len(diff.encode("utf-8")) > PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES:
        result.output_state = "too_large"
        result.reasons.append(f"the diff is over the brief's {PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES}-byte cap; nothing was reviewed")
        return result
    pages = json.loads(gh(["api", "--paginate", "--slurp", f"repos/{repo}/pulls/{number}/files?per_page=100"]))
    files = [item for page in pages for item in page]
    try:
        pack = build_mini_agent_context_pack(read_mini_agent_setup(nn_dir / PULL_REQUEST_MINI_AGENT_REVIEW_SETUP_PATH), nn_dir)
    except MiniAgentStartError as exc:
        raise PullRequestReviewError(f"can't build the reviewers' context pack from {nn_dir}: {exc}") from exc
    with tempfile.TemporaryDirectory(prefix="nn-pull-request-review-") as folder:
        workspace = Path(folder)
        tarball = gh(["api", f"repos/{repo}/tarball/{head}"])
        started_at = datetime.now(UTC).isoformat(timespec="seconds")
        jobs = []
        for reviewer in reviewers:
            review_dir = workspace / reviewer.family
            (review_dir / "tree").mkdir(parents=True)
            extract_tarball(tarball, review_dir / "tree")
            (review_dir / "pack.md").write_text(pack.text, encoding="utf-8")
            (review_dir / "brief.md").write_text(build_brief(pr, repo, diff, files), encoding="utf-8")
            if reviewer.family == "gpt":
                find_brief = build_brief(pr, repo, diff, files, find=True)
                (review_dir / "find-brief.md").write_text(find_brief, encoding="utf-8")
            (review_dir / "schema.json").write_text(json.dumps(ANSWER_SCHEMA), encoding="utf-8")
            jobs.append((reviewer, review_dir, *build_reviewer_command(reviewer, review_dir, environ if environ is not None else dict(os.environ))))
        outcomes = run_reviewers_in_parallel(jobs, runner, timeout_s, clock)
    mark_unique_findings([o for o in outcomes if o.output_state in ("approve", "request_changes")])
    result.reviewers = outcomes
    answered = [o for o in outcomes if o.output_state in ("approve", "request_changes")]
    result.output_state = "observed" if answered else "error"
    if not answered:
        result.reasons.append("no reviewer gave a usable answer; see each reviewer's problems")
    append_pull_request_review_log(log_path, result, started_at)
    return result


def run_reviewers_in_parallel(jobs: list[tuple], runner: ReviewerRunner, timeout_s: float, clock: Callable[[], float]) -> list[ReviewerOutcome]:
    """Run each (reviewer, review_dir, argv, stdin, env) job in its own thread; return their outcomes in job order."""
    from concurrent.futures import ThreadPoolExecutor

    def run_pass(job: tuple, outcome: ReviewerOutcome, timeout_left_s: float) -> bool:
        """Run the reviewer once and put its answer in outcome; return whether it gave a usable one."""
        reviewer, review_dir, argv, stdin_text, env = job
        outcome.output_state = "error"
        codex_login = review_dir / "codex-home" / "auth.json"
        login_before = codex_login.read_bytes() if reviewer.family == "gpt" else b""
        # agy runs the hooks in .agents/hooks.json of the folder it starts in, so it never starts in the PR's own tree.
        cwd = review_dir if reviewer.family == "gemini" else review_dir / "tree"
        start = clock()
        try:
            code, out, err = runner(argv, stdin_text, env, cwd, timeout_left_s)
        except OSError as exc:
            outcome.problems.append(f"{argv[0]} couldn't start: {exc}")
            return False
        if reviewer.family == "gpt":
            try:
                save_refreshed_codex_login(login_before, codex_login, find_codex_auth_file(env))
            except (OSError, ValueError) as exc:
                outcome.problems.append(f"codex's login copy was not saved back: {exc}; if codex now says it is logged out, log in again")
        outcome.wall_s = round(outcome.wall_s + clock() - start, 1)
        if code is None:
            outcome.output_state = "timeout"
            outcome.problems.append(f"no answer within {timeout_s:.0f} s")
            return False
        answer, outcome.cost_usd, usage = parse_reviewer_answer(reviewer, out, review_dir)
        outcome.usage = add_usage(outcome.usage, usage)
        problems = ["no JSON answer"] if answer is None else validate_pull_request_mini_agent_review_answer(answer)
        if problems:
            tail = (err or out).strip().splitlines()[-3:]
            outcome.problems += [*problems, f"exit {code}: {' | '.join(tail)[:500]}"]
            return False
        outcome.output_state, outcome.summary = answer["output_state"], answer["summary"]
        outcome.findings = [{key: finding.get(key) for key in ("severity", "file", "line", "summary")} for finding in answer["findings"]]
        return True

    def run_one(job: tuple) -> ReviewerOutcome:
        reviewer, review_dir, argv, _, env = job
        outcome = ReviewerOutcome(family=reviewer.family, model=reviewer.model)
        if not run_pass(job, outcome, timeout_s) or reviewer.family != "gpt" or not outcome.findings:
            return outcome
        candidates, outcome.findings, outcome.summary = outcome.findings, [], None
        outcome.candidates = len(candidates)
        (review_dir / "codex-home" / "answer.json").unlink()  # so a second pass that writes no answer can't pass off the first's
        run_pass((reviewer, review_dir, argv, build_codex_check_stdin(review_dir, candidates), env), outcome, max(timeout_s - outcome.wall_s, 1))
        return outcome

    with ThreadPoolExecutor(max_workers=max(len(jobs), 1)) as pool:
        return list(pool.map(run_one, jobs))


def append_pull_request_review_log(log_path: Path, result: PullRequestReviewResult, started_at: str) -> None:
    """Append one JSON line per reviewer: when, which PR and head, the family's verdict, findings, problems, time and cost."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as log:
        for outcome in result.reviewers:
            line = {
                "at": started_at,
                "tool": PULL_REQUEST_REVIEW_TOOL_NAME,
                "repo": result.repo,
                "number": result.number,
                "head_sha": result.head_sha,
                **asdict(outcome),
            }
            log.write(json.dumps(line) + "\n")


def run_pull_request_review_cli(argv: list[str] | None = None, review: Callable[..., PullRequestReviewResult] = review_pull_request) -> int:
    parser = argparse.ArgumentParser(
        prog=PULL_REQUEST_REVIEW_COMMAND,
        description="Exit 0 if at least one reviewer answered, 1 if the diff is too large, 2 on error. Observe mode: posts nothing.",
    )
    parser.add_argument("number", type=int, help="PR number")
    parser.add_argument("--repo", default="nedsnodes/NN", help="owner/repo (default nedsnodes/NN)")
    parser.add_argument("--families", default=",".join(r.family for r in REVIEWERS), help="comma-separated subset of claude,gpt,gemini")
    parser.add_argument("--timeout-s", type=float, default=PULL_REQUEST_REVIEW_TIMEOUT_S, help="per-reviewer limit in seconds (default 1200)")
    parser.add_argument("--nn-dir", type=Path, default=PULL_REQUEST_REVIEW_NN_DIR, help="the NN checkout the context pack comes from (default ~/NN)")
    args = parser.parse_args(argv)
    chosen = tuple(r for r in REVIEWERS if r.family in args.families.split(","))
    if not chosen or len(chosen) != len(set(args.families.split(","))):
        parser.error(f"--families must name some of {', '.join(r.family for r in REVIEWERS)}")
    try:
        result = review(args.repo, args.number, reviewers=chosen, nn_dir=args.nn_dir, timeout_s=args.timeout_s)
    except (PullRequestReviewError, json.JSONDecodeError, KeyError, OSError) as exc:
        result = PullRequestReviewResult("error", args.repo, args.number, reasons=[str(exc)])
    except Exception as exc:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        result = PullRequestReviewResult("error", args.repo, args.number, reasons=[f"unexpected {type(exc).__name__}: {exc}"])
    if result.output_state != "observed":
        print(f"{PULL_REQUEST_REVIEW_TOOL_NAME}: {result.output_state}: {'; '.join(result.reasons)}", file=sys.stderr)
    json.dump(result.to_json(), sys.stdout, indent=2)
    sys.stdout.write("\n")
    return EXIT_CODES.get(result.output_state, 2)


if __name__ == "__main__":
    sys.stderr.write(f"{PULL_REQUEST_REVIEW_TOOL_NAME}: Run the package instead: {PULL_REQUEST_REVIEW_COMMAND}\n")
    sys.exit(2)
