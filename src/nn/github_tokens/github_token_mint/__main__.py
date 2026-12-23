"""Run github_token_mint from its old path, until no named agent's gh shim names nn.github_tokens any more."""

import sys

from nn.identity_and_security.github_token_mint.github_token_mint import run_github_token_mint_cli

if __name__ == "__main__":
    sys.exit(run_github_token_mint_cli())
