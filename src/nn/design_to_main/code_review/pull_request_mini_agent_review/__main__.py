import signal
import sys

from nn.design_to_main.code_review.pull_request_mini_agent_review.pull_request_mini_agent_review import (
    raise_on_sigterm,
    run_pull_request_mini_agent_review_cli,
)

signal.signal(signal.SIGTERM, raise_on_sigterm)
sys.exit(run_pull_request_mini_agent_review_cli())
