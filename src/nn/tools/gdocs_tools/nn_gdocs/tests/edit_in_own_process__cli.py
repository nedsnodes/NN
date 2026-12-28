"""Run one nn-gdocs command against a fake Google in a process of its own: python THIS_FILE, with {"tokens": what the doc is made of, "command": [...]} on stdin.

The last line that it prints is what the doc is then made of. So a test can run a command as if on another machine, with another HOME.
"""

from __future__ import annotations

import json
import sys

from conftest import FakeGoogle
from own_process_fakes__common import use_fake_google

from nn_gdocs import nn_gdocs__cli

if __name__ == "__main__":
    given = json.load(sys.stdin)
    google = FakeGoogle()
    use_fake_google(google)
    doc = google.add()
    doc.tabs[0].tokens = given["tokens"]
    exit_code = nn_gdocs__cli.run_nn_gdocs_cli(given["command"])
    print("\n" + json.dumps(doc.tokens))
    sys.exit(exit_code)
