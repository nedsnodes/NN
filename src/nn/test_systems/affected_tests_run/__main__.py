import os
import pwd
import signal
import sys
from contextlib import nullcontext
from pathlib import Path

from nn.test_systems.affected_tests_run.affected_tests_run import main
from nn.test_systems.affected_tests_run.test_run_turn import MERGE_TEST_USER, wait_for_turn

GIVE_WAY = 10  # the nice value at which a run leaves most of a full machine to programs at the usual 0

signal.signal(signal.SIGTERM, lambda *_: sys.exit(2))  # so that a run which timeout stops still deletes its temporary folder
# A merge holds up everybody and has a time limit, so its tests go before those that agents start.
is_merge = pwd.getpwuid(os.getuid()).pw_name == MERGE_TEST_USER
if not is_merge:
    os.setpriority(os.PRIO_PROCESS, 0, max(GIVE_WAY, os.getpriority(os.PRIO_PROCESS, 0)))
# A test that starts this command is itself part of a run, which has its place already.
needs_no_turn = is_merge or "PYTEST_CURRENT_TEST" in os.environ or {"--dry-run", "-h", "--help"} & set(sys.argv[1:])
with nullcontext() if needs_no_turn else wait_for_turn(Path.home() / ".cache/nn-tests"):
    exit_code = main(sys.argv[1:])
sys.exit(exit_code)
