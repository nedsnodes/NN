"""Tests of agent_eval_run, written from section 6 of test_systems__contract. claude is always a fake."""

from __future__ import annotations

import hashlib
import itertools
import json
import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from nn.test_systems.agent_eval_run.agent_eval_run import AgentEvalPaths, main

MODEL = "claude-haiku-5-5"
JUDGE_MODEL = "claude-sonnet-5-6"
RULE = "RIGHT-IF-RULE: it says yes"
YES = '{"output_state": "yes"}'
NO = '{"output_state": "no"}'
NOW = 1_800_000_000.0
DAY = 24 * 60 * 60
SYSTEM_TEXT = "SYSTEM-TEXT Always say yes. Be short."


def _reply(answer: str, cost: float | None = 0.01, **more) -> subprocess.CompletedProcess:
    body = {"result": answer, "is_error": False, **({} if cost is None else {"total_cost_usd": cost}), **more}
    return subprocess.CompletedProcess(["claude"], 0, json.dumps(body), "")


def _judge_reply(verdict: str, cost: float = 0.01) -> subprocess.CompletedProcess:
    return _reply(json.dumps({"output_state": verdict, "reason": "because"}), cost)


class Call:
    """What one claude call was given. The system prompt file is read during the call."""

    def __init__(self, command, kwargs):
        self.command = [str(part) for part in command]
        self.stdin = kwargs["input"]
        self.timeout = kwargs.get("timeout")
        self.model = self.after("--model")
        self.system = Path(self.after("--system-prompt-file")).read_text(encoding="utf-8") if "--system-prompt-file" in self.command else ""

    def after(self, option: str) -> str:
        return self.command[self.command.index(option) + 1]


class FakeClaude:
    """answers gives the first model's replies in turn, the last one again and again. An exception is raised."""

    def __init__(self, *answers, judge=None, on_call: Callable[[Call], object] | None = None):
        self.answers = list(answers) or [_reply(YES)]
        self.judge = judge or _judge_reply("right")
        self.on_call = on_call
        self.calls: list[Call] = []
        self.judge_calls: list[Call] = []
        self.lock = threading.Lock()

    def __call__(self, command, **kwargs):
        call = Call(command, kwargs)
        with self.lock:
            if RULE in call.stdin:
                self.judge_calls.append(call)
                reply = self.judge
            else:
                self.calls.append(call)
                reply = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if self.on_call and RULE not in call.stdin:
            reply = self.on_call(call) or reply
        if isinstance(reply, Exception):
            raise reply
        return reply


class Folder:
    """A root with a setup, its system prompt and a cases file, and the folders that main writes to."""

    def __init__(self, tmp_path: Path):
        self.root = tmp_path / "root"
        self.root.mkdir()
        self.paths = AgentEvalPaths(results_folder=tmp_path / "results", spend_folder=tmp_path / "spend")
        self.write("system.md", SYSTEM_TEXT)
        self.write("extra.md", "EXTRA-TEXT one.")
        self.setup()
        self.cases_file = str(self.root / "trial__agent_eval.json")

    def write(self, name: str, text: str) -> None:
        (self.root / name).write_text(text, encoding="utf-8")

    def setup(self, **changes) -> None:
        self.write("setup.json", json.dumps({"kind": "trial", "model": MODEL, "files": ["system.md"], "tools": [], "timeout_s": 77, **changes}))

    def cases(self, *cases: dict, **changes) -> None:
        self.write("trial__agent_eval.json", json.dumps({"setup": "setup.json", "cases": list(cases), **changes}))

    def contents(self) -> dict[str, bytes]:
        return {str(path): path.read_bytes() for path in self.root.rglob("*") if path.is_file()}

    def lines(self) -> list[dict]:
        return [json.loads(line) for line in (self.paths.results_folder / "agent_eval.jsonl").read_text(encoding="utf-8").splitlines()]


@pytest.fixture
def folder(tmp_path: Path) -> Folder:
    return Folder(tmp_path)


@pytest.fixture
def start(folder: Folder, capsys):
    def _start(fake, *options: str, now: float = NOW) -> tuple[int, dict]:
        code = main([folder.cases_file, *options], paths=folder.paths, root=folder.root, run=fake, clock=lambda: now)
        captured = capsys.readouterr()
        out = json.loads(captured.out)
        assert isinstance(out["reasons"], list) or out["output_state"] == "planned", out
        if code:
            assert len(captured.err.strip().splitlines()) == 1 and "Traceback" not in captured.err, captured.err
        return code, out

    return _start


def _case(name: str = "a", **changes) -> dict:
    return {"name": name, "brief": f"BRIEF-{name}", "right_if": {"output_state": "yes"}, **changes}


def _edit(file: str = "system.md", text: str = "Always say yes.", replace_with: str = "Always say no.") -> dict:
    return {"file": file, "text": text, "replace_with": replace_with}


def _rule_out(file: str = "system.md", text: str = "Always say yes.") -> dict:
    return {"file": file, "text": text}


def _assert_error_without_a_call(folder: Folder, start, *options: str) -> dict:
    fake, recorded = FakeClaude(), folder.paths.results_folder / "agent_eval.jsonl"
    before = recorded.read_bytes() if recorded.exists() else b""
    code, out = start(fake, *options)
    assert (recorded.read_bytes() if recorded.exists() else b"") == before, "an error adds no line"
    assert (code, out["output_state"]) == (2, "error"), out
    assert out["reasons"] and not fake.calls and not fake.judge_calls, out
    return out


# --- Arguments


BAD_OPTIONS = [
    ["--unknown"],
    *(["--runs", value] for value in ("many", "0", "-1", "2.5")),
    *(["--max_usd", value] for value in ("much", "0", "-1", "nan", "inf")),
]


@pytest.mark.parametrize("options", [None, *BAD_OPTIONS], ids=["no cases file", *(" ".join(options) for options in BAD_OPTIONS)])
def test_a_bad_argument_exits_2_with_usage_on_stderr_only(folder, capsys, options) -> None:
    folder.cases(_case())
    fake = FakeClaude()
    with pytest.raises(SystemExit) as stop:
        main([] if options is None else [folder.cases_file, *options], paths=folder.paths, root=folder.root, run=fake)
    captured = capsys.readouterr()
    assert stop.value.code == 2 and captured.out == "" and "usage" in captured.err.lower() and not fake.calls


def test_help_exits_0(folder, capsys) -> None:
    with pytest.raises(SystemExit) as stop:
        main(["--help"], paths=folder.paths, root=folder.root, run=FakeClaude())
    assert stop.value.code == 0 and capsys.readouterr().out


# --- What the model is given


def test_the_model_gets_the_setups_model_files_and_time_limit(folder, start) -> None:
    folder.setup(files=["system.md", "extra.md"])
    folder.cases(_case())
    fake = FakeClaude()
    code, out = start(fake, "--runs", "1")
    assert (code, out["output_state"], out.get("model")) == (0, "pass", MODEL), out
    (call,) = fake.calls
    assert call.command[0] == "claude" and "-p" in call.command
    assert call.model == MODEL and call.timeout == 77
    assert 0 <= call.system.index(SYSTEM_TEXT) < call.system.index("EXTRA-TEXT one.")


def test_brief_files_go_before_the_brief_in_order(folder, start) -> None:
    folder.write("second.md", "SECOND-TEXT")
    folder.write("brief.md", "BRIEF-FROM-FILE")
    folder.cases(_case("a"), {"name": "b", "brief_file": "brief.md", "right_if": {"output_state": "yes"}}, brief_files=["extra.md", "second.md"])
    fake = FakeClaude()
    code, out = start(fake, "--runs", "1")
    assert code == 0, out
    briefs = {brief: call.stdin for call in fake.calls for brief in ("BRIEF-a", "BRIEF-FROM-FILE") if brief in call.stdin}
    assert len(briefs) == 2
    for brief, stdin in briefs.items():
        assert stdin.index("EXTRA-TEXT one.") < stdin.index("SECOND-TEXT") < stdin.index(brief)


def test_paths_start_from_the_current_folder_without_root(folder, capsys, monkeypatch) -> None:
    folder.cases(_case())
    monkeypatch.chdir(folder.root)
    assert main(["trial__agent_eval.json", "--runs", "1"], paths=folder.paths, run=FakeClaude()) == 0
    assert json.loads(capsys.readouterr().out)["output_state"] == "pass"


# --- Edits


def test_every_run_gets_the_edits_in_order_and_the_disk_keeps_the_file(folder, start) -> None:
    folder.cases(_case("a", file_edits=[_edit(), _edit(text="Always say no.", replace_with="Say maybe.")]), _case("b"))
    before = folder.contents()
    fake = FakeClaude()
    code, out = start(fake, "--runs", "3")
    assert code == 0, out
    edited = [call.system for call in fake.calls if "BRIEF-a" in call.stdin]
    unedited = [call.system for call in fake.calls if "BRIEF-b" in call.stdin]
    assert len(edited) == 3 and all("Say maybe." in text and "Always" not in text for text in edited)
    assert len(unedited) == 3 and all(SYSTEM_TEXT in text for text in unedited)
    assert folder.contents() == before


def test_an_edit_of_a_brief_file_reaches_both_models(folder, start) -> None:
    folder.cases(_case(right_if=RULE, file_edits=[_edit("extra.md", "one.", "two.")]), brief_files=["extra.md"])
    fake = FakeClaude()
    code, out = start(fake, "--runs", "1")
    assert code == 0, out
    for call in (*fake.calls, *fake.judge_calls):
        assert "EXTRA-TEXT two." in call.stdin and "EXTRA-TEXT one." not in call.stdin
    assert len(fake.calls) == len(fake.judge_calls) == 1


def test_an_empty_replace_with_deletes_the_text(folder, start) -> None:
    folder.cases(_case(file_edits=[_edit(replace_with="")]))
    fake = FakeClaude()
    code, out = start(fake, "--runs", "1")
    assert code == 0 and "Always" not in fake.calls[0].system and "Be short." in fake.calls[0].system, out


def test_rule_out_removes_the_text_after_the_file_edits(folder, start) -> None:
    folder.cases(_case(file_edits=[_edit(replace_with="NEW-RULE.")], rule_out=_rule_out(text="NEW-RULE.")), _case("b"))
    before = folder.contents()
    fake = FakeClaude()
    code, out = start(fake, "--rule_out", "--runs", "2")
    assert (code, out["output_state"], out["rule_out"]) == (0, "measured", True), out
    assert set(out["cases"]) == {"a"} and len(fake.calls) == 2
    assert all("NEW-RULE." not in call.system and "Always" not in call.system and "Be short." in call.system for call in fake.calls)
    assert folder.contents() == before


def test_a_normal_run_keeps_the_rule_out_text(folder, start) -> None:
    folder.cases(_case(rule_out=_rule_out()))
    fake = FakeClaude()
    code, out = start(fake, "--runs", "1")
    assert code == 0 and out["rule_out"] is False and SYSTEM_TEXT in fake.calls[0].system, out


# --- Wrong inputs


def _without(case: dict, key: str) -> dict:
    return {name: value for name, value in case.items() if name != key}


WRONG_CASES = {
    "no cases": [],
    "a case that isn't an object": ["a"],
    "no name": [_without(_case(), "name")],
    "an empty name": [_case("")],
    "two cases with one name": [_case(), _case()],
    "no brief": [_without(_case(), "brief")],
    "an empty brief": [_case(brief="")],
    "a brief of the wrong type": [_case(brief=3)],
    "both briefs": [_case(brief_file="extra.md")],
    "a missing brief_file": [{**_without(_case(), "brief"), "brief_file": "gone.md"}],
    "no right_if": [_without(_case(), "right_if")],
    "an empty rule": [_case(right_if="")],
    "no answer fields": [_case(right_if={})],
    "a right_if of the wrong type": [_case(right_if=["yes"])],
    "an unknown key": [_case(expected="yes")],
    "file_edits that isn't a list": [_case(file_edits=_edit())],
    "an edit with a missing key": [_case(file_edits=[_without(_edit(), "replace_with")])],
    "an edit with an unknown key": [_case(file_edits=[{**_edit(), "count": 1}])],
    "an edit of a file the prompt doesn't have": [_case(file_edits=[_edit("extra.md", "one.")])],
    "an edit of text that isn't there": [_case(file_edits=[_edit(text="absent")])],
    "an edit of text that is there twice": [_case(file_edits=[_edit(text="S")])],
    "a second edit of text the first one removed": [_case(file_edits=[_edit(), _edit()])],
    "a rule_out with an unknown key": [_case(rule_out={**_rule_out(), "why": "x"})],
    "a rule_out without text": [_case(rule_out={"file": "system.md"})],
    "a rule_out of a file the prompt doesn't have": [_case(rule_out=_rule_out("extra.md", "one."))],
    "a rule_out of text that isn't there": [_case(rule_out=_rule_out(text="absent"))],
    "a rule_out of text that an edit removed": [_case(file_edits=[_edit()], rule_out=_rule_out())],
    "a rule_out of text that an edit made double": [_case(file_edits=[_edit(text="Be short.", replace_with="Always say yes.")], rule_out=_rule_out())],
    "a wrong case after a right one": [_case(), _case("b", brief="")],
}


@pytest.mark.parametrize("cases", WRONG_CASES.values(), ids=WRONG_CASES.keys())
def test_a_wrong_case_is_an_error_before_any_model_is_called(folder, start, cases) -> None:
    folder.cases(*cases)
    _assert_error_without_a_call(folder, start)


@pytest.mark.parametrize("name", [name for name in WRONG_CASES if name.startswith("a rule_out")])
def test_a_wrong_rule_out_is_an_error_with_rule_out_too(folder, start, name) -> None:
    folder.cases(*WRONG_CASES[name])
    _assert_error_without_a_call(folder, start, "--rule_out")


@pytest.mark.parametrize(
    "text",
    ["{", "[]", '{"cases": []}', json.dumps({"setup": "setup.json"}), json.dumps({"setup": "gone.json", "cases": [_case()]})],
    ids=["not JSON", "not an object", "no setup", "no cases key", "a missing setup file"],
)
def test_an_unusable_cases_file_is_an_error(folder, start, text) -> None:
    folder.write("trial__agent_eval.json", text)
    _assert_error_without_a_call(folder, start)


def test_a_missing_cases_file_is_an_error(folder, start) -> None:
    _assert_error_without_a_call(folder, start)


@pytest.mark.parametrize(
    "changes", [{"note": "x"}, {"brief_files": "extra.md"}, {"brief_files": ["gone.md"]}], ids=["unknown key", "wrong type", "missing file"]
)
def test_a_wrong_key_beside_the_cases_is_an_error(folder, start, changes) -> None:
    folder.cases(_case(), **changes)
    _assert_error_without_a_call(folder, start)


@pytest.mark.parametrize("change", [{}, {"file_edits": [_edit()]}, {"rule_out": _rule_out()}], ids=["no edit", "file_edits", "rule_out"])
@pytest.mark.parametrize("tools", [["Read"], ["Grep", "Glob"], ["Bash"]], ids=" ".join)
def test_a_setup_with_any_tool_is_an_error(folder, start, tools, change) -> None:
    folder.setup(tools=tools)
    folder.cases(_case(**change))
    _assert_error_without_a_call(folder, start)
    _assert_error_without_a_call(folder, start, "--dry-run")


def test_a_setup_without_a_tools_key_is_fine(folder, start) -> None:
    folder.write("setup.json", json.dumps({"kind": "trial", "model": MODEL, "files": ["system.md"]}))
    folder.cases(_case())
    assert start(FakeClaude(), "--runs", "1")[0] == 0


def test_the_lists_may_be_empty(folder, start) -> None:
    folder.setup(tools=[])
    folder.cases(_case(file_edits=[]), brief_files=[])
    code, out = start(FakeClaude(), "--runs", "1")
    assert (code, out["output_state"]) == (0, "pass"), out


def test_a_missing_file_of_the_setup_is_an_error(folder, start) -> None:
    folder.setup(files=["gone.md"])
    folder.cases(_case())
    _assert_error_without_a_call(folder, start)


@pytest.mark.parametrize(
    "options", [["--case", "z"], ["--case", "a", "--case", "z"], ["--rule_out"], ["--rule_out", "--case", "a"], ["--dry-run", "--case", "z"]]
)
def test_options_that_name_no_usable_case_are_an_error(folder, start, options) -> None:
    folder.cases(_case())
    _assert_error_without_a_call(folder, start, *options)


def test_rule_out_with_a_case_that_has_none_is_an_error_though_another_has_one(folder, start) -> None:
    folder.cases(_case(), _case("b", rule_out=_rule_out()))
    _assert_error_without_a_call(folder, start, "--rule_out", "--case", "a")


@pytest.mark.parametrize(
    "change", [{"brief": ""}, {"file_edits": [_edit(text="absent")]}, {"rule_out": _rule_out(text="absent")}], ids=["brief", "file_edits", "rule_out"]
)
def test_a_wrong_case_that_case_leaves_out_is_still_an_error(folder, start, change) -> None:
    folder.cases(_case("a", rule_out=_rule_out()), _case("b", **change))
    _assert_error_without_a_call(folder, start, "--case", "a")
    _assert_error_without_a_call(folder, start, "--case", "a", "--rule_out")


def test_case_picks_the_cases_that_run(folder, start) -> None:
    folder.cases(_case("a"), _case("b"), _case("c"))
    fake = FakeClaude()
    code, out = start(fake, "--case", "a", "--case", "c", "--case", "a", "--runs", "1")
    assert code == 0 and set(out["cases"]) == {"a", "c"} and len(fake.calls) == 2, out


# --- Judging one run


@pytest.mark.parametrize(
    ("answer", "right"),
    [
        ({"output_state": "yes", "n": 2, "more": "x"}, True),
        ({"output_state": "yes"}, False),
        ({"output_state": "yes", "n": 3}, False),
        ({"output_state": "yes", "n": "2"}, False),
        ({"n": 2}, False),
        ([{"output_state": "yes", "n": 2}], False),
    ],
    ids=["all fields and one more", "a field missing", "a field unequal", "a field of another type", "no output_state", "a list"],
)
def test_answer_fields_are_compared_without_a_second_model(folder, start, answer, right) -> None:
    folder.cases(_case(right_if={"output_state": "yes", "n": 2}))
    fake = FakeClaude(_reply(json.dumps(answer)))
    code, out = start(fake, "--runs", "1")
    assert (code, out["output_state"]) == ((0, "pass") if right else (1, "fail")), out
    assert out["cases"]["a"]["right"] == int(right) and out["cases"]["a"]["wrong"] == int(not right), out
    assert len(fake.calls) == 1 and not fake.judge_calls


@pytest.mark.parametrize(
    ("wanted", "given", "right"),
    [(1, True, False), (0, False, False), (1, 1.0, False), ([1], [True], False), ({"a": 1, "b": 2}, {"b": 2, "a": 1}, True), (None, None, True)],
)
def test_values_are_compared_as_json(folder, start, wanted, given, right) -> None:
    folder.cases(_case(right_if={"n": wanted}))
    _, out = start(FakeClaude(_reply(json.dumps({"output_state": "yes", "n": given}))), "--runs", "1")
    assert out["cases"]["a"]["right"] == int(right) and out["cases"]["a"]["wrong"] == int(not right), out


def test_a_field_that_is_missing_isnt_equal_to_null(folder, start) -> None:
    folder.cases(_case(right_if={"n": None}))
    _, out = start(FakeClaude(), "--runs", "1")
    assert out["cases"]["a"]["wrong"] == 1, out


FENCED_YES, FENCED_NO = f"```json\n{YES}\n```", f"```\n{NO}\n```"


@pytest.mark.parametrize(
    ("answer", "right"),
    [
        (f"Here it is:\n{FENCED_YES}\nDone.", True),
        (f"{FENCED_NO}\nNo, rather:\n{FENCED_YES}", True),
        (f"{FENCED_YES}\nNo, rather:\n{FENCED_NO}", False),
        (f"{FENCED_YES}\nand a list\n```\n[1]\n```", True),
        (f"Here it is: {YES}", False),
    ],
    ids=["one block", "the last block is right", "the last block is wrong", "the last block holds no object", "prose and no fence"],
)
def test_an_answer_may_stand_in_a_fenced_block(folder, start, answer, right) -> None:
    folder.cases(_case())
    _, out = start(FakeClaude(_reply(answer)), "--runs", "1")
    assert out["cases"]["a"]["right"] == int(right) and out["cases"]["a"]["wrong"] == int(not right), out


def test_the_second_models_verdict_may_stand_in_a_fenced_block(folder, start) -> None:
    folder.cases(_case(right_if=RULE))
    code, out = start(FakeClaude(judge=_reply('I checked.\n```json\n{"output_state": "right", "reason": "x"}\n```')), "--runs", "1")
    assert code == 0 and out["cases"]["a"]["right"] == 1, out


def test_a_rule_is_judged_by_the_second_model_which_gets_the_rule_the_stdin_and_the_answer(folder, start) -> None:
    folder.cases(_case(right_if=RULE), brief_files=["extra.md"])
    fake = FakeClaude(_reply('{"output_state": "ANSWER-MARK"}'))
    code, out = start(fake, "--runs", "1")
    assert (code, out["cases"]["a"]["right"]) == (0, 1), out
    (judge,) = fake.judge_calls
    assert judge.model == JUDGE_MODEL and judge.timeout == 300
    assert all(text in judge.stdin for text in (RULE, "EXTRA-TEXT one.", "BRIEF-a", "ANSWER-MARK"))


def test_the_second_model_gets_a_system_prompt_of_its_own(folder, start) -> None:
    folder.cases(_case(right_if=RULE))
    fake = FakeClaude()
    start(fake, "--runs", "1")
    (judge,) = fake.judge_calls
    assert judge.system.strip() and SYSTEM_TEXT not in judge.system


def test_the_second_model_can_say_wrong(folder, start) -> None:
    folder.cases(_case(right_if=RULE))
    code, out = start(FakeClaude(judge=_judge_reply("wrong")), "--runs", "1")
    assert (code, out["output_state"], out["cases"]["a"]["wrong"]) == (1, "fail", 1), out


@pytest.mark.parametrize("answer", ["yes, of course", '{"answer": "yes"}'])
def test_an_answer_that_is_no_object_with_output_state_is_wrong_under_a_rule_too(folder, start, answer) -> None:
    folder.cases(_case(right_if=RULE))
    code, out = start(FakeClaude(_reply(answer)), "--runs", "1")
    assert (code, out["output_state"], out["cases"]["a"]["wrong"]) == (1, "fail", 1), out


FAILED_CALLS = {
    "a non-zero exit": subprocess.CompletedProcess(["claude"], 1, "", "boom"),
    "is_error": _reply("usage limit", is_error=True),
    "no JSON": subprocess.CompletedProcess(["claude"], 0, "not json", ""),
    "a timeout": subprocess.TimeoutExpired("claude", 77),
    "claude missing": FileNotFoundError("claude"),
}


@pytest.mark.parametrize("failure", FAILED_CALLS.values(), ids=FAILED_CALLS.keys())
def test_a_failed_call_has_no_verdict(folder, start, failure) -> None:
    folder.cases(_case())
    code, out = start(FakeClaude(failure), "--runs", "1")
    assert (code, out["output_state"], out["cases"]["a"]["no_verdict"]) == (2, "no_answer", 1), out
    assert out["cases"]["a"]["outcome"] == "no_answer", out


@pytest.mark.parametrize("judge", [*FAILED_CALLS.values(), _judge_reply("perhaps"), _reply("I think so")], ids=[*FAILED_CALLS, "neither", "prose"])
def test_a_second_model_that_says_neither_gives_no_verdict(folder, start, judge) -> None:
    folder.cases(_case(right_if=RULE))
    code, out = start(FakeClaude(judge=judge), "--runs", "1")
    assert (code, out["output_state"], out["cases"]["a"]["no_verdict"]) == (2, "no_answer", 1), out


@pytest.mark.parametrize(
    ("judge", "raw"),
    [
        (_reply("I think so: RAW-REPLY"), "RAW-REPLY"),
        (_judge_reply("perhaps"), "perhaps"),
        (_reply("RAW-ERROR usage limit", is_error=True), "RAW-ERROR"),
        (subprocess.CompletedProcess(["claude"], 1, "", "RAW-STDERR"), "RAW-STDERR"),
    ],
    ids=["prose", "another verdict", "is_error", "a non-zero exit"],
)
def test_the_reason_holds_what_the_second_model_said_when_it_gave_no_verdict(folder, start, judge, raw) -> None:
    folder.cases(_case(right_if=RULE))
    _, out = start(FakeClaude(judge=judge), "--runs", "1")
    assert out["cases"]["a"]["no_verdict"] == 1 and len(out["reasons"]) == 1 and raw in out["reasons"][0], out


# --- When a case passes

LOST = subprocess.CompletedProcess(["claude"], 1, "", "boom")


@pytest.mark.parametrize(
    ("right", "wrong", "lost", "outcome"),
    [(5, 0, 0, "pass"), (4, 1, 0, "pass"), (3, 2, 0, "fail"), (3, 0, 0, "pass"), (2, 1, 0, "fail"), (8, 2, 0, "pass"), (7, 3, 0, "fail")]
    + [(4, 0, 1, "pass"), (3, 0, 2, "no_answer"), (3, 1, 1, "no_answer"), (0, 0, 3, "no_answer")],
)
def test_a_case_passes_at_80_percent_and_fails_when_it_cant_any_more(folder, start, right, wrong, lost, outcome) -> None:
    folder.cases(_case())
    replies = [_reply(YES)] * right + [_reply(NO)] * wrong + [LOST] * lost
    code, out = start(FakeClaude(*replies), "--runs", str(len(replies)), "--max_usd", "9")
    assert out["cases"]["a"]["outcome"] == out["output_state"] == outcome, out
    assert code == {"pass": 0, "fail": 1, "no_answer": 2}[outcome]


def test_five_runs_are_the_default(folder, start) -> None:
    folder.cases(_case())
    fake = FakeClaude()
    code, out = start(fake)
    assert code == 0 and len(fake.calls) == 5 and out["cases"]["a"]["right"] == 5, out


def test_a_failed_case_outweighs_one_without_a_verdict(folder, start) -> None:
    folder.cases(_case("a"), _case("b"), _case("c"))
    fake = FakeClaude(on_call=lambda call: LOST if "BRIEF-a" in call.stdin else _reply(NO if "BRIEF-b" in call.stdin else YES))
    code, out = start(fake, "--runs", "1")
    assert (code, out["output_state"]) == (1, "fail"), out
    assert {name: case["outcome"] for name, case in out["cases"].items()} == {"a": "no_answer", "b": "fail", "c": "pass"}
    assert len(out["reasons"]) == 2


# --- --rule_out


def test_rule_out_measures_wrong_runs_without_failing(folder, start) -> None:
    folder.cases(_case(rule_out=_rule_out()))
    code, out = start(FakeClaude(_reply(YES), _reply(NO)), "--rule_out", "--runs", "4")
    assert (code, out["output_state"]) == (0, "measured"), out
    counts = out["cases"]["a"]
    assert (counts["right"], counts["wrong"], counts["no_verdict"]) == (1, 3, 0) and "outcome" not in counts and len(out["reasons"]) == 3


def test_rule_out_with_one_run_without_a_verdict_is_no_answer(folder, start) -> None:
    folder.cases(_case(rule_out=_rule_out()))
    code, out = start(FakeClaude(_reply(YES), LOST, _reply(YES)), "--rule_out", "--max_usd", "9")
    assert (code, out["output_state"], out["cases"]["a"]["no_verdict"]) == (2, "no_answer", 1), out


# --- Output and what a run changes


def test_the_output_and_the_recorded_line(folder, start) -> None:
    folder.cases(_case(right_if=RULE))
    fake = FakeClaude(_reply('{"output_state": "ANSWER-MARK"}', 0.1), judge=_judge_reply("right", 0.02))
    for _ in range(2):
        first = folder.lines() if folder.paths.results_folder.exists() else []
        code, out = start(fake, "--runs", "2")
        assert code == 0 and folder.lines()[:-1] == first
    assert out["suite"] == "agent_eval" and out["started_at"] and "trial__agent_eval.json" in out["cases_file"]
    assert out["dry_run"] is False and out["rule_out"] is False and out["changed"] is True and not out["warnings"] and out["reasons"] == []
    assert out["cost_usd"] == pytest.approx(0.24)
    assert Path(out["results_file"]) == folder.paths.results_folder / "agent_eval.jsonl"
    line = json.dumps(folder.lines()[-1])
    assert len(folder.lines()) == 2 and line.count("ANSWER-MARK") >= 2 and "right" in line


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


SUMS = ("pack_sha256", "brief_sha256")


def test_the_recorded_line_has_the_whole_output_and_an_entry_for_each_run(folder, start) -> None:
    folder.setup(files=["system.md", "extra.md"])
    folder.write("extra.md", "EXTRA-TEXT für zwei\n")
    folder.write("first.md", "FIRST-TEXT naïve\n")
    folder.cases(_case("a"), _case("b", file_edits=[_edit(), _edit("first.md", "FIRST-TEXT", "EDITED-TEXT")]), brief_files=["first.md"])
    fake = FakeClaude(_reply(NO, 0.03))
    _, out = start(fake, "--runs", "2")
    (line,) = folder.lines()
    assert {key: line.get(key) for key in out} == out
    runs = line["runs"]
    assert sorted(run["case"] for run in runs) == ["a", "a", "b", "b"]
    for run in runs:
        assert run["verdict"] and run["reason"] and run["cost_usd"] == pytest.approx(0.03) and "no" in json.dumps(run["answer"]), run
        given = [call for call in fake.calls if f"BRIEF-{run['case']}" in call.stdin]
        assert len(given) == 2 and all((run["pack_sha256"], run["brief_sha256"]) == (_sha256(call.system), _sha256(call.stdin)) for call in given), run


@pytest.mark.parametrize(
    ("change", "options", "changed"),
    [
        (lambda folder: None, [], set()),
        (lambda folder: folder.write("system.md", SYSTEM_TEXT + " Be kind."), [], {"pack_sha256"}),
        (lambda folder: folder.write("extra.md", "EXTRA-TEXT two."), [], {"brief_sha256"}),
        (lambda folder: folder.cases(_case(brief="BRIEF-new", rule_out=_rule_out()), brief_files=["extra.md"]), [], {"brief_sha256"}),
        (
            lambda folder: folder.cases(_case(file_edits=[_edit("system.md", "short", "long")], rule_out=_rule_out()), brief_files=["extra.md"]),
            [],
            {"pack_sha256"},
        ),
        (
            lambda folder: folder.cases(_case(file_edits=[_edit("extra.md", "one", "two")], rule_out=_rule_out()), brief_files=["extra.md"]),
            [],
            {"brief_sha256"},
        ),
        (lambda folder: None, ["--rule_out"], {"pack_sha256"}),
        (lambda folder: folder.cases(_case(rule_out=_rule_out("extra.md", "one.")), brief_files=["extra.md"]), ["--rule_out"], {"brief_sha256"}),
    ],
    ids=[
        "nothing",
        "setup file",
        "brief file",
        "brief",
        "edit of a setup file",
        "edit of a brief file",
        "rule_out in a setup file",
        "rule_out in a brief file",
    ],
)
def test_the_sums_tell_two_versions_of_a_prompt_apart(folder, start, change, options, changed) -> None:
    folder.cases(_case(rule_out=_rule_out()), brief_files=["extra.md"])
    start(FakeClaude(), "--runs", "1")
    change(folder)
    start(FakeClaude(), "--runs", "1", *options)
    before, after = (line["runs"][0] for line in folder.lines())
    assert {name for name in SUMS if before[name] != after[name]} == changed


def test_only_a_run_that_was_started_has_an_answer_and_sums(folder, start) -> None:
    folder.cases(_case())
    start(FakeClaude(_reply(YES, 0.9)))
    runs = folder.lines()[0]["runs"]
    started = [run for run in runs if "pack_sha256" in run]
    assert len(runs) == 5 and len(started) == 2
    for run in runs:
        assert {"case", "verdict", "reason", "cost_usd"} <= set(run)
        assert {"answer", *SUMS} & set(run) == ({"answer", *SUMS} if run in started else set()), run


def test_a_started_run_whose_call_timed_out_still_has_its_sums(folder, start) -> None:
    folder.cases(_case())
    fake = FakeClaude(subprocess.TimeoutExpired("claude", 77))
    start(fake, "--runs", "1")
    (run,) = folder.lines()[0]["runs"]
    assert "answer" in run and (run["pack_sha256"], run["brief_sha256"]) == (_sha256(fake.calls[0].system), _sha256(fake.calls[0].stdin)), run


def test_a_copy_of_what_the_model_was_given_is_kept(folder, start) -> None:
    folder.cases(_case(file_edits=[_edit()]))
    code, out = start(FakeClaude(), "--runs", "1")
    kept = "".join(path.read_text(encoding="utf-8") for path in (folder.paths.results_folder / "agent_eval_packs").rglob("*") if path.is_file())
    assert code == 0 and "Always say no. Be short." in kept, out


def test_a_run_records_its_reservation_and_sends_no_message(folder, start) -> None:
    folder.cases(_case())
    fake = FakeClaude(_reply(NO))
    start(fake, "--runs", "1")
    assert any(path.is_file() for path in folder.paths.spend_folder.rglob("*"))
    assert all(call.command[0] == "claude" for call in fake.calls) and not (folder.paths.results_folder / "alerts").exists()


@pytest.mark.parametrize("options", [[], ["--rule_out"]])
def test_dry_run_calls_no_model_and_writes_nothing(folder, start, options) -> None:
    folder.cases(_case(rule_out=_rule_out()))
    before = folder.contents()
    fake = FakeClaude()
    code, out = start(fake, "--dry-run", *options)
    assert (code, out["output_state"], out["dry_run"], out["rule_out"]) == (0, "planned", True, bool(options)), out
    assert out["planned_actions"] and out["model"] == MODEL and out["changed"] is True
    assert not fake.calls and not folder.paths.results_folder.exists() and not folder.paths.spend_folder.exists() and folder.contents() == before


@pytest.mark.parametrize(
    ("options", "judged"),
    [([], True), (["--case", "words"], True), (["--case", "fields"], False), (["--rule_out"], False)],
    ids=["all cases", "a rule in words", "answer fields", "only the cases with a rule_out"],
)
def test_a_dry_run_names_every_model_that_a_real_run_would_call(folder, start, options, judged) -> None:
    folder.cases(_case("words", right_if=RULE), _case("fields", rule_out=_rule_out()))
    code, out = start(FakeClaude(), "--dry-run", *options)
    planned = "\n".join(out["planned_actions"])
    assert code == 0 and MODEL in planned and (JUDGE_MODEL in planned) is judged, out


@pytest.mark.parametrize(("answer", "expected"), [(YES, (0, "pass")), (NO, (1, "fail"))])
def test_a_line_that_cant_be_written_is_only_a_warning(folder, start, answer, expected) -> None:
    folder.cases(_case())
    (folder.paths.results_folder / "agent_eval.jsonl").mkdir(parents=True)
    code, out = start(FakeClaude(_reply(answer)), "--runs", "1")
    assert (code, out["output_state"]) == expected and out["warnings"], out


@pytest.mark.parametrize("name", FAILED_CALLS)
def test_a_started_run_whose_call_failed_has_answer_null_and_a_reason(folder, start, name) -> None:
    folder.cases(_case())
    start(FakeClaude(FAILED_CALLS[name]), "--runs", "1")
    (run,) = folder.lines()[0]["runs"]
    assert "answer" in run and run["answer"] is None and run["reason"], run


def test_the_error_that_claude_reported_is_in_the_reason_and_not_in_the_answer(folder, start) -> None:
    folder.cases(_case())
    start(FakeClaude(_reply("RAW-ERROR usage limit", is_error=True)), "--runs", "1")
    (run,) = folder.lines()[0]["runs"]
    assert run["answer"] is None and "RAW-ERROR" in run["reason"], run


@pytest.mark.parametrize("answer", ["ANSWER-MARK in prose", '{"answer": "ANSWER-MARK"}'], ids=["prose", "no output_state"])
def test_an_answer_of_the_wrong_form_is_wrong_and_still_recorded(folder, start, answer) -> None:
    folder.cases(_case())
    _, out = start(FakeClaude(_reply(answer)), "--runs", "1")
    (run,) = folder.lines()[0]["runs"]
    assert out["cases"]["a"]["wrong"] == 1 and "ANSWER-MARK" in json.dumps(run["answer"]), run


# --- Cost


def test_no_run_starts_that_could_pass_max_usd(folder, start) -> None:
    folder.cases(_case())
    fake = FakeClaude(_reply(YES, 0.9))
    code, out = start(fake)
    assert len(fake.calls) == 2 and out["cost_usd"] == pytest.approx(1.8), out
    assert (code, out["output_state"], out["cases"]["a"]["right"], out["cases"]["a"]["no_verdict"]) == (2, "no_answer", 2, 3), out


def test_the_second_models_cost_counts_towards_max_usd(folder, start) -> None:
    folder.cases(_case(right_if=RULE))
    fake = FakeClaude(_reply(YES, 0.1), judge=_judge_reply("right", 0.8))
    _, out = start(fake)
    assert len(fake.calls) == 2 and out["cost_usd"] == pytest.approx(1.8), out


def test_an_unusable_verdict_still_costs(folder, start) -> None:
    folder.cases(_case(right_if=RULE))
    _, out = start(FakeClaude(_reply(YES, 0.1), judge=_judge_reply("unclear", 0.2)), "--runs", "1")
    assert out["cost_usd"] == pytest.approx(0.3) and out["cases"]["a"]["no_verdict"] == 1, out


def test_later_runs_are_priced_at_the_dearest_run_so_far(folder, start) -> None:
    folder.cases(_case())
    fake = FakeClaude(_reply(YES, 0.1), _reply(YES, 0.5), on_call=lambda call: time.sleep(0.02))
    _, out = start(fake, "--runs", "12", "--max_usd", "2.9")  # six runs cost 2.60: a seventh fits at 0.10, but not at 0.50
    assert len(fake.calls) == 6 and out["cost_usd"] == pytest.approx(2.6), out


@pytest.mark.parametrize("seconds", [0, 0.02], ids=["quick calls", "slower calls"])
def test_a_cheap_first_run_doesnt_let_dearer_ones_pass_max_usd(folder, start, seconds) -> None:
    folder.cases(*(_case(name) for name in "abcde"))
    fake = FakeClaude(_reply(YES, 0.05), _reply(YES, 0.17), on_call=lambda call: time.sleep(seconds))
    _, out = start(fake, "--max_usd", "2")  # twelve runs cost 1.92, and all 25 would cost 4.13
    assert len(fake.calls) == 12 and out["cost_usd"] == pytest.approx(1.92), out


def test_a_run_that_doesnt_fit_yet_waits_for_cheaper_ones(folder, start) -> None:
    folder.cases(_case())
    fake = FakeClaude(_reply(YES, 0.5), _reply(YES, 0.1))
    code, out = start(fake, "--max_usd", "1.40")
    assert code == 0 and len(fake.calls) == 5 and out["cost_usd"] == pytest.approx(0.9), out


SLOW_CALLS = {
    "none": lambda number, call: False,
    "case a": lambda number, call: "BRIEF-a" in call.stdin,
    "case b": lambda number, call: "BRIEF-b" in call.stdin,
    "every other call": lambda number, call: number % 2 == 0,
    "the early calls": lambda number, call: number < 4,
}


@pytest.mark.parametrize("is_slow", SLOW_CALLS.values(), ids=SLOW_CALLS.keys())
def test_the_runs_that_fit_are_spread_evenly_however_long_each_call_takes(folder, start, is_slow) -> None:
    folder.cases(_case("a"), _case("b"))
    numbers = itertools.count()
    fake = FakeClaude(_reply(YES, 0.3), _reply(YES, 0.23), on_call=lambda call: time.sleep(0.06 if is_slow(next(numbers), call) else 0.005))
    code, out = start(fake)  # eight runs cost 1.91, and a ninth would pass 2
    assert {name: (case["right"], case["no_verdict"], case["outcome"]) for name, case in out["cases"].items()} == {"a": (4, 1, "pass"), "b": (4, 1, "pass")}, (
        out
    )
    assert (code, out["output_state"], len(fake.calls)) == (0, "pass", 8)


@pytest.mark.parametrize("slow", ["BRIEF-a", "BRIEF-b", "BRIEF-c"])
@pytest.mark.parametrize(("limit", "rights"), [("0.20", [1, 1, 0]), ("0.40", [2, 1, 1]), ("0.80", [3, 3, 2])])
def test_a_case_earlier_in_the_file_gets_the_run_that_is_left_over(folder, start, limit, rights, slow) -> None:
    folder.cases(_case("c"), _case("a"), _case("b"))
    fake = FakeClaude(_reply(YES, 0.1), on_call=lambda call: time.sleep(0.03 if slow in call.stdin else 0))
    _, out = start(fake, "--max_usd", limit)
    assert [out["cases"][name]["right"] for name in ("c", "a", "b")] == rights, out


@pytest.mark.parametrize(("limit", "calls"), [("0.30", 3), ("0.29", 2)])
def test_the_budget_holds_at_the_exact_limit(folder, start, limit, calls) -> None:
    folder.cases(_case())
    fake = FakeClaude(_reply(YES, 0.1))
    _, out = start(fake, "--runs", "4", "--max_usd", limit)
    assert len(fake.calls) == calls and out["cases"]["a"]["no_verdict"] == 4 - calls, out


def test_the_first_run_starts_even_when_max_usd_is_tiny(folder, start) -> None:
    folder.cases(_case())
    fake = FakeClaude(_reply(YES, 0.5))
    _, out = start(fake, "--max_usd", "0.1")
    assert len(fake.calls) == 1 and out["cases"]["a"]["no_verdict"] == 4, out


@pytest.mark.parametrize("reply", [subprocess.TimeoutExpired("claude", 77), _reply(YES, None)], ids=["a timeout", "no cost given"])
def test_a_call_without_a_cost_counts_as_50_cents(folder, start, reply) -> None:
    folder.cases(_case())
    fake = FakeClaude(reply)
    _, out = start(fake, "--max_usd", "1.2")
    assert len(fake.calls) == 2 and out["cost_usd"] == pytest.approx(1.0), out


def test_the_first_run_is_alone_and_then_five_go_at_once(folder, start) -> None:
    folder.cases(_case())
    lock, five_running = threading.Lock(), threading.Event()
    running, started, seen = 0, 0, []

    def on_call(_call):
        nonlocal running, started
        with lock:
            running, started = running + 1, started + 1
            seen.append(running)
            first = started == 1
            if running == 5:
                five_running.set()
        five_running.wait(0.3 if first else 10)
        with lock:
            running -= 1

    code, out = start(FakeClaude(on_call=on_call), "--runs", "12")
    assert code == 0 and seen[:2] == [1, 1] and max(seen) == 5, (seen, out)


def test_all_commands_together_reserve_at_most_10_dollars(folder, start) -> None:
    folder.cases(_case())
    for _ in range(4):
        assert start(FakeClaude(), "--runs", "1")[0] == 0
    assert start(FakeClaude(), "--runs", "1", "--max_usd", "1.5")[0] == 0
    out = _assert_error_without_a_call(folder, start, "--runs", "1", "--max_usd", "0.75")
    assert out["changed"] is False
    assert start(FakeClaude(), "--runs", "1", "--max_usd", "0.25")[0] == 0


def test_a_max_usd_above_the_cap_is_an_error(folder, start) -> None:
    folder.cases(_case())
    _assert_error_without_a_call(folder, start, "--max_usd", "11")


def test_a_wrong_input_reserves_nothing(folder, start) -> None:
    folder.cases(_case())
    _assert_error_without_a_call(folder, start, "--case", "z", "--max_usd", "9")
    assert start(FakeClaude(), "--runs", "1", "--max_usd", "9")[0] == 0


def test_a_reservation_counts_for_24_hours(folder, start) -> None:
    folder.cases(_case())
    assert start(FakeClaude(), "--runs", "1", "--max_usd", "9")[0] == 0
    fake = FakeClaude()
    code, out = start(fake, "--runs", "1", now=NOW + DAY - 60)
    assert (code, out["output_state"]) == (2, "error") and not fake.calls, out
    code, out = start(fake, "--runs", "1", now=NOW + DAY + 60)
    assert code == 0 and len(fake.calls) == 1, out


def test_dry_run_is_planned_when_nothing_is_left_of_the_cap(folder, start) -> None:
    folder.cases(_case())
    assert start(FakeClaude(), "--runs", "1", "--max_usd", "10")[0] == 0
    code, out = start(FakeClaude(), "--dry-run")
    assert (code, out["output_state"]) == (0, "planned"), out


def test_commands_at_the_same_moment_cant_together_pass_the_cap(folder, start, capsys) -> None:
    folder.cases(_case())
    assert start(FakeClaude(), "--runs", "1", "--max_usd", "6")[0] == 0
    together = threading.Barrier(2, timeout=10)
    fake = FakeClaude()

    def one(_number: int) -> int:
        together.wait()
        return main([folder.cases_file, "--runs", "1", "--max_usd", "3"], paths=folder.paths, root=folder.root, run=fake, clock=lambda: NOW)

    with ThreadPoolExecutor(2) as pool:
        codes = sorted(pool.map(one, range(2)))
    capsys.readouterr()
    assert codes == [0, 2] and len(fake.calls) == 1
