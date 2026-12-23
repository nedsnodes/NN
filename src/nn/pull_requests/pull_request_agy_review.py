"""Run pull_request_agy_review from its old path, while agy's instructions names it."""

import sys

from nn.design_to_main.code_review.pull_request_agy_review.pull_request_agy_review import run_pull_request_agy_review_cli

if __name__ == "__main__":
    sys.exit(run_pull_request_agy_review_cli())
