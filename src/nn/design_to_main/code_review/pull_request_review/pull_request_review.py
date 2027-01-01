"""Run codex or agy on a pull request's head commit in a jail, and return what it found.

pull_request_second_family_review calls review_pull_request with one of the two and posts the answer. This module posts nothing. codex (codex exec, effort: choose_codex_effort) runs the models in REVIEWERS: Sol suspects and Astra decides. agy runs Gemini
Neon High, or the model that its caller puts in its Reviewer (agy_medium_trial__common). Both get the same brief as pull_request_mini_agent_review (its prompt and the
project's rules, from its default branch on GitHub), and both review in two passes. The first gets no context pack, and a prompt that asks for
every defect it suspects. The second gets the pack and the brief, checks each of those findings, and drops the wrong and
trivial ones. Each run appends one JSON line per reviewer to ~/.local/state/nn-agents/code-review/pull_request_review.jsonl, and
another to the log of all kinds of reviews, in the folder review_results beside it (review_run_line__common).

Each reviewer reads only the extracted head tree (from GitHub's tarball, never a local checkout), and the machine's keys
and tokens are kept from it, except its own login. codex runs in bwrap with $HOME, temporary folders, /run, mounted
disks (REVIEWER_JAIL_HIDDEN_FOLDERS), the machine's other processes and the caller's
environment hidden, and a private CODEX_HOME holding only a copy of its auth.json, which it can
read (a login codex refreshes there is saved back to the real file, since a refresh
spends the old one). The connectors that come with that login, such as Gmail and Google Drive,
are switched off. agy runs headless in the same kind of jail,
where it can read its own program and sign-in but change neither. Its settings also allow reads only
inside the review folder. It starts beside the PR's tree, not in it, so it doesn't run the PR's own .agents/hooks.json.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import signal
import stat
import subprocess
import tarfile
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import build_mini_agent_env, parse_mini_agent_answer
from nn.common.installation_settings__common import INSTALLATION_SETTINGS_PATH
from nn.common.project_settings__common import PROJECT_SETTINGS_FILE_NAME, ProjectSettingsError, ReviewSettings, parse_review_settings
from nn.common.prompt_file__common import PromptFileError, read_prompt_file
from nn.design_to_main.code_review.agy_medium_trial__common import AGY_HIGH_MODEL
from nn.design_to_main.code_review.codex_sparing__common import ShortRepeat, is_codex_at_medium_effort
from nn.design_to_main.code_review.pull_request_mini_agent_review.posted_review__common import PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES, build_code_fence
from nn.design_to_main.code_review.pull_request_mini_agent_review.pull_request_mini_agent_review import PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES
from nn.design_to_main.code_review.pull_request_mini_agent_review.review_answer_check__common import (
    REVIEW_FINDING_KEYS,
    REVIEW_FINDING_KINDS,
    drop_findings_without_evidence,
    validate_pull_request_mini_agent_review_answer,
)
from nn.design_to_main.code_review.pull_request_mini_agent_review.review_focus__common import ReviewFocus, choose_review_focus
from nn.design_to_main.code_review.pull_request_mini_agent_review.review_job__common import (
    PULL_REQUEST_MINI_AGENT_REVIEW_OPENING_PROMPT_PATH,
    PullRequestMiniAgentReviewError,
    ReviewPrompts,
    build_candidates,
    build_check_brief,
    build_review_briefs,
    read_project_review,
)
from nn.design_to_main.code_review.pull_request_mini_agent_review.review_run_line__common import (
    ReviewPass,
    list_prompt_files,
    log_code_review_run,
)

PULL_REQUEST_REVIEW_TOOL_NAME = "pull_request_review"
PULL_REQUEST_REVIEW_LOG_PATH = Path.home() / ".local" / "state" / "nn-agents" / "code-review" / "pull_request_review.jsonl"
PULL_REQUEST_REVIEW_TIMEOUT_S = 1200
CODEX_EFFORT = "high"
CODEX_LOWER_EFFORT = "medium"  # until CODEX_MEDIUM_EFFORT_UNTIL (codex_sparing__common)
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
                "required": list(REVIEW_FINDING_KEYS),
                "properties": {
                    "severity": {"type": "string", "enum": list(PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES)},
                    "file": {"type": "string"},
                    "line": {"type": ["integer", "null"]},
                    "summary": {"type": "string"},
                    "kind": {"type": "string", "enum": list(REVIEW_FINDING_KINDS)},
                    "evidence_file": {"type": ["string", "null"]},
                    "evidence_quote": {"type": ["string", "null"]},
                },
            },
        },
    },
}
# agy's one-line prompt (it reads the pack and brief from files); its master is in NN Agent Instructions.
AGY_BRIEF_PROMPT_FILE = Path(__file__).with_name("pull_request_review_agy_brief__prompt.md")
# agy's pack.md in the first pass, which its prompt tells it to read.
AGY_FIND_PACK = "There is no standing context for this pass.\n"
# The reviewer's part in the second pass: it only checks, and its findings other than defects are minor.
CHECK_ROLE_PROMPT_FILE = Path(__file__).with_name("pull_request_review_check_role__prompt.md")
# Everything but reading: a tool no rule covers ends agy's run with no answer, and the user's own agy settings may allow some.
AGY_DENIED_TOOLS = ("mcp(*)", "write_file(*)", "command(*)", "read_url(*)", "execute_url(*)", "download_url(*)")
# What codex does in a short repeat review (codex_sparing__common), after the whole brief.
SHORT_REPEAT_PROMPT_FILE = Path(__file__).with_name("pull_request_review_short_repeat__prompt.md")
# DNS on ned-box resolves through systemd-resolved's stub file under /run, which the reviewers' jail otherwise hides.
RESOLVER_FOLDER = Path("/run/systemd/resolve")
# Folders outside $HOME that can hold the user's files: temporary folders, /run, and mounted disks such as a backup of $HOME.
REVIEWER_JAIL_HIDDEN_FOLDERS = ("/tmp", "/var/tmp", "/run", "/mnt", "/media")
# The installation's settings name private projects, and the merge gate's logs quote their reviews. The merge gate, as which the reviewers run, may read both.
PRIVATE_PROJECTS_FOLDERS = (INSTALLATION_SETTINGS_PATH.parent, Path("/var/lib/nn-merge-gate"))
REVIEWER_JAIL_PATH = "/usr/local/bin:/usr/bin:/bin"
# agy's sign-in, relative to the home folder: antigravity-oauth-token, or, where antigravity-oauth-token-unified-session
# exists, antigravity-oauth-token-unified (agy 1.6.4). agy needs to see that marker too.
AGY_SIGN_IN_FOLDER = Path(".gemini") / "antigravity-cli"
AGY_SIGN_IN_FILES = "antigravity-oauth-token*"

# runner(argv, stdin_text, env, cwd, timeout_s) -> (exit code or None on timeout, stdout, stderr)
ReviewerRunner = Callable[[list[str], str, dict[str, str], Path, float], tuple[int | None, str, str]]
GhRunner = Callable[[list[str]], bytes]


class PullRequestReviewError(RuntimeError):
    """The PR couldn't be read or the review couldn't be set up; the message says what to do."""


@dataclass(frozen=True)
class Reviewer:
    family: str  # gpt (codex) or gemini (agy)
    model: str
    find_model: str | None = None  # runs the first pass; None: model runs both


REVIEWERS = (
    # A trial from 2026-12-29 to 2027-01-05: at list prices Sol costs a quarter of Astra. To end it, take out find_model here.
    Reviewer("gpt", "gpt-6.3-astra", find_model="gpt-6.2-sol"),
    Reviewer("gemini", AGY_HIGH_MODEL),
)


@dataclass
class ReviewerOutcome:
    family: str
    model: str
    find_model: str  # ran the first pass; model ran the second
    focus: str = "code"  # what it was told to look for (review_focus__common)
    short_repeat_since: str | None = None  # in a short repeat review: the commit of codex's last review of the whole PR
    output_state: str = "error"  # approve, request_changes, timeout or error
    wall_s: float = 0.0
    usage: dict | None = None  # the CLI's own token counts of both passes, the quota a flat-rate plan spends
    find_usage: dict | None = None  # those of the first pass
    find_wall_s: float | None = None  # the first pass's part of wall_s
    summary: str | None = None
    findings: list[dict] = field(default_factory=list)
    candidates: int | None = None  # how many findings the first pass handed to the second
    dropped: list[dict] = field(default_factory=list)  # findings whose evidence isn't there, for the log only
    suspected: list[dict] | None = None  # the first pass's findings, as the second got them, for the log only
    codex_version: str | None = None  # for the log only
    problems: list[str] = field(default_factory=list)


@dataclass
class PullRequestReviewResult:
    output_state: str
    repo: str
    number: int
    head_sha: str | None = None
    reviewers: list[ReviewerOutcome] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


def run_reviewer(argv: list[str], stdin_text: str, env: dict[str, str], cwd: Path, timeout_s: float) -> tuple[int | None, str, str]:
    """Run one reviewer in its own process group; on timeout kill the group and return None as the exit code."""
    with subprocess.Popen(
        argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True
    ) as proc:
        try:
            out, err = proc.communicate(stdin_text, timeout=max(timeout_s, 1))
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            return None, *proc.communicate()
        return proc.returncode, out, err


def read_codex_version() -> str | None:
    """The version of the installed codex, for the log (None if it can't say), since a review can change with it.

    There is none for agy, because agy can update itself whenever it starts, and the merge gate's copy must not."""
    try:
        proc = subprocess.run(
            [shutil.which("codex", path=REVIEWER_JAIL_PATH) or "codex", "--version"],
            env={"PATH": REVIEWER_JAIL_PATH, "HOME": str(Path.home())},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (proc.stdout.strip() or None) if proc.returncode == 0 else None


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


def read_reviewer_prompt(path: Path, **fields: object) -> str:
    try:
        return read_prompt_file(path, **fields)
    except PromptFileError as exc:
        raise PullRequestReviewError(str(exc)) from exc


def build_reviewer_jail(review_dir: Path, start_dir: Path, mounts: list[str], variables: dict[str, str]) -> list[str]:
    """The bwrap command, up to the reviewer's own, that keeps the machine from a reviewer: it can read the system and
    review_dir, and besides them only what mounts (bwrap arguments) adds. variables join PATH and HOME in its environment."""
    home = str(Path.home())
    jail = ["bwrap", "--ro-bind", "/", "/"]
    private = [str(folder) for folder in PRIVATE_PROJECTS_FOLDERS if folder.is_dir()]  # bwrap can't hide what isn't there
    for folder in (*REVIEWER_JAIL_HIDDEN_FOLDERS, *private, home):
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


def read_project_file(gh: GhRunner, repo: str, pr: dict, path: str) -> bytes:
    """A file of the project as it is on the default branch now, whatever the PR changes."""
    branch = quote(pr["base"]["repo"]["default_branch"], safe="")
    return gh(["api", f"repos/{repo}/contents/{quote(path)}?ref={branch}", "-H", "Accept: application/vnd.github.raw+json"])


def read_review_settings(gh: GhRunner, repo: str, pr: dict) -> ReviewSettings:
    try:
        return parse_review_settings(read_project_file(gh, repo, pr, PROJECT_SETTINGS_FILE_NAME).decode("utf-8"))
    except (ProjectSettingsError, UnicodeDecodeError) as exc:
        raise PullRequestReviewError(f"the review settings on the default branch of {repo} are unusable: {exc}") from exc


def choose_codex_effort(now: datetime) -> str:
    return CODEX_LOWER_EFFORT if is_codex_at_medium_effort(now) else CODEX_EFFORT


def build_reviewer_command(
    reviewer: Reviewer, review_dir: Path, environ: dict[str, str], codex_effort: str = CODEX_EFFORT
) -> tuple[list[str], str, dict[str, str]]:
    """Return (argv, stdin text, env) for one reviewer's first pass. review_dir holds tree/, pack.md, brief.md, find-brief.md and
    schema.json. The second pass has the same argv, but with reviewer.model:
    codex reads its brief on stdin, and agy from the files its prompt names."""
    schema = str(review_dir / "schema.json")
    env = build_mini_agent_env(environ)
    model = reviewer.find_model or reviewer.model
    if reviewer.family == "gpt":
        codex_home = review_dir / "codex-home"
        codex_home.mkdir(mode=0o700)
        shutil.copy2(find_codex_auth_file(environ), codex_home / "auth.json")
        argv = build_reviewer_jail(review_dir, review_dir / "tree", ["--bind", str(codex_home), str(codex_home)], {"CODEX_HOME": str(codex_home)})
        argv += ["codex", "exec", "-m", model, "--effort", codex_effort, "-c", "approval_policy=never"]
        # The tree is the PR's, so its AGENTS.md is data to review. The setting stops codex loading it as instructions,
        # and the opening prompt stops codex obeying it when it reads the file itself, which the setting alone doesn't.
        argv += ["-c", "project_doc_max_bytes=0"]
        # Both passes share CODEX_HOME, so a first pass that obeyed the PR could leave settings there for the second.
        argv += ["--ignore-user-config"]
        # The fast speeds use up the weekly limit faster. Switched off here, no default of the account or the model can bring them in.
        argv += ["--disable", "fast_mode", "--disable", "ultrafast_mode"]
        # The login brings the ChatGPT account's connectors (Gmail, Google Drive, Wallet and more), which no jail keeps out.
        argv += ["--disable", "apps", "--disable", "plugins", "--disable", "remote_plugin"]
        argv += ["-s", "danger-full-access", "--skip-git-repo-check", "--ephemeral", "--json", "--output-schema", schema]
        argv += ["-o", str(codex_home / "answer.json"), "-"]
        opening = read_reviewer_prompt(PULL_REQUEST_MINI_AGENT_REVIEW_OPENING_PROMPT_PATH)
        # --clearenv leaves bwrap's own environment readable in the jail, at /proc/1/environ, so bwrap gets none of the caller's
        # variables but CODEX_HOME, which says where to save a refreshed login.
        bwrap_env = {"PATH": REVIEWER_JAIL_PATH, **{k: v for k, v in env.items() if k == "CODEX_HOME"}}
        return argv, f"{opening}\n\n{(review_dir / 'find-brief.md').read_text(encoding='utf-8')}", bwrap_env
    # A rule for review_dir covers the subfolders too; in agy 1.6.4 a rule ending in /** matches no file.
    # Headless agy ends the run with no answer when a tool needs a permission no rule covers; an explicit deny
    # instead tells the model the tool is refused, and it goes on reading.
    settings = {"permissions": {"allow": [f"read_file({review_dir})", f"list_dir({review_dir})", f"grep_search({review_dir})"], "deny": list(AGY_DENIED_TOOLS)}}
    agy = shutil.which("agy", path=env.get("PATH")) or "agy"
    # agy renews an expired sign-in in memory and keeps the same refresh token, so it needs no copy that it can write to.
    sign_in = sorted((Path.home() / AGY_SIGN_IN_FOLDER).glob(AGY_SIGN_IN_FILES))
    mounts = [arg for path in (agy, *map(str, sign_in)) for arg in ("--ro-bind", path, path)]
    argv = [
        *build_reviewer_jail(review_dir, review_dir, mounts, {}),
        agy,
        "-p",
        read_reviewer_prompt(AGY_BRIEF_PROMPT_FILE),
        "--model",
        model,
        "--sandbox",
        "--settings",
        json.dumps(settings),
        "--output-format",
        "json",
        "--json-schema",
        schema,
    ]
    return argv, "", {"PATH": REVIEWER_JAIL_PATH}


def build_reviewer_check_brief(brief: str, findings: list[dict], focus: ReviewFocus, prompts: ReviewPrompts) -> str:
    """The second pass's brief: check the first pass's findings."""
    return build_check_brief(brief, findings, read_reviewer_prompt(CHECK_ROLE_PROMPT_FILE), focus, prompts)


def build_codex_request(pack: str, brief: str) -> str:
    """What codex reads on stdin in a pass that judges: the opening, the rules and the brief."""
    return "\n\n".join((read_reviewer_prompt(PULL_REQUEST_MINI_AGENT_REVIEW_OPENING_PROMPT_PATH), pack, brief))


def build_short_repeat_brief(brief: str, repeat: ShortRepeat) -> str:
    """The whole brief, then what a short repeat review does with it."""
    task = read_reviewer_prompt(
        SHORT_REPEAT_PROMPT_FILE,
        since=repeat.since,
        earlier_reviews=repeat.earlier_reviews,
        reviews_fence=build_code_fence(repeat.earlier_reviews),
        changes=repeat.changes.rstrip() or "(none: it is the same commit)",
        changes_fence=build_code_fence(repeat.changes),
    )
    return f"{brief}\n\n{task}"


def write_agy_pass(review_dir: Path, pack: str, brief: str) -> None:
    """Put a pack and a brief in review_dir, where agy's prompt tells it to read one pass's."""
    (review_dir / "pack.md").write_text(pack, encoding="utf-8")
    (review_dir / "brief.md").write_text(brief, encoding="utf-8")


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
            usage = add_usage(usage, {key: count for key, count in event["usage"].items() if isinstance(count, int)})
    return usage or None


def add_usage(a: dict | None, b: dict | None) -> dict | None:
    """The token counts of two passes, summed; either may be None."""
    if a is None or b is None:
        return a or b
    return {key: a.get(key, 0) + b.get(key, 0) for key in {**a, **b}}


def parse_reviewer_answer(reviewer: Reviewer, stdout: str, review_dir: Path) -> tuple[dict | None, dict | None]:
    """Return the reviewer's answer object (or None) and its token usage."""
    if reviewer.family == "gpt":
        answer_file = review_dir / "codex-home" / "answer.json"
        text = answer_file.read_text(encoding="utf-8") if answer_file.exists() else ""
        answer = unwrap_json(text)
        return (answer if isinstance(answer, dict) else parse_mini_agent_answer(text)), parse_codex_usage(stdout)
    lines = [line for line in stdout.splitlines() if line.startswith("{")]
    try:
        envelope = json.loads(lines[-1])
    except (IndexError, json.JSONDecodeError):
        return None, None
    usage = envelope.get("usage")
    answer = unwrap_json(envelope.get("structured_output"))
    if isinstance(answer, dict) and "output_state" not in answer and len(answer) == 1:
        answer = unwrap_json(next(iter(answer.values())))
    if not isinstance(answer, dict):
        answer = parse_mini_agent_answer(str(envelope.get("response") or ""))
    return answer, usage if isinstance(usage, dict) else None


def review_pull_request(
    repo: str,
    number: int,
    *,
    reviewers: tuple[Reviewer, ...],
    gh: GhRunner,
    timeout_s: float = PULL_REQUEST_REVIEW_TIMEOUT_S,
    runner: ReviewerRunner = run_reviewer,
    log_path: Path = PULL_REQUEST_REVIEW_LOG_PATH,
    environ: dict[str, str] | None = None,
    clock: Callable[[], float] = time.monotonic,
    read_codex_version: Callable[[], str | None] = read_codex_version,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    short_repeat: ShortRepeat | None = None,
) -> PullRequestReviewResult:
    """Run every reviewer on the PR's head commit in parallel and report what each found. With short_repeat, codex makes a short repeat review."""
    result = PullRequestReviewResult(output_state="error", repo=repo, number=number)
    pr_path = f"repos/{repo}/pulls/{number}"
    pr = json.loads(gh(["api", pr_path]))
    head = result.head_sha = pr["head"]["sha"]
    diff = gh(["api", pr_path, "-H", "Accept: application/vnd.github.diff"]).decode("utf-8", "replace")
    if len(diff.encode("utf-8")) > PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES:
        result.output_state = "too_large"
        result.reasons.append(f"the diff is over the brief's {PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES}-byte cap; nothing was reviewed")
        return result
    pages = json.loads(gh(["api", "--paginate", "--slurp", f"{pr_path}/files?per_page=100"]))
    diff_stat = "\n".join(f" {item['filename']} | +{item.get('additions', 0)} -{item.get('deletions', 0)}" for page in pages for item in page)
    with tempfile.TemporaryDirectory(prefix="nn-pull-request-review-") as folder:
        workspace = Path(folder)
        try:
            project = read_project_review(lambda path: read_project_file(gh, repo, pr, path), repo, pr, workspace / "project")
            focuses = [choose_review_focus(diff, reviewer.family, project.settings.reviewer_texts) for reviewer in reviewers]
            briefs = [build_review_briefs(repo, pr, head, diff, diff_stat, focus, project.prompts) for focus in focuses]
        except PullRequestMiniAgentReviewError as exc:
            raise PullRequestReviewError(str(exc)) from exc
        pack = project.pack
        tarball = gh(["api", f"repos/{repo}/tarball/{head}"])
        started_at = datetime.now(UTC).isoformat(timespec="seconds")
        codex_effort = choose_codex_effort(now()) if project.settings.trials else CODEX_EFFORT
        jobs = []
        for given_reviewer, (find_brief, brief) in zip(reviewers, briefs, strict=True):
            is_short = short_repeat is not None and given_reviewer.family == "gpt"
            has_one_model = is_short or not project.settings.trials  # a cheaper model for the first pass is a trial too
            reviewer = replace(given_reviewer, find_model=None) if has_one_model else given_reviewer
            review_dir = workspace / reviewer.family
            (review_dir / "tree").mkdir(parents=True)
            extract_tarball(tarball, review_dir / "tree")
            write_agy_pass(review_dir, pack.text, brief)
            (review_dir / "find-brief.md").write_text(find_brief, encoding="utf-8")
            (review_dir / "schema.json").write_text(json.dumps(ANSWER_SCHEMA), encoding="utf-8")
            argv, stdin_text, env = build_reviewer_command(reviewer, review_dir, environ if environ is not None else dict(os.environ), codex_effort)
            if is_short:
                stdin_text = build_codex_request(pack.text, build_short_repeat_brief(brief, short_repeat))
            jobs.append((reviewer, review_dir, argv, stdin_text, env))
        # Before the reviews, because codex_update can switch codex to a new version while they run.
        versions = [read_codex_version() if reviewer.family == "gpt" else None for reviewer in reviewers]
        outcomes = run_reviewers_in_parallel(jobs, focuses, project.prompts, runner, timeout_s, clock, pr.get("body"), short_repeat)
        for outcome, focus in zip(outcomes, focuses, strict=True):
            log_run_line(
                log_path.parent,
                outcome,
                focus,
                project.prompts,
                repo=repo,
                pr=pr,
                head_sha=head,
                diff=diff,
                head_dir=workspace / outcome.family / "tree",
                codex_effort=codex_effort,
            )
    for outcome, version in zip(outcomes, versions, strict=True):
        outcome.codex_version = version
    result.reviewers = outcomes
    if any(outcome.output_state in ("approve", "request_changes") for outcome in outcomes):
        result.output_state = "observed"
    else:
        result.reasons.append("no reviewer gave a usable answer; see each reviewer's problems")
    append_pull_request_review_log(log_path, result, started_at)
    return result


def run_reviewers_in_parallel(
    jobs: list[tuple],
    focuses: list[ReviewFocus],
    prompts: ReviewPrompts,
    runner: ReviewerRunner,
    timeout_s: float,
    clock: Callable[[], float],
    description: str | None,
    short_repeat: ShortRepeat | None = None,
) -> list[ReviewerOutcome]:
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
        answer, usage = parse_reviewer_answer(reviewer, out, review_dir)
        outcome.usage = add_usage(outcome.usage, usage)
        problems = ["no JSON answer"] if answer is None else validate_pull_request_mini_agent_review_answer(answer)
        if problems:
            tail = (err or out).strip().splitlines()[-3:]
            outcome.problems += [*problems, f"exit {code}: {' | '.join(tail)[:500]}"]
            return False
        outcome.output_state = answer["output_state"]
        outcome.summary = answer["summary"]
        outcome.findings = [{key: finding.get(key) for key in REVIEW_FINDING_KEYS} for finding in answer["findings"]]
        return True

    def drop_unproven(outcome: ReviewerOutcome, review_dir: Path, pack: str, focus: ReviewFocus) -> None:
        """Take out the findings whose evidence isn't there, and set the verdict by those that are left."""
        answer = {"findings": outcome.findings}
        outcome.dropped = drop_findings_without_evidence(
            answer, head_dir=review_dir / "tree", pack_text=pack, description=description, failure_label=focus.failure_quote_label
        )
        outcome.findings = answer["findings"]
        outcome.output_state = answer["output_state"]

    def run_one(job: tuple, focus: ReviewFocus) -> ReviewerOutcome:
        reviewer, review_dir, argv, stdin_text, env = job
        find_model = reviewer.find_model or reviewer.model
        outcome = ReviewerOutcome(reviewer.family, reviewer.model, find_model, focus.name)
        if short_repeat is not None and reviewer.family == "gpt":
            outcome.short_repeat_since = short_repeat.since
        pack, brief, find_brief = ((review_dir / name).read_text(encoding="utf-8") for name in ("pack.md", "brief.md", "find-brief.md"))
        if reviewer.family == "gemini":
            write_agy_pass(review_dir, AGY_FIND_PACK, find_brief)
        has_answer = run_pass(job, outcome, timeout_s)
        outcome.find_usage, outcome.find_wall_s = outcome.usage, outcome.wall_s
        if not has_answer:
            return outcome
        if outcome.short_repeat_since:  # its only pass has already judged
            drop_unproven(outcome, review_dir, pack, focus)
            return outcome
        if not outcome.findings:
            outcome.output_state = "approve"
            return outcome
        candidates = outcome.findings
        outcome.findings = []
        outcome.summary = None
        outcome.candidates = len(candidates)
        outcome.suspected = build_candidates(candidates)
        check_brief = build_reviewer_check_brief(brief, candidates, focus, prompts)
        if reviewer.family == "gemini":
            write_agy_pass(review_dir, pack, check_brief)
        else:
            (review_dir / "codex-home" / "answer.json").unlink()  # so a second pass that writes no answer can't pass off the first's
            stdin_text = build_codex_request(pack, check_brief)
        argv = [reviewer.model if arg == find_model else arg for arg in argv]
        if run_pass((reviewer, review_dir, argv, stdin_text, env), outcome, max(timeout_s - outcome.wall_s, 1)):
            drop_unproven(outcome, review_dir, pack, focus)
        return outcome

    with ThreadPoolExecutor(max_workers=max(len(jobs), 1)) as pool:
        return list(pool.map(run_one, jobs, focuses))


def log_run_line(
    log_folder: Path,
    outcome: ReviewerOutcome,
    focus: ReviewFocus,
    prompts: ReviewPrompts,
    *,
    repo: str,
    pr: dict,
    head_sha: str,
    diff: str,
    head_dir: Path,
    codex_effort: str,
) -> None:
    """Write the outcome in the log of all kinds of reviews."""
    is_codex = outcome.family == "gpt"
    answered = outcome.output_state in ("approve", "request_changes")
    reported = len(outcome.findings) if answered else None
    has_second_pass = outcome.candidates is not None
    passes = [ReviewPass(model=outcome.find_model, seconds=outcome.find_wall_s, findings=outcome.candidates if has_second_pass else reported)]
    if has_second_pass:
        passes.append(ReviewPass(model=outcome.model, seconds=round(outcome.wall_s - (outcome.find_wall_s or 0), 1), findings=reported))
    opening = PULL_REQUEST_MINI_AGENT_REVIEW_OPENING_PROMPT_PATH if is_codex else AGY_BRIEF_PROMPT_FILE  # of both passes
    prompt_files = list_prompt_files(focus, prompts, find_opening=opening, check_opening=opening, check_role=CHECK_ROLE_PROMPT_FILE)
    pass_names = ("find", "check")
    if outcome.short_repeat_since:
        # Its one pass gets the second pass's prompt, but for the last two files, which are about the suspicions.
        prompt_files, pass_names = ([*prompt_files[1][:-2], SHORT_REPEAT_PROMPT_FILE], []), ("short_repeat",)
    log_code_review_run(
        log_folder,
        reader="codex" if is_codex else "agy",
        effort=codex_effort if is_codex else None,
        prompt_files=prompt_files,
        passes=passes,
        pass_names=pass_names,
        answered=answered,
        findings=outcome.findings,
        head_dir=head_dir,
        repo=repo,
        pr=pr,
        head_sha=head_sha,
        diff=diff,
        now=datetime.now(UTC),
    )


def append_pull_request_review_log(log_path: Path, result: PullRequestReviewResult, started_at: str) -> None:
    """Append one JSON line per reviewer: when, which PR and head, the family's verdict, findings, problems, time and token usage."""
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
