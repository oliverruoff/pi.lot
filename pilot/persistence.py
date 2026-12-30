from __future__ import annotations

import json
import logging
from dataclasses import replace
from typing import TYPE_CHECKING

from .config import persist_config

if TYPE_CHECKING:
    from .app import PilotApp


log = logging.getLogger(__name__)


class Persistence:
    def __init__(self, bridge: PilotApp) -> None:
        self.bridge = bridge

    def load_auth(self) -> None:
        if self.bridge.main_user_id is not None and self.bridge.main_chat_id is not None:
            return
        try:
            if self.bridge.auth_file.exists():
                data = json.loads(self.bridge.auth_file.read_text(encoding="utf-8"))
                self.bridge.main_user_id = int(data["user_id"])
                self.bridge.main_chat_id = int(data["chat_id"])
                self.save_config()
        except Exception:
            log.exception("failed to load auth file")

    def save_auth(self) -> None:
        self.save_config()
        try:
            self.bridge.auth_file.parent.mkdir(parents=True, exist_ok=True)
            self.bridge.auth_file.write_text(
                json.dumps({"user_id": self.bridge.main_user_id, "chat_id": self.bridge.main_chat_id}) + "\n",
                encoding="utf-8",
            )
        except Exception:
            log.exception("failed to save auth file")

    def save_config(self) -> None:
        if self.bridge.cfg.android_only:
            # Behavior has its own file. Keep any inactive Telegram owner intact.
            return
        try:
            self.bridge.cfg = replace(
                self.bridge.cfg,
                behavior_prompt=self.bridge.behavior_prompt,
                main_user_id=self.bridge.main_user_id,
                main_chat_id=self.bridge.main_chat_id,
            )
            persist_config(self.bridge.cfg)
        except Exception:
            log.exception("failed to save config file")

    def load_behavior(self) -> None:
        """Refresh behavior at the start of a new session."""
        try:
            self.bridge.behavior_prompt = self.bridge.behavior_file.read_text(encoding="utf-8").strip()
        except Exception:
            log.exception("failed to read behavior file %s", self.bridge.behavior_file)

    def save_behavior(self) -> None:
        try:
            self.bridge.behavior_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.bridge.behavior_file.with_suffix(self.bridge.behavior_file.suffix + ".tmp")
            tmp.write_text(self.bridge.behavior_prompt.rstrip() + "\n", encoding="utf-8")
            tmp.replace(self.bridge.behavior_file)
        except Exception:
            log.exception("failed to save behavior file %s", self.bridge.behavior_file)
