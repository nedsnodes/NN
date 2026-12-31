import os
import pwd
import signal
import sys

from nn.test_systems.affected_tests_run.affected_tests_run import main

GIVE_WAY = 10  # the nice value at which a run leaves most of a full machine to programs at the usual 0
MERGE_TEST_USER = "nn-merge-test"

# A merge holds up everybody and has a time limit, so its tests go before those that agents start.
if pwd.getpwuid(os.getuid()).pw_name != MERGE_TEST_USER:
    os.setpriority(os.PRIO_PROCESS, 0, max(GIVE_WAY, os.getpriority(os.PRIO_PROCESS, 0)))
signal.signal(signal.SIGTERM, lambda *_: sys.exit(2))  # so that a run which timeout stops still deletes its temporary folder
sys.exit(main(sys.argv[1:]))
