"""Run named_agent_resume_daemon from its old path, until no running agent, unit or doc names the old one."""

import sys

from nn.agent_systems.named_agents.named_agent_resume_daemon import run_named_agent_resume_daemon_cli

if __name__ == "__main__":
    sys.exit(run_named_agent_resume_daemon_cli())
