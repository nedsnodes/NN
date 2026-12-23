"""Run pull_request_merge from its old path, while the installed merge gate launcher names it."""

import sys

from nn.design_to_main.merge.pull_request_merge.pull_request_merge import run_pull_request_merge_cli

if __name__ == "__main__":
    sys.exit(run_pull_request_merge_cli())
