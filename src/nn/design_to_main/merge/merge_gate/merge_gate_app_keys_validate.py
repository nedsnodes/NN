"""Validate that the merge gate's GitHub Apps (nn-review1, nn-merge) can still mint the tokens their tools need.

Usage (only through the launcher, which runs it as nn-merge-gate, the one user that can read the two keys):
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate validate-app-keys [ROLE]

Read-only: it mints a token per App, narrowed to NN and the permissions the outside_dependency_test expects
(MERGE_GATE_APP_PERMISSIONS), and never shows it. The outside_dependency_test's App check calls this through the launcher once
merge_gate_install has run.

Stdout is one JSON object. Exit 0 when every App minted (output_state valid), 1 when one couldn't (invalid: its
key, installation or permissions need the user), 2 when GitHub couldn't be reached (no_answer) or on error.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable

from nn.design_to_main.code_review.pull_request_mini_agent_review.pull_request_mini_agent_review import PULL_REQUEST_MINI_AGENT_REVIEW_TOKEN_PERMISSIONS
from nn.design_to_main.merge.pull_request_merge.pull_request_merge import PULL_REQUEST_MERGE_TOKEN_PERMISSIONS
from nn.identity_and_security.github_token_mint.github_token_mint import GitHubTokenMintError, GitHubUnavailableError, mint_github_token

# The merge gate's GitHub Apps and what each needs on NN: what its tool's token asks for, and for nn-review1 also
# Contents: write, without which GitHub's review rule ignores its approval (whatever its narrowed token holds).
# This runs as the key-holding user, so it imports only gate files (the outside_dependency_test reuses this table).
MERGE_GATE_APP_PERMISSIONS = {
    "nn-merge": PULL_REQUEST_MERGE_TOKEN_PERMISSIONS,
    "nn-review1": {**PULL_REQUEST_MINI_AGENT_REVIEW_TOKEN_PERMISSIONS, "contents": "write"},
}

MERGE_GATE_APP_KEYS_VALIDATE_EXIT_CODES = {"valid": 0, "invalid": 1, "no_answer": 2, "error": 2}


def run_merge_gate_app_keys_validate_cli(argv: list[str] | None = None, mint: Callable[..., object] = mint_github_token) -> int:
    parser = argparse.ArgumentParser(
        prog="merge_gate_app_keys_validate",
        allow_abbrev=False,
        description="Exit 0 if every merge gate App can mint its token, 1 if one can't (invalid), 2 if GitHub couldn't be reached or on error.",
    )
    parser.add_argument("role", nargs="?", choices=sorted(MERGE_GATE_APP_PERMISSIONS), help="one App (default: both)")
    args = parser.parse_args(argv)
    roles = [args.role] if args.role else sorted(MERGE_GATE_APP_PERMISSIONS)
    result: dict[str, object] = {"output_state": "valid", "roles": roles, "reasons": []}
    reasons: list[str] = []
    for role in roles:
        try:
            mint(role, ["NN"], MERGE_GATE_APP_PERMISSIONS[role])
        except GitHubUnavailableError as exc:
            if result["output_state"] == "valid":
                result["output_state"] = "no_answer"
            reasons.append(f"couldn't check whether the GitHub App {role} can mint: {exc}")
        except GitHubTokenMintError as exc:
            result["output_state"] = "invalid"
            reasons.append(f"the GitHub App {role} can't mint a token with {MERGE_GATE_APP_PERMISSIONS[role]} on NN: {exc}")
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
