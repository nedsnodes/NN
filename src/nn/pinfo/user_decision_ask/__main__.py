import signal
import sys

from nn.pinfo.user_decision_ask.user_decision_ask import main

signal.signal(signal.SIGTERM, lambda *_: sys.exit(2))  # so that a run which timeout stops still deletes its temporary folder
sys.exit(main())
