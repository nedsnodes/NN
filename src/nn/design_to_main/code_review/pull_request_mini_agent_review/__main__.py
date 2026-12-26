import signal
import sys

from nn.design_to_main.code_review.pull_request_mini_agent_review.pull_request_mini_agent_review import (
    run_pull_request_mini_agent_review_cli,
)

# Python's default on SIGTERM skips cleanup, which leaves the nn-pr-review-* folder in /tmp. 143 is the usual exit code for it.
signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
sys.exit(run_pull_request_mini_agent_review_cli())
