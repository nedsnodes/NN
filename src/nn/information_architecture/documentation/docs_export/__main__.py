"""Run docs_export from its old path, until ci.yml and the Mac's GEMINI.md name the new one."""

import sys

from nn.PIA.prose_info.docs_export.docs_export import run_docs_export_cli

if __name__ == "__main__":
    sys.exit(run_docs_export_cli())
