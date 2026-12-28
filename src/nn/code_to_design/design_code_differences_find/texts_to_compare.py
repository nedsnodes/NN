"""The texts that design_code_differences_find gives its model: a program's code with what it uses, and its contract's sections with its HLD.

Everything here only reads: the worktree's files as they are, also those that aren't committed, and texts that the caller passes in.
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

CODE_FOLDER = Path("src/nn")
CODE_SUFFIXES = (".py", ".sh")
# Where the modules of each package are; nn_gdocs is a uv project of its own.
PACKAGE_FOLDERS = {"nn": Path("src/nn"), "nn_gdocs": Path("src/nn/tools/gdocs_tools/nn_gdocs/src/nn_gdocs")}
MAX_WORDS_OF_ONE_MODULE = 4000  # of an imported module: what the program uses of it
MAX_WORDS_OF_ALL_MODULES = 10_000
MAX_WORDS_OF_REFERRED_SECTION = 5000
MAX_WORDS_OF_FOLDER_USES = 1500
STATE_FOLDER = ".local/state/"  # where NN's programs keep their files
SHARED_STATE_FOLDERS = {".local/state/nn-agents", ".local/state/NN_logs"}  # many programs keep folders of their own in these
HEADING_FOR_ALL_COMMANDS_RE = re.compile(r"\b(All|Both|Share[ds]?|Every)\b|Results and errors")
KNOWN_GAPS_RE = re.compile("known gaps", re.IGNORECASE)
SECTION_NUMBERS_RE = re.compile(r"\bsections? (\d+(?:(?:, | and | or )\d+)*)")

Definition = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Assign | ast.AnnAssign


class CompareInputError(ValueError):
    """The program, its files or its contract's sections can't be found; the message says what to pass instead."""


@dataclass(frozen=True)
class LeftOut:
    """A text that belongs to the comparison but is too long for it."""

    what: str
    words: int


@dataclass(frozen=True)
class ContractSection:
    heading: str
    number: str  # "" if the heading has none
    text: str


def count_words(text: str) -> int:
    return len(text.split())


def is_test(path: Path) -> bool:
    return "tests" in path.parts or path.stem.endswith("__test") or path.name == "conftest.py"


def find_code_files(repo: Path) -> list[Path]:
    """All Python and shell files of NN's code but the tests, as paths from the repo's top. A virtual environment there isn't NN's code."""
    found = [path.relative_to(repo) for path in sorted((repo / CODE_FOLDER).rglob("*")) if path.suffix in CODE_SUFFIXES and path.is_file()]
    return [path for path in found if not is_test(path) and not {"__pycache__", ".venv"} & set(path.parts)]


def find_program_files(program: str, code_files: list[Path]) -> list[Path]:
    """The files of the program's folder, or else its one file."""
    folders = {parent for path in code_files for parent in path.parents if parent.name == program}
    folders = {folder for folder in folders if not any(folder != other and other in folder.parents for other in folders)}
    single = {path for path in code_files if path.stem == program and not any(folder in path.parents for folder in folders)}
    places = sorted([*folders, *single])
    if not places:
        raise CompareInputError(f"no folder or file below {CODE_FOLDER} is named {program}; name the code with --files")
    if len(places) > 1:
        raise CompareInputError(f"{program} is the name of several places: {', '.join(map(str, places))}; name the code with --files")
    return [path for path in code_files if path == places[0] or places[0] in path.parents]


def find_contract_title(files: list[Path], titles: Iterable[str]) -> str:
    """The contract named for the nearest folder above all the files."""
    known = set(titles)
    for folder in files[0].parents:
        if f"{folder.name}__contract" in known and all(folder in file.parents for file in files):
            return f"{folder.name}__contract"
    raise CompareInputError(f"no folder above {files[0]} has a contract in the NN folder; name the doc with --contract")


def split_contract(text: str) -> tuple[str, list[ContractSection]]:
    """The passage before the first ## heading, without its table of sections, and the sections."""
    opening, *parts = re.split(r"^(?=## )", text, flags=re.MULTILINE)
    sections = []
    for part in parts:
        heading = part.split("\n", 1)[0].removeprefix("## ").strip()
        number = re.match(r"(\d+)\.", heading)
        sections.append(ContractSection(heading, number[1] if number else "", part.strip()))
    return opening.split("| Section |")[0].strip(), sections


def pick_sections(program: str, sections: list[ContractSection], numbers: list[str] | None) -> list[ContractSection]:
    """The sections about the program: those with these numbers, or else those whose heading names it."""
    headings = "; ".join(section.heading for section in sections)
    if numbers is None:
        own = [section for section in sections if re.search(rf"\b{re.escape(program)}\b", section.heading)]
        if not own:
            raise CompareInputError(f"no heading of the contract names {program}; give the numbers of its sections with --sections. The headings: {headings}")
        return own
    if missing := [number for number in numbers if number not in {section.number for section in sections}]:
        raise CompareInputError(f"the contract has no section {', '.join(missing)}. The headings: {headings}")
    return [section for section in sections if section.number in numbers]


def build_design_text(opening: str, sections: list[ContractSection], own: list[ContractSection]) -> tuple[str, list[LeftOut]]:
    """The opening, the program's sections and what they rest on, in the contract's order; and the sections that are too long."""
    referred = {number for section in own for match in SECTION_NUMBERS_RE.finditer(section.text) for number in re.findall(r"\d+", match[1])}
    texts, left_out = [opening], []
    for place, section in enumerate(sections):
        is_shared = place == 0 and HEADING_FOR_ALL_COMMANDS_RE.search(section.heading)
        if section in own or is_shared or KNOWN_GAPS_RE.search(section.heading):
            texts.append(section.text)
        elif section.number in referred:
            words = count_words(section.text)
            if words <= MAX_WORDS_OF_REFERRED_SECTION:
                texts.append(section.text)
            else:
                left_out.append(LeftOut(f"section {section.heading}", words))
    return "\n\n".join(texts), left_out


def names_defined(node: ast.stmt) -> list[str]:
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return [node.name]
    if isinstance(node, ast.Assign):
        return [name.id for target in node.targets for name in ast.walk(target) if isinstance(name, ast.Name)]
    return [node.target.id] if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) else []


def source_of(node: ast.stmt, lines: list[str]) -> str:
    first = min([node.lineno, *(decorator.lineno for decorator in getattr(node, "decorator_list", []))])
    return "\n".join(lines[first - 1 : node.end_lineno])


def extract_definitions(text: str, wanted: list[str]) -> tuple[str, int]:
    """The wanted functions, classes and values of a module, and those of the same module that they use; and how many words of these were too many."""
    defined = {name: node for node in ast.parse(text).body for name in names_defined(node)}
    lines = text.splitlines()
    waiting = [name for name in wanted if name in defined]
    taken: list[ast.stmt] = []
    skipped: list[ast.stmt] = []
    words = words_skipped = 0
    while waiting:
        node = defined[waiting.pop(0)]
        if node in taken or node in skipped:
            continue
        size = count_words(source_of(node, lines))
        if words + size > MAX_WORDS_OF_ONE_MODULE:
            skipped.append(node)
            words_skipped += size
            continue
        words += size
        taken.append(node)
        waiting += [name.id for name in ast.walk(node) if isinstance(name, ast.Name) and name.id in defined]
    return "\n\n".join(source_of(node, lines) for node in sorted(taken, key=lambda node: node.lineno)), words_skipped


def find_imports(texts: Iterable[str], code_files: Iterable[Path]) -> dict[Path, list[str]]:
    """The names that the Python texts use of each NN module: those that they import, and of a module imported whole, those that they take from it."""
    known = set(code_files)
    wanted: dict[Path, list[str]] = {}
    for text in texts:
        tree = ast.parse(text)
        for node in ast.walk(tree):
            package, *rest = (node.module or "").split(".") if isinstance(node, ast.ImportFrom) else [""]
            if package not in PACKAGE_FOLDERS:
                continue
            place = PACKAGE_FOLDERS[package].joinpath(*rest)
            for alias in node.names:
                whole = place / f"{alias.name}.py"
                if whole in known:
                    wanted.setdefault(whole, []).extend(find_names_taken(tree, alias.asname or alias.name))
                elif rest:
                    wanted.setdefault(place.with_suffix(".py"), []).append(alias.name)
    return {module: names for module, names in wanted.items() if module in known}


def find_names_taken(tree: ast.AST, module: str) -> list[str]:
    """The names X in each module.X of the code."""
    return [node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == module]


def find_folder_names(tree: ast.AST) -> Iterator[str]:
    """Each path that the code spells out, such as .local/state/x: in one text, or in several joined with /."""
    inner: set[int] = set()
    for node in ast.walk(tree):  # an outer / comes before those inside it
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and id(node) not in inner:
            parts: list[str] = []
            left: ast.expr = node
            while isinstance(left, ast.BinOp) and isinstance(left.op, ast.Div):
                inner.add(id(left))
                parts.insert(0, left.right.value if isinstance(left.right, ast.Constant) and isinstance(left.right.value, str) else "*")
                left = left.left
            yield "/".join(parts).strip("/")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and "/" in node.value and not re.search(r"\s", node.value):
            yield node.value.removeprefix("~").strip("/")


def find_own_folders(texts: Iterable[str]) -> set[str]:
    """The folders below ~/.local/state that the code spells out, without the names of files in them."""
    folders = set()
    for text in texts:
        for name in find_folder_names(ast.parse(text)):
            parts = name.split("/")
            if "." in parts[-1][1:] or parts[-1] == "*":
                parts = parts[:-1]
            folder = "/".join(parts)
            if folder.startswith(STATE_FOLDER) and folder not in SHARED_STATE_FOLDERS and "*" not in parts:
                folders.add(folder)
    return folders


def find_folder_uses(folders: set[str], others: dict[Path, str]) -> tuple[dict[Path, str], list[LeftOut]]:
    """The statements of other modules that name one of these folders itself, such as an installer that puts it somewhere else. The shortest
    come first, and those that are too many are left out."""
    found: list[tuple[int, Path, str]] = []
    for path, text in others.items():
        if not any(folder.rsplit("/", 1)[-1] in text for folder in folders):
            continue
        lines = text.splitlines()
        for node in ast.parse(text).body:
            if isinstance(node, Definition) and folders & set(find_folder_names(node)):
                source = source_of(node, lines)
                found.append((count_words(source), path, source))
    uses: dict[Path, str] = {}
    left_out = []
    words = 0
    for size, path, source in sorted(found, key=lambda use: (use[0], str(use[1]))):
        words += size
        if words > MAX_WORDS_OF_FOLDER_USES:
            left_out.append(LeftOut(f"a statement of {path} that names the same folder", size))
            continue
        uses[path] = f"{uses[path]}\n\n{source}" if path in uses else source
    return uses, left_out


def format_part(title: str, text: str) -> str:
    return f"===== {title} =====\n{text.strip()}\n===== END {title} =====\n\n"


def build_code_text(repo: Path, files: list[Path], code_files: list[Path]) -> tuple[str, dict[str, str], list[LeftOut]]:
    """The program's code with what it uses of other modules, as the model gets it; the whole text of each file in it; and what was too long."""
    texts = {path: (repo / path).read_text(encoding="utf-8") for path in files}
    texts = {path: text for path, text in texts.items() if text.strip()}
    shown = [format_part(f"CODE: {path}", text) for path, text in texts.items()]
    sources = {str(path): text for path, text in texts.items()}
    parts = [text for path, text in texts.items() if path.suffix == ".py"]
    left_out: list[LeftOut] = []
    words = 0
    for module, names in find_imports(parts, code_files).items():
        if module in files:
            continue
        text = (repo / module).read_text(encoding="utf-8")
        used, words_skipped = extract_definitions(text, names)
        if words + count_words(used) > MAX_WORDS_OF_ALL_MODULES:
            left_out.append(LeftOut(f"what it uses of {module}", count_words(used) + words_skipped))
            continue
        if words_skipped:
            left_out.append(LeftOut(f"a part of what it uses of {module}", words_skipped))
        if used:
            words += count_words(used)
            parts.append(used)
            sources[str(module)] = text
            shown.append(format_part(f"CODE: parts of {module}, which it uses", used))
    if folders := find_own_folders(parts):
        others = {path: (repo / path).read_text(encoding="utf-8") for path in code_files if path.suffix == ".py" and path not in files}
        folder_uses, too_many = find_folder_uses(folders, others)
        left_out += too_many
        for path, uses in folder_uses.items():
            sources[str(path)] = others[path]
            shown.append(format_part(f"CODE: parts of {path}, which name the same folder", uses))
    return "".join(shown), sources, left_out


def find_quote_place(quote: str, texts: dict[str, str]) -> tuple[str, int, int] | None:
    """Where the quote stands, whatever its spaces and line breaks: the text's name, and the first and last line. None if it is nowhere.

    A place where the quote is whole lines comes first: "x = 1" is no quote of "x = 1 if y else 0" when it also stands alone."""
    if not quote.split():
        return None
    words = r"\s+".join(map(re.escape, quote.split()))
    for pattern in (re.compile(rf"^[ \t]*(?P<quote>{words})[ \t]*$", re.MULTILINE), re.compile(rf"(?P<quote>{words})")):
        for name, text in texts.items():
            if match := pattern.search(text):
                return name, text.count("\n", 0, match.start("quote")) + 1, text.count("\n", 0, match.end("quote")) + 1
    return None


def find_heading_above(text: str, line: int) -> str | None:
    """The nearest heading at or above the line, without its marks."""
    # Not splitlines: that also splits at a soft line break of a Google Doc, and find_quote_place doesn't count those.
    headings = [shown for shown in text.split("\n")[:line] if re.match(r"#{1,6} ", shown)]
    return headings[-1].lstrip("#").strip() if headings else None


if __name__ == "__main__":
    print("texts_to_compare isn't a command: run uv run python -m nn.code_to_design.design_code_differences_find", file=sys.stderr)
    sys.exit(2)
