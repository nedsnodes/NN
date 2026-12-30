"""Find functions that are nearly the same, and runs of statements that stand in several functions, by the shape of their syntax.

Names of variables, constants, docstrings and comments don't count. Names of called functions, attributes and keyword arguments count in
functions, but not in blocks, whose copies may call different functions.
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

from nn.common.reviewed_items__common import hash_content

MIN_FUNCTION_NODES = 28  # smaller functions aren't compared
RUN_LENGTH = 5  # nodes in a row that are compared as one
COMMON_RUN_FUNCTIONS = 40  # a run that is in more functions than this says nothing
MIN_RARE_SHARE = 0.25  # of the smaller function's runs: in common, and not such runs
MIN_SIMILARITY = 0.42  # share of runs in common, of all runs of both
CONTAINED_SHARE, CONTAINED_NODES = 0.8, 80  # or this share of the smaller function's runs, if it has at least so many nodes
MIN_BLOCK_NODES, MAX_BLOCK_STATEMENTS = 50, 12
MIN_SHARED_CALLS = 0.5  # of the functions that a block's copies call
GIT_TIMEOUT_S = 60
_BUILDS_PARSER = re.compile(r"build_\w*parser(?:#\d+)?$")  # option parsers look alike, but each has its own options and help
_TEST_FILE = re.compile(r"(^|/)tests/|__test\.py$|(^|/)conftest\.py$")


type _SyntaxByNode = dict[ast.AST, tuple[str, frozenset[str]]]


@dataclass(frozen=True)
class Function:
    id: str  # PATH::QUALIFIED_NAME
    path: str
    line: int
    end: int
    shape: tuple[str, ...]
    runs: frozenset[tuple[str, ...]]


@dataclass(frozen=True)
class Repeat:
    """Two similar functions, or one block of statements in several places. key names them without line numbers, so that it lasts."""

    key: str
    content_hash: str
    functions: tuple[str, ...]  # IDs of the functions
    places: tuple[str, ...]  # PATH:LINE-END NAME
    similarity: float | None  # None for a block


@dataclass(frozen=True)
class _Block:
    function: str
    path: str
    line: int
    end: int
    size: int
    calls: frozenset[str]

    @property
    def place(self) -> str:
        return f"{self.path}:{self.line}-{self.end} (in {self.function.partition('::')[2]})"

    def is_inside(self, other: _Block) -> bool:
        return self.path == other.path and other.line <= self.line and self.end <= other.end

    def overlaps(self, other: _Block) -> bool:
        return self.path == other.path and self.line <= other.end and other.line <= self.end


def list_python_files(repo: Path, *, tests: bool) -> list[str]:
    done = subprocess.run(["git", "ls-files", "-z", "*.py"], cwd=repo, capture_output=True, text=True, timeout=GIT_TIMEOUT_S, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"git ls-files failed in {repo}: {done.stderr.strip()}")
    # What a symbolic link leads to has its own path.
    paths = [path for path in done.stdout.split("\0") if path and (repo / path).is_file() and not (repo / path).is_symlink()]
    return [path for path in paths if bool(_TEST_FILE.search(path)) == tests]


def find_repeats(repo: Path, *, tests: bool) -> list[Repeat]:
    trees = {path: ast.parse((repo / path).read_text(encoding="utf-8"), filename=path) for path in list_python_files(repo, tests=tests)}
    functions = [function for path, tree in trees.items() for function in _list_functions(path, tree)]
    repeats = [*_find_similar_functions(functions), *_find_repeated_blocks(trees)]
    return sorted((repeat for repeat in repeats if not all(map(_BUILDS_PARSER.search, repeat.functions))), key=lambda repeat: repeat.key)


def _walk_with_names(path: str, tree: ast.Module) -> list[tuple[ast.AST, str]]:
    """Each node with the ID of the function that holds it or that it is. A second function of the same name in a file gets #2."""
    seen: Counter[str] = Counter()
    named = []

    def walk(node: ast.AST, name: str, function: str) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            name = f"{name}.{node.name}" if name else node.name
            if not isinstance(node, ast.ClassDef):
                seen[name] += 1
                function = f"{path}::{name}" + (f"#{seen[name]}" if seen[name] > 1 else "")
        named.append((node, function))
        for child in ast.iter_child_nodes(node):
            walk(child, name, function)

    walk(tree, "", f"{path}::(top level)")
    return named


def _list_functions(path: str, tree: ast.Module) -> Iterator[Function]:
    for node, name in _walk_with_names(path, tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            shape = _list_shape(node)
            if len(shape) >= MIN_FUNCTION_NODES:
                runs = frozenset(shape[i : i + RUN_LENGTH] for i in range(len(shape) - RUN_LENGTH + 1))
                yield Function(name, path, node.lineno, node.end_lineno or node.lineno, shape, runs)


def _list_statements(node: ast.AST, field: str) -> list[ast.stmt]:
    """The statements in this field of the node, without a function's docstring."""
    statements = getattr(node, field, None)
    if not isinstance(statements, list):  # such as the body of a lambda
        return []
    has_docstring = field == "body" and isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and ast.get_docstring(node) is not None
    return statements[1:] if has_docstring else statements


def _list_shape(function: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, ...]:
    shape: list[str] = []

    def add(node: ast.AST) -> None:
        if isinstance(node, ast.expr_context):
            return
        name = type(node).__name__
        if isinstance(node, ast.Attribute):
            name += f".{node.attr}"
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            name += f":{node.func.id}"
        elif isinstance(node, ast.keyword):
            name += f":{node.arg}"
        shape.append(name)
        for child in ast.iter_child_nodes(node):
            add(child)

    for statement in _list_statements(function, "body"):
        add(statement)
    return tuple(shape)


def _find_similar_functions(functions: list[Function]) -> Iterator[Repeat]:
    holders: dict[tuple[str, ...], list[int]] = defaultdict(list)
    for number, function in enumerate(functions):
        for run in function.runs:
            holders[run].append(number)
    in_common = Counter(pair for numbers in holders.values() if len(numbers) <= COMMON_RUN_FUNCTIONS for pair in combinations(numbers, 2))
    for (first, second), rare_runs in in_common.items():
        one, other = sorted((functions[first], functions[second]), key=lambda function: function.id)
        if one.path == other.path and one.line <= other.end and other.line <= one.end:  # one is inside the other
            continue
        shared, smaller = len(one.runs & other.runs), min(len(one.runs), len(other.runs))
        if rare_runs < MIN_RARE_SHARE * smaller:
            continue
        similarity = shared / len(one.runs | other.runs)
        contained = shared >= CONTAINED_SHARE * smaller and min(len(one.shape), len(other.shape)) >= CONTAINED_NODES
        if similarity >= MIN_SIMILARITY or contained:
            yield Repeat(
                key=f"{one.id} | {other.id}",
                content_hash=hash_content(*one.shape, "|", *other.shape),
                functions=(one.id, other.id),
                places=tuple(f"{function.path}:{function.line}-{function.end} {function.id.partition('::')[2]}" for function in (one, other)),
                similarity=round(similarity, 2),
            )


def _find_repeated_blocks(trees: dict[str, ast.Module]) -> Iterator[Repeat]:
    found: dict[str, list[_Block]] = defaultdict(list)
    for path, tree in trees.items():
        syntax: _SyntaxByNode = {}
        for node, function in _walk_with_names(path, tree):
            if isinstance(node, ast.Module | ast.ClassDef):
                continue
            for field in ("body", "orelse", "finalbody"):
                for shape, block in _list_blocks(path, function, _list_statements(node, field), syntax):
                    found[shape].append(block)
    kept: list[list[_Block]] = []
    apart = ((shape, _leave_out_overlaps(blocks)) for shape, blocks in found.items())
    repeated = ((shape, blocks) for shape, blocks in apart if len(blocks) > 1)
    for shape, blocks in sorted(repeated, key=lambda item: -item[1][0].size):  # the largest first, so that its parts are left out
        if all(any(block.is_inside(larger) for others in kept for larger in others) for block in blocks):
            continue
        called_by_all, called = frozenset.intersection(*(b.calls for b in blocks)), frozenset.union(*(b.calls for b in blocks))
        if len(called_by_all) < MIN_SHARED_CALLS * len(called):
            continue
        kept.append(blocks)
        functions = tuple(sorted(block.function for block in blocks))
        content_hash = hash_content(shape)
        yield Repeat(f"block {content_hash[:12]}: {' | '.join(functions)}", content_hash, functions, tuple(block.place for block in blocks), None)


def _leave_out_overlaps(blocks: list[_Block]) -> list[_Block]:
    """Of blocks of one shape, those that share no statement. In a row of like statements, 1 and 2 would else be a copy of 2 and 3."""
    kept: list[_Block] = []
    for block in blocks:
        if not any(block.overlaps(earlier) for earlier in kept):
            kept.append(block)
    return kept


def _list_blocks(path: str, function: str, statements: list[ast.stmt], syntax: _SyntaxByNode) -> Iterator[tuple[str, _Block]]:
    """Every run of 2 or more statements that is large enough, with its shape: node types only, whatever is named or called."""
    found = [_find_syntax(statement, syntax) for statement in statements]
    sizes = [shape.count("(") for shape, _ in found]
    for first in range(len(statements)):
        for last in range(first + 1, min(len(statements), first + MAX_BLOCK_STATEMENTS)):
            size = sum(sizes[first : last + 1])
            if size >= MIN_BLOCK_NODES:
                calls = frozenset().union(*(calls for _, calls in found[first : last + 1]))
                shape = "|".join(shape for shape, _ in found[first : last + 1])
                yield shape, _Block(function, path, statements[first].lineno, statements[last].end_lineno or 0, size, calls)


def _find_syntax(node: ast.AST, known: _SyntaxByNode) -> tuple[str, frozenset[str]]:
    """The types of the node and all nodes in it, as one text, and the names of what they call. known keeps each, as a block in a block needs it again."""
    if node not in known:
        children = [_find_syntax(child, known) for child in ast.iter_child_nodes(node) if not isinstance(child, ast.expr_context)]
        calls = frozenset().union(*(calls for _, calls in children))
        if isinstance(node, ast.Call):
            calls |= {node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "?")}
        known[node] = f"{type(node).__name__}({','.join(shape for shape, _ in children)})", calls
    return known[node]


if __name__ == "__main__":
    print("repeated_code_find: Run the package instead: uv run python -m nn.operations.maintenance.repeated_code_find", file=sys.stderr)
    sys.exit(2)
