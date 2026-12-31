"""Google offline access for the paired owner. Only public status leaves the server."""
import asyncio
import re
import time

import httpx

from .vault import Vault


SCOPES = {
    "gmailRead": "gmail.readonly",
    "gmailSend": "gmail.send",
    "calendarRead": "calendar.events.readonly",
    "calendarEdit": "calendar.events",
    "drive": "drive.file",
    "contacts": "contacts.readonly",
}


class GoogleAuthError(ValueError):
    """Safe to display. Never forward provider responses or request bodies."""


class _Expired(GoogleAuthError):
    pass


def _allowed(selected, granted):
    # A previous Google consent can include more access than the owner selected now.
    scopes = set(granted.split()) if isinstance(granted, str) else set()
    allowed = {key for key, name in SCOPES.items() if f"https://www.googleapis.com/auth/{name}" in scopes}
    if "calendarEdit" in allowed:
        allowed.add("calendarRead")
    return sorted(set(selected) & allowed)


async def _request(url, *, data=None, token=None):
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            if token:
                response = await client.get(url, headers={"Authorization": f"Bearer {token}"})
            else:
                response = await client.post(url, data=data)
        if response.is_success and url.endswith("/revoke"):
            return
        body = response.json()
    except (httpx.HTTPError, ValueError):
        raise GoogleAuthError("Could not reach Google. Please try again.") from None
    if isinstance(body, dict):
        if response.is_success:
            return body
        if body.get("error") == "invalid_grant":
            raise _Expired("Google authorization expired. Please reconnect Google.")
        if body.get("error") == "invalid_client":
            raise GoogleAuthError("Check the Google OAuth client configuration on the server.")
    raise GoogleAuthError("Google rejected the request. Please try connecting again.")


class GoogleAuth:
    def __init__(self, vault):
        # Reuse the vault's cipher, atomic writes and key volume, never its account list.
        self.store = Vault(vault.path.parent, vault.keys)
        self.store.path = vault.path.with_name("companion-google.bin")
        self.lock = asyncio.Lock()

    def _read(self):
        try:
            state = self.store._read()
            if not isinstance(state, dict) or (state and not (state.get("client_id") and state.get("client_secret"))):
                raise ValueError()
            if "grant" in state:
                grant = state["grant"]
                if (not all(grant.get(k) for k in ("access", "refresh", "sub", "email"))
                        or not isinstance(grant.get("expiry"), (float, int))
                        or not isinstance(grant.get("scopes"), list)
                        or any(scope not in SCOPES for scope in grant["scopes"])):
                    raise ValueError()
            return state
        except Exception:
            raise GoogleAuthError("Cannot read Google settings. Check the server vault key.") from None

    def _write(self, state):
        try:
            self.store._write(state)
        except Exception:
            raise GoogleAuthError("Cannot save Google settings on the server.") from None

    def configure(self, client_id, client_secret):
        if (not isinstance(client_id, str) or not re.fullmatch(r"[\w-]+\.apps\.googleusercontent\.com", client_id)
                or not isinstance(client_secret, str) or not re.fullmatch(r"\S{1,512}", client_secret)):
            raise GoogleAuthError("Enter the web application client ID and secret from Google Cloud.")
        state = self._read()
        if state.get("grant") and state["client_id"] != client_id:
            raise GoogleAuthError("Disconnect Google before changing the OAuth client.")
        state.update(client_id=client_id, client_secret=client_secret)
        self._write(state)

    def status(self):
        state = self._read()
        grant = state.get("grant", {})
        return dict(clientId=state.get("client_id", ""), connected=bool(grant),
                    email=grant.get("email", ""), scopes=grant.get("scopes", []))

    async def _token(self, state, **params):
        result = await _request("https://oauth2.googleapis.com/token", data=dict(
            client_id=state["client_id"], client_secret=state["client_secret"], **params))
        token, lifetime = result.get("access_token"), result.get("expires_in")
        if not isinstance(token, str) or not token or not isinstance(lifetime, int) or lifetime <= 0:
            raise GoogleAuthError("Google did not issue a valid access token. Please reconnect.")
        return result, time.time() + lifetime

    async def connect(self, code, scopes):
        if not isinstance(code, str) or not code or len(code) > 4096:
            raise GoogleAuthError("Missing or invalid Google authorization code.")
        if not isinstance(scopes, list) or not scopes or any(not isinstance(s, str) or s not in SCOPES for s in scopes):
            raise GoogleAuthError("Select the Google permissions you want to grant.")
        async with self.lock:
            state = self._read()
            if not state:
                raise GoogleAuthError("Set up the Google OAuth client on the server first.")
            # AuthorizationClient offline codes for Android have no browser callback.
            tokens, expiry = await self._token(state, grant_type="authorization_code", code=code, redirect_uri="")
            selected = scopes + (["calendarRead"] if "calendarEdit" in scopes else [])
            allowed = _allowed(selected, tokens.get("scope"))
            if not allowed:
                raise GoogleAuthError("No selected Google permissions were granted.")
            account = await _request("https://openidconnect.googleapis.com/v1/userinfo", token=tokens["access_token"])
            if (not all(isinstance(account.get(k), str) and account[k] for k in ("sub", "email"))
                    or account.get("email_verified") is not True):
                raise GoogleAuthError("Google did not confirm the account email address.")
            old = state.get("grant", {})
            if old and old["sub"] != account["sub"]:
                raise GoogleAuthError("Disconnect Google before switching accounts.")
            refresh = tokens.get("refresh_token") or old.get("refresh")
            if not isinstance(refresh, str) or not refresh:
                raise GoogleAuthError("Allow offline access when reconnecting Google.")
            state["grant"] = dict(sub=account["sub"], email=account["email"], scopes=allowed,
                                  access=tokens["access_token"], refresh=refresh, expiry=expiry)
            self._write(state)
            return self.status()

    async def access_token(self, scope):
        async with self.lock:
            state = self._read()
            grant = state.get("grant")
            if not grant:
                raise GoogleAuthError("Connect Google in the pi.lot app first.")
            if scope not in grant["scopes"]:
                raise GoogleAuthError("Enable this Google permission in the pi.lot app.")
            if grant["expiry"] <= time.time() + 60:
                try:
                    tokens, expiry = await self._token(state, grant_type="refresh_token", refresh_token=grant["refresh"])
                except _Expired:
                    del state["grant"]
                    self._write(state)
                    raise
                grant.update(access=tokens["access_token"], refresh=tokens.get("refresh_token") or grant["refresh"],
                             expiry=expiry)
                if "scope" in tokens:
                    grant["scopes"] = _allowed(grant["scopes"], tokens["scope"])
                self._write(state)
                if scope not in grant["scopes"]:
                    raise GoogleAuthError("Google permission was removed. Please reconnect Google.")
            return grant["access"]

    async def disconnect(self):
        async with self.lock:
            state = self._read()
            grant = state.pop("grant", None)
            if grant:
                self._write(state)
                try:
                    await _request("https://oauth2.googleapis.com/revoke", data={"token": grant["refresh"]})
                except GoogleAuthError:
                    raise GoogleAuthError("Disconnected locally. Remove pi.lot access in your Google account too.") from None
            return self.status()
