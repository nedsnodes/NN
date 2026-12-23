"""Run send_named_agent_message from its old path, until no running agent, unit or doc names the old one."""

import sys

from nn.agent_systems.named_agents.send_named_agent_message import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
