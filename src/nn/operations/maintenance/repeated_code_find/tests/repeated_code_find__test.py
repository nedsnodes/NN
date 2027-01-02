"""repeated_code_find: which repeats are due, that nothing is judged twice or lost, and when the next round starts."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.repeated_code_find.repeated_code_find import run_repeated_code_find_cli

Json = dict[str, Any]
NOW = datetime(2026, 12, 28, 12, tzinfo=UTC)
WEEK = timedelta(days=7)

FUNCTION = """
def sum_paid_orders(orders, rate):
    total = 0
    count = 0
    for order in orders:
        if order.paid:
            total += order.amount * rate
            count += 1
        else:
            report_unpaid(order, level=2)
    average = total / max(count, 1)
    if average > 100:
        average = round(average, 2)
    save_report(total, average)
    return total
"""
# The same with other variables, constants, docstring, comments and layout.
FUNCTION_IN_OTHER_WORDS = '''
def add_up_invoices(invoices, factor):
    """Add up what was paid."""
    result = 5
    number = 7

    for invoice in invoices:  # each of them
        if invoice.paid:
            result += (
                invoice.amount * factor
            )
            number += 3
        else:
            report_unpaid(invoice, level=9)
    mean = result / max(number, 8)
    if mean > 250:
        mean = round(mean, 4)
    save_report(result, mean)
    return result
'''
OTHER_FUNCTION = """
def read_settings(path):
    settings = {}
    with path.open() as file:
        for line in file:
            name, _, value = line.partition("=")
            if not value:
                raise ValueError(line)
            while name.startswith(" "):
                name = name[1:]
            settings[name] = value
    settings.setdefault("color", "red")
    del settings["old"]
    return settings
"""
BLOCK = """
    kept = []
    for line in {source}:
        if line and line[0] != "#":
            kept.append(line.strip())
    size = len(kept)
    if size > 10:
        kept = kept[:10]
        size = 10
    middle = kept[size // 2]
"""
# Three functions that share only the block: what stands right before and after it differs.
BLOCK_USERS = [
    f"def find_middle(text):\n    rows = text.split()\n{BLOCK.format(source='rows')}    return middle\n",
    f"def show(path, width):\n    with path.open() as file:\n        data = file.readlines()\n{BLOCK.format(source='data')}    print(middle * width)\n",
    f"def measure(page):\n    names = page.names\n{BLOCK.format(source='names').replace('strip', 'lower')}    page.middle = {{1: middle}}\n    del page.names\n",
]


class Checkout:
    """A home folder whose NN is a Git repo, and the command run on it."""

    def __init__(self, home: Path, capsys: pytest.CaptureFixture[str], empty_repo: Path) -> None:
        self.home, self.repo, self.capsys, self.now = home, home / "NN", capsys, NOW
        self.records = home / ".local/state/nn-agents/maintenance_manager/repeated_code_find"
        shutil.copytree(empty_repo, self.repo)

    def git(self, *arguments: str) -> None:
        subprocess.run(["git", "-C", str(self.repo), *arguments], check=True, capture_output=True)

    def write(self, name: str, text: str) -> None:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        self.git("add", name)

    def edit(self, name: str, old: str, new: str) -> None:
        """Change a file on the disk only."""
        text = (self.repo / name).read_text()
        assert old in text
        (self.repo / name).write_text(text.replace(old, new))

    def files(self) -> dict[Path, bytes]:
        return {path: path.read_bytes() for path in self.home.rglob("*") if path.is_file()}

    def run(self, *arguments: str) -> tuple[int, Json]:
        code = run_repeated_code_find_cli(list(arguments), home=self.home, now=lambda: self.now)
        out, err = self.capsys.readouterr()
        assert "Traceback" not in err and (code == 0) == (err == "")
        return code, json.loads(out)

    def list(self, *arguments: str) -> Json:
        """What list prints, after a check that it writes nothing and prints the same again."""
        before = self.files()
        code, listed = self.run("list", *arguments)
        assert (code, listed["output_state"]) == ((1, "due_listed") if listed["groups"] else (0, "nothing_due"))
        assert self.run("list", *arguments) == (code, listed)
        assert self.files() == before
        repeats = [repeat for group in listed["groups"] for repeat in group["repeats"]]
        assert all((repeat["similarity"] is None) == (repeat["found_by"] in ("block", "same_name")) for repeat in repeats)
        return listed

    def repeats(self, *arguments: str) -> list[Json]:
        return [repeat for group in self.list(*arguments)["groups"] for repeat in group["repeats"]]

    def pairs(self, *arguments: str) -> list[Json]:
        return [repeat for repeat in self.repeats(*arguments) if repeat["found_by"] == "similar_functions"]

    def blocks(self) -> list[Json]:
        return [repeat for repeat in self.repeats() if repeat["found_by"] == "block"]

    def equal_names(self, *arguments: str) -> list[Json]:
        return [repeat for repeat in self.repeats(*arguments) if repeat["found_by"] == "same_name"]

    def record(self, verdicts: object, *arguments: str) -> tuple[int, Json]:
        path = self.home / "verdicts.json"
        path.write_text(verdicts if isinstance(verdicts, str) else json.dumps(verdicts))
        return self.run("record_verdicts", str(path), *arguments)

    def judge_all(self, verdict: str = "leave_apart", *arguments: str) -> Json:
        code, recorded = self.record([judge(group["group"], verdict) for group in self.list(*arguments)["groups"]], *arguments)
        assert (code, recorded["output_state"], recorded["groups_left"]) == (0, "recorded", 0)
        assert self.list(*arguments)["groups"] == []
        return recorded


def judge(group: str, verdict: str = "leave_apart") -> Json:
    return {"group": group, "verdict": verdict, "reason": "They change apart."}


def get_files(repeat: Json) -> list[str]:
    return sorted(place.split(":")[0] for place in repeat["places"])


def get_lines(place: str) -> range:
    start, end = place.split(":")[1].split()[0].split("-")
    return range(int(start), int(end) + 1)


@pytest.fixture(scope="module")
def empty_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A Git repo without files. Each test gets a copy."""
    repo = tmp_path_factory.mktemp("empty_repo")
    subprocess.run(["git", "init", "--quiet", str(repo)], check=True, capture_output=True)
    return repo


@pytest.fixture
def checkout(tmp_path: Path, capsys: pytest.CaptureFixture[str], empty_repo: Path) -> Checkout:
    return Checkout(tmp_path, capsys, empty_repo)


def test_the_ordinary_way_from_list_to_verdict(checkout: Checkout) -> None:
    checkout.write("src/a.py", f"import os\n{FUNCTION}")
    checkout.write("src/b.py", f"{OTHER_FUNCTION}\n{FUNCTION_IN_OTHER_WORDS}")
    listed = checkout.list()
    assert (listed["next_round_at"], listed["empty_rounds"], len(listed["groups"])) == (None, 0, 1)
    [pair] = checkout.pairs()
    first, second = sorted(pair["places"])
    assert first.startswith("src/a.py:3-16") and "sum_paid_orders" in first
    last_line = len((checkout.repo / "src/b.py").read_text().splitlines())
    assert second.startswith(f"src/b.py:{last_line - 17}-{last_line}") and "add_up_invoices" in second
    assert pair["why_due"] == "new" and 0 < pair["similarity"] <= 1 and "earlier_verdict" not in pair
    group = listed["groups"][0]["group"]
    code, recorded = checkout.record([judge(group, "merge")])
    assert (code, recorded["output_state"], recorded["round_result"], recorded["groups_left"]) == (0, "recorded", "found", 0)
    after = checkout.list()
    assert after["groups"] == []
    for result in (recorded, after):
        assert (datetime.fromisoformat(result["next_round_at"]), result["empty_rounds"]) == (NOW + WEEK / 2, 0)


def test_a_block_is_listed_with_all_its_copies(checkout: Checkout) -> None:
    for number, user in enumerate(BLOCK_USERS):
        checkout.write(f"{number}.py", user)
    twice = f"{BLOCK.format(source='a')}    yield middle\n{BLOCK.format(source='b')}    raise ValueError(middle)\n"
    checkout.write("twice.py", f"def twice(a, b):\n    assert b\n{twice}")
    [block] = checkout.blocks()
    assert get_files(block) == ["0.py", "1.py", "2.py", "twice.py", "twice.py"]
    assert len(set(block["places"])) == 5


def test_a_row_of_like_statements_is_no_copy_of_itself(checkout: Checkout) -> None:
    row = "".join(
        f'    parser.add_argument("--{name}", help="{name}")\n' for name in ("color", "width", "speed", "depth", "level", "shape", "title", "style", "order")
    )
    checkout.write("a.py", f"def read_options(parser):\n{row}    return parser.parse_args()\n")
    alone = checkout.repeats()
    checkout.write("b.py", f"def show_help(parser, file):\n    with file.open() as text:\n        parser.epilog = text.read()\n{row}    parser.print_help()\n")
    together = checkout.repeats()
    assert ["a.py", "b.py"] in [sorted(set(get_files(repeat))) for repeat in together]
    for repeat in alone + together:
        lines = [(place.split(":")[0], line) for place in repeat["places"] for line in get_lines(place)]
        assert len(lines) == len(set(lines)), repeat["places"]


def test_a_block_is_listed_though_a_larger_one_around_it_calls_other_functions(checkout: Checkout) -> None:
    different_calls = {
        "a.py": ["open_page", "draw_frame", "paint_border", "add_title", "set_font", "print_footer", "close_page", "send_mail"],
        "b.py": ["lock_door", "count_guests", "wash_dishes", "feed_cat", "water_plants", "start_car", "pay_bill", "call_taxi"],
    }
    ends = {"a.py": "    return middle\n", "b.py": "    print(middle * 2)\n"}
    for name, functions in different_calls.items():
        calls = "".join(f"    {function}(rows)\n" for function in functions)
        checkout.write(name, f"def work_{name[0]}(rows):\n{calls}{BLOCK.strip(chr(10)).format(source='rows')}\n{ends[name]}")
    [block] = checkout.blocks()
    assert get_files(block) == ["a.py", "b.py"]
    block_start = (checkout.repo / "a.py").read_text().splitlines().index("    kept = []") + 1
    for place in block["places"]:
        start = int(place.split(":")[1].split("-")[0])
        assert 2 < start <= block_start  # the whole smaller block, but not the larger one, which starts at line 2


def test_a_block_starts_below_the_docstring(checkout: Checkout) -> None:
    functions = {
        "a.py": ("Find the middle.", "    return middle\n"),
        "b.py": ("Find the middle.", "    with open(middle) as file:\n        print(file.read())\n"),
        "c.py": ("Say what is there.", "    while middle:\n        middle = middle[1:]\n    raise ValueError(size)\n"),
    }
    for name, (docstring, end) in functions.items():
        checkout.write(name, f'def work_{name[0]}(rows):\n    """{docstring}"""{BLOCK.format(source="rows")}{end}')
    [block] = checkout.blocks()
    assert sorted(place.split("-")[0] for place in block["places"]) == ["a.py:3", "b.py:3", "c.py:3"]


def test_functions_with_equal_names_are_one_repeat(checkout: Checkout) -> None:
    checkout.write("a.py", "def find_page(name):\n    return name\n")
    checkout.write("b.py", "import os\n\n\nasync def find_page():\n    print(1)\n    print(2)\n")
    checkout.write("src/c.py", "def find_page(a, b):\n    raise ValueError(a)\n")
    [names] = checkout.repeats()
    places = sorted(names["places"])
    assert [place.split()[0] for place in places] == ["a.py:1-2", "b.py:4-6", "src/c.py:1-2"] and all("find_page" in place for place in places)
    assert (names["found_by"], names["why_due"], names["similarity"]) == ("same_name", "new", None)
    checkout.judge_all()
    checkout.edit("a.py", "return name", "return open(name).read()")
    assert checkout.repeats() == []
    checkout.write("d.py", "def find_page():\n    pass\n")
    [names] = checkout.repeats()
    assert get_files(names) == ["a.py", "b.py", "d.py", "src/c.py"]
    assert names["why_due"] == "new" and "earlier_verdict" not in names
    checkout.judge_all("merge")
    checkout.edit("b.py", "find_page", "find_sheet")
    [names] = checkout.repeats()
    assert get_files(names) == ["a.py", "d.py", "src/c.py"]
    assert names["why_due"] == "new" and "earlier_verdict" not in names


def test_names_that_are_no_hint(checkout: Checkout) -> None:
    functions = "def main():\n    pass\n\n\ndef build_parser():\n    pass\n\n\ndef test_page():\n    pass\n"
    method = "\n\nclass Page{0}:\n    def find_page(self):\n        pass\n\n\ndef outer_{0}():\n    def find_line():\n        pass\n\n    return find_line\n"
    for name in ("a", "b"):
        checkout.write(f"{name}.py", functions + method.format(name))
    checkout.write("c.py", "def find_page():\n    pass\n\n\ndef find_line():\n    pass\n")
    checkout.write("twice.py", "def load():\n    pass\n\n\ndef load():\n    pass\n")  # one file only
    checkout.write("tests/c.py", "def load():\n    pass\n")
    assert checkout.repeats() == []
    assert checkout.equal_names("--tests") == []


def test_what_is_no_repeat(checkout: Checkout) -> None:
    checkout.write("a.py", FUNCTION)
    checkout.write("other.py", OTHER_FUNCTION)
    checkout.write("small.py", "def one(a):\n    b = a.c + 1\n    return b\n\n\ndef two(a):\n    b = a.c + 1\n    return b\n")
    inside = FUNCTION.replace("\n", "\n    ")
    checkout.write("nested.py", f"def outer(level):{inside.replace('save_report', 'keep').replace('paid', 'sent').replace('amount', 'size')}\n")
    checkout.write("copy.txt", FUNCTION)
    (checkout.repo / "not_in_git.py").write_text(FUNCTION)
    (checkout.repo / "link.py").symlink_to("a.py")
    checkout.git("add", "link.py")
    checkout.write("deleted.py", FUNCTION)
    (checkout.repo / "deleted.py").unlink()
    assert [repeat for repeat in checkout.repeats() if get_files(repeat) != ["a.py", "nested.py"]] == []


def test_tests_and_other_code_are_kept_apart(checkout: Checkout) -> None:
    tests = ["conftest.py", "src/a__test.py", "src/tests/helper.py", "src/test/helper.py", "src/page.test.py"]
    code = ["src/a.py", "src/tests_of_speed.py", "src/run_combined_test.py", "src/latest/a.py", "src/contest.py"]
    for name in tests + code:
        checkout.write(name, FUNCTION)
    assert {file for repeat in checkout.repeats() for file in get_files(repeat)} == set(code)
    assert {file for repeat in checkout.repeats("--tests") for file in get_files(repeat)} == set(tests)
    checkout.judge_all()
    assert (checkout.records / "code.jsonl").exists() and not (checkout.records / "tests.jsonl").exists()
    assert len(checkout.pairs("--tests")) == 10
    checkout.judge_all("leave_apart", "--tests", "--repo", str(checkout.repo))
    assert (checkout.records / "tests.jsonl").exists()


def test_a_judged_pair_is_due_again_only_after_a_change_that_counts(checkout: Checkout) -> None:
    checkout.write("a.py", FUNCTION)
    checkout.write("b.py", FUNCTION_IN_OTHER_WORDS)
    group = checkout.list()["groups"][0]["group"]
    checkout.edit("a.py", "\ndef", "\nimport os\n\n\ndef")
    assert checkout.list()["groups"][0]["group"] == group
    checkout.judge_all()
    checkout.edit("a.py", "import os", '"""Text."""\nimport os\nimport re')
    checkout.edit("a.py", "count", "number")
    checkout.edit("a.py", "100", "300")
    assert checkout.repeats() == []
    for old, new in (("save_report", "store_report"), ("order.amount", "order.price"), ("level=", "depth=")):
        checkout.edit("a.py", old, new)
        [pair] = checkout.pairs()
        assert pair["why_due"] == "content_changed"
        assert pair["earlier_verdict"] == {"verdict": "leave_apart", "reason": "They change apart."}
        checkout.judge_all()
    checkout.edit("a.py", "sum_paid_orders", "sum_orders")
    [pair] = checkout.pairs()
    assert pair["why_due"] == "new"


def test_a_repeat_judged_by_an_older_check_is_due(checkout: Checkout) -> None:
    checkout.write("a.py", FUNCTION)
    checkout.write("b.py", FUNCTION_IN_OTHER_WORDS)
    checkout.judge_all("merge")
    record = checkout.records / "code.jsonl"
    lines = [json.loads(line) for line in record.read_text().splitlines()]
    older = [line | {"check_version": line["check_version"] - 1} if "check_version" in line else line for line in lines]
    record.write_text("".join(f"{json.dumps(line)}\n" for line in older))
    repeats = checkout.repeats()
    assert repeats and {repeat["why_due"] for repeat in repeats} == {"check_changed"}
    assert all(repeat["earlier_verdict"]["verdict"] == "merge" for repeat in repeats)


def test_a_new_copy_of_judged_code_is_due(checkout: Checkout) -> None:
    checkout.write("a.py", FUNCTION)
    checkout.write("b.py", FUNCTION_IN_OTHER_WORDS)
    checkout.write("0.py", BLOCK_USERS[0])
    checkout.write("1.py", BLOCK_USERS[1])
    assert len(checkout.list()["groups"]) == 2
    checkout.judge_all()
    checkout.write("c.py", FUNCTION.replace("sum_paid_orders", "third"))
    assert sorted(get_files(pair) for pair in checkout.pairs()) == [["a.py", "c.py"], ["b.py", "c.py"]]
    assert len(checkout.list()["groups"]) == 1
    checkout.judge_all()
    checkout.write("2.py", BLOCK_USERS[2])
    [block] = checkout.blocks()
    assert get_files(block) == ["0.py", "1.py", "2.py"]
    assert block["why_due"] == "new" and "earlier_verdict" not in block
    checkout.judge_all()
    checkout.edit("0.py", "size > 10", "size >= 10")  # two copies are left
    [block] = checkout.blocks()
    assert get_files(block) == ["1.py", "2.py"] and block["why_due"] == "new"
    checkout.judge_all()
    for name in ("1.py", "2.py"):
        checkout.edit(name, "size = 10", "size += 10")
    [block] = checkout.blocks()
    assert get_files(block) == ["1.py", "2.py"]
    assert block["why_due"] == "new" and "earlier_verdict" not in block


def test_rounds_and_the_wait_after_them(checkout: Checkout) -> None:
    checkout.write("a.py", FUNCTION + OTHER_FUNCTION + BLOCK_USERS[0])
    checkout.write("b.py", FUNCTION_IN_OTHER_WORDS + OTHER_FUNCTION.replace("read_settings", "load") + BLOCK_USERS[1])
    groups = [group["group"] for group in checkout.list()["groups"]]
    assert len(groups) == 3
    code, first = checkout.record([judge(groups[0])])
    assert (code, first["round_result"], first["groups_left"], first["empty_rounds"]) == (0, "cut_off", 2, 0)
    assert [group["group"] for group in checkout.list()["groups"]] == groups[1:]
    checkout.now += WEEK
    empty = checkout.judge_all()
    assert (empty["round_result"], empty["empty_rounds"], datetime.fromisoformat(empty["next_round_at"])) == ("empty", 1, checkout.now + 2 * WEEK)
    checkout.now += WEEK
    checkout.write("c.py", FUNCTION.replace("sum_paid_orders", "third") + BLOCK_USERS[2])
    groups = [group["group"] for group in checkout.list()["groups"]]
    assert len(groups) == 2
    _, found = checkout.record([judge(groups[0], "merge")])
    assert (found["round_result"], found["groups_left"], found["empty_rounds"]) == ("found", 1, 0)
    assert datetime.fromisoformat(checkout.list()["next_round_at"]) == checkout.now + WEEK
    waits = [("merge", 3.5), ("merge", 2), ("merge", 2), ("leave_apart", 4), ("leave_apart", 8), ("leave_apart", 16), ("leave_apart", 30)]
    for number, (verdict, days) in enumerate(waits):
        checkout.now += timedelta(hours=1)
        checkout.write(f"copy_{number}.py", FUNCTION.replace("sum_paid_orders", f"copy_{number}"))
        assert datetime.fromisoformat(checkout.judge_all(verdict)["next_round_at"]) == checkout.now + timedelta(days=days), number


def test_the_wait_between_rounds_for_the_tests_of_NN_is_always_30_days(checkout: Checkout) -> None:
    shop = add_project(checkout, "shop")
    (shop / "tests").mkdir()
    for name in ("a.py", "b.py"):
        (shop / name).rename(shop / "tests" / name)
    subprocess.run(["git", "-C", str(shop), "add", "--all"], check=True, capture_output=True)
    checkout.write("tests/a.py", FUNCTION + OTHER_FUNCTION)
    checkout.write("tests/b.py", FUNCTION_IN_OTHER_WORDS + OTHER_FUNCTION.replace("read_settings", "load"))
    groups = [group["group"] for group in checkout.list("--tests")["groups"]]
    rounds = [checkout.record([judge(groups[0])], "--tests")[1]]  # cut off
    for number, verdict in enumerate(["merge", "merge", "leave_apart", "leave_apart"]):
        checkout.write(f"tests/copy_{number}.py", FUNCTION.replace("sum_paid_orders", f"copy_{number}"))
        checkout.now += timedelta(hours=1)
        rounds.append(checkout.judge_all(verdict, "--tests"))
    assert [(each["round_result"], each["empty_rounds"]) for each in rounds] == [("cut_off", 0), ("found", 0), ("found", 0), ("empty", 1), ("empty", 2)]
    waits = [datetime.fromisoformat(each["next_round_at"]) - NOW - timedelta(hours=number) for number, each in enumerate(rounds)]
    assert waits == [timedelta(days=30)] * 5
    assert checkout.list("--tests")["next_round_at"] == rounds[-1]["next_round_at"]
    # Another project's tests have the ordinary wait.
    assert datetime.fromisoformat(checkout.judge_all("merge", "--project", "shop", "--tests")["next_round_at"]) == checkout.now + WEEK / 2


def test_verdicts_on_what_is_not_due_now_are_refused_together(checkout: Checkout) -> None:
    checkout.write("a.py", FUNCTION + OTHER_FUNCTION)
    checkout.write("b.py", FUNCTION_IN_OTHER_WORDS + OTHER_FUNCTION.replace("read_settings", "load"))
    before = [group["group"] for group in checkout.list()["groups"]]
    checkout.edit("a.py", "save_report", "store_report")
    now_due = [group["group"] for group in checkout.list()["groups"]]
    [stale], [good] = set(before) - set(now_due), set(before) & set(now_due)
    code, refused = checkout.record([judge(good), judge(stale), judge("0123456789")])
    assert (code, refused["output_state"]) == (1, "refused")
    reasons = " ".join(refused["reasons"])
    assert stale in reasons and "0123456789" in reasons and good not in reasons
    assert not checkout.records.exists()
    checkout.record([judge(good)])
    recorded = checkout.files()
    assert checkout.record([judge(good)])[1]["output_state"] == "refused"
    assert checkout.files() == recorded


WRONG_FORMS: dict[str, Any] = {
    "not JSON": "[{",
    "no list": judge("ID"),
    "an empty list": [],
    "no object": ["ID"],
    "a misspelled verdict": [judge("ID", "leave_appart")],
    "an empty reason": [judge("ID") | {"reason": ""}],
    "no reason": [{"group": "ID", "verdict": "merge"}],
    "no group": [{"verdict": "merge", "reason": "They are one."}],
    "the group twice": [judge("ID")],
}


@pytest.mark.parametrize("form", WRONG_FORMS.values(), ids=WRONG_FORMS.keys())
def test_a_wrong_form_records_nothing(checkout: Checkout, form: Any) -> None:
    checkout.write("a.py", FUNCTION + OTHER_FUNCTION)
    checkout.write("b.py", FUNCTION_IN_OTHER_WORDS + OTHER_FUNCTION.replace("read_settings", "load"))
    first, second = [group["group"] for group in checkout.list()["groups"]]
    text = form if isinstance(form, str) else json.dumps(form)
    if form == [judge("ID")]:
        text = json.dumps([judge(second), judge(first), judge(second)])
    elif isinstance(form, list) and form:
        text = json.dumps([judge(first), *form])  # the good one isn't recorded either
    code, result = checkout.record(text.replace('"ID"', json.dumps(second)))
    assert code == 2 and result["reasons"]
    assert not checkout.records.exists()


def test_what_cannot_be_read_is_named(checkout: Checkout, tmp_path: Path) -> None:
    checkout.write("a.py", FUNCTION)
    checkout.write("b.py", FUNCTION)
    no_checkout = tmp_path / "no_checkout"
    no_checkout.mkdir()
    code, result = checkout.run("list", "--repo", str(no_checkout))
    assert code == 2 and str(no_checkout) in " ".join(result["reasons"])
    checkout.write("broken.py", "def (:\n")
    code, result = checkout.run("list")
    assert code == 2 and "broken.py" in " ".join(result["reasons"])
    checkout.write("broken.py", "")
    checkout.judge_all()
    record = checkout.records / "code.jsonl"
    record.write_text(f"{record.read_text()}{{half\n")
    code, result = checkout.run("list")
    assert code == 2 and str(record) in " ".join(result["reasons"])


def add_project(checkout: Checkout, name: str, **changes: Any) -> Path:
    """Add a project to projects.json, with a checkout of its own that holds one repeat. A key whose change is ... is left out."""
    repo = checkout.home / "Projects" / name
    subprocess.run(["git", "init", "--quiet", str(repo)], check=True, capture_output=True)
    for file, text in (("a.py", FUNCTION), ("b.py", FUNCTION_IN_OTHER_WORDS)):
        (repo / file).write_text(text)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    project = {"repo": f"Projects/{name}", "typescript": None, "judge": f"{name}_manager"} | changes
    path = checkout.records / "projects.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    projects = json.loads(path.read_text()) if path.exists() else {}
    path.write_text(json.dumps(projects | {name: {key: value for key, value in project.items() if value is not ...}}))
    return repo


def test_each_project_has_its_own_code_and_record(checkout: Checkout) -> None:
    checkout.write("a.py", FUNCTION)  # the same repeat as in the two projects
    checkout.write("b.py", FUNCTION_IN_OTHER_WORDS)
    add_project(checkout, "shop")
    garden = add_project(checkout, "garden", repo=str(checkout.home / "Projects/garden"))
    (garden / "a.py").rename(garden / "c.py")
    subprocess.run(["git", "-C", str(garden), "add", "--all"], check=True, capture_output=True)
    assert [get_files(pair) for pair in checkout.pairs("--project", "garden")] == [["b.py", "c.py"]]
    checkout.judge_all("merge", "--project", "shop")
    assert (checkout.records / "projects/shop/code.jsonl").exists() and not (checkout.records / "code.jsonl").exists()
    for others in ((), ("--project", "garden")):
        listed = checkout.list(*others)
        assert len(listed["groups"]) == 1 and listed["next_round_at"] is None
    checkout.judge_all()
    assert len(checkout.list("--project", "garden")["groups"]) == 1
    assert checkout.list("--project", "shop")["next_round_at"] != checkout.list("--project", "NN")["next_round_at"]
    # Another checkout of the project has the project's verdicts, not those of NN, whose code it is.
    (checkout.repo / "c.py").write_text(FUNCTION.replace("sum_paid_orders", "third"))
    checkout.git("add", "c.py")
    assert len(checkout.pairs("--project", "shop", "--repo", str(checkout.repo))) == 2


def test_the_files_that_are_not_searched_are_counted_by_ending(checkout: Checkout) -> None:
    checkout.write("a.py", FUNCTION)
    assert checkout.list()["files_not_searched"] == {}
    endings = {".sh": 2, ".css": 1, ".html": 1, ".sql": 3, ".js": 1, ".jsx": 1, ".mjs": 1, ".cjs": 1, ".ts": 2, ".tsx": 1, ".mts": 1, ".cts": 1}
    for ending, count in endings.items():
        for number in range(count):
            checkout.write(f"{'tests' if number else 'src'}/{number}{ending}", "")
    checkout.write("notes.md", "")
    checkout.write("data.json", "{}")
    (checkout.repo / "not_in_git.sh").write_text("")
    assert checkout.list()["files_not_searched"] == endings


@pytest.mark.parametrize(
    ("name", "changes", "named"),
    [
        ("garden", {}, "garden"),
        ("shop", {"repo": ...}, "repo"),
        ("shop", {"typescript": ...}, "typescript"),
        ("shop", {"judge": ...}, "judge"),
        ("shop", {"repo": "Projects/gone"}, "Projects/gone"),
        ("shop", {"typescript": "node_modules/typescript"}, "node_modules/typescript"),
    ],
    ids=["unknown", "no repo", "no typescript", "no judge", "no checkout", "no TypeScript package"],
)
def test_a_project_that_cannot_be_searched_is_an_error(checkout: Checkout, name: str, changes: Json, named: str) -> None:
    repo = add_project(checkout, "shop", **changes)
    (repo / "page.ts").write_text("export const a = 1;\n")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    code, result = checkout.run("list", "--project", name)
    assert code == 2 and named in " ".join(result["reasons"])
    if ... not in changes.values():  # else projects.json itself is wrong
        assert checkout.list()["output_state"] == "nothing_due"  # NN can still be searched


def test_without_projects_json_there_is_only_NN(checkout: Checkout) -> None:
    code, result = checkout.run("list", "--project", "shop")
    assert code == 2 and "shop" in " ".join(result["reasons"])
    assert checkout.run("list", "--project", "NN")[0] == 0
