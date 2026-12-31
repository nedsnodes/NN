"""The test of each cut: find the cuts that take out something that an agent needs.

One agent writes for each cut a job that comes out better with the old words, a fresh one does these jobs with the shorter page only, and a judge says
whether it met the point of each. For the points that it missed, a model of another company says whether such a job is ordinary work and what goes wrong
in it without the old words. prose_review__contract, section 9, The test of each cut, says the rest.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from nn.pinfo.prose_review.least_useful_lines_cut.page_cuts import Cut, PageFailedError, UnusableAnswerError, cut_text, show_cut
from nn.pinfo.prose_review.least_useful_lines_cut.page_units import Page

CUTS_PER_WRITER = 15
JOBS_PER_WORKER = 5
JOBS_PER_JUDGE = 20
CUTS_PER_SORTER = 20
CALLS_AT_ONCE = 5
TRIES = 2

Json = dict[str, Any]
Ask = Callable[..., Json]  # ask(kind, **fields of its prompt) gives the answer, or raises PageFailedError


@dataclass(frozen=True)
class NeededCut:
    """A cut that the test keeps out. job and point are None if the job writer left the cut out, harm is None without a verdict of the sorter."""

    cut: Cut
    job: str | None = None
    point: str | None = None
    harm: str | None = None

    def as_json(self, page: Page) -> Json:
        return {"cut": self.cut.old_words(page), "now": self.cut.now, "job": self.job, "point": self.point, "harm": self.harm}


@dataclass
class CutTest:
    needed: list[NeededCut] = field(default_factory=list)  # in the order of the page
    unsorted: int = 0  # how many cuts the sorter was asked about and gave no verdict on
    sorter_calls: int = 0
    sorter_problems: list[str] = field(default_factory=list)  # one for each call that failed twice


def find_needed_cuts(ask: Ask, page: Page, cuts: Sequence[Cut]) -> CutTest:
    """Test the cuts. PageFailedError or UnusableAnswerError if the job writer, the worker or the judge failed twice."""
    by_number = dict(enumerate(sorted(cuts, key=lambda cut: cut.units[0].number), 1))
    shown = {number: show_cut(number, cut.old_words(page), cut.now) for number, cut in by_number.items()}
    needed: dict[int, NeededCut] = {}
    jobs: dict[int, tuple[str, str]] = {}

    def ask_writer(part: Sequence[int]) -> Json:
        others = [f"- {cut.old_words(page)} =>> {cut.now}" for number, cut in by_number.items() if number not in part]  # each call has a writer of its own
        return ask("jobs", shown_page=page.text, shown_cuts="\n\n".join(shown[number] for number in part), other_cuts="\n".join(others) or "(none)")

    written = _ask_all(ask_writer, list(by_number), CUTS_PER_WRITER, "jobs", "cut")
    for number, cut in by_number.items():
        entry = written.get(number, {})
        job, point = entry.get("job"), entry.get("point")
        if _is_text(job) and _is_text(point):
            jobs[number] = (job, point)
        elif "job" not in entry or job is not None:  # null says that the old words make no difference
            needed[number] = NeededCut(cut)

    shorter_page = cut_text(page, cuts)

    def ask_worker(part: Sequence[int]) -> Json:
        return ask("worker", shown_page=shorter_page, shown_jobs="\n\n".join(f"JOB {number}\n{jobs[number][0]}" for number in part))

    done = _ask_all(ask_worker, list(jobs), JOBS_PER_WORKER, "answers", "job")
    answers = {number: entry["answer"] for number, entry in done.items() if _is_text(entry.get("answer"))}

    def ask_judge(part: Sequence[int]) -> Json:
        shown_jobs = (f"JOB {number}\n{jobs[number][0]}\nPOINT: {jobs[number][1]}\nANSWER: {answers[number]}" for number in part)
        return ask("judge", shown_jobs="\n\n".join(shown_jobs))

    judged = _ask_all(ask_judge, [number for number in jobs if number in answers], JOBS_PER_JUDGE, "verdicts", "job")
    not_met = [number for number in jobs if judged.get(number, {}).get("verdict") != "met"]

    test = CutTest()
    is_design = page.title.endswith("__HLD")
    verdicts = {} if is_design else _ask_sorter(ask, test, not_met, shown, jobs)
    for number in not_met:
        entry = verdicts.get(number, {})
        ordinary, harm = entry.get("ordinary"), entry.get("harm")
        if ordinary == "no" or (ordinary == "yes" and harm == "none"):
            continue
        has_verdict = ordinary == "yes" and harm in ("wrong", "slower")
        test.unsorted += not has_verdict and not is_design
        needed[number] = NeededCut(by_number[number], *jobs[number], harm if has_verdict else None)
    test.needed = [needed[number] for number in sorted(needed)]
    return test


def _ask_sorter(ask: Ask, test: CutTest, numbers: Sequence[int], shown: dict[int, str], jobs: dict[int, tuple[str, str]]) -> dict[int, Json]:
    """The sorter's verdicts. A call that fails twice only leaves its cuts without one, and is noted in test."""

    def ask_sorter(part: Sequence[int]) -> Json:
        return ask("sort", shown_cuts="\n\n".join(f"{shown[number]}\njob: {jobs[number][0]}\npoint: {jobs[number][1]}" for number in part))

    def note_failure(error: Exception) -> None:
        test.sorter_problems.append(str(error))

    test.sorter_calls = len(_split(numbers, CUTS_PER_SORTER))
    return _ask_all(ask_sorter, numbers, CUTS_PER_SORTER, "cuts", "cut", note_failure)


def _split(numbers: Sequence[int], size: int) -> list[Sequence[int]]:
    return [numbers[start : start + size] for start in range(0, len(numbers), size)]


def _ask_all(
    ask_part: Callable[[Sequence[int]], Json],
    numbers: Sequence[int],
    size: int,
    list_name: str,
    number_name: str,
    note_failure: Callable[[Exception], None] | None = None,
) -> dict[int, Json]:
    """One step of the test: the entries of all its calls, by number. A call that fails is made once more; then its error is noted or, without note_failure, raised."""

    def ask_twice(part: Sequence[int]) -> dict[int, Json] | Exception:
        for _ in range(TRIES):
            try:
                return _read_entries(ask_part(part), list_name, number_name, part)
            except (PageFailedError, UnusableAnswerError) as error:
                problem = error
        return problem

    entries: dict[int, Json] = {}
    with ThreadPoolExecutor(CALLS_AT_ONCE) as pool:
        for result in pool.map(ask_twice, _split(numbers, size)):
            if isinstance(result, dict):
                entries |= result
            elif note_failure is None:
                raise result
            else:
                note_failure(result)
    return entries


def _read_entries(answer: Json, list_name: str, number_name: str, numbers: Sequence[int]) -> dict[int, Json]:
    """The entries of a usable answer by their numbers. One can be missing, but none may have a number that wasn't in the call, or that another has too."""
    items = answer.get(list_name)
    may_be_empty = list_name == "jobs"  # the job writer is told to leave out a cut for which it can write no fair job
    if answer.get("output_state") != "answered" or not isinstance(items, list) or not (items or may_be_empty):
        raise UnusableAnswerError(f"a reader's answer has no list of {list_name}")
    if not all(isinstance(item, dict) and type(item.get(number_name)) is int for item in items):  # True is no number
        raise UnusableAnswerError(f"one of a reader's {list_name} has no number of a {number_name}")
    by_number = {item[number_name]: item for item in items}
    if len(by_number) != len(items) or not by_number.keys() <= set(numbers):
        raise UnusableAnswerError(f"a reader's {list_name} name a {number_name} twice, or one that it wasn't asked about")
    return by_number


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


if __name__ == "__main__":
    print("needed_cuts_find: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.least_useful_lines_cut", file=sys.stderr)
    sys.exit(2)
