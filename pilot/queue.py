from __future__ import annotations

import asyncio
import logging
import secrets
import time
from typing import TYPE_CHECKING, Any

from telegram.ext import ContextTypes

from .commands import EXTENSION_COMMANDS
from .models import ReplyHandle, WorkItem
from .session_info import shorten_title
from .usage_limits import is_usage_limit, seconds_to_retry

if TYPE_CHECKING:
    from .app import PilotApp

# How long to wait for pi abort/responsiveness check before restart.
_ABORT_TIMEOUT = 2.0

log = logging.getLogger(__name__)


class PromptQueue:
    def __init__(self, bridge: PilotApp) -> None:
        self.bridge = bridge

    async def enqueue_file(self, msg: Any, context: ContextTypes.DEFAULT_TYPE, received_file: str) -> None:
        prompt_text = msg.caption or "User sent a Telegram file."
        item = WorkItem(f"{prompt_text}\n\nReceived Telegram file saved at: {received_file}", attachment=True)
        await self.enqueue(item, context, confirmation=f"Downloaded file to {received_file}")

    async def enqueue_text(self, text: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.enqueue(WorkItem(text), context)

    def put(self, item: WorkItem) -> None:
        """Publish a waiting prompt before the worker gets a chance to start it."""
        bridge = self.bridge
        waiting = bridge.busy or not bridge.queue.empty()
        bridge.queue.put_nowait(item)
        if not waiting:
            return
        if (item.manual and not item.attachment and not item.cronjob_id
                and not item.command and not item.prompt.lstrip().startswith("/")):
            item.queue_id = secrets.token_hex(12)
        bridge.workers.publish(
            bridge, "waiting", str(bridge.queue.qsize()),
            queue_id=item.queue_id, detail=item.prompt if item.queue_id else "",
        )

    async def enqueue(
        self,
        item: WorkItem,
        context: ContextTypes.DEFAULT_TYPE,
        *,
        confirmation: str = "",
    ) -> None:
        """Queue work and tell the user when it waits behind another item."""
        was_busy = self.bridge.busy
        self.put(item)
        await self.bridge.replies.send_typing_action()
        if confirmation:
            await self.bridge.replies.send(context.bot, confirmation, mirror=False)
        pending = self.bridge.queue.qsize()
        if was_busy and pending:
            await self.bridge.replies.send(context.bot, f"Queued ({pending} pending).", mirror=False)

    async def enqueue_command(self, command: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.enqueue(WorkItem("", command=command), context)

    async def stop(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        self.bridge.stop_requested.set()
        cleared = self._clear_queue()
        await self.bridge.ui.cancel()
        restarted = await self.abort_or_restart()

        self.bridge.replies.reset()
        self.bridge.replies.current_text = "Stopped."
        await self.bridge.replies.update_reply("Stopped.", force=True)

        suffix = f" Cleared {cleared} queued prompt(s)." if cleared else ""
        restart_note = " pi was unresponsive and was restarted." if restarted else ""
        await self.bridge.replies.send(context.bot, f"Stopped.{suffix}{restart_note}")

    async def abort_or_restart(self) -> bool:
        """Abort the current run. Return True if pi had to be restarted."""
        try:
            await self.bridge.pi.abort(timeout=_ABORT_TIMEOUT)
            await asyncio.wait_for(self.bridge.pi.get_state(), timeout=_ABORT_TIMEOUT)
            return False
        except Exception:
            log.exception("pi abort/responsiveness check failed; restarting pi RPC")
            await self.bridge.pi.restart()
            await self.bridge.session.remember_current()
            return True

    def _clear_queue(self) -> int:
        cleared = 0
        cancelled = []
        while True:
            try:
                item = self.bridge.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            else:
                if item and item.queue_id:
                    cancelled.append(item.queue_id)
                self.bridge.queue.task_done()
                cleared += 1
        if cancelled:
            self.bridge.workers.publish(self.bridge, "waiting", "0", cancelled=cancelled)
        return cleared

    async def worker(self) -> None:
        """Process prompts and local commands one at a time, in queue order."""
        while self.bridge.workers.active is self.bridge or not self.bridge.queue.empty():
            item = await self.bridge.queue.get()
            if item is None:
                self.bridge.queue.task_done()
                continue
            self.bridge.busy = True
            self.bridge.stop_requested.clear()
            self.bridge.typing_task = asyncio.create_task(self.bridge.replies.typing_loop())

            self.bridge.replies.reset()
            try:
                await self._process_work_item(item)
            except Exception as e:
                log.exception("prompt failed")
                error = "Prompt failed." if self.bridge.workers.app_only else "Prompt failed. Check Telegram for details."
                self.bridge.workers.publish(self.bridge, "assistant", error)
                if item.cronjob_id:
                    self.bridge.inbox.mark_status(item.cronjob_id, f"error: {e}")
                await self.bridge.replies.update_reply(f"Error: {e}", force=True)
            finally:
                if self.bridge.typing_task:
                    self.bridge.typing_task.cancel()
                    self.bridge.typing_task = None
                self.bridge.replies.current_reply = None
                self.bridge.retrying_limit = False
                self.bridge.busy = False
                # The bot's own answer counts as activity too, so the idle
                # timer only runs after the full exchange has settled.
                self.bridge.last_activity = time.monotonic()
                self.bridge.queue.task_done()

    async def _process_work_item(self, item: WorkItem) -> None:
        if item.command in EXTENSION_COMMANDS or (item.command and item.invocation):
            self.bridge.configuration_dialog = True
            try:
                await self.bridge.pi.prompt_and_wait(item.invocation or f"{item.command} {item.prompt}".rstrip(), timeout=None)
            finally:
                self.bridge.configuration_dialog = False
                await self.bridge.ui.cancel()
        elif item.command == "/new":
            await self.bridge.session.new_session()
            self.bridge.workers.publish(self.bridge, "sessions", "Started a new pi session.")
        elif item.command == "/session":
            await self.bridge.session.switch_to(item.session_no)
            self.bridge.workers.publish(self.bridge, "sessions", "")
        else:
            await self._do_prompt(item)

    async def _do_prompt(self, item: WorkItem) -> None:
        if item.cronjob_id:
            await self.bridge.start_fresh_session()

        if (
            self.bridge.active_session_no
            and (item.cronjob_id or self.bridge.inject_behavior_next)
            and not self.bridge.session.has_messages()
        ):
            first = item.prompt.strip().partition("\n")[0]
            self.bridge.titles[self.bridge.active_session_no] = shorten_title(first)
        if item.attachment:
            # The file card already contains the caption. Only pi needs the local path.
            self.bridge.workers.publish(self.bridge, "draft", "")
        else:
            self.bridge.workers.publish(self.bridge, "user", item.cronjob_notice or item.prompt, queue_id=item.queue_id)
        prompt = self._build_prompt(item)

        if self.bridge.delivery_ready:
            if item.cronjob_notice:
                try:
                    await self.bridge.replies.send(self.bridge.bot, item.cronjob_notice, mirror=False)
                except Exception:
                    log.exception("Failed to send cronjob notice")
            await self.bridge.replies.begin()

        if item.manual and not item.cronjob_id:
            await self._run_manual_prompt(prompt)
            if self.bridge.stop_requested.is_set():
                self.bridge.workers.publish(self.bridge, "assistant", "Stopped.")
                return
        else:
            await self.bridge.pi.prompt_and_wait(prompt, streaming_behavior="followUp")
        await self.bridge.session.remember_current()

        final = (
            self.bridge.replies.current_text.strip()
            or "No assistant output was returned."
        )
        await self.bridge.replies.send_final_reply(final)

        if item.cronjob_id:
            self.bridge.inbox.mark_status(item.cronjob_id, "success")

    async def _run_manual_prompt(self, prompt: str) -> None:
        while not self.bridge.stop_requested.is_set():
            self.bridge.provider_error = ""
            try:
                await self.bridge.pi.prompt_and_wait(prompt, streaming_behavior="followUp")
            except RuntimeError as error:
                # RPC rejected the prompt before accepting it. Retry the original.
                self.bridge.provider_error = str(error)
                if self.bridge.provider_error.startswith(("No API key found for ", "No model selected.")):
                    # pi's terminal /login instructions don't apply in chat.
                    self.bridge.replies.current_text = (
                        "Send /connect to sign in and choose an AI model, then resend your message."
                    )
                    if not self.bridge.session.has_messages():
                        self.bridge.inject_behavior_next = True
                else:
                    self.bridge.replies.current_text = f"Error: {error}"
            else:
                # The request is already in pi's history. Don't replay completed tools.
                prompt = (
                    "Continue the interrupted request from where you left off. Do not repeat completed actions."
                )

            if self.bridge.stop_requested.is_set():
                return
            if not is_usage_limit(self.bridge.provider_error):
                if self.bridge.retrying_limit:
                    await self.finish_limit_wait()
                return

            if not self.bridge.retrying_limit:
                self.bridge.retrying_limit = True
                if self.bridge.typing_task:
                    self.bridge.typing_task.cancel()
                    self.bridge.typing_task = None
                await self.bridge.replies.send_final_reply(
                    "Usage limit reached. Retrying silently every 5 minutes. /stop to cancel."
                )
                self.bridge.replies.current_reply = None  # suppress streaming edits during failed attempts

            try:
                await asyncio.wait_for(self.bridge.stop_requested.wait(), seconds_to_retry())
                return
            except asyncio.TimeoutError:
                self.bridge.replies.reset()

    async def finish_limit_wait(self) -> None:
        self.bridge.retrying_limit = False
        if self.bridge.delivery_ready:
            self.bridge.replies.current_reply = ReplyHandle(self.bridge.main_chat_id)
            if not self.bridge.provider_error:
                await self.bridge.replies.send(self.bridge.bot, "Resuming session after limit hit.")

    def _build_prompt(self, item: WorkItem) -> str:
        prompt = item.invocation or item.prompt
        # pi expands slash commands only at position zero, also on the first turn.
        if item.invocation and not prompt.startswith("/skill:"):
            return prompt
        if item.cronjob_id or self.bridge.inject_behavior_next:
            self.bridge.store.load_behavior()
            prefix = ""
            if item.invocation:
                skill, _, prompt = prompt.partition(" ")
                prefix = skill + " "
            prompt = f"{self.bridge.behavior_prompt}\n\nUser prompt:\n{prompt}"
            prompt = prefix + prompt
            if not item.cronjob_id:
                self.bridge.inject_behavior_next = False
        return prompt
