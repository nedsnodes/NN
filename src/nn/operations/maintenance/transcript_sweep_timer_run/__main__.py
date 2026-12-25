import sys

from nn.operations.maintenance.import_failure__common import exit_import_failed

try:
    from nn.operations.maintenance.transcript_sweep_timer_run.transcript_sweep_timer_run import run_transcript_sweep_timer_cli
except Exception as error:  # noqa: BLE001 - a broken import must exit 2, not Python's 1
    exit_import_failed("transcript_sweep_timer_run", error)

sys.exit(run_transcript_sweep_timer_cli())
