#!/usr/bin/env python3
"""Run the Mac's ssh forced command from its old path. Don't delete this while the Mac's ~/.ssh/authorized_keys may name it.

sshd runs this file by its path with the Mac's /usr/bin/python3 (3.9) and -I, so it can't import nn.
"""

import runpy
from pathlib import Path

if __name__ == "__main__":
    new_path = Path(__file__).resolve().parents[1] / "identity_and_security" / "mac_requests" / Path(__file__).name
    runpy.run_path(str(new_path), run_name="__main__")
