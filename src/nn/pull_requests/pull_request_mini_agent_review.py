"""Run pull_request_mini_agent_review from its old path, while the installed merge gate launcher names it."""

import sys

from nn.design_to_main.code_review.pull_request_mini_agent_review.pull_request_mini_agent_review import run_pull_request_mini_agent_review_cli

if __name__ == "__main__":
    sys.exit(run_pull_request_mini_agent_review_cli())
