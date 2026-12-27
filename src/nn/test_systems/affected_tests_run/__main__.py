import signal
import sys

from nn.test_systems.affected_tests_run.affected_tests_run import main

signal.signal(signal.SIGTERM, lambda *_: sys.exit(2))  # so that a run which timeout stops still deletes its temporary folder
sys.exit(main(sys.argv[1:]))
