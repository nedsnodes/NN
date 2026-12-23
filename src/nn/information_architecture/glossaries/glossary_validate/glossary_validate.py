"""Validate NN's system glossaries against each other, and compile the project glossary from them.

Each system glossary is a Markdown table with the columns Term, Meaning and (optionally) Also Written.
The rules come from NN Glossary Tiers and Mini-Agent Context__hld §9:

1. A term, matched by its name and Also Written forms (ignoring case and plurals), has the same row in every
   system glossary that holds it (whitespace aside).
2. No form belongs to two different terms.
3. No form matches a name in a companion list, unless the row links to that list.
4. No term's name or form is in NN Weak Names.
5. Each Meaning is 60 words or fewer, or ends in a link.

It also reports, without failing, a term from another system that a system's docs use but its glossary lacks.
After a pass, --compile-to writes the project glossary's body: every term held by 2 or more systems.

The glossaries are read from a sources file (glossary_sources.json beside this module by default), so a change to
the doc tree changes data, not code. --source files reads the repo's Markdown; --source drive reads each path's
Google Doc (found through the docs export config) with its pending suggestions applied.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_TOOL_NAME = "glossary_validate"
DEFAULT_SOURCES_PATH = Path(__file__).with_name("glossary_sources.json")
DEFAULT_EXPORT_CONFIG_PATH = Path.home() / ".config" / "nedsnodes" / "docs-export.json"
DEFAULT_NN_GDOCS = Path.home() / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"
MEANING_WORD_LIMIT = 60
PROJECT_GLOSSARY_MIN_SYSTEMS = 2
NN_GDOCS_TIMEOUT_S = 120

Runner = Callable[..., subprocess.CompletedProcess[str]]
TextReader = Callable[[str], str]


class GlossaryValidateError(Exception):
    """An input the tool needs is missing or unusable (exit 2)."""


@dataclass(frozen=True)
class GlossaryRow:
    system: str
    path: str
    term: str
    meaning: str
    also_written: tuple[str, ...]

    @property
    def forms(self) -> tuple[str, ...]:
        return (self.term, *self.also_written)


@dataclass(frozen=True)
class SystemGlossarySource:
    system: str
    path: str
    docs: tuple[str, ...] = ()


@dataclass(frozen=True)
class GlossarySources:
    system_glossaries: tuple[SystemGlossarySource, ...]
    companion_lists: tuple[str, ...]
    weak_names: str


@dataclass
class Findings:
    failures: list[dict[str, Any]] = field(default_factory=list)
    missing_terms: list[dict[str, Any]] = field(default_factory=list)

    def fail(self, rule: str, term: str, detail: str, fix: str, places: list[str]) -> None:
        self.failures.append({"rule": rule, "term": term, "places": places, "detail": detail, "fix": fix})


# ---------- Markdown parsing ----------

_CELL_SPLIT = re.compile(r"(?<!\\)\|")


def _clean_cell(cell: str) -> str:
    text = cell.strip().replace("\\_", "_").replace("\\|", "|").replace("\\[", "[").replace("\\]", "]")
    text = re.sub(r"\\(.)", r"\1", text)
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
    return text.strip()


def _bare_name(cell: str) -> str:
    """A name cell without Markdown, backticks or a leading #, $ or / (so '#edit' matches 'edit')."""
    text = _clean_cell(cell).replace("`", "")
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return text.strip().lstrip("#$/").strip()


def markdown_tables(text: str) -> list[list[list[str]]]:
    """Each table as a list of rows (header first, separator dropped), each row a list of raw cells."""
    tables: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in [*text.splitlines(), ""]:
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|") and len(stripped) > 1:
            cells = [c for c in _CELL_SPLIT.split(stripped[1:-1])]
            if not all(re.fullmatch(r"\s*:?-{3,}:?\s*", c) for c in cells):
                current.append(cells)
            continue
        if current:
            tables.append(current)
            current = []
    return tables


def _split_forms(cell: str) -> tuple[str, ...]:
    return tuple(form for form in (_bare_name(part) for part in re.split(r"[,;]", _clean_cell(cell))) if form)


def parse_system_glossary(system: str, path: str, text: str) -> list[GlossaryRow]:
    """The rows of every table whose header starts with Term and has a Meaning column."""
    rows: list[GlossaryRow] = []
    for table in markdown_tables(text):
        header = [_bare_name(c).lower() for c in table[0]]
        if not header or header[0] != "term":
            continue
        meaning_col = next((i for i, h in enumerate(header) if h.startswith("meaning")), None)
        also_col = next((i for i, h in enumerate(header) if h.startswith("also written")), None)
        if meaning_col is None:
            raise GlossaryValidateError(f"{path}: a Term table has no Meaning column (header: {table[0]}); add one.")
        for cells in table[1:]:
            if len(cells) <= meaning_col or not _bare_name(cells[0]):
                continue
            also = _split_forms(cells[also_col]) if also_col is not None and also_col < len(cells) else ()
            rows.append(GlossaryRow(system, path, _bare_name(cells[0]), _clean_cell(cells[meaning_col]), also))
    return rows


def first_column_names(text: str) -> list[str]:
    """The first-column entries of every table in a list doc (a companion list or NN Weak Names)."""
    return [name for table in markdown_tables(text) for cells in table[1:] if (name := _bare_name(cells[0]))]


# ---------- matching ----------


def form_key(form: str) -> str:
    """Case-folded, whitespace-collapsed, with a plural ending removed, so 'Mini-Agents' matches 'mini-agent'."""
    key = " ".join(form.lower().split())
    for ending in ("ches", "shes", "sses", "xes"):
        if key.endswith(ending):
            return key[:-2]
    if key.endswith("s") and not key.endswith("ss") and len(key) > 3:
        return key[:-1]
    return key


def _normal_space(text: str) -> str:
    return " ".join(text.split())


def _row_place(row: GlossaryRow) -> str:
    return f"{row.system} ({row.path})"


def group_terms(rows: list[GlossaryRow]) -> list[list[GlossaryRow]]:
    """Rows joined by any shared form key are one term (union-find), in a stable order."""
    parent = list(range(len(rows)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    first_row_for_key: dict[str, int] = {}
    for i, row in enumerate(rows):
        for key in {form_key(f) for f in row.forms}:
            if key in first_row_for_key:
                parent[root(i)] = root(first_row_for_key[key])
            else:
                first_row_for_key[key] = i
    groups: dict[int, list[GlossaryRow]] = {}
    for i, row in enumerate(rows):
        groups.setdefault(root(i), []).append(row)
    return sorted(groups.values(), key=lambda g: form_key(g[0].term))


def _ends_in_link(meaning: str) -> bool:
    return bool(re.search(r"(\]\([^)]+\)|https?://\S+)[).;:]*\s*$", meaning.strip()))


# ---------- the rules ----------


def validate(
    rows: list[GlossaryRow],
    companion_names: dict[str, tuple[list[str], tuple[str, ...]]],
    weak_names: list[str],
    findings: Findings,
) -> list[list[GlossaryRow]]:
    """Apply rules 1 to 5 to the rows; return the term groups. companion_names maps a list's path to
    (its names, the strings a row's Meaning contains when it links to that list)."""
    groups = group_terms(rows)
    for group in groups:
        term = group[0].term
        places = [_row_place(r) for r in group]
        if len({r.path for r in group}) < len(group):
            same = [f"'{r.term}' in {_row_place(r)}" for r in group]
            findings.fail(
                "form_claimed_twice",
                term,
                f"These rows share a name or Also Written form (ignoring case and plurals) inside one glossary: {', '.join(same)}.",
                "Merge them into one row, or give each its own form that no other row uses.",
                places,
            )
        if len({_row_content(r) for r in group}) > 1:
            variants = [f"{_row_place(r)}: '{r.term}' = {r.meaning[:160]!r} (also written: {', '.join(r.also_written) or 'none'})" for r in group]
            findings.fail(
                "copies_differ",
                term,
                "Every system glossary that holds this term must hold the same row (Term, Meaning and Also Written, character for character apart from spacing); these differ: "
                + " | ".join(variants),
                f"Pick the right row and copy it, unchanged, into every glossary listed in places, in one round. Until they match, {PROJECT_GLOSSARY_NAME} is not recompiled.",
                places,
            )
    weak_keys = {form_key(n): n for n in weak_names}
    for group in groups:
        for row in _distinct_rows(group):
            places = [_row_place(r) for r in group if _row_content(r) == _row_content(row)]
            _validate_row(row, places, companion_names, weak_keys, findings)
    return groups


def _row_content(row: GlossaryRow) -> tuple[str, str, tuple[str, ...]]:
    return (_normal_space(row.term), _normal_space(row.meaning), tuple(_normal_space(f) for f in row.also_written))


def _distinct_rows(group: list[GlossaryRow]) -> list[GlossaryRow]:
    """One row per distinct content, so a term copied into many glossaries is reported once."""
    seen: dict[tuple[str, str, tuple[str, ...]], GlossaryRow] = {}
    for row in group:
        seen.setdefault(_row_content(row), row)
    return list(seen.values())


def _validate_row(
    row: GlossaryRow,
    places: list[str],
    companion_names: dict[str, tuple[list[str], tuple[str, ...]]],
    weak_keys: dict[str, str],
    findings: Findings,
) -> None:
    """Rules 3 to 5 for one row's content, held in every glossary listed in places."""
    where = ", ".join(places)
    keys = {form_key(f) for f in row.forms}
    for path, (names, link_markers) in companion_names.items():
        clash = sorted({n for n in names if form_key(n) in keys})
        if clash and not any(marker in row.meaning for marker in link_markers):
            findings.fail(
                "companion_list_clash",
                row.term,
                f"'{row.term}' (in {where}) matches {', '.join(clash)} in the companion list {path}, and its Meaning doesn't link to that list.",
                f"If it is the same thing, link the Meaning to {path} in every copy; if not, rename the term (NN Naming Rules).",
                places,
            )
    weak = sorted({n for k, n in weak_keys.items() if k in keys})
    if weak:
        findings.fail(
            "weak_name",
            row.term,
            f"'{row.term}' (in {where}) uses {', '.join(weak)}, which NN Weak Names lists as a word to avoid.",
            "Rename it with the replacement NN Weak Names gives, in every glossary that holds it.",
            places,
        )
    words = len(re.sub(r"\]\([^)]*\)", "]", row.meaning).split())
    if words > MEANING_WORD_LIMIT and not _ends_in_link(row.meaning):
        findings.fail(
            "meaning_too_long",
            row.term,
            f"The Meaning of '{row.term}' (in {where}) is {words} words; the limit is {MEANING_WORD_LIMIT} unless it ends in a link.",
            f"Cut it to a summary of {MEANING_WORD_LIMIT} words or fewer that ends with a link to the page that holds the rest, in every copy.",
            places,
        )


def report_missing_terms(sources: GlossarySources, rows: list[GlossaryRow], groups: list[list[GlossaryRow]], read: TextReader, findings: Findings) -> None:
    """Report-only: a term from another system that a system's docs use, absent from that system's glossary."""
    for source in sources.system_glossaries:
        if not source.docs:
            continue
        text = "\n".join(read(path) for path in source.docs)
        held = {form_key(f) for r in rows if r.system == source.system for f in r.forms}
        for group in groups:
            forms = {f for r in group for f in r.forms}
            if {form_key(f) for f in forms} & held:
                continue
            for form in sorted(forms):
                if re.search(r"(?<![\w-])" + re.escape(form) + r"(?:s|es)?(?![\w-])", text, re.IGNORECASE):
                    findings.missing_terms.append(
                        {"system": source.system, "term": group[0].term, "form_found": form, "held_by": sorted({r.system for r in group})}
                    )
                    break


# ---------- the compiler ----------

PROJECT_GLOSSARY_NAME = "NN Glossary"


def compile_project_glossary(groups: list[list[GlossaryRow]], sources: GlossarySources) -> tuple[str, int]:
    """The project glossary's body (everything below its header) and its term count."""
    shared = [g for g in groups if len({r.system for r in g}) >= PROJECT_GLOSSARY_MIN_SYSTEMS]
    lines = [
        (
            f"This glossary is generated: every term held by {PROJECT_GLOSSARY_MIN_SYSTEMS} or more system glossaries, with its one definition."
            " Don't edit it; change the term in every system glossary that holds it, and the next run recompiles this page."
        ),
        "",
        "| System | Glossary |",
        "| --- | --- |",
        *[f"| {s.system} | {s.path} |" for s in sources.system_glossaries],
        "",
        "| Term | Meaning | Also Written | Systems |",
        "| --- | --- | --- | --- |",
    ]
    for group in shared:
        row = group[0]
        cells = [row.term, row.meaning, ", ".join(row.also_written), ", ".join(sorted({r.system for r in group}))]
        lines.append("| " + " | ".join(c.replace("|", "\\|") for c in cells) + " |")
    return "\n".join(lines) + "\n", len(shared)


# ---------- inputs ----------


def load_sources(path: Path) -> GlossarySources:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise GlossaryValidateError(f"can't read the sources file {path}: {error}") from error
    try:
        systems = tuple(SystemGlossarySource(str(s["system"]), str(s["path"]), tuple(str(d) for d in s.get("docs", []))) for s in raw["system_glossaries"])
        return GlossarySources(systems, tuple(str(p) for p in raw["companion_lists"]), str(raw["weak_names"]))
    except (KeyError, TypeError) as error:
        raise GlossaryValidateError(
            f"the sources file {path} needs system_glossaries (a list of {{system, path, docs}}), companion_lists and weak_names: {error!r}"
        ) from error


def file_reader(repo_root: Path) -> TextReader:
    def read(path: str) -> str:
        try:
            return (repo_root / path).read_text(encoding="utf-8")
        except OSError as error:
            raise GlossaryValidateError(f"can't read {repo_root / path}: {error}") from error

    return read


def doc_ids_by_path(export_config: Path) -> dict[str, str]:
    try:
        doc_map = json.loads(export_config.read_text(encoding="utf-8"))["doc_export_map"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise GlossaryValidateError(f"can't read doc_export_map from the docs export config {export_config}: {error!r}") from error
    return {str(path): str(doc_id) for doc_id, path in doc_map.items()}


def drive_reader(export_config: Path, nn_gdocs: Path, account: str, run: Runner) -> TextReader:
    """Read each path's Google Doc as Markdown with its pending suggestions applied."""
    ids = doc_ids_by_path(export_config)

    def read(path: str) -> str:
        doc_id = ids.get(path)
        if not doc_id:
            raise GlossaryValidateError(f"{path} has no Google Doc in doc_export_map ({export_config}); add the doc's ID there, or run with --source files.")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "doc.md"
            command = [str(nn_gdocs), "--account", account, "export", doc_id, "--pending-suggestions", "apply", "-o", str(out)]
            try:
                done = run(command, capture_output=True, text=True, timeout=NN_GDOCS_TIMEOUT_S)
            except (OSError, subprocess.TimeoutExpired) as error:
                raise GlossaryValidateError(f"nn-gdocs export of {path} failed: {type(error).__name__}: {error}") from error
            if done.returncode != 0:
                raise GlossaryValidateError(f"nn-gdocs export of {path} ({doc_id}) exited {done.returncode}: {done.stderr.strip()[-300:]}")
            return out.read_text(encoding="utf-8")

    return read


def _write_atomically(target: Path, text: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        if target.exists():
            os.chmod(tmp, target.stat().st_mode & 0o777)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# ---------- the run ----------


def validate_glossaries(
    sources: GlossarySources,
    read: TextReader,
    link_markers: Callable[[str], tuple[str, ...]],
    compile_to: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    findings = Findings()
    rows = [row for s in sources.system_glossaries for row in parse_system_glossary(s.system, s.path, read(s.path))]
    companions = {path: (first_column_names(read(path)), link_markers(path)) for path in sources.companion_lists}
    weak = first_column_names(read(sources.weak_names))
    groups = validate(rows, companions, weak, findings)
    report_missing_terms(sources, rows, groups, read, findings)
    passed = not findings.failures
    result: dict[str, Any] = {
        "output_state": "pass" if passed else "fail",
        "system_glossaries": len(sources.system_glossaries),
        "rows": len(rows),
        "terms": len(groups),
        "failures": findings.failures,
        "missing_terms": findings.missing_terms,
        "reasons": [],
        "warnings": [],
    }
    if not sources.system_glossaries:
        result["warnings"].append("The sources file lists no system glossaries yet, so there was nothing to validate or compile.")
    if compile_to is None:
        return result
    result["dry_run"] = dry_run
    if not passed:
        result["changed"] = False
        result["reasons"].append(f"Not compiled: fix the failures first; {compile_to} is left as it was.")
        return result
    body, count = compile_project_glossary(groups, sources)
    result["project_terms"] = count
    result["changed"] = not compile_to.exists() or compile_to.read_text(encoding="utf-8") != body
    if result["changed"] and not dry_run:
        _write_atomically(compile_to, body)
    result["compiled_to"] = str(compile_to)
    return result


def run_glossary_validate_cli(argv: list[str] | None = None, run: Runner = subprocess.run) -> int:
    parser = argparse.ArgumentParser(
        prog="uv run python -m nn.information_architecture.glossaries.glossary_validate",
        description=(
            "Validate the system glossaries against each other, the companion lists and NN Weak Names; with --compile-to, "
            "then write the project glossary's body. Exit 0 if every rule passed, 1 if any failed (nothing is compiled), "
            "2 if it could not run."
        ),
        allow_abbrev=False,
    )
    parser.add_argument("--sources", type=Path, default=DEFAULT_SOURCES_PATH, help="the sources file (default: glossary_sources.json beside this tool)")
    parser.add_argument(
        "--source",
        choices=["files", "drive"],
        default="files",
        help="read the repo's Markdown (default) or each doc on Drive with its pending suggestions applied",
    )
    parser.add_argument(
        "--repo-root", type=Path, default=Path.cwd(), help="the checkout the paths are relative to, for --source files (default: the current folder)"
    )
    parser.add_argument(
        "--export-config", type=Path, default=DEFAULT_EXPORT_CONFIG_PATH, help="the docs export config that maps paths to doc IDs, for --source drive"
    )
    parser.add_argument("--docs-account", default="claude", help="the Google Docs account that reads, for --source drive (default claude)")
    parser.add_argument("--compile-to", type=Path, help="after a pass, write the project glossary's body (Markdown, below its header) here")
    parser.add_argument("--dry-run", action="store_true", help="with --compile-to: report whether it would change, without writing")
    args = parser.parse_args(argv)
    try:
        sources = load_sources(args.sources)
        if args.source == "drive":
            read = drive_reader(args.export_config, DEFAULT_NN_GDOCS, args.docs_account, run)
            ids = doc_ids_by_path(args.export_config)
        else:
            read = file_reader(args.repo_root)
            ids = {}

        def link_markers(path: str) -> tuple[str, ...]:
            return tuple(m for m in (Path(path).name, ids.get(path, "")) if m)

        result = validate_glossaries(sources, read, link_markers, args.compile_to, args.dry_run)
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"{_TOOL_NAME}: {exc}\n")
        print(json.dumps({"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}))
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if result["failures"]:
        sys.stderr.write(f"{_TOOL_NAME}: {len(result['failures'])} rule failures; nothing compiled\n")
    return 1 if result["failures"] else 0


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.information_architecture.glossaries.glossary_validate\n")
    sys.exit(2)
