import io
import json
import subprocess
from pathlib import Path

import pytest

from nn.agent_systems.named_agents.named_agent_create import NAMED_AGENT_NAME_PATTERN
from nn.PIA.prose_review.cold_read import cold_read_linked_docs_hook as hook
from nn.PIA.prose_review.cold_read.cold_read_change_list_write.cold_read_change_list_write import run_cold_read_change_list_write_cli

LINK = "Please read https://docs.google.com/document/d/DOC1/edit?tab=t.0."
STATE = Path(".local/state/nn-agents/cold_read_linked_docs_hook")


READ_AT = "2026-12-24T19:00:00+00:00"


def save_snapshot(home: Path, doc_id: str = "DOC1", read_at: str = READ_AT, session: str = "s1") -> None:
    folder = home / ".local/state/nn-agents/cold_reads"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{doc_id}.json").write_text(json.dumps({"doc_id": doc_id, "read_at": read_at, "session_id": session, "text": "x"}))


class Gdocs:
    """A fake nn-gdocs: each doc's check_cold_read result, or an exception to raise."""

    def __init__(self, **docs):
        self.docs, self.asked = docs, []

    def __call__(self, cmd, **kwargs):
        assert cmd[1:4] == ["--account", "claude", "check_cold_read"]
        self.asked.append(" ".join(cmd[4:]))
        result = self.docs[cmd[4]]
        if isinstance(result, Exception):
            raise result
        if isinstance(result, dict) and "--with_text" in cmd:
            result = {"text": "Text after the fixes.", **result}
        return subprocess.CompletedProcess(cmd, 0, stdout=result if isinstance(result, str) else json.dumps(result), stderr="")


CHANGED = {"output_state": "changed", "words_changed": 31, "read_at": READ_AT}


def saved_snapshot(home: Path) -> dict:
    return json.loads((home / ".local/state/nn-agents/cold_reads/DOC1.json").read_text())


def stop(home: Path, gdocs: Gdocs, message: str = LINK, *, active: bool = False, project: str = "NN-worktrees/trial_manager") -> str | None:
    """The block's reason for one reply, or None if it went through."""
    stdin = io.StringIO(json.dumps({"session_id": "s1", "stop_hook_active": active, "last_assistant_message": message}))
    stdout = io.StringIO()
    assert hook.main(stdin, stdout, {"CLAUDE_PROJECT_DIR": str(home / project)}, home, gdocs) == 0
    if not stdout.getvalue():
        return None
    answer = json.loads(stdout.getvalue())
    assert answer["decision"] == "block"
    return answer["reason"]


def errors(home: Path) -> str:
    log = home / STATE / "errors.log"
    return log.read_text() if log.exists() else ""


def test_name_pattern_matches_named_agent_create():
    assert hook.NAMED_AGENT_NAME_PATTERN.pattern == NAMED_AGENT_NAME_PATTERN.pattern


@pytest.mark.parametrize("project", ["NN", "NN-worktrees/some-branch", "elsewhere/trial_manager"])
def test_silent_outside_a_named_agents_worktree(tmp_path, project):
    gdocs = Gdocs(DOC1={"output_state": "never"})
    assert stop(tmp_path, gdocs, project=project) is None and gdocs.asked == []


def test_a_reply_without_doc_links_checks_nothing(tmp_path):
    gdocs = Gdocs()
    assert stop(tmp_path, gdocs, "Done. See https://docs.google.com/spreadsheets/d/S1/edit") is None
    assert stop(tmp_path, gdocs, None) is None
    assert gdocs.asked == [] and errors(tmp_path) == ""


def test_blocks_docs_that_are_due_and_names_only_them(tmp_path):
    gdocs = Gdocs(
        DOC1={"output_state": "never", "title": "naming__AA"},
        DOC2={"output_state": "changed", "title": "Two", "words_changed": 31, "read_at": READ_AT},
        DOC3={"output_state": "current", "title": "Three", "words_changed": 3, "read_at": READ_AT},
        DOC4={"output_state": "exempt", "title": "Four"},
    )
    links = " ".join(f"[x](https://docs.google.com/document/u/0/d/{d}/edit)" for d in ("DOC1", "DOC2", "DOC3", "DOC4", "DOC1"))
    reason = stop(tmp_path, gdocs, links)
    assert '"naming__AA" (DOC1: no cold read on record), "Two" (DOC2: more than 30 words changed since its last cold read)' in reason
    assert "Three" not in reason and "Four" not in reason
    assert "isn't ready" in reason and "/cold-read" in reason and "still editing" in reason and "only for reference" in reason
    assert sorted(gdocs.asked) == ["DOC1", "DOC2", "DOC3", "DOC4"]


def test_not_ready_goes_through_once_and_is_checked_again_next_time(tmp_path):
    gdocs = Gdocs(DOC1={"output_state": "never"})
    assert stop(tmp_path, gdocs)
    assert stop(tmp_path, gdocs, active=True) is None
    assert stop(tmp_path, gdocs)


@pytest.mark.parametrize("active", [True, False])  # True: the reply after a block; False: read and fixed without one
def test_the_snapshot_moves_on_to_the_text_after_the_readers_fixes_once(tmp_path, active):
    save_snapshot(tmp_path)
    gdocs = Gdocs(DOC1=CHANGED)
    assert stop(tmp_path, gdocs, "Fixed.", active=active) is None
    assert saved_snapshot(tmp_path) == {
        "doc_id": "DOC1",
        "read_at": READ_AT,
        "session_id": "s1",
        "text": "Text after the fixes.",
        "fixes_included": True,
    }
    assert stop(tmp_path, gdocs, "Something else.") is None
    assert gdocs.asked == ["DOC1 --with_text"]
    assert [f.name for f in (tmp_path / ".local/state/nn-agents/cold_reads").iterdir()] == ["DOC1.json"]


def test_a_linked_doc_is_compared_with_the_text_after_the_fixes(tmp_path):
    save_snapshot(tmp_path)

    def nn_gdocs(cmd, **kwargs):  # compares with the saved snapshot, as the real command does
        state = "current" if saved_snapshot(tmp_path)["text"] == "Text after the fixes." else "changed"
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"output_state": state, "text": "Text after the fixes."}), "")

    assert stop(tmp_path, nn_gdocs) is None


def test_changes_after_the_first_stop_are_never_taken_for_fixes(tmp_path):
    save_snapshot(tmp_path)
    unchanged = Gdocs(DOC1={"output_state": "current", "words_changed": 0, "read_at": READ_AT, "text": "x"})
    assert stop(tmp_path, unchanged, "The findings were all minor.") is None
    assert stop(tmp_path, Gdocs(DOC1=CHANGED)) and saved_snapshot(tmp_path)["text"] == "x"


def test_an_updated_snapshot_stays_private(tmp_path):
    save_snapshot(tmp_path)
    stop(tmp_path, Gdocs(DOC1=CHANGED), "Fixed.")
    assert (tmp_path / ".local/state/nn-agents/cold_reads/DOC1.json").stat().st_mode & 0o777 == 0o600


def test_another_sessions_changes_never_move_the_snapshot_on(tmp_path):
    save_snapshot(tmp_path, session="s2")
    assert stop(tmp_path, Gdocs(DOC1=CHANGED))
    assert saved_snapshot(tmp_path)["text"] == "x"


def test_a_failed_check_at_the_first_stop_still_ends_the_room_for_fixes(tmp_path):
    save_snapshot(tmp_path)
    assert stop(tmp_path, Gdocs(DOC1=OSError("Drive is down")), "Fixed.") is None
    assert "couldn't check DOC1" in errors(tmp_path)
    assert saved_snapshot(tmp_path)["text"] == "x" and saved_snapshot(tmp_path)["fixes_included"] is True
    assert stop(tmp_path, Gdocs(DOC1=CHANGED))


@pytest.mark.parametrize(
    "result",
    [
        {"output_state": "unknown", "reasons": ["w"]},
        {"output_state": "not_found"},
        "not json",
        '{"output_state": "error"}',
        "{}",
        "",
        OSError("no nn-gdocs"),
        subprocess.TimeoutExpired("nn-gdocs", 20),
    ],
)
def test_a_doc_that_cant_be_checked_goes_through_and_is_logged(tmp_path, result):
    assert stop(tmp_path, Gdocs(DOC1=result)) is None
    assert "couldn't check DOC1 (trial_manager)" in errors(tmp_path)


def test_one_unreadable_doc_doesnt_hide_another_that_is_due(tmp_path):
    message = f"{LINK} https://docs.google.com/document/d/DOC2/edit"
    assert "DOC2" in stop(tmp_path, Gdocs(DOC1=OSError("x"), DOC2={"output_state": "never"}), message)


def test_a_broken_hook_lets_the_reply_through(tmp_path, monkeypatch):
    monkeypatch.setattr(hook, "REASON_FILE", tmp_path / "missing.md")
    assert stop(tmp_path, Gdocs(DOC1={"output_state": "never"})) is None
    assert "FileNotFoundError" in errors(tmp_path)
    stdout = io.StringIO()
    assert hook.main(io.StringIO("not json"), stdout, {}, tmp_path) == 0 and stdout.getvalue() == ""


def test_the_hook_credits_fixes_to_a_read_the_real_tool_saved(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")
    snapshots = tmp_path / ".local/state/nn-agents/cold_reads"
    snapshots.mkdir(parents=True)

    def nn_gdocs(cmd, **kwargs):
        doc = {"title": "T", "revision_id": "R", "text": "Text as read.", "output_state": "never", "doc_id": "DOC1"}
        return subprocess.CompletedProcess(cmd, 1, json.dumps(doc), "")

    answered = {"output_state": "answered", "answer": {"findings": []}}
    argv = ["--doc", "DOC1", "--change-list-file", str(tmp_path / "cl.json")]
    assert run_cold_read_change_list_write_cli(argv, runner=nn_gdocs, job_runner=lambda *a, **k: answered, snapshots_dir=snapshots) == 0
    assert saved_snapshot(tmp_path)["text"] == "Text as read."
    assert stop(tmp_path, Gdocs(DOC1=CHANGED), "Fixed.") is None
    assert saved_snapshot(tmp_path)["text"] == "Text after the fixes." and saved_snapshot(tmp_path)["fixes_included"] is True


def logged_blocks(home: Path) -> list[dict]:
    return [json.loads(line) for line in (home / STATE / "blocks.jsonl").read_text().splitlines()]


@pytest.mark.parametrize(
    ("answer", "ending"),
    [
        ("naming__AA is linked only for reference; no need to read it.", "reference_only"),
        ("It isn't ready to read yet.", "not_ready"),
        ("It isn’t yet ready.\u2028More.", "not_ready"),
        ("One isn't ready yet. The other is linked only for reference.", "mixed"),
        ("It is ready to read, and I already updated the preferences.", "other"),
        (None, "other"),
    ],
)
def test_each_block_and_its_ending_are_logged_and_the_doc_stays_due(tmp_path, answer, ending):
    gdocs = Gdocs(DOC1={"output_state": "never"})
    assert stop(tmp_path, gdocs)
    assert stop(tmp_path, gdocs, answer, active=True) is None
    assert stop(tmp_path, gdocs, "A later stop of the same turn.", active=True) is None
    block, end = logged_blocks(tmp_path)
    assert (block["event"], block["agent"], block["docs"]) == ("block", "trial_manager", {"DOC1": "never"})
    assert (end["event"], end["agent"], end["docs"], end["answer"]) == ("ending", "trial_manager", {"DOC1": ending}, answer or "")
    assert stop(tmp_path, gdocs) and len(logged_blocks(tmp_path)) == 3


def test_the_block_log_is_private(tmp_path):
    assert stop(tmp_path, Gdocs(DOC1={"output_state": "never"}))
    assert (tmp_path / STATE / "blocks.jsonl").stat().st_mode & 0o777 == 0o600


def test_a_cold_read_after_the_block_is_logged_per_doc(tmp_path):
    gdocs = Gdocs(DOC1={"output_state": "never"}, DOC2=CHANGED)
    save_snapshot(tmp_path, "DOC2")  # read long before the block
    assert stop(tmp_path, gdocs, f"{LINK} https://docs.google.com/document/d/DOC2/edit")
    save_snapshot(tmp_path, "DOC1", read_at=hook.utc_now())
    assert stop(tmp_path, gdocs, "DOC1 is cold-read. DOC2 is only for reference.", active=True) is None
    assert logged_blocks(tmp_path)[1]["docs"] == {"DOC1": "cold_read", "DOC2": "reference_only"}


def test_another_stop_hooks_continuation_logs_nothing(tmp_path):
    assert stop(tmp_path, Gdocs(DOC1={"output_state": "never"}), active=True) is None
    assert not (tmp_path / STATE).exists()
