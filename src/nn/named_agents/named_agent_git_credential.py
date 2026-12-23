"""Run named_agent_git_credential from its old path, until no running agent, unit or doc names the old one."""

import sys

from nn.agent_systems.named_agents.named_agent_git_credential import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
