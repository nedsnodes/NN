"""Random input against rules of rename_or_move_everywhere that always hold (tools__contract, section 13).

Model below is a slow reading of "What counts as an old name", written from the contract alone. Where the contract leaves room, it allows several results.
An example takes up to half a second, so the short run tries only a few.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path

from hypothesis import HealthCheck, Phase, assume, event, given, note, settings
from hypothesis import strategies as st

from nn.test_systems.random_input_settings__common import random_input_settings
from nn.tools.meta_tools.rename_or_move_everywhere.tests.fake_nn_gdocs__common import NnGdocsAnswers
from nn.tools.meta_tools.rename_or_move_everywhere.tests.rename_trial__common import Json, RenameTrial, git
from nn.tools.meta_tools.rename_or_move_everywhere.tests.warm_module__common import WarmModule

MANIFEST = "src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json"
RULE = settings(
    random_input_settings(short_examples=8, long_examples=300),
    # Making a failing example smaller takes up to five minutes, which only the daily long run has.
    phases=[phase for phase in Phase if phase is not Phase.shrink or os.environ.get("PYTEST_RANDOM_INPUT") == "long"],
    report_multiple_bugs=False,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture, HealthCheck.filter_too_much, HealthCheck.data_too_large],
)

# The model


def words_of(name: str) -> list[str]:
    return [word.lower() for word in re.findall(r"[A-Z]?[a-z]+\d*|[A-Z]+(?![a-z])\d*|\d+", name)]


def bare(name: str) -> str:
    return re.sub(r"[\W_]", "", name).lower()


def spellings(name: str) -> list[str]:
    if name.isalpha() and not name.islower():  # a listed name without a joint, such as RedCar, is found only in its own letters
        return [name.lower(), name.upper()]
    words = words_of(name)
    titles = [word.capitalize() for word in words]
    found = ["_".join(titles), "_".join(words).upper(), "-".join(words), "".join(titles), "_".join(words)]
    return [spelling for spelling in dict.fromkeys(found) if spelling != name]


@dataclass
class Model:
    names: list[Json]
    decisions: list[Json] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.sure = {n["old"]: n["new"] for n in self.names if n["kind"] != "word"}
        self.words = {n["old"]: n["new"] for n in self.names if n["kind"] == "word"}
        self.loose = re.compile("|".join(r"[\W_]*".join(words_of(n["old"])) for n in self.names), re.IGNORECASE)
        self.own = [new for old, new in self.sure.items() if bare(old) in bare(new)]

    def piece(self, text: str) -> tuple[set[str], bool]:
        """What may become of a piece of letters, digits, _ and hyphens, and whether it must be listed if it stays as it is."""
        if not self.loose.search(text):
            return {text}, False
        if any(len(part) >= 24 for part in re.split(r"[_-]", text)):
            return {text}, False
        if text in ("scarf", "oscar", "discard"):
            return {text}, False
        core = text.strip("_-")
        new, rest = self._exact(core)
        at = text.index(core)
        new = text[:at] + new + text[at + len(core) :]
        must = any(self._surely_old(part) for part in rest)
        hyphens = text[:at] + self._exact(core, hyphens=True)[0] + text[at + len(core) :]
        if hyphens != new:  # the contract doesn't say whether my-red_car is a longer name
            return {text, new, hyphens}, False
        if any(self.loose_word(word).search(text) for word in self.words):
            return {text, new}, core in self.words and core not in self.sure
        if core != text or "___" in text or "--" in text:
            return {text, new}, must or new != text
        return {new}, must

    def loose_word(self, word: str) -> re.Pattern[str]:
        return re.compile(r"[\W_]*".join(words_of(word)), re.IGNORECASE)

    def _exact(self, text: str, *, hyphens: bool = False) -> tuple[str, list[str]]:
        """The text with exact names replaced, longest first, and the parts between them."""
        found, rest, at, start = "", [], 0, 0
        known = {**self.sure, **{new: new for new in self.own}}
        by_length = sorted(known, key=len, reverse=True)
        while at < len(text):
            if at == 0 or text[:at].endswith("__") or (hyphens and text[at - 1] == "-"):
                for old in by_length:
                    end, joined = at + len(old), hyphens and "_" in old
                    if text[:at].endswith("-") and not joined:
                        continue
                    if text.startswith(old, at) and (end == len(text) or text.startswith("__", end) or (joined and text[end] == "-")):
                        rest.append(text[start:at])
                        found += text[start:at] + known[old]
                        at = start = end
                        break
                else:
                    at += 1
            else:
                at += 1
        return found + text[start:], [part for part in [*rest, text[start:]] if part]

    def _surely_old(self, part: str) -> bool:
        part = part.strip("_")
        for old, new in self.sure.items():
            if bare(old) == bare(new) or bare(old) in bare(new):
                continue  # only joints or capitals change, or the new name holds the old one: several exceptions
            if part in spellings(old) or re.fullmatch(rf"([a-z]+[_-])?{re.escape(old)}([_-][a-z0-9]+|s|\d)?", part):
                return True
        return False

    def text(self, text: str, path: str) -> tuple[str, bool, bool]:
        """A pattern that the changed text must match, whether a place must be listed as left, and whether one may be."""
        decided = [d for d in self.decisions if d.get("path") is None or fnmatchcase(path, d["path"])]
        sentences = {d["find"]: d["find"] if d["new"] is None else d["new"] for d in decided}
        pattern, must, may = "", False, False
        splitter = "|".join(map(re.escape, sorted(sentences, key=len, reverse=True)))
        for part in re.split(f"({splitter})", text) if splitter else [text]:
            if part in sentences:
                pattern += re.escape(sentences[part])
                continue
            for run in re.split(r"((?:\\[ntb]|%2[0F])?[A-Za-z0-9_-]+)", part):
                mark = re.match(r"\\[ntb]|%2[0F]", run)
                escape, run_text = (mark[0], run[mark.end() :]) if mark else ("", run)
                allowed, listed = self.piece(run_text) if re.fullmatch(r"[A-Za-z0-9_-]+", run_text) else ({run_text}, False)
                if escape and (escape != "\\n" or path.endswith(".md")):
                    allowed = {*allowed, run_text}
                pattern += re.escape(escape) + "(?:" + "|".join(map(re.escape, sorted(allowed))) + ")"
                must = must or (listed and len(allowed) == 1 and not escape)
                may = may or bool(self.loose.search(run_text))
            may = may or bool(self.loose.search(part))
        return pattern, must, may

    def path(self, path: str) -> tuple[str, bool, bool]:
        pattern, must, may = self.text(path, path)
        return pattern, must, may


def names_a_kept_path(text: str, kept: set[str]) -> bool:
    """Whether the text may hold the path of a kept file or of its folder, also as a relative one. It then stays, which the model doesn't know."""
    tails = {"/".join(parts[start:end]) for parts in (path.split("/") for path in kept) for end in range(1, len(parts) + 1) for start in range(end)}
    return any(tail in unescaped(text) for tail in tails)


def plain_search(text: str, names: list[Json], decisions: list[Json], *, has_escapes: bool = True) -> list[str]:
    """Old names, spelled exactly, that a reader would find: not beside a letter or digit, and not in a new name or a decided wording."""
    text = unescaped(text)
    for done in sorted({d["new"] or d["find"] for d in decisions} | {n["new"] for n in names if bare(n["old"]) in bare(n["new"])}, key=len, reverse=True):
        text = text.replace(unescaped(done), "|")
    if has_escapes:  # in Markdown, the letter of a typed \\t is a part of the word behind it
        text = re.sub(r"\\[ntrb]|%[0-9A-F]{2}", "|", text)
    return [n["old"] for n in names if re.search(rf"(?<![A-Za-z0-9]){re.escape(n['old'])}(?![A-Za-z0-9])", text)]


def assert_nothing_left(folder: Path, names: list[Json], decisions: list[Json], skipped: set[str]) -> None:
    """Our own slow search of a checkout in which check found nothing."""
    for path, (kind, content) in tree(folder).items():
        if kind == "folder" or path in skipped or path == MANIFEST:
            continue
        assert not plain_search(path, names, decisions), path
        try:
            text = content.decode()
        except UnicodeDecodeError:
            continue
        assert not plain_search(text, names, decisions, has_escapes=not path.endswith(".md")), (path, text)


# The input

OLD_NAMES = [
    "red_car",
    "red_car_manager",
    "car",
    "manager",
    "car_manager",
    "RedCar",
    "red-car",
    "red__car",
    "red_car__HLD",
    "red_car2",
    "nn-red-car",
    "merge",
    "sand_box",
    "LongList",
    "top-page",
    "old_plan__AA",
]
NEW_NAMES = ["blue_van", "chief", "yellow-tram", "GreenBus", "van__tram", "tram_7", "zeppelin"]
SEPARATORS = [
    " ",
    " ",
    "\n",
    "/",
    ".",
    ", ",
    "`",
    '"',
    "'",
    "(",
    ")",
    ": ",
    "=",
    "\r\n",
    "\t",
    "\\n",
    "@",
    "#",
    "[[",
    "]]",
    "](",
    "é ",
    " é",
    "—",
    "\u00a0",
    "\u2028",
    "\x0c",
]
SEPARATORS += ["|", "**", "$", "{", "}", "~", "<", ">", "&", "+", "\r", "\ufeff", "\x85", "\x1c", "\n\n", "\\t", "\\b", "ß."]
FILLERS = ["the", "x", "notes", "scarf", "import", "42", "", "A", "über", "日本", "print", "oscar"]


@st.composite
def name_lists(draw: st.DrawFn, *, extend: bool = True, kinds: tuple[str, ...] = ("name", "name", "name", "word", "github_app")) -> list[Json]:
    olds = draw(st.lists(st.sampled_from(OLD_NAMES), min_size=1, max_size=3, unique=True))
    # A listed name inside another one, also in another spelling, often needs a decision. The ordinary tests cover that, and the model doesn't.
    assume(not any(bare(a) in bare(b) for a in olds for b in olds if a != b))
    news = draw(st.permutations(NEW_NAMES))
    names = []
    for old, new in zip(olds, news, strict=False):
        how = draw(st.sampled_from(["other", "other", "other", "longer", "before", "joints"])) if extend else "other"
        made = {"other": new, "longer": f"{old}__common", "before": f"new_{old}", "joints": old.replace("-", "_") if "-" in old else old.replace("_", "-")}[how]
        names.append({"old": old, "new": made if made != old else new, "kind": draw(st.sampled_from(kinds))})
    for name in names:
        assume(not any(bare(other["old"]) in bare(name["new"]) for other in names if other is not name))
    return names


@st.composite
def pieces(draw: st.DrawFn, names: list[Json], *, new: bool = True) -> str:
    old = draw(st.sampled_from(names))["old"]
    other = draw(st.sampled_from(names))
    how = draw(st.sampled_from(["exact"] * 4 + ["filler"] * 3 + ["spelled", "longer", "dunder", "two", "id", "new", "edge"]))
    if how == "filler" or (how == "new" and not new):
        return draw(st.sampled_from(FILLERS))
    if how == "spelled":
        return draw(st.sampled_from(spellings(old) or [old]))
    if how == "longer":
        return draw(st.sampled_from(["my_{}", "{}s", "{}2", "{}_x", "{}-x", "my-{}-2", "{}List", "nn_{}_tests", "{}_2"])).format(old)
    if how == "dunder":
        return draw(st.sampled_from(["{}__HLD", "my_tool__{}", "my_tool__{}__AA", "{}__common__test"])).format(old)
    if how == "two":
        return old + draw(st.sampled_from(["__", "_", "-"])) + other["old"]
    if how == "id":
        return "1aB3x9" + bare(old) + "7yZ91kLmN45pQ67aaB"
    if how == "edge":
        return draw(st.sampled_from(["_{}", "--{}", "{}_", "_{}_", "__{}__", "{}-"])).format(old)
    return str(other["new"]) if how == "new" else str(old)


@st.composite
def texts(draw: st.DrawFn, names: list[Json], *, new: bool = True, separators: list[str] = SEPARATORS) -> str:
    parts = draw(st.lists(st.tuples(pieces(names, new=new), st.sampled_from(separators)), max_size=7))
    return "".join(piece + separator for piece, separator in parts)


@st.composite
def paths(draw: st.DrawFn, names: list[Json], *, new: bool = True) -> str:
    part = st.one_of(
        pieces(names, new=new).filter(lambda p: p and not p.startswith("-") and not p.endswith(("-", "_"))),
        st.sampled_from(["src", "docs", "a b", "é", 'q"q', "deep.d"]),
    )
    folders = draw(st.lists(part, max_size=3))
    return "/".join([*folders, draw(part) + draw(st.sampled_from([".txt", ".md", ".py", ".json", "", "__test.py"]))])


@dataclass
class Checkout:
    names: list[Json]
    files: dict[str, bytes]
    links: dict[str, str]
    executable: list[str]
    keep: dict[str, str]
    decisions: list[Json]
    exported: list[str]  # written by an export: their text stays


@st.composite
def checkouts(draw: st.DrawFn, *, new: bool = True, extend: bool = True, choices: bool = True) -> Checkout:
    names = draw(name_lists(extend=extend))
    files: dict[str, bytes] = {}
    decisions: list[Json] = []
    for number in range(draw(st.integers(1, 4))):
        path = draw(paths(names, new=new))
        text = draw(texts(names, new=new))
        if choices and draw(st.integers(0, 3)) == 0:
            old = draw(pieces(names, new=False).filter(lambda piece: Model(names).piece(piece) != ({piece}, False)))  # a decision needs an old name
            find = f"zip{number} {old} zap{number}"
            text += f" {find} " + draw(st.sampled_from(["", find]))
            wording = draw(st.sampled_from([None, "zip the lorry zap", f"{find}, as it was"]))
            decisions.append({"find": find, "new": wording, "why": "a sentence", "path": draw(st.sampled_from([path, "*", "elsewhere/*"]))})
            if draw(st.booleans()):
                del decisions[-1]["path"]
        if path.endswith(".md") and "zip" not in text and draw(st.booleans()):
            text = re.sub(r"\\[ntb]|%20", " ", text).replace("_", "\\_")
        content = text.encode()
        if draw(st.integers(0, 9)) == 0:
            content += b"\xff\xfe red_car car"
        files[path] = content
    links = {}
    for _ in range(draw(st.integers(0, 1))):
        link, target = draw(paths(names, new=new)) + ".link", draw(st.sampled_from(sorted(files)))
        links[link] = os.path.relpath(target, Path(link).parent) if draw(st.booleans()) else draw(paths(names, new=new))
    keep = {}
    if choices and draw(st.integers(0, 4)) == 0:
        kept = draw(st.sampled_from(sorted(files)))
        keep[draw(st.sampled_from([kept, f"{kept.split('/')[0]}*"]))] = "a record"
    exported = [draw(st.sampled_from(sorted(files)))] if new and draw(st.integers(0, 5)) == 0 else []
    every = [*files, *links]
    assume(not any(a != b and (b + "/").startswith(a + "/") for a in every for b in [*every, MANIFEST]))  # a file where another needs a folder
    assume(len(set(every)) == len(every))
    return Checkout(names, files, links, draw(st.lists(st.sampled_from(sorted(files)), max_size=1)), keep, decisions, exported)


# The trial


@contextmanager
def trial_of(folder: Path, tool: WarmModule, nn_gdocs: NnGdocsAnswers) -> Iterator[RenameTrial]:
    made = Path(tempfile.mkdtemp(dir=folder))
    try:
        yield RenameTrial(made, tool, nn_gdocs)
    finally:
        shutil.rmtree(made)


def put_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def set_up(trial: RenameTrial, checkout: Checkout) -> None:
    trial.write_names(checkout.names, keep=checkout.keep, decisions=checkout.decisions)
    for path, content in checkout.files.items():
        put_bytes(trial.repo / path, content)
    for path in checkout.executable:
        (trial.repo / path).chmod(0o755)
    for path, target in checkout.links.items():
        (trial.repo / path).parent.mkdir(parents=True, exist_ok=True)
        (trial.repo / path).symlink_to(target)
    trial.commit({MANIFEST: json.dumps({"files": {path: {} for path in checkout.exported}}) + "\n"})


def tree(folder: Path) -> dict[str, tuple[str, bytes]]:
    """Every file, link and folder, with its mode and content."""
    found = {}
    for path in folder.rglob("*"):
        name = os.fsencode(path.relative_to(folder)).decode(errors="backslashreplace")
        if name.split("/")[0] == ".git":
            continue
        if path.is_symlink():
            found[name] = ("link", os.fsencode(path.readlink()))
        elif path.is_dir():
            found[name] = ("folder", b"")
        else:
            found[name] = (oct(path.stat().st_mode), path.read_bytes())
    return found


def unescaped(text: str) -> str:
    return text.replace("\\_", "_")


def matching(pattern: str, candidates: list[str]) -> list[str]:
    return [one for one in candidates if re.fullmatch(pattern, one)]


def run(trial: RenameTrial, action: str, *options: str) -> Json:
    done = trial.command(action, *options)
    note(f"{action} {' '.join(options)}: exit {done.returncode} {done.stdout[:1500]} {done.stderr[-1500:]}")
    assert done.returncode in (0, 1, 2)
    result: Json = json.loads(done.stdout)
    return result | {"exit": done.returncode}


# The rules


@RULE
@given(checkout=checkouts())
def test_apply_repo_changes_the_old_names_and_nothing_else(checkout: Checkout, tmp_path: Path, tool: WarmModule, nn_gdocs: NnGdocsAnswers) -> None:
    """plan changes nothing and foretells apply_repo; each text, path and link is as the model says; a second run changes nothing; check agrees."""
    model = Model(checkout.names, checkout.decisions)
    with trial_of(tmp_path, tool, nn_gdocs) as trial:
        set_up(trial, checkout)
        before, index = tree(trial.repo), git(trial.repo, "ls-files", "--stage", "-z")
        planned = run(trial, "plan")
        assert planned["output_state"] in ("planned", "needs_decisions")
        assert (tree(trial.repo), git(trial.repo, "ls-files", "--stage", "-z")) == (before, index)
        plan = json.loads(trial.plan_file.read_text())

        kept = {path for path in [*checkout.files, *checkout.links] if any(fnmatchcase(path, pattern) for pattern in checkout.keep)}
        # Left out: behind a folder with a space or a quotation mark, the path of a kept file or of its folder also keeps the old name when it is another one.
        kept_folders = {"/".join(one.split("/")[:end]) for one in kept for end in range(1, one.count("/") + 2)}
        odd = [path for path in [*checkout.files, *checkout.links] if re.search(r"[^A-Za-z0-9_./-]", path)]
        assume(not any(f"/{one}/" in f"{path}/" for path in odd for one in kept_folders))
        patterns, must, may = {}, False, False
        for path in [*checkout.files, *checkout.links]:
            pattern, path_must, path_may = (re.escape(path), False, False) if path in kept else model.path(path)
            patterns[path] = pattern
            must, may = must or path_must, may or path_may
        ends = {move["old"]: move["new"] for move in plan["moves"]}
        new_paths = [ends.get(path, path) for path in [*checkout.files, *checkout.links]]
        assume(not any(b.startswith(a + "/") for a in new_paths for b in [*new_paths, *checkout.files, *checkout.links]))  # a file in the way: a known gap
        result = run(trial, "apply_repo")
        if result["output_state"] == "refused":
            event("refused")
            assert result["changed"] is False
            assert (tree(trial.repo), git(trial.repo, "ls-files", "--stage", "-z")) == (before, index)
            assert plan["collisions"]
            return
        assert result["output_state"] in ("applied", "partly_applied")
        after = tree(trial.repo)
        entries = [path for path, (kind, _) in after.items() if kind != "folder" and path != MANIFEST]
        assert len(entries) == len(patterns)

        moves = {move["old"]: move["new"] for move in plan["moves"]}
        event(f"moves: {min(len(moves), 2)}")
        for path, pattern in patterns.items():
            new = moves.get(path, path)
            assert re.fullmatch(pattern, new), (path, new)
            assert new in entries, (path, new)
            kind, content = after[new]
            assert kind == before[path][0]
            try:
                old_text, new_text = before[path][1].decode(), content.decode()
            except UnicodeDecodeError:
                event("not UTF-8")
                assert content == before[path][1]
                continue
            if path in kept or path in checkout.exported:
                event("kept or exported")
                assert content == before[path][1]
                continue
            if names_a_kept_path(old_text, kept):
                event("a text with the path of a kept file")
                may = True
                continue
            text_pattern, text_must, text_may = model.text(unescaped(old_text), path)
            must, may = must or text_must, may or text_may
            assert not text_must or any(entry.startswith(f"{new}, line") for entry in result["left"]), (path, old_text)
            if not model.loose.search(old_text):
                event("a text without an old name")
                assert content == before[path][1]
            assert re.fullmatch(text_pattern, unescaped(new_text)), (path, old_text, new_text, text_pattern)
        for path, target in checkout.links.items():
            led_to = os.path.normpath(Path(path).parent / target)
            if led_to in checkout.files and not kept:
                event("a link that leads to a file")
                assert (trial.repo / moves.get(path, path)).resolve() == (trial.repo / moves.get(led_to, led_to)).resolve()
        event(f"must be left: {must}, state {result['output_state']}")
        if must:
            assert result["left"]
        if not may:
            assert not result["left"]
        assert bool(result["left"]) == (result["output_state"] == "partly_applied") == (planned["output_state"] == "needs_decisions")
        assert result["changed"] == (after != before)

        kept_targets = [*checkout.links.values(), *(text.decode(errors="replace") for text in checkout.files.values())]
        if moves and any(names_a_kept_path(target, kept) for target in kept_targets):
            return  # left out: a second run can change a relative link to a kept file when the file that holds the link has moved
        git(trial.repo, "add", "--all")
        again = run(trial, "apply_repo")
        assert (again["output_state"], again["changed"]) == (result["output_state"], False)
        assert tree(trial.repo) == after
        checked = run(trial, "check")
        if not checkout.exported:
            assert checked["output_state"] == ("names_left" if result["left"] else "nothing_left")
            if checked["output_state"] == "nothing_left":
                assert_nothing_left(
                    trial.repo,
                    checkout.names,
                    checkout.decisions,
                    {*kept, *(path for path, (_, text) in after.items() if names_a_kept_path(text.decode(errors="replace"), kept))},
                )
        assert tree(trial.repo) == after


ODD_NAMES = ["src/red_car", "red_car", "red_car.py", "red car", "src", "red_car/car", "car", "docs/red_car.md", "tool-red.car"]
ODD_NEW_NAMES = ["lib/blue_van", "blue_van", "blue_van.py", "blue van", "lib", "van", "a/b/blue_van", "docs/blue_van.md", "tram"]


@st.composite
def odd_checkouts(draw: st.DrawFn) -> Checkout:
    """Names with a slash, a dot or a space, and decisions for any words."""
    olds = draw(st.lists(st.sampled_from(ODD_NAMES), min_size=1, max_size=3, unique=True))
    names = [
        {"old": old, "new": draw(st.sampled_from(ODD_NEW_NAMES)), "kind": "word" if " " in old else draw(st.sampled_from(["name", "name", "name", "word"]))}
        for old in olds
    ]
    atom = st.sampled_from([*olds, *olds, *ODD_NAMES, "my_red_car", "Red_Car", "RedCar", "red_cars", "the", "x", "a red car then", "nothing", "src/other"])
    files, decisions = {}, []
    for _ in range(draw(st.integers(1, 4))):
        parts = draw(st.lists(atom.filter(lambda part: " " not in part), min_size=1, max_size=3))
        text = "".join(piece + sep for piece, sep in draw(st.lists(st.tuples(atom, st.sampled_from([*SEPARATORS[:20], " ", "/"])), max_size=7)))
        ending = draw(st.sampled_from(["", ".txt", ".md"]))
        if ".md" in str([parts, ending, names]):  # in Markdown, \\n before a name is no line break, and a rename can give or take that ending
            text = text.replace("\\n", " ")
        files["/".join(parts) + ending] = text.encode()
        for number in range(draw(st.sampled_from([0, 0, 1, 2]))):
            words = re.findall(r"\S+|[ \n]+", text)
            start, length = draw(st.integers(0, max(0, len(words) - 1))), draw(st.integers(1, 5))
            find = "".join(words[start : start + length]).strip()
            if find:
                wording = draw(st.sampled_from([None, f"VAN{len(decisions)}", f"{find} once", f"VAN{len(decisions)} {olds[0]}"]))
                decisions.append({"find": find, "new": wording, "why": f"case {number}"})
    assume(not any(a != b and b.startswith(a + "/") for a in files for b in [*files, MANIFEST]))
    return Checkout(names, files, {}, [], {}, decisions, [])


@RULE
@given(checkout=odd_checkouts())
def test_any_names_and_decisions_give_a_consistent_result(checkout: Checkout, tmp_path: Path, tool: WarmModule, nn_gdocs: NnGdocsAnswers) -> None:
    """A names file that can't be used changes nothing. Otherwise no file is lost, a second run changes nothing, and check agrees with a plain search."""
    with trial_of(tmp_path, tool, nn_gdocs) as trial:
        set_up(trial, checkout)
        before = tree(trial.repo)
        planned = run(trial, "plan")
        assert tree(trial.repo) == before
        plan = json.loads(trial.plan_file.read_text()) if planned["exit"] < 2 else {}
        new_paths = [move["new"] for move in plan.get("moves", [])]
        stay = [path for path in checkout.files if path not in {move["old"] for move in plan.get("moves", [])}]
        assume(not any(b.startswith(a + "/") for a in [*stay, *new_paths] for b in [*stay, *new_paths]))  # a file in the way of a folder: a known gap
        result = run(trial, "apply_repo")
        event(f"{planned['output_state']}, {result['output_state']}, decisions {min(len(checkout.decisions), 2)}")
        if result["output_state"] in ("error", "refused"):
            assert result["changed"] is False
            assert tree(trial.repo) == before
            return
        after = tree(trial.repo)
        assert sum(kind != "folder" for kind, _ in after.values()) == sum(kind != "folder" for kind, _ in before.values())
        assert bool(result["left"]) == (planned["output_state"] == "needs_decisions")
        git(trial.repo, "add", "--all")
        again = run(trial, "apply_repo")
        assert (again["output_state"], again["changed"]) == (result["output_state"], False)
        assert tree(trial.repo) == after
        checked = run(trial, "check")
        assert checked["output_state"] == ("names_left" if result["left"] else "nothing_left")
        if checked["output_state"] == "nothing_left":
            assert_nothing_left(trial.repo, checkout.names, checkout.decisions, set())


@RULE
@given(checkout=checkouts(new=False, extend=False, choices=False))
def test_there_and_back_gives_the_first_checkout(checkout: Checkout, tmp_path: Path, tool: WarmModule, nn_gdocs: NnGdocsAnswers) -> None:
    places = " ".join([*checkout.files, *checkout.links, *checkout.links.values(), *(text.decode(errors="replace") for text in checkout.files.values())])
    for name in checkout.names:  # whether my-red_car is a longer name depends on the name: see Model.piece
        assume("_" not in name["old"] or not re.search(f"-{name['old']}|{name['old']}-", unescaped(places)))
    with trial_of(tmp_path, tool, nn_gdocs) as trial:
        set_up(trial, checkout)
        before, index = tree(trial.repo), git(trial.repo, "ls-files", "--stage", "-z")
        there = run(trial, "apply_repo")
        if there["output_state"] == "refused":
            return
        event(f"changed {there['changed']}, {there['output_state']}")
        trial.write_names([{"old": n["new"], "new": n["old"], "kind": n["kind"]} for n in checkout.names])
        git(trial.repo, "add", "--all")
        run(trial, "apply_repo")
        if any("_" not in name["new"] for name in checkout.names):  # then the first rename takes out the escapes, as in red\\_car to zeppelin
            assert {path: (kind, text.replace(b"\\_", b"_")) for path, (kind, text) in tree(trial.repo).items()} == {
                path: (kind, text.replace(b"\\_", b"_")) for path, (kind, text) in before.items()
            }
            return
        event("compared byte for byte")
        assert tree(trial.repo) == before
        git(trial.repo, "add", "--all")
        assert git(trial.repo, "ls-files", "--stage", "-z") == index


@RULE
@given(checkout=checkouts(choices=False))
def test_exports_later_keeps_the_old_paths_working(checkout: Checkout, tmp_path: Path, tool: WarmModule, nn_gdocs: NnGdocsAnswers) -> None:
    with trial_of(tmp_path, tool, nn_gdocs) as trial:
        set_up(trial, checkout)
        run(trial, "plan")
        moves = {move["old"]: move["new"] for move in json.loads(trial.plan_file.read_text())["moves"]}
        every = [*checkout.files, *checkout.links]
        assume(not any(b.startswith(f"{moves.get(a, a)}/") for a in every for b in [*every, *moves.values()]))  # a file in the way: a known gap
        before = tree(trial.repo)
        result = run(trial, "apply_repo", "--exports_later")
        if result["output_state"] == "refused":
            event("refused")
            assert tree(trial.repo) == before
            return
        event(f"links: {min(len(result['links']), 3)}")
        assert result["output_state"] in ("applied", "partly_applied")
        plan_moves = {path for path in checkout.files if not os.path.lexists(trial.repo / path)}
        for path in plan_moves:
            folder = Path(path).parent
            assert (trial.repo / folder).is_dir(), path  # the old folder leads to the new one, where the file has its new name
        after = tree(trial.repo)
        again = run(trial, "apply_repo", "--exports_later")
        assert again["changed"] is False
        assert tree(trial.repo) == after


MACHINE_FOLDERS = [".config/nn-agents", ".config/systemd/user", ".local/bin", ".local/state/nn-agents", ".local/state/NN_logs/tools", ".config/nedsnodes"]


@dataclass
class Machine:
    names: list[Json]
    files: dict[str, bytes]
    links: dict[str, str]
    export_map: dict[str, str]
    agent: bool


@st.composite
def machines(draw: st.DrawFn) -> Machine:
    names = draw(name_lists(kinds=("name",)))
    agent = draw(st.integers(0, 5)) == 0
    if agent:
        names = [{"old": "red_car_manager", "new": "blue_van_manager", "kind": "agent"}]
    sure = st.one_of(*[st.sampled_from([n["old"], f"{n['old']}__HLD", f"tool__{n['old']}"]) for n in names], st.sampled_from(FILLERS))
    wild = draw(st.integers(0, 3)) == 0
    atom = pieces(names) if wild else sure
    files, links = {}, {}
    for _ in range(draw(st.integers(1, 4))):
        name = draw(atom.filter(lambda p: p and not p.startswith("-"))) + draw(st.sampled_from([".txt", ".service", ".json", "", ".log", "\udcff.txt"]))
        text = "".join(piece + sep for piece, sep in draw(st.lists(st.tuples(atom, st.sampled_from(SEPARATORS)), max_size=6)))
        files[f"{draw(st.sampled_from(MACHINE_FOLDERS))}/{name}"] = text.encode() + draw(st.sampled_from([b"", b"", b"", b"\xff red_car"]))
    for _ in range(draw(st.integers(0, 2))):
        name = draw(atom.filter(lambda p: p and not p.startswith("-"))) + ".link"
        links[f"{draw(st.sampled_from(MACHINE_FOLDERS))}/{name}"] = "/".join(draw(st.lists(atom.filter(bool), min_size=1, max_size=3))) + draw(
            st.sampled_from(["", "\udcfe"])
        )
    if draw(st.booleans()):
        files[".claude/settings.json"] = json.dumps({"a": draw(atom), draw(atom): "b"}).encode()
    export_map = {f"doc{n}": f"docs/{draw(atom)}/{draw(atom)}{n}.md" for n in range(draw(st.integers(0, 2)))}
    if agent:
        files.pop(".local/state/nn-agents/red_car_manager", None)  # the agent's own folder
    return Machine(names, files, links, export_map, agent)


@RULE
@given(machine=machines())
def test_undo_gives_back_the_machine(machine: Machine, tmp_path: Path, tool: WarmModule, nn_gdocs: NnGdocsAnswers) -> None:
    """A refused action changes nothing. Otherwise a second run changes nothing, sure names are gone, and undo gives back each byte, path and link."""
    model = Model(machine.names)
    with trial_of(tmp_path, tool, nn_gdocs) as trial:
        trial.write_names(machine.names)
        if machine.agent:
            trial.add_agents("red_car_manager", "green_manager")
        for path, content in machine.files.items():
            put_bytes(trial.home / path, content)
        for path, target in machine.links.items():
            (trial.home / path).parent.mkdir(parents=True, exist_ok=True)
            (trial.home / path).symlink_to(target)
        trial.write_export_config({"agents_doc": "AGENTS.md", **machine.export_map}, retired_files=["docs/red_car/old.md"])
        trial.commit({MANIFEST: '{"files": {}}\n'})
        before = tree(trial.home)
        run(trial, "check")
        assert tree(trial.home) == before
        applied = False
        for action in ("apply_export_config", "apply_machine"):
            start = tree(trial.home)
            result = run(trial, action)
            event(f"{action}: {result['output_state']}, changed {result['changed']}, agent {machine.agent}")
            if result["exit"]:
                assert result["output_state"] == "refused"
                assert result["changed"] is False
                assert tree(trial.home) == start
                continue
            after = tree(trial.home)
            assert result["changed"] == (after != start)
            applied = applied or result["changed"]
            again = run(trial, action)
            assert (again["output_state"], again["changed"]) == ("applied", False)
            assert tree(trial.home) == after
            if action == "apply_machine":
                for path in (".config/nn-agents", ".local/state/nn-agents"):
                    for name, (kind, content) in start.items():
                        if Path(name).parent != Path(path) or not kind.startswith("0o") or not name.endswith(".txt") or "\\x" in name:
                            continue
                        try:
                            pattern, must, _ = model.text(content.decode(), f"~/{name}")
                        except UnicodeDecodeError:
                            continue
                        assert not must, name
                        new = matching(model.path(name)[0], list(after))
                        assert any(re.fullmatch(pattern, after[one][1].decode(errors="replace")) for one in new), (name, content)
        if applied:
            undone = run(trial, "undo")
            assert (undone["output_state"], undone["left"]) == ("undone", [])
            ours = tree(trial.home)
            if machine.agent:  # the folder of agent_renames.txt may be new
                ours = {path: entry for path, entry in ours.items() if path in before or entry[0] != "folder"}
            assert ours == before
            assert run(trial, "undo")["changed"] is False


DOC_SEPARATORS = [" ", " ", " ", "\n", "/", ".", ", ", "`", '"', "(", ")", ": ", "é ", "—", "\u00a0", "|", " and ", " works with ", " "]


@dataclass
class Docs:
    names: list[Json]
    docs: list[tuple[str, list[str], str | None]]  # title, tabs, and the address of a link on the first old name
    suggest: set[int]  # the numbers of the #suggest docs


@st.composite
def doc_sets(draw: st.DrawFn) -> Docs:
    names = draw(name_lists())
    docs = []
    for number in range(draw(st.integers(1, 3))):
        title = f"{draw(pieces(names))} d{number}" if draw(st.booleans()) else f"page{number}__AA"
        tabs = draw(st.lists(texts(names, separators=DOC_SEPARATORS), min_size=1, max_size=2))
        docs.append((title, tabs, draw(st.sampled_from([None, None, "https://example.com/a", "https://docs.google.com/document/d/doc0/edit"]))))
    assume(len({title for title, *_ in docs}) == len(docs))
    return Docs(names, docs, draw(st.sets(st.integers(0, 2), max_size=1)) if draw(st.integers(0, 3)) == 0 else set())


@RULE
@given(docs=doc_sets())
def test_undo_gives_back_the_docs(docs: Docs, tmp_path: Path, tool: WarmModule, nn_gdocs: NnGdocsAnswers) -> None:
    """A dry run writes nothing; titles and texts are as the model says; a second run writes nothing; undo gives back each title, text and link."""
    model = Model(docs.names)
    with trial_of(tmp_path, tool, nn_gdocs) as trial:
        trial.write_names(docs.names)
        for number, (title, tabs, address) in enumerate(docs.docs):
            old = docs.names[0]["old"]
            trial.add_doc(f"doc{number}", title, *tabs, links=[(old, address)] if address and old in tabs[0] else None, suggest=number in docs.suggest)
        before = trial.contents()
        for action in (trial.titles, trial.texts):
            dry = action("all", "--dry-run", exit_code=None)
            assert dry["output_state"] in ("would_apply", "partly_applied")
            assert trial.contents() == before
        assert trial.written == set()
        titles = trial.titles(exit_code=None)
        result = trial.texts(exit_code=None)
        note(f"titles {titles}\ntexts {result}")
        event(f"texts: {result['output_state']}, changed {result['changed']}")
        assert result["output_state"] in ("applied", "partly_applied")
        after = trial.contents()
        linked = any(address for *_, address in docs.docs)
        for number, (title, tabs, _) in enumerate(docs.docs):
            pattern, must, may = model.text(title, title)
            assert re.fullmatch(pattern, trial.title(f"doc{number}")), title
            assert titles["left"] or not must
            for at, text in enumerate(tabs):
                pattern, must, may = model.text(text, title)
                new = trial.text(f"doc{number}", f"t.{at}")
                assert result["left"] or not must
                if number in docs.suggest:
                    event("a #suggest doc")
                    assert new == text
                elif not linked:
                    assert re.fullmatch(pattern, new), (text, new)
                assert may or new == text
        writes = len(trial.docs["writes"])
        assert trial.titles(exit_code=None)["changed"] is False
        assert trial.texts(exit_code=None)["changed"] is False
        assert (trial.contents(), len(trial.docs["writes"])) == (after, writes)
        if writes:
            undone = run(trial, "undo")
            note(f"after undo {trial.contents()}\nbefore {before}")
            assert (undone["output_state"], undone["left"]) == ("undone", [])
            assert trial.contents() == before
