"""Compare the header of every Google Doc in the NN Drive folder with what its place in the tree says it should be.

Plain code, no model. This module only reads; doc_owners_write.py, run by --apply, writes the owners to Drive. For each doc it lists each field that differs
from the value below, and whether a pending suggestion already corrects it (suggestion_pending). It leaves out archived/,
"NN Test —" and trial_ docs, the scratchpad (many agents write to it at once), and docs whose export docs_export never overwrites (the manifesto).
  - Parent: the __AA page of the nearest system folder (for that page itself, the one above it). A named agent's handoff
    and instructions belong to the roster, which they may name without a link. A parent below that __AA page's folder that isn't an __AA page is
    deliberate, and is kept, as is a second __AA page in the doc's own system folder.
  - Owner: the live named agent of the nearest system folder, SYSTEM_manager or SYSTEM_system_manager (as in code_review_system_manager);
    if neither is live, the manager whose roster row names that folder's __AA page, if only one does;
    for a __test_plan, first the same with _test_manager, if live.
    A handoff belongs to its agent, and an agent's instructions to nn-leader, as does common/. In a folder of no system, any live agent.
    The owner in Drive's file properties counts before the header's. A live one that was set on purpose is right, whatever the folder says.
  - The user's approval: #live or #aspirational in the header and an approval in Drive, or neither.

Each difference has a kind:
  - "fix": the right value is certain.
  - "decide": a person or the doc's owner must choose; best_guess is the tool's suggestion.

Run via:
    uv run python -m nn.pinfo.docs_system.doc_header_sweep [--field FIELD ...]
    uv run python -m nn.pinfo.docs_system.doc_header_sweep --apply [--dry_run]

IDs come from ~/.config/nn-agents/nn-agents.json (folder_id, agents_roster_id, scratchpad_id, agents) and ~/.config/nedsnodes/docs-export.json.
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nn.common.nn_agents_config__common import NnAgentsConfigError, read_nn_agents_config
from nn.pinfo.doc_header__common import is_tag_line
from nn.pinfo.docs_system.docs_export.docs_export import (
    DOC_URL_RE,
    DocsExportError,
    ExportConfig,
    load_export_config,
    unwrap_google_redirect,
)

GdocsRunner = Callable[[list[str]], dict[str, Any]]

TOOL_NAME = "doc_header_sweep"
GOOGLE_DOC_MIME_TYPE = "application/vnd.google-apps.document"
# Every agent on the account shares Google Docs' per-minute read quota, so go slowly and wait when it runs out.
PARALLEL_READS = 2
QUOTA_WAITS_S = (20, 40)
HEADER_FIELDS = ("parent", "owner", "user_approval")
LEADER = "nn-leader"
TEST_DOC_PREFIXES = ("NN Test —", "trial_")
COMMON_FOLDER = "common"  # nn-leader owns it (directory_structure__AA)
FOLDERS_OF_NO_SYSTEM = ("", "agents", "temp")  # a doc in or below one may belong to any system
SPECIAL_SUBTYPES = ("handoff", "instructions", "prompt")

_FIELD_LINE_RE = re.compile(r"^\W*(?:Parent|Index|Owner|Exports To|Status|Related|Read to use|Read to change):", re.IGNORECASE)
_MAX_LINES_BEFORE_RULE = 8
_MAX_LINES_BEFORE_TAG_LINE = 4  # further down, a line of only tags may belong to a part of the doc
HEADER_SEARCH_CHARS = 1500  # a pending suggestion this near the top may add or change a header line
_MARKDOWN_ESCAPE_RE = re.compile(r"\\([^\w\s])|\\(_)")
_PARENT_PATTERN = r"{label}:[ \t]*(?:\[(?P<title>[^\]]*)\]\((?P<url>[^)]*)\)|(?P<plain>[^·\n(#]+))"
_PARENT_RE, _INDEX_RE = (re.compile(_PARENT_PATTERN.replace("{label}", label)) for label in ("Parent", "Index"))
_INDEX_LINE_RE = re.compile(r"Index:[^·\n]*")
_INDEX_LINK_RE = re.compile(r"\[(?P<title>[^\]]*)\]\((?P<url>[^)]*)\)(?P<plain>)")
OWNER_RE = re.compile(r"Owner:[ \t]*([\w-]+)")
_EXPORTS_RE = re.compile(r"(?:this doc )?exports to:?[ \t\[]*([\w./-]*\w)", re.IGNORECASE)
_STATUS_RE = re.compile(r"Status:[ \t]*#?([a-z]+)")
_APPROVAL_TAG_RE = re.compile(r"(?<![\w-])#(live|aspirational)(?![\w-])")
_ROSTER_ROW_RE = re.compile(r"^\|\s*([\w-]+)\s*\|(.*)\|\s*yes\s*\|\s*$", re.MULTILINE)
_MAIN_PAGE_RE = re.compile(r"\b\w+__AA\b")


class DocHeaderSweepError(Exception):
    pass


@dataclass(frozen=True)
class Doc:
    doc_id: str
    name: str
    folder: str  # path below the NN Drive folder; "" for the top
    modified_time: str = ""  # Drive's, in UTC; header edits and comments move it too
    # What Drive's file properties hold (tools__contract, section 17). They count before the header.
    drive_owner: str = ""
    owner_is_chosen: bool = False  # drive_owner was set on purpose, so the folder has no say
    drive_approval_time: str = ""  # a UTC time or only a day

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
    parent_is_link: bool = False  # a link without a parent_id leads somewhere other than a Google Doc
    owner: str = ""
    exports_to: str = ""
    approval_tag: str = ""  # "#live" or "#aspirational"; a header with neither is of a doc that the user hasn't approved


@dataclass(frozen=True)
class DocHeaderSweepConfig:
    folder_id: str
    roster_id: str
    scratchpad_id: str
    export: ExportConfig
    named_agents: frozenset[str]  # the agents that can be sent a message


@dataclass
class DocTree:
    """What the Drive folder and the roster say, against which each header is compared."""

    docs: dict[str, Doc]
    live_agents: frozenset[str]
    roster_id: str
    page_managers: dict[str, str]  # an __AA page's title -> the one live manager whose roster row names it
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
            # A main page may also spell the folder's name out, such as naming_rules__AA for naming.
            named_after_folder = named_after_folder or [doc for doc in found if doc.name.startswith(f"{system}_")]
            choice = found if len(found) == 1 else named_after_folder
            if len(choice) == 1:
                self.main_pages[folder] = choice[0]
            else:
                self.unclear_folders[folder] = sorted(doc.name for doc in found)

    def agent_of_doc(self, doc: Doc) -> str:
        """The named agent whose handoff or instructions this doc is, or "". Old names use hyphens."""
        if doc.subtype not in ("handoff", "instructions"):
            return ""
        if doc.subtype == "instructions" and doc.owner_is_chosen:
            return ""  # a tool-level file such as codex__instructions, whose title looks like an agent's
        name = doc.name.rpartition("__")[0]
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
        agent = self.agent_of_doc(doc)
        if agent:
            return agent if doc.subtype == "handoff" else LEADER
        roles = ("test_manager", "manager") if doc.subtype == "test_plan" else ("manager",)
        folder = doc.system_folder
        while folder:
            # The agent's name may have _system where the folder's has none, or the other way round: docs_manager owns docs_system.
            system = folder.rpartition("/")[2].lower().removesuffix("_system")
            page = self.main_pages.get(folder)
            manager = self.page_managers.get(page.name, "") if page else ""
            by_folder = [f"{system}{middle}_{role}" for role in roles for middle in ("", "_system")]
            by_roster = [f"{manager.removesuffix('_manager')}_{role}" for role in roles if manager]
            for agent in (*by_folder, *by_roster):
                if agent in self.live_agents:
                    return agent
            folder = folder.rpartition("/")[0]
        return LEADER if doc.folder.split("/")[0] == COMMON_FOLDER else ""


def find_page_managers(roster_rows: list[tuple[str, str]]) -> dict[str, str]:
    """For each __AA page that a manager's row in the roster names: that manager, unless several do."""
    named: dict[str, set[str]] = {}
    for agent, area in roster_rows:
        if agent.endswith("_manager") and not agent.endswith("_test_manager"):
            for page in _MAIN_PAGE_RE.findall(area):
                named.setdefault(page, set()).add(agent)
    return {page: agents.pop() for page, agents in named.items() if len(agents) == 1}


def normalize_agent_name(name: str) -> str:
    """Agent names are snake_case, except nn-leader."""
    return LEADER if name.replace("_", "-").lower() == LEADER else name.replace("-", "_").lower()


def is_header_line(line: str) -> bool:
    return _FIELD_LINE_RE.match(line) is not None or is_tag_line(line.strip())


def split_doc_header(markdown: str) -> tuple[str, str]:
    """The header and the text below it, without blank lines, backslash escapes, bold, italics or code marks.

    The header is the lines above the first horizontal line when it comes early, else the first run of lines that start with a header field
    or hold only tags. Without a field, that run must start near the top.
    """
    plain = re.sub(r"[*`]|</?(?:strong|em)>", "", _MARKDOWN_ESCAPE_RE.sub(lambda m: m[1] or m[2], markdown))
    lines = [line for line in plain.splitlines() if line.strip()]
    for index, line in enumerate(lines[: _MAX_LINES_BEFORE_RULE + 1]):
        if line.strip() == "---":
            return "\n".join(lines[:index]), "\n".join(lines[index + 1 :])
    start = next((index for index, line in enumerate(lines[: _MAX_LINES_BEFORE_RULE + 1]) if _FIELD_LINE_RE.match(line)), None)
    if start is None:
        start = next((index for index, line in enumerate(lines[: _MAX_LINES_BEFORE_TAG_LINE + 1]) if is_tag_line(line.strip())), None)
    if start is None:
        return "", "\n".join(lines)
    while start > 0 and is_header_line(lines[start - 1]):
        start -= 1
    end = next((index for index in range(start, len(lines)) if not is_header_line(lines[index])), len(lines))
    return "\n".join(lines[start:end]), "\n".join(lines[:start] + lines[end:])


def extract_header_text(markdown: str) -> str:
    return split_doc_header(markdown)[0]


def parse_doc_header(markdown: str) -> DocHeader:
    text = extract_header_text(markdown)
    parent = _PARENT_RE.search(text)
    if not parent:  # an older header has Index, which may be a path of links (NN Home › its parent) or stand beside a Parent
        index = _INDEX_LINE_RE.search(text)
        links = list(_INDEX_LINK_RE.finditer(index[0])) if index else []
        parent = links[-1] if links else _INDEX_RE.search(text)
    owner, exports, status = (pattern.search(text) for pattern in (OWNER_RE, _EXPORTS_RE, _STATUS_RE))
    parent_url = (parent["url"] or "") if parent else ""
    parent_id = DOC_URL_RE.match(unwrap_google_redirect(parent_url))  # match: another site's address may hold a doc's address
    tag = _APPROVAL_TAG_RE.search(f"#{status[1]}" if status else text)
    return DocHeader(
        parent_id=parent_id[1] if parent_id else "",
        parent_title=(parent["title"] or parent["plain"] or "").strip() if parent else "",
        parent_is_link=bool(parent_url),
        owner=owner[1] if owner else "",
        exports_to=exports[1] if exports else "",
        approval_tag=f"#{tag[1]}" if tag else "",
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
        return None if not header.parent_is_link and now == expected.name else fix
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
    expected, now = tree.find_expected_owner(doc), doc.drive_owner or header.owner
    if doc.owner_is_chosen:
        if now in tree.live_agents:
            return None
        return {"kind": "decide", "now": now, "best_guess": expected, "why": f"its owner was set on purpose, but {now} is not a live agent on the roster"}
    if now and now == expected:
        return None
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


def find_approval_problem(doc: Doc, approval_tag: str) -> str:
    """Whether the header's tag and the approval in Drive contradict each other: "tag_without_approval", "approval_without_tag" or ""."""
    if bool(approval_tag) == bool(doc.drive_approval_time):
        return ""
    return "tag_without_approval" if approval_tag else "approval_without_tag"


def compare_user_approval(doc: Doc, header: DocHeader) -> dict[str, str] | None:
    problem = find_approval_problem(doc, header.approval_tag)
    if not problem:
        return None
    why = {
        "tag_without_approval": f"its header says {header.approval_tag}, but there is no approval in Drive",
        "approval_without_tag": f"Drive has the user's approval of {doc.drive_approval_time}, but its header has no #live or #aspirational",
    }[problem]
    return {"kind": "decide", "now": header.approval_tag, "best_guess": "", "why": why}


def compare_doc_header(doc: Doc, header: DocHeader, tree: DocTree) -> dict[str, dict[str, str]]:
    """Every field that differs, by field name."""
    differences = {
        "parent": compare_parent(doc, header, tree),
        "owner": compare_owner(doc, header, tree),
        "user_approval": compare_user_approval(doc, header),
    }
    return {name: found for name, found in differences.items() if found}


def load_doc_header_sweep_config(agents_path: Path, export_path: Path) -> DocHeaderSweepConfig:
    try:
        agents = read_nn_agents_config(agents_path)
    except NnAgentsConfigError as error:
        raise DocHeaderSweepError(str(error)) from error
    ids = [agents.get(key) for key in ("folder_id", "agents_roster_id", "scratchpad_id")]
    if not all(isinstance(value, str) and value for value in ids):
        raise DocHeaderSweepError(f"{agents_path} must hold folder_id, agents_roster_id and scratchpad_id, each a non-empty string")
    if not isinstance(agents.get("agents"), dict) or not agents["agents"]:
        raise DocHeaderSweepError(f"{agents_path} must hold agents, an object with a key for each named agent")
    return DocHeaderSweepConfig(
        *ids,
        export=load_export_config(export_path),
        named_agents=frozenset(agents["agents"]),
    )


def read_doc_header(run: GdocsRunner, doc_id: str) -> tuple[DocHeader, DocHeader]:
    """The header as it is, and with the pending suggestions accepted.

    One Google Docs read for most docs. Only a header with suggestions in it needs the two exports, which take three more.
    """
    doc = run(["read", doc_id, "--link_addresses"])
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


def build_doc(file: dict[str, Any]) -> Doc:
    """file is an entry of nn-gdocs list-folder --drive_values."""
    values = file.get("drive_values") or {}
    return Doc(
        file["id"],
        file["name"],
        file.get("folder") or "",
        file.get("modifiedTime") or "",
        drive_owner=values.get("owner") or "",
        owner_is_chosen=bool(values.get("owner_is_chosen")),
        drive_approval_time=(values.get("user_approval") or {}).get("time") or "",
    )


def read_doc_tree(run: GdocsRunner, config: DocHeaderSweepConfig) -> DocTree:
    export_paths, roster_id = config.export.doc_export_map, config.roster_id
    docs = {
        file["id"]: build_doc(file)
        for file in run(["list-folder", config.folder_id, "--drive_values"]).get("files", [])
        if file.get("mimeType") == GOOGLE_DOC_MIME_TYPE
        and (file.get("folder") or "").split("/")[0] != "archived"
        and not file["name"].startswith(TEST_DOC_PREFIXES)
        and file["id"] != config.scratchpad_id
        and export_paths.get(file["id"]) not in config.export.never_overwrite_files
    }
    if roster_id not in docs:
        raise DocHeaderSweepError(f"the roster, doc {roster_id}, isn't in the Drive folder's list: check agents_roster_id in the config")
    # An agent runs before the user accepts its suggested roster row, so read the roster with its suggestions accepted.
    roster = run(["export", roster_id, "--pending-suggestions", "apply"])["markdown"]
    roster = re.sub(r"[\\*`]", "", roster)
    rows = [(normalize_agent_name(name), area) for name, area in _ROSTER_ROW_RE.findall(roster)]
    live_agents = frozenset(name for name, _ in rows)
    if LEADER not in live_agents:
        raise DocHeaderSweepError(f"found no live {LEADER} row in the roster, so its table can't be trusted: its columns must be name, area, Live?")
    return DocTree(docs, live_agents, roster_id, find_page_managers(rows))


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
        "reasons": [f"Not read, so not compared: {line}. Run the tool again once; if it fails the same way, tell docs_manager." for line in unread],
    }


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run python -m nn.pinfo.docs_system.doc_header_sweep\n")
    sys.exit(2)
