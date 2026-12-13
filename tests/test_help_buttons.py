"""Verify /help exposes buttons and that button presses trigger commands."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from telegram import InlineKeyboardMarkup

from pilot.app import PilotApp
from pilot.config import Config
from pilot.commands import COMMANDS, HELP_TEXT, MENU_COMMANDS, ROUTES
from pilot.workers import SessionWorkers


def _make_app() -> PilotApp:
    app = PilotApp(Config("test", ".", "", "INFO", "pi", [], "", "."))
    app.workers = SessionWorkers(app)
    app.main_user_id = 12345
    app.main_chat_id = 12345
    app.app = MagicMock()
    app.app.bot = MagicMock()
    app.app.bot.send_message = AsyncMock()
    return app


@pytest.mark.asyncio
async def test_help_message_includes_button_keyboard():
    context = MagicMock()
    context.bot.send_message = AsyncMock()

    app = _make_app()
    await app.commands._send_help(context)

    context.bot.send_message.assert_awaited_once()
    _, kwargs = context.bot.send_message.call_args
    assert kwargs["reply_markup"] is not None
    # Buttons must round-trip through the same routes as typed commands.
    markup = kwargs["reply_markup"]
    assert isinstance(markup, InlineKeyboardMarkup)
    labels = [btn.text for row in markup.inline_keyboard for btn in row]
    assert labels == ["/help", "/?", "/new", "/sessions", "/behavior", "/stop"]
    for row in markup.inline_keyboard:
        button, = row
        assert button.callback_data == "cmd:" + button.text[1:]
        assert button.text in ROUTES


def test_registry_has_unique_routes_and_complete_help():
    assert len(ROUTES) == len(COMMANDS) + sum(bool(c.alias) for c in COMMANDS)
    for command in COMMANDS:
        assert ROUTES['/' + command.name] is command
        assert command.help_line() in HELP_TEXT
        if command.alias:
            assert ROUTES[command.alias] is command


@pytest.mark.asyncio
async def test_unknown_commands_are_left_for_pi():
    app = _make_app()
    assert not await app.commands.handle('/skill:demo arg', app.app)
    assert app.queue.empty()
    app.app.bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_question_mark_alias_dispatches_to_help():
    """Typing /? should behave exactly like /help."""
    context = MagicMock()

    app = _make_app()
    app.commands._send_help = AsyncMock()

    handled = await app.commands.handle("/? ", context)

    assert handled is True
    app.commands._send_help.assert_awaited_once_with(context)


@pytest.mark.asyncio
async def test_help_button_click_runs_command_and_hides_keyboard():
    """Pressing /new should enqueue a new-session work item and remove the buttons."""
    context = MagicMock()
    context.bot.send_message = AsyncMock()

    app = _make_app()
    app.jobs.enqueue_command = AsyncMock()

    query = MagicMock()
    query.answer = AsyncMock()
    query.data = "cmd:new"
    query.edit_message_reply_markup = AsyncMock()

    update = MagicMock()
    update.callback_query = query
    update.effective_user.id = 12345

    await app.on_callback_query(update, context)

    query.answer.assert_awaited_once()
    query.edit_message_reply_markup.assert_awaited_once_with(reply_markup=None)
    app.jobs.enqueue_command.assert_awaited_once_with("/new", context)


@pytest.mark.asyncio
async def test_help_button_with_unknown_callback_is_ignored():
    context = MagicMock()

    app = _make_app()
    app.jobs.enqueue_command = AsyncMock()

    query = MagicMock()
    query.answer = AsyncMock()
    query.data = "something:else"
    query.edit_message_reply_markup = AsyncMock()

    update = MagicMock()
    update.callback_query = query
    update.effective_user.id = 12345

    await app.on_callback_query(update, context)

    app.jobs.enqueue_command.assert_not_called()
    query.edit_message_reply_markup.assert_not_called()


def test_my_commands_lists_all_pilot_commands():
    """Telegram's '/' menu must list every pilot command with a description."""
    names = {c.command for c in MENU_COMMANDS}
    assert names == {
        "help",
        "connect",
        "model",
        "thinking",
        "new",
        "sessions",
        "session",
        "behavior",
        "behavior_change",
        "stop",
        "btw",
        "async",
        "context",
        "steer",
        "adduser",
        "users",
        "removeuser",
    }
    # Telegram only accepts [a-z0-9_] for command names, so /? cannot be
    # registered. Make sure no invalid name slips in.
    for c in MENU_COMMANDS:
        assert c.command.replace("_", "").isalnum()
        assert c.description, f"missing description for /{c.command}"

@pytest.mark.asyncio
@pytest.mark.parametrize("command,argument", [
    ("connect", "openrouter"), ("model", "openrouter/vendor/model"), ("thinking", "low"),
])
async def test_configuration_commands_queue_without_model_prompt(command, argument):
    app = _make_app()
    app.jobs.enqueue = AsyncMock()
    context = MagicMock()

    assert await app.commands.handle(f"/{command}@pilot_bot {argument}", context)
    item, passed_context = app.jobs.enqueue.call_args.args
    assert item.command == f"/{command}"
    assert item.prompt == argument
    assert passed_context is context

    app.pi = MagicMock()
    app.pi.prompt_and_wait = AsyncMock()
    app.jobs._do_prompt = AsyncMock()
    assert await app.jobs._process_work_item(item, None) is False
    app.pi.prompt_and_wait.assert_awaited_once_with(f"/{command} {argument}", timeout=None)
    app.jobs._do_prompt.assert_not_called()


@pytest.mark.asyncio
async def test_configuration_dialog_does_not_resume_a_thinking_reply():
    app = _make_app()
    app.configuration_dialog = True
    await app.ui.resume()
    app.app.bot.send_message.assert_not_called()
