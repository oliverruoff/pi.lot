"""Single-owner Android chat transport for pi.lot."""

import asyncio
import hashlib
import json
import logging
import os
import secrets
import re
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

from telegram.error import TelegramError
from telegram.ext import ApplicationHandlerStop, CommandHandler, filters
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from pilot.commands import ROUTES
from pilot.models import WorkItem
from pilot.session_info import read_session_info
from .browser import Browser
from .commands import CommandMenu, TOGGLE
from .files import Downloads, LIMIT
from .interactive import Interactive

PAIR_SOCKET = Path("/tmp/pilot-live/pair.sock")


class Companion:
    def __init__(self, bridge):
        self.bridge = bridge
        self.clients = {}
        self.menu = CommandMenu(bridge.cfg.android_only)
        self.modern = set()
        self.drafts = {}
        self.queued_prompts = {}
        self.titles = {}
        self.code = ""
        self.expires = 0
        path = Path(bridge.cfg.data_dir) / "companion.sqlite"
        self.db = sqlite3.connect(path, timeout=0)
        path.chmod(0o600)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS devices (digest TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS app_alerts (after_id INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS files (id INTEGER PRIMARY KEY, telegram_id TEXT);
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session INTEGER, role TEXT, text TEXT, ts INTEGER
            );
        """)
        if "detail" not in {row[1] for row in self.db.execute("PRAGMA table_info(messages)")}:
            self.db.execute("ALTER TABLE messages ADD COLUMN detail TEXT NOT NULL DEFAULT ''")
        self.db.row_factory = sqlite3.Row
        self.downloads = Downloads(self.db)
        self.interactive = Interactive(self)
        self.browser = Browser(bridge.cfg.data_dir, self.interactive)
        self.last_active = self.interactive.active
        self.alerts_after = -1

    def attach(self):
        # Only take over delivery after the optional WebSocket server has bound.
        workers = self.bridge.workers
        workers.observer = self.publish
        workers.attachment = self.attachment
        workers.app_file = self.app_file
        if self.bridge.cfg.android_only:
            self.alerts_after = 0
            workers.app_only = True
            return
        workers.extra_commands = [TOGGLE]
        row = self.db.execute("SELECT after_id FROM app_alerts WHERE EXISTS (SELECT 1 FROM devices)").fetchone()
        self.alerts_after = row[0] if row else -1
        workers.app_only = self.alerts_after >= 0

    async def toggle(self, arg):
        if self.bridge.cfg.android_only:
            return "Active: pi.lot app. Telegram is disabled on this server."
        workers = self.bridge.workers
        arg = arg.strip().lower()
        if arg not in ("", "app", "telegram", "status"):
            return "Usage: /toggle [app|telegram|status]"
        app = not workers.app_only if not arg else arg == "app"
        if arg != "status" and app != workers.app_only:
            if app and not self.db.execute("SELECT 1 FROM devices").fetchone():
                return "Pair the pi.lot app first with /pair. Telegram stays active until you switch."
            await self.set_delivery(app)
        if workers.app_only:
            return "Active: pi.lot app. Telegram will no longer receive new chat messages.\nSwitch back with /toggle telegram."
        return "Active: Telegram. The pi.lot app shows your chat history without notifications.\nSwitch with /toggle app."

    async def set_delivery(self, app, *, revoke=False):
        app = app or self.bridge.cfg.android_only
        # On reconnect, only notify about messages since the last switch to the app.
        after = self.db.execute("SELECT COALESCE(MAX(id), 0) FROM messages").fetchone()[0] if app else -1
        with self.db:
            self.db.execute("DELETE FROM app_alerts")
            if app and not self.bridge.cfg.android_only:
                self.db.execute("INSERT INTO app_alerts VALUES (?)", (after,))
            if revoke:
                self.db.execute("DELETE FROM devices")
        self.alerts_after = after
        workers = self.bridge.workers
        workers.app_only = app
        if revoke:
            clients = list(self.clients)
            self.clients.clear()
            await asyncio.gather(*(ws.close(4001, "Revoked") for ws in clients))
        else:
            self.broadcast(self.sessions())
        for worker in list(workers.live):
            if app != workers.app_only:
                break
            if app:
                await worker.replies.clear_progress()
            elif worker.pending_ui and not worker.pending_ui.get("message_id"):
                try:
                    await worker.ui.send_question(worker.pending_ui)
                except TelegramError:
                    logging.getLogger(__name__).warning("Could not resend pending question")

    def issue_code(self):
        self.code = secrets.token_hex(8)
        self.expires = time.monotonic() + 180
        return self.code

    async def unpair(self):
        self.code = ""
        await self.set_delivery(False, revoke=True)

    async def local_pairing(self, reader, writer):
        """Only the local administrator can access the private Unix socket."""
        try:
            command = await asyncio.wait_for(reader.readline(), 5)
            if command == b"pair\n":
                if self.bridge.delivery_ready:
                    writer.write((self.issue_code() + "\n").encode())
                else:
                    writer.write(b"Send /start to your Telegram bot first, then run ./deploy.sh pair.\n")
            elif command == b"unpair\n":
                await self.unpair()
                writer.write(b"All devices revoked.\n")
            await writer.drain()
        except (ConnectionError, TimeoutError, ValueError):
            pass
        finally:
            writer.close()

    async def command(self, update, context):
        if update.effective_user.id != self.bridge.main_user_id or update.effective_chat.id != self.bridge.main_chat_id:
            return
        command = update.message.text.split(maxsplit=1)
        name = command[0].split("@", 1)[0].lower()
        if name == "/pair":
            reply = f"One-time pi.lot code (3 minutes):\n{self.issue_code()}"
        elif name == "/toggle":
            reply = await self.toggle(command[1] if len(command) == 2 else "")
            self.publish(self.bridge.workers.active, "notice", reply)
        elif name == "/unpair":
            await self.unpair()
            reply = "All companion devices disconnected and revoked. Telegram is active."
        else:
            return
        await update.message.reply_text(reply)
        raise ApplicationHandlerStop

    def authenticate(self, key):
        if not isinstance(key, str) or not key or not key.isascii():
            return None
        if time.monotonic() < self.expires and secrets.compare_digest(key, self.code):
            self.code = ""
            token = secrets.token_urlsafe(32)
            with self.db:
                self.db.execute("INSERT INTO devices VALUES (?)", (hashlib.sha256(token.encode()).hexdigest(),))
            return {"token": token}
        digest = hashlib.sha256(key.encode()).hexdigest()
        if self.db.execute("SELECT 1 FROM devices WHERE digest=?", (digest,)).fetchone():
            return {}
        return None

    def question(self, worker):
        event = worker.pending_ui
        if not event:
            return None
        return dict(id=str(event["id"]), session=worker.active_session_no or 0,
                    method=event.get("method"), title=event.get("title") or "pi.lot",
                    message=event.get("message") or "", options=event.get("options") or [],
                    secure=event.get("method") in ("input", "editor") and worker.configuration_dialog)

    def record(self, event):
        """Insert a timeline entry in the caller's transaction."""
        event["id"] = self.db.execute(
            "INSERT INTO messages(session,role,text,ts,detail) VALUES (:session,:role,:text,:ts,:detail)",
            {"detail": "", **event},
        ).lastrowid
        cutoff = event["id"] - 200
        self.db.execute("DELETE FROM messages WHERE id <= ?", (cutoff,))
        self.db.execute("DELETE FROM files WHERE id <= ?", (cutoff,))

    def publish(self, worker, role, text, *, session=None, detail="", queue_id="", cancelled=()):
        session = session or worker.active_session_no or 0
        if self.last_active != self.interactive.active and role != "sessions":
            self.publish(worker, "sessions", "")
        if role == "sessions":
            self.last_active = self.interactive.active
            self.broadcast(self.sessions())
            self.browser.update()
            self.interactive.refresh()
            if text:
                self.publish(worker, "notice", text)
            return
        if role == "question":
            self.drafts.pop(session, None)
            self.broadcast({"question": self.question(worker), "session": session}, modern=True)
            return
        if role == "waiting":
            event = {"waiting": int(text), "session": session}
            if queue_id:
                prompt = dict(queueId=queue_id, role="user", text=detail, session=session, ts=int(time.time()))
                self.queued_prompts[queue_id] = prompt
                event["queuedPrompt"] = prompt
            if cancelled:
                for key in cancelled:
                    self.queued_prompts.pop(key, None)
                event["cancelled"] = cancelled
            self.broadcast(event, modern=True)
            return
        if role == "notification":
            self.broadcast({"notification": text, "session": session}, modern=True)
            return
        if role == "notice" and "https://t.me/" in text and "?start=" in text:
            return self.publish(worker, "notification", text)
        if worker.configuration_dialog and role in ("draft", "thinking", "writing"):
            return
        phase = role
        if role in ("thinking", "writing"):
            role = "draft"
        if role in ("draft", "assistant") and text.lstrip().startswith("<think>"):
            if role == "assistant":
                self.publish(worker, "assistant", "No text reply available.")
            return
        event = dict(session=session, role=role, text=text[:65536], ts=int(time.time()))
        if detail:
            event["detail"] = detail[:4096]
        if role == "draft":
            event["phase"] = phase
            self.drafts[event["session"]] = event
        elif role in ("user", "assistant"):
            self.drafts.pop(event["session"], None)
        if role != "draft":
            with self.db:
                self.record(event)
        if role == "user":
            if queue_id:
                self.queued_prompts.pop(queue_id, None)
                event["queueId"] = queue_id
            event["title"] = worker.titles.get(event["session"], "")
            event["active"] = worker.workers.active.active_session_no or 0
        self.broadcast(event)
        if role == "user":
            self.publish(worker, "draft", "")

    def broadcast(self, event, *, modern=False):
        for ws, queue in self.clients.items():
            if modern and ws not in self.modern:
                continue
            if queue.full():
                asyncio.create_task(ws.close(1013, "Reconnect to sync"))
            else:
                queue.put_nowait(event)

    async def send_events(self, ws, queue):
        while True:
            await ws.send(json.dumps(await queue.get()))

    def sessions(self):
        worker = self.bridge.workers.active
        numbers = sorted(worker.sessions, reverse=True)[:50]
        if worker.active_session_no and worker.active_session_no not in numbers:
            numbers.insert(0, worker.active_session_no)
        return {
            "active": worker.active_session_no or 0,
            "appAlertsAfter": self.alerts_after,
            "androidOnly": self.bridge.cfg.android_only,
            "sessions": {str(n): worker.titles.get(n) or self.titles.get(n, "") for n in numbers},
        }

    async def load_titles(self):
        worker = self.bridge.workers.active
        paths = {n: p for n, p in sorted(worker.sessions.items(), reverse=True)[:50]
                 if not worker.titles.get(n) and not self.titles.get(n)}
        if paths:
            self.titles.update(await asyncio.to_thread(
                lambda: {n: read_session_info(p)[0] for n, p in paths.items()}))

    async def app_file(self, worker, path, session, caption):
        with path.open("rb") as file:
            data = await asyncio.to_thread(file.read, LIMIT + 1)
        if not 0 < len(data) <= LIMIT:
            raise ValueError("Choose a nonempty file up to 20 MiB for the app.")
        self.attachment(worker, None, path.name, session=session, size=len(data), content=data)
        if caption:
            self.publish(worker, "notice", caption, session=session)

    def attachment(self, worker, file_id, name, outgoing=False, session=None, size=None, content=None, caption=""):
        event = dict(session=session or worker.active_session_no or 0, size=size,
                     role="userfile" if outgoing else "file", text=Path(name).name, ts=int(time.time()))
        if caption:
            event["detail"] = caption[:1024]
        with self.db:
            self.record(event)
            self.db.execute("INSERT INTO files(id,telegram_id,size,content) VALUES (?,?,?,?)",
                            (event["id"], file_id, size, content))
        self.broadcast(event)
        return event["id"]

    async def transfer(self, ws, raw):
        worker = self.bridge.workers.active
        bot = worker.bot
        try:
            if raw.startswith(b"D"):
                mid = int(raw[1:])
                file, total = await self.downloads.source(bot, mid)
                if total > LIMIT:
                    raise ValueError()
                data = file if isinstance(file, bytes) else await file.download_as_bytearray()
                await ws.send(f"D{mid}\n".encode() + data)
                return
            header, data = raw[1:].split(b"\n", 1)
            meta = json.loads(header)
            name = re.sub(r"[^\w .-]", "_", Path(meta["name"]).name)[:120].strip(". ") or "file"
            caption = str(meta.get("caption", ""))[:1000]
            if not worker.delivery_ready or not data or len(data) > 10 * 1024**2 or worker.pending_ui:
                raise ValueError()
            file_id = None
            if not worker.workers.app_only:
                sent = await bot.send_document(worker.main_chat_id, document=data, filename=name,
                                               caption=caption, disable_notification=True)
                file_id = sent.document.file_id
            worker.files_received_dir.mkdir(exist_ok=True, parents=True)
            path = worker.files_received_dir / f"{secrets.token_hex(16)}-{name}"
            await asyncio.to_thread(path.write_bytes, data)
            mid = self.attachment(worker, file_id, name, True, size=len(data), caption=caption,
                                  content=data if file_id is None else None)
            worker.last_activity = time.monotonic()
            worker.queue.put_nowait(WorkItem(f"{caption or 'User sent a file.'}\n\nReceived file saved at: {path}",
                                            attachment=True))
            await ws.send(json.dumps(dict(queued=True, file=mid)))
        except Exception:
            await ws.send('{"error":"File transfer failed. Check the file size and your connection."}')

    async def route(self, ws, text, request=None):
        async def ack(error=None):
            payload = {"error": error} if error else {"queued": True}
            if request is not None:
                payload["request"] = request
            await ws.send(json.dumps(payload))

        if not isinstance(text, str) or not text.strip() or len(text.encode()) > 16000:
            return await ack("Message is empty or too long.")
        text = text.strip()
        if text.startswith("/"):
            text = re.sub(r"^(/\S+)\s+", r"\1 ", text, count=1)
        async with self.bridge.workers.switching:
            worker = self.bridge.workers.active
        if not worker.delivery_ready:
            return await ack("Connect Telegram first.")
        if text == "/sessions":
            await self.load_titles()
            await ws.send(json.dumps(self.sessions()))
            if request is not None:
                await ack()
            return
        name = text.split(" ", 1)[0].split("@", 1)[0]
        if name in ("/pair", "/unpair"):
            if self.bridge.cfg.android_only:
                return await ack("Manage devices on the pi.lot server.")
            return await ack("Manage devices in your private Telegram chat.")
        worker.last_activity = time.monotonic()
        if name == "/toggle":
            self.publish(worker, "usercommand", text)
            self.publish(worker, "notice", await self.toggle(text.partition(" ")[2]))
            return await ack()
        context = SimpleNamespace(bot=worker.bot)
        if name in ROUTES:
            self.publish(worker, "usercommand", name if name in ("/connect", "/behavior_change") else text)
        if name == "/cancel" and worker.pending_ui:
            await worker.ui.answer("/cancel", context)
            return await ack()
        if text.startswith("/") and await worker.commands.handle(text, context):
            if name == "/steer":
                self.publish(worker, "notice", "Steering message sent." if worker.busy else "No task is running.")
            await ack()
            return
        if worker.pending_ui:
            return await ack("Answer the pending question first.")
        if worker.configuration_dialog:
            return await ack("Finish setup before sending a message.")
        if name in self.menu.extensions:
            self.publish(worker, "usercommand", name)
            worker.queue.put_nowait(WorkItem(text.partition(" ")[2], command=name, invocation=text))
            return await ack()
        mirror = not worker.workers.app_only
        worker.jobs.put(WorkItem(text, invocation=self.menu.expand(text)))
        await ack()
        if not mirror:
            return
        try:
            await worker.replies.send(worker.app.bot, "📱 " + text, disable_notification=True, mirror=False)
        except Exception:
            logging.getLogger(__name__).warning("Telegram mirror unavailable")

    def cronjobs(self):
        path = Path(self.bridge.cfg.data_dir) / "cronjobs.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            jobs = data if isinstance(data, list) else data["cronjobs"]
            if not isinstance(jobs, list):
                raise ValueError()
            return [{"name": job.get("name") or job["id"], "schedule": job["schedule"],
                     "enabled": job.get("enabled", True), "prompt": job["prompt"]} for job in jobs]
        except FileNotFoundError:
            return []
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    async def packet(self, ws, raw):
        if isinstance(raw, str):
            return await self.route(ws, raw)
        if raw.startswith((b"U", b"D")):
            return await self.transfer(ws, raw)
        if len(raw) > 65536:
            raise ValueError("Control message too large")
        data = json.loads(raw)
        op = data["op"]
        if op == "hello":
            self.modern.add(ws)
            snapshot = self.interactive.snapshot()
            snapshot["queuedPrompts"] = list(self.queued_prompts.values())
            return await ws.send(json.dumps(snapshot))
        if op.startswith("vault") or op in ("closeView", "approveVault", "googleStatus", "googleConnect", "googleDisconnect"):
            return await self.interactive.control(ws, data)
        if op in ("fileInfo", "download", "cancelDownload"):
            return await self.downloads.request(ws, self.bridge.bot, data)
        if op == "message":
            try:
                return await self.route(ws, data["text"], data["request"])
            except ConnectionClosed:
                raise
            except Exception as exc:
                logging.getLogger(__name__).warning("Message failed: %s", type(exc).__name__)
                return await ws.send(json.dumps(dict(error="Command failed. Check the server status.",
                                                     request=data["request"])))
        if op == "cronjobs":
            jobs = await asyncio.to_thread(self.cronjobs)
            return await ws.send(json.dumps({"cronjobs": jobs}))
        if op == "commands":
            await self.menu.refresh(self.bridge.workers.active)
            return await ws.send(json.dumps({"commands": self.menu.items}))
        if op == "answer":
            worker = self.bridge.workers.find(data["session"])
            if not worker or not worker.pending_ui or str(worker.pending_ui["id"]) != data["id"]:
                raise ValueError("Question expired")
            answer = data["answer"]
            if not isinstance(answer, str):
                raise ValueError("Invalid answer")
            worker.last_activity = time.monotonic()
            await worker.ui.answer(answer, SimpleNamespace(bot=worker.bot))
            return
        await self.browser.control(ws, raw)

    async def connect(self, ws):
        try:
            key = await asyncio.wait_for(ws.recv(), 8)
            auth = self.authenticate(key)
            if auth is None:
                await ws.close(4001, "Pairing required")
                return
            await asyncio.gather(self.load_titles(), self.menu.refresh(self.bridge.workers.active))
            # /unpair can arrive while discovery is awaiting pi or disk I/O.
            if self.authenticate(auth.get("token", key)) is None:
                await ws.close(4001, "Revoked")
                return
            queue = self.clients[ws] = asyncio.Queue(64)
            try:
                history = [dict(row) for row in self.db.execute(
                    "SELECT messages.*, files.size, files.telegram_id IS NOT NULL AS remote "
                    "FROM messages LEFT JOIN files USING(id) ORDER BY messages.id")]
                for entry in history:
                    if entry.pop("remote") and self.bridge.cfg.android_only:
                        entry["telegramOnly"] = True
                questions = [self.question(w) for w in self.bridge.workers.live if w.pending_ui]
                await ws.send(json.dumps({"history": history, "drafts": list(self.drafts.values()),
                    "queuedPrompts": list(self.queued_prompts.values()),
                    "questions": questions, "commands": self.menu.items, **self.sessions(), **auth}, ensure_ascii=False))
                sender = asyncio.create_task(self.send_events(ws, queue))
                try:
                    async for text in ws:
                        if ws not in self.clients:
                            break
                        try:
                            await self.packet(ws, text)
                        except ConnectionClosed:
                            raise
                        except Exception as exc:
                            logging.getLogger(__name__).warning("Companion request failed: %s", type(exc).__name__)
                            await ws.send('{"error":"Action failed. Check the server status."}')
                finally:
                    sender.cancel()
                    await asyncio.gather(sender, return_exceptions=True)
            finally:
                self.clients.pop(ws, None)
                self.modern.discard(ws)
                self.downloads.stop(ws)
                await self.browser.disconnect(ws)
        except (ConnectionClosed, TimeoutError):
            pass


async def start(bridge):
    transport = Companion(bridge)
    PAIR_SOCKET.parent.mkdir(mode=0o700, exist_ok=True)
    directory = PAIR_SOCKET.parent.lstat()
    if directory.st_uid != os.getuid() or directory.st_mode & 0o077:
        raise PermissionError("Pairing requires a private socket directory")
    transport.server = await serve(
        transport.connect, os.getenv("PILOT_COMPANION_BIND", "127.0.0.1"), 8765,
        origins=[None], max_size=11 * 1024**2, max_queue=4, compression=None,
    )
    PAIR_SOCKET.unlink(missing_ok=True)
    transport.pairing = await asyncio.start_unix_server(transport.local_pairing, PAIR_SOCKET, limit=64)
    PAIR_SOCKET.chmod(0o600)
    if not bridge.cfg.android_only:
        bridge.app.add_handler(CommandHandler(["pair", "unpair", "toggle"], transport.command, filters.ChatType.PRIVATE), group=-1)
    transport.attach()
    try:
        await transport.browser.start()
    except Exception:
        logging.getLogger(__name__).exception("Live browser unavailable")
    return transport
