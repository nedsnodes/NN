import sys

from nn.operations.maintenance.import_failure__common import exit_import_failed

try:
    from nn.operations.maintenance.scratchpad_entries_archive.scratchpad_entries_archive import run_scratchpad_entries_archive_cli
except Exception as error:  # noqa: BLE001 - a broken import must exit 2, not Python's 1
    exit_import_failed("scratchpad_entries_archive", error)

sys.exit(run_scratchpad_entries_archive_cli())
