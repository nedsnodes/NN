"""outside_dependency_test: with a real TypeScript package, repeated_code_find compares JavaScript and TypeScript files as section 27 of
maintenance__contract says. The package is that of the first project in this computer's own projects.json that has one. All code here is made up."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.repeated_code_find.repeated_code_find import run_repeated_code_find_cli
from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import OutsideDependencyFailed

RECORDS = ".local/state/nn-agents/maintenance_manager/repeated_code_find"
ENDINGS = ("js", "jsx", "mjs", "cjs", "ts", "tsx", "mts", "cts")

FUNCTION = """
function sumPaidOrders(orders, rate) {
  let total = 0;
  let count = 0;
  for (const order of orders) {
    if (order.paid) {
      total += order.amount * rate;
      count += 1;
    } else {
      reportUnpaid(order, "late");
    }
  }
  let average = total / Math.max(count, 1);
  if (average > 100) {
    average = roundTo(average, 2);
  }
  saveReport(total, average);
  return total;
}
"""
# The same with other variables, constants, comments and layout, and with types, more parentheses and fewer braces.
FUNCTION_IN_OTHER_WORDS = """
/** Adds up what was paid: 🧾 é. */
export function addUpInvoices(invoices: Invoice[], factor: number): number {
  let result: number = 5;
  let size = 7; // how many
  for (const invoice of invoices) {
    if (invoice.paid) {
      result += (invoice.amount * factor);
      size += 3;
    } else reportUnpaid(invoice, "never");
  }

  let mean = (result / Math.max(size, 8));
  if (mean > 250) mean = roundTo(mean, 4);
  saveReport(result, mean);
  return result;
}
"""
PYTHON = """
def sum_paid_orders(orders, rate):
    total = 0
    count = 0
    for order in orders:
        if order.paid:
            total += order.amount * rate
            count += 1
        else:
            reportUnpaid(order, "late")
    average = total / Math.max(count, 1)
    if average > 100:
        average = roundTo(average, 2)
    saveReport(total, average)
    return total
"""
CALLBACK = """
items.forEach(({item}) => {{
  const page = openPage({item}.url);
  const title = page.title.trim();
  if (!title) throw new Error({item}.url);
  const words = title.split(" ");
  words.sort();
  {item}.cache.set(page.url, words[0]);
  page.close();
  showTitle(title, words.length);
  countPage(page);
  {item}.done = true;
}});
"""
BLOCK = """
  const kept = [];
  for (const line of source) {
    if (line && line[0] !== "#") kept.push(line.trim());
  }
  let size = kept.length;
  if (size > 10) {
    kept.length = 10;
    size = 10;
  }
  const middle = kept[size / 2];
"""


class Project:
    """A home folder whose projects.json has one project, a Git repo, with the real TypeScript package."""

    def __init__(self, home: Path, package: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.home, self.repo, self.capsys = home, home / "shop", capsys
        subprocess.run(["git", "init", "--quiet", str(self.repo)], check=True, capture_output=True)
        (home / RECORDS).mkdir(parents=True)
        (home / RECORDS / "projects.json").write_text(json.dumps({"shop": {"repo": "shop", "typescript": str(package), "judge": "shop_manager"}}))

    def write(self, name: str, text: str) -> None:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", name], check=True, capture_output=True)

    def run(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        code = run_repeated_code_find_cli([*arguments, "--project", "shop"], home=self.home, now=lambda: datetime(2026, 12, 28, 12, tzinfo=UTC))
        return code, json.loads(self.capsys.readouterr().out)

    def list(self, *arguments: str) -> dict[str, Any]:
        code, listed = self.run("list", *arguments)
        require(code in (0, 1), f"list to read the files, but: {listed.get('reasons')}")
        require(listed["files_not_searched"] == {}, f"every file to be searched, but not searched: {listed['files_not_searched']}")
        return listed

    def places(self, found_by: str = "similar_functions", *, tests: bool = False) -> list[list[str]]:
        """FILE:LINE-END of the copies of each due repeat of one kind."""
        repeats = [repeat for group in self.list(*["--tests"] * tests)["groups"] for repeat in group["repeats"]]
        return sorted(sorted(place.split()[0] for place in repeat["places"]) for repeat in repeats if repeat["found_by"] == found_by)

    def judge_all(self) -> None:
        verdicts = [{"group": group["group"], "verdict": "leave_apart", "reason": "They change apart."} for group in self.list()["groups"]]
        (self.home / "verdicts.json").write_text(json.dumps(verdicts))
        code, recorded = self.run("record_verdicts", str(self.home / "verdicts.json"))
        require(code == 0, f"the verdicts to be recorded, but: {recorded}")


def require(condition: object, expected: str) -> None:
    if not condition:
        raise OutsideDependencyFailed(f"not as section 27 of maintenance__contract says: expected {expected}")


@pytest.fixture
def project(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Project:
    own = Path.home() / RECORDS / "projects.json"
    projects = json.loads(own.read_text(encoding="utf-8")).values() if own.exists() else []
    packages = [Path.home() / each["repo"] / each["typescript"] for each in projects if each["typescript"]]
    if not packages:
        pytest.skip("not due: no project on this computer has a TypeScript package")
    return Project(tmp_path, packages[0], capsys)


def test_files_of_every_ending_are_compared_with_each_other_but_not_with_python(project: Project) -> None:
    for ending in ENDINGS:
        project.write(f"{ending}/a.{ending}", FUNCTION.replace("sumPaidOrders", f"sum_{ending}"))
    project.write("a.py", PYTHON)
    pairs = [[place.split(":")[0] for place in pair] for pair in project.places()]
    files = sorted(f"{ending}/a.{ending}" for ending in ENDINGS)
    expected = [[first, second] for first in files for second in files if first < second]
    require(pairs == expected, f"each two of {files} as a pair, but got {pairs}")


def test_what_does_not_count_and_what_does(project: Project) -> None:
    project.write("a.js", FUNCTION)
    project.write("b.ts", FUNCTION_IN_OTHER_WORDS)
    expected = [["a.js:2-19", "b.ts:3-17"]]
    require(project.places() == expected, f"the pair {expected}, but got {project.places()}")
    project.judge_all()
    project.write("b.ts", "// 🧾\n" + FUNCTION_IN_OTHER_WORDS.replace("250", "300").replace("factor: number", "factor: Rate"))
    require(project.places() == [], "a judged pair not to be due after a new comment, constant and type")
    project.write("b.ts", FUNCTION_IN_OTHER_WORDS.replace("saveReport", "storeReport"))
    require(len(project.places()) == 1, "a judged pair to be due after another called function")


def test_callbacks_and_blocks(project: Project) -> None:
    project.write("a.ts", CALLBACK.format(item="item"))
    project.write("b.tsx", "export const view = <p>{name}</p>;\n" + CALLBACK.format(item="entry"))
    require(len(project.places()) == 1, f"the two callbacks as one pair, but got {project.places()}")
    project.judge_all()
    project.write("c.ts", f"function findMiddle(text) {{\n  const source = text.split(',');{BLOCK}  return middle;\n}}\n")
    project.write("d.js", f"function show(path, width) {{\n  using(path);\n  const source = path.rows;{BLOCK}  while (width--) print(middle);\n}}\n")
    blocks = [[place.split(":")[0] for place in block] for block in project.places("block")]
    require(blocks == [["c.ts", "d.js"]], f"the block in c.ts and d.js, but got {blocks}")


def test_an_arrow_function_without_braces_counts_as_one_that_returns(project: Project) -> None:
    checks = "".join(f'  if (!orders.{name}) throw new Error("{name}");\n' for name in ("length", "filter", "map", "sort", "slice"))
    arrow = f"(orders, rate) => {{\n{checks}  const sums = orders.map((order) => order.amount * rate);\n  return addUp(sums);\n}};\n"
    project.write("pick.ts", f"export const pick = {arrow}")
    project.write("choose.ts", f"export const choose = {arrow}")
    require(len(project.places()) == 1, f"the two arrow functions as one pair, but got {project.places()}")
    project.judge_all()
    project.write("pick.ts", f"export const pick = {arrow.replace('order.amount * rate)', '{ return order.amount * rate; })')}")
    require(project.places() == [], f"x => y to count as x => {{ return y; }}, but due is {project.places()}")


def test_tests_and_other_code_are_kept_apart(project: Project) -> None:
    for name in ("a.ts", "b.ts", "a.test.ts", "test/helper.js", "tests/b.tsx"):
        project.write(name, FUNCTION)
    code, tests = ([[place.split(":")[0] for place in pair] for pair in project.places(tests=flag)] for flag in (False, True))
    require(code == [["a.ts", "b.ts"]], f"only a.ts and b.ts as other code, but got {code}")
    require(tests == [["a.test.ts", "test/helper.js"], ["a.test.ts", "tests/b.tsx"], ["test/helper.js", "tests/b.tsx"]], f"the three tests, but got {tests}")


def test_functions_with_equal_names_are_one_repeat(project: Project) -> None:
    project.write("a.ts", "export function findPage(name: string): string {\n  return name;\n}\n")
    project.write("b.js", "function findPage() {\n  log(1);\n  log(2);\n}\n")
    project.write("c.ts", "export class Book {\n  findPage() {\n    return 1;\n  }\n}\n")
    project.write("d.py", "def findPage():\n    pass\n")
    for name in ("e.ts", "f.ts"):
        project.write(name, f"{name[0]}.forEach((item) => {{\n  show(item);\n}});\n")  # callbacks without a name
    names = project.places("same_name")
    require(names == [["a.ts:1-3", "b.js:1-4"]], f"findPage in a.ts and b.js as the only equal name, but got {names}")
