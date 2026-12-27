"""Find the message pieces in NN's programs, and put unread ones into batches: sections 1 and 2 of tool_message_cold_read__HLD.

A piece is a text in a program's code that an agent could get: a string or an f-string of four words or more that isn't a
docstring, a --help text or a regular expression. Its text alone identifies it.
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath

FILLED_IN = "{..}"  # stands for a value that the program fills in
MIN_WORDS = 4
MAX_BATCH_PIECES = 40
MAX_SHARED_BATCH_LINES = 4000  # of code, for small programs that share a batch

_TEST_FILE = re.compile(r"__test\.py$|^conftest\.py$|_test__common\.py$|__outside_dependency_test\.py$|_end_to_end_test\.py$")
_HELP_CALL = re.compile(r"add_argument|add_parser|add_subparsers|add_argument_group|\w*ArgumentParser")
_REGEX_MARK = re.compile(r"\\[bBdDsSwW]|\(\?[:=!<P]")
_PERCENT_FIELD = re.compile(r"%[-+ #0]*\d*(?:\.\d+)?[sdrfx]")
_NAMED_FIELD = re.compile(r"\{[A-Za-z_]\w*(?:[.\[][^{}\s]*)?(?:![rsa])?(?::[^{}\s]*)?\}")  # of a template that .format() may fill in somewhere else
_FORMAT_FIELD = re.compile(r"\{[^{}]*\}")


@dataclass(frozen=True)
class Program:
    path: str
    code: str
    pieces: Mapping[str, int]  # the line of each piece's first place, in the order of the lines

    @property
    def line_count(self) -> int:
        return self.code.removesuffix("\n").count("\n") + 1


@dataclass(frozen=True)
class Batch:
    programs: tuple[str, ...]
    pieces: tuple[str, ...]


def is_program(path: str) -> bool:
    """Whether a file of the repo is a program or a library of NN: Python under src/nn/, but no test and no helper of tests."""
    file = PurePosixPath(path)
    return path.startswith("src/nn/") and file.suffix == ".py" and "tests" not in file.parts and not _TEST_FILE.search(file.name)


def read_program(path: str, code: str) -> Program:
    """Raises SyntaxError or ValueError if Python can't parse the code."""
    pieces: dict[str, int] = {}
    for line, text in sorted(_PieceFinder(ast.parse(code)).find(), key=lambda found: found[0]):
        if count_words(text) >= MIN_WORDS and not _REGEX_MARK.search(text):
            pieces.setdefault(text, line)
    return Program(path, code, pieces)


def count_words(text: str) -> int:
    """How many words that hold a letter stand between spaces; a filled-in value is none."""
    return sum(any(map(str.isalpha, word)) for word in text.replace(FILLED_IN, "").split())


class _PieceFinder:
    """Every text in a module, whatever its length, except docstrings, --help texts and the patterns of re calls."""

    def __init__(self, module: ast.Module) -> None:
        self.module = module
        self.help_names = _find_names_used_only_in_help(module)
        self.help_values = {value for node in ast.walk(module) if isinstance(node, ast.For) for value in self._list_help_values(node)}

    def find(self) -> Iterator[tuple[int, str]]:
        waiting: list[ast.AST] = [self.module]
        while waiting:
            node = waiting.pop()
            if node in self.help_values:
                continue
            inner: list[ast.AST] = []
            text = _read_text(node, inner)
            if text is not None:
                yield node.lineno, text
                waiting += inner
            elif not self._is_left_out(node):
                skipped = node.args[:1] if _is_re_call(node) else []
                waiting += [child for child in ast.iter_child_nodes(node) if child not in skipped]

    def _list_help_values(self, loop: ast.For) -> Iterator[ast.expr]:
        """What a loop over a list written in the code, such as [("read", "Read a doc.")], gives to names that only the calls that build --help read."""
        if not isinstance(loop.iter, ast.List | ast.Tuple):
            return
        for item in loop.iter.elts:
            is_unpacked = isinstance(loop.target, ast.Tuple) and isinstance(item, ast.Tuple | ast.List)
            pairs = zip(loop.target.elts, item.elts, strict=False) if is_unpacked else [(loop.target, item)]
            yield from (value for target, value in pairs if isinstance(target, ast.Name) and target.id in self.help_names)

    def _is_left_out(self, node: ast.AST) -> bool:
        if isinstance(node, ast.Expr):
            return isinstance(node.value, ast.Constant)
        if isinstance(node, ast.Assign):
            return all(isinstance(target, ast.Name) and target.id in self.help_names for target in node.targets)
        return _is_help_call(node)


def _read_text(node: ast.AST, inner: list[ast.AST]) -> str | None:
    """The text that a string expression makes, with {..} for each filled-in value, or None if it isn't one. inner gets the expressions that
    give those values, because they can hold texts of their own."""
    if isinstance(node, ast.Constant):
        return _NAMED_FIELD.sub(FILLED_IN, node.value) if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant):
                parts.append(value.value)
            else:
                parts.append(FILLED_IN)
                inner.append(value.value)
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        inner_of_sides: list[ast.AST] = []
        sides = [_read_text(side, inner_of_sides) for side in (node.left, node.right)]
        if sides == [None, None]:
            return None
        inner += inner_of_sides + [side for side, text in zip((node.left, node.right), sides, strict=True) if text is None]
        return "".join(FILLED_IN if text is None else text for text in sides)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        text = _read_text(node.left, inner)
        if text is not None:
            inner.append(node.right)
            return _PERCENT_FIELD.sub(FILLED_IN, text)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        text = _read_text(node.func.value, inner)
        if text is not None:
            inner += [*node.args, *(keyword.value for keyword in node.keywords)]
            return _FORMAT_FIELD.sub(FILLED_IN, text)
    return None


def _is_help_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    name = node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id if isinstance(node.func, ast.Name) else ""
    return _HELP_CALL.fullmatch(name) is not None


def _is_re_call(node: ast.AST) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id == "re"


def _find_names_used_only_in_help(module: ast.Module) -> set[str]:
    """The constants, such as an epilog, that only the calls that build --help read."""

    def list_names_read(nodes: Iterable[ast.AST]) -> list[str]:
        return [node.id for node in nodes if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)]

    everywhere = list_names_read(ast.walk(module))
    in_help = list_names_read({inner for node in ast.walk(module) if _is_help_call(node) for inner in ast.walk(node)})
    return {name for name in in_help if everywhere.count(name) == in_help.count(name)}


def build_batches(programs: Iterable[Program], unread: Collection[str]) -> list[Batch]:
    """The unread pieces of the programs, in the programs' order. A piece of several programs goes with the first of them."""
    batches: list[Batch] = []
    shared: list[tuple[Program, list[str]]] = []  # small programs that will share a batch
    taken: set[str] = set()

    def close_shared() -> None:
        if shared:
            batches.append(Batch(tuple(program.path for program, _ in shared), tuple(piece for _, pieces in shared for piece in pieces)))
            shared.clear()

    for program in programs:
        pieces = [piece for piece in program.pieces if piece in unread and piece not in taken]
        taken.update(pieces)
        if not pieces:
            continue
        if len(pieces) > MAX_BATCH_PIECES:
            close_shared()
            batches += [Batch((program.path,), tuple(pieces[start : start + MAX_BATCH_PIECES])) for start in range(0, len(pieces), MAX_BATCH_PIECES)]
            continue
        together = [*shared, (program, pieces)]
        if sum(len(p) for _, p in together) > MAX_BATCH_PIECES or sum(p.line_count for p, _ in together) > MAX_SHARED_BATCH_LINES:
            close_shared()
        shared.append((program, pieces))
    close_shared()
    return batches


if __name__ == "__main__":
    print("tool_message_cold_read: Run the package instead: uv run python -m nn.pinfo.prose_review.tool_message_cold_read", file=sys.stderr)
    sys.exit(2)
