import signal
import sys

from nn.test_systems.all_tests_timer_run.all_tests_timer_run import main

signal.signal(signal.SIGTERM, lambda *_: sys.exit(2))  # so that a run which systemd stops still deletes its temporary folder and saves its time
sys.exit(main(sys.argv[1:]))
