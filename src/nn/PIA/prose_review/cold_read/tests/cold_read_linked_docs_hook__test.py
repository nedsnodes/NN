import io
import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.agent_systems.named_agents.named_agent_create import NAMED_AGENT_NAME_PATTERN
from nn.PIA.prose_review.cold_read import cold_read_linked_docs_hook as hook

LINK = "Please read https://docs.google.com/document/d/DOC1/edit?tab=t.0."
STATE = Path(".local/state/nn-agents/cold-read-linked-docs-hook")


def at(minutes: int) -> str:
    return (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat()


class Gdocs:
    """A fake nn-gdocs: each doc's cold-read-check result, or an exception to raise."""

    def __init__(self, **docs):
        self.docs, self.asked = docs, []

    def __call__(self, cmd, **kwargs):
        assert cmd[1:4] == ["--account", "claude", "cold-read-check"]
        self.asked.append(cmd[4])
        result = self.docs[cmd[4]]
        if isinstance(result, Exception):
            raise result
        return subprocess.CompletedProcess(cmd, 0, stdout=result if isinstance(result, str) else json.dumps(result), stderr="")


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
    gdocs = Gdocs(DOC1={"state": "never"})
    assert stop(tmp_path, gdocs, project=project) is None and gdocs.asked == []


def test_a_reply_without_doc_links_checks_nothing(tmp_path):
    gdocs = Gdocs()
    assert stop(tmp_path, gdocs, "Done. See https://docs.google.com/spreadsheets/d/S1/edit") is None
    assert stop(tmp_path, gdocs, None) is None
    assert gdocs.asked == [] and errors(tmp_path) == ""


def test_blocks_docs_that_are_due_and_names_only_them(tmp_path):
    gdocs = Gdocs(
        DOC1={"state": "never", "title": "naming__AA"},
        DOC2={"state": "changed", "title": "Two", "words_changed": 31, "read_at": at(-60)},
        DOC3={"state": "current", "title": "Three", "words_changed": 3, "read_at": at(-60)},
        DOC4={"state": "exempt", "title": "Four"},
    )
    links = " ".join(f"[x](https://docs.google.com/document/u/0/d/{d}/edit)" for d in ("DOC1", "DOC2", "DOC3", "DOC4", "DOC1"))
    reason = stop(tmp_path, gdocs, links)
    assert '"naming__AA" (DOC1: never cold-read), "Two" (DOC2: 31 words changed since its last cold read)' in reason
    assert "Three" not in reason and "Four" not in reason
    assert "isn't ready" in reason and "/cold-read" in reason and "still editing" in reason
    assert sorted(gdocs.asked) == ["DOC1", "DOC2", "DOC3", "DOC4"]


def test_not_ready_goes_through_once_and_is_checked_again_next_time(tmp_path):
    gdocs = Gdocs(DOC1={"state": "never"})
    assert stop(tmp_path, gdocs)
    assert stop(tmp_path, gdocs, active=True) is None
    assert stop(tmp_path, gdocs)


@pytest.mark.parametrize("active", [True, False])  # False: the user wrote while the agent was cold-reading
def test_fixes_from_the_read_a_block_called_for_dont_block_again(tmp_path, active):
    assert stop(tmp_path, Gdocs(DOC1={"state": "never"}))
    read_at = at(1)
    fixed = Gdocs(DOC1={"state": "changed", "words_changed": 50, "read_at": read_at})
    assert stop(tmp_path, fixed, active=active) is None
    assert stop(tmp_path, fixed) is None
    assert stop(tmp_path, Gdocs(DOC1={"state": "changed", "words_changed": 80, "read_at": read_at})) is None
    assert "81 words changed" in stop(tmp_path, Gdocs(DOC1={"state": "changed", "words_changed": 81, "read_at": read_at}))


def test_a_pass_ends_with_the_next_cold_read(tmp_path):
    assert stop(tmp_path, Gdocs(DOC1={"state": "never"}))
    assert stop(tmp_path, Gdocs(DOC1={"state": "changed", "words_changed": 50, "read_at": at(1)}), active=True) is None
    assert stop(tmp_path, Gdocs(DOC1={"state": "changed", "words_changed": 40, "read_at": at(2)}))


def test_a_read_from_before_the_block_is_no_pass(tmp_path):
    gdocs = Gdocs(DOC1={"state": "changed", "words_changed": 50, "read_at": at(-5)})
    assert stop(tmp_path, gdocs)
    assert stop(tmp_path, gdocs, active=True) is None
    assert stop(tmp_path, gdocs)


@pytest.mark.parametrize(
    "result", [{"state": "unknown"}, "not json", '{"output_state": "error"}', "", OSError("no nn-gdocs"), subprocess.TimeoutExpired("nn-gdocs", 20)]
)
def test_a_doc_that_cant_be_checked_goes_through_and_is_logged(tmp_path, result):
    assert stop(tmp_path, Gdocs(DOC1=result)) is None
    assert "let DOC1 through unchecked (trial_manager)" in errors(tmp_path)


def test_one_unreadable_doc_doesnt_hide_another_that_is_due(tmp_path):
    message = f"{LINK} https://docs.google.com/document/d/DOC2/edit"
    assert "DOC2" in stop(tmp_path, Gdocs(DOC1=OSError("x"), DOC2={"state": "never"}), message)


def test_a_broken_hook_lets_the_reply_through(tmp_path, monkeypatch):
    monkeypatch.setattr(hook, "REASON_FILE", tmp_path / "missing.md")
    assert stop(tmp_path, Gdocs(DOC1={"state": "never"})) is None
    assert "FileNotFoundError" in errors(tmp_path)
    assert not list((tmp_path / STATE).glob("blocked/*"))
    stdout = io.StringIO()
    assert hook.main(io.StringIO("not json"), stdout, {}, tmp_path) == 0 and stdout.getvalue() == ""
