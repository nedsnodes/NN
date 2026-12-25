"""Export NN Google Docs to Markdown, record applied suggestions in a committed manifest, and run the export gate.

Plain code, no model. Reads which Google Doc goes to which file from a local JSON config file
(default ``~/.config/nedsnodes/docs-export.json``), so no Drive IDs or machine-specific
paths live in Git.

Modes:
  - ``--export``: export every configured doc via ``nn-gdocs export --pending-suggestions apply``,
    rewrite links to exported docs as relative ``.md`` paths, turn links to Drive-only docs into plain text, write
    the manifest (``docs_export_manifest.json``, beside this file), diff it against the previous committed manifest (reporting added and
    removed suggestion IDs so any rejected suggestion is explicitly caught and reverted), and run the gate.
  - ``--verify-gate``: run the export gate against the working tree (offline checks plus optional
    ``--check-drive-suggestions`` against live Drive). The manifest lists every export except AGENTS.md, wherever it is.

Run via:
    uv run python -m nn.PIA.prose_info.docs_export --export --repo-root .
    uv run python -m nn.PIA.prose_info.docs_export --verify-gate --repo-root .
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

DEFAULT_CONFIG_PATH = Path.home() / ".config" / "nedsnodes" / "docs-export.json"
MANIFEST_REL_PATH = Path("src/nn/PIA/prose_info/docs_export/docs_export_manifest.json")
# The gate looks here, and in the repo's root, for exports missing from the manifest.
EXPORT_SEARCH_DIRS = ("docs", "src/nn")
# Markdown under src/nn that isn't a docs export: plain_text_masters_export writes it.
NON_EXPORT_SUFFIXES = ("__prompt.md", "__instructions.md")
_TOOL_NAME = "docs_export"
_SUBPROCESS_TIMEOUT_S = 120.0

# A browser signed in to several accounts adds /u/N/ to a doc's address; a Workspace domain adds /a/DOMAIN/.
DOC_URL_RE = re.compile(r"https?://docs\.google\.com/(?:a/[^/\s]+/)?document/(?:u/\d+/)?d/([A-Za-z0-9_-]+)(?:/[^\s\)\]>]*)?")
GOOGLE_REDIRECT_RE = re.compile(r"https://www\.google\.com/url\?[^\s\)\]>]+")
REF_DEF_RE = re.compile(r"^\[([^\]]+)\]:\s*<?([^>\s]+)>?\s*$", re.MULTILINE)
# A link's text may hold escaped brackets, and pairs of brackets one level deep. It ends at a blank line at the latest,
# or a long text full of escaped brackets would take seconds to search.
_LINK_CHARACTER = r"\\.|[^\[\]\\\n]|\\?\n(?!\n)"
LINK_TEXT = rf"((?:{_LINK_CHARACTER}|\[(?:{_LINK_CHARACTER})*\])+)"
INLINE_LINK_RE = re.compile(rf"\[{LINK_TEXT}\]\(([^)]+)\)")

LINK_ADDRESS_RE = re.compile(r"\]\([^()\s]*\)")
MARKDOWN_ESCAPE_RE = re.compile(r"\\([!-/:-@\[-`{-~])")
LINK_MD_RE = re.compile(r"\]\(([^)#]+?\.md)(?:#[^)]+)?\)")
REF_LINK_MD_RE = re.compile(r"^\[([^\]]+)\]:\s*<?([^>\s#]+?\.md)(?:#[^>\s]+)?>?\s*$", re.MULTILINE)
# Any Google Docs or Drive address. One that isn't a Google Doc (an image, folder or sheet) is never exported.
DRIVE_URL_RE = re.compile(r"https?://(?:docs|drive)\.google\.com/")
# Whatever the address's form, a run of 15 or more ID characters in it is taken as a Drive ID.
REAL_DRIVE_URL_RE = re.compile(r"(?:docs|drive)\.google\.com/[^\s)\]>`]*?[A-Za-z0-9_-]{15,}")
# A real account or volume name starts with a word character, so placeholders such as `/Users/...` pass.
PRIVATE_PATH_RE = re.compile(r"/(?:Users|Volumes|home)/\w[\w.-]*", re.IGNORECASE)
# Claude Code names transcript folders after the path with / as -, so -Users-NAME-NN leaks the account name too.
# Real account names are lowercase; uppercase placeholders such as -Users-USER-NN pass.
PRIVATE_DASH_PATH_RE = re.compile(r"(?<![\w-])-(?:Users|Volumes|home)-[a-z][a-z0-9_.]*-")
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
    accepted_only_files: frozenset[str] = field(default_factory=lambda: frozenset({"AGENTS.md"}))
    never_overwrite_files: frozenset[str] = field(default_factory=lambda: frozenset({"README.md"}))
    forbidden_substrings: tuple[str, ...] = ()


def resolve_nn_gdocs_bin(explicit: str | None = None) -> str:
    """Resolve the nn-gdocs CLI binary without hardcoding machine-specific paths."""
    default_venv_bin = Path.home() / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"
    chosen = explicit or os.environ.get("NN_GDOCS_BIN") or (str(default_venv_bin) if default_venv_bin.is_file() else None) or shutil.which("nn-gdocs")
    if not chosen:
        raise DocsExportError("Could not find nn-gdocs executable; pass --nn-gdocs-bin PATH or set NN_GDOCS_BIN.")
    return chosen


def _read_text_list(raw: dict[str, Any], name: str) -> list[str] | None:
    """The config's list of texts under name, without blanks; None if it isn't there."""
    values = raw.get(name)
    if values is None:
        return None
    if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
        raise DocsExportError(f"Export config '{name}' must be a list of texts.")
    return [value.strip() for value in values if value.strip()]


def load_export_config(path: Path) -> ExportConfig:
    """Load and validate the local docs-export JSON config (fails closed on invalid config)."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise DocsExportError(f"Cannot read export config {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise DocsExportError(f"Export config {path} is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise DocsExportError(f"Export config {path} must be a JSON object.")

    account = raw.get("account")
    if not isinstance(account, str) or not account.strip():
        raise DocsExportError("Export config 'account' must be a non-empty string.")

    raw_map = raw.get("doc_export_map")
    if not isinstance(raw_map, dict) or not raw_map:
        raise DocsExportError("Export config 'doc_export_map' must be a non-empty object mapping doc_id -> repo_rel_path.")
    doc_export_map: dict[str, str] = {}
    for did, rel in raw_map.items():
        if not isinstance(did, str) or not did.strip() or not isinstance(rel, str) or not rel.strip():
            raise DocsExportError("Every entry in 'doc_export_map' must map a non-empty doc ID to a non-empty relative path.")
        if rel.strip().startswith("docs/"):
            raise DocsExportError(
                f"Export config {path} is out of date: 'doc_export_map' sends a doc to {rel.strip()}, but docs/ is no longer used. "
                f"Take the new paths from {MANIFEST_REL_PATH}."
            )
        doc_export_map[did.strip()] = rel.strip()
    path_counts = Counter(os.path.normpath(rel) for rel in doc_export_map.values())
    shared_paths = sorted(rel for rel, count in path_counts.items() if count > 1)
    if shared_paths:
        raise DocsExportError(f"Export config {path}: 'doc_export_map' sends more than one doc to {', '.join(shared_paths)}. Give each doc its own path.")

    raw_redir = raw.get("redirect_map")
    if raw_redir is None:
        raw_redir = {}
    if not isinstance(raw_redir, dict) or any(not isinstance(value, str) for value in raw_redir.values()):
        raise DocsExportError("Export config 'redirect_map' must be a JSON object that maps doc IDs to paths.")
    redirect_map = {k.strip(): v.strip() for k, v in raw_redir.items() if k.strip() and v.strip()}

    drive_only_ids = frozenset(_read_text_list(raw, "drive_only_ids") or ())
    retired_files = tuple(_read_text_list(raw, "retired_files") or ())
    exported_and_retired = sorted(path_counts.keys() & {os.path.normpath(rel) for rel in retired_files})
    if exported_and_retired:
        raise DocsExportError(
            f"Export config {path}: {', '.join(exported_and_retired)} is in both 'doc_export_map' and 'retired_files', "
            "so an export would write it and then delete it. Take it out of one of them."
        )
    accepted_only = _read_text_list(raw, "accepted_only_files")
    accepted_only_files = frozenset({"AGENTS.md"} if accepted_only is None else accepted_only)
    never_overwrite = _read_text_list(raw, "never_overwrite_files")
    never_overwrite_files = frozenset({"README.md"} if never_overwrite is None else never_overwrite)

    raw_forbidden = raw.get("forbidden_substrings", [])
    if not isinstance(raw_forbidden, list) or any(not isinstance(x, str) or not x for x in raw_forbidden):
        raise DocsExportError("Export config 'forbidden_substrings' must be a list of non-empty strings.")
    forbidden_substrings = tuple(raw_forbidden)

    return ExportConfig(
        account=account.strip(),
        doc_export_map=doc_export_map,
        redirect_map=redirect_map,
        drive_only_ids=drive_only_ids,
        retired_files=retired_files,
        accepted_only_files=accepted_only_files,
        never_overwrite_files=never_overwrite_files,
        forbidden_substrings=forbidden_substrings,
    )


def _read_refusal_reasons(stdout: str) -> str:
    """nn-gdocs says why it refused only in its JSON's reasons, near the end, where a cut-off copy of the JSON would lose them."""
    try:
        return "; ".join(json.loads(stdout)["reasons"])
    except (json.JSONDecodeError, KeyError, TypeError):
        return ""


def make_subprocess_runner(nn_gdocs_bin: str, account: str) -> GdocsRunner:
    """Create a ``GdocsRunner`` that invokes ``nn-gdocs -a <account> ...`` and parses JSON stdout."""

    def _run(args: list[str]) -> dict[str, Any]:
        cmd = [nn_gdocs_bin, "-a", account, *args]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=_SUBPROCESS_TIMEOUT_S, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DocsExportError(f"Failed to run {' '.join(cmd)}: {exc}") from exc
        if proc.returncode != 0:
            err = (proc.stderr or _read_refusal_reasons(proc.stdout) or proc.stdout or "").strip()
            raise DocsExportError(f"nn-gdocs exited {proc.returncode} for {' '.join(args)}: {err[:400]}")
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise DocsExportError(f"nn-gdocs returned invalid JSON for {' '.join(args)}: {exc}") from exc
        if not isinstance(data, dict):
            raise DocsExportError(f"nn-gdocs returned non-object JSON for {' '.join(args)}.")
        return data

    return _run


def _unwrap_google_redirect(url: str) -> str:
    if url.startswith("https://www.google.com/url?"):
        qs = parse_qs(urlparse(url).query)
        if qs.get("q"):
            return unquote(qs["q"][0])
    return url


def _rel_path(from_repo_rel: str, to_repo_rel: str) -> str:
    from_dir = str(Path(from_repo_rel).parent)
    rel = os.path.relpath(to_repo_rel, start=from_dir).replace("\\", "/")
    if not rel.startswith((".", "/")):
        rel = f"./{rel}" if from_dir != "." else rel
    return rel


DRIVE_ONLY_SUFFIX = " (Drive only)"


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
    ``redirect_map``. Every other Drive item (an image, folder or sheet) is Drive-only too. Its link keeps the link text followed by `` (Drive only)``, so no Drive ID reaches Git.
    A bare Drive URL with no link text is left as is for the export gate to reject.
    When ``unlisted_ids_out`` is given, the ID of each Drive-only doc not listed in ``drive_only_ids`` is added
    to it, so the caller can warn: such a doc may be a public doc missing from ``doc_export_map``.
    """
    redir = redirect_map or {}
    md = GOOGLE_REDIRECT_RE.sub(lambda m: _unwrap_google_redirect(m.group(0)), markdown)

    def _export_target(did: str, *, record_unlisted: bool = True) -> str | None:
        if did in drive_only_ids:
            return None
        target = doc_export_map.get(did) or redir.get(did)
        if target is None and record_unlisted and unlisted_ids_out is not None:
            unlisted_ids_out.add(did)
        return target

    ref_defs: dict[str, str] = {}
    for m in REF_DEF_RE.finditer(md):
        ref_defs[m.group(1)] = _unwrap_google_redirect(m.group(2))

    drive_only_refs: set[str] = set()
    for ref_id, url in ref_defs.items():
        dm = DOC_URL_RE.search(url)
        if (dm and _export_target(dm.group(1)) is None) or (not dm and DRIVE_URL_RE.match(url)):
            drive_only_refs.add(ref_id)

    for ref_id in drive_only_refs:
        md = re.sub(rf"\[{LINK_TEXT}\]\[{re.escape(ref_id)}\]", lambda m: m.group(1) + DRIVE_ONLY_SUFFIX, md)
        md = re.sub(rf"^\[{re.escape(ref_id)}\]:.*(?:\n|$)", "", md, flags=re.MULTILINE)

    def _strip_or_rewrite_inline(m: re.Match[str]) -> str:
        label, raw_url = m.group(1), _unwrap_google_redirect(m.group(2))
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


def load_manifest(path: Path) -> dict[str, list[str]]:
    """Read the manifest into ``{repo_rel_path: sorted_suggestion_ids}``."""
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise DocsExportError(f"Cannot read manifest {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise DocsExportError(f"Manifest {path} is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise DocsExportError(f"Manifest {path} must be a JSON object.")
    files_obj = raw.get("files")
    if not isinstance(files_obj, dict):
        raise DocsExportError(f"Manifest {path} missing 'files' object.")
    out: dict[str, list[str]] = {}
    for rel, entry in files_obj.items():
        if isinstance(entry, dict):
            sids = entry.get("applied_suggestion_ids") or []
            out[str(rel)] = sorted(str(s) for s in sids)
    return out


def build_manifest_payload(
    applied_by_file: dict[str, list[str]],
    *,
    accepted_only_files: frozenset[str],
) -> dict[str, Any]:
    """Build the deterministic JSON structure written to the manifest."""
    return {
        "version": 1,
        "pending_suggestions_mode": {
            "docs": "apply",
            "accepted_only_files": sorted(accepted_only_files),
        },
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
    staged_files: list[tuple[str, str]] = []
    applied_by_file: dict[str, list[str]] = {}
    unlisted_by_doc: dict[str, list[str]] = {}
    for doc_id, repo_rel in sorted(config.doc_export_map.items(), key=lambda x: x[1]):
        if repo_rel in config.never_overwrite_files or repo_rel in config.accepted_only_files:
            continue
        res = runner(["export", doc_id, "--pending-suggestions", "apply"])
        mode = res.get("export_mode")
        if mode != "docs_suggestions_applied":
            raise DocsExportError(f"Expected export_mode='docs_suggestions_applied' for {repo_rel}, got {mode!r}.")
        markdown = res.get("markdown")
        if not isinstance(markdown, str):
            raise DocsExportError(f"Missing markdown string in nn-gdocs export response for {repo_rel}.")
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
        staged_files.append((repo_rel, rewritten))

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
    manifest_payload = build_manifest_payload(applied_by_file, accepted_only_files=config.accepted_only_files)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return {
        "exported_count": len(staged_files),
        "docs_with_applied_suggestions": sum(1 for v in applied_by_file.values() if v),
        "total_applied_suggestion_ids": sum(len(v) for v in applied_by_file.values()),
        "removed_retired_files": removed_retired,
        "manifest_path": str(MANIFEST_REL_PATH),
        "manifest_diff": manifest_diff,
        "unlisted_drive_only_links": {did: sorted(rels) for did, rels in sorted(unlisted_by_doc.items())},
    }


def _strip_inline_code(text: str) -> str:
    return INLINE_CODE_RE.sub("", text)


def _drive_url_errors(rel: str, text: str) -> list[str]:
    """Report the line of each Drive URL, never the URL: CI logs are public and it holds a Drive ID."""
    return [f"REAL DRIVE URL in {rel}:{text.count(chr(10), 0, m.start()) + 1}" for m in REAL_DRIVE_URL_RE.finditer(text)]


def _privacy_errors(rel: str, text: str, forbidden: tuple[str, ...]) -> list[str]:
    errors = []
    for number, line in enumerate(text.splitlines(), start=1):
        location = f"{rel}:{number}"
        if PRIVATE_PATH_RE.search(line) or PRIVATE_DASH_PATH_RE.search(line):
            errors.append(f"PRIVACY LEAK in {location} (local path)")
        if any(m.group().casefold() not in ALLOWED_EMAILS for m in EMAIL_RE.finditer(line)):
            errors.append(f"PRIVACY LEAK in {location} (email address)")
    if forbidden:
        folded = text.casefold()
        for needle in forbidden:
            offset = folded.find(needle)
            if offset >= 0:
                number = folded.count("\n", 0, offset) + 1
                errors.append(f"FORBIDDEN SUBSTRING in {rel}:{number}")
    return errors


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


def _find_visible_text(markdown: str) -> str:
    """The Markdown without its links' addresses or its escapes, to compare with a suggestion, which nn-gdocs gives as plain text.

    An address can hold the same text as a pending insertion: the path of the page that the insertion names.
    """
    return MARKDOWN_ESCAPE_RE.sub(r"\1", LINK_ADDRESS_RE.sub("]", markdown))


def verify_export_gate(
    *,
    repo_root: Path,
    config: ExportConfig | None = None,
    runner: GdocsRunner | None = None,
    check_drive_suggestions: bool = False,
) -> dict[str, Any]:
    """Verify exported Markdown files + manifest against privacy, link, formatting, and suggestion rules."""
    errors: list[str] = []
    manifest_path = repo_root / MANIFEST_REL_PATH
    manifest_files: set[str] | None = None
    if not manifest_path.exists():
        errors.append(f"MISSING MANIFEST: {MANIFEST_REL_PATH}")
    else:
        try:
            manifest_files = set(load_manifest(manifest_path))
        except DocsExportError as exc:
            errors.append(f"INVALID MANIFEST {MANIFEST_REL_PATH}: {exc}")

    # Check a file that is in the manifest or only looks like an export, so one missing from the manifest is still checked.
    on_disk = find_exports_on_disk(repo_root) | {rel for rel in manifest_files or () if (repo_root / rel).is_file()}
    files = [repo_root / rel for rel in sorted(on_disk)]
    agents_md = repo_root / "AGENTS.md"
    if agents_md.exists():
        files.insert(0, agents_md)
    link_count = 0
    forbidden = tuple(needle.casefold() for needle in config.forbidden_substrings) if config is not None else ()

    for path in files:
        rel = path.relative_to(repo_root).as_posix()
        text = _read_text(path)

        errors.extend(_drive_url_errors(rel, text))
        errors.extend(_privacy_errors(rel, text, forbidden))
        for m in SUG_MARKER_RE.finditer(text):
            errors.append(f"SUGGESTION MARKER in {rel}: {m.group(0)}")
        for m in BULLET_HEADING_RE.finditer(text):
            errors.append(f"BULLETED HEADING in {rel}: {m.group(0).strip()!r}")
        for m in PLACEHOLDER_LINK_RE.finditer(_strip_inline_code(text)):
            errors.append(f"UNBACKTICKED PLACEHOLDER LINK in {rel}: {m.group(0)!r}")

        targets: list[str] = []
        for m in LINK_MD_RE.finditer(text):
            t = m.group(1)
            if not t.startswith(("http://", "https://")):
                targets.append(t)
        for m in REF_LINK_MD_RE.finditer(text):
            t = m.group(2)
            if not t.startswith(("http://", "https://")):
                targets.append(t)
        for t in targets:
            link_count += 1
            resolved = (path.parent / t).resolve()
            if not resolved.exists():
                errors.append(f"BROKEN RELATIVE LINK in {rel}: {t}")

    # The manifest itself holds no Drive URLs or private text, and lists exactly the exports on disk.
    if manifest_path.exists():
        # One that can't be read, or isn't UTF-8, is already reported above as an invalid manifest, so check what can be read of it.
        try:
            manifest_text = manifest_path.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            manifest_text = ""
        errors.extend(_drive_url_errors(str(MANIFEST_REL_PATH), manifest_text))
        errors.extend(_privacy_errors(str(MANIFEST_REL_PATH), manifest_text, forbidden))
    if manifest_files is not None:
        errors.extend(f"MANIFEST ORPHAN ENTRY (file missing on disk): {rel}" for rel in sorted(manifest_files - on_disk))
        errors.extend(f"DOC MISSING FROM MANIFEST: {rel}" for rel in sorted(on_disk - manifest_files))

    checked_suggestions = 0
    if check_drive_suggestions:
        if config is None or runner is None:
            raise DocsExportError("--check-drive-suggestions requires both export config and nn-gdocs runner.")
        for doc_id, repo_rel in sorted(config.doc_export_map.items(), key=lambda x: x[1]):
            if repo_rel in config.never_overwrite_files:
                continue
            target_path = repo_root / repo_rel
            if not target_path.exists():
                errors.append(f"MISSING EXPORTED FILE: {repo_rel}")
                continue
            exported_text = _read_text(target_path)
            doc = runner(["read", doc_id])
            suggestions = doc.get("suggestions") or []
            if not suggestions:
                continue

            by_id: dict[str, dict[str, list[str]]] = {}
            for s in suggestions:
                for sid in s.get("ids") or []:
                    bucket = by_id.setdefault(str(sid), {"deletion": [], "insertion": []})
                    kind = s.get("type")
                    if kind in bucket:
                        bucket[kind].append(str(s.get("text") or ""))

            accepted_text = ""
            if repo_rel in config.accepted_only_files:
                acc_res = runner(["export", doc_id, "--pending-suggestions", "exclude"])
                accepted_text = _find_visible_text(str(acc_res.get("markdown") or ""))

            visible_text = _find_visible_text(exported_text)
            for sid, parts in by_id.items():
                checked_suggestions += 1
                del_str = "".join(parts["deletion"]).strip()
                ins_str = "".join(parts["insertion"]).strip()
                if del_str and ins_str:
                    for mashed in (f"{del_str}{ins_str}", f"{ins_str}{del_str}"):
                        if len(mashed) >= 8 and mashed in exported_text:
                            errors.append(f"MASHED SUGGESTION ({sid}) in {repo_rel}: {mashed[:80]!r}")
                            break
                if repo_rel in config.accepted_only_files and len(ins_str) >= 16 and ins_str not in accepted_text and ins_str in visible_text:
                    errors.append(f"LEAKED PENDING INSERTION ({sid}) in {repo_rel}: {ins_str[:80]!r}")

    return {
        "ok": len(errors) == 0,
        "files_checked": len(files),
        "relative_links_checked": link_count,
        "drive_suggestions_checked": checked_suggestions,
        "errors": errors,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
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
    parser.add_argument(
        "--check-drive-suggestions",
        action="store_true",
        help="Also query Drive via nn-gdocs to verify zero mashed suggestions and accepted-only AGENTS.md.",
    )
    return parser


def run_docs_export_cli(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.export and not args.verify_gate:
        msg = "Pass --export and/or --verify-gate."
        print(f"{_TOOL_NAME}: {msg}", file=sys.stderr)
        print(json.dumps({"output_state": "error", "reasons": [msg]}))
        return 2

    result: dict[str, Any] = {"output_state": "ok"}
    try:
        repo_root = args.repo_root.resolve()
        need_config = args.export or args.check_drive_suggestions or args.config.exists()
        config = load_export_config(args.config) if need_config else None
        runner: GdocsRunner | None = None
        if args.export or args.check_drive_suggestions:
            assert config is not None
            nn_gdocs_bin = resolve_nn_gdocs_bin(args.nn_gdocs_bin)
            runner = make_subprocess_runner(nn_gdocs_bin, config.account)

        if args.export:
            assert config is not None and runner is not None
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

        gate = verify_export_gate(
            repo_root=repo_root,
            config=config,
            runner=runner,
            check_drive_suggestions=bool(args.check_drive_suggestions or args.export),
        )
        result["gate"] = gate
        if not gate["ok"]:
            result["output_state"] = "gate_failed"
            result["reasons"] = gate["errors"][:50]
            print(f"{_TOOL_NAME}: export gate failed with {len(gate['errors'])} error(s).", file=sys.stderr)
            print(json.dumps(result, indent=2))
            return 1

        print(json.dumps(result, indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001 - required top-level CLI catch (JSON error + exit 2)
        msg = " ".join(str(exc).split()) or type(exc).__name__
        print(f"{_TOOL_NAME}: {msg}", file=sys.stderr)
        # If the export had already written its files, result still says what it changed.
        print(json.dumps({**result, "output_state": "error", "reasons": [msg]}))
        return 2
