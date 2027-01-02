"""The promises in section 18 of agent_systems__contract, with fake terminals."""

import json
import re
import socket
import subprocess
import sys
from datetime import timedelta

import pytest

from nn.agent_systems.named_agents.named_agents_reconnect_and_continue import main
from nn.agent_systems.tests.claude_terminals__common import (
    END_OF_THE_LINE,
    FIRST_ACCOUNT,
    MENU,
    MENU_BELOW_WHAT_READS_LIKE_A_PROMPT,
    MENU_WITH_THE_SIGN,
    NEVER,
    NOW,
    PLUGIN_DETAILS,
    PLUGIN_SEARCH,
    PLUGINS_MENU,
    QUESTION,
    QUESTION_IN_A_NARROW_WINDOW,
    QUESTION_TITLE,
    RECONNECT,
    RENAME,
    SCREEN_ABOVE,
    SCREEN_BELOW,
    SECOND_ACCOUNT,
    THIRD_ACCOUNT,
    agent_wrote,
    answer,
    api_error,
    claude_terminals,
    notification,
    queue_line,
    session_owner,
    type_line_to_go_on,
    user_wrote,
)

HOUR, DAY = 60, 24 * 60  # in minutes, as check takes them
DISCONNECTED = {"bridgeSessionId": None}


@pytest.fixture
def trial():
    with claude_terminals() as machine:
        yield machine


def is_line_to_go_on(text):
    return text.endswith(END_OF_THE_LINE) and "\n" not in text


def assert_got(terminal, *kinds):
    """The session got exactly these, in this order: reconnect, rename, or go_on for a line that a program wrote."""
    commands = {RECONNECT: "reconnect", f"{RENAME} {terminal.name}": "rename"}
    assert [commands.get(text) or ("go_on" if is_line_to_go_on(text) else text) for text in terminal.texts()] == list(kinds)


def test_every_session_gets_what_it_lacks_once(trial):
    disconnected = trial.add("lost", bridgeSessionId=...)
    stopped = trial.add("halted", api_error())
    both = [trial.add("lost_and_halted", api_error(), **DISCONNECTED), trial.add("nn-leader", api_error(), in_config=False, **DISCONNECTED)]
    trial.add("healthy")
    for terminal in trial.terminals:
        terminal.works_on = True
    result = trial.check()
    assert_got(disconnected, "reconnect")
    assert_got(stopped, "go_on")
    for terminal in both:
        assert_got(terminal, "reconnect", "go_on")
    assert sorted(result["reconnected"]) == ["lost", "lost_and_halted", "nn-leader"] and sorted(result["continued"]) == [
        "halted",
        "lost_and_halted",
        "nn-leader",
    ]
    assert (result["output_state"], result["waiting"], trial.claude_runs()) == ("acted", {}, 1)
    sent = trial.sent()
    assert "healthy" not in sent
    for terminal in trial.terminals:
        terminal.change(status="idle")
    assert trial.check(1)["output_state"] == "nothing_to_do" and trial.sent() == sent


def test_other_sessions_are_left_alone(trial):
    lacks = {"records": [api_error()], **DISCONNECTED}
    records = lacks.pop("records")
    trial.add("stranger", *records, in_config=False, **lacks)
    trial.add("agent_b", *records, tmux="elsewhere:@2.%2", **lacks)
    trial.add("mini", *records, in_config=False, tmux="agent_c:@3.%3", entrypoint="sdk-cli", cwd=str(trial.folder / "elsewhere"), **lacks)
    trial.agents.append("agent_c")
    trial.add("agent_d", *records, tmux=..., **lacks)
    trial.add("agent_e", *records, **lacks).listener.close()
    assert trial.check()["output_state"] == "nothing_to_do" and trial.sent() == {} and trial.claude_runs() == 0


def user_starts_to_write(terminal):
    def write():
        terminal.prompt = "h"

    terminal.after_first_look = write


def user_writes_while_claude_answers(terminal):
    """Only a stopped session waits for claude's answer. In the disconnected one, the user has begun before."""
    if terminal.record["bridgeSessionId"] is None:
        terminal.prompt = "Please"
    else:
        terminal.trial.while_claude_answers = lambda: setattr(terminal, "prompt", "h")


OBSTACLES = {  # what keeps the program from typing, and how it goes away
    "waiting": (lambda each: each.change(status="waiting"), lambda each: each.change(status="idle")),
    "a tmux mode": (lambda each: setattr(each, "in_mode", True), lambda each: setattr(each, "in_mode", False)),
    "a text": (lambda each: setattr(each, "prompt", "Please"), lambda each: setattr(each, "prompt", "")),
    "a letter a second later": (user_starts_to_write, lambda each: setattr(each, "prompt", "")),
    "a letter while claude answers": (user_writes_while_claude_answers, lambda each: setattr(each, "prompt", "")),
    "a text in another color": (lambda each: setattr(each, "prompt", "\x1b[38;5;244mPlease\x1b[39m"), lambda each: setattr(each, "prompt", "")),
    "a menu": (lambda each: setattr(each, "menu", MENU), lambda each: setattr(each, "menu", None)),
    "a menu with the prompt's sign": (lambda each: setattr(each, "menu", MENU_WITH_THE_SIGN), lambda each: setattr(each, "menu", None)),
    "a menu below what reads like a prompt": (
        lambda each: setattr(each, "menu", MENU_BELOW_WHAT_READS_LIKE_A_PROMPT),
        lambda each: setattr(each, "menu", None),
    ),
}


@pytest.mark.parametrize(("obstruct", "clear"), OBSTACLES.values(), ids=OBSTACLES)
def test_nothing_is_typed_while_the_user_or_claude_code_needs_the_terminal(trial, obstruct, clear):
    disconnected, stopped = trial.add("lost", **DISCONNECTED), trial.add("halted", api_error())
    for terminal in trial.terminals:
        obstruct(terminal)
    result = trial.check()
    assert trial.sent() == {} and not any(terminal.typed for terminal in trial.terminals) and result["exit_code"] == 0
    if obstruct is not user_starts_to_write:  # the program may ask claude before it looks at the prompt for the last time
        assert trial.claude_runs() == (obstruct is user_writes_while_claude_answers)
    assert result["continued"] == [] and result["waiting"].keys() == {"lost", "halted"} and all(result["waiting"].values())
    assert {terminal.prompt for terminal in trial.terminals} <= {"", "h", "Please", "\x1b[38;5;244mPlease\x1b[39m"}
    if obstruct in (user_starts_to_write, user_writes_while_claude_answers):
        assert stopped.prompt == "h"
    for terminal in trial.terminals:
        clear(terminal)
    trial.check(11)
    assert_got(disconnected, "reconnect")
    assert_got(stopped, "go_on")


def test_a_background_command_and_grey_text_are_no_obstacle(trial):
    disconnected = [trial.add("lost_with_command", status="shell", **DISCONNECTED), trial.add("lost_with_grey", **DISCONNECTED)]
    stopped = [trial.add("halted_with_command", api_error(), status="shell"), trial.add("halted_with_grey", api_error())]
    disconnected[1].placeholder = stopped[1].placeholder = 'Try "fix the tests"'
    trial.check()
    for terminal in disconnected:
        assert_got(terminal, "reconnect")
    for terminal in stopped:
        assert_got(terminal, "go_on")


def test_a_busy_session_gets_the_two_commands_but_no_line(trial):
    lost, halted = trial.add("lost", name="Nice title", status="busy", **DISCONNECTED), trial.add("halted", api_error(), status="busy", **DISCONNECTED)
    result = trial.check()
    assert_got(lost, "reconnect", "rename")
    assert_got(halted, "reconnect")
    assert (sorted(result["reconnected"]), result["renamed"], result["continued"], list(result["waiting"])) == (["halted", "lost"], ["lost"], [], ["halted"])
    assert trial.claude_runs() == 0
    halted.change(status="idle")
    trial.check(11)
    assert_got(halted, "reconnect", "go_on")


def test_a_session_that_just_started_or_connects_by_itself_is_not_reconnected(trial):
    trial.add("young", startedAt=trial.milliseconds(-119), **DISCONNECTED)
    trial.add("older", startedAt=trial.milliseconds(-121), **DISCONNECTED)
    by_itself = trial.add("by_itself", **DISCONNECTED)
    by_itself.after_first_look = by_itself.connect
    assert trial.check()["reconnected"] == ["older"] and trial.sent() == {"older": [RECONNECT]}


def test_a_window_too_small_for_the_prompt_is_enlarged_and_gets_its_size_back(trial):
    """check also sees after each run that every window has its size back."""
    disconnected, stopped = trial.add("lost", **DISCONNECTED), trial.add("halted", api_error())
    trial.add("writes", **DISCONNECTED).prompt = "Please"
    trial.add("asks", **DISCONNECTED).menu = MENU
    for terminal in trial.terminals:
        terminal.is_small = True
    trial.add("wide", **DISCONNECTED)
    just_fits = trial.add("just_fits", api_error())  # the empty prompt fits, but not the two rows of the line to go on
    just_fits.height = 4
    assert just_fits.shows_the_prompt()
    small = {"lost", "halted", "writes", "asks"}

    assert trial.check(dry_run=True)["output_state"] == "would_act" and trial.sent() == {} and set(trial.enlarged) == small
    trial.enlarged.clear()
    result = trial.check(1)
    assert_got(disconnected, "reconnect")
    assert_got(stopped, "go_on")
    assert_got(just_fits, "go_on")
    assert sorted(result["continued"]) == ["halted", "just_fits"]
    assert (result["output_state"], result["waiting"].keys(), set(trial.enlarged)) == ("acted", {"writes", "asks"}, small | {"just_fits"})
    assert trial.sent().keys() == {"lost", "halted", "wide", "just_fits"}

    disconnected.change(bridgeSessionId=None)
    disconnected.connects_after = None
    for minute, output_state in ((12, "acted"), (23, "acted"), (34, "error")):  # the third failed reconnect in a row
        trial.enlarged.clear()
        assert trial.check(minute)["output_state"] == output_state and "lost" in trial.enlarged
    disconnected.connect()

    stopped.change(bridgeSessionId=None)
    trial.failing_tmux_command = "send-keys"
    trial.enlarged.clear()
    assert trial.check(45)["output_state"] == "error" and "halted" in trial.enlarged


# --- a reconnect that fails


def test_a_failed_reconnect_is_tried_again_after_ten_minutes_and_is_an_error_the_third_time(trial):
    first, failing, last = (trial.add(name) for name in ("agent_a", "agent_m", "agent_z"))
    failing.change(bridgeSessionId=None)
    failing.connects_after = None
    result = trial.check()
    [(sent_at, _)] = failing.sent
    assert trial.clock - sent_at <= 17  # up to 15 seconds for the connection, and one to see that the line was sent
    assert (result["output_state"], result["reconnected"], list(result["waiting"])) == ("acted", [], ["agent_m"]) and result["waiting"]["agent_m"]
    trial.check(9)
    assert_got(failing, "reconnect")
    assert trial.check(11)["output_state"] == "acted"
    assert_got(failing, "reconnect", "reconnect")
    for terminal in (first, last):
        terminal.change(bridgeSessionId=None)
    result = trial.check(22)
    assert result["output_state"] == "error" and sorted(result["reconnected"]) == ["agent_a", "agent_z"] and "agent_m" in result["waiting"]
    assert_got(failing, "reconnect", "reconnect", "reconnect")
    assert trial.check(23)["output_state"] == "nothing_to_do"


def test_a_success_sets_the_count_of_failed_reconnects_back(trial):
    terminal = trial.add("lost", **DISCONNECTED)
    for minute, connects_after in ((0, None), (11, None), (22, 0), (33, None)):
        terminal.change(bridgeSessionId=None)
        terminal.connects_after = connects_after
        result = trial.check(minute)
        assert (result["output_state"], result["reconnected"]) == ("acted", [] if connects_after is None else ["lost"])
    assert_got(terminal, *["reconnect"] * 4)


def test_a_session_that_connects_after_14_seconds_is_reconnected(trial):
    trial.add("lost", **DISCONNECTED).connects_after = 14
    result = trial.check()
    assert (result["reconnected"], result["waiting"]) == (["lost"], {})


def test_a_stopped_session_is_told_to_go_on_though_its_reconnect_fails(trial):
    terminal = trial.add("lost_and_halted", api_error(), **DISCONNECTED)
    terminal.connects_after = None
    result = trial.check()
    assert_got(terminal, "reconnect", "go_on")
    assert (result["reconnected"], result["continued"], list(result["waiting"])) == ([], ["lost_and_halted"], ["lost_and_halted"])


# --- the usage limit


def test_only_a_session_whose_own_last_answer_is_the_limit_is_told_to_go_on(trial):
    system = {"type": "system", "subtype": "turn_duration", "isSidechain": False, "durationMs": 5}
    trial.add("answered", api_error(), answer())
    trial.add("subagent_halted", answer(), api_error(isSidechain=True))
    trial.add("server_failed", api_error("server_error"))
    trial.add("talks_about_it", answer('The transcript says "error": "rate_limit".'))
    assert trial.check()["output_state"] == "nothing_to_do" and trial.claude_runs() == 0
    trial.add("notified", api_error(), notification(), system)
    trial.add("subagent_answered", api_error(), answer(isSidechain=True))
    revived = trial.add("revived", api_error(), **DISCONNECTED)
    connect = revived.connect
    revived.connect = lambda: (connect(), revived.write(answer()))  # a message that comes with the connection sets it going again
    result = trial.check(1)
    assert sorted(result["continued"]) == ["notified", "subagent_answered"] and trial.sent().keys() == {"notified", "subagent_answered", "revived"}
    assert_got(revived, "reconnect")
    for terminal in trial.terminals[-3:-1]:
        assert_got(terminal, "go_on")


LIMIT_HOLDS = {"exit 1": (1, None), "hangs": (0, subprocess.TimeoutExpired("claude", 60)), "is missing": (0, FileNotFoundError("claude"))}


@pytest.mark.parametrize(("exit_code", "error"), LIMIT_HOLDS.values(), ids=LIMIT_HOLDS)
def test_while_the_limit_holds_nobody_is_told_to_go_on(trial, exit_code, error):
    disconnected, stopped = trial.add("lost", **DISCONNECTED), trial.add("halted", api_error())
    trial.claude_exit_code, trial.claude_error = exit_code, error
    result = trial.check()
    assert (result["exit_code"], result["reconnected"], result["continued"], trial.claude_runs()) == (0, ["lost"], [], 1)
    assert_got(disconnected, "reconnect")
    trial.claude_exit_code, trial.claude_error = 0, None
    trial.check(4)
    assert stopped.texts() == [] and trial.claude_runs() == 1
    trial.check(6)
    assert_got(stopped, "go_on")
    assert trial.claude_runs() == 2


def test_a_session_is_told_once_for_each_time_it_was_stopped_and_not_twice_in_an_hour(trial):
    once, again = trial.add("halted_once", api_error()), trial.add("halted_again", api_error())
    trial.check()
    again.write(answer("I go on."), api_error())
    trial.check(59)
    assert_got(again, "go_on")
    assert trial.claude_runs() == 1
    trial.check(61)
    assert_got(again, "go_on", "go_on")
    for minute in (2 * HOUR + 2, DAY, 7 * DAY):
        trial.check(minute)
    assert_got(once, "go_on")
    assert_got(again, "go_on", "go_on")


# --- the question to which account the session belongs


def shows_the_question(terminal):
    terminal.ask_which_account()


def shows_the_end_of_the_question(terminal):
    terminal.ask_which_account()
    terminal.menu, terminal.height = QUESTION_IN_A_NARROW_WINDOW, 4


def shows_the_question_while_the_file_says_idle(terminal):
    terminal.ask_which_account()
    terminal.change(status="idle")


def asks_at_the_first_enter(terminal):
    terminal.asks_after = 0


def is_connected_and_asks_at_the_first_enter(terminal):
    terminal.connect()
    terminal.asks_after = 0


def is_connected_and_asks_half_a_second_after_the_first_enter(terminal):
    terminal.connect()
    terminal.asks_after = 0.5


def is_connected_and_asks_before_the_first_enter(terminal):
    terminal.connect()
    terminal.asks_after_typing = 0.25


THE_TITLE_IN_A_MESSAGE = ["● The other agent's screen says:", f"  {QUESTION_TITLE}", "  Only the user may choose.", ""]


def quotes_the_title(terminal):
    terminal.above = [*THE_TITLE_IN_A_MESSAGE, "─" * 80]


def was_answered(terminal):
    terminal.answer_which_account()


def was_answered_in_a_small_window(terminal):
    terminal.answer_which_account()
    terminal.below = [*SCREEN_BELOW, "  2 background commands", "  ctrl+t to hide them"]
    terminal.height = 4


def was_answered_and_shows_the_end_of_a_menu(terminal):
    terminal.answer_which_account()
    terminal.scrolled_out = [*QUESTION, *SCREEN_ABOVE[:4]]
    terminal.menu, terminal.height = MENU, 4
    terminal.change(status="waiting")


def quotes_the_title_and_shows_a_menu(terminal):
    terminal.menu = [*THE_TITLE_IN_A_MESSAGE, *MENU]
    terminal.change(status="waiting")


QUESTIONS = {  # what the terminal does, what it gets, and whether that is the question
    "open": (shows_the_question, [], True),
    "open in a small window": (shows_the_end_of_the_question, [], True),
    "open while the file says idle": (shows_the_question_while_the_file_says_idle, [], True),
    "at the Enter of the reconnect": (asks_at_the_first_enter, ["reconnect"], True),
    "at the Enter of the line to go on": (is_connected_and_asks_at_the_first_enter, ["go_on"], True),
    "half a second after that Enter": (is_connected_and_asks_half_a_second_after_the_first_enter, ["go_on"], True),
    "after the line to go on is typed, before its Enter": (is_connected_and_asks_before_the_first_enter, [], True),
    "only quoted": (quotes_the_title, ["reconnect", "go_on"], False),
    "answered": (was_answered, ["reconnect", "go_on"], False),
    "answered in a small window": (was_answered_in_a_small_window, ["reconnect", "go_on"], False),
    "answered, and now a menu": (was_answered_and_shows_the_end_of_a_menu, [], False),
    "only quoted, and now a menu": (quotes_the_title_and_shows_a_menu, [], False),
}


@pytest.mark.parametrize(("prepare", "gets", "is_the_question"), QUESTIONS.values(), ids=QUESTIONS)
def test_nothing_is_typed_into_the_account_question(trial, prepare, gets, is_the_question):
    """The fake terminal fails the test on any key that comes while the question or a menu is open."""
    asking, stopped = trial.add("asking", api_error(), **DISCONNECTED), trial.add("halted", api_error())
    prepare(asking)
    result = trial.check()
    assert_got(asking, *gets)
    assert_got(stopped, "go_on")
    assert (result["exit_code"], sorted(result["continued"])) == (0, ["asking", "halted"] if "go_on" in gets else ["halted"])
    assert len(trial.alerts) == len(trial.kept_for_nn_leader) == is_the_question
    assert list(result["waiting"]) == (["asking"] if is_the_question or not gets else [])
    if is_the_question:
        assert "account" in result["waiting"]["asking"]
    if asking.record["status"] == "waiting":
        assert trial.enlarged == []
    if gets == ["go_on"]:
        asking.answer_which_account()
        trial.check(61)
        assert_got(asking, "go_on")


NO_ACCOUNT = '{"numStartups": 7}'
CLAUDE_JSON_CANNOT_BE_READ = [
    lambda path: path.unlink(),
    lambda path: path.write_text("{"),
    lambda path: path.write_text(NO_ACCOUNT),
]
EXIT_1, IS_MISSING, HANGS = 1, FileNotFoundError("python"), subprocess.TimeoutExpired("python", 300)
FAILING_COMMANDS = [  # how the alert ends, how the message to nn-leader ends, and whether the question is still open later
    (EXIT_1, 0, True),
    (IS_MISSING, 0, True),
    (HANGS, 0, True),
    (0, EXIT_1, True),
    (EXIT_1, 0, False),
    (0, EXIT_1, False),
]


def test_a_manager_and_nn_leader_are_told_once_for_each_change_of_account(trial):
    def check(minute, *, alerts, on=trial, **options):
        """Runs the program and checks how often the two were told in this run."""
        on.alerts.clear()
        on.kept_for_nn_leader.clear()
        result = on.check(minute, **options)
        assert len(on.alerts) == alerts and on.kept_for_nn_leader == on.alerts and result["exit_code"] == 0
        return result

    asking = [trial.add("agent_a"), trial.add("agent_b")]
    for terminal in asking:
        terminal.ask_which_account()
    check(0, alerts=1)
    for words in ("agent_a", "agent_b", socket.gethostname(), "agent_systems_manager__runbook", "Rescue an Agent After a Change of Account"):
        assert words in trial.alerts[0]
    assert trial.alerts_about == []
    check(1, alerts=0)

    for terminal in asking:
        terminal.answer_which_account()
    trial.sign_in(SECOND_ACCOUNT)
    check(2, alerts=0)
    asking[0].ask_which_account()
    check(3, alerts=1)
    trial.sign_in(FIRST_ACCOUNT)
    check(4, alerts=1)

    for minute, breaking in zip((10, 20, 30), CLAUDE_JSON_CANNOT_BE_READ, strict=True):  # claude is asked at most every 5 minutes
        breaking(trial.paths.claude_json)
        stopped = trial.add(f"halted_{minute}", api_error())
        assert check(minute, alerts=0)["warnings"]
        assert_got(stopped, "go_on")
    trial.sign_in(FIRST_ACCOUNT)
    check(40, alerts=0)

    trial.paths.claude_json.write_text(NO_ACCOUNT)  # the user has signed out, and then signs in to another account
    check(45, alerts=0)
    trial.sign_in(THIRD_ACCOUNT)
    planned = check(50, alerts=0, dry_run=True)
    assert planned["planned_actions"] and (planned["changed"], planned["output_state"]) == (False, "nothing_to_do")
    assert check(51, alerts=1)["output_state"] == "nothing_to_do"

    trial.sign_in(SECOND_ACCOUNT)
    trial.add("nn-leader", in_config=False).ask_which_account()
    trial.paths.config.write_text('{"folder_id": "FOLDER"}')
    assert list(check(60, alerts=0)["waiting"]) == ["nn-leader"]

    about_the_manager = ["--about=agent_systems_manager"]
    for account, manager_is_asked, about in ((SECOND_ACCOUNT, False, about_the_manager), (FIRST_ACCOUNT, False, []), (FIRST_ACCOUNT, True, about_the_manager)):
        with claude_terminals() as machine:
            manager = machine.add("agent_systems_manager", session_owner(account), answer())
            if manager_is_asked:  # although its account is signed in, as after a switch back
                manager.ask_which_account()
            machine.add("agent_a").ask_which_account()
            check(0, alerts=1, on=machine)
            assert machine.alerts_about == about

    for alert_fails, message_fails, is_still_open in FAILING_COMMANDS:
        with claude_terminals() as machine:
            terminal, stopped = machine.add("agent_a"), machine.add("halted", api_error())
            terminal.ask_which_account()
            machine.alert_fails, machine.message_fails = alert_fails, message_fails
            result = machine.check()
            assert result["output_state"] == "error" and result["reasons"]
            assert len(machine.alerts) == 1 and machine.kept_for_nn_leader == machine.alerts
            assert_got(stopped, "go_on")
            machine.check(9)
            assert len(machine.alerts) == len(machine.kept_for_nn_leader) == 1
            if not is_still_open:
                terminal.answer_which_account()
            machine.alert_fails = machine.message_fails = 0
            machine.check(11)
            again = (len(machine.alerts) - 1, len(machine.kept_for_nn_leader) - 1)
            assert again == ((bool(alert_fails), bool(message_fails)) if is_still_open else (0, 0))


# --- typing


@pytest.mark.parametrize("ignored_enters", [1, NEVER], ids=["the first Enter", "every Enter"])
def test_an_enter_that_does_not_send_leaves_nothing_in_the_prompt(trial, ignored_enters):
    disconnected, stopped = trial.add("lost", **DISCONNECTED), trial.add("halted", api_error())
    for terminal in trial.terminals:
        terminal.ignored_enters = ignored_enters
    result = trial.check()  # it also checks that each prompt is empty afterwards
    if ignored_enters == NEVER:
        assert trial.sent() == {} and (result["reconnected"], result["continued"]) == ([], []) and result["waiting"].keys() == {"lost", "halted"}
        for terminal in trial.terminals:
            terminal.ignored_enters = 0
        result = trial.check(11)
    assert (result["reconnected"], result["continued"], result["waiting"]) == (["lost"], ["halted"], {})
    assert_got(disconnected, "reconnect")
    assert_got(stopped, "go_on")
    assert stopped.texts() == stopped.typed[-1:]


# --- a session with another name


def test_a_session_with_another_name_gets_its_agents_name_back():
    def check(machine, minute=None, **options):
        """Runs the program, and returns its result and what this run typed."""
        before = [len(terminal.sent) for terminal in machine.terminals]
        result = machine.check(minute, **options)
        return result, [terminal.texts()[number:] for terminal, number in zip(machine.terminals, before, strict=True)]

    ways = [  # NAME, what its session is called, and the folder in which it runs, from NAME's worktree
        ("trial", "Trial", "/elsewhere"),
        ("tri_al", "tri al", "/elsewhere"),
        ("trial", "Nice title", ""),
        ("trial", "Nice title", "src/nn"),
        ("nn-leader", "Nice title", ""),
    ]
    for name, title, folder in ways:
        with claude_terminals() as machine:
            session = machine.add(name, in_config=name != "nn-leader", name=title)
            session.change(cwd=str(session.worktree / folder))
            result, typed = check(machine)
            assert typed == [[f"/rename {name}"]] and session.record["name"] == name, (name, title, folder)
            assert (result["renamed"], result["changed"], result["output_state"], result["waiting"]) == ([name], True, "acted", {})
            assert check(machine, 1)[1] == [[]]

    for connects_after, gets in ((0, ["reconnect", "rename"]), (None, ["reconnect"])):
        with claude_terminals() as machine:
            session = machine.add("trial", name="Nice title", **DISCONNECTED)
            session.connects_after = connects_after
            result = machine.check()
            assert_got(session, *gets)
            assert result["renamed"] == (["trial"] if "rename" in gets else [])

    headless = {"name": "trial-3f", "entrypoint": "sdk-cli"}  # its tmux session and its folder are those of trial, which started it
    for sessions in ([("nn-leader", {"name": "NN-leader"})], [("trial", headless)], [("trial", headless), ("trial", {})], [("trial", {}), ("trial", headless)]):
        with claude_terminals() as machine:
            for name, fields in sessions:
                machine.add(name, in_config=name != "nn-leader", **fields)
            result, typed = check(machine)
            assert not any(typed) and (result["output_state"], result["renamed"], result["waiting"]) == ("nothing_to_do", [], {})

    with claude_terminals() as machine:
        session = machine.add("trial", name="Nice title")
        session.prompt = "Please"
        result, typed = check(machine)
        assert typed == [[]] and session.typed == [] and list(result["waiting"]) == ["trial"] and result["renamed"] == []
        session.prompt = ""
        result, typed = check(machine, 11, dry_run=True)
        assert typed == [[]] and session.typed == [] and any("trial" in str(action) for action in result["planned_actions"])

    older, newer = {"startedAt": 1_795_000_000_000}, {"startedAt": 1_795_000_100_000}
    pairs = [
        ([{"name": "trial", **older}, {"name": "Nice title", **newer}], [[], []]),
        ([{"name": "Nice title", **older}, {"name": "Another title", **newer}], [[], ["/rename trial"]]),
        ([{"name": "Another title", **newer}, {"name": "Nice title", **older}], [["/rename trial"], []]),
    ]
    for sessions, expected in pairs:
        with claude_terminals() as machine:
            for fields in sessions:
                machine.add("trial", **fields)
            assert check(machine)[1] == expected, sessions

    with claude_terminals() as machine:
        session = machine.add("trial", name="Nice title")
        session.is_renamed_after = None
        result, typed = check(machine)
        assert typed == [["/rename trial"]] and list(result["waiting"]) == ["trial"] and result["exit_code"] == 0
        assert check(machine, 9)[1] == [[]]
        assert check(machine, 11)[1] == [["/rename trial"]]


# --- the line that asks to park after a reconnect


def ago(seconds):
    return NOW - timedelta(seconds=seconds)


AN_HOUR_QUIET = [session_owner(FIRST_ACCOUNT), user_wrote(ago(3_601)), agent_wrote(ago(1_800)), answer()]


def user_writes_after_the_reconnect(terminal):
    connect = terminal.connect
    terminal.connect = lambda: (connect(), setattr(terminal, "prompt", "Please"))


def something_happens_before_the_line_is_typed(event):
    """A second after the program first looks at the screen of a session that it has just reconnected."""

    def prepare(terminal):
        connect = terminal.connect
        terminal.connect = lambda: (connect(), setattr(terminal, "after_first_look", lambda: event(terminal)))

    return prepare


NOT_ASKED = {  # NAME, the records of its transcript, what else is different, and what it gets
    "nn-leader": ("nn-leader", AN_HOUR_QUIET, None, ["reconnect"]),
    "a coder": ("trial_coder", AN_HOUR_QUIET, None, ["reconnect"]),
    "a test_coder": ("trial_test_coder", AN_HOUR_QUIET, None, ["reconnect"]),
    "a second coder": ("trial_coder_2", AN_HOUR_QUIET, None, ["reconnect"]),
    "a background command": ("trial_manager", AN_HOUR_QUIET, lambda each: each.change(status="shell"), ["reconnect"]),
    "a turn that goes on": ("trial_manager", AN_HOUR_QUIET, lambda each: each.change(status="busy"), ["reconnect"]),
    "the usage limit": ("trial_manager", [*AN_HOUR_QUIET[:-1], api_error()], None, ["reconnect", "go_on"]),
    "it closes": ("trial_manager", AN_HOUR_QUIET, lambda each: each.trial.parks.add("trial_manager-park"), ["reconnect"]),
    "it waits to park": ("trial_manager", AN_HOUR_QUIET, lambda each: each.trial.parks.add("trial_manager-quiet-park"), ["reconnect"]),
    "it parks by itself": ("trial_manager", AN_HOUR_QUIET, lambda each: each.trial.parks.add("trial_manager-automatic-park"), ["reconnect"]),
    "tmux can't say whether it parks": (
        "trial_manager",
        AN_HOUR_QUIET,
        lambda each: setattr(each.trial, "park_look_up_error", subprocess.TimeoutExpired("tmux", 10)),
        ["reconnect"],
    ),
    "another account": ("trial_manager", [session_owner(SECOND_ACCOUNT), *AN_HOUR_QUIET[1:]], None, ["reconnect"]),
    "no owner": ("trial_manager", AN_HOUR_QUIET[1:], None, ["reconnect"]),
    "no transcript": ("trial_manager", AN_HOUR_QUIET, lambda each: each.transcript.unlink(), ["reconnect"]),
    "no account": ("trial_manager", AN_HOUR_QUIET, lambda each: each.trial.paths.claude_json.write_text("{"), ["reconnect"]),
    "the user writes": ("trial_manager", AN_HOUR_QUIET, user_writes_after_the_reconnect, ["reconnect"]),
    "the user has just sent a message": (
        "trial_manager",
        AN_HOUR_QUIET,
        something_happens_before_the_line_is_typed(lambda each: each.write(user_wrote(NOW + timedelta(seconds=each.trial.clock)))),
        ["reconnect"],
    ),
    "the user has just signed in to another account": (
        "trial_manager",
        AN_HOUR_QUIET,
        something_happens_before_the_line_is_typed(lambda each: each.trial.sign_in(SECOND_ACCOUNT)),
        ["reconnect"],
    ),
    "the user wrote within the hour": (
        "trial_manager",
        [AN_HOUR_QUIET[0], user_wrote(ago(3_599)), *AN_HOUR_QUIET[2:]],
        None,
        ["reconnect"],
    ),
    "the user wrote last": ("trial_manager", [AN_HOUR_QUIET[0], agent_wrote(ago(4 * 3_600)), user_wrote(ago(3 * 3_600)), answer()], None, ["reconnect"]),
    "the reconnect fails": ("trial_manager", AN_HOUR_QUIET, lambda each: setattr(each, "connects_after", None), ["reconnect"]),
    "it was connected": ("trial_manager", AN_HOUR_QUIET, lambda each: each.connect(), []),
}


def test_an_idle_agent_is_asked_to_park_after_a_reconnect():
    """assert_got calls the line that asks to park go_on too, because its wording isn't promised. That it speaks of parking tells the two apart."""
    assert "park" not in type_line_to_go_on()
    for fields, gets in (({}, ["reconnect", "go_on"]), ({"name": "Nice title"}, ["reconnect", "rename", "go_on"])):
        with claude_terminals() as machine:
            session = machine.add("trial_manager", *AN_HOUR_QUIET, **fields, **DISCONNECTED)
            planned = machine.check(dry_run=True)
            assert session.typed == [] and any("trial_manager" in str(action) for action in planned["planned_actions"])
            result = machine.check()
            assert_got(session, *gets)
            assert "park" in session.texts()[-1]
            assert (result["asked_to_park"], result["continued"], result["reconnected"]) == (["trial_manager"], [], ["trial_manager"])
            assert machine.check(1)["asked_to_park"] == [] and len(session.sent) == len(gets)

    for case, (name, records, prepare, gets) in NOT_ASKED.items():
        with claude_terminals() as machine:
            session = machine.add(name, *records, in_config=name != "nn-leader", **DISCONNECTED)
            if prepare:
                prepare(session)
            result = machine.check()
            assert_got(session, *gets)
            assert result["asked_to_park"] == [], case
            assert result["reconnected"] == ([name] if case not in ("the reconnect fails", "it was connected") else []), case
            assert result["continued"] == ([name] if case == "the usage limit" else []), case
            assert session.prompt == ("Please" if case == "the user writes" else ""), case
            if case in ("a background command", "a turn that goes on", "the user writes"):
                session.prompt = ""
                session.change(status="idle")
                assert machine.check(11)["asked_to_park"] == [] and len(session.sent) == len(gets), case


# --- a session whose ID isn't the one in its agent's session record

OLD_RECORD = {"session_id": "11111111-2222-4333-8444-555555555555", "resumed_at": 1_795_000_000.0}
CORRECTED = {  # NAME, and what else is different
    "an idle session": ("trial_manager", None),
    "a busy one": ("trial_manager", lambda each: each.change(status="busy")),
    "one that asks something": ("trial_manager", lambda each: (each.change(status="waiting"), setattr(each, "menu", MENU))),
    "one in which the user is writing": ("trial_manager", lambda each: setattr(each, "prompt", "Please")),
    "one that started two minutes ago": ("trial_manager", lambda each: each.change(startedAt=each.trial.milliseconds(-121))),
    "nn-leader": ("nn-leader", None),
    "a coder that had parked": ("trial_coder", lambda each: each.write_session_record(**OLD_RECORD, parked=True)),
    "one that waits to park": ("trial_manager", lambda each: each.trial.parks.add("trial_manager-quiet-park")),
    "one that parks by itself": ("trial_coder", lambda each: each.trial.parks.add("trial_coder-automatic-park")),
}
LEFT_ALONE = {
    "the same ID": lambda each: each.write_session_record(session_id=each.session_id, resumed_at=1_795_000_000.0),
    "no record": lambda each: each.session_record.unlink(),
    "a record that isn't JSON": lambda each: each.session_record.write_text("{"),
    "a young session": lambda each: each.change(startedAt=each.trial.milliseconds(-119)),
    "a headless session": lambda each: each.change(entrypoint="sdk-cli"),
    "a session outside tmux": lambda each: each.change(tmux=...),
    "it closes": lambda each: each.trial.parks.add("trial_manager-park"),
    "tmux can't say whether it closes": lambda each: setattr(each.trial, "park_look_up_error", subprocess.TimeoutExpired("tmux", 10)),
}


def test_the_session_record_gets_the_id_of_the_live_session():
    for case, (name, prepare) in CORRECTED.items():
        with claude_terminals() as machine:
            session = machine.add(name, in_config=name != "nn-leader")
            session.write_session_record(**OLD_RECORD)
            if prepare:
                prepare(session)
            planned = machine.check(dry_run=True)
            assert (planned["output_state"], planned["changed"]) == ("would_act", True) and any(name in str(each) for each in planned["planned_actions"]), case
            result = machine.check()
            assert (result["session_ids_corrected"], result["output_state"]) == ([name], "acted"), case
            assert json.loads(session.session_record.read_text()) == {"session_id": session.session_id, "resumed_at": None}, case
            assert session.typed == [] and machine.check(1)["session_ids_corrected"] == [], case

    for case, prepare in LEFT_ALONE.items():
        with claude_terminals() as machine:
            session = machine.add("trial_manager")
            session.write_session_record(**OLD_RECORD)
            prepare(session)
            result = machine.check()  # it also sees that no record has changed
            assert (result["session_ids_corrected"], result["changed"], session.typed) == ([], False, []), case

    with claude_terminals() as machine:  # as on 2026-12-31: the user went on in a copy of the session, which then was busy for hours
        session = machine.add("trial_manager", name="Nice title", status="busy", **DISCONNECTED)
        session.write_session_record(**OLD_RECORD)
        result = machine.check()
        assert_got(session, "reconnect", "rename")
        assert result["reconnected"] == result["renamed"] == result["session_ids_corrected"] == ["trial_manager"] and result["waiting"] == {}


# --- a menu that somebody left open


def leave_a_menu_open(terminal, seconds=601):
    terminal.menu = PLUGINS_MENU
    terminal.change(status="waiting", waitingFor="dialog open", statusUpdatedAt=terminal.trial.milliseconds(-seconds))


def open_another_menu_during_the_run(terminal):
    """The old menu is closed and a new one opened, so only the session's file tells the two apart."""
    terminal.is_small = True
    terminal.after_enlarging = lambda: leave_a_menu_open(terminal, 0)


A_MESSAGE_WAITS = [answer(), queue_line("enqueue", ago(601))]
MENU_STAYS_OPEN = {  # the records of its transcript, what else is different, and whether waiting names the session
    "a permission prompt": (A_MESSAGE_WAITS, lambda each: each.change(waitingFor="permission prompt"), None),
    "a question below the words of a menu": (A_MESSAGE_WAITS, lambda each: setattr(each, "menu", [*PLUGINS_MENU, *MENU]), True),
    "the account question": (A_MESSAGE_WAITS, lambda each: setattr(each, "menu", QUESTION), True),
    "a tmux mode": (A_MESSAGE_WAITS, lambda each: setattr(each, "in_mode", True), True),
    "a menu opened less than 10 minutes ago": (A_MESSAGE_WAITS, lambda each: leave_a_menu_open(each, 599), None),
    "another menu, opened while the program looks": (A_MESSAGE_WAITS, open_another_menu_during_the_run, None),
    "no message": ([answer()], None, None),
    "a message that came less than 10 minutes ago": ([answer(), queue_line("enqueue", ago(599))], None, None),
    "a message that was taken out": ([*A_MESSAGE_WAITS, queue_line("dequeue", ago(600))], None, None),
    "two messages, and a later line that took one out": ([*A_MESSAGE_WAITS, A_MESSAGE_WAITS[1], queue_line("dequeue", ago(600))], None, None),
    "a message that was removed": ([*A_MESSAGE_WAITS, queue_line("remove", ago(600))], None, None),
}


def test_only_a_forgotten_menu_that_holds_up_a_message_is_closed():
    """The fake terminal also fails the test on an Escape anywhere but in the menu."""
    for name, menu, is_small in (
        ("trial_manager", PLUGINS_MENU, False),
        ("trial_manager", PLUGIN_DETAILS, False),
        ("nn-leader", PLUGIN_SEARCH, False),
        ("nn-leader", PLUGINS_MENU, True),
    ):
        with claude_terminals() as machine:
            session = machine.add(name, *A_MESSAGE_WAITS, queue_line("enqueue", ago(5)), in_config=name != "nn-leader")
            leave_a_menu_open(session)
            session.menu, session.is_small = menu, is_small
            planned = machine.check(dry_run=True)
            assert (session.escapes, planned["menus_closed"], planned["output_state"]) == (0, [], "would_act") and any(
                name in str(action) for action in planned["planned_actions"]
            )
            result = machine.check()
            assert (session.escapes, session.typed, result["menus_closed"], result["output_state"]) == (1, [], [name], "acted")
            escapes = 2 if menu is PLUGIN_DETAILS else 1  # the first one only goes back to the list, and the next run presses again
            assert machine.check(1)["menus_closed"] == [name] * (escapes - 1) and session.escapes == escapes
            assert machine.check(2)["menus_closed"] == [] and session.escapes == escapes and session.menu is None

    for case, (records, prepare, is_named) in MENU_STAYS_OPEN.items():
        with claude_terminals() as machine:
            session = machine.add("trial_manager", *records)
            leave_a_menu_open(session)
            if prepare:
                prepare(session)
            result = machine.check()
            assert (session.escapes, session.typed, result["menus_closed"], result["changed"]) == (0, [], [], False), case
            assert not is_named or list(result["waiting"]) == ["trial_manager"], case

    reasons = []  # in a session that has to be reconnected too, a later step finds a reason of its own not to type
    for fields in ({}, DISCONNECTED):
        with claude_terminals() as machine:
            session = machine.add("trial_manager", *A_MESSAGE_WAITS, **fields)
            leave_a_menu_open(session)
            session.in_mode = True
            reasons.append(machine.check()["waiting"]["trial_manager"])
    assert reasons[0] == reasons[1]


# --- failures, a dry run, two runs at once, and the command


def test_a_transcript_that_cannot_be_read_is_a_warning_and_the_others_go_on(trial):
    trial.add("without_transcript").transcript.unlink()
    trial.add("with_bytes").transcript.write_bytes(b"\xff\xfe\x00\x81\n")
    stopped = trial.add("halted", api_error())
    result = trial.check()
    warnings = "\n".join(result["warnings"])
    assert "without_transcript" in warnings and "with_bytes" in warnings and result["exit_code"] == 0
    assert_got(stopped, "go_on")


CANNOT_READ = {
    "no config": lambda paths: paths.config.unlink(),
    "a config that isn't JSON": lambda paths: paths.config.write_text("{"),
    "a list of agents": lambda paths: paths.config.write_text('{"folder_id": "FOLDER", "agents": ["lost", "halted"]}'),
    "no sessions folder": lambda paths: paths.sessions_folder.rename(paths.sessions_folder.with_name("moved")),
}


@pytest.mark.parametrize("breaking", CANNOT_READ.values(), ids=CANNOT_READ)
def test_without_the_config_or_the_sessions_the_run_is_an_error_and_types_nothing(trial, breaking):
    trial.add("lost", **DISCONNECTED)
    trial.add("halted", api_error())
    breaking(trial.paths)
    assert trial.check()["output_state"] == "error" and trial.sent() == {}


def test_a_config_without_agents_still_leaves_nn_leader(trial):
    trial.add("nn-leader", in_config=False, **DISCONNECTED)
    trial.paths.config.write_text('{"folder_id": "FOLDER"}')
    assert trial.check()["reconnected"] == ["nn-leader"]


TMUX_FAILS = {"exit 1": (1, None), "hangs": (0, subprocess.TimeoutExpired("tmux", 10)), "is missing": (0, FileNotFoundError("tmux"))}


@pytest.mark.parametrize(("exit_code", "error"), TMUX_FAILS.values(), ids=TMUX_FAILS)
def test_a_tmux_that_fails_is_an_error(trial, exit_code, error):
    trial.add("lost", **DISCONNECTED)
    trial.tmux_exit_code, trial.tmux_error = exit_code, error
    assert trial.check()["output_state"] == "error"


def test_a_dry_run_names_what_a_real_run_does_and_changes_nothing(trial):
    trial.add("lost", **DISCONNECTED)
    trial.add("halted", api_error())
    trial.add("writes", **DISCONNECTED).prompt = "Please"
    result = trial.check(dry_run=True)
    planned = {name: [action for action in result["planned_actions"] if name in str(action)] for name in ("lost", "halted", "writes")}
    assert (result["output_state"], [len(actions) for actions in planned.values()]) == ("would_act", [1, 1, 0])
    assert re.search(r"\blimit\b", str(planned["halted"])) and not re.search(r"\blimit\b", str(planned["lost"]))
    assert trial.sent() == {} and trial.claude_runs() == 0 and not any("send-keys" in command for command in trial.commands)
    assert [path for path in trial.paths.state_folder.rglob("*") if path.is_file()] == []
    trial.check(1)
    assert trial.sent().keys() == {"lost", "halted"}
    assert trial.check(2, dry_run=True)["output_state"] == "nothing_to_do"


A_SECOND_RUN = """
import json, subprocess, sys
from datetime import datetime
from pathlib import Path
from nn.agent_systems.named_agents import named_agents_reconnect_and_continue as program

commands = []

def run(command, **options):
    commands.append(command)
    screen = "0\\n" if "display-message" in command else "\\u2500" * 80 + "\\n\\x1b[39m\\u276f\\u00a0\\n"
    return subprocess.CompletedProcess(command, 0, screen, "")

now, *paths = sys.argv[1:]
fields = dict(zip(("config", "sessions_folder", "claude_projects_folder", "worktrees_folder", "claude_json", "state_folder", "agents_state_folder"), map(Path, paths)))
result = program.run_named_agents_reconnect_and_continue(
    program.NamedAgentsReconnectAndContinuePaths(**fields), datetime.fromisoformat(now), run=run, sleep=lambda seconds: None
)
print(json.dumps({"result": result, "commands": commands}))
"""


def test_a_second_run_at_the_same_time_does_nothing(trial):
    """The second run is a process of its own, with fakes of its own, so it can reach no real terminal."""
    disconnected, stopped = trial.add("lost", **DISCONNECTED), trial.add("halted", api_error())
    second = []

    def run_again():
        fields = ("config", "sessions_folder", "claude_projects_folder", "worktrees_folder", "claude_json", "state_folder", "agents_state_folder")
        paths = [getattr(trial.paths, field) for field in fields]
        arguments = [sys.executable, "-c", A_SECOND_RUN, NOW.isoformat(), *map(str, paths)]
        second.append(subprocess.run(arguments, capture_output=True, text=True, timeout=60, check=False))

    trial.after(0.1, run_again)  # in the first sleep of the first run
    trial.check()
    [process] = second
    assert process.returncode == 0, process.stderr[-300:]
    output = json.loads(process.stdout)
    assert not any("send-keys" in command or "claude" in command[0] for command in output["commands"])
    result = output["result"]
    assert (result["output_state"], result["changed"], result["exit_code"]) == ("nothing_to_do", False, 0) and result["warnings"]
    assert_got(disconnected, "reconnect")
    assert_got(stopped, "go_on")


def test_the_command_prints_one_json_object(trial, capsys):
    terminal = trial.add("lost", **DISCONNECTED)

    def run_command(*arguments):
        code = main(list(arguments), paths=trial.paths, run=trial.run, sleep=trial.sleep)
        output = json.loads(capsys.readouterr().out)
        assert "exit_code" not in output and trial.violations == []
        return code, output["output_state"]

    assert run_command("--dry-run") == (0, "would_act") and terminal.typed == []
    assert run_command() == (0, "acted")
    assert_got(terminal, "reconnect")
    assert terminal.record["bridgeSessionId"]
