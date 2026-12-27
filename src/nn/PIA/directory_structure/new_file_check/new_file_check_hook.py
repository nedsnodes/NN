"""The old path of changed_files_check_hook. It stays until no worktree's .claude/settings.json names it, because without it the check would be off there."""

import sys

from nn.tools.changed_files_check.changed_files_check_hook import main

if __name__ == "__main__":
    sys.exit(main())
