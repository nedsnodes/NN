"""Find functions that are nearly the same, and runs of statements that stand in several functions, by the shape of their syntax.
Also find functions of the same name in several files: in names that only one file uses, that is a hint at the same job.

Names of variables, constants, docstrings and comments don't count. Names of called functions, attributes and keyword arguments count in
functions, but not in blocks, whose copies may call different functions.
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

from nn.common.command_run__common import run_command
from nn.common.reviewed_items__common import hash_content
from nn.operations.maintenance.repeated_code_find.typescript_syntax_read import read_typescript_syntax

MIN_FUNCTION_NODES = 28  # smaller functions aren't compared
RUN_LENGTH = 5  # nodes in a row that are compared as one
COMMON_RUN_FUNCTIONS = 40  # a run that is in more functions than this says nothing
CONTAINED_SHARE, CONTAINED_NODES = 0.8, 80  # or this share of the smaller function's runs, if it has at least so many nodes
MAX_BLOCK_STATEMENTS = 12
MIN_SHARED_CALLS = 0.5  # of the functions that a block's copies call
GIT_TIMEOUT_S = 60
_BUILDS_PARSER = re.compile(r"build_\w*parser(?:#\d+)?$")  # option parsers look alike, but each has its own options and help
# Names that say nothing of a copy: every command has the first two, every test its own of the third, and the last two stand for no name.
_NAME_WITHOUT_HINT = re.compile(r"main|build_parser|test_.*|.*_callback|anonymous")
_TEST_FILE = re.compile(r"(^|/)tests?/|__test\.py$|(^|/)conftest\.py$|\.test\.[a-z]+$")
TYPESCRIPT_FILES = ("*.ts", "*.tsx", "*.mts", "*.cts", "*.js", "*.jsx", "*.mjs", "*.cjs")
OTHER_CODE_FILES = ("*.sh", "*.css", "*.html", "*.sql")  # never searched


@dataclass(frozen=True)
class Limits:
    """How alike two places must be to be listed."""

    rare_share: float  # of the smaller function's runs: in common, and not in more than COMMON_RUN_FUNCTIONS functions
    similarity: float  # share of runs in common, of all runs of both
    block_nodes: int


STRICT_LIMITS = Limits(rare_share=0.25, similarity=0.42, block_nodes=50)
# For TypeScript outside tests: it says the same in fewer nodes. In a project of 18,500 lines, 3 of 4 pairs at the strict limits were
# real copies, and 7 of the 19 more that these limits give, among them the most harmful one.
LOOSE_LIMITS = Limits(rare_share=0.2, similarity=0.28, block_nodes=28)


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
    similarity: float | None  # only for similar functions
    found_by: str  # similar_functions, block or same_name


@dataclass(frozen=True)
class _Statement:
    line: int
    end: int
    shape: str  # node types only, whatever is named or called
    calls: frozenset[str]


@dataclass(frozen=True)
class _StatementList:
    """Statements that stand one after the other."""

    function: str
    path: str
    statements: list[_Statement]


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


def list_code_files(repo: Path, patterns: Sequence[str], *, tests: bool) -> list[str]:
    listed = run_command(["git", "-C", str(repo), "ls-files", "-z", *patterns], subprocess.run, timeout=GIT_TIMEOUT_S, error=RuntimeError).stdout
    # What a symbolic link leads to has its own path.
    paths = [path for path in listed.split("\0") if path and (repo / path).is_file() and not (repo / path).is_symlink()]
    return [path for path in paths if bool(_TEST_FILE.search(path)) == tests]


def count_files_not_searched(repo: Path, *, has_typescript: bool) -> dict[str, int]:
    """By ending, the files of code that find_repeats leaves out, tests included, so that nobody takes its silence for no repeats."""
    patterns = OTHER_CODE_FILES if has_typescript else (*TYPESCRIPT_FILES, *OTHER_CODE_FILES)
    files = [path for tests in (False, True) for path in list_code_files(repo, patterns, tests=tests)]
    return dict(sorted(Counter(Path(path).suffix for path in files).items()))


def find_repeats(repo: Path, *, tests: bool, typescript: Path | None = None) -> list[Repeat]:
    """The repeats in the Python files and, with typescript (the folder of a TypeScript package), in the TypeScript and JavaScript files."""
    repeats = _compare(*_read_python(repo, list_code_files(repo, ["*.py"], tests=tests)), STRICT_LIMITS)
    if typescript:
        code = _read_typescript(repo, list_code_files(repo, TYPESCRIPT_FILES, tests=tests), typescript)
        repeats += _compare(*code, STRICT_LIMITS if tests else LOOSE_LIMITS)
    return sorted((repeat for repeat in repeats if not all(map(_BUILDS_PARSER.search, repeat.functions))), key=lambda repeat: repeat.key)


def _compare(functions: list[Function], statement_lists: list[_StatementList], limits: Limits) -> list[Repeat]:
    large_enough = [function for function in functions if len(function.shape) >= MIN_FUNCTION_NODES]
    return [*_find_similar_functions(large_enough, limits), *_find_repeated_blocks(statement_lists, limits), *_find_same_names(functions)]


def _find_same_names(functions: list[Function]) -> Iterator[Repeat]:
    """Functions outside classes and other functions that have the same name in several files, whatever their code."""
    named: dict[str, list[Function]] = defaultdict(list)
    for function in functions:
        name = function.id.partition("::")[2].partition("#")[0]
        if "." not in name and not _NAME_WITHOUT_HINT.fullmatch(name):
            named[name].append(function)
    for name, same in named.items():
        if len({function.path for function in same}) > 1:
            ids = tuple(sorted({f"{function.path}::{name}" for function in same}))
            # The hash leaves out the code: a name was judged as a hint, which a change in one of the functions doesn't make new.
            places = tuple(_describe_place(function) for function in sorted(same, key=lambda function: function.id))
            yield Repeat(f"name {name}: {' | '.join(ids)}", hash_content(*ids), ids, places, None, "same_name")


def _read_python(repo: Path, paths: list[str]) -> tuple[list[Function], list[_StatementList]]:
    functions: list[Function] = []
    statement_lists: list[_StatementList] = []
    for path in paths:
        tree = ast.parse((repo / path).read_text(encoding="utf-8"), filename=path)
        syntax: _SyntaxByNode = {}
        for node, name in _walk_with_names(path, tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                functions.append(_make_function(name, path, node.lineno, node.end_lineno or node.lineno, _list_shape(node)))
            if isinstance(node, ast.Module | ast.ClassDef):
                continue
            for field in ("body", "orelse", "finalbody"):
                statements = [_Statement(s.lineno, s.end_lineno or 0, *_find_syntax(s, syntax)) for s in _list_statements(node, field)]
                statement_lists.append(_StatementList(name, path, statements))
    return functions, statement_lists


def _read_typescript(repo: Path, paths: list[str], typescript: Path) -> tuple[list[Function], list[_StatementList]]:
    functions: list[Function] = []
    statement_lists: list[_StatementList] = []
    for path, syntax in read_typescript_syntax(repo, paths, typescript).items():
        for item in syntax["functions"]:
            functions.append(_make_function(f"{path}::{item['name']}", path, item["line"], item["end"], tuple(item["shape"])))
        for item in syntax["statement_lists"]:
            statements = [_Statement(s["line"], s["end"], s["shape"], frozenset(s["calls"])) for s in item["statements"]]
            statement_lists.append(_StatementList(f"{path}::{item['function']}", path, statements))
    return functions, statement_lists


def _make_function(name: str, path: str, line: int, end: int, shape: tuple[str, ...]) -> Function:
    runs = frozenset(shape[i : i + RUN_LENGTH] for i in range(len(shape) - RUN_LENGTH + 1))
    return Function(name, path, line, end, shape, runs)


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


def _describe_place(function: Function) -> str:
    return f"{function.path}:{function.line}-{function.end} {function.id.partition('::')[2]}"


def _find_similar_functions(functions: list[Function], limits: Limits) -> Iterator[Repeat]:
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
        if rare_runs < limits.rare_share * smaller:
            continue
        similarity = shared / len(one.runs | other.runs)
        contained = shared >= CONTAINED_SHARE * smaller and min(len(one.shape), len(other.shape)) >= CONTAINED_NODES
        if similarity >= limits.similarity or contained:
            yield Repeat(
                key=f"{one.id} | {other.id}",
                content_hash=hash_content(*one.shape, "|", *other.shape),
                functions=(one.id, other.id),
                places=(_describe_place(one), _describe_place(other)),
                similarity=round(similarity, 2),
                found_by="similar_functions",
            )


def _find_repeated_blocks(statement_lists: list[_StatementList], limits: Limits) -> Iterator[Repeat]:
    found: dict[str, list[_Block]] = defaultdict(list)
    for statement_list in statement_lists:
        for shape, block in _list_blocks(statement_list, limits.block_nodes):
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
        yield Repeat(f"block {content_hash[:12]}: {' | '.join(functions)}", content_hash, functions, tuple(block.place for block in blocks), None, "block")


def _leave_out_overlaps(blocks: list[_Block]) -> list[_Block]:
    """Of blocks of one shape, those that share no statement. In a row of like statements, 1 and 2 would else be a copy of 2 and 3."""
    kept: list[_Block] = []
    for block in blocks:
        if not any(block.overlaps(earlier) for earlier in kept):
            kept.append(block)
    return kept


def _list_blocks(listed: _StatementList, min_nodes: int) -> Iterator[tuple[str, _Block]]:
    """Every run of 2 or more statements that is large enough, with its shape."""
    statements = listed.statements
    sizes = [statement.shape.count("(") for statement in statements]
    for first in range(len(statements)):
        for last in range(first + 1, min(len(statements), first + MAX_BLOCK_STATEMENTS)):
            size = sum(sizes[first : last + 1])
            if size >= min_nodes:
                run = statements[first : last + 1]
                calls = frozenset().union(*(statement.calls for statement in run))
                shape = "|".join(statement.shape for statement in run)
                yield shape, _Block(listed.function, listed.path, run[0].line, run[-1].end, size, calls)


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
