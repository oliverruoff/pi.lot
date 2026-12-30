from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .app import PilotApp

_FILE_OUTBOX_INTERVAL = 1.0

log = logging.getLogger(__name__)


class TelegramOutbox:
    def __init__(self, bridge: PilotApp) -> None:
        self.bridge = bridge

    async def telegram_file_outbox_watcher(self) -> None:
        self.bridge.telegram_file_outbox_dir.mkdir(parents=True, exist_ok=True)
        while True:
            try:
                await self.bridge.workers.active.outbox.process()
            except Exception:
                log.exception("telegram file outbox watcher failed")
            await asyncio.sleep(_FILE_OUTBOX_INTERVAL)

    async def process(self) -> None:
        for path in sorted(self.bridge.telegram_file_outbox_dir.glob("*.json")):
            if not self.bridge.delivery_ready:
                break
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                chat_id = self.bridge.main_chat_id
                if "recipient" in data:
                    if self.bridge.cfg.android_only:
                        raise ValueError("Telegram contacts are disabled.")
                    chat_id = self.bridge.contacts.chat_id(str(data["recipient"]))
                    # Do not redirect queued messages if a contact name is reused.
                    if chat_id != data["chat_id"]:
                        raise ValueError("Contact registration changed; message was not sent.")
                    if "path" not in data:
                        await self.bridge.bot.send_message(chat_id, data["text"])
                        path.unlink(missing_ok=True)
                        continue
                file_path = Path(str(data.get("path") or ""))
                if not file_path.is_file():
                    raise ValueError(f"not a file: {file_path}")

                caption = str(data.get("caption") or "")[:1024] or None
                if "recipient" not in data:
                    session = data.get("session")
                    no = next((n for n, p in self.bridge.sessions.items() if p == session), None)
                    if self.bridge.workers.app_only:
                        await self.bridge.workers.app_file(self.bridge, file_path, no, caption)
                        path.unlink(missing_ok=True)
                        continue
                    caption = self.bridge.session.message(caption or "", no).rstrip()[:1024] or None
                with file_path.open("rb") as f:
                    sent = await self.bridge.bot.send_document(
                        chat_id,
                        document=f,
                        filename=file_path.name,
                        caption=caption,
                    )
                if "recipient" not in data and getattr(sent, "document", None):
                    self.bridge.workers.share_file(self.bridge, sent.document.file_id, file_path.name, session=no,
                                                   size=getattr(sent.document, "file_size", None))
                path.unlink(missing_ok=True)
            except Exception as e:
                log.exception("failed to send Telegram request %s", path)
                try:
                    path.rename(path.with_suffix(".error"))
                except Exception:
                    pass
                if self.bridge.delivery_ready:
                    await self.bridge.replies.send(self.bridge.bot, f"File delivery error: {e}")
