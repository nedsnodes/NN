"""tools__contract, section 10, and prose_info__contract, sections 4 and 8: doc_change_watcher runs the real comment_thread_sweep, and understands its answer.

The watcher's own command runs as a process, with a settings file in a home folder of its own, a fake nn-gdocs, and a fake of the program that closes a thread.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from nn.tools.gdocs_tools.doc_change_watcher.doc_change_watcher__cli import run_doc_change_watcher_cli

CHANGED = "2026-12-26T12:00:00.000Z"
DOC = "application/vnd.google-apps.document"
A, B = "IdA_0123456789-abcdefghij", "IdB_0123456789-abcdefghij"

# What the sweep gets from nn-gdocs: two docs, each with a comment of the user's on text that is gone, answered by an agent.
FAKE_NN_GDOCS = """
import json, sys
arguments = sys.argv[1:]
if "list-folder" in arguments:
    files = [{"id": i, "name": f"NN Page {i}", "mimeType": DOC, "folder": "", "modifiedTime": CHANGED} for i in DOC_IDS]
    print(json.dumps({"output_state": "ok", "files": files}))
else:
    doc_id = arguments[arguments.index("read") + 1]
    def post(user, content, time):
        return {"content": content, "createTime": time, "updateTime": time, "author": {"user": user, "displayName": f"User {user}"}}
    replies = [post("2", "Moved.", "2026-12-26T11:00:00Z") | {"postId": "p1"}]
    comment = {"commentId": "c1", "status": "OPEN", "anchorId": "kix.gone", "plainTextQuote": "old words", "text_gone": True}
    comment |= {"headPost": post("1", "Why?", "2026-12-26T10:00:00Z"), "replies": replies}
    lists = {name: [] for name in ("links", "suggestions", "code_blocks", "suggestion_threads", "threads_awaiting_agent")}
    tab = {"tab_id": "t.0", "title": "Tab 1"}
    page = {"title": f"NN Page {doc_id}", "text": "Owner: x. ", "header_before_first_hr": "", "tab_id": "t.0", "tabs": [tab]}
    print(json.dumps({"output_state": "ok", "comments": [comment], **lists, **page}))
"""
# The sweep runs the program named python beside nn-gdocs to close a thread. This one fails for one doc.
FAKE_PYTHON = """
import sys
if FAILS_FOR in sys.argv:
    sys.exit("Google said no.")
print("{}")
"""


def _reply(**out) -> SimpleNamespace:
    return SimpleNamespace(returncode=0, stdout=json.dumps({"output_state": "ok"} | out), stderr="")


def test_the_watcher_and_the_real_sweep_understand_each_other(tmp_path, capsys) -> None:
    home, programs = tmp_path / "home", tmp_path / "programs"
    config = home / ".config/nedsnodes/comment-thread-sweep.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"folder_id": "Folder", "manifesto_doc_id": "Manifesto", "human_user_ids": ["1"], "agent_user_ids": {"2": "Agent"}}))
    agents = home / ".config/nn-agents/nn-agents.json"  # the sweep reads it because the watcher asks it to tell owners of decisions
    agents.parent.mkdir(parents=True)
    agents.write_text('{"agents": {}}')
    programs.mkdir()
    values = f"DOC, CHANGED, DOC_IDS, FAILS_FOR = {(DOC, CHANGED, [A, B], B)}"
    for name, program in (("nn-gdocs", FAKE_NN_GDOCS), ("python", FAKE_PYTHON)):
        (programs / name).write_text(f"#!{sys.executable}\n{values}\n{program}")
        (programs / name).chmod(0o755)
    environment = {"HOME": str(home), "NN_GDOCS_BIN": str(programs / "nn-gdocs"), "PATH": "/usr/bin:/bin"}

    def run_command(command: list[str], *, timeout_s: float) -> SimpleNamespace | subprocess.CompletedProcess[str]:
        """The real sweep, and fakes of the watcher's other calls, which find nothing to do."""
        if "nn.PIA.prose_info.comment_thread_sweep" in command:
            return subprocess.run(command, env=environment, capture_output=True, text=True, timeout=timeout_s, check=False)
        if "list-changes" in command:
            change = {"title": "NN Page", "mime_type": DOC, "modified_time": CHANGED, "trashed": False}
            return _reply(changes=[{"doc_id": doc_id, **change} for doc_id in (A, B)] if "--since" in command else [], next_token="1")
        if "probe-doc" in command:
            return _reply(modified_time=CHANGED)
        return _reply(written=[], reasons=[], changed=False, link_state="nothing_to_link")

    def run_once() -> str:
        now = datetime.fromisoformat(CHANGED).astimezone(UTC) + timedelta(minutes=3)
        argv = ["--state", str(tmp_path / "state.json"), "--nn-gdocs-bin", "/made-up/nn-gdocs", "--once"]
        assert run_doc_change_watcher_cli(argv, run_command=run_command, now=lambda: now, sleep=print, send_message=print) == 0
        return capsys.readouterr().out

    assert run_once() == ""  # the first round only finds out where the changes start
    report = json.loads(run_once())
    closed, failed = (result for result in report["results"] if result["check"] == "comment_thread_sweep")
    assert (closed["exit_code"], closed["written"], closed["failed"], closed["reasons"]) == (0, [A], [], []), report
    assert (failed["exit_code"], failed["written"], failed["failed"]) == (2, [], [B]) and "Google said no." in "\n".join(failed["reasons"]), report
