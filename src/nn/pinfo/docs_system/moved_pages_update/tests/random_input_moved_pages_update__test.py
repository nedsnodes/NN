"""16.2 of docs_system__contract with random input: whatever is changed, stopped and started again, the file's history has no gap and no repeat."""

from __future__ import annotations

import contextlib
import io
import tempfile
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from nn.pinfo.docs_system.moved_pages_update import moved_pages_update as program
from nn.pinfo.docs_system.tests.moved_pages_fakes__common import OTHER, PAGE, Killed, MovedPages
from nn.test_systems.random_input_settings__common import random_input_settings

TEXTS = st.sampled_from(["", "One.\n", "Two.\n\nMore.", "\r\n é \\_\n", "# Rules\n\n- One\n- Two\n"])
STEPS = st.one_of(
    st.tuples(st.just("write"), st.sampled_from([PAGE, OTHER]), TEXTS, st.sampled_from(["a_writer", "Ann Lee", None])),
    st.tuples(st.just("write"), st.sampled_from([PAGE, OTHER]), TEXTS, st.sampled_from(["a_writer", "Ann Lee", None])),
    st.tuples(st.just("move"), st.sampled_from([PAGE, OTHER]), TEXTS),
    st.tuples(st.just("suggestion"), st.sampled_from([PAGE, OTHER]), st.sampled_from(["b_writer", "c_writer"])),
    st.tuples(st.just("keep"), st.sampled_from([PAGE, OTHER]), TEXTS),
    st.tuples(st.just("other entry"), st.sampled_from([PAGE, OTHER]), st.sampled_from(["applied", "refused"])),
    st.tuples(st.just("killed run"), st.integers(1, 30)),
    st.tuples(st.just("run in which Git fails"), st.integers(1, 30)),
    st.tuples(st.just("run without an answer")),
    st.tuples(st.just("run")),
)


def run(world: MovedPages) -> int | None:
    """None if the run was killed."""
    paths = {"--moved_pages_list": world.list, "--pages_folder": world.folder, "--closed_folder": world.closed, "--state": world.state}
    arguments = ["--once", *(part for name, path in paths.items() for part in (name, str(path)))]
    world.steps = 0
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return program.main(
                arguments,
                server=world.server,
                run_git=world.run_git,
                send_message=world.send,
                update_docs=world.update_docs,
                now=lambda: world.now,
                pause=world.pass_time,
                lock_wait_s=0,
            )
    except Killed:
        return None
    finally:
        world.let_run()
        world.server.down = False


@given(steps=st.lists(STEPS, min_size=3, max_size=12))
@random_input_settings(short_examples=20, long_examples=400)
def test_no_gap_and_no_repeat(steps: list[tuple[object, ...]]) -> None:
    with tempfile.TemporaryDirectory() as place:
        world = MovedPages(Path(place) / "world")
        world.add_moved(PAGE)
        world.add_moved(OTHER)
        for what, *more in steps:
            if what == "write":
                title, text, by = more
                world.server.write(str(title), str(text), by if by is None else str(by))
                continue
            if what == "move":
                world.server.write(str(more[0]), str(more[1]), how="move")
                continue
            if what == "suggestion":
                world.server.add_entry(str(more[0]), str(more[1]), suggestion="New words")
                continue
            if what == "keep":
                suggestions = [entry["entry"] for entry in world.server.page(str(more[0]))["entries"] if "suggestion" in entry]
                if suggestions:
                    world.server.write(str(more[0]), str(more[1]), "Ann Lee", kind="keep", of=suggestions[-1])
                continue
            if what == "other entry":
                edits = {"edits": [{"start": 0, "end": 0, "find": "", "put": "x"}]} if more[1] == "refused" else {"comment": "A question"}
                world.server.add_entry(str(more[0]), result=str(more[1]), **edits)
                continue
            if what == "killed run":
                world.kill_after(int(str(more[0])))
            elif what == "run in which Git fails":
                world.failing_git_call = int(str(more[0]))
            elif what == "run without an answer":
                world.server.down = True
            run(world)
            for title in (PAGE, OTHER):
                shown = world.path(title).read_bytes().decode().split("\n", 2)[2]
                assert shown in world.server.page(title)["texts"].values(), "the file has a part of a version"
        for title in (PAGE, OTHER):
            world.server.write(title, "The end.\n")
        assert run(world) == 0
        for title in (PAGE, OTHER):
            assert world.history(title) == world.versions(title)
            assert world.path(title).read_bytes().decode() == world.head(title)
