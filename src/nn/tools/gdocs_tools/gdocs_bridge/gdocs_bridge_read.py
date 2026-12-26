"""Read side of the Google Docs Content Bridge (NN Google Docs Content Bridge HLD §2–§3).

Exports a Google Doc (from an `nn-gdocs read` JSON payload or via the `nn-gdocs` CLI)
into a git-ignored scratch directory as three files:
  - `<slug>.md`: clean base Markdown for the agent to read and edit with normal file tools
    (inline `[+SUGGESTED_INS:...]` markers are removed; `[-SUGGESTED_DEL:...]` markers are
    unwrapped to their base text so anchors remain valid).
  - `<slug>.base.md`: immutable copy of the exported base Markdown for diffing on Write.
  - `<slug>.meta.json`: compact JSON metadata containing `document_id`, `title`,
    `revision_id`, `tab_id`, `base_markdown_sha256`, `counts`, `open_comments`,
    `open_suggestion_threads`, and `protected_spans` (exact line/char ranges in base
    Markdown touched by active suggestions so Write can refuse overlapping edits).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MARKER_PREFIXES: tuple[tuple[str, str], ...] = (
    ("[+SUGGESTED_INS:", "insertion"),
    ("[-SUGGESTED_DEL:", "deletion"),
    ("[+SUGGESTED_LINK:", "style_add"),
    ("[-SUGGESTED_LINK:", "style_remove"),
)

# How a read without --link-addresses shows a link to an NN doc: [[TITLE]].
_SHORT_LINK_RE = re.compile(r"\[\[(?! )(?:NN |[^\[\]\n]*_)[^\[\]\n]*(?<! )\]\]")
_INLINE_LINK_RE = re.compile(r"^\[([^\]]+)\]\((https?://[^)\s]+)\)$")
_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_SUBPROCESS_TIMEOUT_S = 60.0


class GdocsBridgeError(ValueError):
    """Raised when a Google Docs read payload is malformed or target output dir is unsafe."""


@dataclass(frozen=True)
class ProtectedSpan:
    """Range in exported base Markdown touched by an active pending suggestion."""

    kind: str  # "insertion", "deletion", "style_add", "style_remove"
    text: str
    base_line: int  # 1-based line number in exported base Markdown
    base_char_start: int
    base_char_end: int


@dataclass(frozen=True)
class ExportedWorkingCopy:
    """Paths and summary metadata for one exported Google Doc working copy."""

    document_id: str
    title: str
    revision_id: str | None
    slug: str
    markdown_path: Path
    base_path: Path
    meta_path: Path
    base_markdown_sha256: str
    counts: dict[str, int]


def slugify_doc_title(title: str, fallback_id: str) -> str:
    """Convert a Google Doc title to a safe lowercase kebab-case filename stem."""
    cleaned = _SLUG_NON_ALNUM_RE.sub("-", title.strip().lower()).strip("-")
    if cleaned:
        return cleaned[:100].rstrip("-")
    fb = _SLUG_NON_ALNUM_RE.sub("-", fallback_id.strip().lower()).strip("-")
    return fb or "gdoc"


def _find_balanced_close(text: str, open_bracket_idx: int) -> int | None:
    """Return index of matching `]` for `[` at `open_bracket_idx`, respecting nested `[...]`."""
    depth = 0
    for idx in range(open_bracket_idx, len(text)):
        ch = text[idx]
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return idx
    return None


def _line_number_at(chunks: list[str], char_offset: int) -> int:
    # Count newlines emitted so far to get 1-based line number cleanly.
    return sum(chunk.count("\n") for chunk in chunks) + 1


def strip_inline_suggestions_to_base(text: str) -> tuple[str, list[ProtectedSpan]]:
    """Convert `nn-gdocs` inline-suggestion text into clean base Markdown + protected spans.

    - `[+SUGGESTED_INS:foo]` is omitted from base text (zero-width protected span at insertion point).
    - `[-SUGGESTED_DEL:foo]` is unwrapped to `foo` in base text (protected span covers `foo`).
    - `[+SUGGESTED_LINK:[Label](url)]` is unwrapped to `Label` (base text before link addition).
    - `[-SUGGESTED_LINK:Label]` is unwrapped to `Label` (base text before link removal).
    """
    out: list[str] = []
    spans: list[ProtectedSpan] = []
    pos = 0
    out_len = 0
    n = len(text)

    while pos < n:
        matched_prefix: str | None = None
        matched_kind: str | None = None
        if text[pos] == "[":
            for prefix, kind in MARKER_PREFIXES:
                if text.startswith(prefix, pos):
                    matched_prefix = prefix
                    matched_kind = kind
                    break

        if matched_prefix is not None and matched_kind is not None:
            close_idx = _find_balanced_close(text, pos)
            if close_idx is not None:
                inner = text[pos + len(matched_prefix) : close_idx]
                base_line = _line_number_at(out, out_len)
                start_offset = out_len
                if matched_kind == "insertion":
                    replacement = ""
                elif matched_kind == "style_add":
                    link_match = _INLINE_LINK_RE.match(inner)
                    replacement = link_match.group(1) if link_match else inner
                else:
                    # deletion or style_remove: keep base text
                    replacement = inner
                if replacement:
                    out.append(replacement)
                    out_len += len(replacement)
                spans.append(
                    ProtectedSpan(
                        kind=matched_kind,
                        text=inner,
                        base_line=base_line,
                        base_char_start=start_offset,
                        base_char_end=out_len,
                    )
                )
                pos = close_idx + 1
                continue

        # Advance to the next '[' or end of string in one slice for speed.
        next_bracket = text.find("[", pos + 1)
        end = next_bracket if next_bracket != -1 else n
        chunk = text[pos:end]
        out.append(chunk)
        out_len += len(chunk)
        pos = end

    base_text = "".join(out)
    if base_text and not base_text.endswith("\n"):
        base_text += "\n"
    return base_text, spans


def _is_open(thread: dict[str, Any]) -> bool:
    return thread.get("status", "OPEN") == "OPEN"


def _author_name(post: dict[str, Any] | None) -> str:
    if not isinstance(post, dict):
        return ""
    author = post.get("author")
    if isinstance(author, dict):
        return str(author.get("displayName") or author.get("name") or author.get("emailAddress") or "")
    return ""


def _extract_replies(thread: dict[str, Any]) -> list[dict[str, str]]:
    replies: list[dict[str, str]] = []
    for rep in thread.get("replies") or []:
        if not isinstance(rep, dict):
            continue
        replies.append(
            {
                "author": _author_name(rep),
                "text": str(rep.get("content") or ""),
            }
        )
    return replies


def build_bridge_artifacts(
    read_doc_payload: dict[str, Any],
    *,
    exported_at: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Build `(base_markdown, metadata_dict)` from a full `nn-gdocs read` result dict."""
    if not isinstance(read_doc_payload, dict):
        raise GdocsBridgeError(f"read_doc payload must be a JSON object, got {type(read_doc_payload).__name__}")
    doc_id = read_doc_payload.get("document_id")
    if not isinstance(doc_id, str) or not doc_id.strip():
        raise GdocsBridgeError("read_doc payload missing non-empty 'document_id'")
    raw_text = read_doc_payload.get("text")
    if not isinstance(raw_text, str):
        raise GdocsBridgeError("read_doc payload missing string 'text'")

    title = str(read_doc_payload.get("title") or "")
    base_md, protected_spans = strip_inline_suggestions_to_base(raw_text)
    base_sha = hashlib.sha256(base_md.encode("utf-8")).hexdigest()

    open_comments: list[dict[str, Any]] = []
    for c in read_doc_payload.get("comments") or []:
        if not isinstance(c, dict) or not _is_open(c):
            continue
        head = c.get("headPost") if isinstance(c.get("headPost"), dict) else {}
        open_comments.append(
            {
                "comment_id": str(c.get("commentId") or ""),
                "author": _author_name(head),
                "quoted_text": str(c.get("plainTextQuote") or ""),
                "text": str(head.get("content") or ""),
                "replies": _extract_replies(c),
            }
        )

    open_suggestion_threads: list[dict[str, Any]] = []
    for st in read_doc_payload.get("suggestion_threads") or []:
        if not isinstance(st, dict) or not _is_open(st):
            continue
        head = st.get("headPost") if isinstance(st.get("headPost"), dict) else {}
        open_suggestion_threads.append(
            {
                "suggestion_id": str(st.get("suggestionId") or ""),
                "author": _author_name(head),
                "summary": str(st.get("summaryText") or ""),
                "text": str(head.get("content") or ""),
                "replies": _extract_replies(st),
            }
        )

    ts = exported_at or datetime.now(UTC).isoformat().replace("+00:00", "Z")
    raw_header_prefix = read_doc_payload.get("header_before_first_hr")
    header_before_first_hr = raw_header_prefix if isinstance(raw_header_prefix, str) else None
    meta: dict[str, Any] = {
        "schema_version": 1,
        "document_id": doc_id,
        "title": title,
        "revision_id": read_doc_payload.get("revision_id"),
        "tab_id": read_doc_payload.get("tab_id"),
        "exported_at": ts,
        "base_markdown_sha256": base_sha,
        "header_before_first_hr": header_before_first_hr,
        "counts": {
            "open_comments": len(open_comments),
            "open_suggestion_threads": len(open_suggestion_threads),
            "protected_spans": len(protected_spans),
        },
        "open_comments": open_comments,
        "open_suggestion_threads": open_suggestion_threads,
        "protected_spans": [asdict(span) for span in protected_spans],
    }
    return base_md, meta


def _assert_safe_output_dir(out_dir: Path) -> None:
    """Refuse to write Drive-ID working copies inside a tracked Git working tree unless git-ignored."""
    resolved = out_dir.resolve()
    probe = resolved
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        inside = subprocess.run(
            ["git", "-C", str(probe), "rev-parse", "--is-inside-work-tree"],
            check=False,
            capture_output=True,
            text=True,
            timeout=_SUBPROCESS_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as exc:
        raise GdocsBridgeError(f"git rev-parse timed out after {_SUBPROCESS_TIMEOUT_S}s") from exc
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        return
    # Inside a git repo: check a synthetic child file path so directory patterns like
    # `.bridge-scratch/` match cleanly even before `resolved` exists on disk.
    try:
        ignored = subprocess.run(
            ["git", "-C", str(probe), "check-ignore", "-q", str(resolved / "probe.md")],
            check=False,
            capture_output=True,
            text=True,
            timeout=_SUBPROCESS_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as exc:
        raise GdocsBridgeError(f"git check-ignore timed out after {_SUBPROCESS_TIMEOUT_S}s") from exc
    if ignored.returncode != 0:
        raise GdocsBridgeError(
            f"Refusing to export Google Doc working copy into non-ignored Git directory {resolved}. "
            "Use a scratch directory outside the repo or a git-ignored path."
        )


def export_gdoc_working_copy(
    read_doc_payload: dict[str, Any],
    *,
    output_dir: Path,
    slug: str | None = None,
    exported_at: str | None = None,
    allow_tracked_git_dir: bool = False,
) -> ExportedWorkingCopy:
    """Write `<slug>.md`, `<slug>.base.md`, and `<slug>.meta.json` into `output_dir`."""
    if not allow_tracked_git_dir:
        _assert_safe_output_dir(output_dir)

    base_md, meta = build_bridge_artifacts(read_doc_payload, exported_at=exported_at)
    doc_slug = slug or slugify_doc_title(meta["title"], meta["document_id"])
    output_dir.mkdir(parents=True, exist_ok=True)

    md_path = output_dir / f"{doc_slug}.md"
    base_path = output_dir / f"{doc_slug}.base.md"
    meta_path = output_dir / f"{doc_slug}.meta.json"

    meta["markdown_file"] = md_path.name
    meta["base_file"] = base_path.name

    md_path.write_text(base_md, encoding="utf-8")
    base_path.write_text(base_md, encoding="utf-8")
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    return ExportedWorkingCopy(
        document_id=meta["document_id"],
        title=meta["title"],
        revision_id=meta["revision_id"],
        slug=doc_slug,
        markdown_path=md_path,
        base_path=base_path,
        meta_path=meta_path,
        base_markdown_sha256=meta["base_markdown_sha256"],
        counts=meta["counts"],
    )


def fetch_doc_via_nn_gdocs_cli(
    doc_id_or_url: str,
    *,
    account: str | None = None,
    tab_id: str | None = None,
    nn_gdocs_bin: str | None = None,
) -> dict[str, Any]:
    """Fetch a full `read_doc` JSON dict by invoking the `nn-gdocs` CLI."""
    default_venv_bin = Path.home() / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"
    exe = nn_gdocs_bin or os.environ.get("NN_GDOCS_BIN") or (str(default_venv_bin) if default_venv_bin.exists() else None) or shutil.which("nn-gdocs")
    if not exe:
        raise GdocsBridgeError("Could not find nn-gdocs executable; pass --nn-gdocs-bin or set NN_GDOCS_BIN.")

    cmd = [exe]
    if account:
        cmd.extend(["--account", account])
    cmd.extend(["read", doc_id_or_url, "--link-addresses"])
    if tab_id:
        cmd.extend(["--tab", tab_id])

    try:
        proc = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=_SUBPROCESS_TIMEOUT_S)
    except subprocess.TimeoutExpired as exc:
        raise GdocsBridgeError(f"nn-gdocs read timed out after {_SUBPROCESS_TIMEOUT_S}s") from exc
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:400]
        raise GdocsBridgeError(f"nn-gdocs read failed: {err}")
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise GdocsBridgeError(f"nn-gdocs read returned invalid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise GdocsBridgeError(f"nn-gdocs read returned {type(payload).__name__}, expected JSON object")
    return payload


def run_gdocs_bridge_read_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m nn.tools.gdocs_tools.gdocs_bridge.gdocs_bridge_read",
        description="Export a Google Doc into clean base Markdown + JSON metadata in a git-ignored directory.",
    )
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--doc", help="Google Doc ID or URL to fetch via nn-gdocs CLI.")
    src.add_argument("--input-json", type=Path, help="Path to a saved `nn-gdocs read --link-addresses` JSON file.")
    parser.add_argument("--output-dir", type=Path, required=True, help="Git-ignored/scratch directory for working files.")
    parser.add_argument("--slug", help="Optional filename stem override (default: slugified doc title).")
    parser.add_argument("--account", help="Agent account name for nn-gdocs CLI (e.g. agy, claude, codex).")
    parser.add_argument("--tab", help="Optional tab ID or title.")
    parser.add_argument("--nn-gdocs-bin", help="Explicit path to nn-gdocs binary.")
    args = parser.parse_args(argv)

    try:
        if args.input_json is not None:
            payload = json.loads(args.input_json.read_text(encoding="utf-8"))
            short_link = _SHORT_LINK_RE.search(str(payload.get("text") or "")) if isinstance(payload, dict) else None
            if short_link:  # its brackets aren't in the doc, so an edit could land on the wrong words
                raise GdocsBridgeError(
                    f"{args.input_json} shows links without their addresses, such as {short_link[0]}. Save it again with nn-gdocs read DOC --link-addresses, "
                    "or, if the doc's own text has those brackets, pass --doc DOC instead of --input-json."
                )
        else:
            payload = fetch_doc_via_nn_gdocs_cli(
                args.doc,
                account=args.account,
                tab_id=args.tab,
                nn_gdocs_bin=args.nn_gdocs_bin,
            )
        exported = export_gdoc_working_copy(payload, output_dir=args.output_dir, slug=args.slug)
    except (OSError, json.JSONDecodeError, GdocsBridgeError) as exc:
        print(f"gdocs_bridge_read: {exc}", file=sys.stderr)
        return 2

    summary = {
        "document_id": exported.document_id,
        "title": exported.title,
        "revision_id": exported.revision_id,
        "markdown_path": str(exported.markdown_path),
        "base_path": str(exported.base_path),
        "meta_path": str(exported.meta_path),
        "base_markdown_sha256": exported.base_markdown_sha256,
        "counts": exported.counts,
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(run_gdocs_bridge_read_cli())
