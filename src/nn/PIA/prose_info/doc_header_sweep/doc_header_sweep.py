"""Compare the header of every Google Doc in the NN Drive folder with what its place in the tree says it should be.

Plain code, no model. Read-only: it changes no doc. For each doc it lists each header field that differs from
the value below, and whether a pending suggestion already corrects it (suggestion_pending). It leaves out archived/,
"NN Test —" docs, the scratchpad (many agents write to it at once), and docs whose export docs_export never overwrites (the manifesto).
  - Parent: the __AA page of the nearest system folder (for that page itself, the one above it). A named agent's handoff
    and instructions belong to the roster, which they may name without a link. A parent below that __AA page's folder that isn't an __AA page is
    deliberate, and is kept, as is a second __AA page in the doc's own system folder.
  - Owner: the live named agent of the nearest system folder, SYSTEM_manager; SYSTEM_tester, if live, for a __test_plan.
    A handoff belongs to its agent, and an agent's instructions to nn-leader, as does shared/. In a folder of no system, any live agent.
    A doc named in doc_header_sweep__settled_owners.json has the owner given there, whatever its folder says.
  - Exports To: the doc's path in docs_export's doc_export_map.
  - tag spelling: snake_case (#last_full_review, not #last-full-review), for the #last tags, except those
    nn-gdocs reads only with hyphens.
  - Status, #edit or #suggest, and the approval date a #live or #aspirational doc needs: only reported when missing.

Each difference has a kind:
  - "fix": the right value is certain.
  - "decide": a person or the doc's owner must choose; best_guess is the tool's suggestion.
  - "missing": a value only a person sets.

Run via:
    uv run python -m nn.PIA.prose_info.doc_header_sweep [--field FIELD ...]

IDs come from ~/.config/nn-agents/nn-agents.json (folder_id, agents_roster_id, scratchpad_id) and ~/.config/nedsnodes/docs-export.json.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nn.PIA.prose_info.docs_export.docs_export import (
    DEFAULT_CONFIG_PATH as DEFAULT_EXPORT_CONFIG_PATH,
)
from nn.PIA.prose_info.docs_export.docs_export import (
    DOC_URL_RE,
    DocsExportError,
    ExportConfig,
    load_export_config,
    make_subprocess_runner,
    resolve_nn_gdocs_bin,
)

GdocsRunner = Callable[[list[str]], dict[str, Any]]

_TOOL_NAME = "doc_header_sweep"
DEFAULT_AGENTS_CONFIG_PATH = Path.home() / ".config" / "nn-agents" / "nn-agents.json"
SETTLED_OWNERS_PATH = Path(__file__).with_name("doc_header_sweep__settled_owners.json")
GOOGLE_DOC_MIME_TYPE = "application/vnd.google-apps.document"
# Every agent on the account shares Google Docs' per-minute read quota, so go slowly and wait when it runs out.
PARALLEL_READS = 2
QUOTA_WAITS_S = (20, 40)
HEADER_FIELDS = ("parent", "owner", "exports_to", "tag_spelling", "status", "edit_mode", "last_user_approval")
LEADER = "nn-leader"
# nn-gdocs finds this tag only with its hyphen, so respelling it would stop the date being updated. Empty this once it reads both.
TAGS_READ_WITH_HYPHENS = ("last-edit",)
TEST_DOC_PREFIX = "NN Test —"
SHARED_FOLDER = "shared"  # nn-leader owns it (directory_structure__AA)
FOLDERS_OF_NO_SYSTEM = ("", "agents")  # a doc in or below one may belong to any system
SPECIAL_SUBTYPES = ("handoff", "instructions", "prompt")

_HEADER_LINE_RE = re.compile(r"^\W*(?:Parent|Index|Owner|Exports To|Status|Related):", re.IGNORECASE)
_MAX_LINES_BEFORE_RULE = 8
HEADER_SEARCH_CHARS = 1500  # a pending suggestion this near the top may add or change a header line
_MARKDOWN_ESCAPE_RE = re.compile(r"\\([^\w\s])|\\(_)")
_PARENT_PATTERN = r"{label}:[ \t]*(?:\[(?P<title>[^\]]*)\]\((?P<url>[^)]*)\)|(?P<plain>[^·\n(#]+))"
_PARENT_RE, _INDEX_RE = (re.compile(_PARENT_PATTERN.replace("{label}", label)) for label in ("Parent", "Index"))
_INDEX_LINE_RE = re.compile(r"Index:[^·\n]*")
_INDEX_LINK_RE = re.compile(r"\[(?P<title>[^\]]*)\]\((?P<url>[^)]*)\)(?P<plain>)")
_OWNER_RE = re.compile(r"Owner:[ \t]*([\w-]+)")
_EXPORTS_RE = re.compile(r"(?:this doc )?exports to:?[ \t\[]*([\w./-]*\w)", re.IGNORECASE)
_STATUS_RE = re.compile(r"Status:[ \t]*#?([a-z]+)")
_EDIT_MODE_RE = re.compile(r"(?<![\w-])#(edit|suggest)(?![\w-])")
_HYPHEN_TAG_RE = re.compile(r"(?<![\w-])#(last(?:-[a-z]+)+)")
_APPROVAL_RE = re.compile(r"#last[_-]user[_-]approval:\s*\d{4}-\d{2}-\d{2}")
_ROSTER_ROW_RE = re.compile(r"^\|\s*([\w-]+)\s*\|.*\|\s*yes\s*\|\s*$", re.MULTILINE)


class DocHeaderSweepError(Exception):
    pass


@dataclass(frozen=True)
class Doc:
    doc_id: str
    name: str
    folder: str  # path below the NN Drive folder; "" for the top

    @property
    def subtype(self) -> str:
        return self.name.rpartition("__")[2] if "__" in self.name else ""

    @property
    def system_folder(self) -> str:
        """The folder of the system the doc belongs to: docs/ and tests/ belong to the folder above them."""
        parts = self.folder.split("/")
        return "/".join(parts[:-1] if parts[-1] in ("docs", "tests") else parts)


@dataclass(frozen=True)
class DocHeader:
    parent_id: str = ""
    parent_title: str = ""
    owner: str = ""
    exports_to: str = ""
    status: str = ""
    edit_mode: str = ""
    has_user_approval: bool = False
    hyphen_tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class DocHeaderSweepConfig:
    folder_id: str
    roster_id: str
    scratchpad_id: str
    export: ExportConfig
    settled_owners: dict[str, str]  # doc name -> owner


@dataclass
class DocTree:
    """What the Drive folder, the roster and the export map say, against which each header is compared."""

    docs: dict[str, Doc]
    live_agents: frozenset[str]
    roster_id: str
    export_paths: dict[str, str]
    settled_owners: dict[str, str]
    main_pages: dict[str, Doc] = field(init=False)  # folder -> its __AA page
    unclear_folders: dict[str, list[str]] = field(init=False)  # folder -> its __AA pages, when none is the main one

    def __post_init__(self) -> None:
        pages: dict[str, list[Doc]] = {}
        for doc in self.docs.values():
            if doc.subtype == "AA":
                pages.setdefault(doc.system_folder, []).append(doc)
        self.main_pages, self.unclear_folders = {}, {}
        for folder, found in pages.items():
            system = folder.rpartition("/")[2] or "NN"
            named_after_folder = [doc for doc in found if doc.name == f"{system}__AA"]
            choice = found if len(found) == 1 else named_after_folder
            if len(choice) == 1:
                self.main_pages[folder] = choice[0]
            else:
                self.unclear_folders[folder] = sorted(doc.name for doc in found)

    def agent_of_doc(self, doc: Doc) -> str:
        """The named agent whose handoff or instructions this doc is, or "". Old names use hyphens."""
        if doc.subtype not in ("handoff", "instructions"):
            return ""
        name = doc.name.rpartition("__")[0].removeprefix("NN ")
        agent = normalize_agent_name(name)
        return agent if agent in self.live_agents or doc.subtype == "handoff" else ""

    def find_expected_parent(self, doc: Doc) -> Doc | None:
        """None when the tree gives no clear parent, as for the top page."""
        if self.agent_of_doc(doc):
            return self.docs.get(self.roster_id)
        folder = doc.system_folder
        if self.main_pages.get(folder) == doc:
            if not folder:
                return None
            folder = folder.rpartition("/")[0]
        while folder not in self.main_pages:
            if not folder or folder in self.unclear_folders:
                return None
            folder = folder.rpartition("/")[0]
        return self.main_pages[folder]

    def find_expected_owner(self, doc: Doc) -> str:
        """ "" when no live agent is named after a folder the doc is in."""
        if doc.name in self.settled_owners:
            return self.settled_owners[doc.name]
        agent = self.agent_of_doc(doc)
        if agent:
            return agent if doc.subtype == "handoff" else LEADER
        parts = [part for part in doc.system_folder.lower().split("/") if part]
        while parts:
            system = parts.pop()
            if doc.subtype == "test_plan" and f"{system}_tester" in self.live_agents:
                return f"{system}_tester"
            if f"{system}_manager" in self.live_agents:
                return f"{system}_manager"
        return LEADER if doc.folder.split("/")[0] == SHARED_FOLDER else ""


def normalize_agent_name(name: str) -> str:
    """Agent names are snake_case, except nn-leader."""
    return LEADER if name.replace("_", "-").lower() == LEADER else name.replace("-", "_").lower()


def extract_header_text(markdown: str) -> str:
    """The lines above the first horizontal line when it comes early, else the first run of lines that start with a header field.

    Without backslash escapes, bold, italics or code marks, which may surround any label or value.
    """
    plain = re.sub(r"[*`]|</?(?:strong|em)>", "", _MARKDOWN_ESCAPE_RE.sub(lambda m: m[1] or m[2], markdown))
    lines = [line for line in plain.splitlines() if line.strip()]
    for index, line in enumerate(lines[: _MAX_LINES_BEFORE_RULE + 1]):
        if line.strip() == "---":
            return "\n".join(lines[:index])
    header: list[str] = []
    for index, line in enumerate(lines):
        if _HEADER_LINE_RE.match(line):
            header.append(line)
        elif header or index >= _MAX_LINES_BEFORE_RULE:
            break
    return "\n".join(header)


def parse_doc_header(markdown: str) -> DocHeader:
    text = extract_header_text(markdown)
    parent = _PARENT_RE.search(text)
    if not parent:  # an older header has Index, which may be a path of links (NN Home › its parent) or stand beside a Parent
        index = _INDEX_LINE_RE.search(text)
        links = list(_INDEX_LINK_RE.finditer(index[0])) if index else []
        parent = links[-1] if links else _INDEX_RE.search(text)
    owner, exports, status, mode = (pattern.search(text) for pattern in (_OWNER_RE, _EXPORTS_RE, _STATUS_RE, _EDIT_MODE_RE))
    parent_id = DOC_URL_RE.search(parent["url"] or "") if parent else None
    return DocHeader(
        parent_id=parent_id[1] if parent_id else "",
        parent_title=(parent["title"] or parent["plain"] or "").strip() if parent else "",
        owner=owner[1] if owner else "",
        exports_to=exports[1] if exports else "",
        status=status[1] if status else "",
        edit_mode=mode[1] if mode else "",
        has_user_approval=bool(_APPROVAL_RE.search(text)),
        hyphen_tags=tuple(dict.fromkeys(_HYPHEN_TAG_RE.findall(text))),
    )


def compare_parent(doc: Doc, header: DocHeader, tree: DocTree) -> dict[str, str] | None:
    if tree.main_pages.get("") == doc:
        return None
    expected = tree.find_expected_parent(doc)
    now = header.parent_title
    if expected is None:
        return {"kind": "decide", "now": now, "best_guess": "", "why": "its folder has several __AA pages, none named after it, or no __AA page above it"}
    if header.parent_id == expected.doc_id:
        return None
    fix = {"kind": "fix", "now": now, "should_be": expected.name, "should_be_id": expected.doc_id}
    if tree.agent_of_doc(doc):
        return None if not header.parent_id and now == expected.name else fix
    current = tree.docs.get(header.parent_id) if header.parent_id != doc.doc_id else None
    below_expected = current is not None and expected.system_folder != "" and f"{current.system_folder}/".startswith(f"{expected.system_folder}/")
    if tree.main_pages.get(doc.system_folder) == doc and current and f"{current.system_folder}/".startswith(f"{doc.system_folder}/"):
        return fix  # a system's own page can't have a parent inside the system
    if current and current.subtype != "AA" and (below_expected or current.system_folder == doc.system_folder != ""):
        return None
    if current and current.subtype == "AA" and current.system_folder == doc.system_folder != "":
        return None
    if doc.system_folder.split("/")[0] in FOLDERS_OF_NO_SYSTEM:
        return None if current else {"kind": "decide", "now": now, "best_guess": expected.name, "why": "its folder belongs to no system"}
    if doc.subtype in SPECIAL_SUBTYPES and current:
        return {"kind": "decide", "now": now, "best_guess": now, "why": f"a prompt or instructions doc; its folder's page is {expected.name}"}
    return fix


def compare_owner(doc: Doc, header: DocHeader, tree: DocTree) -> dict[str, str] | None:
    expected, now = tree.find_expected_owner(doc), header.owner
    if now and now == expected:
        return None
    if doc.name in tree.settled_owners:
        return {"kind": "fix", "now": now, "should_be": expected}
    respelled = normalize_agent_name(now)
    if not expected and respelled in tree.live_agents:  # its folder says nothing, so any live agent may own it
        return {"kind": "fix", "now": now, "should_be": respelled} if now != respelled else None
    if respelled == expected and now:
        return {"kind": "fix", "now": now, "should_be": expected}
    if not now:
        return {"kind": "decide", "now": now, "best_guess": expected, "why": "it has no Owner"}
    if tree.agent_of_doc(doc):
        why = "a handoff belongs to its agent" if doc.subtype == "handoff" else f"an agent's instructions belong to {LEADER}"
        return {"kind": "decide", "now": now, "best_guess": expected, "why": why}
    if respelled not in tree.live_agents:
        return {"kind": "decide", "now": now, "best_guess": expected, "why": f"{now} is not a live agent on the roster"}
    if doc.subtype == "AA":
        return {"kind": "decide", "now": now, "best_guess": expected, "why": f"a system's own page, and its folder says {expected}"}
    if respelled == LEADER:
        return {"kind": "decide", "now": now, "best_guess": expected, "why": "the system has its own manager now"}
    return {"kind": "decide", "now": now, "best_guess": respelled, "why": f"its folder says {expected}"}


def compare_doc_header(doc: Doc, header: DocHeader, tree: DocTree) -> dict[str, dict[str, str]]:
    """Every field that differs, by field name."""
    differences = {"parent": compare_parent(doc, header, tree), "owner": compare_owner(doc, header, tree)}

    export_path = tree.export_paths.get(doc.doc_id, "")
    if export_path and header.exports_to != export_path:
        differences["exports_to"] = {"kind": "fix", "now": header.exports_to, "should_be": export_path}
    elif header.exports_to.endswith(".md") and not export_path:
        differences["exports_to"] = {
            "kind": "decide",
            "now": header.exports_to,
            "best_guess": "",
            "why": "docs_export doesn't export it: remove the path, or add the doc to doc_export_map. Never add a prompt, skill or instructions master, which plain_text_masters_export exports",
        }
    respellable = [f"#{tag}" for tag in header.hyphen_tags if tag not in TAGS_READ_WITH_HYPHENS]
    if respellable:
        now = " ".join(respellable)
        differences["tag_spelling"] = {"kind": "fix", "now": now, "should_be": now.replace("-", "_")}
    if not header.status and doc.subtype != "handoff":  # a handoff's Status is the agent's, on its own line
        differences["status"] = {"kind": "missing", "now": ""}
    if not header.edit_mode:
        differences["edit_mode"] = {"kind": "missing", "now": ""}
    if header.status in ("live", "aspirational") and not header.has_user_approval:
        differences["last_user_approval"] = {"kind": "missing", "now": "", "why": f"only the user's approval makes a doc #{header.status}"}
    return {name: found for name, found in differences.items() if found}


def load_doc_header_sweep_config(agents_path: Path, export_path: Path, settled_owners_path: Path) -> DocHeaderSweepConfig:
    configs = []
    for path in (agents_path, settled_owners_path):
        try:
            configs.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise DocHeaderSweepError(f"can't read {path}: {error}") from error
    agents, settled = configs
    ids = [agents.get(key) if isinstance(agents, dict) else None for key in ("folder_id", "agents_roster_id", "scratchpad_id")]
    if not all(isinstance(value, str) and value for value in ids):
        raise DocHeaderSweepError(f"{agents_path} must hold folder_id, agents_roster_id and scratchpad_id, each a non-empty string")
    return DocHeaderSweepConfig(*ids, export=load_export_config(export_path), settled_owners={name: entry["owner"] for name, entry in settled.items()})


def read_doc_header(run: GdocsRunner, doc_id: str) -> tuple[DocHeader, DocHeader]:
    """The header as it is, and with the pending suggestions accepted.

    One Google Docs read for most docs. Only a header with suggestions in it needs the two exports, which take three more.
    """
    doc = run(["read", doc_id])
    block = doc["header_before_first_hr"]
    text = f"{block}\n---\n" if block.strip() else doc["text"]
    if "SUGGESTED_" not in extract_header_text(text) and "SUGGESTED_" not in text[:HEADER_SEARCH_CHARS]:
        header = parse_doc_header(text)
        return header, header
    now, accepted = (parse_doc_header(run(["export", doc_id, "--pending-suggestions", mode])["markdown"]) for mode in ("exclude", "apply"))
    return now, accepted


def wait_out_quota(run: GdocsRunner, sleep: Callable[[float], None]) -> GdocsRunner:
    """The same runner, trying again after a wait when Google answers HTTP 429."""

    def run_patiently(arguments: list[str]) -> dict[str, Any]:
        for wait_s in QUOTA_WAITS_S:
            try:
                return run(arguments)
            except DocsExportError as error:
                if "HTTP 429" not in str(error):
                    raise
                sleep(wait_s)
        return run(arguments)

    return run_patiently


def read_doc_tree(run: GdocsRunner, config: DocHeaderSweepConfig) -> DocTree:
    export_paths, roster_id = config.export.doc_export_map, config.roster_id
    docs = {
        file["id"]: Doc(file["id"], file["name"], file.get("folder") or "")
        for file in run(["list-folder", config.folder_id]).get("files", [])
        if file.get("mimeType") == GOOGLE_DOC_MIME_TYPE
        and (file.get("folder") or "").split("/")[0] != "archived"
        and not file["name"].startswith(TEST_DOC_PREFIX)
        and file["id"] != config.scratchpad_id
        and export_paths.get(file["id"]) not in config.export.never_overwrite_files
    }
    if roster_id not in docs:
        raise DocHeaderSweepError(f"the roster, doc {roster_id}, isn't in the Drive folder's list: check agents_roster_id in the config")
    # An agent runs before the user accepts its suggested roster row, so read the roster with its suggestions accepted.
    roster = run(["export", roster_id, "--pending-suggestions", "apply"])["markdown"]
    roster = re.sub(r"[\\*`]", "", roster)
    live_agents = frozenset(map(normalize_agent_name, _ROSTER_ROW_RE.findall(roster)))
    if LEADER not in live_agents:
        raise DocHeaderSweepError(f"found no live {LEADER} row in the roster, so its table can't be trusted: its columns must be name, area, Live?")
    return DocTree(docs, live_agents, roster_id, export_paths, config.settled_owners)


def sweep_doc_headers(run: GdocsRunner, config: DocHeaderSweepConfig, fields: tuple[str, ...] = HEADER_FIELDS) -> dict[str, Any]:
    tree = read_doc_tree(run, config)

    def compare(doc: Doc) -> list[dict[str, Any]]:
        now, accepted = (compare_doc_header(doc, header, tree) for header in read_doc_header(run, doc.doc_id))
        place = {"doc": doc.name, "folder": doc.folder, "doc_id": doc.doc_id}
        return [{"field": name, **place, **found, "suggestion_pending": name not in accepted} for name, found in now.items() if name in fields]

    def try_compare(doc: Doc) -> list[dict[str, Any]] | str:
        try:
            return compare(doc)
        except Exception as error:  # noqa: BLE001 - one unreadable doc must not lose the report on the others; it is listed and the run exits 2
            return f"{doc.name} ({doc.doc_id}): {' '.join(str(error).split())}"

    ordered = sorted(tree.docs.values(), key=lambda doc: (doc.folder, doc.name))
    with ThreadPoolExecutor(PARALLEL_READS) as pool:
        results = list(pool.map(try_compare, ordered))
    unread = [result for result in results if isinstance(result, str)]
    differences = [found for result in results if not isinstance(result, str) for found in result]
    differences.sort(key=lambda found: fields.index(found["field"]))
    counts = Counter(f"{found['field']}: {found['kind']}" for found in differences)
    return {
        "output_state": "error" if unread else "differences_found" if differences else "clean",
        "changed": False,
        "docs_read": len(ordered) - len(unread),
        "counts": dict(counts),
        "suggestions_pending": sum(found["suggestion_pending"] for found in differences),
        "folders_with_no_main_page": tree.unclear_folders,
        "differences": differences,
        "reasons": [f"Not read, so not compared: {line}. Run the tool again once; if it fails the same way, tell prose_info_manager." for line in unread],
    }


def build_doc_header_sweep_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=_TOOL_NAME,
        description="List every NN Google Doc header field that differs from what the doc's place in the tree says. Changes nothing. "
        "Exit 0 if no header differs, 1 if some do, 2 if it could not tell.",
    )
    parser.add_argument("--field", action="append", choices=HEADER_FIELDS, help="Report only this field (repeatable; default: all).")
    parser.add_argument("--agents_config", type=Path, default=DEFAULT_AGENTS_CONFIG_PATH, help="JSON with folder_id, agents_roster_id and scratchpad_id.")
    parser.add_argument("--export_config", type=Path, default=DEFAULT_EXPORT_CONFIG_PATH, help="docs_export's config, with doc_export_map.")
    parser.add_argument("--settled_owners", type=Path, default=SETTLED_OWNERS_PATH, help="JSON of docs whose owner differs from their folder's on purpose.")
    parser.add_argument("--nn-gdocs-bin", help="Path to nn-gdocs (default: NN_GDOCS_BIN or the local venv).")
    return parser


def run_doc_header_sweep_cli(argv: list[str] | None = None, runner: GdocsRunner | None = None, sleep: Callable[[float], None] = time.sleep) -> int:
    args = build_doc_header_sweep_parser().parse_args(argv)
    try:
        config = load_doc_header_sweep_config(args.agents_config, args.export_config, args.settled_owners)
        run = runner or make_subprocess_runner(resolve_nn_gdocs_bin(args.nn_gdocs_bin), config.export.account)
        fields = tuple(name for name in HEADER_FIELDS if not args.field or name in args.field)
        output = sweep_doc_headers(wait_out_quota(run, sleep), config, fields)
    except Exception as error:  # noqa: BLE001 - required top-level CLI catch (JSON error + exit 2)
        output = {"output_state": "error", "changed": False, "reasons": [" ".join(str(error).split()) or type(error).__name__]}
    for reason in output["reasons"]:
        print(f"{_TOOL_NAME}: {reason}", file=sys.stderr)
    print(json.dumps(output, indent=1, ensure_ascii=False))
    return {"clean": 0, "differences_found": 1, "error": 2}[output["output_state"]]


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.PIA.prose_info.doc_header_sweep\n")
    sys.exit(2)
