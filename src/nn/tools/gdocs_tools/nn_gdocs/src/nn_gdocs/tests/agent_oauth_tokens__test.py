"""auth login, which tools__contract doesn't cover yet. Saving and testing a sign-in are in nn_gdocs/tests/nn_gdocs_sign_in__test.py."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from nn_gdocs import agent_oauth_tokens as auth


def test_login_rejects_partial_oauth_scope_grant_without_overwriting_existing_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = tmp_path / "cfg"
    monkeypatch.setenv("NN_GDOCS_CONFIG_DIR", str(cfg))
    (cfg / "tokens").mkdir(parents=True)
    (cfg / "client_secret.json").write_text('{"installed":{}}', encoding="utf-8")
    existing = cfg / "tokens" / "agy.json"
    existing.write_text('{"keep": "working"}', encoding="utf-8")
    original_bytes = existing.read_bytes()

    partial_creds = Credentials(
        token="PARTIAL_ACCESS",
        refresh_token="PARTIAL_REFRESH",
        token_uri="https://oauth2.googleapis.com/token",
        client_id="cid",
        client_secret="csec",
        scopes=list(auth.SCOPES),
        granted_scopes=[auth.SCOPES[0], auth.SCOPES[2]],  # Missing Drive scope in granted_scopes!
        expiry=(dt.datetime.now(dt.UTC) + dt.timedelta(hours=1)).replace(tzinfo=None),
    )

    class FakeFlow:
        def run_local_server(self, **_kwargs):
            return partial_creds

    monkeypatch.setattr(InstalledAppFlow, "from_client_secrets_file", lambda *_a, **_kw: FakeFlow())
    with pytest.raises(RuntimeError, match="did not grant all required scopes"):
        auth.login("agy", open_browser=False)
    assert existing.read_bytes() == original_bytes
