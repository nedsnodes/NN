"""Export NN Google Docs to Markdown, record applied suggestions in a committed manifest, and run the export gate.

Plain code, no model. Reads which Google Doc goes to which file from a local JSON config file
(default ``~/.config/nedsnodes/docs-export.json``), so the list of docs and the machine-specific
paths stay out of Git.

Modes:
  - ``--export``: export every configured doc via ``nn-gdocs export --pending-suggestions apply`` (``exclude`` for a doc
    that anyone with its link can open, because someone outside NN could have made its suggestions),
    rewrite links to exported docs as relative ``.md`` paths, turn links to Drive-only docs into plain text, write
    the manifest (``docs_export_manifest.json``, beside this file), diff it against the previous committed manifest (reporting added and
    removed suggestion IDs so any rejected suggestion is explicitly caught and reverted), and run the gate.
  - ``--verify-gate``: run the export gate against the working tree, offline. The manifest lists every export except AGENTS.md, wherever it is.

Run via:
    uv run python -m nn.pinfo.docs_system.docs_export --export --repo-root .
    uv run python -m nn.pinfo.docs_system.docs_export --verify-gate --repo-root .
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.nn_gdocs_run__common import NnGdocsError, find_nn_gdocs, run_nn_gdocs
from nn.pinfo.doc_header__common import find_header_lines, is_header_line, remove_marks

DEFAULT_CONFIG_PATH = Path.home() / ".config" / "nedsnodes" / "docs-export.json"
MANIFEST_REL_PATH = Path("src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json")
# The gate looks here, and in the repo's root, for exports missing from the manifest.
EXPORT_SEARCH_DIRS = ("docs", "src/nn")
# Markdown under src/nn that isn't a docs export: plain_text_masters_export writes the first two kinds, and the third is written in Git.
NON_EXPORT_SUFFIXES = ("__prompt.md", "__instructions.md", "__messages.md")
_TOOL_NAME = "docs_export"
_EXIT_CODES = {"ok": 0, "gate_failed": 1}

# An address ends before a space, a bracket, a < (as of a <br> in a table cell), a code mark, a quote mark, a bold mark or a table's |, and before punctuation that ends a sentence.
_ADDRESS_REST = r"""(?:[^\s)\]<>`"*|]*[^\s)\]<>`"*|.,;:!?'\\])"""
# A browser signed in to several accounts adds /u/N/ to a doc's address; a Workspace domain adds /a/DOMAIN/.
DOC_URL_RE = re.compile(rf"https?://docs\.google\.com/(?:a/[^/\s]+/)?document/(?:u/\d+/)?d/([A-Za-z0-9_-]+)(?:/{_ADDRESS_REST}?)?")
GOOGLE_REDIRECT_RE = re.compile(rf"https://www\.google\.com/url\?{_ADDRESS_REST}")
# In ordinary text, nn-gdocs writes the _ of an address as \_, as it does everywhere.
_ESCAPED_GOOGLE_ADDRESS_RE = re.compile(r"https?://(?:docs|drive|www)\.google\.com/[^\s)\]>`]*\\_[^\s)\]>`]*")
REF_DEF_RE = re.compile(r"^\[([^\]]+)\]:\s*<?([^>\s]+)>?\s*$", re.MULTILINE)
# A link's text may hold escaped brackets, and pairs of brackets one level deep. It ends at a blank line at the latest,
# or a long text full of escaped brackets would take seconds to search.
_LINK_CHARACTER = r"\\.|[^\[\]\\\n]|\\?\n(?!\n)"
LINK_TEXT = rf"((?:{_LINK_CHARACTER}|\[(?:{_LINK_CHARACTER})*\])+)"
INLINE_LINK_RE = re.compile(rf"\[{LINK_TEXT}\]\(([^)]+)\)")

LINK_MD_RE = re.compile(r"\]\(([^)#]+?\.md)(?:#[^)]+)?\)")
REF_LINK_MD_RE = re.compile(r"^\[([^\]]+)\]:\s*<?([^>\s#]+?\.md)(?:#[^>\s]+)?>?\s*$", re.MULTILINE)
# Any Google Docs or Drive address. One that isn't a Google Doc (an image, folder or sheet) is never exported.
DRIVE_URL_RE = re.compile(r"https?://(?:docs|drive)\.google\.com/")
# Whatever the address's form, a run of 15 or more ID characters in it is taken as a Drive ID.
REAL_DRIVE_URL_RE = re.compile(r"(?:docs|drive)\.google\.com/[^\s)\]>`]*?(?:[A-Za-z0-9_-]|\\_){15,}")
# A real account name starts with a word character, so placeholders such as `/Users/...` pass.
PRIVATE_PATH_RE = re.compile(r"/(?:Users|home)/\w[\w.-]*", re.IGNORECASE)
# Claude Code names transcript folders after the path with / as -, so -Users-NAME-NN leaks the account name too.
# Real account names are lowercase; uppercase placeholders such as -Users-USER-NN pass.
PRIVATE_DASH_PATH_RE = re.compile(r"(?<![\w-])-(?:Users|home)-[a-z][a-z0-9_.]*-")
EMAIL_RE = re.compile(r"[\w.!#$%&'*+_=?^{}|~-]+@(?:[\w-]+\.)+[\w-]{2,}", re.IGNORECASE)
ALLOWED_EMAILS = frozenset({"noreply@anthropic.com"})
SUG_MARKER_RE = re.compile(r"\[\+SUGGESTED_INS:|\[-SUGGESTED_DEL:")
BULLET_HEADING_RE = re.compile(r"^\s*[-*]\s+#{1,6}\s+", re.MULTILINE)
PLACEHOLDER_LINK_RE = re.compile(r"(?<!`)\[[^\]]+\]\((?:url|https?://\.\.\.)\)(?!`)")
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")

GdocsRunner = Callable[[list[str]], dict[str, Any]]


class DocsExportError(Exception):
    """Configuration, manifest, file, CLI, or nn-gdocs execution error (exit 2)."""


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise DocsExportError(f"Cannot read {path}: {exc}") from exc


@dataclass(frozen=True)
class ExportConfig:
    account: str
    doc_export_map: dict[str, str]
    redirect_map: dict[str, str] = field(default_factory=dict)
    drive_only_ids: frozenset[str] = field(default_factory=frozenset)
    retired_files: tuple[str, ...] = ()
    hand_exported_files: frozenset[str] = field(default_factory=lambda: frozenset({"AGENTS.md"}))
    never_overwrite_files: frozenset[str] = field(default_factory=lambda: frozenset({"README.md"}))
    forbidden_substrings: tuple[str, ...] = ()
    held_back_files: frozenset[str] = frozenset()  # their copies in the repo stay as they are, until somebody takes them off this list
    manifesto_doc_id: str = ""  # What is NedsNodes (NN): not exported, and doc_header_sweep leaves it out


def resolve_nn_gdocs_bin(explicit: str | None = None) -> str:
    """find_nn_gdocs, with this module's error."""
    try:
        return find_nn_gdocs(explicit)
    except NnGdocsError as error:
        raise DocsExportError(str(error)) from error


def load_export_config(path: Path) -> ExportConfig:
    """Load the local docs-export JSON config."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        doc_export_map = raw["doc_export_map"]
        account = raw["account"]
    except (OSError, ValueError, KeyError) as exc:
        raise DocsExportError(f"Can't use export config {path}: {type(exc).__name__}: {exc}") from exc
    forbidden_substrings = raw.get("forbidden_substrings", [])
    if not isinstance(forbidden_substrings, list) or any(not isinstance(text, str) or not text for text in forbidden_substrings):
        raise DocsExportError("Export config 'forbidden_substrings' must be a list of non-empty strings.")
    return ExportConfig(
        account=account,
        doc_export_map=doc_export_map,
        redirect_map=raw.get("redirect_map", {}),
        drive_only_ids=frozenset(raw.get("drive_only_ids", ())),
        retired_files=tuple(raw.get("retired_files", ())),
        hand_exported_files=frozenset(raw.get("hand_exported_files", ("AGENTS.md",))),
        never_overwrite_files=frozenset(raw.get("never_overwrite_files", ("README.md",))),
        forbidden_substrings=tuple(forbidden_substrings),
        held_back_files=frozenset(raw.get("held_back_files", ())),
        manifesto_doc_id=raw.get("manifesto_doc_id", ""),
    )


def make_subprocess_runner(nn_gdocs_bin: str, account: str) -> GdocsRunner:
    """run_nn_gdocs for this program and account, with this module's error."""

    def _run(args: list[str]) -> dict[str, Any]:
        try:
            return run_nn_gdocs(args, account=account, nn_gdocs=nn_gdocs_bin)
        except NnGdocsError as error:
            raise DocsExportError(str(error)) from error

    return _run


def unwrap_google_redirect(url: str) -> str:
    if url.startswith("https://www.google.com/url?"):
        qs = parse_qs(urlparse(url).query)
        if qs.get("q"):
            return qs["q"][0]  # parse_qs has decoded it
    return url


def _rel_path(from_repo_rel: str, to_repo_rel: str) -> str:
    from_dir = str(Path(from_repo_rel).parent)
    rel = os.path.relpath(to_repo_rel, start=from_dir).replace("\\", "/")
    if not rel.startswith((".", "/")):
        rel = f"./{rel}" if from_dir != "." else rel
    return rel


DRIVE_ONLY_SUFFIX = " (Drive only)"
_OWNER_RE = re.compile(r"(Owner:[ \t*]*)((?:[\w-]|\\_)+)")  # the export writes a_b as a\_b


def rewrite_links(
    markdown: str,
    *,
    from_repo_rel: str,
    doc_export_map: dict[str, str],
    redirect_map: dict[str, str] | None = None,
    drive_only_ids: frozenset[str] = frozenset(),
    unlisted_ids_out: set[str] | None = None,
) -> str:
    """Rewrite links to exported Google Docs as relative ``.md`` paths; turn links to any other Google Doc into plain text.

    A Google Doc is Drive-only when it is listed in ``drive_only_ids`` or has no path in ``doc_export_map`` or
    ``redirect_map``. Every other Drive item (an image, folder or sheet) is Drive-only too. Its link keeps the link text followed by `` (Drive only)``, so no link that a reader of the repo can't open reaches Git.
    A bare Drive URL with no link text is left as is for the export gate to reject.
    When ``unlisted_ids_out`` is given, the ID of each Drive-only doc not listed in ``drive_only_ids`` is added
    to it, so the caller can warn: such a doc may be a public doc missing from ``doc_export_map``.
    """
    redir = redirect_map or {}
    md = _ESCAPED_GOOGLE_ADDRESS_RE.sub(lambda m: m.group(0).replace("\\_", "_"), markdown)
    md = GOOGLE_REDIRECT_RE.sub(lambda m: unwrap_google_redirect(m.group(0)), md)

    def _export_target(did: str, *, record_unlisted: bool = True) -> str | None:
        if did in drive_only_ids:
            return None
        target = doc_export_map.get(did) or redir.get(did)
        if target is None and record_unlisted and unlisted_ids_out is not None:
            unlisted_ids_out.add(did)
        return target

    ref_defs: dict[str, str] = {}
    for m in REF_DEF_RE.finditer(md):
        ref_defs[m.group(1)] = unwrap_google_redirect(m.group(2))

    drive_only_refs: set[str] = set()
    for ref_id, url in ref_defs.items():
        dm = DOC_URL_RE.search(url)
        if (dm and _export_target(dm.group(1)) is None) or (not dm and DRIVE_URL_RE.match(url)):
            drive_only_refs.add(ref_id)

    for ref_id in drive_only_refs:
        md = re.sub(rf"\[{LINK_TEXT}\]\[{re.escape(ref_id)}\]", lambda m: m.group(1) + DRIVE_ONLY_SUFFIX, md)
        md = re.sub(rf"^\[{re.escape(ref_id)}\]:.*(?:\n|$)", "", md, flags=re.MULTILINE)

    def _strip_or_rewrite_inline(m: re.Match[str]) -> str:
        label, raw_url = m.group(1), unwrap_google_redirect(m.group(2))
        dm = DOC_URL_RE.search(raw_url)
        if not dm and DRIVE_URL_RE.match(raw_url):
            return label + DRIVE_ONLY_SUFFIX
        if not dm:
            return f"[{label}]({raw_url})"
        target = _export_target(dm.group(1))
        if target is None:
            return label + DRIVE_ONLY_SUFFIX
        return f"[{label}]({_rel_path(from_repo_rel, target)})"

    md = INLINE_LINK_RE.sub(_strip_or_rewrite_inline, md)

    def _rewrite_bare_url(m: re.Match[str]) -> str:
        target = _export_target(m.group(1), record_unlisted=False)
        if target:
            return _rel_path(from_repo_rel, target)
        return m.group(0)

    md = DOC_URL_RE.sub(_rewrite_bare_url, md)
    return md.rstrip() + "\n"


def write_owner_line(markdown: str, owner: str) -> str:
    """Name the owner in the header: in place of the name that is there, else on a line of its own above the first line with a field or tags."""
    lines = markdown.splitlines()
    header = find_header_lines(markdown)
    for place in header:
        if found := _OWNER_RE.search(lines[place]):
            if found[2].replace("\\", "") != owner:
                lines[place] = f"{lines[place][: found.start(2)]}{owner}{lines[place][found.end(2) :]}"
            return "\n".join(lines) + "\n"
    first = next((place for place in header if is_header_line(remove_marks(lines[place]))), 0)
    return "\n".join([*lines[:first], f"Owner: {owner}", "", *lines[first:]]) + "\n"


def load_manifest(path: Path) -> dict[str, list[str]]:
    """Read the manifest into ``{repo_rel_path: sorted_suggestion_ids}``."""
    if not path.exists():
        return {}
    files = json.loads(path.read_text(encoding="utf-8"))["files"]
    return {rel: sorted(entry["applied_suggestion_ids"]) for rel, entry in files.items()}


def build_manifest_payload(applied_by_file: dict[str, list[str]]) -> dict[str, Any]:
    """Build the deterministic JSON structure written to the manifest."""
    return {
        "version": 1,
        "files": {rel: {"applied_suggestion_ids": sorted(set(sids))} for rel, sids in sorted(applied_by_file.items())},
    }


def diff_manifests(prev: dict[str, list[str]], curr: dict[str, list[str]]) -> dict[str, Any]:
    """Compare previous and current manifest suggestion IDs so rejections/accepts are visible."""
    prev_files = set(prev)
    curr_files = set(curr)
    added_ids: dict[str, list[str]] = {}
    removed_ids: dict[str, list[str]] = {}

    for rel in sorted(prev_files | curr_files):
        old_set = set(prev.get(rel, ()))
        new_set = set(curr.get(rel, ()))
        added = sorted(new_set - old_set)
        removed = sorted(old_set - new_set)
        if added:
            added_ids[rel] = added
        if removed:
            removed_ids[rel] = removed

    return {
        "added_files": sorted(curr_files - prev_files),
        "removed_files": sorted(prev_files - curr_files),
        "added_suggestion_ids": added_ids,
        "removed_suggestion_ids": removed_ids,
    }


def export_docs(
    *,
    repo_root: Path,
    config: ExportConfig,
    runner: GdocsRunner,
) -> dict[str, Any]:
    """Export every configured doc via ``nn-gdocs`` and write the manifest."""
    manifest_path = repo_root / MANIFEST_REL_PATH
    previous_manifest = load_manifest(manifest_path)

    # Fetch and validate every Drive export before modifying disk (so a mid-run Drive error
    # never deletes retired files or leaves a half-written tree).
    listed = runner(["list-folder", "--open_to_anyone", "--drive_values"])["files"]
    closed_ids = {file["id"] for file in listed if file.get("open_to_anyone") is False}  # null: Drive doesn't say
    owners = {file["id"]: (file.get("drive_values") or {}).get("owner") for file in listed}
    without_suggestions: list[str] = []
    staged_files: list[tuple[str, str]] = []
    applied_by_file: dict[str, list[str]] = {}
    unlisted_by_doc: dict[str, list[str]] = {}
    for doc_id, repo_rel in sorted(config.doc_export_map.items(), key=lambda x: x[1]):
        if repo_rel in config.never_overwrite_files or repo_rel in config.hand_exported_files:
            continue
        if repo_rel in config.held_back_files:
            if repo_rel in previous_manifest:
                applied_by_file[repo_rel] = previous_manifest[repo_rel]
            continue
        if doc_id not in closed_ids:
            without_suggestions.append(repo_rel)
        res = runner(["export", doc_id, "--pending-suggestions", "apply" if doc_id in closed_ids else "exclude"])
        markdown = res["markdown"]
        sids = sorted(str(s) for s in (res.get("applied_suggestion_ids") or []))
        applied_by_file[repo_rel] = sids

        unlisted: set[str] = set()
        rewritten = rewrite_links(
            markdown,
            from_repo_rel=repo_rel,
            doc_export_map=config.doc_export_map,
            redirect_map=config.redirect_map,
            drive_only_ids=config.drive_only_ids,
            unlisted_ids_out=unlisted,
        )
        for did in unlisted:
            unlisted_by_doc.setdefault(did, []).append(repo_rel)
        owner = owners.get(doc_id)
        staged_files.append((repo_rel, write_owner_line(rewritten, owner) if owner else rewritten))

    for repo_rel, rewritten in staged_files:
        out_path = repo_root / repo_rel
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rewritten, encoding="utf-8")

    removed_retired: list[str] = []
    for old_rel in config.retired_files:
        p = repo_root / old_rel
        if p.exists():
            p.unlink()
            removed_retired.append(old_rel)

    manifest_diff = diff_manifests(previous_manifest, applied_by_file)
    manifest_payload = build_manifest_payload(applied_by_file)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return {
        "exported_count": len(staged_files),
        "docs_with_applied_suggestions": sum(1 for v in applied_by_file.values() if v),
        "total_applied_suggestion_ids": sum(len(v) for v in applied_by_file.values()),
        "exported_without_suggestions": without_suggestions,
        "removed_retired_files": removed_retired,
        "manifest_path": str(MANIFEST_REL_PATH),
        "manifest_diff": manifest_diff,
        "unlisted_drive_only_links": {did: sorted(rels) for did, rels in sorted(unlisted_by_doc.items())},
    }


def _strip_inline_code(text: str) -> str:
    return INLINE_CODE_RE.sub("", text)


def _line_number(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _drive_url_errors(rel: str, text: str) -> list[str]:
    """Report the line of each Drive URL."""
    return [f"REAL DRIVE URL in {rel}:{_line_number(text, m.start())}" for m in REAL_DRIVE_URL_RE.finditer(text)]


def _privacy_errors(rel: str, text: str, forbidden: tuple[str, ...]) -> list[str]:
    errors = []
    for number, line in enumerate(text.splitlines(), start=1):
        location = f"{rel}:{number}"
        if PRIVATE_PATH_RE.search(line) or PRIVATE_DASH_PATH_RE.search(line):
            errors.append(f"PRIVACY LEAK in {location} (local path)")
        if any(m.group().casefold() not in ALLOWED_EMAILS for m in EMAIL_RE.finditer(line)):
            errors.append(f"PRIVACY LEAK in {location} (email address)")
    if forbidden:
        folded = _fold(text)
        for needle in forbidden:
            numbers = sorted({_line_number(folded, found.start()) for found in re.finditer(re.escape(needle), folded)})
            errors.extend(f"FORBIDDEN SUBSTRING in {rel}:{number}" for number in numbers)
    return errors


def _fold(text: str) -> str:
    """As forbidden texts are compared: an export writes a_b as a\\_b."""
    return text.casefold().replace("\\", "")


def _commit_errors(repo_root: Path, forbidden: tuple[str, ...]) -> tuple[int, list[str]]:
    """Forbidden texts in the message or the added lines of each commit that main doesn't have; of a merge, the lines that differ from Git's own merge. A push makes them all public, also what a later commit takes out."""

    def run_git(*arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", "-C", str(repo_root), *arguments], capture_output=True, text=True, errors="replace", check=False)

    if not forbidden or run_git("rev-parse", "--verify", "--quiet", "origin/main").returncode:
        return 0, []
    listed = run_git("rev-list", "origin/main..HEAD")
    if listed.returncode:
        raise DocsExportError(f"Git couldn't list the commits that main doesn't have: {listed.stderr.strip()}")
    errors = []
    commits = listed.stdout.split()
    for commit in commits:
        shown = run_git("show", "--remerge-diff", "--unified=0", "--no-color", "--no-ext-diff", "--format=%B", commit)
        if shown.returncode:
            raise DocsExportError(f"Git couldn't show commit {commit}: {shown.stderr.strip()}")
        message, *files = re.split(r"^diff --git .*$", shown.stdout, flags=re.MULTILINE)
        added = [line for file in files for line in file.splitlines() if line.startswith("+")]
        folded = _fold("\n".join([message, *added]))
        if any(needle in folded for needle in forbidden):
            errors.append(
                f"FORBIDDEN SUBSTRING in commit {commit[:9]}: a push makes it public, also if a later commit takes the text out. If it isn't pushed yet, make the branch again without it. If it is, do what the git-and-github skill says about private data in a pushed commit"
            )
    return len(commits), errors


def find_exports_on_disk(repo_root: Path) -> set[str]:
    """Every Markdown file that looks like a docs export, as a repo-relative path. AGENTS.md and the root README.md aren't in the manifest."""
    found = {path.name for path in repo_root.glob("*.md")} - {"AGENTS.md", "README.md"}
    for search_dir in EXPORT_SEARCH_DIRS:
        for folder, subfolders, names in os.walk(repo_root / search_dir):
            subfolders[:] = [name for name in subfolders if not name.startswith(".")]  # .venv and caches hold other projects' Markdown
            relative = Path(folder).relative_to(repo_root)
            for name in names:
                other = search_dir == "src/nn" and (name.endswith(NON_EXPORT_SUFFIXES) or (name == "README.md" and "docs" not in relative.parts))
                if name.endswith(".md") and not other:
                    found.add((relative / name).as_posix())
    return found


def verify_export_gate(
    *,
    repo_root: Path,
    config: ExportConfig | None = None,
) -> dict[str, Any]:
    """Verify exported Markdown files + manifest against privacy, link, formatting, and suggestion rules.

    An error names the file and the line, never the text found there: CI logs are public, and any text may hold something private.
    """
    errors: list[str] = []
    manifest_path = repo_root / MANIFEST_REL_PATH
    manifest_files = set(load_manifest(manifest_path))

    # Check a file that is in the manifest or only looks like an export, so one missing from the manifest is still checked.
    on_disk = find_exports_on_disk(repo_root) | {rel for rel in manifest_files if (repo_root / rel).is_file()}
    files = [repo_root / rel for rel in sorted(on_disk)]
    agents_md = repo_root / "AGENTS.md"
    if agents_md.exists():
        files.insert(0, agents_md)
    link_count = 0
    forbidden = tuple(_fold(needle) for needle in config.forbidden_substrings) if config is not None else ()

    for path in files:
        rel = path.relative_to(repo_root).as_posix()
        text = _read_text(path)

        errors.extend(_drive_url_errors(rel, text))
        errors.extend(_privacy_errors(rel, text, forbidden))
        for m in SUG_MARKER_RE.finditer(text):
            errors.append(f"SUGGESTION MARKER in {rel}:{_line_number(text, m.start())}")
        for m in BULLET_HEADING_RE.finditer(text):
            errors.append(f"BULLETED HEADING in {rel}:{_line_number(text, m.end())}")
        without_code = _strip_inline_code(text)
        for m in PLACEHOLDER_LINK_RE.finditer(without_code):
            errors.append(f"UNBACKTICKED PLACEHOLDER LINK in {rel}:{_line_number(without_code, m.start())}")

        targets = [(m.start(1), m.group(1)) for m in LINK_MD_RE.finditer(text)] + [(m.start(2), m.group(2)) for m in REF_LINK_MD_RE.finditer(text)]
        for offset, target in targets:
            if target.startswith(("http://", "https://")):
                continue
            link_count += 1
            if not (path.parent / target).resolve().exists():
                errors.append(f"BROKEN RELATIVE LINK in {rel}:{_line_number(text, offset)}")

    # The manifest itself holds no Drive URLs or private text, and lists exactly the exports on disk.
    manifest_text = manifest_path.read_text(encoding="utf-8") if manifest_path.exists() else ""
    errors.extend(_drive_url_errors(str(MANIFEST_REL_PATH), manifest_text))
    errors.extend(_privacy_errors(str(MANIFEST_REL_PATH), manifest_text, forbidden))
    errors.extend(f"MANIFEST ORPHAN ENTRY (file missing on disk): {rel}" for rel in sorted(manifest_files - on_disk))
    errors.extend(f"DOC MISSING FROM MANIFEST: {rel}" for rel in sorted(on_disk - manifest_files))

    commits_checked, commit_errors = _commit_errors(repo_root, forbidden)
    errors.extend(commit_errors)

    return {
        "ok": len(errors) == 0,
        "files_checked": len(files),
        "relative_links_checked": link_count,
        "commits_checked": commits_checked,
        "errors": errors,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=_TOOL_NAME,
        prog=_TOOL_NAME,
        description=(
            "Export NN Google Docs to Markdown with a committed manifest and verify the export gate. "
            "Exit 0 when clean, 1 when the export gate fails, 2 on config/CLI/runtime errors."
        ),
    )
    parser.add_argument("--repo-root", type=Path, default=Path.cwd(), help="Path to NN repository root (default: cwd).")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help=f"Local private export config JSON (default: {DEFAULT_CONFIG_PATH}).")
    parser.add_argument("--nn-gdocs-bin", help="Explicit path to nn-gdocs executable (default: NN_GDOCS_BIN or local venv).")
    parser.add_argument("--export", action="store_true", help="Run full Drive -> Markdown export + manifest update + gate check.")
    parser.add_argument("--verify-gate", action="store_true", help="Run the export verification gate on the repository.")
    return parser


def run_docs_export_cli(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.export and not args.verify_gate:
        return print_tool_output(_TOOL_NAME, {"output_state": "error", "reasons": ["Pass --export and/or --verify-gate."]}, _EXIT_CODES)

    result: dict[str, Any] = {"output_state": "ok"}
    try:
        repo_root = args.repo_root.resolve()
        need_config = args.export or args.config.exists()
        config = load_export_config(args.config) if need_config else None
        if args.export:
            assert config is not None
            runner = make_subprocess_runner(resolve_nn_gdocs_bin(args.nn_gdocs_bin), config.account)
            result["export"] = export_docs(repo_root=repo_root, config=config, runner=runner)
            unlisted = result["export"]["unlisted_drive_only_links"]
            if unlisted:
                result["warnings"] = [
                    f"Linked doc {did} (from {', '.join(rels)}) is in neither doc_export_map nor drive_only_ids, "
                    "so its links were written as '(Drive only)' text. If it should be public, add it to "
                    "doc_export_map and export again; if it's private, add it to drive_only_ids."
                    for did, rels in unlisted.items()
                ]
                print(
                    f"{_TOOL_NAME}: warning: {len(unlisted)} linked doc(s) are in neither doc_export_map nor "
                    "drive_only_ids; see 'warnings' in the JSON output.",
                    file=sys.stderr,
                )

        gate = verify_export_gate(repo_root=repo_root, config=config)
        result["gate"] = gate
        if not gate["ok"]:
            result["output_state"] = "gate_failed"
            result["reasons"] = gate["errors"][:50]
    except Exception as exc:  # noqa: BLE001 - required top-level CLI catch (JSON error + exit 2)
        msg = " ".join(str(exc).split()) or type(exc).__name__
        # If the export had already written its files, result still says what it changed.
        result = {**result, "output_state": "error", "reasons": [msg]}
    return print_tool_output(_TOOL_NAME, result, _EXIT_CODES)
