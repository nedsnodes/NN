"""CLI entry point for ``python -m nn.gdocs.docs_export``."""

from __future__ import annotations

from nn.gdocs.docs_export.docs_export import run_docs_export_cli

if __name__ == "__main__":
    raise SystemExit(run_docs_export_cli())
