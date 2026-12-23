"""Run check_named_agents_remote_control from its old path, until no running agent, unit or doc names the old one."""

import sys

from nn.agent_systems.named_agents.check_named_agents_remote_control import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
