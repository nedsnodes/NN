import signal
import sys

from nn.pinfo.pull_request_pages_find.pull_request_pages_find import main


def stop(*_: object) -> None:
    """End in the usual way, so that a run which systemd stops still deletes its temporary folders and its refs."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # uv passes on its own SIGTERM, so a second one can come during the cleanup
    sys.exit(2)


signal.signal(signal.SIGTERM, stop)
sys.exit(main())
