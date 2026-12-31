"""Session-scoped views and approved login requests for the optional companion."""
import asyncio
import json
import os
from pathlib import Path
import secrets
import time

from .vault import Vault, https_origin
from . import google_api
from .google_auth import GoogleAuth, GoogleAuthError


class Interactive:
    def __init__(self, transport):
        self.transport = transport
        self.db = transport.db
        self.vault = Vault(Path(transport.bridge.cfg.data_dir),
                           Path(os.getenv("PILOT_KEY_DIR", "/var/lib/pilot-keys")))
        self.google = GoogleAuth(self.vault)
        self.pending = {}
        self.db.execute("""CREATE TABLE IF NOT EXISTS views (
            id TEXT PRIMARY KEY, path TEXT, title TEXT, format TEXT, mode TEXT,
            content TEXT, message INTEGER, created INTEGER
        )""")

    @property
    def active(self):
        return self.transport.bridge.workers.active.active_session_no or 0

    def session(self, path):
        for n, file in self.transport.bridge.sessions.items():
            if path and file == path:
                return n
        raise ValueError("Session unavailable")

    def snapshot(self):
        session = self.active
        path = self.transport.bridge.sessions.get(session, "")
        # A view that outlives its inline message remains accessible as a window.
        rows = self.db.execute("""
            SELECT v.id,title,format,mode,content,m.id AS message
            FROM views v LEFT JOIN messages m ON m.id=v.message WHERE path=? ORDER BY created
        """, (path,))
        return dict(viewSession=session, views=[dict(row) for row in rows],
                    proposals=[dict(id=k, origin=v["origin"], user=v["user"])
                               for k, v in self.pending.items() if v["session"] == session])

    def refresh(self):
        self.transport.broadcast(self.snapshot(), modern=True)

    def close(self, key):
        path = self.transport.bridge.sessions.get(self.active, "")
        with self.db:
            self.db.execute("DELETE FROM messages WHERE id IN (SELECT message FROM views WHERE id=? AND path=?)",
                            (key, path))
            self.db.execute("DELETE FROM views WHERE id=? AND path=?", (key, path))
        self.refresh()

    async def agent(self, session, args):
        path = self.transport.bridge.sessions.get(session)
        if not path:
            raise ValueError("Unknown session")
        if args["command"] == "google":
            action = args["action"]
            if action == "status":
                status = self.google.status()
                return dict(configured=bool(status.pop("clientId")), **status)
            if action not in google_api.REQUIRED_SCOPE:
                raise ValueError("Unsupported Google action")
            try:
                token = await self.google.access_token(google_api.REQUIRED_SCOPE[action])
                if action == "gmail-send":
                    args["sender"] = self.google.status()["email"]
                return await google_api.execute(args, token)
            except (GoogleAuthError, google_api.GoogleAPIError):
                raise
            except Exception:
                raise ValueError("Google request failed. Check the connection and permissions.") from None
        if args["command"] == "render_ui":
            content, title = args["content"], args["title"]
            if (not content or len(content) > 65536 or not title or len(title) > 80
                    or args["mode"] not in ("window", "inline") or args["format"] not in ("html", "markdown")):
                raise ValueError("Invalid UI")
            key = secrets.token_hex(12)
            event = dict(session=session, role="panel", text=title, ts=int(time.time()))
            with self.db:
                if self.db.execute("SELECT COUNT(*) FROM views WHERE path=?", (path,)).fetchone()[0] >= 16:
                    raise ValueError("Close an old view first")
                if args["mode"] == "inline":
                    self.transport.record(event)
                self.db.execute("INSERT INTO views VALUES(?,?,?,?,?,?,?,?)", (
                    key, path, title, args["format"], args["mode"], content, event.get("id"), time.time_ns()))
            if "id" in event:
                self.transport.broadcast(event)
            if session == self.active:
                self.refresh()
            return {"view": key, "status": "Rendered in pi.lot. Include a short text summary in chat."}

        origin = https_origin(args["origin"])
        if args["action"] == "lookup":
            return {"accounts": self.vault.list(origin)}
        if args["action"] != "save" or not args.get("password") or "user" not in args:
            raise ValueError("Provide credentials explicitly given by the user")
        if not self.transport.modern or self.active != session:
            raise ValueError("Open this session in the app to approve")
        key = secrets.token_hex(12)
        decision = asyncio.get_running_loop().create_future()
        self.pending[key] = dict(origin=origin, user=args["user"], session=session, decision=decision)
        self.refresh()
        try:
            if not await asyncio.wait_for(decision, 150):
                return {"saved": False}
            self.vault.save(origin, args["user"], args["password"])
            return {"saved": True}
        finally:
            self.pending.pop(key, None)
            self.refresh()

    async def control(self, ws, data):
        op = data["op"]
        if op in ("googleStatus", "googleConnect", "googleDisconnect"):
            reply = {}
            try:
                if op == "googleConnect":
                    await self.google.connect(data["code"], data["scopes"])
                elif op == "googleDisconnect":
                    await self.google.disconnect()
            except GoogleAuthError as error:
                reply["googleError"] = str(error)
            except Exception:
                reply["googleError"] = "Google connection failed. Try again."
            try:
                reply["google"] = self.google.status()
            except GoogleAuthError as error:
                reply.update(google={}, googleError=str(error))
            await ws.send(json.dumps(reply))
            return
        if op == "closeView":
            self.close(data["id"])
            return
        if op == "approveVault":
            item = self.pending[data["id"]]
            if item["session"] == self.active and not item["decision"].done():
                item["decision"].set_result(data["allow"] is True)
            return
        if op == "vaultReveal":
            item = self.vault.get(data["id"], data["origin"])
            return await ws.send(json.dumps(dict(vaultSecret=dict(id=data["id"], **item))))
        if op == "vaultDelete":
            self.vault.delete(data["id"])
        elif op == "vaultSave":
            self.vault.save(data["origin"], data["user"], data["password"], data.get("id"))
        elif op != "vaultList":
            raise ValueError("Unknown vault action")
        await ws.send(json.dumps(dict(vaultEntries=self.vault.list())))
