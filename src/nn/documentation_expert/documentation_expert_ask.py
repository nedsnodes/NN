"""Run documentation_expert_ask from its old path, until AGENTS.md names the new one."""

import sys

from nn.information_architecture.documentation.documentation_expert.documentation_expert_ask import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
