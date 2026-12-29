"""Whether a pull request that seems to change how NN uses Git or GitHub must still say what it does to the Git & GitHub docs.

task_to_pull_request reminds its author of that, and pull_request_needed_reviews starts no first review before it is done.
"""

from __future__ import annotations

import re
from fnmatch import fnmatchcase

GIT_DOCS = (  # those that the reviewers accept
    "git_and_github_rules",
    "merge__HLD",
    "code_review__HLD",
    "github_accounts_and_tokens__HLD",
    "github_accounts_and_tokens__runbook",
    "identity_and_security_manager__runbook",
)
NO_GIT_DOC_LINE = "No Git & GitHub doc changes: WHY"  # what to write if the pull request makes none of them wrong
NO_GIT_DOC_LINE_WITH_REASON = re.compile(r"(?i:no git (?:&|and) github doc changes)[^\w\n]*:[^\w\n]*(?!WHY\b)\w")
GIT_SKILLS = (".agents/skills/merge/*", ".agents/skills/git-and-github/*")  # a pull request that updates one of them needs to name no doc
GIT_PATHS = (
    ".github/*",
    ".gitignore",
    "src/nn/design_to_main/*",
    "src/nn/identity_and_security/github_*",
    "src/nn/identity_and_security/docs/github_*",
)
NOT_GIT_COMMAND_PATHS = ("*.md", "*.json", "experiments/*")
TEST_PATHS = "*/tests/*"
# A changed line that runs git or gh, as a list of arguments or as text. Both git diff -G and re read it.
GIT_COMMAND = (
    r"""["'](git|gh)["'], ?["']|"""
    r"(git( +(-[Cc] +[^ ]+|--?[a-z-]+(=[^ ]+)?))* +(push|merge|rebase|worktree|switch|checkout|branch|commit|fetch|pull|clone|reset|stash|clean|config)"
    r"|gh (pr|api|run|workflow|auth|repo))([^a-z-]|$)"
)


def says_what_happens_to_git_docs(description: str) -> bool:
    """Whether the description names a Git & GitHub doc, or says why none of them changes."""
    return any(doc in description for doc in GIT_DOCS) or NO_GIT_DOC_LINE_WITH_REASON.search(description) is not None


def find_git_files(changed: list[str], with_git_command: list[str]) -> list[str]:
    """The changed files because of which a pull request seems to change how NN uses Git or GitHub. None if it updates one of the
    two skills. with_git_command are those with an added or removed line that GIT_COMMAND matches."""

    def is_in(name: str, patterns: tuple[str, ...]) -> bool:
        return any(fnmatchcase(name, pattern) for pattern in patterns)

    if any(is_in(name, GIT_SKILLS) for name in changed):
        return []
    by_path = [name for name in changed if is_in(name, GIT_PATHS)]
    by_command = [name for name in with_git_command if not is_in(name, NOT_GIT_COMMAND_PATHS)]
    return [name for name in dict.fromkeys(by_path + by_command) if not fnmatchcase(name, TEST_PATHS)]


def build_git_doc_step() -> str:
    """What the author does so that the description says it."""
    return (
        "If the pull request changes how NN uses Git or GitHub (branches, worktrees, commits, merging, reviews, CI, or GitHub accounts and tokens), update the Google Doc that it makes "
        f"out of date ({', '.join(GIT_DOCS[:-1])} or {GIT_DOCS[-1]}), and name that doc in the description.\n"
        f"If it makes none of these docs wrong, put this line in the description, with your reason in place of WHY: {NO_GIT_DOC_LINE}"
    )
