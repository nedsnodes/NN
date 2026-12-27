"""CLI entry point for ``python -m nn.PIA.prose_info.docs_export``."""

from __future__ import annotations

import sys

from nn.PIA.prose_info.docs_export.docs_export import run_docs_export_cli

if __name__ == "__main__":
    sys.exit(run_docs_export_cli())
