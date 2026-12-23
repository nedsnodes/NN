"""Run pull_request_workflow_push from its old path, while the exported git-and-github-rules names it."""

import sys

from nn.design_to_main.git_and_github.pull_request_workflow_push.pull_request_workflow_push import run_pull_request_workflow_push_cli

if __name__ == "__main__":
    sys.exit(run_pull_request_workflow_push_cli())
