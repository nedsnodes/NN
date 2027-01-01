"""Find the commits that came to a branch without the merge gate.

On GitHub's free plan, a private repo can't have a rule that lets only the merge gate change its main branch. So after each merge, the merge tool
keeps its own new commit in a file, and at the next merge it asks GitHub what came after that commit.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

from nn.common.json_file__common import read_JSON_file, write_state_file

COMMITS_NAMED = 20


def find_commits_past_merge_gate(newest_commits_file: Path, repo: str, base: str, merged_sha: str | None, read_github: Callable[[str], dict]) -> str | None:
    """Call this right after each merge into base, under the merge lock. Returns a warning that names each commit which came to base
    between the last merge and this one, or None. merged_sha is the merge's own commit, or None if it isn't known: then the next merge can't tell."""
    newest_commits = read_JSON_file(newest_commits_file, dict, "delete it, and the next merge makes it anew") if newest_commits_file.exists() else {}
    last_sha = newest_commits.get(base)
    write_state_file(newest_commits_file, newest_commits | {base: merged_sha})
    if not last_sha or not merged_sha:
        return None
    comparison = f"repos/{repo}/compare/{last_sha}...{merged_sha}"
    try:
        compared = read_github(comparison)
        others = [commit for commit in compared["commits"] if commit["sha"] != merged_sha]
        named = "; ".join(f"{commit['sha'][:7]} {commit['commit']['message'].splitlines()[0]}" for commit in others[:COMMITS_NAMED])
        count = compared["total_commits"] - (len(compared["commits"]) - len(others))  # GitHub lists at most 250, but counts all
        is_rewritten = compared["status"] != "ahead"
    except Exception as exc:  # noqa: BLE001 - the PR has merged, and no failure here may change that result
        return (
            f"couldn't check whether commits came to {base} without the merge gate ({exc}), and no later merge checks this. This merge itself is fine. "
            f'See for yourself: gh api {comparison} --jq \'.status, (.commits[] | .sha[:7] + " " + (.commit.message | split("\\n")[0]))\'. '
            f"If status isn't ahead, or commits other than {merged_sha[:7]} are listed, tell the project's manager"
        )
    found = []
    if is_rewritten:
        found.append(f"{base} was rewritten: {last_sha[:7]}, the last commit that the merge gate made there, is no longer on it")
    if count:
        more = f"; and {count - COMMITS_NAMED} more" if count > COMMITS_NAMED else ""
        found.append(
            f"{count} commit(s) came to {base} without the merge gate since its last merge there, so nobody may have reviewed or tested them: {named}{more}"
        )
    return (
        f"{'. Also, '.join(found)}. This merge itself is fine. Tell the project's manager, who finds out whose they are and has them reviewed"
        if found
        else None
    )


if __name__ == "__main__":
    sys.stderr.write("commits_past_merge_gate: Run the merge tool instead: uv run python -m nn.design_to_main.merge.pull_request_merge\n")
    sys.exit(2)
