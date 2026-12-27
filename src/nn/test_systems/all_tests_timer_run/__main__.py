import signal
import sys

from nn.test_systems.all_tests_timer_run.all_tests_timer_run import main


def stop(*_: object) -> None:
    """End in the usual way, so that a run which systemd stops still deletes its temporary folder and saves its time."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # uv passes on its own SIGTERM, so a second one can come during the cleanup
    sys.exit(2)


signal.signal(signal.SIGTERM, stop)
sys.exit(main(sys.argv[1:]))
