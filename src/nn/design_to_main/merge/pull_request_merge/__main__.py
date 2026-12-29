import signal
import sys

from nn.design_to_main.merge.pull_request_merge.pull_request_merge import (
    run_pull_request_merge_cli,
    stop_merge_on_sigterm,
)

signal.signal(signal.SIGTERM, stop_merge_on_sigterm)
sys.exit(run_pull_request_merge_cli())
