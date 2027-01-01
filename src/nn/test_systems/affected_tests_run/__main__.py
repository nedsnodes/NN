import os
import pwd
import signal
import sys
from contextlib import nullcontext
from functools import partial
from pathlib import Path

from nn.test_systems.affected_tests_run.affected_tests_run import main
from nn.test_systems.affected_tests_run.test_run_turn import MERGE_TEST_USER, wait_for_turn

GIVE_WAY = 10  # the nice value at which a run leaves most of a full machine to programs at the usual 0


def stop(*_: object) -> None:
    """End in the ordinary way, so that the temporary folder is deleted and the programs of a project's test command are ended."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # uv passes on its own SIGTERM, so a second one can come during the cleanup
    sys.exit(2)


signal.signal(signal.SIGTERM, stop)
# A merge holds up everybody and has a time limit, so its tests go before those that agents start.
is_merge = pwd.getpwuid(os.getuid()).pw_name == MERGE_TEST_USER
if not is_merge:
    os.setpriority(os.PRIO_PROCESS, 0, max(GIVE_WAY, os.getpriority(os.PRIO_PROCESS, 0)))
# A test that starts this command is itself part of a run, which has its place already.
needs_no_turn = is_merge or "PYTEST_CURRENT_TEST" in os.environ
sys.exit(main(sys.argv[1:], turn=nullcontext if needs_no_turn else partial(wait_for_turn, Path.home() / ".cache/nn-tests")))
