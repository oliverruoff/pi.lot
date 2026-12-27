from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

from telegram import (
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.ext import (
    ContextTypes,
)

from .assistant_messages import (
    strip_thinking_blocks,
)

if TYPE_CHECKING:
    from .app import PilotApp


def _option_label(option: Any) -> str:
    """Return the human-readable label from a pi extension UI option."""
    if isinstance(option, dict):
        option = option.get("label", option)
    return str(option)


log = logging.getLogger(__name__)


class ExtensionUI:
    def __init__(self, bridge: PilotApp) -> None:
        self.bridge = bridge

    async def handle_request(self, event: dict[str, Any]) -> None:
        if not self.bridge.main_chat_id or not self.bridge.app:
            return

        method = event.get("method")
        if method in {"notify", "setStatus", "setWidget", "setTitle", "set_editor_text"}:
            msg = event.get("message") or event.get("title") or event.get("statusText")
            if msg:
                markup = None
                # pi.lot's device-code notification: Open <url> / Code: <code>.
                lines = str(msg).splitlines()
                if (
                    method == "notify"
                    and len(lines) >= 2
                    and lines[0].startswith("Open ")
                    and lines[1].startswith("Code: ")
                ):
                    code = lines[1].removeprefix("Code: ").strip()
                    if 1 <= len(code) <= 256:
                        markup = InlineKeyboardMarkup(
                            [
                                [
                                    InlineKeyboardButton("Code kopieren", copy_text=CopyTextButton(code)),
                                ]
                            ]
                        )
                await self.bridge.replies.send(self.bridge.app.bot, str(msg), reply_markup=markup, mirror=False)
                self.bridge.workers.publish(self.bridge, "notification", str(msg))
            return

        await self.cancel()
        await self._pause_for_ui()
        if method == "select":
            event = {**event, "options": [_option_label(option) for option in event.get("options") or []]}
        await self.send_question(event)
        self.bridge.pending_ui = event
        self.bridge.workers.publish(self.bridge, "question", "")

    async def send_question(self, event: dict[str, Any]) -> None:
        """Also used when switching a pending app question back to Telegram."""
        method = event.get("method")
        if method == "select":
            opts = event["options"]
            body = "\n".join(f"{i + 1}. {o}" for i, o in enumerate(opts))
            prompt = str(event.get("title") or "Select an option")
            markup = None
            if 1 <= len(opts) <= 8:
                markup = InlineKeyboardMarkup(
                    [
                        [InlineKeyboardButton(str(option), callback_data=f"ui:{event.get('id')}:{i}")]
                        for i, option in enumerate(opts)
                    ]
                )
            elif body:
                prompt = f"{prompt}:\n{body}"
        elif method == "confirm":
            prompt = f"{event.get('title', 'Confirm')}\n{event.get('message', '')}\nReply yes or no."
            markup = None
        else:
            prompt = event.get("title") or f"pi requests {method} input"
            markup = None

        message = await self.bridge.replies.send(self.bridge.app.bot, prompt, reply_markup=markup, mirror=False)
        event["message_id"] = message.message_id if message else None

    async def _pause_for_ui(self) -> None:
        """Preserve completed text and stop transient output for a UI question."""
        if self.bridge.typing_task:
            self.bridge.typing_task.cancel()
            self.bridge.typing_task = None

        if self.bridge.replies.current_reply and self.bridge.app:
            answer = strip_thinking_blocks(self.bridge.replies.current_text.strip())
            if answer:
                # A model may provide a useful answer and then call ask_user for
                # an optional follow-up. Finalize that answer before rendering
                # the question so the question does not replace its context.
                await self.bridge.replies.send_final_reply(answer)
            else:
                await self.bridge.replies.clear_progress()
        self.bridge.replies.current_reply = None
        self.bridge.replies.reset()

    async def resume(self) -> None:
        """Start a fresh reply below the user's UI answer."""
        if self.bridge.configuration_dialog:
            return
        if not self.bridge.main_chat_id or not self.bridge.app:
            return
        await self.bridge.replies.begin()
        self.bridge.typing_task = asyncio.create_task(self.bridge.replies.typing_loop())

    async def answer(self, text: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        event = await self._take_pending_ui()
        method = event.get("method")

        data: dict[str, Any] = {"id": event.get("id")}
        lowered = text.strip().lower()

        if lowered in {"/cancel", "cancel"}:
            data["cancelled"] = True
        elif method == "confirm":
            data["confirmed"] = lowered in {"y", "yes", "true", "1", "ok"}
        elif method == "select":
            opts = event.get("options") or []
            value = text.strip()
            if value.isdigit() and 1 <= int(value) <= len(opts):
                value = opts[int(value) - 1]
            data["value"] = value
        else:
            data["value"] = text

        await self._submit(event, data)

    async def _submit(self, event: dict[str, Any], data: dict[str, Any], *, echo: bool = False) -> None:
        # A configuration command may finish during either Telegram or pi I/O.
        private = self.bridge.configuration_dialog
        await self._clear_ui_keyboard(event)
        if echo:
            await self.bridge.replies.send(self.bridge.app.bot, data["value"], mirror=False)
        if not private:
            await self.resume()
        await self.bridge.pi.extension_ui_response(data)
        if private or data.get("cancelled"):
            return
        if event.get("method") == "confirm":
            label = "Ja" if data["confirmed"] else "Nein"
        elif event.get("method") == "select" and data.get("value") in (event.get("options") or []):
            label = data["value"]
        else:
            return
        prompt = "\n".join(str(s) for s in (event.get("title"), event.get("message")) if s)
        self.bridge.workers.publish(self.bridge, "useranswer", label, detail=prompt)

    async def answer_callback(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
        callback_data: str,
    ) -> None:
        """Resolve a pending select request from an inline button."""
        if not update.effective_user or update.effective_user.id != self.bridge.main_user_id:
            return

        parts = callback_data.split(":", 2)
        event = self.bridge.pending_ui
        if len(parts) != 3 or not event or parts[1] != str(event.get("id")):
            return

        options = event.get("options") or []
        try:
            value = options[int(parts[2])]
        except (ValueError, IndexError):
            return

        event = await self._take_pending_ui()
        await self._submit(event, {"id": event.get("id"), "value": value}, echo=True)

    async def _take_pending_ui(self) -> dict[str, Any]:
        event = self.bridge.pending_ui or {}
        self.bridge.pending_ui = None
        self.bridge.workers.publish(self.bridge, "question", "")
        return event

    async def cancel(self) -> bool:
        if not self.bridge.pending_ui:
            return False
        event = await self._take_pending_ui()
        await self._clear_ui_keyboard(event)
        await self.bridge.pi.extension_ui_response({"id": event.get("id"), "cancelled": True})
        return True

    async def _clear_ui_keyboard(self, event: dict[str, Any]) -> None:
        message_id = event.get("message_id")
        if not message_id or not self.bridge.main_chat_id or not self.bridge.app:
            return
        try:
            await self.bridge.app.bot.edit_message_reply_markup(
                chat_id=self.bridge.main_chat_id,
                message_id=message_id,
                reply_markup=None,
            )
        except Exception:
            log.debug("could not clear extension keyboard", exc_info=True)
