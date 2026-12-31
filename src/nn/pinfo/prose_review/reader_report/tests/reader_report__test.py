"""What would spoil the count of a trial, lose a report, send it twice or to the wrong agent, or show a secret (prose_review__contract, section 8)."""

import contextlib
import json
import re
import string
import subprocess
import threading
from collections import Counter
from datetime import datetime, timedelta

import pytest

from nn.common.transcript_read__common import hide_secrets
from nn.pinfo.prose_review.reader_report.reader_report__common import asks_at_park, half_of_session
from nn.pinfo.prose_review.reader_report.tests.reader_report_trial__common import (
    CAR,
    COMMON_PAGE,
    COMMON_TEST,
    END,
    FAILURES,
    GREY_TEST,
    GUIDE,
    GUIDE_ACCOUNT_URL,
    GUIDE_ID,
    GUIDE_URL,
    HYPHEN_OWNER,
    LEADER_PAGE,
    LOW_TEMP,
    NAMING,
    RED_TEST,
    RULES_FILE,
    RUNBOOK,
    SECOND,
    SKILL,
    SKILL_DOC,
    START,
    TOP_TEMP,
    UNLISTED_OWNER,
    UNOWNED,
    WHEEL,
    WHEEL_TEST,
    half_of,
    session_of,
    utc_text,
)

DAY = timedelta(days=1)
PAGE_A, PAGE_B, CODE_A, CODE_B = ("page", "A"), ("page", "B"), ("code", "A"), ("code", "B")

# save


@pytest.mark.parametrize(
    ("where", "kind"),
    [(RUNBOOK, "page"), (GUIDE, "page"), (GUIDE_URL, "page"), (CAR, "code"), (LOW_TEMP, "code")],
    ids=["md file", "title", "URL", "py file", "in a folder temp further down"],
)
def test_a_report_is_kept_in_its_group(trial, where, kind):
    """The log also has an event of another program."""
    first = trial.save(where, half="A")
    trial.log_event("program_failed", values={"status": "1"})
    assert trial.count("saved") == trial.count("distinct") == {(kind, "A"): 1}
    second = trial.save(where, "Another line.", half="B")
    assert trial.count("saved") == {(kind, "A"): 1, (kind, "B"): 1} and sorted(trial.send()) == sorted([first, second])
    [log] = trial.log_folder.iterdir()
    kinds = {json.loads(line)["kind"] for line in log.read_text(encoding="utf-8").splitlines()}
    assert kinds == {"program_failed", "unclear_page" if kind == "page" else "wrong_code"}


@pytest.mark.parametrize(
    ("change", "code"),
    [
        pytest.param({"time": END}, 1, id="the end of the week"),
        pytest.param({"time": START - SECOND}, 1, id="before the week"),
        pytest.param({"settings": None}, 1, id="no settings file"),
        pytest.param({"settings": "no JSON"}, 1, id="broken settings file"),
        pytest.param({"agent": ""}, 1, id="no agent"),
        pytest.param({"session": ""}, 1, id="no session"),
        pytest.param({"agent": "green_manager", "where": RUNBOOK}, 1, id="the reporter owns the page by its header"),
        pytest.param({"agent": "red_manager"}, 1, id="the reporter owns the file by the page above it"),
        pytest.param({"quote": " \n"}, 2, id="a blank quote"),
        pytest.param({"problem": " "}, 2, id="a blank problem"),
        pytest.param({"where": "src/nn/red/no_such_file.py"}, 2, id="no such file"),
        pytest.param({"where": TOP_TEMP}, 2, id="a file in the folder temp at the top of a worktree"),
        pytest.param({"log_works": False}, 2, id="the log can't be written"),
    ],
)
def test_a_report_that_is_not_kept_is_never_saved(trial, change, code):
    trial.time, trial.log_works = change.get("time", START), change.get("log_works", True)
    if "settings" in change:
        trial.settings.unlink()
        if change["settings"]:
            trial.write(trial.settings, change["settings"])
    texts = ["--where", change.get("where", CAR), "--quote", change.get("quote", "It starts."), "--problem", change.get("problem", "It doesn't.")]
    who = {name: change[name] for name in ("agent", "session") if name in change}
    result = trial.run("save", *texts, code=code, state={1: "blocked", 2: "error"}[code], **who)
    assert "id" not in result and trial.count("saved") == {}


SECRET = "ghp" + "_" + string.ascii_letters[10:46]
LONG = "The walrus swims. " * 27  # 486 characters, so the 500th one is inside a secret that follows


@pytest.mark.parametrize(
    ("where", "quote", "problem"),
    [
        pytest.param(CAR, f"The walrus swims. {SECRET} It sleeps.", "It sinks.", id="quote"),
        pytest.param(CAR, "The walrus swims.", f"It sinks. {SECRET} It sleeps.", id="problem"),
        pytest.param(f"Walrus {SECRET} guide", "The walrus swims.", "It sinks.", id="title"),
        pytest.param(CAR, f"{LONG}{SECRET} It sleeps.", "It sinks.", id="across the 500th character of the quote"),
    ],
)
def test_no_part_of_a_secret_is_kept_or_sent(trial, where, quote, problem):
    trial.docs[hide_secrets(where)] = ("1Secret", "sea_manager")
    report = trial.save(where, quote, problem)
    assert trial.send() == [report]
    [(_, message)] = trial.messages
    kept = [path.read_text(encoding="utf-8") for path in trial.home.rglob("*") if path.is_file()]
    parts = [SECRET[start : start + 6] for start in range(len(SECRET) - 5)]
    assert [part for part in parts for text in (*kept, message) if part in text] == []
    assert "The walrus swims." in message and "It sinks." in message
    assert ("It sleeps." in message) == ("It sleeps." in quote + problem and LONG not in quote)


def test_other_commands_lose_nothing_while_send_is_sending(trial):
    """At the second of three messages, another agent saves a report, and an owner decides on one of the first message."""
    ids = [trial.save(CAR), trial.save(RUNBOOK), trial.save(GUIDE, half="B")]
    threads, codes = [], []

    def start(*argv, **who):
        threads.append(threading.Thread(target=lambda: codes.append(trial.call(*argv, **who))))
        threads[-1].start()

    def on_message():
        if len(trial.messages) == 1 and not threads:
            [first] = [one for one in ids if one in trial.messages[0][1]]
            start("save", "--where", WHEEL, "--quote", "A new line.", "--problem", "It is wrong.", session=session_of("B"))
            start("decide", first, "--decision", "mistaken")
            for thread in threads:
                thread.join(1)  # decide may have to wait until send is done

    trial.on_message = on_message
    assert trial.call("send") == 0
    for thread in threads:
        thread.join(30)
    trial.capsys.readouterr()
    assert codes == [0, 0] and len(trial.messages) == 3
    assert trial.count("saved") == {CODE_A: 1, PAGE_A: 1, PAGE_B: 1, CODE_B: 1}
    assert trial.count("sent") == {CODE_A: 1, PAGE_A: 1, PAGE_B: 1}
    assert sum(trial.count("mistaken").values()) == 1 and sum(trial.count("undecided").values()) == 2
    [new] = trial.send()
    assert new not in ids and "A new line." in trial.messages[3][1]


@pytest.mark.parametrize("moment", ["on_lookup", "on_message"], ids=["at the first lookup", "at the first message"])
def test_a_second_send_at_the_same_time_sends_nothing(trial, moment):
    ids = [trial.save(CAR), trial.save(GUIDE)]
    codes, seen = [], []

    def start_another():
        setattr(trial, moment, lambda: None)
        second = threading.Thread(target=lambda: codes.append(trial.call("send")), daemon=True)
        second.start()
        second.join(10)  # if it hasn't ended by then, the first goes on, and the test fails below
        seen.append((list(codes), len(trial.messages), trial.capsys.readouterr().out))

    setattr(trial, moment, start_another)
    code = trial.call("send")
    [(ended, sent_by_then, shown)] = seen
    assert ended == [2] and sent_by_then == 0
    result = json.loads(shown)
    assert result["output_state"] == "error" and result["reasons"]
    assert code == 0 and sorted(json.loads(trial.capsys.readouterr().out)["sent"]) == sorted(ids)
    texts = "".join(text for _, text in trial.messages)
    assert len(trial.messages) == 2 and all(one in texts for one in ids) and trial.send(state="nothing_to_send") == []


# Same reports

QUOTE = "The walrus_tusk is long."


@pytest.mark.parametrize(
    ("reports", "distinct"),
    [
        pytest.param([(CAR, QUOTE), (CAR, "the  walrus_tusk\nis long."), (CAR, r"The WALRUS\_TUSK is long.")], 1, id="spaces, capitals and backslashes"),
        pytest.param([(GUIDE, QUOTE), (GUIDE_ID, QUOTE), (GUIDE_URL, QUOTE), (GUIDE_ACCOUNT_URL, QUOTE)], 1, id="a doc's title, ID and URLs"),
        pytest.param([(CAR, QUOTE), ("car.py", QUOTE), ("../NN-worktrees/blue_manager/" + CAR, QUOTE)], 1, id="three paths of a file"),
        pytest.param([(NAMING, QUOTE), ("naming__AA", QUOTE)], 1, id="an exported page and its doc"),
        pytest.param([(CAR, QUOTE), (CAR, "The walrus_tusk is short.")], 2, id="another quote"),
        pytest.param([(CAR, QUOTE), (WHEEL, QUOTE)], 2, id="another file"),
    ],
)
def test_same_reports_are_sent_as_one(trial, reports, distinct):
    trial.write(f"NN-worktrees/blue_manager/{CAR}", "")
    ids = []
    for where, quote in reports:
        cwd = trial.home / "NN/src/nn/red" if where == "car.py" else trial.home / "NN"
        ids.append(trial.save(where, quote, cwd=cwd))
    assert sorted(trial.send()) == sorted(ids[:distinct])
    assert sum(trial.count("distinct").values()) == distinct and sum(trial.count("saved").values()) == len(reports)


@pytest.mark.parametrize("places", [[".claude/skills/walrus/SKILL.md", SKILL, SKILL_DOC], ["AGENTS.md", "AGENTS"]], ids=["a skill", "AGENTS.md"])
def test_a_report_on_a_file_that_has_its_text_from_a_doc_goes_to_the_owner_of_the_doc(trial, places):
    """No __AA page above these files names an owner."""
    first, *_ = [trial.save(where, cwd=trial.home / "NN") for where in places]
    assert trial.send() == [first] and trial.count("saved") == {PAGE_A: len(places)} and trial.count("distinct") == {PAGE_A: 1}
    assert [owner for owner, _ in trial.messages] == ["sea_manager"]


@pytest.mark.parametrize("later", [GUIDE, GUIDE_URL], ids=["title", "URL"])
def test_a_report_is_not_sent_again_when_the_same_one_comes_later(trial, later):
    first = trial.save(GUIDE)
    assert trial.send() == [first]
    trial.save(later)
    assert trial.send(state="nothing_to_send") == [] and trial.count("distinct") == {PAGE_A: 1} and trial.count("saved") == {PAGE_A: 2}


def test_same_reports_from_both_halves_belong_to_the_first(trial):
    first = trial.save(CAR, half="A")
    trial.save(CAR, half="B")
    assert trial.send() == [first]
    assert trial.count("saved") == {CODE_A: 1, CODE_B: 1} and trial.count("distinct") == trial.count("sent") == {CODE_A: 1}
    [(_, message)] = trial.messages
    assert re.search(r"\b(2|two|twice)\b", message.replace(first, ""), re.IGNORECASE)


@pytest.mark.parametrize(("own", "same"), [(GUIDE, GUIDE), (".claude/skills/walrus/SKILL.md", SKILL)], ids=["a doc", "a skill by its two paths"])
def test_what_send_leaves_out(trial, own, same):
    """The owner of a doc can report on it, because save doesn't know the owner. Its report must not hide the same one from another agent."""
    trial.save(own, half="A", agent="sea_manager", cwd=trial.home / "NN")
    second = trial.save(same, half="B", cwd=trial.home / "NN")
    trial.save("No such guide", half="B")
    assert trial.send() == [second]
    assert trial.count("saved") == {PAGE_A: 1, PAGE_B: 2} and trial.count("left_out") == {PAGE_A: 1, PAGE_B: 1}
    assert trial.count("distinct") == trial.count("sent") == {PAGE_B: 1}


# send


def test_send_takes_five_from_each_group_a_day_up_to_14_and_nothing_twice(trial):
    """Three groups have 20 reports, and one has 1. A dry run comes first and changes nothing."""
    groups = {PAGE_A: (RUNBOOK, 20), PAGE_B: (RUNBOOK, 20), CODE_A: (CAR, 20), CODE_B: (CAR, 1)}
    group_of = {one: group for group, (where, count) in groups.items() for one in trial.save_several(count, where, group[1])}
    planned = trial.run("send", "--dry_run", state="sent")
    assert planned["dry_run"] is True and trial.messages == [] and not trial.reports_file.exists()
    sent = []
    for day, of_each in enumerate((5, 5, 4, 0)):
        trial.time = START + day * DAY + timedelta(hours=1)
        now = trial.send(state="sent" if of_each else "nothing_to_send")
        assert Counter(map(group_of.get, now)) == Counter({PAGE_A: of_each, PAGE_B: of_each, CODE_A: of_each, CODE_B: int(day == 0)})
        trial.time += timedelta(hours=1)
        assert trial.send(state="nothing_to_send") == []
        sent += now
    assert len(sent) == len(set(sent)) == 43 and trial.count("sent") == {PAGE_A: 14, PAGE_B: 14, CODE_A: 14, CODE_B: 1}


def test_a_day_is_one_in_pacific_time(trial):
    """The two times are the same day in UTC, and after the end of the week, in which the reports were saved."""
    trial.save_several(11, CAR)
    trial.time = END.replace(hour=23, minute=30)
    assert len(trial.send()) == 5
    trial.time += timedelta(hours=1)
    assert len(trial.send()) == 5


@pytest.mark.parametrize("failure", [1, *FAILURES.values()], ids=["exit code 1", *FAILURES])
def test_a_message_that_fails_is_sent_by_the_next_run(trial, failure):
    trial.save_several(6, CAR)
    others = trial.save_several(2, RUNBOOK)
    trial.message_failures["red_manager"] = failure
    assert sorted(trial.send(code=2, state="error")) == sorted(others) and trial.count("sent") == {PAGE_A: 2}
    [(_, failed)] = trial.failed_messages
    trial.message_failures.clear()
    trial.messages.clear()
    again = trial.send()
    assert len(again) == 5 and all(one in failed for one in again) and [owner for owner, _ in trial.messages] == ["red_manager"]
    assert trial.send(state="nothing_to_send") == []


def test_what_went_out_before_an_interruption_counts_as_sent(trial):
    ids = [trial.save(CAR), trial.save(RUNBOOK)]

    def on_message():
        if trial.messages:
            raise KeyboardInterrupt

    trial.on_message = on_message
    with contextlib.suppress(KeyboardInterrupt):
        trial.call("send")
    trial.capsys.readouterr()
    trial.on_message = lambda: None
    [(_, text)] = trial.messages
    [gone] = [one for one in ids if one in text]
    assert sum(trial.count("sent").values()) == 1
    assert trial.send() == [one for one in ids if one != gone]


NO_JSON = subprocess.CompletedProcess(["nn-gdocs"], 0, "no JSON", "")
NO_OWNER_GIVEN = {"output_state": "ok", "document_id": GUIDE_ID, "title": GUIDE, "owner": None, "drive_values_error": "Drive is down", "text": ""}


@pytest.mark.parametrize(
    "failure",
    [{"output_state": "error", "reasons": ["Google is down"]}, NO_OWNER_GIVEN, NO_JSON, *FAILURES.values()],
    ids=["error", "Drive didn't give the owner", "no JSON", *FAILURES],
)
def test_a_doc_that_cannot_be_looked_up_waits_for_the_next_run(trial, failure):
    """The next run must not go by an owner that the failed one saved."""
    on_doc, on_file = trial.save(GUIDE, half="B"), trial.save(CAR)
    trial.doc_failures[GUIDE] = failure
    assert trial.send(code=2, state="error") == [on_file] and trial.count("left_out") == {}
    [(_, text)] = trial.messages
    assert on_doc not in text
    trial.doc_failures.clear()
    trial.messages.clear()
    assert trial.send() == [on_doc]
    [(owner, text)] = trial.messages
    assert owner == "sea_manager" and on_doc in text


def check_messages(trial, reports):
    """Each of the reports, given by its owner, place, quote and half, is in the one message to its owner, and in no other."""
    saved = [
        (owner, trial.save(where, quote, f"Problem {number}.", half=half), where, f"Problem {number}.")
        for number, (owner, where, quote, half) in enumerate(reports)
    ]
    assert sorted(trial.send()) == sorted(report for _, report, _, _ in saved) and trial.count("left_out") == {}
    texts = dict(trial.messages)
    assert len(trial.messages) == len(texts) and set(texts) == {owner for owner, *_ in reports}
    for owner, text in texts.items():
        assert {report for _, report, _, _ in saved if report in text} == {report for one, report, _, _ in saved if one == owner}
        assert all(where in text and problem in text for one, _, where, problem in saved if one == owner) and "decide" in text
        assert all(" ".join(quote.split()) in " ".join(text.split()) for one, _, quote, _ in reports if one == owner)


def test_each_owner_gets_one_message_with_its_own_reports(trial):
    trial.docs["Lonely guide"] = ("1Lonely", None)
    reports = [
        ("green_manager", RUNBOOK, "Its header names another agent than the page above.", "A"),
        ("blue_manager", WHEEL, "The nearest of two pages above it counts.", "A"),
        ("sea_manager", GUIDE, "each walrus in its own small pool.", "A"),  # only seven words of the rules
        ("code_review_system_manager", "task_to_pull_request", "keep  each WALRUS in its own small pool.", "B"),  # eight words, and no such doc
        ("code_review_system_manager", RULES_FILE, "raise SystemExit", "A"),
        ("pinfo_manager", "Lonely guide", "A doc without an owner.", "B"),
        ("maintenance_manager", UNOWNED, "The page beside it is above src/nn, so it doesn't count.", "B"),
    ]
    check_messages(trial, reports)


def test_who_gets_a_report_on_a_test_on_common_code_or_with_an_odd_owner(trial):
    """This home has no code_writer_rules_trial.py, whose rules would otherwise be looked at first."""
    (trial.home / "NN" / RULES_FILE).unlink()
    reports = [
        ("maintenance_manager", COMMON_PAGE, "A page of common code.", "A"),
        ("nn-leader", LEADER_PAGE, "Its header says nn_leader.", "B"),
        ("maintenance_manager", HYPHEN_OWNER, "Its header says maintenance-manager.", "B"),
        ("pinfo_manager", UNLISTED_OWNER, "Its header names an agent that nn-agents.json doesn't list.", "A"),
        ("maintenance_test_manager", COMMON_TEST, "A test of common code.", "A"),
        ("red_test_manager", RED_TEST, "The nearest page's agent has a test manager.", "A"),
        ("red_test_manager", WHEEL_TEST, "Only the agent of the next page further up has one.", "B"),
        ("test_systems_manager", GREY_TEST, "No page above gives one.", "B"),
    ]
    check_messages(trial, reports)


# decide and count


def test_decisions_are_counted_also_after_the_week(trial):
    code, page = trial.save_several(6, CAR), trial.save_several(2, RUNBOOK, "B")
    sent = trial.send()
    [first, *_], [unsent] = [one for one in code if one in sent], [one for one in code if one not in sent]
    trial.time = END + DAY
    trial.run("decide", first, page[0], "--decision", "fixed", "--reason", "NN PR 1", state="recorded")
    trial.run("decide", first, "--decision", "mistaken", state="recorded")
    decided = [trial.count(field) for field in ("fixed", "mistaken", "undecided")]
    assert decided == [{PAGE_B: 1}, {CODE_A: 1}, {CODE_A: 4, PAGE_B: 1}]
    assert unsent in " ".join(trial.run("decide", page[1], unsent, "--decision", "mistaken", code=2, state="error")["reasons"])
    with pytest.raises(SystemExit) as stopped:
        trial.call("decide", page[1], "--decision", "fixed")
    assert stopped.value.code == 2 and trial.capsys.readouterr().out == ""
    assert [trial.count(field) for field in ("fixed", "mistaken", "undecided")] == decided


@pytest.mark.parametrize(
    ("file", "content", "commands"),
    [
        pytest.param("reports_file", "no JSON", ["send", "decide", "count"], id="what was sent isn't JSON"),
        pytest.param("agents_file", None, ["send"], id="no list of agents"),
        pytest.param("agents_file", "no JSON", ["send"], id="the list of agents isn't JSON"),
        pytest.param("agents_file", "{}", ["send"], id="the list of agents has no agents"),
    ],
)
def test_a_broken_file_is_an_error_and_stays_and_nothing_is_sent(trial, file, content, commands):
    """When the file is as it was before, the next send sends the reports."""
    ids, path = [trial.save(CAR), trial.save(GUIDE)], getattr(trial, file)

    def text():
        return path.read_text(encoding="utf-8") if path.exists() else None

    def put(new):
        path.unlink(missing_ok=True)
        if new is not None:
            trial.write(path, new)

    good = text()
    put(content)
    for command in commands:
        trial.run(command, *([ids[0], "--decision", "mistaken"] if command == "decide" else []), code=2, state="error")
    assert trial.messages == [] and text() == content
    put(good)
    assert sorted(trial.send()) == sorted(ids)


def test_only_sessions_of_named_agents_that_began_in_the_week_are_counted(trial):
    def add(session, *times, agent="walrus_manager", folder="-home-NN", entrypoint="cli", last=""):
        """A transcript begins with entries without a time."""
        entries = [{"type": "custom-title", "customTitle": "A title"}, *([{"type": "agent-name", "agentName": agent}] if agent else [])]
        entries += [
            {"type": "user", "timestamp": utc_text(time).replace("Z", ".000Z"), "entrypoint": entrypoint, "message": {"content": "Hello"}} for time in times
        ]
        lines = [json.dumps(entry | {"sessionId": session}) for entry in entries]
        name = "agent-1" if "subagents" in folder else session
        trial.write(trial.projects / folder / f"{name}.jsonl", "\n".join([*lines, last]) + "\n")

    a, b = ([session_of(half, number) for number in range(8)] for half in "AB")
    add(a[0], START)
    add(a[1], END - SECOND, END + DAY, last='{"type": "us')
    add(b[0], START + DAY)
    add(a[2], START - SECOND, START + DAY)
    add(a[3], END)
    add(a[4], START + DAY, folder=f"-home-NN/{a[0]}/subagents")
    add(a[5], START + DAY, agent="nn-lifecycle-trial")
    add(a[6], START + DAY, agent="some_other_agent")
    add(a[7], START + DAY, entrypoint="sdk-cli")  # claude -p
    add(b[1], START + DAY, agent="")
    trial.save(CAR, session=a[2])
    assert trial.count("sessions") == {("page", "A"): 2, ("code", "A"): 2, ("page", "B"): 1, ("code", "B"): 1}
    assert trial.count("saved") == {CODE_A: 1}


# asks_at_park

HOUR = timedelta(hours=1)


def week(start, end):
    """The settings with a week that starts and ends so long after now."""
    now = datetime.now().astimezone()
    return json.dumps({"start": (now + start).isoformat(), "end": (now + end).isoformat()}).encode()


@pytest.mark.parametrize(
    ("settings", "half", "asks"),
    [
        pytest.param(lambda: week(-HOUR, HOUR), "B", True, id="in the week, half B"),
        pytest.param(lambda: week(-HOUR, HOUR), "A", False, id="half A"),
        pytest.param(lambda: week(HOUR, 2 * HOUR), "B", False, id="before the start"),
        pytest.param(lambda: week(-HOUR, 0 * HOUR), "B", False, id="at the end"),
        pytest.param(lambda: None, "B", False, id="no file"),
        pytest.param(lambda: "a folder", "B", False, id="a folder"),
        pytest.param(lambda: b"\xff\xfe\x00", "B", False, id="not UTF-8"),
        pytest.param(lambda: b"no JSON", "B", False, id="not JSON"),
        pytest.param(lambda: b"[" + week(-HOUR, HOUR) + b"]", "B", False, id="a list"),
        pytest.param(lambda: week(-HOUR, HOUR).replace(b'"end"', b'"stop"'), "B", False, id="no end"),
        pytest.param(lambda: b'{"start": "soon", ' + week(-HOUR, HOUR).split(b", ")[1], "B", False, id="a start that is no time"),
        pytest.param(lambda: re.sub(rb'[+-]\d\d:\d\d"', b'"', week(-DAY, DAY)), "B", False, id="times without a zone"),
    ],
)
def test_park_asks_only_half_B_during_the_week(tmp_path, settings, half, asks):
    file, content = tmp_path / "trial.json", settings()
    if content == "a folder":
        file.mkdir()
    elif content is not None:
        file.write_bytes(content)
    assert asks_at_park(session_of(half), file) is asks
    assert all(half_of_session(session_of(one, number)) == half_of(session_of(one, number)) == one for one in "AB" for number in range(5))
