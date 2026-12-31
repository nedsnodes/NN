import signal
import sys

from nn.pinfo.user_decision_ask.user_decision_ask import main


def stop(*_: object) -> None:
    """End in the usual way, so that a run which timeout stops still deletes the folder with the talks."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # uv passes on its own SIGTERM, so a second one can come during the cleanup
    sys.exit(2)


signal.signal(signal.SIGTERM, stop)
sys.exit(main())
