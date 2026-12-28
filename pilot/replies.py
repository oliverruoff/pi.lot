from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from telegram.constants import ChatAction, ParseMode
from telegram.error import BadRequest, NetworkError, RetryAfter, TimedOut

from .assistant_messages import (
    strip_thinking_blocks,
)
from .models import ReplyHandle
from .telegram_format import chunks, escape_markdown_v2, format_for_telegram

if TYPE_CHECKING:
    from .app import PilotApp

# Seconds between typing indicator updates.
_TYPING_INTERVAL = 4.0

# Minimum seconds between Telegram message edits.
_MIN_UPDATE_INTERVAL = 1.0


log = logging.getLogger(__name__)


def _retry_seconds(error: RetryAfter) -> float:
    delay = error.retry_after
    return delay.total_seconds() if isinstance(delay, timedelta) else float(delay)


class Replies:
    def __init__(self, bridge: PilotApp) -> None:
        self.bridge = bridge
        self.current_reply: ReplyHandle | None = None
        self.reset()

    def reset(self) -> None:
        self.last_preview = 0.0
        self.last_preview_value = None
        self.current_text = ""
        self.current_thinking = ""
        self.current_status = ""

    async def send_typing_action(self) -> None:
        if self.bridge.main_chat_id and self.bridge.app and not self.bridge.workers.app_only:
            try:
                await self.bridge.app.bot.send_chat_action(self.bridge.main_chat_id, ChatAction.TYPING)
            except Exception:
                log.debug("failed to send typing action", exc_info=True)

    async def typing_loop(self) -> None:
        try:
            while True:
                await self.send_typing_action()
                await asyncio.sleep(_TYPING_INTERVAL)
        except asyncio.CancelledError:
            pass

    async def refresh(self, force: bool = False) -> None:
        if self.bridge.workers.observer and self.current_reply:
            now = asyncio.get_running_loop().time()
            if force or now - self.last_preview >= .07:
                self.last_preview = now
                text = strip_thinking_blocks(self.current_text)
                if text.lstrip().startswith("<think>"):
                    text = ""
                # Only use the progress pi exposes in the existing Telegram view.
                status = self.current_status if self.current_status not in ("Thinking…", "Agent started…") else ""
                preview = text or self.current_thinking[-3000:]
                if status and status != preview:
                    preview = f"{preview}\n\n{status}" if preview else status
                phase = "writing" if text else "thinking"
                if (phase, preview) != self.last_preview_value:
                    self.last_preview_value = (phase, preview)
                    self.bridge.workers.publish(self.bridge, phase, preview)
        await self.update_reply(self._compose_display(), force=force)

    def _compose_display(self) -> str:
        body = strip_thinking_blocks(self.current_text.strip())
        if not body:
            body = "Thinking…"
            if self.current_thinking:
                body += "\n\n" + self.current_thinking[-3000:]
        if self.current_status and self.current_status.strip() != body.strip():
            body += "\n\n" + self.current_status
        return body

    def _is_markdown_v2(self) -> bool:
        return self.bridge.cfg.telegram_parse_mode.lower() == "markdownv2"

    def _format_parts(self, text: str) -> tuple[list[str], ParseMode | None]:
        markdown = self._is_markdown_v2()
        parts = self._reply_parts(text, markdown)
        parse_mode = ParseMode.MARKDOWN_V2 if markdown else None
        return parts, parse_mode

    async def begin(self) -> None:
        # A reply still streams to the app without a Telegram placeholder.
        msg = await self.send(self.bridge.bot, "Thinking…")
        self.current_reply = ReplyHandle(self.bridge.main_chat_id, msg.message_id if msg else None)
        if msg and self.bridge.workers.app_only:
            await self.clear_progress()

    async def send_final_reply(self, text: str) -> None:
        if self.bridge.workers.observer:
            self.bridge.workers.publish(self.bridge, "assistant", strip_thinking_blocks(text))
        if not self.current_reply or not self.bridge.app:
            return
        if self.bridge.workers.app_only:
            await self.clear_progress()
            return

        parts, parse_mode = self._format_parts(text)
        bot = self.bridge.app.bot
        sent_message_ids: list[int] = []

        async def send() -> None:
            for part in parts:
                if self.bridge.workers.app_only:
                    return
                message = await bot.send_message(
                    self.current_reply.chat_id,
                    part or " ",
                    parse_mode=parse_mode,
                    disable_notification=False,
                )
                sent_message_ids.append(message.message_id)

        success = await self._send_with_retry(send, is_final=True, final_text=text)
        if not success:
            return

        log.info("telegram final sent: chat_id=%s message_ids=%s", self.current_reply.chat_id, sent_message_ids)
        await self.clear_progress()

    async def clear_progress(self) -> None:
        reply = self.current_reply
        if not reply or not self.bridge.app:
            return
        ids = [reply.main_message_id, *reply.extra_message_ids]
        reply.main_message_id = None
        reply.extra_message_ids.clear()
        for mid in ids:
            if mid is None:
                continue
            try:
                await self.bridge.app.bot.delete_message(reply.chat_id, mid)
            except Exception:
                pass

    async def update_reply(self, text: str, force: bool = False) -> None:
        if (not self.current_reply or not self.bridge.app or self.bridge.workers.app_only
                or self.current_reply.main_message_id is None):
            return

        now = asyncio.get_running_loop().time()
        if not force and now - self.current_reply.last_update < _MIN_UPDATE_INTERVAL:
            return
        if text == self.current_reply.last_text and not force:
            return

        self.current_reply.last_text = text
        self.current_reply.last_update = now

        parts, parse_mode = self._format_parts(text)
        bot = self.bridge.app.bot

        async def _edit() -> None:
            if self.bridge.workers.app_only or self.current_reply.main_message_id is None:
                return
            await bot.edit_message_text(
                chat_id=self.current_reply.chat_id,
                message_id=self.current_reply.main_message_id,
                text=parts[0] or " ",
                parse_mode=parse_mode,
            )
            # Replace extra split messages.
            for mid in self.current_reply.extra_message_ids:
                try:
                    await bot.delete_message(self.current_reply.chat_id, mid)
                except Exception:
                    pass
            self.current_reply.extra_message_ids.clear()
            for part in parts[1:]:
                if self.bridge.workers.app_only or self.current_reply.main_message_id is None:
                    return
                m = await bot.send_message(self.current_reply.chat_id, part, parse_mode=parse_mode)
                self.current_reply.extra_message_ids.append(m.message_id)
                if self.current_reply.main_message_id is None:
                    await self.clear_progress()
                    return

        await self._send_with_retry(_edit, is_final=False)

    async def _send_with_retry(self, sender: Any, is_final: bool, final_text: str | None = None) -> bool:
        """Run a Telegram sender coroutine with retry logic. Returns True on success."""
        bot = self.bridge.app.bot if self.bridge.app else None
        if bot is None:
            return False

        try:
            try:
                await sender()
            except RetryAfter as e:
                if self.bridge.workers.app_only:
                    return False
                await asyncio.sleep(_retry_seconds(e))
                await sender()
            return True
        except BadRequest as e:
            if is_final:
                log.warning("telegram final markdown send failed; retrying plain text: %s", e)
                return await self._send_final_plain_text(final_text or self.current_reply.last_text)
            log.warning("telegram update failed: %s", e)
        except (NetworkError, TimedOut) as e:
            if is_final:
                log.warning("telegram final send failed; retrying once: %s", e)
                try:
                    await sender()
                    return True
                except Exception:
                    log.exception("telegram final send retry failed; keeping thinking message")
                    return False
            log.warning("telegram update failed: %s", e)
        except Exception:
            if is_final:
                log.exception("telegram final send failed; keeping thinking message")
            else:
                log.exception("telegram update failed")
        return False

    async def _send_final_plain_text(self, text: str) -> bool:
        if not self.current_reply or not self.bridge.app:
            return False

        parts = self._reply_parts(text, False)
        bot = self.bridge.app.bot

        try:
            for part in parts:
                if self.bridge.workers.app_only:
                    break
                try:
                    await bot.send_message(self.current_reply.chat_id, part or " ", disable_notification=False)
                except RetryAfter as retry:
                    if self.bridge.workers.app_only:
                        break
                    await asyncio.sleep(_retry_seconds(retry))
                    if self.bridge.workers.app_only:
                        break
                    await bot.send_message(self.current_reply.chat_id, part or " ", disable_notification=False)
            return True
        except Exception:
            log.exception("telegram final plain-text send failed; keeping thinking message")
            return False

    async def send(self, bot: Any, text: str, *, mirror: bool = True, **kwargs: Any) -> Any:
        if mirror and text != "Thinking…":
            self.bridge.workers.publish(self.bridge, "notice", text)
        if self.bridge.workers.app_only:
            return None
        header = self.bridge.session.message("")
        for part in chunks(text, 4096 - len(header)):
            if self.bridge.workers.app_only:
                return None
            message = await bot.send_message(self.bridge.main_chat_id, header + part, **kwargs)
        return message

    def _reply_parts(self, text: str, markdown: bool) -> list[str]:
        header = self.bridge.session.message("")
        if markdown:
            header = escape_markdown_v2(header)
        parts = format_for_telegram(text, markdown_v2=markdown, limit=4096 - len(header))
        return [header + part for part in parts]
