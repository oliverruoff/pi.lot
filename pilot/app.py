"""Connect the configured chat transports and skill inboxes to pi RPC."""

from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Any

from telegram import Bot, Update
from telegram.error import InvalidToken
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from .commands import MENU_COMMANDS, Commands
from .config import Config, load_config
from .contacts import Contacts
from .events import PiEvents
from .extension_ui import ExtensionUI
from .inbox import PromptInbox
from .models import WorkItem
from .outbox import TelegramOutbox
from .persistence import Persistence
from .pi_rpc import PiRPC
from .queue import PromptQueue
from .replies import Replies
from .restore_restart import watch_restore_requests
from .sessions import Sessions
from .workers import SessionWorkers

log = logging.getLogger(__name__)


class PilotApp:
    """One sequential queue, pi process and reply stream per live session."""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.main_user_id: int | None = None if cfg.android_only else cfg.main_user_id
        self.main_chat_id: int | None = None if cfg.android_only else cfg.main_chat_id

        self.commands = Commands(self)
        self.jobs = PromptQueue(self)
        self.session = Sessions(self)
        self.replies = Replies(self)
        self.events = PiEvents(self)
        self.ui = ExtensionUI(self)
        self.store = Persistence(self)
        self.inbox = PromptInbox(self)
        self.outbox = TelegramOutbox(self)
        self.pi = PiRPC(cfg.pi_command, cfg.pi_args, cfg.workdir, self.events.on_pi_event)
        self.app: Application | None = None

        self.workers = SessionWorkers(self)
        self.queue: asyncio.Queue[WorkItem | None] = asyncio.Queue()
        self.busy = False
        self.stop_requested = asyncio.Event()
        self.provider_error = ""
        self.retrying_limit = False
        self.typing_task: asyncio.Task[None] | None = None

        self.behavior_prompt = cfg.behavior_prompt
        self.behavior_file = Path(cfg.behavior_prompt_path or Path(cfg.workdir) / "BEHAVIOR.md")
        self.inject_behavior_next = True

        self.sessions: dict[int, str] = {}
        self.titles: dict[int, str] = {}
        self.active_session_no: int | None = None
        self.pending_ui: dict[str, Any] | None = None
        self.configuration_dialog = False

        # Automatically start a new session after configurable inactivity.
        # ``None`` disables the auto reset (PILOT_SESSION_TIMEOUT_MINUTES=-1).
        self.session_timeout_seconds: float | None = (
            None if cfg.session_timeout_minutes < 0 else cfg.session_timeout_minutes * 60.0
        )
        self.last_activity = time.monotonic()

        # All mutable files live below the configured persistent data folder.
        data_dir = Path(cfg.data_dir)
        self.auth_file = data_dir / "auth.json"
        self.contacts = None if cfg.android_only else Contacts(data_dir / "contacts.json")
        self.prompt_inbox_dir = data_dir / "prompt_inbox"
        self.telegram_file_outbox_dir = data_dir / "telegram_file_outbox"
        self.files_received_dir = data_dir / "files_received"

    @property
    def bot(self) -> Bot | None:
        return self.app.bot if self.app else None

    @property
    def delivery_ready(self) -> bool:
        if self.app is not None:
            return self.main_chat_id is not None
        return self.workers.app_only

    async def run(self) -> None:
        # pi's bundled tools need the resolved mode, including on legacy installs.
        os.environ["PILOT_ANDROID_ONLY"] = "1" if self.cfg.android_only else "0"
        if self.cfg.android_only:
            for key in ("TELEGRAM_BOT_TOKEN", "BOT_TOKEN", "PILOT_TELEGRAM_CONTACTS"):
                os.environ.pop(key, None)
        else:
            self.store.load_auth()
            os.environ["PILOT_TELEGRAM_CONTACTS"] = str(self.contacts.path)
        self.session.load()
        os.environ["PILOT_TELEGRAM_FILE_OUTBOX"] = str(self.telegram_file_outbox_dir)

        await self.pi.start()
        await self.session.remember_current()

        if not self.cfg.android_only:
            # Keep /stop reachable while another command is running.
            self.app = ApplicationBuilder().token(self.cfg.telegram_bot_token).concurrent_updates(True).build()
            self.app.add_handler(MessageHandler(filters.ALL, self.on_update))
            self.app.add_handler(CallbackQueryHandler(self.on_callback_query))
            try:
                await self.app.initialize()
            except InvalidToken:
                # The original exception can contain the bot token.
                raise RuntimeError("Invalid Telegram token. Run ./deploy.sh setup to replace it.") from None
            await self.app.start()

        if self.cfg.mode in ("android", "both"):
            try:
                from companion import start
            except ImportError as error:
                raise RuntimeError("Android requires the companion image. Run ./deploy.sh setup.") from error
            await start(self)

        # Restore the delivery channel before any queued job or file can be sent.
        self.workers.run(self)
        asyncio.create_task(self.inbox.prompt_inbox_watcher())
        asyncio.create_task(self.outbox.telegram_file_outbox_watcher())
        asyncio.create_task(self.session.session_timeout_watcher())
        asyncio.create_task(watch_restore_requests(self))

        if self.app:
            try:
                await self.app.bot.set_my_commands(MENU_COMMANDS + self.workers.extra_commands)
            except Exception:
                log.exception("failed to register Telegram command suggestions")
            await self.app.updater.start_polling()  # type: ignore[union-attr]

        await self._announce_start()
        # deploy.sh waits for this line even when LOG_LEVEL suppresses info messages.
        print(f"pi.lot ready ({self.cfg.mode})", flush=True)
        await asyncio.Event().wait()

    async def _announce_start(self) -> None:
        if self.workers.app_only:
            self.workers.publish(self, "startup", "pi.lot started")
        elif self.main_chat_id is not None:
            await self.app.bot.send_message(
                self.main_chat_id,
                self.session.message("pi.lot started.", self.active_session_no),
            )

    async def on_update(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        # A prompt sent immediately after /async belongs to the new worker.
        async with self.workers.switching:
            worker = self.workers.active
        await worker._handle_update(update, context)

    async def _handle_update(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.effective_user or not update.effective_chat:
            return

        user_id = update.effective_user.id
        chat_id = update.effective_chat.id

        msg = update.effective_message
        text = ((msg.text or msg.caption) if msg else None) or ""
        command, _, argument = text.partition(" ")
        command = command.split("@", 1)[0]

        if update.effective_chat.type != "private":
            return

        if command == "/start" and argument:
            try:
                if self.main_user_id is None or user_id == self.main_user_id:
                    raise ValueError("Invitations are for recipients, not the main user.")
                name = self.contacts.accept(argument.strip(), chat_id)
            except ValueError as error:
                await context.bot.send_message(
                    chat_id, self.session.message(str(error)) if user_id == self.main_user_id else str(error)
                )
                return
            await context.bot.send_message(
                chat_id, "Registered! You can now receive messages. Use /stop to unsubscribe."
            )
            await self.replies.send(context.bot, f"{name} is now registered.")
            return

        if self.main_user_id is None:
            self.main_user_id = user_id
            self.main_chat_id = chat_id
            self.store.save_auth()
            await context.bot.send_message(
                chat_id,
                self.session.message(
                    "pi.lot started. You are now the authorized user.",
                    self.active_session_no,
                ),
            )
            return

        if user_id != self.main_user_id:
            if command == "/stop":
                self.contacts.unsubscribe(chat_id)
                await context.bot.send_message(chat_id, "Unsubscribed. You will no longer receive messages.")
                return
            await context.bot.send_message(
                chat_id,
                "This bot only accepts instructions from its main user. Recipients can use /stop to unsubscribe.",
            )
            return

        # Any message from the authorized user counts as chat activity.
        self.last_activity = time.monotonic()

        # Handle file downloads first.
        received_file = await self._download_incoming_file(msg, context) if msg else None
        if received_file:
            await self.jobs.enqueue_file(msg, context, received_file)
            return

        if not text:
            await self.replies.send(context.bot, "Only text messages and file attachments are supported.")
            return

        # Rescue commands must preempt extension UI prompts.
        if text.startswith("/") and await self.commands.handle(text, context):
            return

        if self.pending_ui:
            await self.ui.answer(text, context)
            return

        await self.jobs.enqueue_text(text, context)

    async def start_fresh_session(self) -> None:
        await self.pi.start()
        await self.pi.new_session()
        if not await self.session.remember_current():
            raise RuntimeError("pi did not return a session file")

    def parallel_worker(self) -> PilotApp:
        # Only the original app polls Telegram and watches the inboxes.
        worker = PilotApp(self.cfg)
        worker.app = self.app
        worker.main_chat_id, worker.main_user_id = self.main_chat_id, self.main_user_id
        worker.workers = self.workers
        worker.sessions, worker.titles = self.sessions, self.titles
        worker.contacts = self.contacts
        return worker

    async def start_parallel(self, prompt: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        worker = self.parallel_worker()
        try:
            await self.workers.start(worker, prompt)
        except Exception as error:
            await self.replies.send(context.bot, f"Could not start session: {error}")
            return
        if not prompt:
            await worker.replies.send(context.bot, "Started a new pi session.")

    async def on_callback_query(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle a button press from a help or extension keyboard."""
        query = update.callback_query
        if query is None:
            return
        await query.answer()
        if not update.effective_user or update.effective_user.id != self.main_user_id:
            return

        data = (query.data or "").strip()
        if data.startswith("ui:"):
            for worker in self.workers.live:
                if worker.pending_ui and data.startswith(f"ui:{worker.pending_ui.get('id')}:"):
                    await worker.ui.answer_callback(update, context, data)
                    break
            return
        if not data.startswith("cmd:"):
            return
        cmd = "/" + data[4:].strip()

        # Hide the buttons after a click so they don't linger forever.
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            log.debug("could not clear help keyboard", exc_info=True)

        # Reuse the existing slash-command dispatcher. A trailing space mimics
        # the message-format used by MessageHandler updates.
        await self.workers.active.commands.handle(cmd + " ", context)

    async def _download_incoming_file(self, msg: Any, context: ContextTypes.DEFAULT_TYPE) -> str | None:
        attachment = msg.document or (msg.photo[-1] if msg.photo else None) or msg.effective_attachment
        if isinstance(attachment, (list, tuple)):
            attachment = attachment[-1] if attachment else None

        if not attachment or not getattr(attachment, "file_id", None):
            return None

        name = (
            getattr(attachment, "file_name", None)
            or f"telegram-photo-{getattr(attachment, 'file_unique_id', uuid.uuid4().hex)}.jpg"
        )
        safe = "".join(c if c.isalnum() or c in ".-_" else "_" for c in name).strip("._") or "telegram-file"
        dest = self.files_received_dir / f"{uuid.uuid4().hex}-{safe}"
        self.files_received_dir.mkdir(parents=True, exist_ok=True)

        tg_file = await context.bot.get_file(attachment.file_id)
        await tg_file.download_to_drive(custom_path=str(dest))
        self.workers.share_file(self, attachment.file_id, safe, outgoing=True,
                                size=getattr(attachment, "file_size", None), caption=msg.caption or "")
        return str(dest)


def main() -> None:
    cfg = load_config()
    logging.basicConfig(
        level=getattr(logging, cfg.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # httpx INFO logs include full Telegram Bot API URLs, which contain the bot
    # token. Keep them out of container logs.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(PilotApp(cfg).run())
