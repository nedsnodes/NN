"""Validate that the merge gate's GitHub Apps (nn-review1, nn-merge) can still mint the tokens their tools need.

Usage (only through the launcher, which runs it as nn-merge-gate, the one user that can read the two keys):
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate validate-app-keys [ROLE]

Read-only: it mints a token per App, narrowed to NN and the permissions the canary expects
(CANARY_GITHUB_APP_PERMISSIONS), and never shows it. The canary's App check calls this through the launcher once
merge_gate_install has run.

Stdout is one JSON object. Exit 0 when every App minted (output_state valid), 1 when one couldn't (invalid: its
key, installation or permissions need the user), 2 when GitHub couldn't be reached (no_answer) or on error.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable

from nn.canaries.canary__shared import CANARY_GITHUB_APP_PERMISSIONS, CanaryFailed, CanaryNoAnswer, validate_github_app_mint
from nn.github_tokens.github_token_mint.github_token_mint import mint_github_token

MERGE_GATE_APP_KEYS_VALIDATE_EXIT_CODES = {"valid": 0, "invalid": 1, "no_answer": 2, "error": 2}


def run_merge_gate_app_keys_validate_cli(argv: list[str] | None = None, mint: Callable[..., object] = mint_github_token) -> int:
    parser = argparse.ArgumentParser(prog="merge_gate_app_keys_validate", allow_abbrev=False)
    parser.add_argument("role", nargs="?", choices=sorted(CANARY_GITHUB_APP_PERMISSIONS), help="one App (default: both)")
    args = parser.parse_args(argv)
    roles = [args.role] if args.role else sorted(CANARY_GITHUB_APP_PERMISSIONS)
    result: dict[str, object] = {"output_state": "valid", "roles": roles, "reasons": []}
    reasons: list[str] = []
    for role in roles:
        try:
            validate_github_app_mint(role, mint)
        except CanaryFailed as exc:
            result["output_state"] = "invalid"
            reasons.append(str(exc))
        except CanaryNoAnswer as exc:
            if result["output_state"] == "valid":
                result["output_state"] = "no_answer"
            reasons.append(str(exc))
        except Exception as exc:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
            result["output_state"] = "error"
            reasons.append(f"unexpected {type(exc).__name__} while minting {role}'s token: {exc}")
            break
    result["reasons"] = reasons
    if reasons:
        print(f"merge_gate_app_keys_validate: {result['output_state']}: {reasons[0]}", file=sys.stderr)
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return MERGE_GATE_APP_KEYS_VALIDATE_EXIT_CODES[str(result["output_state"])]


if __name__ == "__main__":
    sys.exit(run_merge_gate_app_keys_validate_cli())
