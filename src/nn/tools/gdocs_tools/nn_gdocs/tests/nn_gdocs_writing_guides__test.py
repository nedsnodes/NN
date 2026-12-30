"""tools__contract, section 8, "read: a writing guide on stderr": the guide that a session's first read of a kind of doc prints, in half of the sessions."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

REPO = next(folder for folder in Path(__file__).parents if (folder / "AGENTS.md").exists())
OWN_PROCESS = Path(__file__).with_name("reads_in_own_process__cli.py")
SESSIONS = [f"00000000-0000-4000-8000-{number:012d}" for number in range(200)]
DRAWS = {"__contract": "contract_guide", "__HLD": "page_rules", "__AA": "page_rules", "__runbook": "page_rules"}
CONTRACTS = [f"trial_{number}__contract" for number in range(8)]
CONTRACT, HLD = CONTRACTS[0], "trial__HLD"
TITLES = [*CONTRACTS, HLD, "trial__AA", "trial__runbook", "trial__contract_notes"]
DOC_IDS = {title: f"1GuideTrial{number:02d}_abcdefghijklmnopqrstuvwxyzabcde" for number, title in enumerate(TITLES)}


def _kind(title: str) -> str:
    return "__" + title.rsplit("__", 1)[1]


def _made_up_guide(kind: str) -> str:
    return f"# How to write a page of the kind {kind}\n\nThe first rule.\n\n- The last rule."


class Reads:
    """Ways to read the docs of TITLES in a session, and what the log then holds."""

    def __init__(self, run_command: Callable[..., Any], run_mcp_tool: Callable[..., Any], monkeypatch: pytest.MonkeyPatch) -> None:
        self.run_command, self.run_mcp_tool, self.monkeypatch = run_command, run_mcp_tool, monkeypatch
        self.home = Path(os.environ["HOME"])
        self.log_file = self.home / ".local/state/NN_logs/tools/writing_guide_prints.jsonl"

    def _set(self, name: str, value: str | None) -> None:
        self.monkeypatch.setenv(name, value) if value else self.monkeypatch.delenv(name, raising=False)

    def read(self, title: str, *options: str, session: str | None, agent: str | None = None) -> Any:
        self._set("CLAUDE_CODE_SESSION_ID", session)
        self._set("NN_AGENT_NAME", agent)
        return self.run_command("read", DOC_IDS[title], *options)

    def read_by_MCP(self, title: str, *, session: str) -> None:
        self._set("CLAUDE_CODE_SESSION_ID", session)
        assert self.run_mcp_tool("gdocs_read", doc_id_or_url=DOC_IDS[title])["title"] == title

    def read_in_processes(self, *processes: list[tuple[str, str]], stderr: int = subprocess.PIPE, hash_seeds: tuple[str, ...] = ()) -> list[str]:
        """Let one process for each list of (session, title) make its reads, all at the same moment, and give the stderr of each."""
        running = []
        for number, reads in enumerate(processes):
            arguments = json.dumps([[session, DOC_IDS[title], title] for session, title in reads])
            environment = {**os.environ, **({"PYTHONHASHSEED": hash_seeds[number]} if hash_seeds else {})}
            pipes: dict[str, Any] = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": stderr}
            running.append(subprocess.Popen([sys.executable, str(OWN_PROCESS), arguments], env=environment, text=True, **pipes))
        for process in running:
            assert process.stdout.readline() == "ready\n"
        for process in running:
            process.stdin.write("go\n")
            process.stdin.flush()
        printed = [process.communicate(timeout=60)[1] or "" for process in running]
        assert [process.returncode for process in running] == [0] * len(running), printed
        return printed

    def log(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.log_file.read_text().splitlines()] if self.log_file.exists() else []

    def halves(self) -> dict[tuple[str, str], str]:
        """The half of each session and kind in the log."""
        return {(line["session_id"], line["kind"]): line["half"] for line in self.log()}


def _named_file(stderr: str) -> Path | None:
    """The guide's file, from the line above the guide."""
    found = re.search(r"/[^\s'\"()]+\.md", stderr)
    return Path(found[0]) if found else None


def _guide_below_its_line(stderr: str) -> str:
    """What stands below the line that names the guide's file."""
    lines = stderr.splitlines(keepends=True)
    place = next((number for number, line in enumerate(lines) if _named_file(line)), None)
    return "" if place is None else "".join(lines[place + 1 :])


@pytest.fixture
def reads(google, run_command, run_mcp_tool, monkeypatch) -> Reads:
    for title, doc_id in DOC_IDS.items():
        google.add(google.text("# Some part\nSome words.\n"), doc_id=doc_id, title=title)
    return Reads(run_command, run_mcp_tool, monkeypatch)


@pytest.fixture(scope="module")
def learned() -> dict[str, Any]:
    """What the first test learns for all: a session for each pair of halves, and where in ~/NN the guides of two kinds are."""
    return {}


@pytest.fixture
def sessions(reads, learned) -> dict[tuple[str, str], str]:
    """A session for each pair of halves, of contract_guide and page_rules, none of which has read anything. ~/NN has only made-up guides."""
    repo = reads.home / "NN"
    if not learned:
        repo.symlink_to(REPO)
        halves, files = {}, {}
        for session in SESSIONS:
            for title in (CONTRACT, HLD):
                if file := _named_file(reads.read(title, session=session).stderr):
                    files[_kind(title)] = file.relative_to(repo)
            halves.setdefault((reads.halves()[session, "__contract"], reads.halves()[session, "__HLD"]), session)
            if len(halves) == 4:
                break
        learned |= {"halves": halves, "files": files}
        reads.log_file.unlink()
        repo.unlink()
    for kind, file in learned["files"].items():
        (repo / file).parent.mkdir(parents=True)
        (repo / file).write_text(_made_up_guide(kind))
    return learned["halves"]


@pytest.fixture
def session(sessions) -> str:
    """A session that gets the guides of both draws, and has read nothing yet."""
    return sessions["guide", "guide"]


def test_the_first_read_of_a_kind_prints_its_guide(reads, session) -> None:
    def first_read_of(title: str) -> None:
        printed = reads.read(title, session=session, agent="docs_manager").stderr
        assert _guide_below_its_line(printed).strip() == _made_up_guide(_kind(title)), printed
        file = _named_file(printed)
        assert file.is_relative_to(reads.home / "NN") and file.read_text() == _made_up_guide(_kind(title)), printed
        *_, line = reads.log()
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", line.pop("at")), line
        who = {"session_id": session, "agent": "docs_manager", "document_id": DOC_IDS[title]}
        assert line == {**who, "kind": _kind(title), "draw": DRAWS[_kind(title)], "half": "guide", "printed": True}

    first_read_of(CONTRACT)
    assert reads.log_file.stat().st_mode & 0o077 == 0, "others can read the log"
    assert _named_file(reads.read(CONTRACTS[1], session=session).stderr) is None
    assert len(reads.log()) == 1
    first_read_of(HLD)
    assert len(reads.log()) == 2


@pytest.mark.parametrize("half", ["guide", "no_guide"])
def test_a_guide_changes_no_result_and_the_other_half_gets_none(reads, sessions, half) -> None:
    without = reads.read(CONTRACT, session=None)
    result = reads.read(CONTRACT, session=sessions[half, "guide"])
    assert (result.out, result.exit_code) == (without.out, without.exit_code)
    assert (result.stderr == without.stderr) == (half == "no_guide"), result.stderr
    assert [(line["half"], line["printed"]) for line in reads.log()] == [(half, half == "guide")]


def test_each_draw_gives_half_of_the_sessions_guides(reads) -> None:
    for session in SESSIONS:
        reads.read(CONTRACT, session=session)
        reads.read(HLD, session=session)
    halves = reads.halves()
    with_guides = {kind: {session for session in SESSIONS if halves[session, kind] == "guide"} for kind in ("__contract", "__HLD")}
    assert all(70 <= len(sessions) <= 130 for sessions in with_guides.values()), with_guides
    assert 30 <= len(with_guides["__contract"] & with_guides["__HLD"]) <= 70, with_guides

    some = SESSIONS[:20]
    for session in some:
        for title in ("trial__AA", "trial__runbook"):
            reads.read(title, session=session)
            assert reads.halves()[session, _kind(title)] == halves[session, "__HLD"], (session, title)

    reads.log_file.unlink()
    parts = [[(session, title) for session in part for title in (CONTRACT, HLD)] for part in (some[:10], some[10:])]
    reads.read_in_processes(*parts, hash_seeds=("1", "2"))
    assert reads.halves() == {key: half for key, half in halves.items() if key[0] in some}


@pytest.mark.parametrize(
    "read",
    [
        lambda reads, session: reads.read(CONTRACT, "--section", "No such part", session=session),
        lambda reads, session: reads.read(CONTRACT, session=None),
        lambda reads, session: reads.read(CONTRACT, session=session, agent="docs_coder"),
        lambda reads, session: reads.read(CONTRACT, session=session, agent="docs_test_manager"),
        lambda reads, session: reads.read_in_processes([(session, CONTRACT)], stderr=subprocess.DEVNULL),
        lambda reads, session: reads.read(CONTRACT, "--link_addresses", session=session),
        lambda reads, session: reads.read(CONTRACT, "--include-closed", session=session),
        lambda reads, session: reads.read(CONTRACT, "--pending_suggestions", "apply", session=session),
        lambda reads, session: reads.read(CONTRACT, "--pending_suggestions", "mark", session=session),
        lambda reads, session: reads.read(CONTRACT, "--pending_suggestions", "exclude", session=session),
        lambda reads, session: reads.read("trial__contract_notes", session=session),
        lambda reads, session: reads.read_by_MCP(CONTRACT, session=session),
    ],
    ids=["fails", "no_session", "coder", "test_manager", "dev_null", "link_addresses", "closed", "apply", "mark", "exclude", "other_title", "MCP"],
)
def test_a_read_that_does_not_count(reads, session, read, capsys) -> None:
    result = read(reads, session)
    assert _named_file(getattr(result, "stderr", "") + capsys.readouterr().err) is None and reads.log() == [], result
    assert _made_up_guide("__contract") in reads.read(CONTRACT, session=session).stderr
    assert len(reads.log()) == 1


def test_a_read_of_a_part_counts(reads, session) -> None:
    assert _made_up_guide("__contract") in reads.read(CONTRACT, "--section", "Some part", session=session).stderr
    assert _named_file(reads.read(CONTRACT, session=session).stderr) is None and len(reads.log()) == 1


def test_reads_at_the_same_moment(reads, session) -> None:
    others = SESSIONS[-4:]
    printed = reads.read_in_processes(*([(one, title)] for one, title in zip([session] * 4 + others, CONTRACTS, strict=True)))
    guides = [_made_up_guide("__contract") in stderr for stderr in printed]
    log = {line["session_id"]: line["printed"] for line in reads.log()}
    assert len(reads.log()) == 5 and log.keys() == {session, *others}, reads.log()
    assert sum(guides[:4]) <= 1 and guides[4:] == [log[other] for other in others], printed


@pytest.mark.parametrize("missing", ["guide", "log"])
def test_without_the_guide_or_the_log_nothing_is_printed(reads, session, missing) -> None:
    without = reads.read(CONTRACT, session=None)
    if missing == "guide":
        (reads.home / "NN").rename(reads.home / "elsewhere")
    else:
        reads.log_file.mkdir(parents=True)  # a folder in its place can't be read or written, by root either
    result = reads.read(CONTRACT, session=session)
    assert (result.out, result.exit_code, result.stderr) == (without.out, without.exit_code, without.stderr)
    if missing == "guide":
        assert [(line["half"], line["printed"]) for line in reads.log()] == [("guide", False)]


@pytest.mark.parametrize("title", [CONTRACT, HLD, "trial__AA", "trial__runbook"])
def test_the_real_guide_of_each_kind_is_there(reads, session, title) -> None:
    repo = reads.home / "NN"
    repo.rename(reads.home / "made_up")
    repo.symlink_to(REPO)
    printed = reads.read(title, session=session).stderr
    file = _named_file(printed)
    assert file and _guide_below_its_line(printed).strip() == file.read_text().strip() != "", printed
    if title == CONTRACT:
        assert file == repo / "src/nn/test_systems/docs/contract_writing__runbook.md"
