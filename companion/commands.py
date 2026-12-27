"""Use the bridge command table and pi's own command discovery."""
from __future__ import annotations

import asyncio
import logging

from telegram import BotCommand

from pilot.commands import COMMANDS, ROUTES


TOGGLE = BotCommand("toggle", "Benachrichtigungen zwischen Telegram und pi.lot App umschalten")


class CommandMenu:
    def __init__(self):
        self.skills = {}
        self.extensions = set()
        self.items = self._bridge_commands()

    @staticmethod
    def _bridge_commands():
        return [dict(name="/toggle", usage="[app|telegram|status]", description=TOGGLE.description)] + [
            dict(name="/" + c.name, usage=c.usage.strip(), description=c.description, alias=c.alias)
            for c in COMMANDS
        ]

    async def refresh(self, worker):
        if not worker.pi.proc:
            return
        try:
            response = await asyncio.wait_for(worker.pi.send({"type": "get_commands"}, timeout=4), 5)
        except Exception:
            logging.getLogger(__name__).warning("Could not refresh pi commands")
            return
        rows = ((response or {}).get("data") or {}).get("commands")
        if not isinstance(rows, list):
            return
        items = self._bridge_commands()
        names = set(ROUTES) | {"/pair", "/unpair", "/toggle"}
        aliases = {}
        extensions = set()
        for row in sorted(rows, key=lambda x: x.get("source") == "skill"):
            name = (row.get("name") or "").lstrip("/")
            if not name or "/" + name in names:
                continue
            command = "/" + name
            if row.get("source") == "extension":
                extensions.add(command)
            if name.startswith("skill:"):
                short = "/" + name[6:]
                if short not in names:
                    aliases[short] = command
                    command = short
            names.update(("/" + name, command))
            items.append(dict(name=command, usage="", description=(row.get("description") or "")[:180],
                              skill=name.startswith("skill:")))
        self.items, self.skills, self.extensions = items, aliases, extensions

    def expand(self, text):
        if not text.startswith("/"):
            return ""
        command, sep, args = text.partition(" ")
        return self.skills.get(command, command) + sep + args
