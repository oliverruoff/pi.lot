from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.ext import ContextTypes

from .models import WorkItem

if TYPE_CHECKING:
    from .app import PilotApp


class Commands:
    def __init__(self, bridge: PilotApp) -> None:
        self.bridge = bridge

    async def handle(self, text: str, context: ContextTypes.DEFAULT_TYPE) -> bool:
        if self.bridge.main_chat_id is None and not self.bridge.cfg.android_only:
            return True

        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@", 1)[0]
        command = ROUTES.get(cmd)
        if command is None:
            return False  # Forward unknown commands (including skills) to pi.
        if self.bridge.cfg.android_only and command.handler is Commands._contacts:
            await self.bridge.replies.send(context.bot, "Telegram-Kontakte sind deaktiviert.")
            return True
        await command.handler(self, "/" + command.name, arg.strip(), context)
        return True

    async def _contacts(self, cmd: str, arg: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        try:
            if cmd == "/adduser":
                bot = await context.bot.get_me()
                token = self.bridge.contacts.invite(arg)
                reply = f"Invitation for {arg} (single use, valid for 24 hours):\nhttps://t.me/{bot.username}?start={token}"
            elif cmd == "/removeuser":
                self.bridge.contacts.remove(arg)
                reply = f"Removed {arg}."
            else:
                reply = (
                    "\n".join(
                        f"{name} — {'registered' if 'chat_id' in entry else 'invitation (24h limit)'}"
                        for name, entry in self.bridge.contacts.entries.items()
                    )
                    or "No contacts. Use /adduser <name> to invite someone."
                )
        except ValueError as error:
            reply = str(error)
        await self.bridge.replies.send(context.bot, reply)

    async def _extension(self, cmd: str, arg: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.bridge.jobs.enqueue(WorkItem(arg, command=cmd), context)

    async def _help(self, _cmd: str, _arg: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self._send_help(context)

    async def _background(self, _cmd: str, _arg: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        async with self.bridge.workers.switching:
            await self.bridge.start_parallel("", context)

    async def _btw(self, _cmd: str, arg: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not arg:
            await self.bridge.replies.send(context.bot, "Usage: /btw <text>")
        else:
            await self.bridge.start_parallel(arg, context)

    async def _new(self, _cmd: str, _arg: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.bridge.ui.cancel():
            await self.bridge.jobs.abort_or_restart()
        await self.bridge.jobs.enqueue_command("/new", context)

    async def _sessions(self, _cmd: str, _arg: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.bridge.session.list_sessions(context)

    async def _session(self, _cmd: str, arg: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.bridge.session.switch(arg, context)

    async def _context(self, _cmd: str, _arg: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        response = await self.bridge.pi.send({"type": "get_session_stats"})
        usage = ((response or {}).get("data") or {}).get("contextUsage") or {}
        used, window = usage.get("tokens"), usage.get("contextWindow")
        reply = "Context usage unavailable."
        if used is not None and window:
            reply = f"{used:,} / {window:,} tokens".replace(",", ".")
        await self.bridge.replies.send(context.bot, reply)

    async def _behavior(self, _cmd: str, _arg: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        self.bridge.store.load_behavior()
        await self.bridge.replies.send(context.bot, self.bridge.behavior_prompt)

    async def _behavior_change(self, _cmd: str, arg: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self._change_behavior(arg, context)

    async def _steer(self, _cmd: str, arg: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        if arg and self.bridge.busy and (await self.bridge.pi.get_state()).get("isStreaming"):
            result = await self.bridge.pi.send({"type": "steer", "message": arg})
            if result and not result.get("success"):
                await self.bridge.replies.send(context.bot, result.get("error", "Steering failed."))

    async def _stop(self, _cmd: str, _arg: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.bridge.jobs.stop(context)

    async def _send_help(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Send the help text plus a button row for the no-arg slash commands."""
        if self.bridge.cfg.android_only:
            await self.bridge.replies.send(context.bot, help_text(APP_COMMANDS))
            return
        buttons = [
            [InlineKeyboardButton(label, callback_data=f"cmd:{label[1:]}")]
            for command in COMMANDS
            if command.button
            for label in ("/" + command.name, command.alias)
            if label
        ]
        extra = "".join(f"\n/{c.command} - {c.description}" for c in self.bridge.workers.extra_commands)
        await self.bridge.replies.send(
            context.bot,
            HELP_TEXT + extra,
            reply_markup=InlineKeyboardMarkup(buttons),
        )

    async def _change_behavior(self, arg: str, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not arg:
            await self.bridge.replies.send(context.bot, "Usage: /behavior_change <string>")
            return

        self.bridge.behavior_prompt = arg
        self.bridge.store.save_behavior()
        self.bridge.inject_behavior_next = True
        self.bridge.store.save_config()
        await self.bridge.replies.send(
            context.bot,
            "Behavior prompt changed. It will be applied to the next new session/first prompt.",
        )


@dataclass(frozen=True)
class Command:
    name: str
    usage: str
    description: str
    menu: str
    handler: Callable[[Commands, str, str, ContextTypes.DEFAULT_TYPE], Awaitable[None]]
    alias: str = ""
    button: bool = False

    def help_line(self) -> str:
        alias = f" (alias {self.alias})" if self.alias else ""
        return f"/{self.name}{self.usage}{alias} - {self.description}"


COMMANDS = [
    Command(
        "help",
        "",
        "Show slash-commands",
        "Show slash-commands (alias: /?)",
        Commands._help,
        alias="/?",
        button=True,
    ),
    Command(
        "connect",
        " [openrouter|openai-codex]",
        "Connect provider, select model and thinking",
        "Connect OpenRouter or OpenAI subscription",
        Commands._extension,
    ),
    Command(
        "model",
        " [provider/model-id]",
        "Select model",
        "Select model: /model provider/model-id",
        Commands._extension,
    ),
    Command(
        "thinking",
        " [level]",
        "Show/select supported thinking level",
        "Select thinking level: /thinking low",
        Commands._extension,
    ),
    Command("new", "", "New pi session", "Start a new pi session", Commands._new, button=True),
    Command(
        "btw",
        " <text>",
        "Run in a separate session without switching",
        "Ask in a background session: /btw <text>",
        Commands._btw,
    ),
    Command(
        "async",
        "",
        "Keep working in the background and open a fresh session",
        "Keep this run going and switch to a new session",
        Commands._background,
    ),
    Command("sessions", "", "List known sessions", "List known sessions", Commands._sessions, button=True),
    Command(
        "session",
        " <id>",
        "Switch to session",
        "Switch session: /session <id> or /s <id>",
        Commands._session,
        alias="/s",
    ),
    Command(
        "context",
        "",
        "Show context tokens used / available window",
        "Show context token usage (alias: /c)",
        Commands._context,
        alias="/c",
    ),
    Command(
        "behavior",
        "",
        "Show current behavior prompt",
        "Show the current behavior prompt",
        Commands._behavior,
        button=True,
    ),
    Command(
        "behavior_change",
        " <string>",
        "Change behavior prompt",
        "Change the behavior prompt: /behavior_change <text>",
        Commands._behavior_change,
    ),
    Command(
        "steer",
        " <text>",
        "Redirect a running prompt at the next opportunity",
        "Redirect a running prompt: /steer <text>",
        Commands._steer,
    ),
    Command(
        "stop",
        "",
        "Abort current pi run and clear queued prompts",
        "Abort the current run and clear the queue",
        Commands._stop,
        button=True,
    ),
    Command(
        "adduser",
        " <name>",
        "Create a single-use invitation (valid for 24 hours)",
        "Invite a recipient: /adduser <name>",
        Commands._contacts,
    ),
    Command(
        "users", "", "List contacts and pending invitations", "List contacts and invitations", Commands._contacts
    ),
    Command(
        "removeuser",
        " <name>",
        "Remove a contact or invitation",
        "Remove a recipient: /removeuser <name>",
        Commands._contacts,
    ),
]
ROUTES = {"/" + c.name: c for c in COMMANDS}
ROUTES.update({c.alias: c for c in COMMANDS if c.alias})
EXTENSION_COMMANDS = {"/" + c.name for c in COMMANDS if c.handler is Commands._extension}
MENU_COMMANDS = [BotCommand(c.name, c.menu) for c in COMMANDS]
APP_COMMANDS = [c for c in COMMANDS if c.handler is not Commands._contacts]


def help_text(commands: list[Command]) -> str:
    return (
        "pi.lot commands:\n"
        + "\n".join(c.help_line() for c in commands)
        + "\n\nUnknown slash commands are forwarded to pi (for example /skill:name)."
    )


HELP_TEXT = help_text(COMMANDS)
