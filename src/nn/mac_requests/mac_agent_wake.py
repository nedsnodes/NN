"""Run mac_agent_wake from its old path, until no running named_agent_resume_daemon names nn.mac_requests."""

import sys

from nn.identity_and_security.mac_requests.mac_agent_wake import main

if __name__ == "__main__":
    sys.exit(main())
