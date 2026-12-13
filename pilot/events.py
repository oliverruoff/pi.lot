from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from .assistant_messages import (
    extract_error,
    extract_text,
    extract_thinking,
)

if TYPE_CHECKING:
    from .app import PilotApp


log = logging.getLogger(__name__)


class PiEvents:
    def __init__(self, bridge: PilotApp) -> None:
        self.bridge = bridge
        self.replies = bridge.replies

    async def on_pi_event(self, event: dict[str, Any]) -> None:
        typ = event.get("type")

        if self.bridge.retrying_limit and not self.bridge.stop_requested.is_set():
            delta = event.get("assistantMessageEvent") or {}
            if typ == "tool_execution_start" or (delta.get("type") == "text_delta" and delta.get("delta")):
                await self.bridge.jobs.finish_limit_wait()
                await self.bridge.ui.resume()

        if typ == "message_update":
            await self._handle_message_update(event)
        elif typ == "message_end":
            await self._handle_message_end(event)
        elif typ == "agent_end":
            await self._handle_agent_end(event)
        elif typ == "agent_start":
            await self._handle_agent_start()
        elif typ == "turn_start":
            await self._handle_turn_start()
        elif typ == "tool_execution_start":
            await self._handle_tool_execution_start(event)
        elif typ == "tool_execution_end":
            await self._handle_tool_execution_end(event)
        elif typ == "auto_retry_start":
            await self._handle_auto_retry_start(event)
        elif typ == "auto_retry_end":
            await self._handle_auto_retry_end(event)
        elif typ == "queue_update":
            await self._handle_queue_update(event)
        elif typ == "extension_ui_request":
            await self.bridge.ui.handle_request(event)
        elif typ in {"extension_error", "compaction_end"}:
            log.info("pi event: %s", event)

    async def _handle_message_update(self, event: dict[str, Any]) -> None:
        delta = event.get("assistantMessageEvent") or {}
        dtyp = delta.get("type")

        if dtyp == "text_delta":
            self.replies.current_text += delta.get("delta", "")
        elif dtyp == "thinking_delta":
            self.replies.current_thinking += delta.get("delta", "")
        elif dtyp == "error":
            session_path = self.bridge.session.active_path()
            err = extract_error(delta.get("error"), session_path) or str(delta.get("reason") or "error")
            self.bridge.provider_error = err
            self.replies.current_text = f"Error: {err}"

        await self.replies.refresh()

    async def _handle_message_end(self, event: dict[str, Any]) -> None:
        self._capture_message(event.get("message"))
        await self.replies.refresh(force=True)

    async def _handle_agent_end(self, event: dict[str, Any]) -> None:
        for message in event.get("messages") or []:
            self._capture_message(message)
        await self.replies.refresh(force=True)

    async def _handle_agent_start(self) -> None:
        self.bridge.provider_error = ""
        self.replies.current_status = "Agent started…"
        await self.replies.refresh(force=True)

    async def _handle_turn_start(self) -> None:
        self.replies.current_status = "Thinking…"
        await self.replies.refresh()

    async def _handle_tool_execution_start(self, event: dict[str, Any]) -> None:
        self.replies.current_status = f"Running tool: {event.get('toolName')}…"
        await self.replies.refresh()

    async def _handle_tool_execution_end(self, event: dict[str, Any]) -> None:
        self.replies.current_status = f"Finished tool: {event.get('toolName')}"
        await self.replies.refresh()

    async def _handle_auto_retry_start(self, event: dict[str, Any]) -> None:
        self.replies.current_text = ""
        self.replies.current_thinking = ""
        attempt = event.get("attempt")
        max_attempts = event.get("maxAttempts")
        delay_ms = event.get("delayMs") or 0
        seconds = max(1, round(float(delay_ms) / 1000))
        err = str(event.get("errorMessage") or "provider error")
        self.replies.current_status = (
            f"Provider error; retrying {attempt}/{max_attempts} in {seconds}s…\n{err[-1200:]}"
        )
        await self.replies.refresh(force=True)

    async def _handle_auto_retry_end(self, event: dict[str, Any]) -> None:
        if event.get("success") is False:
            self.bridge.provider_error = (
                event.get("finalError") or self.bridge.provider_error or "provider retry failed"
            )
            self.replies.current_text = f"Error: {self.bridge.provider_error}"
            self.replies.current_status = ""
            await self.replies.refresh(force=True)
        else:
            self.replies.current_status = "Retry succeeded; continuing…"
            await self.replies.refresh(force=True)

    async def _handle_queue_update(self, event: dict[str, Any]) -> None:
        steering = len(event.get("steering") or [])
        follow_up = len(event.get("followUp") or [])
        if steering or follow_up:
            self.replies.current_status = f"Queued in pi: {steering} steering, {follow_up} follow-up"
            await self.replies.refresh()

    def _capture_message(self, message: Any) -> None:
        if not isinstance(message, dict) or message.get("role") != "assistant":
            return

        session_path = self.bridge.session.active_path()
        text = extract_text(message)
        thinking = extract_thinking(message)
        error = extract_error(message, session_path)
        self.bridge.provider_error = error

        if thinking and not self.replies.current_thinking:
            self.replies.current_thinking = thinking
        if error:
            self.replies.current_text = f"Error: {error}"
            self.replies.current_status = ""
        elif text:
            self.replies.current_text = text
            self.replies.current_status = ""
