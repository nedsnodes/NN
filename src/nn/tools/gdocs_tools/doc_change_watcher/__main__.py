import sys

from nn.tools.gdocs_tools.doc_change_watcher.doc_change_watcher__cli import run_doc_change_watcher_cli, stop_on_sigterm

stop_on_sigterm()
sys.exit(run_doc_change_watcher_cli())
