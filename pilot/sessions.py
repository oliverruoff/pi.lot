from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING

from telegram.ext import (
    ContextTypes,
)

from .models import WorkItem
from .session_info import DEFAULT_SESSION_TITLE, read_session_info

if TYPE_CHECKING:
    from .app import PilotApp

# Number of session entries to show in /sessions.
_MAX_SESSION_LIST = 20

# How often the idle-session watcher checks the inactivity timeout.
_SESSION_TIMEOUT_CHECK_INTERVAL = 30.0


log = logging.getLogger(__name__)


class Sessions:
    def __init__(self, bridge: PilotApp) -> None:
        self.bridge = bridge

    async def list_sessions(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.remember_current()
        lines = ["Known sessions:"]
        items = sorted(self.bridge.sessions.items(), reverse=True)

        if len(items) > _MAX_SESSION_LIST:
            lines.append(f"  (showing last {_MAX_SESSION_LIST} of {len(items)} sessions)")
            items = items[:_MAX_SESSION_LIST]

        for i, (no, path) in enumerate(items):
            mark = "*" if no == self.bridge.active_session_no else " "
            title, last_time = self._get_session_info(path)
            time_str = f" ({last_time})" if last_time else ""
            lines.append(f"{mark} {no}: {title}{time_str}")
            if i < len(items) - 1:
                lines.append("")

        await self.bridge.replies.send(context.bot, "\n".join(lines))

    async def switch(self, arg: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        no_str = arg.strip()
        if not no_str.isdecimal() or len(no_str) > 18:
            await self.bridge.replies.send(context.bot, "Usage: /session <id>")
            return

        no = int(no_str)
        if no not in self.bridge.sessions:
            await self.bridge.replies.send(context.bot, f"Session #{no} not found. Use /sessions to list available sessions.")
            return

        live = self.bridge.workers.find(no)
        if live:
            self.bridge.workers.select(live)
            await live.replies.send(context.bot, f"Switched to session {no_str}.")
            return

        item = WorkItem("", command="/session", session_no=no)
        await self.bridge.ui.cancel()
        await self.bridge.jobs.enqueue(item, context)

    def has_messages(self) -> bool:
        """True when the active pi session already contains messages.

        A brand-new, never-used session must not be auto-rotated: otherwise
        every expired timeout would pile up another empty session during long
        idle periods (e.g. while nobody chats for days).
        """
        if self.bridge.active_session_no is None:
            return True  # unknown session: rotate like before
        path = self.bridge.sessions.get(self.bridge.active_session_no)
        if not path:
            return True
        try:
            with Path(path).open("r", encoding="utf-8") as fh:
                for line in fh:
                    try:
                        entry = json.loads(line)
                    except Exception:
                        continue
                    if entry.get("type") == "message":
                        return True
        except FileNotFoundError:
            return False  # nothing persisted yet -> unused session
        except Exception:
            log.exception("failed to inspect session file %s", path)
            return True
        return False

    async def maybe_start_idle_session(self) -> bool:
        """Start a new session like /new once the inactivity timeout expired.

        Returns True when an automatic reset was triggered. Never interrupts a
        running prompt; a pending extension UI question is cancelled exactly
        like the /new command would cancel it. An unused (message-less)
        session is kept active instead of being rotated.
        """
        timeout = self.bridge.session_timeout_seconds
        if timeout is None:
            return False
        if self.bridge.busy and not self.bridge.pending_ui:
            # Let the running item finish first; the worker refreshes
            # last_activity when it completes.
            return False
        if time.monotonic() - self.bridge.last_activity < timeout:
            return False

        if not self.has_messages():
            # Keep the empty session as the active one and restart the idle
            # timer so we do not re-inspect it every check interval.
            self.bridge.last_activity = time.monotonic()
            return False

        log.info(
            "no chat activity for %.0f minutes; starting a new session automatically",
            (time.monotonic() - self.bridge.last_activity) / 60.0,
        )
        # Reset the timer before enqueueing so the watcher cannot double-fire
        # while the /new work item waits in the queue.
        self.bridge.last_activity = time.monotonic()
        if self.bridge.pending_ui:
            await self.bridge.ui.cancel()
            await self.bridge.jobs.abort_or_restart()
        await self.bridge.queue.put(WorkItem("", command="/new"))
        return True

    async def session_timeout_watcher(self) -> None:
        """Periodically check the inactivity timeout and reset the session."""
        while True:
            await asyncio.sleep(_SESSION_TIMEOUT_CHECK_INTERVAL)
            try:
                await self.bridge.workers.active.session.maybe_start_idle_session()
            except Exception:
                log.exception("failed to auto-start a new session after inactivity")

    async def new_session(self) -> None:
        await self.bridge.pi.new_session()
        await self.remember_current()
        self.bridge.inject_behavior_next = True
        if self.bridge.main_chat_id and self.bridge.app:
            await self.bridge.replies.send(self.bridge.app.bot, "Started a new pi session.", mirror=False)

    async def switch_to(self, session_no: int | None) -> None:
        if session_no is None:
            return
        await self.bridge.pi.switch_session(self.bridge.sessions[session_no])
        self.bridge.active_session_no = session_no
        self.bridge.inject_behavior_next = False
        if self.bridge.main_chat_id and self.bridge.app:
            await self.bridge.replies.send(self.bridge.app.bot, f"Switched to session {session_no}.")

    def active_path(self) -> str | None:
        """Return the path of the active session, if one is known."""
        sessions = self.bridge.sessions
        active_session_no = self.bridge.active_session_no
        return sessions.get(active_session_no or -1)

    def _register(self, paths: list[Path]) -> dict[int, str]:
        # pi only writes a file after the first message. Keep even unused numbers
        # reserved so a restart never redirects an old chat bubble to another file.
        directory = Path(self.bridge.cfg.data_dir) / "pi-sessions"
        directory.mkdir(parents=True, exist_ok=True)
        index = directory / "session-numbers.json"
        numbers = json.loads(index.read_text(encoding="utf-8")) if index.exists() else {}
        if any(type(n) is not int or n < 1 for n in numbers.values()) or len(set(numbers.values())) != len(numbers):
            raise ValueError("Invalid pi session number index")
        highest = max(max(numbers.values(), default=0), max(self.bridge.sessions, default=0))
        original_size = len(numbers)
        added = {}
        for path in paths:
            key = path.name if path.parent == directory else str(path)
            if key not in numbers:
                highest += 1
                numbers[key] = highest
            added[numbers[key]] = str(path)
        if len(numbers) != original_size:
            tmp = index.with_suffix(".tmp")
            tmp.write_text(json.dumps(numbers) + "\n", encoding="utf-8")
            tmp.replace(index)
        self.bridge.sessions.update(added)
        return added

    def load(self) -> None:
        directory = Path(self.bridge.cfg.data_dir) / "pi-sessions"
        self._register(sorted(directory.glob("*.jsonl")))

    async def remember_current(self, make_active: bool = True) -> int | None:
        try:
            state = await self.bridge.pi.get_state()
        except Exception:
            return None

        path = state.get("sessionFile")
        if not path:
            return None

        for no, existing in self.bridge.sessions.items():
            if existing == path:
                if make_active:
                    self.bridge.active_session_no = no
                return no

        (no,) = self._register([Path(path)])
        if make_active:
            self.bridge.active_session_no = no
        return no

    def message(self, text: str, session_no: int | None = None) -> str:
        no = session_no or self.bridge.active_session_no
        if not no:
            return text
        if no not in self.bridge.titles:
            self.bridge.titles[no] = self._get_session_info(self.bridge.sessions[no])[0]
        return f"[ {no} : {self.bridge.titles[no] or DEFAULT_SESSION_TITLE} ]\n\n{text}"

    def _get_session_info(self, path: str) -> tuple[str, str]:
        return read_session_info(path)
