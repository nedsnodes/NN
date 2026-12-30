"""What both commands of session_end_page_corrections use: the settings, the log, who is on which side, and how a sentence is found in a page."""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from nn.common.json_file__common import append_json_line
from nn.common.nn_agents_config__common import NnAgentsConfigError, nn_agents_config_path, read_nn_agents_config
from nn.common.nn_gdocs_run__common import NnGdocsError, Runner, run_nn_gdocs
from nn.common.transcript_read__common import hide_secrets

TOOL_NAME = "session_end_page_corrections"
COMMAND = "uv run --project ~/NN python -m nn.pinfo.session_end_page_corrections"
LOG_FILE = Path(".local/state/NN_logs/pinfo/session_end_page_corrections/corrections.jsonl")  # in the home folder
NN_GDOCS = Path(".local/share/nn-gdocs-venv/bin/nn-gdocs")  # in the home folder
SWITCH_KEY = "session_end_page_corrections_on"
HELD_PAGES_KEY = "session_end_page_corrections_held_pages"
ALWAYS_HELD_PAGES = frozenset({"What is NedsNodes (NN)"})  # the user's own text, and open to anyone, who could have made its pending suggestions
MAX_USD_KEY = "session_end_page_corrections_max_usd_a_day"
SHARE_KEY = "session_end_page_corrections_share"
UNKNOWN_PRICE_COUNTS_AS_USD = 1.0
DEFAULT_OWNER, LEADER, TEST_SYSTEMS_MANAGER = "pinfo_manager", "nn-leader", "test_systems_manager"
TEST_SIDE_ENDINGS = ("_test_manager", "_test_coder")

Now = Callable[[], datetime]


class SettingsError(ValueError):
    """The config is missing or a setting in it can't be used; the message says which."""


@dataclass(frozen=True)
class Settings:
    is_on: bool
    agents: frozenset[str]
    held_pages: frozenset[str]
    max_usd_a_day: float | None  # None if it is missing or can't be used
    share: float | None  # of the sessions, chosen by lot; None if it can't be used


def read_settings(home: Path) -> Settings:
    path = nn_agents_config_path(home)
    try:
        config = read_nn_agents_config(path)
    except NnAgentsConfigError as error:
        raise SettingsError(str(error)) from error
    if config.get(SWITCH_KEY) is not True:
        return Settings(False, frozenset(), frozenset(), None, None)
    held = config.get(HELD_PAGES_KEY, [])
    if not isinstance(held, list) or not all(isinstance(title, str) for title in held):
        raise SettingsError(f"{HELD_PAGES_KEY} in {path} isn't a list of page titles; correct it there")
    limit = _read_number_above_0(config.get(MAX_USD_KEY))
    share = _read_number_above_0(config.get(SHARE_KEY, 1))
    return Settings(
        True, frozenset(config.get("agents") or ()), frozenset(held) | ALWAYS_HELD_PAGES, limit, share if share is not None and share <= 1 else None
    )


def _read_number_above_0(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) and value > 0 else None


@dataclass(frozen=True)
class CorrectionsLog:
    path: Path
    now: Now

    def read(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def add(self, kind: str, **fields: Any) -> None:
        append_json_line(self.path, {"kind": kind, "at": self.now().isoformat(), **_hide_secrets_in(fields)})


def _hide_secrets_in(value: Any) -> Any:
    if isinstance(value, str):
        return hide_secrets(value)
    if isinstance(value, dict):
        return {key: _hide_secrets_in(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_hide_secrets_in(item) for item in value]
    return value


@dataclass(frozen=True)
class Page:
    title: str
    owner: str  # as nn-gdocs gives it, or ""
    text: str
    is_suggest: bool
    revision_id: str | None  # the version that text is from


def read_page(title: str, home: Path, run: Runner, *, needs_owner: bool = True) -> Page | None:
    """The page with its pending suggestions taken as accepted, or None if there is none. Raises NnGdocsError if the read fails in another way."""
    try:
        doc = run_nn_gdocs(["read", title, "--pending_suggestions", "apply"], account="claude", nn_gdocs=home / NN_GDOCS, run=run)
    except NnGdocsError as error:
        if error.output is None or error.output.get("output_state") != "not_found":
            raise
        return None
    if doc.get("output_state") == "not_found":
        return None
    if needs_owner and doc.get("drive_values_error"):  # else its owner would be taken for unknown
        raise NnGdocsError(f"nn-gdocs doesn't know the owner of {title}: {doc['drive_values_error']}")
    is_suggest = "#suggest" in (doc.get("header_before_first_hr") or "")
    return Page(doc.get("title") or "", doc.get("owner") or "", doc.get("text") or "", is_suggest, doc.get("revision_id"))


def has_known_owner(page: Page, agents: frozenset[str]) -> bool:
    return page.owner in agents or page.owner == LEADER


def find_owner(page: Page, agents: frozenset[str]) -> str:
    return page.owner if has_known_owner(page, agents) else DEFAULT_OWNER


def crosses_sides(agent: str, owner: str) -> bool:
    if agent == owner:
        return False
    return is_test_side(agent) != is_test_side(owner) or TEST_SYSTEMS_MANAGER in (agent, owner)


def is_test_side(agent: str) -> bool:
    return agent.endswith(TEST_SIDE_ENDINGS)


# Agents quote a page from its export or from nn-gdocs, which mark links, names and bold words in different ways. Single brackets, as in [--dry-run], are text.
_MARKS = re.compile(r"\]?\]\([^()\s]*\)|\[\[|\]\]|\[(?=[^\[\]]*\]\([^()\s]*\))|[\\*`]|\s+")
_LINK = re.compile(r"\[([^\[\]]*)\]\(([^()\s]*)\)")
_LINK_OR_NAME = re.compile(r"\[\[?(?P<words>[^\[\]]*)(?:\]\]|\]\([^()\s]*\))")
_LINE_START = re.compile(r"(?:#{1,6}|-|\d+\.) ")  # how a read shows a heading or a list item
_EXPORT_ESCAPE = re.compile(r"\\([\\`*_\[\]<>~|#.()+!-])")
_WEB_ADDRESS = re.compile(r"https?://")


def _plain(text: str) -> tuple[str, list[int]]:
    """text without marks and with single spaces, and for each character left its place in text."""
    kept: list[str] = []
    places: list[int] = []
    position = 0
    for mark in [*_MARKS.finditer(text), None]:
        end = mark.start() if mark else len(text)
        kept += text[position:end]
        places += range(position, end)
        if mark and mark.group().isspace() and kept and kept[-1] != " ":
            kept.append(" ")
            places.append(mark.start())
        position = mark.end() if mark else end
    return "".join(kept), places


def find_sentence(sentence: str, text: str) -> list[str]:
    """Each place in text where sentence stands, as text spells it: letter for letter, or else apart from the marks."""
    if sentence.strip() and sentence in text:
        return [_with_whole_links(text, *found.span()) for found in re.finditer(re.escape(sentence), text)]
    wanted = _plain(sentence)[0].strip()
    if not wanted:
        return []
    plain, places = _plain(text)
    return [_with_whole_links(text, places[found.start()], places[found.end() - 1] + 1) for found in re.finditer(re.escape(wanted), plain)]


def _with_whole_links(text: str, start: int, end: int) -> str:
    """text from start to end, and the marks of a link whose words begin or end there."""
    for link in _LINK_OR_NAME.finditer(text):
        start = link.start() if start == link.start("words") else start
        end = link.end() if end == link.end("words") else end
    return text[start:end]


def write_as_searched(text: str, *, keeps_number: bool = False) -> str:
    """text as nn-gdocs looks for it in a page: without the mark of a heading or list item, and a link with an address is only its words."""
    start = _LINE_START.match(text)
    if start and not (keeps_number and start.group()[0].isdigit()):
        text = text[start.end() :]
    return _LINK.sub(r"\1", text).replace("\\|", "|")


def write_new_text(new_text: str, old_text: str) -> str:
    """new_text without the marks of an export, and with the web links that old_text has on the same words."""
    new_text = _LINK.sub(lambda link: link.group() if _WEB_ADDRESS.match(link[2]) else link[1], new_text)
    # nn-gdocs writes these as they stand, so a mark that only an export has would become text in the page.
    if "\\" not in old_text.replace("\\|", ""):
        new_text = _EXPORT_ESCAPE.sub(r"\1", new_text)
    for mark in ("**", "`"):
        new_text = new_text if mark in old_text else new_text.replace(mark, "")
    start = _LINE_START.match(old_text)
    if start and new_text.startswith(start.group()):
        new_text = new_text[start.end() :]
    for words, address in _LINK.findall(old_text):
        if _WEB_ADDRESS.match(address) and words.strip() and f"[{words}](" not in new_text:
            new_text = new_text.replace(words, f"[{words}]({address})", 1)
    return new_text


def is_change_in_page(op: str, sentence: str, new_text: str, text: str) -> bool:
    is_old_there = bool(find_sentence(sentence, text))
    if op == "delete":
        return not is_old_there
    if _plain(sentence)[0].strip() == _plain(new_text)[0].strip():  # only a mark differs, such as the address of a link
        return new_text in text
    is_part_of_old = bool(find_sentence(new_text, sentence))  # as when a sentence was only shortened: then it is in the page before the change too
    return bool(find_sentence(new_text, text)) and not (is_part_of_old and is_old_there)


def refuse_direct_run() -> None:
    print(f"{TOOL_NAME}: Run the package instead: {COMMAND}", file=sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    refuse_direct_run()
