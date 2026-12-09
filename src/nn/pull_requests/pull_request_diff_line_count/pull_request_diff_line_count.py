"""Count the lines a unified diff adds and removes."""


def count_pull_request_diff_lines(diff: str) -> dict[str, int]:
    """Return {"added": N, "removed": M} for a git diff."""
    added = removed = 0
    for line in diff.splitlines():
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    return {"added": added, "removed": removed}
