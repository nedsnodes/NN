"""Tests of prose_review__contract, section 2, through the hook's main() and, once, as Claude Code runs it."""

import io
import json
import re
import shlex
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.agent_systems.named_agents.named_agent_create import NAMED_AGENT_NAME_PATTERN
from nn.pinfo.prose_review.cold_read import cold_read_linked_docs_hook as hook
from nn.pinfo.prose_review.cold_read.run_cold_read.run_cold_read import run_cold_read_cli

READ_AT = "2026-12-24T19:00:00+00:00"
AGENT = "trial_manager"
DOC1_URL = "https://docs.google.com/document/d/DOC1/edit"
TITLES = {
    "DOC1": "trial_page",
    "DOC2": "other_page__AA",
    "DOC3": "AGENTS",
    "DOC4": "agent_page",
    "DOC5": "agent_tasks__list",
    "DOC6": "user_tasks__list",
    "DOC7": "Trial page",
    "DOC8": "trial",
    "DOC9": "shared_page",
    "DOC10": "shared_page",
}
TWO_REQUESTS = f"Please read [the plan]({DOC1_URL}).\nPlease open other_page__AA."  # a cold read and a missing link
REPO_ROOT = next(folder for folder in Path(__file__).resolve().parents if (folder / "pyproject.toml").is_file())


def link(*docs):
    return "Please read " + " and ".join(f"https://docs.google.com/document/d/{doc}/edit?tab=t.0" for doc in docs)


def due(state="never", revision="R1", **more):
    answer = {"output_state": state, "title": "Some page", "revision_id": revision, "text": "Text now.", **more}
    return {"fingerprint": f"v1:{answer['text']}", **answer}


def links_in(text):
    """The Markdown links to Google Docs in a text for the agent, or none if the reply went through."""
    return set(re.findall(r"\[([^\]]+)\]\(https://docs\.google\.com/document/d/([^/]+)/edit\)", text or ""))


def asks_for_a_cold_read(text):
    return "/cold-read" in text or "cold-read skill" in text


class Home:
    """A fake home directory. docs holds what nn-gdocs answers for each doc: an object, raw stdout, or an exception."""

    def __init__(self, path, **docs):
        self.path, self.docs = path, docs
        self.calls, self.timeouts = [], []
        self.snapshots = path / ".local/state/nn-agents/cold_reads"
        self.logs = path / ".local/state/nn-agents/cold_read_linked_docs_hook"
        self.titles = path / ".local/state/nn-gdocs/doc-titles/FOLDER.json"

    def nn_gdocs(self, cmd, **kwargs):
        assert [str(word) for word in cmd[:4]] == [str(self.path / ".local/share/nn-gdocs-venv/bin/nn-gdocs"), "--account", "claude", "check_cold_read"]
        self.calls.append(cmd[4:])
        self.timeouts.append(kwargs.get("timeout"))
        answer = self.docs[cmd[4]]
        if isinstance(answer, Exception):
            raise answer
        return subprocess.CompletedProcess(cmd, 1, answer if isinstance(answer, str) else json.dumps(answer), "")

    def run(self, stdin, environ):
        stdout = io.StringIO()
        assert hook.main(io.StringIO(stdin), stdout, environ, self.path, self.nn_gdocs) == 0
        return stdout.getvalue()

    def stop(self, message, *, active=False, session="s1", project=f"NN-worktrees/{AGENT}", by_cwd=False):
        """The text given to the agent, or None if the reply went through."""
        folder = str(self.path / project)
        given = {"session_id": session, "last_assistant_message": message, "stop_hook_active": active, "cwd": folder if by_cwd else "/"}
        shown = self.run(json.dumps(given), {} if by_cwd else {"CLAUDE_PROJECT_DIR": folder})
        if not shown:
            return None
        answer = json.loads(shown)
        assert set(answer) == {"decision", "reason"} and answer["decision"] == "block"
        return answer["reason"]

    def save_titles(self, docs=TITLES, saved_at="2026-12-24T19:00:00Z"):
        """The list of titles as nn-gdocs keeps it."""
        self.titles.parent.mkdir(parents=True, exist_ok=True)
        self.titles.write_text(json.dumps({"saved_at": saved_at, "docs": docs}), encoding="utf-8")

    def save_snapshot(self, doc="DOC1", session="s1", read_at=READ_AT, **more):
        record = {"doc_id": doc, "title": "Some page", "read_at": read_at, "revision_id": "R0", "text": "Text as read.", "session_id": session}
        record |= {"readers": ["defect_hunt"], "models": ["some-model"], "context": "minimal", **more}
        (self.snapshots / f"{doc}.json").write_text(json.dumps(record), encoding="utf-8")
        return record

    def snapshot(self, doc="DOC1"):
        return json.loads((self.snapshots / f"{doc}.json").read_text(encoding="utf-8"))

    def errors(self):
        log = self.logs / "errors.log"
        return log.read_text(encoding="utf-8") if log.exists() else ""

    def blocks(self, name="blocks.jsonl"):
        log = self.logs / name
        return [json.loads(line) for line in log.read_text(encoding="utf-8").split("\n") if line] if log.exists() else []

    def tree(self):
        return {str(path.relative_to(self.path)): path.read_bytes() for path in self.path.rglob("*") if path.is_file()}


@pytest.fixture
def home(tmp_path):
    made = Home(tmp_path, DOC1=due(), DOC2=due(title="Other page"))
    made.snapshots.mkdir(parents=True)
    return made


@pytest.fixture
def listed(home):
    """A home with the list of titles, in which trial_page isn't due for a cold read."""
    home.save_titles()
    home.docs["DOC1"] = due("current", title="trial_page")
    return home


# When it stops a reply


def test_without_the_snapshots_directory_it_only_gives_missing_links(home):
    home.snapshots.rmdir()
    assert home.stop(TWO_REQUESTS) is None
    assert home.tree() == {}
    home.save_titles()
    assert links_in(home.stop(TWO_REQUESTS)) == {("other_page__AA", "DOC2")}
    assert links_in(home.stop("Please read trial_page.")) == {("trial_page", "DOC1")}
    assert home.calls == [] and home.errors() == "" and home.blocks() == [] and not home.snapshots.exists()


@pytest.mark.parametrize(
    ("name", "by_cwd"),
    [
        ("tools_manager", False),
        ("pinfo_manager", True),
        ("documentation_expert", False),
        ("tools_coder", True),
        ("prose_review_system_test_coder", False),
        ("tools_manager_2", True),
        ("nn-leader", False),
        ("tools-manager", True),
        ("a-b-expert", False),
    ],
)
def test_a_named_agents_reply_is_stopped(home, name, by_cwd):
    assert home.stop(link("DOC1"), project=f"NN-worktrees/{name}", by_cwd=by_cwd)


@pytest.mark.parametrize(
    ("project", "by_cwd"),
    [
        ("NN", False),
        ("NN-worktrees", True),
        ("NN-worktrees/some-branch", False),
        ("NN-worktrees/tools_manager_fix", True),
        ("NN-worktrees/Tools_manager", False),
        ("NN-worktrees/prose_review_tester", True),
        ("NN-worktrees/x-tester", False),
        ("NN-worktrees/tools_manager/src", True),
        ("elsewhere/tools_manager", False),
        ("tools_manager", True),
    ],
)
def test_any_other_sessions_reply_goes_through_unchecked(home, project, by_cwd):
    home.save_snapshot()
    home.save_titles()
    before = home.tree()
    assert home.stop(TWO_REQUESTS, project=project, by_cwd=by_cwd) is None
    assert home.calls == [] and home.tree() == before


@pytest.mark.parametrize(
    "name",
    [
        "a_manager",
        "a_b_expert_12",
        "a1_expert",
        "a1_tester",
        "tools_coder",
        "prose_review_system_test_coder",
        "nn-leader",
        "nn-leader-2",
        "nn_leader",
        "a-manager_2",
        "a-b_manager",
        "a_manager_",
        "a__manager",
        "_manager",
        "A_manager",
    ],
)
def test_the_hook_and_named_agent_create_agree_on_which_names_are_named_agents(home, name):
    assert bool(home.stop(link("DOC1"), project=f"NN-worktrees/{name}")) == bool(NAMED_AGENT_NAME_PATTERN.fullmatch(name))


def test_the_project_directory_counts_before_cwd(home):
    given = json.dumps({"session_id": "s1", "last_assistant_message": link("DOC1"), "stop_hook_active": False, "cwd": str(home.path / "NN-worktrees" / AGENT)})
    assert home.run(given, {"CLAUDE_PROJECT_DIR": str(home.path / "NN")}) == ""


def test_a_reply_after_a_stopped_one_goes_through(home):
    home.save_titles()
    assert home.stop(TWO_REQUESTS, active=True) is None


@pytest.mark.parametrize(
    "message",
    [
        None,
        "",
        "Done.",
        "Please read https://docs.google.com/spreadsheets/d/DOC1/edit",
        "Please read https://docs.google.com/presentation/d/DOC1/edit",
        "Please read https://drive.google.com/drive/folders/DOC1",
    ],
)
def test_a_reply_that_links_to_no_google_doc_goes_through(home, message):
    assert home.stop(message) is None
    assert home.calls == [] and home.errors() == ""


@pytest.mark.parametrize(
    "form",
    [
        "https://docs.google.com/document/d/DOC1",
        "[the page](https://docs.google.com/document/d/DOC1/edit).",
        "https://docs.google.com/document/u/0/d/DOC1/edit#heading=h.1",
        "<https://docs.google.com/document/d/DOC1/edit>",
    ],
)
def test_forms_of_a_link(home, form):
    assert "DOC1" in home.stop(f"Please read {form}")


def test_a_doc_linked_twice_is_checked_once(home):
    text = home.stop(link("DOC1", "DOC2", "DOC1"))
    assert "DOC1" in text and "DOC2" in text
    assert sorted(home.calls) == [["DOC1"], ["DOC2"]] and home.timeouts == [20, 20]


@pytest.mark.parametrize(
    ("state", "stops"),
    [("never", True), ("changed", True), ("changed_a_little", True), ("current", False), ("exempt", False), ("unknown", False), ("error", False)],
)
def test_which_answers_of_check_cold_read_stop_a_reply(home, state, stops):
    home.docs["DOC1"] = due(state, reasons=["why"])
    assert bool(home.stop(link("DOC1"))) == stops


def test_only_the_docs_that_are_due_are_named_by_title_and_id(home):
    home.docs |= {"DOC2": due("changed", title="Other page"), "DOC3": due("current", title="Third page"), "DOC4": due(title="some__list")}
    text = home.stop(link("DOC1", "DOC2", "DOC3", "DOC4"))
    assert all(part in text for part in ("DOC1", "Some page", "DOC2", "Other page"))
    assert not [part for part in ("DOC3", "Third page", "DOC4", "some__list") if part in text]


@pytest.mark.parametrize(("state", "why", "not_why"), [("never", "never|no cold read", "changed"), ("changed", "changed", "never|no cold read")])
def test_the_text_says_whether_the_doc_was_never_read_or_has_changed(home, state, why, not_why):
    home.docs["DOC1"] = due(state)
    after_the_id = re.search(r"DOC1(.*)", home.stop(link("DOC1")))[1]
    assert re.search(why, after_the_id) and not re.search(not_why, after_the_id)


def test_the_text_gives_the_changed_paragraphs_cold_read_for_a_doc_that_has_changed_a_little(home):
    home.docs["DOC1"] = due("changed_a_little")
    command = "changed_paragraphs_cold_read --doc DOC"
    text = home.stop(link("DOC1"))
    assert f"{command}1" in text and "run_cold_read" not in text and not asks_for_a_cold_read(text)
    text = home.stop(link("DOC1", "DOC2"), project="NN-worktrees/other_manager")
    assert f"{command}1" in text and f"{command}2" not in text and asks_for_a_cold_read(text) and "DOC2" in text


def test_the_text_asks_for_one_of_three_answers(home):
    text = home.stop(link("DOC1"))
    assert asks_for_a_cold_read(text)
    assert "isn't ready" in text and "no need to read" in text and "suggestion" in text


@pytest.mark.parametrize(("title", "stops"), [("prose_review_risky_cases__list", False), ("a__list of things", True), ("shopping list", True), (None, True)])
def test_a_doc_whose_title_ends_in_list_never_stops_a_reply(home, title, stops):
    home.docs["DOC1"] = due(title=title)
    assert bool(home.stop(link("DOC1"))) == stops


def test_a_link_on_a_line_about_a_suggestion_does_not_count_but_one_on_another_line_does(home):
    about = f"{link('DOC1')}: accept the suggestion.\nSuggestions to reject: {link('DOC2')}"
    assert home.stop(about) is None and home.calls == [] and home.errors() == ""
    text = home.stop(f"{about}\n{link('DOC2')}")
    assert "DOC2" in text and "DOC1" not in text


@pytest.mark.parametrize(
    "line",
    [
        "Could you read URL today?",
        "Please REREAD URL",
        "URL is ready.",
        "[Read the plan](URL)",
        "Another page to read: URL",
        "I cold-read it, so please read URL",
        "I have not changed the rest. Please read URL",
        "It is not long: read URL",
        "I did not change the rest; read URL",
        "I could not find any other page about how the merge queue works so please read URL",
        "Please review URL",
        "If you haven't already, please read URL",
        "Why not? Read URL",
        "Do not wait! Read URL",
        "It hasn't been cold-read yet and is ready: URL",
        "You have not read it and it is ready: URL",
    ],
)
def test_a_line_that_asks_the_user_to_read_the_doc_stops_the_reply(home, line):
    assert home.stop(line.replace("URL", DOC1_URL))


@pytest.mark.parametrize(
    "line",
    [
        "I updated URL",
        "Readers were already reading URL",
        "I updated URL?note=read",
        "I ran a cold read of URL",
        "Cold-read: URL",
        "No need to read URL",
        "Not ready yet: URL",
        "URL isn't ready.",
        "You never have to reread URL",
        "URL isn't ready to read.",
        "URL is not ready for you to read.",
        "I made a read-only copy of URL",
        "I will review URL",
        "Please review the suggestions in URL",
        "Please read this:\nURL",
        "URL\nPlease read it.",
    ],
)
def test_a_line_that_does_not_ask_the_user_to_read_the_doc_lets_the_reply_through(home, line):
    assert home.stop(line.replace("URL", DOC1_URL)) is None
    assert home.calls == [] and home.errors() == ""


def test_only_the_docs_on_the_lines_that_ask_are_checked_and_named(home):
    text = home.stop(f"I updated {DOC1_URL}\n{link('DOC2')}")
    assert "DOC2" in text and "DOC1" not in text
    assert home.calls == [["DOC2"]] and home.errors() == ""


# When it gives a missing link


@pytest.mark.parametrize(
    "reply",
    [
        "Please open trial_page.",
        "**I've finished it.** Please open trial_page.",
        "It is done.\n- Reread the start of trial_page",
        "Please accept or reject the changes in trial_page.",
        "Could you look at the end of trial_page today?",
        "trial_page is waiting for you, as it was yesterday.",
        "Your next page is trial_page.",
        "The suggestions in trial_page wait for you.",
        "trial_page has two suggestions for you to approve.",
        "Your list: trial_page.",
        "On your list: tools__HLD, trial_page.",
        "Still open for you is the end of trial_page.",
        f"Please open {'x' * 88} trial_page.",
        "Please open trial_page, no need to read the rest.",
        "This is linked only so that you can find it when you look, no need to read the rest, please open trial_page.",
        "Please open `trial_page`.",
        "Please open **trial_page**.",
        'Please open "trial_page".',
        r"Please open trial\_page.",
    ],
)
def test_a_sentence_that_asks_for_a_doc_without_a_link_gets_the_link(listed, reply):
    assert links_in(listed.stop(reply)) == {("trial_page", "DOC1")}


@pytest.mark.parametrize(
    "reply",
    [
        "That is how we open trial_page.",
        "Please open this\ntrial_page",
        "Please open this: trial_page",
        f"Please open {'x' * 89} trial_page.",
        "Please approve it in trial_page.",
        "Approve by a comment in trial_page.",
        "Please open docs/trial_page.",
        "Please open trial_page.md.",
        "Please open trial_page_2.",
        "Please open trial_page(1).",
        "```\nPlease open trial_page.\n```",
        "> Please open trial_page.",
        "trial_page still isn't ready to read, though the list says it is waiting for you.",
        *(
            f"trial_page is waiting for you, {words}."
            for words in (
                "but there is no need to hurry",
                "but you don't need to hurry",
                "but you needn't hurry",
                "but there is nothing for you to decide",
                "but it is not ready",
                "but the others aren't yet ready",
                "but don't read it yet",
                "but don\u2019t read it yet",
                "but do not yet open it",
                "and I've changed it",
                "and I have changed it",
                "and I'll change it",
                "and I will change it",
                "and I'm on it",
                "as I asked",
                "and I read it",
                "and I opened it",
                "and you've read it",
                "and you have accepted it",
                "once you are back",
                "after you are back",
                "before you go",
                "when you are back",
                "if you want",
                "if you like",
                "and an agent waits too",
                "and two agents wait too",
            )
        ),
    ],
)
def test_a_sentence_that_does_not_ask_for_a_doc_gets_no_link(listed, reply):
    assert listed.stop(reply) is None and listed.errors() == ""


@pytest.mark.parametrize(
    ("name", "doc"),
    [
        ("AGENTS", "DOC3"),
        ("agent_page", "DOC4"),
        ("agents", None),
        ("Trial_page", None),
        ("agent_tasks__list", None),
        ("user_tasks__list", None),
        ("Trial page", None),
        ("trial", None),
        ("shared_page", None),
    ],
)
def test_which_titles_count_as_our_docs(listed, name, doc):
    assert links_in(listed.stop(f"Please open {name}.")) == ({(name, doc)} if doc else set())


def test_each_doc_without_a_link_gets_its_own_and_a_reply_that_did_not_ask_may_say_so(listed):
    ask = "Please open trial_page and approve other_page__AA."
    text = listed.stop(ask)
    assert links_in(text) == {("trial_page", "DOC1"), ("other_page__AA", "DOC2")}
    assert re.search("(n't|not) ask", text) and re.search("without (a|the) link|no link", text)
    assert links_in(listed.stop(f"{ask}\nIt is [the new trial_page](https://example.com/a).")) == {("other_page__AA", "DOC2")}
    assert links_in(listed.stop("Please open trial_page and other_page__AA.")) == {("trial_page", "DOC1")}  # one request for both
    assert links_in(listed.stop("Please open [trial_page](https://example.com/a) and other_page__AA.")) == {("other_page__AA", "DOC2")}
    assert listed.stop(f"{ask}\nIt is at {DOC1_URL}") is None


def test_the_hook_keeps_a_copy_of_the_last_list_of_titles(home):
    """nn-gdocs deletes its list when somebody creates, renames or trashes a doc."""
    ask = "Please open trial_page and new_page."
    assert home.stop(ask) is None
    home.save_titles(saved_at="2020-01-01T00:00:00Z")
    for _ in range(2):
        assert links_in(home.stop(ask)) == {("trial_page", "DOC1")}
        home.titles.unlink(missing_ok=True)
    home.save_titles({"DOC9": "new_page"})
    for _ in range(2):
        assert links_in(home.stop(ask)) == {("new_page", "DOC9")}
        home.titles.unlink(missing_ok=True)
    assert home.calls == [] and home.errors() == ""


@pytest.mark.parametrize("reply", ["Please read trial_page.", "Please open trial_page. It is ready."])
def test_a_doc_that_is_due_and_not_linked_gets_one_text_for_both(listed, reply):
    listed.docs["DOC1"] = due(title="trial_page")
    text = listed.stop(reply)
    assert links_in(text) == {("trial_page", "DOC1")} and asks_for_a_cold_read(text)
    assert listed.calls == [["DOC1"]] and [block["docs"] for block in listed.blocks()] == [{"DOC1": "never"}]
    listed.stop("It isn't ready.", active=True)
    assert [line["event"] for line in listed.blocks()] == ["block", "ending"]
    text = listed.stop(reply)  # the same version stops it for the link only
    assert links_in(text) == {("trial_page", "DOC1")} and not asks_for_a_cold_read(text) and len(listed.blocks()) == 2


def test_a_doc_that_cannot_be_checked_still_gets_its_link(listed):
    listed.docs["DOC1"] = OSError("Drive is down")
    assert links_in(listed.stop("Please read trial_page.")) == {("trial_page", "DOC1")}
    assert "Drive is down" in listed.errors() and listed.blocks() == []


# Once for each version of a doc


def test_an_agent_is_stopped_once_for_each_version_in_all_its_sessions(home):
    assert home.stop(link("DOC1"), session="s1")
    assert home.stop("It isn't ready.", session="s1", active=True) is None
    assert home.stop(link("DOC1"), session="s1") is None
    assert home.stop(link("DOC1"), session="s2") is None
    home.docs["DOC1"] = due("changed", revision="R1")
    assert home.stop(link("DOC1"), session="s2") is None
    home.docs["DOC1"] = due("changed", revision="R2")
    assert home.stop(link("DOC1"), session="s2")
    assert home.stop(link("DOC1"), session="s1") is None
    assert len([line for line in home.blocks() if line["event"] == "block"]) == 2


def test_without_blocks_jsonl_there_were_no_earlier_stops_and_that_is_no_error(home):
    assert not home.logs.exists()
    assert home.stop(link("DOC1")) and len(home.blocks()) == 1 and home.errors() == ""


def test_a_version_that_stopped_one_agent_still_stops_another(home):
    assert home.stop(link("DOC1"))
    assert home.stop(link("DOC1"), session="s2", project="NN-worktrees/other_manager")


def test_a_doc_that_has_stopped_the_agent_does_not_hide_a_new_one(home):
    assert home.stop(link("DOC1"))
    text = home.stop(link("DOC1", "DOC2"))
    assert "DOC2" in text and "DOC1" not in text


@pytest.mark.parametrize("answer", [due(revision=None), {"output_state": "never", "title": "Some page"}])
def test_a_doc_without_a_revision_id_counts_as_a_new_version(home, answer):
    home.docs["DOC1"] = answer
    assert home.stop(link("DOC1")) and home.stop(link("DOC1"))
    assert home.blocks()[0]["revisions"] == {"DOC1": None}


def test_a_block_logged_without_revisions_does_not_count_as_a_stop(home):
    """The hook once logged no revisions."""
    home.stop(link("DOC1"))
    log = home.logs / "blocks.jsonl"
    (block,) = home.blocks()
    del block["revisions"]
    log.write_text(json.dumps(block) + "\n", encoding="utf-8")
    assert home.stop("It isn't ready.", active=True) is None
    assert home.blocks()[1]["event"] == "ending"
    assert home.stop(link("DOC1"))
    assert home.stop(link("DOC1")) is None and home.errors() == ""


# Failing open


@pytest.mark.parametrize(
    ("answer", "logged"),
    [
        ("not JSON", ""),
        ({"output_state": "error", "reasons": ["Drive is down"]}, "Drive is down"),
        (OSError("Drive is down"), "Drive is down"),
        (subprocess.TimeoutExpired("nn-gdocs", 20), ""),
    ],
)
def test_a_doc_that_cannot_be_checked_is_logged_and_does_not_hide_another(home, answer, logged):
    home.docs["DOC1"] = answer
    assert home.stop(link("DOC1")) is None
    assert home.errors().strip() and logged in home.errors()
    text = home.stop(link("DOC1", "DOC2"))
    assert "DOC2" in text and "DOC1" not in text


def test_bad_input_lets_the_reply_through_and_is_logged(home):
    assert home.run("not JSON", {"CLAUDE_PROJECT_DIR": str(home.path / "NN-worktrees" / AGENT)}) == ""
    assert home.errors().strip()


# Fixes made after a cold read


@pytest.mark.parametrize(("message", "active"), [("Fixed.", False), ("Fixed.", True), (link("DOC2"), True)])
def test_the_first_stop_after_a_read_takes_the_fixes_into_its_snapshot_once(home, message, active):
    before = home.save_snapshot()
    home.docs["DOC1"] = due("changed")
    assert home.stop(message, active=active) is None
    assert home.snapshot() == {**before, "text": "Text now.", "fixes_included": True}
    assert home.calls == [["DOC1", "--with_text"]]
    home.docs["DOC1"] = due("changed", text="Later text.")
    home.stop("More.")
    assert home.snapshot()["text"] == "Text now." and len(home.calls) == 1


def test_the_snapshot_is_updated_before_the_linked_doc_is_checked(home):
    home.save_snapshot()

    class Compared(dict):
        def __getitem__(self, doc):
            return due("current" if home.snapshot(doc)["text"] == "Text now." else "changed")

    home.docs = Compared()
    assert home.stop(link("DOC1")) is None
    assert home.calls == [["DOC1", "--with_text"], ["DOC1"]]


def test_only_the_sessions_own_snapshots_are_updated(home):
    home.docs |= {"DOC1": due("changed"), "DOC2": due("current")}
    home.save_snapshot("DOC1", session="s1")
    home.save_snapshot("DOC2", session="s1")
    others = [home.save_snapshot("DOC3", session="s2"), home.save_snapshot("DOC4", session=None)]
    home.stop("Fixed.")
    assert home.snapshot("DOC1")["fixes_included"] is home.snapshot("DOC2")["fixes_included"] is True
    assert home.snapshot("DOC1")["text"] == home.snapshot("DOC2")["text"] == "Text now."
    assert [home.snapshot("DOC3"), home.snapshot("DOC4")] == others


def test_a_doc_that_cannot_be_fetched_keeps_its_text_and_has_had_its_chance(home):
    before = home.save_snapshot()
    home.docs["DOC1"] = OSError("Drive is down")
    assert home.stop("Fixed.") is None
    assert home.snapshot() == {**before, "fixes_included": True} and "Drive is down" in home.errors()
    home.docs["DOC1"] = due("changed")
    assert home.stop(link("DOC1"))
    assert home.snapshot()["text"] == "Text as read."


def test_a_second_read_in_the_session_gets_its_own_fixes(home):
    home.save_snapshot()
    home.stop("Fixed.")
    home.save_snapshot(read_at="2026-12-24T20:00:00+00:00")
    home.docs["DOC1"] = due("changed", text="Fixed again.")
    home.stop("Fixed again.")
    assert home.snapshot()["text"] == "Fixed again."


CHANGED_PARAGRAPHS_MOVES, TEXT_MOVES = (
    {"text_at_changed_paragraphs_cold_read": "Text now.", "changed_paragraphs_cold_read_fixes_included": True},
    {"text": "Text now.", "fixes_included": True},
)


@pytest.mark.parametrize(
    ("whole_read", "stops", "moves"),
    [
        ({"session": "s0", "fixes_included": True}, "s1", CHANGED_PARAGRAPHS_MOVES),
        ({"session": "s1"}, "s1", CHANGED_PARAGRAPHS_MOVES | TEXT_MOVES),
        ({"session": "s0"}, "s0", TEXT_MOVES | {"text_at_changed_paragraphs_cold_read": "Text now."}),
    ],
    ids=["another session made the whole read", "it made the whole read too", "the first stop of the session that made only the whole read"],
)
def test_the_fixes_after_a_changed_paragraphs_cold_read_move_its_text_once(home, whole_read, stops, moves):
    """s1 made the changed_paragraphs_cold_read. A text_at_changed_paragraphs_cold_read goes along when text moves."""
    before = home.save_snapshot(
        **whole_read,
        text_at_changed_paragraphs_cold_read="Text as read then.",
        changed_paragraphs_cold_read_at=READ_AT,
        changed_paragraphs_cold_read_session_id="s1",
    )
    home.docs["DOC1"] = due("changed_a_little")
    home.stop("Fixed.", session="s2")
    assert home.snapshot() == before
    for text in ("Text now.", "Later text."):
        home.docs["DOC1"] = due("changed_a_little", text=text)
        home.stop("Fixed.", session=stops)
        after = home.snapshot()
        if stops == "s0":
            after.pop("changed_paragraphs_cold_read_fixes_included", None)  # the contract doesn't say whether it is set then
        assert after == before | moves


@pytest.mark.parametrize(
    ("reads", "full_read_text"),
    [
        ([("s1", ["--full"])], "Text now."),
        ([("s1", ["--full"]), ("s1", [])], "Text now."),
        ([("s1", ["--full"]), ("s2", [])], "Text as read."),
        ([("s1", [])], "Text of an older full read."),
    ],
    ids=["a full read", "a full read and then a fast one", "a full read and then a fast one by another session", "a fast read"],
)
def test_the_hook_updates_a_snapshot_that_run_cold_read_saved(home, monkeypatch, capsys, reads, full_read_text):
    """The fixes made from a full read also move full_read_text on, once, if the snapshot is still that session's."""
    older = {"full_read_text": "Text of an older full read.", "full_read_fingerprint": "v1:Text of an older full read."}
    home.save_snapshot(session="s0", **older, full_read_at=READ_AT, full_read_session_id="s0", fixes_included=True)
    read = {
        "output_state": "never",
        "doc_id": "DOC1",
        "document_id": "DOC1",
        "tab_id": "t.0",
        "title": "T",
        "revision_id": "R",
        "text": "Text as read.",
        "fingerprint": "v1:Text as read.",
    }
    for session, argv in reads:
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", session)
        code = run_cold_read_cli(
            ["--doc", "DOC1", "--doc_change_list_file", str(home.path / "cl.json"), *argv],
            runner=lambda cmd, **kwargs: subprocess.CompletedProcess(cmd, 0, json.dumps(read), ""),
            job_runner=lambda *args, **kwargs: {"output_state": "answered", "answer": {"findings": []}, "result": "r", "cost_usd": 0, "wall_s": 1},
            nn_gdocs_bin=Path("/fake/nn-gdocs"),
            pack_dir=home.path / "packs",
            cold_read_snapshots_dir=home.snapshots,
            rounds_log=home.path / "cold_read_rounds.jsonl",
        )
        assert code == 0
    before = home.snapshot()
    assert "fixes_included" not in before and before["text"] == "Text as read."
    for text in ("Text now.", "Later text."):
        home.docs["DOC1"] = due("changed", text=text)
        for session in dict(reads):
            home.stop("Fixed.", session=session)
        after = home.snapshot()
        assert (after["text"], after["full_read_text"], after["fixes_included"]) == ("Text now.", full_read_text, True)
        assert after["full_read_fingerprint"] == f"v1:{full_read_text}" and ("full_read_session_id" in after) == (full_read_text != "Text now.")
    assert all(after[field] == before[field] for field in ("doc_id", "title", "read_at", "revision_id", "session_id", "readers", "models", "context"))


# Log files


def test_a_block_and_its_ending_are_logged(home):
    home.docs |= {"DOC2": due("changed", revision=None), "DOC3": due("changed_a_little")}
    home.stop(link("DOC1", "DOC2", "DOC3"))
    answer = 'It says "wait".\nOne line\u2028another ' + "x" * 600
    home.stop(answer, active=True)
    home.stop("A later stop of the same turn.", active=True)
    block, ending = home.blocks()
    assert datetime.fromisoformat(block.pop("at")).tzinfo is not None
    assert block == {
        "event": "block",
        "session_id": "s1",
        "agent": AGENT,
        "docs": {"DOC1": "never", "DOC2": "changed", "DOC3": "changed_a_little"},
        "revisions": {"DOC1": "R1", "DOC2": None, "DOC3": "R1"},
    }
    assert (ending["event"], ending["session_id"], ending["agent"], ending["answer"]) == ("ending", "s1", AGENT, answer[:500])
    assert set(ending["docs"]) == {"DOC1", "DOC2", "DOC3"}
    assert (home.logs / "blocks.jsonl").stat().st_mode & 0o777 == 0o600


def test_a_doc_read_after_the_block_is_logged_as_cold_read(home):
    home.save_snapshot("DOC2", session="s0")
    home.stop(link("DOC1", "DOC2"))
    home.save_snapshot("DOC1", read_at=datetime.now(UTC).isoformat())
    home.stop("I read one. The other isn't ready.", active=True)
    assert home.blocks()[1]["docs"] == {"DOC1": "cold_read", "DOC2": "not_read"}


@pytest.mark.parametrize("field", ["read_at", "changed_paragraphs_cold_read_at"])
@pytest.mark.parametrize(("seconds", "logged"), [(0, "cold_read"), (-1, "not_read")])
def test_a_read_at_the_very_time_of_the_block_counts_and_an_earlier_one_does_not(home, field, seconds, logged):
    """Beside a changed_paragraphs_cold_read, the whole read is older."""
    home.stop(link("DOC1"))
    blocked_at = datetime.fromisoformat(home.blocks()[0]["at"])
    home.save_snapshot("DOC1", session="s0", **{field: (blocked_at + timedelta(seconds=seconds)).isoformat()})
    home.stop("It isn't ready.", active=True)
    assert home.blocks()[1]["docs"] == {"DOC1": logged}


def test_only_the_stopped_session_logs_an_ending(home):
    home.stop(link("DOC1"), session="s1")
    home.stop("Another hook stopped me.", session="s2", active=True)
    assert len(home.blocks()) == 1
    home.stop("It isn't ready.", session="s1", active=True)
    assert [(line["event"], line["session_id"]) for line in home.blocks()] == [("block", "s1"), ("ending", "s1")]


def test_a_stop_only_for_a_missing_link_has_its_own_log(listed):
    listed.docs["DOC2"] = due(title="other_page__AA")
    assert listed.stop(link("DOC2"))
    assert listed.stop('It is new. Please open "trial_page" today.')
    listed.stop("[trial_page](URL)", active=True)
    assert [line["event"] for line in listed.blocks()] == ["block"] and listed.calls == [["DOC2"]]
    [reminder] = listed.blocks("link_reminders.jsonl")
    [sentence] = reminder.pop("sentences")
    assert 'Please open "trial_page" today' in sentence and "It is new" not in sentence
    assert datetime.fromisoformat(reminder.pop("at")).tzinfo is not None
    assert reminder == {"session_id": "s1", "agent": AGENT, "docs": {"DOC1": "trial_page"}}
    assert (listed.logs / "link_reminders.jsonl").stat().st_mode & 0o777 == 0o600


def test_it_writes_only_its_logs_its_copy_of_the_titles_and_its_sessions_snapshots(home):
    home.save_snapshot("DOC2", session="s2")
    home.save_titles()
    before = home.tree()
    home.docs["DOC3"] = OSError("Drive is down")
    assert links_in(home.stop(f"{TWO_REQUESTS}\nPlease read [this]({DOC1_URL.replace('DOC1', 'DOC3')})."))
    after = home.tree()
    written = [home.path / name for name in set(after) - set(before)]
    assert {file.parent for file in written} == {home.logs} and len(written) == 4  # the copy's name isn't promised
    assert {"errors.log", "blocks.jsonl", "link_reminders.jsonl"} < {file.name for file in written}
    assert {path: after[path] for path in before} == before


def test_as_claude_code_runs_it_with_only_the_standard_library(home):
    """A real process, without installed packages. A script in the fake home stands in for nn-gdocs."""
    fake = home.path / ".local/share/nn-gdocs-venv/bin/nn-gdocs"
    fake.parent.mkdir(parents=True)
    fake.write_text(f"#!/bin/sh\necho '{json.dumps(due())}'\nexit 1\n", encoding="utf-8")
    fake.chmod(0o755)
    given = json.dumps({"session_id": "s1", "last_assistant_message": link("DOC1"), "stop_hook_active": False, "cwd": "/"})
    env = {"HOME": str(home.path), "PATH": "/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(home.path / "NN-worktrees" / AGENT)}
    done = subprocess.run([sys.executable, "-I", "-S", hook.__file__], check=False, input=given, env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and "DOC1" in json.loads(done.stdout)["reason"]


def test_the_shared_settings_run_this_file_as_a_stop_hook_with_120_seconds():
    """Claude Code reports no error if the file isn't there, so a move would switch the hook off unseen."""
    settings = json.loads((REPO_ROOT / ".claude/settings.json").read_text(encoding="utf-8"))
    runs = [run for group in settings["hooks"]["Stop"] for run in group["hooks"]]
    this_file = str(Path(hook.__file__).resolve())
    assert [run.get("timeout") for run in runs if this_file in shlex.split(run["command"].replace("$CLAUDE_PROJECT_DIR", str(REPO_ROOT)))] == [120]
