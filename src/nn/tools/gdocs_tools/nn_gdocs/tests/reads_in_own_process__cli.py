"""Run nn-gdocs read against a fake Google in a process of its own: python THIS_FILE READS, with READS a JSON list of [session ID, doc ID, title].

It prints a line when it is ready, and starts to read when it gets one, so that a test can let several processes read at the same moment.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

import httpx
from conftest import FakeGoogle

from nn_gdocs import nn_gdocs__cli
from nn_gdocs.google_docs_client import GoogleDocsClient


def use_fake_google(google: FakeGoogle) -> None:
    """Let the commands that this process runs reach only ``google``."""

    def client_with_fake_google(*args: Any, **kwargs: Any) -> GoogleDocsClient:
        return GoogleDocsClient(*args, **kwargs, http_client=httpx.Client(transport=httpx.MockTransport(google.answer)))

    for name, module in list(sys.modules.items()):
        if name.startswith("nn_gdocs.") and name != "nn_gdocs.google_docs_client" and hasattr(module, "GoogleDocsClient"):
            module.GoogleDocsClient = client_with_fake_google


def run_reads(reads: list[list[str]]) -> None:
    google = FakeGoogle()
    use_fake_google(google)
    for _, doc_id, title in reads:
        google.add(google.text("Some words.\n"), doc_id=doc_id, title=title)
    print("ready", flush=True)
    sys.stdin.readline()
    for session, doc_id, _ in reads:
        os.environ["CLAUDE_CODE_SESSION_ID"] = session
        if exit_code := nn_gdocs__cli.run_nn_gdocs_cli(["read", doc_id]):
            sys.exit(exit_code)


if __name__ == "__main__":
    run_reads(json.loads(sys.argv[1]))
