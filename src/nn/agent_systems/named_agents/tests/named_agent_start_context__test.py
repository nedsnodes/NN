import json
import subprocess
from datetime import datetime

import pytest

from nn.agent_systems.named_agents.named_agent_scratchpad_entries import find_scratchpad_entries_addressed_to
from nn.agent_systems.named_agents.named_agent_start_context import (
    NAMED_AGENT_START_CONTEXT_HANDOFF_DOC_MAX_BYTES,
    NAMED_AGENT_START_CONTEXT_MAX_BYTES,
    build_named_agent_start_context,
    build_named_agent_start_context_or_none,
    build_named_agent_start_context_prompt,
    cut_to_utf8_bytes,
    describe_named_agent_start_identities,
    find_named_agent_handoff_doc_cursor,
)

FOLDER = "folder-1"
SCRATCHPAD_ID = "scratchpad-1"
HANDOFF_DOC_ID = "state-1"
CURSOR = "[2026-12-09 09:00 PST — nn-leader → trial]"
HANDOFF_DOC = f"""Index: NN Working Docs · Owner: trial · Status: #placeholder · #edit

Last updated: 2026-12-09 09:01 PST · Status: parked · Last scratchpad entry handled: {CURSOR}
## 0. First Actions on Waking
1. Do the thing.
"""
SCRATCHPAD = f"""Intro text.
[2026-12-09 08:00 PST — agy → trial] Old entry, before the cursor.
{CURSOR} The cursor entry.
[2026-12-09 09:05 PST — agy → nn-leader, trial] Please review PR 71.
Second line of that entry.

[2026-12-09 09:06 PST — trial → nn-leader] My own entry.
[2026-12-09 09:07 PST — trial-park → nn-leader, trial] A park alert.
[2026-12-09 09:08 PST — named-agent-resume-daemon → trial] A daemon alert.
[2026-12-09 09:09 PST — tools_manager → nn-leader] Not for trial.
[2026-12-09 09:10 PST — nn-leader → Trial] Second entry for trial.
"""
OPENING = "Start up as trial."
PROVENANCE = "The text above this line came from named_agent_start's launch command; the user did not type it."


class FakeRun:
    """Stands in for subprocess.run: answers gh and nn-gdocs from set values; None as a value means exit 1."""

    def __init__(self, *, login="mac-claude", auth="ok", listing=None, handoff_doc=HANDOFF_DOC, scratchpad=SCRATCHPAD, error=None):
        self.login, self.auth, self.handoff_doc, self.scratchpad, self.error = login, auth, handoff_doc, scratchpad, error
        self.listing = listing if listing is not None else [{"id": HANDOFF_DOC_ID, "name": "NN trial__handoff"}, {"id": "x", "name": "Other"}]
        self.commands = []

    def __call__(self, command, **options):
        self.commands.append(command)
        assert options["timeout"] <= 30 and options["env"]["GH_TOKEN"] == "tok"
        if self.error:
            raise self.error
        if command[0] == "gh":
            return self.answer(command, None if self.login is None else {"login": self.login})
        arguments = command[3:]
        if arguments[:2] == ["auth", "status"]:
            return self.answer(command, None if self.auth is None else {"accounts": [{"account": "claude", "status": self.auth}]})
        if arguments[0] == "list-folder":
            return self.answer(command, {"files": self.listing})
        if arguments == ["read", HANDOFF_DOC_ID]:
            return self.answer(command, None if self.handoff_doc is None else {"text": self.handoff_doc})
        if arguments == ["read", SCRATCHPAD_ID]:
            return self.answer(command, None if self.scratchpad is None else {"text": self.scratchpad})
        raise AssertionError(command)

    @staticmethod
    def answer(command, output):
        if output is None:
            return subprocess.CompletedProcess(command, 1, "", "Drive said no")
        return subprocess.CompletedProcess(command, 0, json.dumps(output), "")


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "nn-agents.json").write_text(json.dumps({"folder_id": FOLDER, "scratchpad_id": SCRATCHPAD_ID}))
    return tmp_path


def build(folder, run, **options):
    return build_named_agent_start_context(
        "trial",
        "mac-claude",
        instructions_folder=folder,
        nn_gdocs=folder / "bin" / "nn-gdocs",
        environment={"GH_TOKEN": "tok"},
        opening=OPENING,
        provenance=PROVENANCE,
        run=run,
        **{"now": lambda: datetime.fromisoformat("2026-12-09T17:30:00+00:00"), **options},
    )


def test_a_resumed_session_gets_the_new_entries_but_not_the_reads_it_already_has(folder):
    run = FakeRun()
    prompt = build(folder, run, is_resume=True)
    assert prompt.startswith("Your session ended without parking or handing off") and "restarted it at 2026-12-09 09:30 PST" in prompt
    assert prompt.endswith("\n" + PROVENANCE)
    assert "Please review PR 71." in prompt and "Second entry for trial." in prompt
    for absent in (OPENING, "Old entry", "## Identities", "## Your handoff doc"):
        assert absent not in prompt
    assert not any(command[0] == "gh" for command in run.commands)


def test_preloads_identities_handoff_doc_and_new_entries_for_the_agent_only(folder):
    prompt = build(folder, FakeRun())
    assert prompt.startswith(OPENING + "\n")
    assert prompt.endswith("\n" + PROVENANCE)
    assert "start-up reads at 2026-12-09 09:30 PST" in prompt
    assert "- gh api user --jq .login: mac-claude (matches)" in prompt
    assert "- nn-gdocs --account claude auth status: ok" in prompt
    assert f"## Your handoff doc ({HANDOFF_DOC_ID})\n<<<HANDOFF DOC\n{HANDOFF_DOC}\nHANDOFF DOC>>>" in prompt
    assert "<<<ENTRY\n[2026-12-09 09:05 PST — agy → nn-leader, trial] Please review PR 71.\nSecond line of that entry.\nENTRY>>>" in prompt
    assert "Second entry for trial." in prompt
    for absent in ("Old entry", "The cursor entry", "My own entry", "A park alert", "A daemon alert", "Not for trial", "Intro text"):
        assert absent not in prompt


@pytest.mark.parametrize("is_resume", [False, True])
@pytest.mark.parametrize(
    ("utc", "pacific"),
    [
        ("2026-07-09T17:30:00", "2026-07-09 10:30 PDT"),
        ("2026-12-09T17:30:00", "2026-12-09 09:30 PST"),
        ("2026-03-08T09:59:00", "2026-03-08 01:59 PST"),  # the last minute before the clocks change
        ("2026-03-08T10:00:00", "2026-03-08 03:00 PDT"),
        ("2026-11-01T08:59:00", "2026-11-01 01:59 PDT"),
        ("2026-11-01T09:00:00", "2026-11-01 01:00 PST"),
    ],
)
def test_the_prompts_time_is_pacific_time_with_the_zone_that_applies(folder, is_resume, utc, pacific):
    prompt = build(folder, FakeRun(), is_resume=is_resume, now=lambda: datetime.fromisoformat(f"{utc}+00:00"))
    assert pacific in prompt


def test_no_new_entries_says_none(folder):
    prompt = build(folder, FakeRun(scratchpad=f"{CURSOR} The cursor entry.\n"))
    assert "after your cursor\nNone.\n" in prompt


def test_wrong_login_and_bad_auth_tell_the_agent_to_stop(folder):
    prompt = build(folder, FakeRun(login="someone-else", auth="expired"))
    assert "someone-else (DOES NOT match the expected mac-claude: stop and tell nn-leader)" in prompt
    assert "auth status: expired: stop and tell nn-leader" in prompt


def test_each_failed_read_becomes_a_line_telling_the_agent_to_do_it(folder):
    prompt = build(folder, FakeRun(login=None, auth=None, handoff_doc=None))
    assert "gh api user --jq .login: not checked (gh api user exited 1: Drive said no); run it yourself" in prompt
    assert "auth status: not checked (nn-gdocs auth status exited 1" in prompt
    assert "## Your handoff doc\nNot preloaded (nn-gdocs read state-1 exited 1: Drive said no). Read it yourself." in prompt
    assert "Not preloaded: no 'Last scratchpad entry handled: [HEADER]' cursor" in prompt
    assert prompt.endswith("\n" + PROVENANCE)


def test_scratchpad_read_failure_names_the_cursor(folder):
    prompt = build(folder, FakeRun(scratchpad=None))
    assert f"Not preloaded (nn-gdocs read scratchpad-1 exited 1: Drive said no). Read the scratchpad from {CURSOR} yourself." in prompt


@pytest.mark.parametrize("listing", [[], [{"id": "a", "name": "NN trial__handoff"}, {"id": "b", "name": "NN trial__handoff"}]])
def test_missing_or_duplicate_handoff_doc_is_not_guessed(folder, listing):
    prompt = build(folder, FakeRun(listing=listing))
    assert f"found {len(listing)} docs titled 'NN trial__handoff'" in prompt
    assert "<<<ENTRY" not in prompt


def test_cursor_not_on_the_scratchpad_preloads_no_entries_instead_of_all(folder):
    scratchpad = f"[2026-12-09 08:00 PST — agy] Someone quoted {CURSOR} inline.\n[2026-12-09 09:05 PST — agy → trial] An entry.\n"
    prompt = build(folder, FakeRun(scratchpad=scratchpad))
    assert f"Not preloaded: your cursor {CURSOR} isn't on the scratchpad" in prompt
    assert "An entry." not in prompt


def test_an_archived_cursor_preloads_every_live_entry_for_the_agent(folder):
    prompt = build(folder, FakeRun(scratchpad="[2026-12-10 09:05 PST — agy → trial] An entry.\n[2026-12-10 09:06 PST — agy → codex] Not yours.\n"))
    assert "<<<ENTRY\n[2026-12-10 09:05 PST — agy → trial] An entry.\nENTRY>>>" in prompt
    assert "Not yours." not in prompt


def test_handoff_doc_without_a_cursor_preloads_no_entries(folder):
    prompt = build(folder, FakeRun(handoff_doc="Index: x\n\nLast updated: today · Status: parked\n"))
    assert "Not preloaded: no 'Last scratchpad entry handled" in prompt
    assert "<<<ENTRY" not in prompt


def test_missing_config_skips_drive_reads(tmp_path):
    run = FakeRun()
    prompt = build(tmp_path, run)
    assert "Not preloaded (can't read" in prompt
    assert [c for c in run.commands if "read" in c or "list-folder" in c] == []


def test_runner_errors_and_timeouts_become_notes(folder):
    prompt = build(folder, FakeRun(error=subprocess.TimeoutExpired("nn-gdocs", 20)))
    assert "failed to run" in prompt and prompt.endswith(PROVENANCE)


def test_prompt_stays_under_the_byte_cap_and_names_entries_left_out(folder):
    big = "→" * 3000  # 3 bytes each in UTF-8
    entries = "".join(f"[2026-12-09 09:{minute:02d} PST — agy → trial] {big}\n" for minute in range(10, 40))
    prompt = build(folder, FakeRun(scratchpad=f"{CURSOR} c\n{entries}"))
    assert len(prompt.encode("utf-8")) <= NAMED_AGENT_START_CONTEXT_MAX_BYTES
    assert "Not preloaded, for lack of room:" in prompt
    assert prompt.endswith("\n" + PROVENANCE)


def test_long_handoff_doc_is_cut_and_says_so(folder):
    handoff_doc = HANDOFF_DOC + "é" * NAMED_AGENT_START_CONTEXT_HANDOFF_DOC_MAX_BYTES
    prompt = build(folder, FakeRun(handoff_doc=handoff_doc))
    assert f"(Cut at {NAMED_AGENT_START_CONTEXT_HANDOFF_DOC_MAX_BYTES} bytes: read the rest of {HANDOFF_DOC_ID} yourself.)" in prompt
    assert len(prompt.encode("utf-8")) <= NAMED_AGENT_START_CONTEXT_MAX_BYTES


def test_or_none_returns_none_on_an_unexpected_error(folder, capsys):
    def explode(*_args, **_options):
        raise KeyError("surprise")

    result = build_named_agent_start_context_or_none(
        "trial",
        "mac-claude",
        instructions_folder=folder,
        nn_gdocs=folder / "nn-gdocs",
        environment={"GH_TOKEN": "tok"},
        opening=OPENING,
        provenance=PROVENANCE,
        run=explode,
    )
    assert result is None
    assert capsys.readouterr().err.startswith("named_agent_start: start-up context not preloaded: KeyError")


def test_cut_to_utf8_bytes_never_splits_a_character():
    assert cut_to_utf8_bytes("a→b", 2) == ("a", True)
    assert cut_to_utf8_bytes("a→b", 5) == ("a→b", False)


def test_cursor_is_read_from_the_first_body_line_only():
    assert find_named_agent_handoff_doc_cursor(HANDOFF_DOC) == CURSOR
    assert find_named_agent_handoff_doc_cursor(f"Index: x\nFirst line.\nLast scratchpad entry handled: {CURSOR}") is None


def test_cursor_is_read_below_a_parent_line_as_below_an_index_line():
    # Headers are changing from "Index:" to "Parent:"; a handoff doc may have either.
    for word in ("Parent", "Index"):
        assert find_named_agent_handoff_doc_cursor(f"{word}: x\n\nLast updated: today · Last scratchpad entry handled: {CURSOR}") == CURSOR


def test_find_named_agent_handoff_doc_cursor_reads_bulleted_header_lines():
    # nn-gdocs read shows Docs bullets as "- item"; the Index line and the first body line may both be bullets.
    assert find_named_agent_handoff_doc_cursor(f"- Index: x\n\n- Last updated: today · Last scratchpad entry handled: {CURSOR}") == CURSOR


SKIP_HELLO = "set Status: parked and park"


def test_what_to_do_when_the_entries_need_nothing_is_said_only_with_entries_and_never_to_nn_leader(folder):
    entry = "[2026-12-09 09:05 PST — agy → trial] An entry.\n"
    assert SKIP_HELLO in build(folder, FakeRun(scratchpad=f"{CURSOR} The cursor entry.\n{entry}"))
    assert SKIP_HELLO not in build(folder, FakeRun(scratchpad=f"{CURSOR} The cursor entry.\n"))
    entries = find_scratchpad_entries_addressed_to(entry.replace("trial", "nn-leader") + entry, "trial", CURSOR)
    assert len(entries) == 1
    for name, expected in (("trial", True), ("nn-leader", False)):
        prompt = build_named_agent_start_context_prompt(
            name,
            snapshot="now",
            identity_lines=[],
            handoff_doc=None,
            handoff_doc_error="x",
            entries=entries,
            entries_note=None,
            opening="o",
            provenance="p",
        )
        assert (SKIP_HELLO in prompt) is expected


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [
        (
            json.dumps({"repositories": [{"full_name": "nedsnodes/NN"}, {"full_name": "nedsnodes/nn-gdocs"}]}),
            "- gh api installation/repositories: ok, as the GitHub App nn-x[bot], reaching nedsnodes/NN, nedsnodes/nn-gdocs",
        ),
        (json.dumps({"repositories": []}), "reaching no repositories: stop and tell nn-leader"),
        ("{}", "- gh api installation/repositories: not checked ('repositories'); run it yourself, and tell nn-leader if gh can't act as nn-x"),
    ],
)
def test_an_app_session_checks_what_its_token_reaches_not_gh_api_user(tmp_path, stdout, expected):
    commands = []

    def run(command, **options):
        commands.append(command)
        return subprocess.CompletedProcess(command, 0 if command[0] == "gh" else 1, stdout, "offline")

    lines = describe_named_agent_start_identities("nn-claude", tmp_path / "nn-gdocs", run, {"NN_GITHUB_APP": "nn-x"})
    assert expected in lines[0] and commands[0] == ["gh", "api", "installation/repositories"]
