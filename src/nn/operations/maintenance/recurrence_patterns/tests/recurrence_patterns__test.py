import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.operations.maintenance.recurrence_patterns.recurrence_patterns import SignPaths, run_recurrence_patterns_cli
from nn.operations.maintenance.tests.command_output__common import read_command_output
from nn.operations.maintenance.tests.recurrence_sign__common import Judge, make_cut, make_sign, read_counts, write_signs
from nn.operations.maintenance.transcript_part_read.transcript_part_read import run_transcript_part_read_cli
from nn.operations.maintenance.transcript_search.transcript_search import run_transcript_search_cli

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)
RECENT = NOW - HOUR
COUNTS_FILE = ".local/state/nn-agents/maintenance_manager/recurrence_patterns_counts.json"


def _record(time, kind, content, number):
    return {"type": kind, "uuid": f"u{number}", "timestamp": time.isoformat(), "message": {"content": content}}


def _said(time, text, number):
    record = _record(time, "assistant", [{"type": "text", "text": text}], number)
    record["message"] |= {"id": f"m{number}", "model": "claude-opus-5-5", "usage": {"input_tokens": 1, "output_tokens": 1}}
    return record


def _called(time, tool, tool_input, number):
    record = _said(time, "", number)
    record["message"]["content"] = [{"type": "tool_use", "id": f"t{number}", "name": tool, "input": tool_input}]
    return record


def _result(time, text, number, failed):
    return _record(time, "user", [{"type": "tool_result", "tool_use_id": f"t{number}", "content": text, "is_error": failed}], f"{number}r")


def _call(time, text="boom", number=0, failed=True):
    """A Bash call and its result, which holds the text."""
    return [_called(time, "Bash", {"command": "true"}, f"{number}c"), _result(time, text, f"{number}c", failed)]


def _write(home: Path, records, agent="a", separators=(",", ":")):
    folder = home / ".claude" / "projects" / f"-{str(home).strip('/').replace('/', '-')}-NN-worktrees-{agent}"
    folder.mkdir(parents=True, exist_ok=True)
    (home / ".local/state/nn-agents/mac-transcripts").mkdir(parents=True, exist_ok=True)
    path = folder / "s.jsonl"
    path.write_text("".join(json.dumps(record, separators=separators) + "\n" for record in records))
    os.utime(path, (NOW.timestamp(), NOW.timestamp()))


def _run(home, capsys, signs, *argv, judge=None, cuts=()):
    paths = SignPaths(home=home, signs_file=write_signs(home / "signs.json", *signs), cut_names_file=write_signs(home / "cuts.json", *cuts))
    return _run_paths(paths, capsys, *argv, judge=judge)


def _run_paths(paths, capsys, *argv, judge=None):
    code = run_recurrence_patterns_cli(list(argv), paths=paths, now=NOW, job_runner=judge or Judge())
    return code, read_command_output("recurrence_patterns", code, *capsys.readouterr())


def _hits(home, capsys, **fields):
    """How many hits a sign with these fields has in the last day."""
    return _run(home, capsys, [make_sign(**fields)])[1]["hits"].get("boom_sign", 0)


# --- what a sign sees ---


def test_a_sign_looks_only_in_its_own_kinds(tmp_path, capsys):
    _write(
        tmp_path,
        [
            *_call(RECENT, "in FAIL", 1),
            *_call(RECENT, "in OUT", 2, failed=False),
            _called(RECENT, "Bash", {"command": "echo in RUN"}, 3),
            _called(RECENT, "Read", {"file_path": "/in RUN"}, 4),
            _said(RECENT, "in SAY", 5),
            _record(RECENT, "user", "in USER", 6),
            _record(RECENT, "user", [{"type": "text", "text": "in USER"}], 7),
        ],
    )
    for kind, count in {"FAIL": 1, "OUT": 1, "RUN": 1, "SAY": 1, "USER": 2}.items():
        assert _hits(tmp_path, capsys, kinds=[kind], pattern=r"\bin [A-Z]+") == count, kind
        assert _hits(tmp_path, capsys, kinds=[kind], pattern=f"in {kind}") == count, kind
    assert _hits(tmp_path, capsys, kinds=["FAIL", "SAY"], pattern=r"\bin [A-Z]+") == 2


def test_an_event_is_a_hit_once_if_pattern_is_found_and_but_not_is_not(tmp_path, capsys):
    texts = ["boom boom", "a boom", "a boom in a drill", "BOOM", "quiet"]
    _write(tmp_path, [record for number, text in enumerate(texts) for record in _call(RECENT, text, number)])
    assert _hits(tmp_path, capsys) == 3
    assert _hits(tmp_path, capsys, but_not="dri[l]+") == 2
    assert _hits(tmp_path, capsys, pattern="(?i)boom") == 4


def test_a_record_copied_into_a_second_transcript_counts_once(tmp_path, capsys):
    records = [*_call(RECENT, number=1), *_call(RECENT + timedelta(minutes=1), number=2)]
    records += [_said(RECENT, "boom", 3), _record(RECENT, "user", "boom", 4), _called(RECENT, "Bash", {"command": "boom"}, 5)]
    _write(tmp_path, records)
    _write(tmp_path, records, agent="b")
    assert [_hits(tmp_path, capsys, kinds=[kind]) for kind in ("FAIL", "SAY", "USER", "RUN")] == [2, 1, 1, 1]


def test_records_without_a_uuid_each_count(tmp_path, capsys):
    records = [*_call(RECENT, number=1), *_call(RECENT, number=2), _record(RECENT, "user", "boom", 3), _record(RECENT, "user", "boom", 4)]
    for record in records:
        del record["uuid"]
    _write(tmp_path, records)
    assert [_hits(tmp_path, capsys, kinds=[kind]) for kind in ("FAIL", "USER")] == [2, 2]


@pytest.mark.parametrize("separators", [(", ", ": "), (" , ", " : ")])
def test_spaces_in_a_transcripts_json_make_no_difference(tmp_path, capsys, separators):
    records = [*_call(RECENT, number=1), *_call(RECENT, number=2, failed=False), _said(RECENT, "boom", 3), _record(RECENT, "user", "boom", 4)]
    _write(tmp_path, [*records, _called(RECENT, "Bash", {"command": "boom"}, 5)], separators=separators)
    for kind in ("FAIL", "OUT", "RUN", "SAY", "USER"):
        assert _hits(tmp_path, capsys, kinds=[kind]) == 1, kind


def test_a_text_about_the_signs_never_hits(tmp_path, capsys):
    texts = [
        "boom, says recurrence_patterns",
        'boom {"known_case": 1}',
        '{"by_kind": {}} boom',
        "boom " + "x" * 3500 + " recurrence_patterns " + "x" * 1500,
        "boom, a known_case",
    ]
    records = [record for n, text in enumerate(texts) for record in _call(RECENT, text, n)]
    records += [_record(RECENT, "user", text, 100 + n) for n, text in enumerate(texts)] + [_said(RECENT, text, 200 + n) for n, text in enumerate(texts)]
    _write(tmp_path, records)
    for kind in ("FAIL", "USER", "SAY"):
        assert _hits(tmp_path, capsys, kinds=[kind]) == 1, kind  # only the last: it lacks the quotes


@pytest.mark.parametrize("program", ["transcript_search", "transcript_part_read"])
def test_an_event_quoted_in_an_answer_of_a_transcript_reader_counts_once(tmp_path, capsys, program):
    event = _call(RECENT, "the boom of today", 1)
    _write(tmp_path, event)
    if program == "transcript_search":
        assert run_transcript_search_cli(["boom"], home=tmp_path, now=NOW) == 0
    else:
        (path,) = tmp_path.glob(".claude/projects/*/s.jsonl")
        assert run_transcript_part_read_cli([f"{path}:1-2"], home=tmp_path, now=NOW) == 0
    answer = capsys.readouterr().out
    assert "the boom of today" in answer
    _write(tmp_path, [*event, _called(RECENT, "Bash", {"command": f"{program} boom"}, 2), _result(RECENT, answer, 2, failed=False)])
    assert _hits(tmp_path, capsys, kinds=["FAIL", "OUT"]) == 1


@pytest.mark.parametrize(("decision", "kind"), [("deny", "FAIL"), ("abort", "FAIL"), ("accept", "OUT")])
def test_a_refused_call_is_a_failed_call_without_is_error(tmp_path, capsys, decision, kind):
    call, result = _call(RECENT)
    del result["message"]["content"][0]["is_error"]
    _write(tmp_path, [call, result | {"permissionDecision": {"decision": decision}}])
    assert {seen: _hits(tmp_path, capsys, kinds=[seen]) for seen in ("FAIL", "OUT")} == {"FAIL": 0, "OUT": 0} | {kind: 1}


@pytest.mark.parametrize("failed", [True, False])
def test_a_result_given_as_a_list_of_texts_is_seen(tmp_path, capsys, failed):
    _write(tmp_path, _call(RECENT, [{"type": "text", "text": "quiet"}, {"type": "text", "text": "boom"}], failed=failed))
    assert _hits(tmp_path, capsys, kinds=["FAIL" if failed else "OUT"]) == 1


def test_mac_transcripts_are_searched_and_a_copy_there_counts_once(tmp_path, capsys):
    _write(tmp_path, _call(RECENT, number=1))
    (path,) = tmp_path.glob(".claude/projects/*/s.jsonl")
    mac = tmp_path / ".local/state/nn-agents/mac-transcripts/-Users-u-NN-worktrees-macagent/s.jsonl"
    mac.parent.mkdir()
    path.replace(mac)
    _write(tmp_path, _call(RECENT, number=2))
    code, out = _run(tmp_path, capsys, [make_sign()])
    assert (code, out["hits"]) == (1, {"boom_sign": 2}) and "macagent" in out["entry"]
    _write(tmp_path, [*_call(RECENT, number=1), *_call(RECENT, number=2)])
    assert _hits(tmp_path, capsys) == 2


def test_a_missing_folder_of_mac_transcripts_stops_nothing(tmp_path, capsys):
    _write(tmp_path, _call(RECENT))
    (tmp_path / ".local/state/nn-agents/mac-transcripts").rmdir()
    assert _hits(tmp_path, capsys) == 1


def test_a_text_is_seen_on_one_line_with_tokens_hidden(tmp_path, capsys):
    _write(tmp_path, _call(RECENT, "boom\nnext ghp_" + "a" * 36))
    assert _hits(tmp_path, capsys, pattern=r"^boom \\n next") == 1
    assert _hits(tmp_path, capsys, pattern="ghp_") == 0
    assert _hits(tmp_path, capsys, pattern=r"next \[REDACTED\]$") == 1


def test_the_middle_of_a_long_text_is_seen(tmp_path, capsys):
    _write(tmp_path, _call(RECENT, "x" * 50_000 + "boom" + "x" * 50_000))
    assert _hits(tmp_path, capsys) == 1


def test_only_the_last_hours_are_searched_and_an_unusable_line_hides_nothing(tmp_path, capsys):
    _write(tmp_path, [["not an object"], *_call(NOW - timedelta(hours=23), number=1), *_call(NOW - timedelta(hours=25), number=2)])
    signs = [make_sign()]
    assert _run(tmp_path, capsys, signs)[1]["hits"] == {"boom_sign": 1}
    assert _run(tmp_path, capsys, signs, "--hours", "26")[1]["hits"] == {"boom_sign": 2}
    code, out = _run(tmp_path, capsys, signs, "--hours", "22")
    assert (code, out["output_state"], out["hits"]) == (0, "nothing_new", {})


# --- a fixed problem ---


@pytest.mark.parametrize("zone", ["Z", ""])
def test_hits_count_from_two_hours_after_the_fix(tmp_path, capsys, zone):
    fixed = NOW - timedelta(hours=10)
    signs = [make_sign(fixed=fixed.strftime("%Y-%m-%dT%H:%M:%S") + zone)]
    late = fixed + timedelta(hours=2)
    _write(tmp_path, [*_call(fixed - timedelta(hours=1), number=1), *_call(late - timedelta(seconds=1), number=2)])
    code, out = _run(tmp_path, capsys, signs)
    assert (code, out["output_state"], out["hits"]) == (0, "nothing_new", {})
    _write(tmp_path, _call(late, number=3), agent="b")
    code, out = _run(tmp_path, capsys, signs)
    assert (code, out["output_state"], out["hits"]) == (1, "found", {"boom_sign": 1})


def test_the_entry_gives_the_command_that_judges_each_fixed_sign(tmp_path, capsys):
    _write(tmp_path, _call(RECENT))
    _, out = _run(tmp_path, capsys, [make_sign(), make_sign("other_sign")])
    for sign in ("boom_sign", "other_sign"):
        assert f"nn.operations.maintenance.recurrence_patterns --judged {sign}" in out["entry"]


def test_the_entry_says_what_is_back_and_shows_the_last_3_hits(tmp_path, capsys):
    for number, agent in enumerate(("oldest", "second", "third", "newest")):
        _write(tmp_path, _call(NOW - timedelta(hours=9 - number, minutes=17), number=number), agent=agent)
    code, out = _run(tmp_path, capsys, [make_sign(), make_sign("quiet_sign", pattern="never seen")])
    assert (code, out["hits"]) == (1, {"boom_sign": 4})
    for part in ("boom_sign", "4", "the boiler bursts", "PR 98765", "boiler_manager", "second", "03:43", "third", "04:43", "newest", "05:43"):
        assert part in out["entry"], part
    assert not any(part in out["entry"] for part in ("oldest", "02:43", "quiet_sign"))


# --- a problem that isn't fixed ---


@pytest.mark.parametrize(
    ("hours", "fix_cost", "found"),
    [
        ("168", 15.9, True),  # 7 hits in 7 days: 1 x 1,000 x 0.016 = 16 minutes
        ("168", 16, False),
        ("167", 1, False),  # less than 7 days counted
        ("336", 7.9, True),
        ("336", 8, False),
    ],
)
def test_the_cost_of_an_unfixed_problem_needs_7_days_and_more_than_its_fix_cost(tmp_path, capsys, hours, fix_cost, found):
    _write(tmp_path, [record for number in range(7) for record in _call(RECENT, number=number)])
    signs = [make_sign(fixed=None, fix_cost=fix_cost)]
    for _ in range(2):  # a search by hand saves nothing, so the second says the same
        code, out = _run(tmp_path, capsys, signs, "--hours", hours)
        assert (code, out["output_state"], out["hits"]) == ((1, "found") if found else (0, "nothing_new")) + ({"boom_sign": 7},)
        assert ("boom_sign" in out.get("entry", "")) == found
    assert not (tmp_path / COUNTS_FILE).exists()


def test_what_stands_beside_a_match_is_not_shown(tmp_path, capsys):
    _write(tmp_path, _call(RECENT, "PASSWORD=hunter2 boom PASSWORD=hunter2"))
    code, out = _run(tmp_path, capsys, [make_sign()])
    assert code == 1 and ": boom\n" in out["entry"] and "hunter2" not in out["entry"]


@pytest.mark.parametrize("prompt", ["boom", [{"type": "text", "text": "boom"}]])
def test_a_message_that_waited_for_a_working_agent_hits(tmp_path, capsys, prompt):
    record = {"type": "attachment", "uuid": "u1", "timestamp": RECENT.isoformat().replace("+00:00", "Z")}
    _write(tmp_path, [record | {"attachment": {"type": "queued_command", "prompt": prompt}}])
    assert _hits(tmp_path, capsys, kinds=["USER"]) == 1


# --- a sign with a question ---

ASKED = make_sign("asked_sign", question="Did the boiler burst?")


def _not_a_drill(hit):
    return "no" if "drill" in hit["text"] else "yes"


def test_only_a_yes_of_the_model_counts_and_only_the_match_is_shown(tmp_path, capsys):
    texts = ["PASSWORD=hunter2 boom PASSWORD=hunter2", "boom in a drill"]
    _write(tmp_path, [record for number, text in enumerate(texts) for record in _call(RECENT, text, number)])
    judge = Judge(_not_a_drill)
    code, out = _run(tmp_path, capsys, [ASKED, make_sign()], judge=judge)
    assert (code, out["hits"]) == (1, {"asked_sign": 1, "boom_sign": 2})
    ((first, second),) = judge.calls
    assert {name: first[name] for name in ("problem", "question", "kind")} == {"problem": ASKED["problem"], "question": ASKED["question"], "kind": "FAIL"}
    assert first["number"] != second["number"] and first["agent"].endswith("a")
    assert sorted(hit["text"] for hit in (first, second)) == [">>>boom<<< in a drill", "PASSWORD=hunter2 >>>boom<<< PASSWORD=hunter2"]
    assert not any(hidden in out["entry"] for hidden in ("hunter2", "drill", "the judge's reason"))
    code, out = _run(tmp_path, capsys, [ASKED], judge=Judge(lambda hit: "no"))
    assert (code, out["output_state"], out["hits"], out.get("entry", "")) == (0, "nothing_new", {}, "")


@pytest.mark.parametrize(
    ("judge", "unanswered"),
    [
        (Judge(lambda hit: "yes", failed_calls=(0,)), 3),
        (Judge(lambda hit: None if "first" in hit["text"] else "no"), 1),
        (Judge(lambda hit: "maybe" if "first" in hit["text"] else "no"), 1),
        (Judge(lambda hit: ["yes"] if "first" in hit["text"] else "no"), 1),
    ],
    ids=["no answer", "a hit left out", "another word", "a list"],
)
def test_a_hit_without_a_usable_answer_counts_and_the_entry_says_so(tmp_path, capsys, judge, unanswered):
    _write(tmp_path, [record for number, text in enumerate(("first", "second", "third")) for record in _call(RECENT, f"boom {text}", number)])
    code, out = _run(tmp_path, capsys, [ASKED], judge=judge)
    assert (code, out["output_state"], out["hits"]) == (1, "found", {"asked_sign": unanswered})
    first_line = out["entry"].splitlines()[0]
    assert str(unanswered) in first_line and "3" in first_line
    assert unanswered == 1 or "claude exited 1" in first_line
    assert "--judged asked_sign" in out["entry"]


def test_missing_answers_are_told_also_when_the_sign_is_quiet_since_a_judgment(tmp_path, capsys):
    _write(tmp_path, _call(RECENT))
    assert _run(tmp_path, capsys, [ASKED], "--judged", "asked_sign", "right")[0] == 0
    code, out = _run(tmp_path, capsys, [ASKED], judge=Judge(failed_calls=(0,)))
    (line,) = out["entry"].strip().splitlines()
    assert code == 1 and "claude exited 1" in line and "--judged" not in line


def test_more_than_100_hits_make_a_second_call_that_can_fail_alone(tmp_path, capsys):
    _write(tmp_path, [record for number in range(101) for record in _call(RECENT, f"boom <{number}>", number)])
    judge = Judge(lambda hit: "yes" if "<7>" in hit["text"] else "no")
    code, out = _run(tmp_path, capsys, [ASKED], judge=judge)
    assert (code, out["hits"], [len(call) for call in judge.calls]) == (1, {"asked_sign": 1}, [100, 1])
    code, out = _run(tmp_path, capsys, [ASKED], judge=Judge(lambda hit: "no", failed_calls=(1,)))
    assert (code, out["hits"]) == (1, {"asked_sign": 1}) and "claude exited 1" in out["entry"].splitlines()[0]


def test_no_model_is_asked_without_a_hit_of_a_sign_with_a_question(tmp_path, capsys):
    _write(tmp_path, _call(RECENT))
    judge = Judge()
    signs = [make_sign(), make_sign("empty_question", question=""), make_sign("quiet_sign", pattern="never seen", question="Is it?")]
    assert _run(tmp_path, capsys, signs, judge=judge)[1]["hits"] == {"boom_sign": 1, "empty_question": 1}
    assert judge.calls == []


# --- --check ---


def test_check_searches_a_second_around_each_known_case(tmp_path, capsys):
    case = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
    seconds = {"early": -0.9, "late": 0.9, "too_early": -1.1, "too_late": 1.1}
    _write(tmp_path, [r for n, (name, s) in enumerate(seconds.items()) for r in _call(case + timedelta(seconds=s), f"<{name}>", n)])
    signs = [make_sign(name, pattern=f"<{name}>") for name in seconds]
    code, out = _run(tmp_path, capsys, signs, "--check", "all")
    assert (code, out["output_state"], sorted(out["missed"])) == (1, "sign_missed_its_case", ["too_early", "too_late"])
    code, out = _run(tmp_path, capsys, signs, "--check", "early")
    assert (code, out["output_state"], out["missed"]) == (0, "checked", []) and "checked" in out
    code, out = _run(tmp_path, capsys, signs, "--check", "too_late")
    assert (code, out["output_state"], out["missed"]) == (1, "sign_missed_its_case", ["too_late"])
    assert not (tmp_path / COUNTS_FILE).exists()


@pytest.mark.parametrize(
    ("judge", "code", "state"),
    [
        (Judge(), 0, "checked"),
        (Judge(lambda hit: "no"), 1, "sign_missed_its_case"),
        (Judge(lambda hit: "maybe"), 2, "error"),
        (Judge(failed_calls=(0,)), 2, "error"),
    ],
    ids=["yes", "no", "another word", "no answer"],
)
def test_check_needs_a_yes_for_the_known_case_of_a_sign_with_a_question(tmp_path, capsys, judge, code, state):
    _write(tmp_path, _call(datetime.fromisoformat(ASKED["known_case"])))
    got, out = _run(tmp_path, capsys, [ASKED], "--check", "asked_sign", judge=judge)
    assert (got, out["output_state"]) == (code, state)
    if code == 2:
        assert "again" in out["reasons"][0]
    else:
        assert out["missed"] == ["asked_sign"][:code]


# --- --judged ---


def test_right_silences_a_fixed_problem_until_its_fix_time_changes(tmp_path, capsys):
    _write(tmp_path, _call(RECENT))
    signs = [make_sign(), make_sign("other_sign")]
    code, out = _run(tmp_path, capsys, signs, "--judged", "boom_sign", "right")
    assert (code, out["output_state"], out["changed"]) == (0, "recorded", True)
    failed_fix = read_counts(tmp_path)["boom_sign"]["failed_fix_made_at"]
    assert datetime.fromisoformat(failed_fix) == datetime.fromisoformat(signs[0]["fixed"])
    code, out = _run(tmp_path, capsys, signs)
    assert (code, out["hits"]) == (1, {"boom_sign": 1, "other_sign": 1})
    assert "other_sign" in out["entry"] and "boom_sign" not in out["entry"]
    code, out = _run(tmp_path, capsys, signs[:1])
    assert (code, out["output_state"], out["hits"]) == (0, "nothing_new", {"boom_sign": 1})
    code, out = _run(tmp_path, capsys, [make_sign(fixed="2026-12-05T00:00:00Z")])
    assert code == 1 and "boom_sign" in out["entry"]


def test_a_false_alarm_is_only_counted(tmp_path, capsys):
    _write(tmp_path, _call(RECENT))
    assert _run(tmp_path, capsys, [make_sign()], "--judged", "boom_sign", "false_alarm")[0] == 0
    code, out = _run(tmp_path, capsys, [make_sign()])
    assert code == 1 and "boom_sign" in out["entry"]


def test_right_does_not_silence_the_cost_of_an_unfixed_problem(tmp_path, capsys):
    _write(tmp_path, _call(RECENT))
    signs = [make_sign(fixed=None, fix_cost=1)]
    assert _run(tmp_path, capsys, signs, "--judged", "boom_sign", "right")[0] == 0
    assert _run(tmp_path, capsys, signs, "--hours", "168")[0] == 1


def test_each_judgment_adds_1(tmp_path, capsys):
    _write(tmp_path, [])  # no hits and no file of counts yet
    for judgment in ("right", "false_alarm", "right"):
        code, out = _run(tmp_path, capsys, [make_sign()], "--judged", "boom_sign", judgment)
        assert (code, out["changed"]) == (0, True)
    counts = read_counts(tmp_path)["boom_sign"]
    assert (counts["right"], counts["false_alarms"], counts["hits"], counts["days"]) == (2, 1, 0, 0)


# --- errors ---


def _without(field):
    return {name: value for name, value in make_sign(fixed=None, fix_cost=1).items() if name != field}


BAD_SIGNS = [
    *(_without(field) for field in make_sign() if field != "id"),
    _without("fix_cost"),
    make_sign(fixed=None, fix_cost="1"),
    make_sign(fixed="yesterday"),
    make_sign(known_case=None),
    make_sign(kinds="FAIL"),
    make_sign(kinds=[]),
    make_sign(kinds=["fail"]),
    make_sign(pattern="(boom"),
    make_sign(but_not="[boom"),
    make_sign(but_not=None),
    make_sign(owner=7),
    make_sign(question=7),
]


def _assert_error(result, *named):
    code, out = result
    assert (code, out["output_state"]) == (2, "error")
    for name in named:
        assert any(name in reason for reason in out["reasons"]), name


@pytest.mark.parametrize("sign", BAD_SIGNS)
def test_a_bad_sign_is_named(tmp_path, capsys, sign):
    _write(tmp_path, _call(RECENT))
    _assert_error(_run(tmp_path, capsys, [make_sign("good_sign"), sign]), "signs.json", "boom_sign")


@pytest.mark.parametrize("argv", [[], ["--check", "all"], ["--judged", "boom_sign", "right"]])
def test_an_unusable_file_of_signs_is_named(tmp_path, capsys, argv):
    _write(tmp_path, _call(RECENT))
    paths = SignPaths(home=tmp_path, signs_file=tmp_path / "signs.json")
    _assert_error(_run_paths(paths, capsys, *argv), "signs.json")  # it is missing
    for text in ("", "[{", json.dumps(make_sign()), json.dumps([make_sign(), make_sign()]), json.dumps([_without("id")]), "[7]"):
        paths.signs_file.write_text(text)
        _assert_error(_run_paths(paths, capsys, *argv), "signs.json")
    assert not (tmp_path / COUNTS_FILE).exists()


def test_an_empty_list_and_an_unknown_field_are_fine(tmp_path, capsys):
    _write(tmp_path, _call(RECENT))
    code, out = _run(tmp_path, capsys, [])
    assert (code, out["output_state"], out["hits"]) == (0, "nothing_new", {})
    assert _hits(tmp_path, capsys, colour="red", fix_cost="ignored when fixed") == 1


@pytest.mark.parametrize("argv", [[], ["--judged", "boom_sign", "right"]])
@pytest.mark.parametrize("text", ["", "{oops", "[]", "7"])
def test_an_unusable_file_of_counts_is_named_and_kept(tmp_path, capsys, argv, text):
    _write(tmp_path, _call(RECENT))
    counts = tmp_path / COUNTS_FILE
    counts.parent.mkdir(parents=True, exist_ok=True)
    counts.write_text(text)
    _assert_error(_run(tmp_path, capsys, [make_sign()], *argv), "recurrence_patterns_counts.json")
    assert counts.read_text() == text


@pytest.mark.parametrize("argv", [["--check", "no_sign"], ["--judged", "no_sign", "right"]])
def test_a_sign_that_is_not_in_the_file_is_an_error(tmp_path, capsys, argv):
    _write(tmp_path, _call(RECENT))
    _assert_error(_run(tmp_path, capsys, [make_sign()], *argv), "no_sign")
    assert not (tmp_path / COUNTS_FILE).exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read every file")
@pytest.mark.parametrize("argv", [[], ["--check", "all"]])
def test_a_transcript_that_cannot_be_read_is_an_error(tmp_path, capsys, argv):
    _write(tmp_path, _call(RECENT))
    (path,) = tmp_path.glob(".claude/projects/*/s.jsonl")
    path.chmod(0)
    _assert_error(_run(tmp_path, capsys, [make_sign()], *argv))


@pytest.mark.parametrize("argv", [[], ["--check", "all"]])
def test_missing_transcripts_are_an_error(tmp_path, capsys, argv):
    _assert_error(_run(tmp_path, capsys, [make_sign()], *argv))


@pytest.mark.parametrize(
    "argv", [["--hours", "0"], ["--hours", "-1"], ["--hours", "x"], ["--judged", "boom_sign"], ["--judged", "boom_sign", "maybe"], ["--chec", "all"]]
)
def test_usage_errors(tmp_path, capsys, argv):
    paths = SignPaths(home=tmp_path, signs_file=write_signs(tmp_path / "signs.json", make_sign()))
    with pytest.raises(SystemExit) as exit_info:
        run_recurrence_patterns_cli(argv, paths=paths, now=NOW)
    printed = capsys.readouterr()
    assert exit_info.value.code == 2 and printed.out == "" and "usage" in printed.err


def test_the_signs_and_the_cuts_in_the_repo_can_be_read(tmp_path, capsys):
    _write(tmp_path, [])
    code, out = _run_paths(SignPaths(home=tmp_path), capsys)
    assert (code, out["output_state"], out["hits"]) == (0, "nothing_new", {})


def test_the_transcripts_of_another_project_are_not_searched(tmp_path, capsys):
    _write(tmp_path, _call(RECENT))
    assert _hits(tmp_path, capsys) == 1
    (folder,) = tmp_path.glob(".claude/projects/*")
    folder.rename(folder.with_name(f"{str(tmp_path).replace('/', '-')}-NN-notes"))
    assert _hits(tmp_path, capsys) == 0


# --- what was cut from NN's programs ---

OPTION, COMMAND, OLD_TOOL_OPTION = "cut:nn-gdocs:--min-col", "cut:nn-gdocs:nosuchcommand", "cut:nn.a.tool:--old"
MODULE, MCP_TOOL = "cut:nn.a.b", "cut:SERVER:NAME"
CUTS = [
    make_cut(),
    make_cut(kind="command", name="nosuchcommand"),
    make_cut(name="--old", program="python -m nn.a.tool"),
    make_cut(kind="module", name="nn.a.b", program=""),
    make_cut(kind="MCP_tool", name="NAME", program="SERVER"),
]


@pytest.mark.parametrize(
    ("text", "hit"),
    [
        ("Exit code 2\nusage: nn-gdocs [-h] [--account NAME]\n                COMMAND ...\nnn-gdocs: error: unrecognized arguments: --min-col 3", OPTION),
        ("nn-gdocs: error: unrecognized arguments: --other 1 --min-col=3 --last", OPTION),
        (r"nn-gdocs: error: unrecognized arguments: --grep \brelease\b --min-col 3", OPTION),
        ("nn-gdocs: error: unrecognized arguments: --min-col-width 3", None),
        ("nn-gdocs: error: unrecognized arguments: --other\nThe table has --min-col 3", None),
        ('{"a": "nn-gdocs: error: unrecognized arguments: --other", "b": "tool: error: unrecognized arguments: --min-col 3"}', None),
        ("nn-gdocs: error: unrecognized arguments: --the--min-col", None),
        ("other-tool: error: unrecognized arguments: --min-col 3", None),
        ("fake-nn-gdocs: error: unrecognized arguments: --min-col 3", None),
        ("nn-gdocs: error: argument --min-col: expected one argument", None),
        ("python -m nn.a.tool: error: unrecognized arguments: --old", OLD_TOOL_OPTION),
        ("python -m nn.a.tool2: error: unrecognized arguments: --old", None),
        ("nn-gdocs: error: argument command: invalid choice: 'nosuchcommand' (choose from auth, read)", COMMAND),
        ("nn-gdocs: error: argument command: invalid choice: 'nosuchcommands' (choose from auth, read)", None),
        ("nn-gdocs: error: argument command: invalid choice: 'raed' (choose from 'nosuchcommand', 'read')", None),
        ("other-tool: error: argument command: invalid choice: 'nosuchcommand' (choose from auth, read)", None),
        ("/home/x/python: No module named nn.a.b", MODULE),
        ("Traceback (most recent call last):\n  File \"x.py\", line 1\nModuleNotFoundError: No module named 'nn.a.b'", MODULE),
        ("ModuleNotFoundError: No module named 'nn.a.b.part'", MODULE),
        ('No module named "nn.a.b"', MODULE),
        ("ImportError: cannot import name 'b' from 'nn.a' (/path)", MODULE),
        ("/home/x/python: No module named nn.a.bc", None),
        ("ModuleNotFoundError: No module named 'nn.a'", None),
        ("ImportError: cannot import name 'b' from 'nn.other' (/path)", None),
        ("ImportError: cannot import name 'bc' from 'nn.a' (/path)", None),
        ("<tool_use_error>Error: No such tool available: mcp__SERVER__NAME</tool_use_error>", MCP_TOOL),
        ("No such tool available: mcp__other-server__NAME", MCP_TOOL),
        ("No such tool available: mcp__SERVER__NAME_ALL", None),
        ("No such tool available: mcp__SERVER__NAME-reply", None),
        ("No such tool available: mcp__SERVER__THE_NAME", None),
    ],
)
def test_an_error_about_a_cut_name_is_a_hit_of_that_cut_alone(tmp_path, capsys, text, hit):
    _write(tmp_path, [*_call(RECENT, text, 1), *_call(RECENT, text, 2, failed=False), _said(RECENT, text, 3)])
    code, out = _run(tmp_path, capsys, [], cuts=CUTS)
    assert (code, out["hits"]) == ((1, {hit: 2}) if hit else (0, {}))  # in the result of a failed and of another call


def test_a_cut_is_searched_for_from_2_hours_to_60_days_after_it(tmp_path, capsys):
    second = timedelta(seconds=1)
    cut = NOW - timedelta(days=70)
    times = {"early": 2 * HOUR - second, "first": 2 * HOUR, "last": 60 * 24 * HOUR - second, "late": 60 * 24 * HOUR}
    for number, (agent, after) in enumerate(times.items()):
        _write(tmp_path, _call(cut + after, "nn-gdocs: error: unrecognized arguments: --min-col 3", number), agent=agent)
    code, out = _run(tmp_path, capsys, [], "--hours", "2000", cuts=[make_cut(cut=cut.isoformat())])
    assert (code, out["hits"]) == (1, {OPTION: 2})
    assert [agent in out["entry"] for agent in times] == [False, True, True, False]


def test_the_entry_tells_whom_to_ask_about_a_cut_until_it_is_judged_right(tmp_path, capsys):
    error = "nn-gdocs: error: unrecognized arguments: --env KEY=hunter2 --min-col hunter2"
    _write(tmp_path, [*_call(RECENT, error, 1), *_call(RECENT, "No module named nn.a.b", 2)])
    _, out = _run(tmp_path, capsys, [], cuts=CUTS)
    assert "hunter2" not in out["entry"]  # another argument can be a password
    for part in ("PR 87654", "valve_manager", *(f"nn.operations.maintenance.recurrence_patterns --judged {cut}" for cut in (OPTION, MODULE))):
        assert part in out["entry"], part
    code, out = _run(tmp_path, capsys, [], "--judged", OPTION, "right", cuts=CUTS)
    assert (code, out["output_state"], read_counts(tmp_path)[OPTION]["right"]) == (0, "recorded", 1)
    code, out = _run(tmp_path, capsys, [], cuts=CUTS)
    assert (code, out["hits"]) == (1, {OPTION: 1, MODULE: 1})
    assert MODULE in out["entry"] and OPTION not in out["entry"]


@pytest.mark.parametrize(
    "bad",
    [
        *({name: value for name, value in make_cut().items() if name != field} for field in make_cut()),
        make_cut(owner=7),
        make_cut(kind="flag"),
        make_cut(name=""),
        make_cut(program=""),
        make_cut(cut="yesterday"),
        "not an object",
    ],
)
def test_a_bad_cut_is_an_error_that_names_its_number_but_check_goes_on(tmp_path, capsys, bad):
    _write(tmp_path, _call(datetime.fromisoformat(make_sign()["known_case"])))
    cuts = [make_cut(name="--fine"), bad]
    code, out = _run(tmp_path, capsys, [make_sign()], cuts=cuts)
    assert (code, out["output_state"]) == (2, "error")
    path = str(tmp_path / "cuts.json")
    assert any(path in reason and "2" in reason.replace(path, "") for reason in out["reasons"])
    assert _run(tmp_path, capsys, [make_sign()], "--check", "all", cuts=cuts)[0] == 0


@pytest.mark.parametrize("text", [None, "{oops", json.dumps(make_cut()), json.dumps([make_cut(), make_cut(report="PR 1")])])
def test_an_unusable_file_of_cuts_is_named(tmp_path, capsys, text):
    _write(tmp_path, _call(RECENT))
    paths = SignPaths(home=tmp_path, signs_file=write_signs(tmp_path / "signs.json", make_sign()), cut_names_file=tmp_path / "cuts.json")
    if text is not None:
        paths.cut_names_file.write_text(text)
    _assert_error(_run_paths(paths, capsys), "cuts.json")
