from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from .models import WorkItem

if TYPE_CHECKING:
    from .app import PilotApp

_PROMPT_INBOX_INTERVAL = 2.0
_MAX_STATUS_LEN = 1000

log = logging.getLogger(__name__)


class PromptInbox:
    def __init__(self, bridge: PilotApp) -> None:
        self.bridge = bridge

    async def prompt_inbox_watcher(self) -> None:
        self.bridge.prompt_inbox_dir.mkdir(parents=True, exist_ok=True)
        while True:
            try:
                await self.bridge.workers.active.inbox.process()
            except Exception:
                log.exception("prompt inbox watcher failed")
            await asyncio.sleep(_PROMPT_INBOX_INTERVAL)

    async def process(self) -> None:
        for path in sorted(self.bridge.prompt_inbox_dir.glob("*.json")):
            if self.bridge.main_chat_id is None:
                break
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                prompt = str(data.get("prompt") or "")
                if not prompt.strip():
                    raise ValueError("prompt inbox item has no prompt")

                source_id = str(data.get("id") or "") or None
                if data.get("source") == "cronjobs-skill":
                    if not source_id:
                        raise ValueError("cronjob has no id")
                    worker = self.bridge.parallel_worker()
                    worker.queue.put_nowait(WorkItem(
                        prompt, cronjob_id=source_id, manual=False,
                        cronjob_notice=str(data.get("title") or ""),
                    ))
                    self.bridge.workers.run(worker)
                else:
                    await self.bridge.queue.put(WorkItem(prompt, manual=False))
                path.unlink(missing_ok=True)

                if data.get("source") != "cronjobs-skill" and self.bridge.app and data.get("title"):
                    await self.bridge.replies.send(self.bridge.app.bot, str(data["title"]))
            except Exception as e:
                log.exception("failed to process prompt inbox item %s", path)
                try:
                    path.rename(path.with_suffix(".error"))
                except Exception:
                    pass
                if self.bridge.main_chat_id and self.bridge.app:
                    await self.bridge.replies.send(self.bridge.app.bot, f"Prompt inbox error: {e}")

    def mark_status(self, item_id: str, status: str) -> None:
        # Generic best-effort status update for prompt inbox producers that use
        # /data/cronjobs.json-like records. Kept generic so skills stay
        # self-contained and pilot does not import skill code.
        try:
            path = Path(self.bridge.cfg.data_dir) / "cronjobs.json"
            if not path.exists():
                return

            data = json.loads(path.read_text(encoding="utf-8"))
            jobs = data if isinstance(data, list) else data.get("cronjobs", [])

            for job in jobs:
                if job.get("id") == item_id:
                    job["last_status"] = status[:_MAX_STATUS_LEN]
                    now = datetime.now(timezone.utc).isoformat()
                    job["last_run_at"] = now
                    job["updated_at"] = now

                    tmp = path.with_suffix(".json.tmp")
                    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    tmp.replace(path)
                    return
        except Exception:
            log.exception("failed to update prompt status")
