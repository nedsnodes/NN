"""json_file__common: records come back as they were written, also from several programs at once, and a bad file is refused."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from nn.common.json_file__common import append_json_line, read_JSON_file, read_json_lines

APPEND_AT_THE_SAME_TIME = """
import sys, time
from pathlib import Path
from nn.common.json_file__common import append_json_line
folder, name = Path(sys.argv[1]), sys.argv[2]
(folder / f"ready_{name}").touch()
while not (folder / "go").exists():
    time.sleep(0.001)
for number in range(100):
    append_json_line(folder / "shared.jsonl", {"program": name, "number": number, "text": name * 30_000})
"""


def test_append_json_line_adds_one_ASCII_line_that_gives_back_the_record(tmp_path: Path) -> None:
    path = tmp_path / "new" / "folder" / "log.jsonl"
    text = "a\nb\r\u2028c\u0085d \udcff é 😀"
    append_json_line(path, {"text": text, text: [1, None, 2.5]})
    append_json_line(path, {"tuple": (1, 2), 3: True})
    content = path.read_bytes()
    assert content.isascii() and content.endswith(b"\n")
    lines = content.decode().splitlines()
    assert [json.loads(line) for line in lines] == [{"text": text, text: [1, None, 2.5]}, {"tuple": [1, 2], "3": True}]


@pytest.mark.parametrize("last_line", ['{"a": 1}', '{"text": "cut o'], ids=["whole", "cut off"])
def test_append_json_line_starts_a_new_line_after_one_without_an_end(tmp_path: Path, last_line: str) -> None:
    path = tmp_path / "log.jsonl"
    path.write_text(f'{{"first": 1}}\n{last_line}')
    append_json_line(path, {"b": 2})
    append_json_line(path, {"c": 3})
    lines = path.read_text().splitlines()
    assert lines[:2] == ['{"first": 1}', last_line]
    assert [json.loads(line) for line in lines[2:]] == [{"b": 2}, {"c": 3}]


def test_append_json_line_that_fails_creates_nothing(tmp_path: Path) -> None:
    with pytest.raises(TypeError):
        append_json_line(tmp_path / "new" / "log.jsonl", {"good": 1, "at": datetime(2026, 12, 28)})
    assert list(tmp_path.iterdir()) == []
    with pytest.raises(OSError):
        append_json_line(tmp_path, {"a": 1})


def test_lines_that_several_programs_add_at_the_same_time_do_not_mix(tmp_path: Path) -> None:
    names = ["a", "b", "c", "d"]
    programs = [subprocess.Popen([sys.executable, "-c", APPEND_AT_THE_SAME_TIME, str(tmp_path), name]) for name in names]
    try:
        while len(list(tmp_path.glob("ready_*"))) < len(names):
            assert all(program.poll() is None for program in programs)
        (tmp_path / "go").touch()
        assert [program.wait(timeout=60) for program in programs] == [0] * len(names)
    finally:
        for program in programs:
            program.kill()
    records = [json.loads(line) for line in (tmp_path / "shared.jsonl").read_text().splitlines()]
    assert all(record["text"] == record["program"] * 30_000 for record in records)
    for name in names:
        assert [record["number"] for record in records if record["program"] == name] == list(range(100))


def test_read_JSON_file_gives_what_the_file_holds(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text('{"é": [1]}', encoding="utf-8")
    assert read_JSON_file(path, dict, "delete it") == {"é": [1]}
    path.write_text("[1, 2]")
    assert read_JSON_file(path, list, "delete it") == [1, 2]
    with pytest.raises(FileNotFoundError):
        read_JSON_file(tmp_path / "missing.json", dict, "delete it")


@pytest.mark.parametrize(
    ("content", "shape", "error"),
    [(b"{oops", dict, ValueError), (b"", dict, ValueError), (b'{"a": "\xff"}', dict, ValueError), (b"[]", dict, TypeError), (b"{}", list, TypeError)],
    ids=["not JSON", "empty", "not UTF-8", "a list", "a dict"],
)
def test_read_JSON_file_refuses_a_bad_file_and_says_what_to_do(tmp_path: Path, content: bytes, shape: type, error: type[Exception]) -> None:
    path = tmp_path / "state.json"
    path.write_bytes(content)
    with pytest.raises(error) as refused:
        read_JSON_file(path, shape, "delete it to start fresh")
    assert str(path) in str(refused.value) and str(refused.value).endswith("delete it to start fresh")


def test_read_json_lines_gives_the_records_in_order(tmp_path: Path) -> None:
    path = tmp_path / "log.jsonl"
    assert read_json_lines(path) == []
    text = "a\u2028b\u2029c\u0085d é"
    append_json_line(path, {"first": text})
    with path.open("a", encoding="utf-8", newline="") as log:
        log.write("\n" + json.dumps({"second": text}, ensure_ascii=False) + "\n\n" + '{"third": 3}')
    assert read_json_lines(path) == [{"first": text}, {"second": text}, {"third": 3}]


@pytest.mark.parametrize("damaged", ['{"text": "cut o', '{"a": 1}{"b": 2}'], ids=["cut off", "two records"])
def test_read_json_lines_refuses_a_damaged_line_and_says_which(tmp_path: Path, damaged: str) -> None:
    path = tmp_path / "log.jsonl"
    path.write_text("\n" * 40 + '{"a": 1}\n' + damaged + '\n{"c": 3}\n')
    with pytest.raises(ValueError) as refused:
        read_json_lines(path)
    assert "42" in str(refused.value).replace(str(path), "") and str(path) in str(refused.value)
