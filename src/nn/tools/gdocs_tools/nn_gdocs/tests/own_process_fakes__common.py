"""The fake Google for the *__cli.py files here, which run nn-gdocs in a process of its own."""

from __future__ import annotations

import sys
from typing import Any

import httpx
from conftest import FakeGoogle

from nn_gdocs.google_docs_client import GoogleDocsClient


def use_fake_google(google: FakeGoogle) -> None:
    """Let the commands that this process runs reach only ``google``."""

    def client_with_fake_google(*args: Any, **kwargs: Any) -> GoogleDocsClient:
        return GoogleDocsClient(*args, **kwargs, http_client=httpx.Client(transport=httpx.MockTransport(google.answer)))

    for name, module in list(sys.modules.items()):
        if name.startswith("nn_gdocs.") and name != "nn_gdocs.google_docs_client" and hasattr(module, "GoogleDocsClient"):
            module.GoogleDocsClient = client_with_fake_google
