"""tools__contract, section 10, and docs_system__contract, sections 4 and 8: doc_change_watcher runs the real comment_thread_sweep, and understands its answer.

The sweep runs as a process, with a settings file in a home folder of its own, a fake nn-gdocs, and fakes of the programs that close a thread and send a message.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from nn.tools.gdocs_tools.doc_change_watcher.doc_change_watcher__cli import run_doc_change_watcher_cli

CHANGED = "2026-12-26T12:00:00.000Z"
DOC = "application/vnd.google-apps.document"
A, B = "IdA_0123456789-abcdefghij", "IdB_0123456789-abcdefghij"

OWNER = "page_owner"
NOW = datetime.fromisoformat(CHANGED).astimezone(UTC) + timedelta(minutes=3)

# What the sweep gets from nn-gdocs: two docs, each with a comment of the user's on text that is gone, answered by an agent.
# A doc in DECIDED has instead a suggestion of an agent's that the user accepted. NOTIFIED has the names in each doc's header entry.
FAKE_NN_GDOCS = """
import json, pathlib, sys
arguments = sys.argv[1:]
if "notified_agents_change" in arguments:
    with open(pathlib.Path(__file__).parent / "entry_removals", "a") as removals:
        removals.write(arguments[arguments.index("notified_agents_change") + 1] + "\\n")
    print("{}")
elif "list-folder" in arguments:
    files = [{"id": i, "name": f"NN Page {i}", "mimeType": DOC, "folder": "", "modifiedTime": CHANGED} for i in DOC_IDS]
    print(json.dumps({"output_state": "ok", "files": files}))
else:
    doc_id = arguments[arguments.index("read") + 1]
    def post(user, content, time):
        return {"content": content, "createTime": time, "updateTime": time, "author": {"user": user, "displayName": f"User {user}"}}
    replies = [post("2", "Moved.", "2026-12-26T11:00:00Z") | {"postId": "p1"}]
    comment = {"commentId": "c1", "status": "OPEN", "anchorId": "kix.gone", "plainTextQuote": "old words", "text_gone": True}
    comment |= {"headPost": post("1", "Why?", "2026-12-26T10:00:00Z"), "replies": replies}
    decision = post("1", "", "2026-12-26T11:30:00Z") | {"postId": "p2", "suggestionAction": "ACCEPT"}
    suggestion = {"suggestionId": "suggest.a", "status": "ACCEPTED", "summaryText": "Add: words"}
    suggestion |= {"headPost": post("2", "", "2026-12-26T09:00:00Z"), "replies": [decision]}
    is_decided = doc_id in DECIDED
    threads = {"comments": [] if is_decided else [comment], "suggestion_threads": [suggestion] if is_decided else []}
    lists = {name: [] for name in ("links", "suggestions", "code_blocks", "threads_awaiting_agent")}
    tab = {"tab_id": "t.0", "title": "Tab 1"}
    page = {"title": f"NN Page {doc_id}", "text": HEADER + "Text.", "header_before_first_hr": HEADER, "tab_id": "t.0", "tabs": [tab]}
    page |= {"revision_id": "revision_1", "notified_agents": NOTIFIED}
    print(json.dumps({"output_state": "ok", **threads, **lists, **page}))
"""
# The sweep runs the program named python beside nn-gdocs to close a thread. This one fails for one doc.
FAKE_PYTHON = """
import sys
if FAILS_FOR in sys.argv:
    sys.exit("Google said no.")
print("{}")
"""


# The real sweep, but its messages go to a file, or to nobody while there is a file named unreachable.
SWEEP = """
import subprocess, sys
from datetime import datetime
from pathlib import Path
from nn.pinfo.docs_system.comment_thread_sweep.comment_thread_sweep import run_comment_thread_sweep_cli
folder, now, *arguments = sys.argv[1:]

def send(command, **options):
    assert any("send_named_agent_message" in str(part) for part in command)
    with open(Path(folder) / "sent", "a") as sent:
        sent.write(str(command[command.index("--to") + 1]) + "\\n")
    return subprocess.CompletedProcess(command, int((Path(folder) / "unreachable").exists()), stdout="{}", stderr="")

sys.exit(run_comment_thread_sweep_cli(arguments, run_message=send, now=lambda: datetime.fromisoformat(now)))
"""
RunRound = Callable[..., dict]


def _reply(**out) -> SimpleNamespace:
    return SimpleNamespace(returncode=0, stdout=json.dumps({"output_state": "ok"} | out), stderr="")


def _watcher(tmp_path: Path, capsys: pytest.CaptureFixture[str], *, doc_ids: list[str], decided: list[str], notified: tuple[str, ...] = ()) -> RunRound:
    """The watcher after its first round, which only finds out where the changes start. Gives a function that runs one more and returns its report."""
    home, programs = tmp_path / "home", tmp_path / "programs"
    config = {"folder_id": "Folder", "manifesto_doc_id": "Manifesto", "human_user_ids": ["1"], "agent_user_ids": {"2": "Agent"}}
    for name, content in (("nedsnodes/comment-thread-sweep.json", config), ("nn-agents/nn-agents.json", {"agents": {OWNER: {}}})):
        path = home / ".config" / name
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(content))
    programs.mkdir()
    entry = f"Notified of user edits: {', '.join(notified)} · " if notified else ""
    header = f"Parent: x · Owner: {OWNER} · {entry}Status: #not_user_approved\n\n"
    values = f"DOC, CHANGED, DOC_IDS, FAILS_FOR, DECIDED, HEADER, NOTIFIED = {(DOC, CHANGED, doc_ids, B, decided, header, list(notified))}"
    for name, program in (("nn-gdocs", FAKE_NN_GDOCS), ("python", FAKE_PYTHON)):
        (programs / name).write_text(f"#!{sys.executable}\n{values}\n{program}")
        (programs / name).chmod(0o755)
    environment = {"HOME": str(home), "NN_GDOCS_BIN": str(programs / "nn-gdocs"), "PATH": "/usr/bin:/bin"}
    sweep = [sys.executable, "-m", "nn.pinfo.docs_system.comment_thread_sweep"]

    def run_command(command: list[str], *, timeout_s: float) -> SimpleNamespace | subprocess.CompletedProcess[str]:
        """The real sweep, and fakes of the watcher's other calls, which find nothing to do."""
        if command[:3] == sweep:
            command = [sys.executable, "-c", SWEEP, str(tmp_path), NOW.isoformat(), *command[3:]]
            return subprocess.run(command, env=environment, capture_output=True, text=True, timeout=timeout_s, check=False)
        if "list-changes" in command:
            change = {"title": "NN Page", "mime_type": DOC, "modified_time": CHANGED, "trashed": False}
            return _reply(changes=[{"doc_id": doc_id, **change} for doc_id in doc_ids] if "--since" in command else [], next_token="1")
        if "probe-doc" in command:
            return _reply(modified_time=CHANGED)
        return _reply(written=[], reasons=[], changed=False, link_state="nothing_to_link")

    def run_once(option: str = "--once") -> str:
        argv = ["--state", str(tmp_path / "state.json"), "--nn-gdocs-bin", "/made-up/nn-gdocs", option]
        fakes = {"now": lambda: NOW, "sleep": print, "send_message": print, "replace": pytest.fail}
        fakes["loaded_code"] = SimpleNamespace(is_new_code_ready=lambda: False)
        assert run_doc_change_watcher_cli(argv, run_command=run_command, **fakes) == 0
        return capsys.readouterr().out

    assert run_once() == ""
    return lambda *option: json.loads(run_once(*option))


def _sweeps(report: dict) -> list[dict]:
    return [result for result in report["results"] if result["check"] == "comment_thread_sweep"]


def test_the_watcher_and_the_real_sweep_understand_each_other(tmp_path, capsys) -> None:
    report = _watcher(tmp_path, capsys, doc_ids=[A, B], decided=[])()
    closed, failed = _sweeps(report)
    assert (closed["exit_code"], closed["written"], closed["failed"], closed["reasons"]) == (0, [A], [], []), report
    assert (failed["exit_code"], failed["written"], failed["failed"]) == (2, [], [B]) and "Google said no." in "\n".join(failed["reasons"]), report
    assert closed["told"] == failed["told"] == [] and not (tmp_path / "sent").exists(), report


@pytest.mark.parametrize("arrives", [True, False], ids=["arrives", "can_not_be_delivered"])
def test_the_watcher_says_whom_the_real_sweep_told_of_a_decision(tmp_path, capsys, arrives) -> None:
    run_round = _watcher(tmp_path, capsys, doc_ids=[A], decided=[A])
    decisions_told = tmp_path / "home/.local/state/nn-agents/comment_thread_sweep/decisions_told.json"
    report = run_round("--dry-run")
    (planned,) = _sweeps(report)
    assert (report["changed"], planned["exit_code"], planned["told"], planned["written"], planned["failed"]) == (True, 0, [OWNER], [], []), report
    assert not (tmp_path / "sent").exists() and not decisions_told.exists()
    if not arrives:
        (tmp_path / "unreachable").touch()
    report = run_round()
    (done,) = _sweeps(report)
    expected = (0, [OWNER], [], []) if arrives else (2, [], [], [A])
    assert (done["exit_code"], done["told"], done["written"], done["failed"]) == expected, report
    assert (OWNER in "\n".join(done["reasons"])) != arrives, report
    assert (tmp_path / "sent").read_text().splitlines() == [OWNER]


def test_the_watcher_reports_a_doc_whose_header_entry_the_real_sweep_removed(tmp_path, capsys) -> None:
    """The removal is the only change: the owner, who is also the one in the entry, was told of the decision before."""
    run_round = _watcher(tmp_path, capsys, doc_ids=[A], decided=[A], notified=(OWNER,))
    decisions_told = tmp_path / "home/.local/state/nn-agents/comment_thread_sweep/decisions_told.json"
    decisions_told.parent.mkdir(parents=True)
    decisions_told.write_text(json.dumps({"suggest.a": "2026-12-26T11:30:00Z"}))
    removals = tmp_path / "programs" / "entry_removals"
    for options, removed in ((("--dry-run",), []), ((), [A])):
        report = run_round(*options)
        (result,) = _sweeps(report)
        assert (result["exit_code"], result["written"], result["told"], result["failed"], result["reasons"]) == (0, [A], [], [], []), report
        assert (removals.read_text().splitlines() if removals.exists() else []) == removed
        if options:
            assert report["changed"] is True, report
    assert not (tmp_path / "sent").exists()
