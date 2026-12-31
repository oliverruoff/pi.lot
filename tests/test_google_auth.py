import asyncio
from functools import partial
from urllib.parse import parse_qs

import httpx
import pytest

pytest.importorskip("companion")
pytest.importorskip("cryptography")
from companion.google_auth import GoogleAuth, GoogleAuthError
from companion.vault import Vault


CLIENT_ID = "test.apps.googleusercontent.com"
EMAIL = "owner@example.test"
PROFILE = {"email": EMAIL, "sub": "123", "email_verified": True}


def token(*scopes, **overrides):
    return {"access_token": "private-access", "refresh_token": "private-refresh", "expires_in": 3600,
            "scope": " ".join(f"https://www.googleapis.com/auth/{s}" for s in scopes), **overrides}


@pytest.fixture
def google(tmp_path, monkeypatch):
    responses, requests = [], []

    async def handle(request):
        requests.append(request)
        await asyncio.sleep(0)
        assert request.url.scheme == "https" and not request.url.query
        response = responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return httpx.Response(400 if "error" in response else 200, json=response)

    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(handle)))
    vault = Vault(tmp_path, tmp_path / "keys")
    auth = GoogleAuth(vault)
    auth.configure(CLIENT_ID, "private-secret")
    return auth, vault, responses, requests


def test_offline_access_and_permissions(google):
    auth, vault, responses, requests = google
    credentials = token("gmail.send", "gmail.readonly", "calendar.events", expires_in=10)
    responses.extend([credentials, PROFILE, token("gmail.readonly", "gmail.send", access_token="renewed")])
    state = asyncio.run(auth.connect("private-code", ["gmailRead", "calendarEdit", "contacts"]))
    assert state == dict(clientId=CLIENT_ID, connected=True, email=EMAIL,
                         scopes=["calendarEdit", "calendarRead", "gmailRead"])
    assert vault.list() == []
    assert b"private-" not in auth.store.path.read_bytes()
    assert str(requests[0].url) == "https://oauth2.googleapis.com/token"
    assert parse_qs(requests[0].content.decode(), keep_blank_values=True) == {
        "code": ["private-code"], "redirect_uri": [""], "grant_type": ["authorization_code"],
        "client_id": [CLIENT_ID], "client_secret": ["private-secret"]}
    assert str(requests[1].url) == "https://openidconnect.googleapis.com/v1/userinfo"
    assert requests[1].headers["Authorization"] == "Bearer private-access"
    restarted = GoogleAuth(vault)
    assert restarted.status() == state
    with pytest.raises(GoogleAuthError):
        asyncio.run(restarted.access_token("gmailSend"))

    async def concurrent_requests():
        return await asyncio.gather(restarted.access_token("gmailRead"), restarted.access_token("gmailRead"))

    assert asyncio.run(concurrent_requests()) == ["renewed", "renewed"]
    assert b"refresh_token=private-refresh" in requests[2].content
    assert restarted.status()["scopes"] == ["gmailRead"]
    assert asyncio.run(restarted.access_token("gmailRead")) == "renewed"
    assert len(requests) == 3


def test_missing_key_never_reinitialized_for_either_store(google):
    auth, vault, _, _ = google
    key = vault.keys / "vault.key"
    key.unlink()
    with pytest.raises(FileNotFoundError):
        vault.save("https://example.test", "login", "password")
    assert not key.exists()

    auth.store.path.unlink()
    vault.save("https://example.test", "login", "password")
    key.unlink()
    with pytest.raises(GoogleAuthError):
        auth.configure(CLIENT_ID, "private-secret")
    assert not key.exists()


def test_incomplete_encrypted_record_does_not_expose_values(google):
    auth, _, _, _ = google
    auth.store._write(dict(client_id=CLIENT_ID, client_secret="private-secret", grant={"email": EMAIL}))
    with pytest.raises(GoogleAuthError, match="Cannot read") as problem:
        asyncio.run(auth.access_token("gmailRead"))
    assert EMAIL not in str(problem.value) and "private-secret" not in str(problem.value)


def test_account_switch_and_disconnect(google):
    auth, vault, responses, requests = google
    other = dict(PROFILE, sub="456", email="other@example.test")
    responses.extend([token("drive.file"), PROFILE, token("drive.file"), other,
                      token("contacts.readonly", refresh_token=None), PROFILE, {},
                      token("drive.file"), other])
    asyncio.run(auth.connect("code", ["drive"]))
    with pytest.raises(GoogleAuthError, match="Disconnect"):
        asyncio.run(auth.connect("code", ["drive"]))
    with pytest.raises(GoogleAuthError, match="Disconnect"):
        GoogleAuth(vault).configure("other.apps.googleusercontent.com", "secret")
    assert auth.status()["email"] == EMAIL
    update = asyncio.run(auth.connect("code", ["contacts"]))
    assert update["scopes"] == ["contacts"]
    assert not asyncio.run(auth.disconnect())["connected"]
    assert str(requests[-1].url) == "https://oauth2.googleapis.com/revoke"
    assert requests[-1].content == b"token=private-refresh"
    assert asyncio.run(auth.connect("code", ["drive"]))["email"] == other["email"]


@pytest.mark.parametrize("reply", [
    [token("gmail.send")], [token("gmail.readonly"), dict(PROFILE, email_verified=False)],
    [token("gmail.readonly", refresh_token=None), PROFILE],
    [{"error": "invalid_grant", "error_description": "private-code"}],
    [httpx.ConnectError("private-secret")],
])
def test_rejected_grants_do_not_leak_or_connect(google, reply):
    auth, _, responses, _ = google
    responses.extend(reply)
    with pytest.raises(GoogleAuthError) as error:
        asyncio.run(auth.connect("private-code", ["gmailRead"]))
    assert "private-" not in str(error.value)
    assert auth.status() == dict(clientId=CLIENT_ID, connected=False, email="", scopes=[])


def test_invalid_refresh_and_failed_revocation_clear_local_access(google):
    auth, _, responses, _ = google
    responses.extend([token("gmail.send", expires_in=5), PROFILE, {"error": "invalid_grant"},
                      token("gmail.send"), PROFILE, httpx.ReadTimeout("private-refresh")])
    asyncio.run(auth.connect("code", ["gmailSend"]))
    with pytest.raises(GoogleAuthError, match="reconnect"):
        asyncio.run(auth.access_token("gmailSend"))
    assert not auth.status()["connected"]
    asyncio.run(auth.connect("code", ["gmailSend"]))
    with pytest.raises(GoogleAuthError, match="Disconnected locally"):
        asyncio.run(auth.disconnect())
    with pytest.raises(GoogleAuthError, match="Connect Google"):
        asyncio.run(auth.access_token("gmailSend"))
