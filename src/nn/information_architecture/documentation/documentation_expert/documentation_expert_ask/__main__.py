"""Run documentation_expert_ask from its old path, until no doc or running agent names it."""

import sys

from nn.PIA.prose_info.documentation_expert.documentation_expert_ask import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
