"""A doc that is full. It moves to tests/ when tools__contract, section 9, says what Google answers then."""

from __future__ import annotations

import httpx
import pytest

from nn_gdocs.google_docs_client import FULL_DOC_MIN_CHARS, GoogleDocsClient
from nn_gdocs.nn_gdocs_errors import ApiPreconditionError, DocFullError


@pytest.mark.parametrize(("size", "error"), [(FULL_DOC_MIN_CHARS + 10, DocFullError), (500, ApiPreconditionError)])
def test_append_names_a_full_doc_only_when_the_doc_is_large(monkeypatch: pytest.MonkeyPatch, size: int, error: type[Exception]) -> None:
    class _Creds:
        valid = True
        token = "fake-token"

    monkeypatch.setattr("nn_gdocs.google_docs_client.load_credentials", lambda _account, **_options: _Creds())
    paragraph = {"startIndex": 1, "endIndex": size, "paragraph": {"elements": [{"startIndex": 1, "endIndex": size, "textRun": {"content": "x\n"}}]}}
    refusal = {"error": {"code": 400, "message": "Precondition check failed.", "status": "FAILED_PRECONDITION"}}

    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"documentId": "DOC", "revisionId": "r1", "body": {"content": [paragraph]}})
        return httpx.Response(400, json=refusal)

    with GoogleDocsClient(account="claude", http_client=httpx.Client(transport=httpx.MockTransport(answer))) as client, pytest.raises(error) as caught:
        client.append_text("DOC", text="\nan entry")
    assert caught.type is error
    if error is DocFullError:
        message = str(caught.value)
        assert "Nothing was appended" in message and "is full" in message and "scratchpad_entries_archive --apply" in message
