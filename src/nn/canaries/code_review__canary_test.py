"""Canary: nn-review1's reviewer, on the merge gate's own login, model and effort, still finds a known bug in a past PR and thinks as much as it should.

One replay of the two-pass review, about 90 seconds and $1.20, or two when the first is shallow.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from nn.canaries.canary__shared import validate_code_review_depth
from nn.mini_agents.mini_agent_start.mini_agent_start import read_mini_agent_setup
from nn.pull_requests.pull_request_mini_agent_review.pull_request_mini_agent_review import PULL_REQUEST_MINI_AGENT_REVIEW_SETUP_PATH

NN_FOLDER = Path(__file__).resolve().parents[3]


def test_code_review_is_not_shallow() -> None:
    # review-replay runs at claude's default effort unless told otherwise, so pass the live reviewer's.
    validate_code_review_depth(read_mini_agent_setup(NN_FOLDER / PULL_REQUEST_MINI_AGENT_REVIEW_SETUP_PATH).effort, subprocess.run)
