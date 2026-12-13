"""Route Telegram input to one foreground worker; let others drain independently."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from .models import WorkItem

if TYPE_CHECKING:
    from .app import PilotApp


class SessionWorkers:
    def __init__(self, initial: PilotApp):
        self.active = initial
        self.live = {initial}
        self.switching = asyncio.Lock()
        self.tasks: set[asyncio.Task] = set()

    def find(self, number: int) -> PilotApp | None:
        return next((w for w in self.live if w.active_session_no == number), None)

    def select(self, worker: PilotApp) -> None:
        previous = self.active
        self.active = worker
        if previous is not worker and not previous.busy and previous.queue.empty():
            previous.queue.put_nowait(None)  # wake an idle worker so it can exit

    async def start(self, worker: PilotApp, prompt: str = "") -> None:
        try:
            await worker.pi.start()
            await worker.pi.new_session()
            if not await worker.session.remember_current():
                raise RuntimeError("pi did not return a session file")
        except BaseException:
            await worker.pi.stop()
            raise

        self.live.add(worker)
        if prompt:
            worker.queue.put_nowait(WorkItem(prompt))
        else:
            self.select(worker)
        self.run(worker)

    def run(self, worker: PilotApp) -> None:
        task = asyncio.create_task(self._run(worker))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _run(self, worker: PilotApp) -> None:
        try:
            await worker.jobs.worker()
        finally:
            self.live.remove(worker)
            await worker.pi.stop()
