import signal
import sys

from nn.pinfo.pull_request_pages_find.pull_request_pages_find import main

signal.signal(signal.SIGTERM, lambda *_: sys.exit(2))  # so that a run which systemd stops still deletes its temporary folders
sys.exit(main())
