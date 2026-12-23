"""Run merge_gate_app_keys_validate from its old path, while the installed merge gate launcher names it."""

import sys

from nn.design_to_main.merge.merge_gate.merge_gate_app_keys_validate import run_merge_gate_app_keys_validate_cli

if __name__ == "__main__":
    sys.exit(run_merge_gate_app_keys_validate_cli())
