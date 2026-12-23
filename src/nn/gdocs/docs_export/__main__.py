"""Run docs_export from its old path, until nothing names nn.gdocs.docs_export any more."""

import sys

from nn.information_architecture.documentation.docs_export.docs_export import run_docs_export_cli

if __name__ == "__main__":
    sys.exit(run_docs_export_cli())
