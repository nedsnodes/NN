"""Whether a pull request of NN may go the short way: merge with Claude's approval alone, in a trial of 20 small, exact changes.

codex or agy reads the merged changes afterwards, in batches. The merge program and run_reviews ask the same functions, so that they can't disagree:
find_short_way_disqualifications judges the pull request itself, and find_short_way_closed_reasons whether the short way is open to anybody now.
An empty list means yes. The read functions get what the two need from GitHub.

The count is kept in labels on GitHub only:
  short_way           the author asks for the short way
  short_way_batch     a pull request only for reading, which is never merged; its description names the changes in it: Short way batch: 1641, 1643
  FAULT_LABELS        on a merged change, one for each fault that it brought in; only external_benchmarks_manager sets them
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from nn.common.project_settings__common import PROJECT_SETTINGS_FILE_NAME, parse_review_settings
from nn.design_to_main.code_review.pull_request_mini_agent_review.review_focus__common import is_agent_text

SHORT_WAY_REPO = "nedsnodes/NN"
SHORT_WAY_LABEL = "short_way"
BATCH_LABEL = "short_way_batch"
FAULT_LABELS = ("short_way_fault", "short_way_second_fault", "short_way_third_fault")
SECOND_REVIEWERS = ("nn-codex", "nn-agy")

MAX_CODE_LINES = 30  # added and deleted, outside tests
MAX_MERGED = 20
MAX_FAULTS = 2
# The short way closes when this much waits to be read.
BATCH_CHANGES = 10
BATCH_CODE_LINES = 200
BATCH_AGE = timedelta(hours=24)

REQUEST_LINE = re.compile(r'^\W*(Short way:\W*["“].*\w.*["”])\W*$', re.MULTILINE | re.IGNORECASE)
BATCH_LINE = re.compile(r"^\W*Short way batch:(.*)$", re.MULTILINE | re.IGNORECASE)
# The pages that agents get in their first prompt.
AGENT_START_FILES = Path(__file__).parents[3] / "agent_systems" / "agent_instructions" / "agent_start_files.json"
CODE_ENDINGS = (".py", ".sh", ".js", ".mjs", ".ts", ".jsx", ".tsx", ".css", ".html")
TEST_PATH = re.compile(r"(^|/)tests/|__test\.py$|(^|/)conftest\.py$")
# Programs that decide what reaches main, with their tests, what sets up many tests at once, and those whose path says that they delete, send, publish, or handle keys, rights or backups.
RISKY_PLACES = re.compile(
    r"^\.github/|(^|/)conftest\.py$|^src/nn/design_to_main/|^src/nn/identity_and_security/|^src/nn/test_systems/affected_tests_run/|^src/nn/tools/changed_files_check/"
    r"|hook|backup|cloud_copy|delet|sweep|cleanup|trash|send|mail|publish|export|website|marketing|token|secret|credential|sign_in|login|oauth"
    r"|permission|sudo|(^|[/_])keys?([/_.]|$)",
    re.IGNORECASE,
)
# Calls that do such things, looked for in the whole text of a changed program.
RISKY_CALLS = re.compile(
    r"rmtree|\bunlink(Sync)?\(|os\.remove|\brmdir|removedirs|[\"']rm[\"']|\brm -|[\"']push[\"']|git push|--force|smtplib|urlopen|\bfetch\(|\bcurl\b"
    r"|requests\.(post|put|patch|delete)|[\"'](POST|PUT|PATCH|DELETE)[\"']|systemctl|os\.kill|\.kill\(|killpg|\.terminate\(|chmod|chown|setfacl"
    r"|SendMessage|send_",
)

# Deleting a file that the program itself has just made, known by the names that our programs give it, does no lasting harm:
# temporary.unlink(), unfinished.unlink(), Path(temporary.name).unlink(), os.unlink(tmp_name).
OWN_TEMPORARY_FILE = r"(temporary|unfinished|tmp|temp)(_\w+)?(\.name)?"
TEMPORARY_FILE_DELETION = re.compile(rf"(?<![\w.])(Path\({OWN_TEMPORARY_FILE}\)|{OWN_TEMPORARY_FILE})\.unlink\(|\bos\.unlink\({OWN_TEMPORARY_FILE}(?=[,)])")

# The pull requests of the trial. Only the right to read pull requests is needed.
TRIAL_QUERY = """query($owner:String!,$name:String!,$labels:[String!]){repository(owner:$owner,name:$name){
pullRequests(labels:$labels,first:100){pageInfo{hasNextPage} nodes{number state mergedAt body headRefOid
labels(first:30){nodes{name}} files(first:100){pageInfo{hasNextPage} nodes{path additions deletions}}
reviews(last:100){nodes{author{login} state commit{oid}}}}}}}"""

RAW_FILE = ("-H", "Accept: application/vnd.github.raw+json")  # without it, GitHub puts JSON around a file

AskGitHub = Callable[[list[str]], str]  # runs gh with these arguments and returns what it prints


class ShortWayUnreadableError(RuntimeError):
    """GitHub's answer doesn't show enough to decide."""


@dataclass(frozen=True)
class ChangedFile:
    path: str
    changed_lines: int
    texts: tuple[str, ...] = ()  # of a program: its whole text before and after the change, as far as there is one


@dataclass(frozen=True)
class TrialPullRequest:
    number: int
    labels: frozenset[str]
    description: str
    merged_at: datetime | None
    files: tuple[ChangedFile, ...]
    head_reviews: tuple[tuple[str, str], ...]  # the login and the state of each review of the present head

    @property
    def went_short_way(self) -> bool:
        """Whether it merged without codex's or agy's approval. One that asked for the short way, but got both approvals, isn't in the trial."""
        has_second_approval = any(login in SECOND_REVIEWERS and state == "APPROVED" for login, state in self.head_reviews)
        return SHORT_WAY_LABEL in self.labels and self.merged_at is not None and not has_second_approval


def asks_for_short_way(pr: dict) -> bool:
    """Whether the pull request, as GitHub's REST API gives it, has the label."""
    return any(label["name"] == SHORT_WAY_LABEL for label in pr.get("labels") or [])


def is_batch(pr: dict) -> bool:
    return any(label["name"] == BATCH_LABEL for label in pr.get("labels") or [])


def find_request(pr: dict) -> str | None:
    """The line of the pull request's description that quotes the request, without what stands around it, or None.

    Claude's review repeats it, which shows that Claude has judged the change by this request."""
    found = REQUEST_LINE.search((pr.get("body") or "").replace("\r", ""))
    return found[1] if found else None


def is_code(path: str) -> bool:
    return path.endswith(CODE_ENDINGS) and not TEST_PATH.search(path)


def count_code_lines(files: Iterable[ChangedFile]) -> int:
    return sum(file.changed_lines for file in files if is_code(file.path))


def read_agent_start_files() -> set[str]:
    kinds = json.loads(AGENT_START_FILES.read_text(encoding="utf-8"))["kinds"]
    return {entry["file"] for entries in kinds.values() for entry in entries if "file" in entry}


def find_risky_call(text: str) -> str | None:
    found = RISKY_CALLS.search(TEMPORARY_FILE_DELETION.sub("", text))
    return found[0] if found else None


def find_change_disqualifications(files: Collection[ChangedFile], reviewer_texts: Collection[str]) -> list[str]:
    """Why the change itself must go the long way, whoever asked for it and reviewed it."""
    reasons = []
    lines = count_code_lines(files)
    start_files = read_agent_start_files()
    if not any(is_code(file.path) for file in files):
        reasons.append("it changes no program outside tests")
    if lines > MAX_CODE_LINES:
        reasons.append(f"it changes {lines} lines of code outside tests, and at most {MAX_CODE_LINES} are allowed")
    for file in files:
        if is_agent_text(file.path, reviewer_texts) or file.path in start_files:
            reasons.append(f"{file.path} is a text that agents act on")
        elif RISKY_PLACES.search(file.path):
            reasons.append(f"{file.path} is in a place that always goes the long way")
        elif TEST_PATH.search(file.path):
            continue
        elif not file.path.endswith((*CODE_ENDINGS, ".md")):
            reasons.append(f"{file.path} is neither a program, nor a test, nor a page")
        elif found := next(filter(None, map(find_risky_call, file.texts)), None):
            reasons.append(f"{file.path} can delete, send, stop a program or set rights: it holds {found}")
    return reasons


def find_short_way_disqualifications(pr: dict, files: Collection[ChangedFile], reviews: Collection[dict], reviewer_texts: Collection[str]) -> list[str]:
    """Why this pull request must go the long way. pr and reviews are as GitHub's REST API gives them."""
    reasons = []
    if not asks_for_short_way(pr):
        reasons.append(f"it doesn't have the label {SHORT_WAY_LABEL}")
    if find_request(pr) is None:
        reasons.append('its description has no line: Short way: "QUOTE", with the words in which exactly this change was asked for')
    # Otherwise the label could get a pull request past a request for changes.
    reviewers = {review["user"]["login"] for review in reviews if review.get("user")} & set(SECOND_REVIEWERS)
    if reviewers:
        reasons.append(f"it already has a review by {' and '.join(sorted(reviewers))}")
    return reasons + find_change_disqualifications(files, reviewer_texts)


def find_unread_changes(trial: Collection[TrialPullRequest]) -> list[TrialPullRequest]:
    """The changes that went the short way and that codex or agy hasn't read in a batch yet."""
    read: set[int] = set()
    by_number = {pr.number: pr for pr in trial}
    for batch in trial:
        if BATCH_LABEL not in batch.labels or not any(login in SECOND_REVIEWERS and state != "PENDING" for login, state in batch.head_reviews):
            continue
        batch_paths = {file.path for file in batch.files}
        named = {int(number) for line in BATCH_LINE.findall(batch.description) for number in re.findall(r"\d+", line)}
        read |= {number for number in named & by_number.keys() if {file.path for file in by_number[number].files} <= batch_paths}
    return [pr for pr in trial if pr.went_short_way and pr.number not in read]


def find_short_way_closed_reasons(trial: Collection[TrialPullRequest], now: datetime) -> list[str]:
    """Why no pull request may go the short way now."""
    merged = [pr for pr in trial if pr.went_short_way]
    faults = sum(len(pr.labels & set(FAULT_LABELS)) for pr in merged)
    if faults > MAX_FAULTS:
        return [f"the trial of the short way has ended: its changes brought in {faults} faults"]
    if len(merged) >= MAX_MERGED:
        return [f"the trial of the short way has ended: {len(merged)} changes went it"]
    unread = find_unread_changes(trial)
    lines = sum(count_code_lines(pr.files) for pr in unread)
    is_old = any(pr.merged_at and now - pr.merged_at > BATCH_AGE for pr in unread)
    if len(unread) >= BATCH_CHANGES or lines >= BATCH_CODE_LINES or is_old:
        numbers = ", ".join(str(pr.number) for pr in unread)
        return [f"the short way is closed until codex or agy has read the changes that went it last ({numbers}). external_benchmarks_manager has them read"]
    return []


def read_reviewer_texts(ask: AskGitHub, repo: str) -> tuple[str, ...]:
    """The files that the project's settings on the default branch give to the reviewers as rules or words."""
    return parse_review_settings(ask(["api", *RAW_FILE, f"repos/{repo}/contents/{PROJECT_SETTINGS_FILE_NAME}"])).reviewer_texts


def read_changed_files(ask: AskGitHub, repo: str, pr: dict, reviewer_texts: Collection[str]) -> list[ChangedFile]:
    """The files that the pull request changes, a renamed one under both names. Programs come with their texts, unless the rest already decides."""
    pages = json.loads(ask(["api", "--paginate", "--slurp", f"repos/{repo}/pulls/{pr['number']}/files?per_page=100"]))
    entries = [entry for page in pages for entry in page]
    files = [ChangedFile(entry["filename"], entry["additions"] + entry["deletions"]) for entry in entries]
    files += [ChangedFile(entry["previous_filename"], 0) for entry in entries if entry.get("previous_filename")]
    if find_change_disqualifications(files, reviewer_texts):
        return files

    def read_text(path: str, commit: str) -> str:
        return ask(["api", *RAW_FILE, f"repos/{repo}/contents/{path}?ref={commit}"])

    texts = {}
    for entry in entries:
        path, before = entry["filename"], entry.get("previous_filename") or entry["filename"]
        if is_code(path) or is_code(before):
            texts[path] = tuple(
                read_text(name, commit)
                for name, commit, missing in ((before, pr["base"]["sha"], "added"), (path, pr["head"]["sha"], "removed"))
                if entry["status"] != missing
            )
    return [ChangedFile(file.path, file.changed_lines, texts.get(file.path, ())) for file in files]


def read_trial(ask: AskGitHub, repo: str, merged_now: Collection[int] = (), now: datetime | None = None) -> list[TrialPullRequest]:
    """All pull requests with a label of the trial. merged_now: those that the caller has just merged, which GitHub may not show as merged yet."""
    owner, _, name = repo.partition("/")
    labels = [part for label in (SHORT_WAY_LABEL, BATCH_LABEL) for part in ("-f", f"labels[]={label}")]
    answer = json.loads(ask(["api", "graphql", "-f", f"query={TRIAL_QUERY}", "-f", f"owner={owner}", "-f", f"name={name}", *labels]))
    found = answer["data"]["repository"]["pullRequests"]
    if found["pageInfo"]["hasNextPage"]:
        raise ShortWayUnreadableError("more than 100 pull requests have a label of the trial, and only 100 were read")
    trial = []
    for node in found["nodes"]:
        if node["files"]["pageInfo"]["hasNextPage"]:
            raise ShortWayUnreadableError(f"PR {node['number']} changes more than 100 files, and only 100 were read")
        merged_at = datetime.fromisoformat(node["mergedAt"]) if node["mergedAt"] else now if node["number"] in merged_now else None
        trial.append(
            TrialPullRequest(
                number=node["number"],
                labels=frozenset(label["name"] for label in node["labels"]["nodes"]),
                description=(node["body"] or "").replace("\r", ""),
                merged_at=merged_at,
                files=tuple(ChangedFile(file["path"], file["additions"] + file["deletions"]) for file in node["files"]["nodes"]),
                head_reviews=tuple(
                    (review["author"]["login"], review["state"])
                    for review in node["reviews"]["nodes"]
                    if review["author"] and review["commit"] and review["commit"]["oid"] == node["headRefOid"]
                ),
            )
        )
    return trial


def find_short_way_refusals(ask: AskGitHub, repo: str, pr: dict, reviews: Collection[dict], now: datetime, merged_now: Collection[int] = ()) -> list[str]:
    """Why this pull request can't go the short way now; an empty list means that it can. Reads from GitHub what it needs."""
    if repo != SHORT_WAY_REPO:
        return [f"the trial of the short way is only for {SHORT_WAY_REPO}"]
    reviewer_texts = read_reviewer_texts(ask, repo)
    reasons = find_short_way_disqualifications(pr, read_changed_files(ask, repo, pr, reviewer_texts), reviews, reviewer_texts)
    return reasons or find_short_way_closed_reasons(read_trial(ask, repo, merged_now, now), now)


if __name__ == "__main__":
    print("short_way__common: a library module; run the package instead: uv run python -m nn.design_to_main.merge.short_way_check --help", file=sys.stderr)
    sys.exit(2)
