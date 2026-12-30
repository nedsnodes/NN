"""tools__contract, section 8: list-changes gives every file that changed in the account's Drive after a token, and the token for the next call."""

from __future__ import annotations

import httpx
import pytest

DOC = "application/vnd.google-apps.document"
SHEET = "application/vnd.google-apps.spreadsheet"


def _change(number: int, *, mime_type: str = DOC, trashed: bool = False, without: tuple[str, ...] = ()) -> dict:
    """A change as Drive gives it, ``without`` some of what it says of the person who made it, or without lastModifyingUser."""
    time = f"2026-12-26T10:30:{number:02}.775Z"
    user = {"displayName": f"Person {number}", "emailAddress": f"person{number}@example.com", "permissionId": f"perm-{number}"}
    file = {"id": f"file{number}", "name": f"Title {number}", "mimeType": mime_type, "modifiedTime": time, "trashed": trashed}
    if "lastModifyingUser" not in without:
        file["lastModifyingUser"] = {name: value for name, value in user.items() if name not in without}
    return {"fileId": f"file{number}", "removed": False, "file": file}


def _expected(change: dict) -> dict:
    if change["removed"]:
        return {"doc_id": change["fileId"], "removed": True}
    names = {"doc_id": "id", "title": "name", "mime_type": "mimeType", "modified_time": "modifiedTime", "trashed": "trashed"}
    user = change["file"].get("lastModifyingUser", {})
    names_of_user = {"display_name": "displayName", "email": "emailAddress", "permission_id": "permissionId"}
    last_modifying_user = {name: user.get(key) for name, key in names_of_user.items()}
    return {name: change["file"][key] for name, key in names.items()} | {"last_modifying_user": last_modifying_user}


def _shown(change: dict) -> dict:
    """A listed change. One that wasn't removed may say so."""
    return change if change.get("removed") else {name: value for name, value in change.items() if name != "removed"}


@pytest.fixture
def list_changes(google, run_command):
    def run(*argv: str) -> tuple[list[dict], str]:
        result = run_command("list-changes", *argv)
        assert (result.state, result.exit_code) == ("ok", 0) and google.writes_received == 0, result
        return [_shown(change) for change in result.out["changes"]], result.out["next_token"]

    return run


def test_without_a_token_nothing_is_listed_and_the_token_stands_for_now(google, list_changes) -> None:
    google.changes = [_change(1)]
    changes, token = list_changes()
    assert changes == []
    assert list_changes("--since", token) == ([], token)
    google.changes += [_change(2), _change(3)]
    changes, token = list_changes("--since", token)
    assert changes == [_expected(change) for change in google.changes[1:]]
    assert list_changes("--since", token)[0] == []


@pytest.mark.parametrize("page_limit", [1, 2, 1000])
def test_every_kind_of_change_is_listed_in_drives_order_however_many_pages_there_are(google, list_changes, page_limit) -> None:
    google.page_limit = page_limit
    _, token = list_changes()
    gone = {"fileId": "gone", "removed": True}
    google.changes = [
        _change(4),
        gone,
        _change(2, mime_type=SHEET, without=("emailAddress", "permissionId")),
        _change(3, trashed=True, without=("lastModifyingUser",)),
        _change(1),
    ]
    changes, token = list_changes("--since", token)
    assert changes == [_expected(change) for change in google.changes]
    google.changes.append(_change(5))
    assert list_changes("--since", token)[0] == [_expected(_change(5))]


@pytest.mark.parametrize("token", ["not-a-token", "99", ""])
def test_a_token_that_drive_does_not_accept_is_an_error(google, run_command, token) -> None:
    result = run_command("list-changes", "--since", token)
    assert result.state == "error" and not result.out.get("next_token"), result


@pytest.mark.parametrize("failure", [403, 503, httpx.ReadTimeout], ids=lambda failure: getattr(failure, "__name__", str(failure)))
@pytest.mark.parametrize("page", ["start", "0", "2"], ids=["token_for_now", "first_page", "later_page"])
def test_a_page_that_cannot_be_read_is_an_error_without_a_token(google, run_command, page, failure) -> None:
    google.page_limit = 1
    google.changes = [_change(1), _change(2), _change(3)]
    google.drive_failures["changes", page] = failure
    result = run_command("list-changes", *([] if page == "start" else ["--since", "0"]))
    assert result.state == "error" and not result.out.get("next_token") and not result.out.get("changes"), result


def test_list_changes_has_no_mcp_tool(run_mcp_tool) -> None:
    assert "raised" in run_mcp_tool("gdocs_list_changes")
