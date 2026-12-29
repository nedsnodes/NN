"""codex's review under its old module name, which the installed merge gate launcher still calls. Delete this folder once a launcher that calls pull_request_second_family_review is installed."""

import sys

from nn.design_to_main.code_review.pull_request_second_family_review.pull_request_second_family_review import run_pull_request_second_family_review_cli

sys.exit(run_pull_request_second_family_review_cli(["--reviewer", "codex", *sys.argv[1:]]))
