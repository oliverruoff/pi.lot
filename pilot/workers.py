"""Route Telegram input to one foreground worker; let others drain independently."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from telegram import BotCommand

from .models import WorkItem

if TYPE_CHECKING:
    from .app import PilotApp


class SessionWorkers:
    def __init__(self, initial: PilotApp):
        self.active = initial
        self.live = {initial}
        self.switching = asyncio.Lock()
        self.tasks: set[asyncio.Task] = set()
        self.observer: Callable | None = None
        self.attachment: Callable | None = None
        self.app_file: Callable | None = None
        self.extra_commands: list[BotCommand] = []
        self.app_only = False

    def share_file(self, worker, file_id, name, outgoing=False, session=None, size=None, caption=""):
        if self.attachment:
            try:
                self.attachment(worker, file_id, name, outgoing, session, size, caption=caption)
            except Exception:
                logging.getLogger(__name__).exception("Attachment observer failed")

    def publish(self, worker: PilotApp, kind: str, text: str, **details: str | list[str]) -> None:
        if self.observer:
            try:
                self.observer(worker, kind, text, **details)
            except Exception:
                logging.getLogger(__name__).exception("Chat observer failed")

    def find(self, number: int) -> PilotApp | None:
        return next((w for w in self.live if w.active_session_no == number), None)

    def select(self, worker: PilotApp) -> None:
        previous = self.active
        self.active = worker
        self.publish(worker, "sessions", "")
        if previous is not worker and not previous.busy and previous.queue.empty():
            previous.queue.put_nowait(None)  # wake an idle worker so it can exit

    async def start(self, worker: PilotApp, prompt: str = "") -> None:
        try:
            await worker.start_fresh_session()
        except BaseException:
            await worker.pi.stop()
            raise

        if prompt:
            worker.queue.put_nowait(WorkItem(prompt))
        else:
            self.select(worker)
        self.run(worker)

    def run(self, worker: PilotApp) -> None:
        self.live.add(worker)
        task = asyncio.create_task(self._run(worker))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _run(self, worker: PilotApp) -> None:
        try:
            await worker.jobs.worker()
        finally:
            self.live.remove(worker)
            await worker.pi.stop()
