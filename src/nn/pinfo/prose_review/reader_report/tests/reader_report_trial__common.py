"""A home folder in which the trial of reader_report runs, with fakes of nn-gdocs, of the program that sends messages and of log_unusual_event."""

import hashlib
import json
import random
import re
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from nn.pinfo.prose_review.reader_report.reader_report import run_reader_report_cli
from nn.pinfo.prose_review.tests.live_glossary__common import LINKS_AND_MARKS, nn_gdocs_result

START = datetime(2027, 1, 4, 8, tzinfo=ZoneInfo("America/Los_Angeles"))
END = START + timedelta(days=7)
SECOND = timedelta(seconds=1)

RUNBOOK, CAR, WHEEL = "src/nn/red/car__runbook.md", "src/nn/red/car.py", "src/nn/red/inner/wheel.py"
UNOWNED, NAMING = "start_all.py", "src/nn/pinfo/naming__AA.md"  # NAMING is in the export manifest, so it stands for the doc naming__AA
SKILL, SKILL_DOC = ".agents/skills/walrus/SKILL.md", "walrus_skill__instructions"
RULES_FILE = "src/nn/design_to_main/git_and_github/task_to_pull_request/code_writer_rules_trial.py"
COMMON_PAGE = "src/nn/common/clock__notes.md"  # it names no owner, and the __AA page beside it doesn't count
COMMON_TEST, RED_TEST = "src/nn/common/tests/clock__test.py", "src/nn/red/tests/doors/car__test.py"
WHEEL_TEST, GREY_TEST = "src/nn/red/inner/tests/wheel__test.py", "src/nn/grey/tests/fog__test.py"  # blue_test_manager and grey_test_manager don't exist
LOW_TEMP, TOP_TEMP = "src/nn/red/temp/door.py", "NN-worktrees/blue_manager/temp/draft.py"  # TOP_TEMP is a path from home. Git ignores that folder.
UNLISTED_OWNER, HYPHEN_OWNER, LEADER_PAGE = "src/nn/grey/fog__notes.md", "src/nn/grey/rain__notes.md", "src/nn/grey/snow__notes.md"
# What nn-agents.json lists. As in the real one, nn-leader isn't in it.
AGENTS = ["walrus_manager", "red_manager", "red_test_manager", "green_manager", "blue_manager", "grey_manager", "sea_manager", "docs_manager"]
AGENTS += ["pinfo_manager", "maintenance_manager", "maintenance_test_manager", "code_review_system_manager", "test_systems_manager", "nn-lifecycle-trial"]
FILES = {
    LOW_TEMP: "",
    "NN__AA.md": "Owner: docs_manager\n",
    "src/nn/grey/grey__AA.md": "Owner: grey_manager\n\nParent: NN__AA\n",
    **dict.fromkeys([COMMON_PAGE, COMMON_TEST, RED_TEST, WHEEL_TEST, GREY_TEST], ""),
    UNLISTED_OWNER: "Owner: fog_manager\n",
    HYPHEN_OWNER: "Owner: maintenance-manager\n",
    "src/nn/common/common__AA.md": "Owner: docs_manager\n\nParent: NN__AA\n",
    LEADER_PAGE: "Owner: nn_leader\n",
    "src/nn/red/red__AA.md": "Owner: red_manager\n\nParent: NN__AA\n",
    RUNBOOK: "Owner: green_manager\n\nParent: red__AA\n",
    CAR: "",
    "src/nn/red/inner/inner__AA.md": "Owner: blue_manager\n\nParent: red__AA\n",
    WHEEL: "",
    UNOWNED: "",
    NAMING: "Owner: pinfo_manager\n",
    "src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json": json.dumps({"files": {NAMING: {"applied_suggestion_ids": []}}}),
    "AGENTS.md": "",
    SKILL: "",
    "src/nn/pinfo/docs_system/plain_text_masters_export/plain_text_masters_export_manifest.json": json.dumps({SKILL_DOC: SKILL}),
    RULES_FILE: 'raise SystemExit("This file must never run.")\nRULES = """\\\nKeep each walrus in its own small pool.\nNever feed it at night.\n"""\n',
}
GUIDE, GUIDE_ID = "Walrus guide", "1WalrusGuide00000000000000000000000000000000"
GUIDE_URL = f"https://docs.google.com/document/d/{GUIDE_ID}/edit"
GUIDE_ACCOUNT_URL = f"https://docs.google.com/document/u/0/d/{GUIDE_ID}/edit"
FAILURES = {"OSError": OSError(2, "No such file or directory"), "timeout": subprocess.TimeoutExpired(["a program"], 5)}


def half_of(session):
    return "B" if hashlib.sha256(f"reader_report_trial:{session}".encode()).digest()[0] % 2 else "A"


def session_of(half, number=0):
    """The session with this number, from 0, among those of the half."""
    return [session for one in range(200) if half_of(session := f"{one:08}-0000-4000-8000-000000000000") == half][number]


def utc_text(time):
    return f"{time.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}"


class Trial:
    """time is the time now. docs has each Google Doc's ID and owner by title. on_message is called at each message, before it goes out or fails, and on_lookup at each
    call of nn-gdocs."""

    def __init__(self, folder: Path, capsys):
        self.capsys, self.home, self.time, self.rng = capsys, folder / "home", START, random.Random(1)
        self.settings = self.home / ".config/nn-agents/reader_report_trial.json"
        self.reports_file = self.home / ".local/state/nn-agents/prose_review_system_manager/reader_report/reports.json"
        self.log_folder = self.home / ".local/state/NN_logs/tools/unusual_events"
        self.projects = self.home / ".claude/projects"
        self.projects.mkdir(parents=True)
        for path, text in FILES.items():
            self.write(f"NN/{path}", text)
        (self.home / "NN/.claude").mkdir()
        (self.home / "NN/.claude/skills").symlink_to("../.agents/skills")
        self.write(TOP_TEMP, "")
        self.write(self.settings, json.dumps({"start": START.isoformat(), "end": END.isoformat()}))
        self.agents_file = self.home / ".config/nn-agents/nn-agents.json"
        self.write(self.agents_file, json.dumps({"agents": {agent: {} for agent in AGENTS}}))
        self.docs = {
            GUIDE: (GUIDE_ID, "sea_manager"),
            "naming__AA": ("1Naming", "pinfo_manager"),
            SKILL_DOC: ("1Skill", "sea_manager"),
            "AGENTS": ("1Agents", "sea_manager"),
        }
        self.doc_failures: dict[str, object] = {}  # by title: an exception, a finished process or another answer
        self.message_failures: dict[str, Exception | int] = {}  # by owner: an exception or an exit code
        self.log_works = True
        self.messages: list[tuple[str, str]] = []  # the owner and text of each one that went out
        self.failed_messages: list[tuple[str, str]] = []
        self.on_message: Callable[[], object] = lambda: None
        self.on_lookup: Callable[[], object] = lambda: None

    def write(self, path, text):
        (self.home / path).parent.mkdir(parents=True, exist_ok=True)
        (self.home / path).write_text(text, encoding="utf-8")

    def runner(self, cmd, **kwargs):
        if str(cmd[0]) == str(self.home / ".local/share/nn-gdocs-venv/bin/nn-gdocs"):
            assert cmd[1:4] == ["--account", "claude", "read"] and cmd[5:] == LINKS_AND_MARKS
            self.on_lookup()
            if any("docs.google.com/document/u/" in item for item in cmd[4:]):  # the real one can't read such an address
                return nn_gdocs_result(cmd, {"output_state": "error", "reasons": ["Invalid Google Doc ID or URL"]}, 2)
            for title, (doc_id, owner) in self.docs.items():
                if {title, doc_id, f"https://docs.google.com/document/d/{doc_id}/edit"} & set(cmd[4:]):
                    answer = {"output_state": "ok", "document_id": doc_id, "title": title, "owner": owner, "text": ""}
                    return nn_gdocs_result(cmd, self.doc_failures.get(title, answer))
            return nn_gdocs_result(cmd, {"output_state": "not_found", "reasons": ["no Google Doc has that title"]}, 1)
        owner = cmd[cmd.index("--to") + 1]
        self.on_message()
        failure, message = self.message_failures.get(owner), (owner, kwargs["input"])
        (self.failed_messages if failure else self.messages).append(message)
        if isinstance(failure, Exception):
            raise failure
        return subprocess.CompletedProcess(cmd, failure or 0, "", "It wasn't delivered." if failure else "")

    def log_event(self, kind, values, texts=None, **fields):
        """Writes the line that log_unusual_event writes. A value that is long or has white space loses its text, and a text is cut."""
        shown = {name: str(value) if re.fullmatch(r"\S{0,30}", str(value)) else f"<{len(str(value))} characters>" for name, value in values.items()}
        line = {"time": utc_text(self.time), "agent": "", "session": "", "run": "", "program": "", "kind": kind, "owner": "", "id": "0a" * 16}
        line |= {"message": "", "values": shown, "texts": {name: str(text)[:500] for name, text in (texts or {}).items()}, "error": "", "error_at": ""}
        line |= {"checkout": str(self.home / "NN"), "file": "src/nn/x.py", "function": "main", "line": 1} | fields
        self.log_folder.mkdir(parents=True, exist_ok=True)
        with (self.log_folder / f"{self.time.astimezone(UTC):%Y-%m-%d}.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps(line) + "\n")

    def call(self, *argv, agent="walrus_manager", session=None, cwd=None):
        """Runs the command and returns its exit code. An agent or a session of "" is a missing variable."""
        session = session_of("A") if session is None else session
        env = {name: value for name, value in {"NN_AGENT_NAME": agent, "CLAUDE_CODE_SESSION_ID": session}.items() if value}

        def log(place_id, kind, message, /, error=None, *, owner="", texts=None, **values):
            if self.log_works:
                self.log_event(kind, values, texts or {}, agent=agent, session=session, owner=owner, id=place_id, message=message)
            return self.log_works

        outside = {"now": lambda: self.time.astimezone(UTC), "runner": self.runner, "rng": self.rng, "log": log}
        return run_reader_report_cli([str(arg) for arg in argv], home=self.home, cwd=cwd or self.home, env=env, **outside)

    def run(self, *argv, code=0, state=None, **who):
        """Runs the command, checks its exit code and output_state, and returns the JSON object."""
        assert self.call(*argv, **who) == code
        shown = self.capsys.readouterr()
        result = json.loads(shown.out)
        assert "Traceback" not in shown.err + shown.out and (state is None or result["output_state"] == state), result
        assert code == 0 or (result["reasons"] and all(isinstance(reason, str) and reason.strip() for reason in result["reasons"]))
        return result

    def save(self, where, quote="The car starts by itself.", problem="It doesn't.", *, half="A", **who):
        """Keeps a report and returns its ID. The next one comes a second later."""
        report_id = self.run("save", "--where", where, "--quote", quote, "--problem", problem, state="saved", **{"session": session_of(half), **who})["id"]
        assert 0 < len(report_id) <= 30 and not any(map(str.isspace, report_id))
        self.time += SECOND
        return report_id

    def save_several(self, count, where, half="A"):
        return [self.save(where, f"Line {number} of half {half} is wrong.", half=half) for number in range(count)]

    def send(self, *options, code=0, state="sent"):
        """The IDs that were sent."""
        result = self.run("send", *options, code=code, state=state)
        return [] if state == "nothing_to_send" else result["sent"]

    def count(self, field):
        """The field of each group in which it isn't 0, by the group's kind and half."""
        groups = self.run("count", state="counted")["groups"]
        assert sorted((group["kind"], group["half"]) for group in groups) == [("code", "A"), ("code", "B"), ("page", "A"), ("page", "B")]
        return {(group["kind"], group["half"]): group[field] for group in groups if group[field]}
