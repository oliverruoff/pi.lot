"""Verify /new and /session are queued and processed sequentially."""
from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from pilot.app import PilotApp
from pilot.config import Config
from pilot.models import WorkItem
from pilot.usage_limits import is_usage_limit, seconds_to_retry


@pytest.fixture
def cfg():
    with tempfile.TemporaryDirectory() as tmpdir:
        yield Config(
            telegram_bot_token="dummy",
            workdir=str(tmpdir),
            behavior_prompt="test",
            log_level="INFO",
            pi_command="pi",
            pi_args=["--mode", "rpc"],
            telegram_parse_mode="MarkdownV2",
            data_dir=str(tmpdir),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["Thinking…", "Finished tool: bash"])
async def test_empty_reply_never_sends_progress_as_final(app, status):
    app.replies.current_status = status
    app.replies.send_final_reply = AsyncMock()
    await app.jobs._do_prompt(WorkItem("Run once"))
    app.replies.send_final_reply.assert_awaited_once_with("No assistant output was returned.")


@pytest.fixture
def app(cfg):
    with patch("pilot.app.PiRPC"):
        app = PilotApp(cfg)
        # Mock pi RPC
        app.pi = MagicMock()
        app.pi.start = AsyncMock()
        app.pi.stop = AsyncMock()
        app.pi.new_session = AsyncMock()
        app.pi.switch_session = AsyncMock()
        app.pi.get_state = AsyncMock(
            return_value={"sessionFile": str(Path(cfg.data_dir) / "test.jsonl")}
        )
        app.pi.prompt_and_wait = AsyncMock()

        # Mock Telegram bot
        app.app = MagicMock()
        app.app.bot = MagicMock()
        app.app.bot.send_message = AsyncMock(return_value=MagicMock(message_id=1))
        app.app.bot.send_chat_action = AsyncMock()
        app.app.bot.edit_message_text = AsyncMock()
        app.app.bot.edit_message_reply_markup = AsyncMock()
        app.app.bot.delete_message = AsyncMock()

        app.main_chat_id = 12345
        session_path = str(Path(cfg.data_dir) / "session1.jsonl")
        app.sessions[1] = session_path
        app.active_session_no = 1
        # Ensure mocked get_state returns the same session file so
        # remember_current does not create a duplicate entry.
        app.pi.get_state = AsyncMock(return_value={"sessionFile": session_path})
        return app


@pytest.mark.asyncio
@pytest.mark.parametrize('command', ['/context', '/c'])
async def test_context_uses_current_window(app, command):
    app.pi.send = AsyncMock(return_value={'data': {'contextUsage': {'tokens': 12589, 'contextWindow': 1024000}}})
    await app.commands.handle(command, app.app)
    app.app.bot.send_message.assert_awaited_once_with(12345, '[ 1 : Untitled ]\n\n12,589 / 1,024,000 tokens')


@pytest.mark.asyncio
async def test_steer_only_during_streaming(app):
    app.pi.send = AsyncMock(return_value={"success": True})
    app.busy = True
    await app.commands.handle("/steer ignored", app.app)
    app.pi.send.assert_not_awaited()
    app.pi.get_state.return_value = {"isStreaming": True}
    await app.commands.handle("/steer now", app.app)
    app.pi.send.assert_awaited_once_with({"type": "steer", "message": "now"})
    assert app.queue.empty()


@pytest.mark.asyncio
async def test_steer_bypasses_pending_prompts_without_reordering_them(app):
    app.main_user_id = app.main_chat_id
    app.busy = True
    app.pi.get_state.return_value = {"isStreaming": True}
    app.pi.send = AsyncMock(return_value={"success": True})
    update = MagicMock()
    update.effective_chat.type = "private"
    update.effective_chat.id = update.effective_user.id = app.main_user_id
    message = update.effective_message
    message.document = message.effective_attachment = None
    message.photo = []
    for message.text in ("first", "/steer@pilot_bot change course", "second"):
        await app.on_update(update, app.app)
    app.pi.send.assert_awaited_once_with({"type": "steer", "message": "change course"})
    assert [app.queue.get_nowait().prompt for _ in range(2)] == ["first", "second"]
    assert app.queue.empty()


@pytest.mark.asyncio
async def test_btw_runs_while_busy_without_switching(app):
    app.busy = True
    app.replies.current_text = "foreground"
    with patch("pilot.app.PiRPC", autospec=True) as rpc:
        pi = rpc.return_value
        pi.get_state.return_value = {"sessionFile": "background.jsonl"}
        await app.commands.handle("/btw weather", app.app)
        await asyncio.gather(*app.workers.tasks)
        assert pi.prompt_and_wait.call_args.args[0].endswith("User prompt:\nweather")
        pi.stop.assert_awaited_once()
    assert app.workers.active is app and app.workers.live == {app}
    assert app.replies.current_text == "foreground" and app.queue.empty()
    assert "2 : weather" in app.app.bot.send_message.call_args.args[1]


@pytest.mark.asyncio
async def test_async_keeps_running_and_switch_back_queues_in_original_session(app):
    started, release = asyncio.Event(), asyncio.Event()

    async def hold(*args, **kwargs):
        started.set()
        await release.wait()

    app.main_user_id = 12345
    app.pi.prompt_and_wait.side_effect = hold
    app.workers.run(app)
    update = MagicMock()
    update.effective_chat.type = "private"
    update.effective_chat.id = update.effective_user.id = 12345
    update.effective_message.document = update.effective_message.effective_attachment = None
    update.effective_message.photo = []

    async def send(text):
        update.effective_message.text = text
        await app.on_update(update, app.app)

    try:
        await send("first")
        await asyncio.wait_for(started.wait(), 1)
        with patch("pilot.app.PiRPC", autospec=True) as rpc:
            pi = rpc.return_value
            pi.get_state.return_value = {"sessionFile": "second.jsonl"}
            await send("/async")
            second = app.workers.active
            assert second.active_session_no == 2
            await send("second")
            await asyncio.wait_for(second.queue.join(), 1)
            pi.prompt_and_wait.assert_awaited_once()
            assert app.busy
            await send("/s 1")
            await send("third")
            assert app.workers.active is app and app.queue.qsize() == 1
            release.set()
            await asyncio.wait_for(app.queue.join(), 1)
            assert app.pi.prompt_and_wait.await_count == 2
            pi.stop.assert_awaited_once()
    finally:
        tasks = list(app.workers.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


LIMIT = "Codex error: The usage limit has been reached"


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["No API key found for the selected model.", "No model selected."])
async def test_first_prompt_without_provider_points_to_chat_setup(app, reason):
    app.pi.prompt_and_wait.side_effect = RuntimeError(f"{reason}\n\nUse /login to log into a provider.")
    app.replies.send_final_reply = AsyncMock()
    await app.jobs._do_prompt(WorkItem("Hello"))
    reply = app.replies.send_final_reply.await_args.args[0]
    assert "/connect" in reply and "/login" not in reply
    assert app.inject_behavior_next
    app.pi.prompt_and_wait.assert_awaited_once()


@pytest.mark.asyncio
async def test_unrelated_prompt_error_keeps_diagnostic(app):
    app.pi.prompt_and_wait.side_effect = RuntimeError("Service unavailable")
    app.replies.send_final_reply = AsyncMock()
    await app.jobs._do_prompt(WorkItem("Hello"))
    app.replies.send_final_reply.assert_awaited_once_with("Error: Service unavailable")


def test_limit_detection_and_wall_clock_alignment():
    assert is_usage_limit(LIMIT)
    assert is_usage_limit("HTTP 429: Too Many Requests")
    assert is_usage_limit("rate_limit_exceeded")
    assert not is_usage_limit("429 insufficient_quota")
    assert not is_usage_limit("Context length exceeded\n\nDetails:\n- session: /tmp/429.jsonl")
    with patch("pilot.usage_limits.time.time", side_effect=[299.75, 300, 361]):
        assert [seconds_to_retry() for _ in range(3)] == [0.25, 300, 239]


@pytest.mark.asyncio
async def test_manual_limit_retries_quietly_in_same_session(app):
    attempts = iter([LIMIT, LIMIT, None])

    async def attempt(*args, **kwargs):
        error = next(attempts)
        await app.events.on_pi_event({"type": "agent_start"})
        message = {"role": "assistant", "stopReason": "error", "errorMessage": error}
        if not error:
            message = {"role": "assistant", "content": [{"type": "text", "text": "Done"}]}
        await app.events.on_pi_event({"type": "message_end", "message": message})

    app.pi.prompt_and_wait.side_effect = attempt
    with patch("pilot.queue.seconds_to_retry", side_effect=[0, 0]):
        await app.jobs._do_prompt(WorkItem("Run once"))
    messages = [call.args[1] for call in app.app.bot.send_message.await_args_list]
    assert len(messages) == 4  # initial thinking, limit, resume, final
    assert "Usage limit reached" in messages[1]
    assert "Resuming session" in messages[2]
    assert messages[3].endswith("Done")
    assert app.active_session_no == 1
    assert app.pi.prompt_and_wait.await_count == 3
    assert "Run once" not in app.pi.prompt_and_wait.call_args.args[0]


@pytest.mark.asyncio
async def test_stop_wakes_limit_wait(app):
    app.pi.prompt_and_wait.side_effect = RuntimeError(LIMIT)
    app.pi.abort = AsyncMock()
    waiting = asyncio.Event()
    with patch("pilot.queue.seconds_to_retry", side_effect=lambda: waiting.set() or 300):
        run = asyncio.create_task(app.jobs._do_prompt(WorkItem("test")))
        await asyncio.wait_for(waiting.wait(), 1)
        await app.jobs.stop(app.app)
        await asyncio.wait_for(run, 1)
    app.pi.prompt_and_wait.assert_awaited_once()
    assert not any("Resuming" in call.args[1] for call in app.app.bot.send_message.await_args_list)


@pytest.mark.asyncio
@pytest.mark.parametrize("item", [WorkItem("task", cronjob_id="daily"), WorkItem("inbox", manual=False)])
async def test_automated_prompts_never_retry_limits(app, item):
    async def fail(*args, **kwargs):
        app.events._capture_message({"role": "assistant", "stopReason": "error", "errorMessage": LIMIT})

    app.pi.prompt_and_wait.side_effect = fail
    with patch("pilot.queue.seconds_to_retry", side_effect=AssertionError("unexpected retry")):
        await app.jobs._do_prompt(item)
    app.pi.prompt_and_wait.assert_awaited_once()
    assert LIMIT in app.app.bot.send_message.call_args.args[1]


async def _drain_queue(app: PilotApp, worker_task: asyncio.Task, timeout: float = 5.0):
    """Poll until the queue is empty and worker is idle, then cancel the worker."""
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if app.queue.empty() and not app.busy:
            break
        await asyncio.sleep(0.05)
    worker_task.cancel()
    try:
        await worker_task
    except asyncio.CancelledError:
        pass


@pytest.mark.asyncio
async def test_busy_app_reports_new_queue_item(app):
    context = MagicMock()
    context.bot.send_message = AsyncMock()
    app.busy = True

    await app.jobs.enqueue_text("Queued prompt", context)

    assert (await app.queue.get()).prompt == "Queued prompt"
    app.queue.task_done()
    context.bot.send_message.assert_awaited_once_with(12345, "[ 1 : Untitled ]\n\nQueued (1 pending).")


@pytest.mark.asyncio
async def test_new_is_queued_after_prompt(app):
    """A /new command enqueued while busy runs AFTER the preceding prompt."""
    call_order = []

    async def track_prompt(*args, **kwargs):
        call_order.append("prompt")

    async def track_new(*args, **kwargs):
        call_order.append("new")

    app.pi.prompt_and_wait = AsyncMock(side_effect=track_prompt)
    app.pi.new_session = AsyncMock(side_effect=track_new)

    worker = asyncio.create_task(app.jobs.worker())
    await asyncio.sleep(0.05)  # let worker reach queue.get()

    await app.queue.put(WorkItem("First prompt"))
    await app.queue.put(WorkItem("", command="/new"))
    await app.queue.put(WorkItem("Second prompt"))

    await _drain_queue(app, worker)

    assert app.queue.empty()
    assert call_order == ["prompt", "new", "prompt"], f"Calls were: {call_order}"
    # After /new ran, inject_behavior_next was set to True, but the following
    # normal prompt resets it to False again – that is expected.
    assert app.inject_behavior_next is False


@pytest.mark.asyncio
async def test_new_reports_the_session_id(app):
    await app.session.new_session()

    app.app.bot.send_message.assert_awaited_once_with(
        12345,
        "[ 1 : Untitled ]\n\nStarted a new pi session.",
    )


def test_behavior_file_is_reloaded_for_new_session(app):
    app.behavior_file.write_text("Updated behavior\n", encoding="utf-8")
    app.inject_behavior_next = True

    prompt = app.jobs._build_prompt(WorkItem("Hello"))

    assert prompt == "Updated behavior\n\nUser prompt:\nHello"
    assert app.inject_behavior_next is False


@pytest.mark.asyncio
async def test_behavior_change_updates_behavior_file(app):
    context = MagicMock()
    context.bot.send_message = AsyncMock()

    await app.commands._change_behavior("Be concise.", context)

    assert app.behavior_file.read_text(encoding="utf-8") == "Be concise.\n"


@pytest.mark.asyncio
async def test_new_aborts_run_waiting_for_pending_ui_before_it_is_queued(app):
    context = MagicMock()
    context.bot.send_message = AsyncMock()
    app.pending_ui = {
        "id": "question-1",
        "method": "select",
        "options": ["A"],
        "message_id": 99,
    }
    app.pi.extension_ui_response = AsyncMock()
    app.pi.abort = AsyncMock()

    handled = await app.commands.handle("/new", context)

    assert handled is True
    app.app.bot.edit_message_reply_markup.assert_awaited_once_with(
        chat_id=12345,
        message_id=99,
        reply_markup=None,
    )
    app.pi.extension_ui_response.assert_awaited_once_with({
        "id": "question-1",
        "cancelled": True,
    })
    app.pi.abort.assert_awaited_once_with(timeout=2.0)
    item = await app.queue.get()
    assert item.command == "/new"
    app.queue.task_done()
    assert app.pending_ui is None


@pytest.mark.asyncio
async def test_new_without_pending_ui_does_not_abort_current_run(app):
    context = MagicMock()
    context.bot.send_message = AsyncMock()
    app.pi.abort = AsyncMock()

    await app.commands.handle("/new", context)

    app.pi.abort.assert_not_awaited()
    item = await app.queue.get()
    assert item.command == "/new"
    app.queue.task_done()


def test_split_replies_repeat_escaped_header(app):
    app.titles[1] = "A_B"
    parts, _ = app.replies._format_parts("x" * 5000)
    assert len(parts) == 2
    assert all(part.startswith(r"\[ 1 : A\_B \]") and len(part) <= 4096 for part in parts)


def test_startup_message_reports_the_current_session_id(app):
    assert app.session.message("pi.lot started.", app.active_session_no) == (
        "[ 1 : Untitled ]\n\npi.lot started."
    )


@pytest.mark.asyncio
async def test_cronjob_final_answer_starts_with_its_session_id(app):
    cron_session_path = str(Path(app.cfg.data_dir) / "cron.jsonl")
    app.pi.get_state = AsyncMock(return_value={"sessionFile": cron_session_path})
    app.replies.current_text = "Cron result"
    app.replies._is_markdown_v2 = lambda: False

    await app.jobs._do_prompt(WorkItem("Run report", cronjob_id="daily"))

    assert app.app.bot.send_message.call_args.args[1] == "[ 2 : Run report ]\n\nCron result"
    assert app.active_session_no == 2


@pytest.mark.asyncio
async def test_cronjobs_run_concurrently_without_interrupting_pending_ui(app):
    app.busy = True
    app.prompt_inbox_dir.mkdir()
    inbox_item = app.prompt_inbox_dir / "cron.json"
    inbox_item.write_text(json.dumps({
        "id": "daily",
        "source": "cronjobs-skill",
        "prompt": "Run report",
        "title": "Cronjob triggered: Daily",
    }))
    app.pending_ui = {
        "id": "question-1",
        "method": "select",
        "options": ["A"],
        "message_id": 99,
    }
    app.pi.extension_ui_response = AsyncMock()

    second = app.prompt_inbox_dir / "second.json"
    second.write_text(json.dumps({"id": "news", "source": "cronjobs-skill", "prompt": "News"}))
    release = asyncio.Event()
    started = [asyncio.Event(), asyncio.Event()]

    async def hold(prompt, **kwargs):
        started[int(prompt.endswith("News"))].set()
        await release.wait()

    clients = [AsyncMock(), AsyncMock()]
    for i, pi in enumerate(clients):
        pi.get_state.return_value = {"sessionFile": f"cron{i}.jsonl"}
        pi.prompt_and_wait.side_effect = hold
    with patch("pilot.app.PiRPC", side_effect=clients), patch("pilot.inbox.PromptInbox.mark_status") as status:
        await app.inbox.process()
        try:
            await asyncio.wait_for(asyncio.gather(*(event.wait() for event in started)), 2)
            notices = [c.args[1] for c in app.app.bot.send_message.await_args_list
                       if "Cronjob triggered:" in c.args[1]]
            assert notices == ["[ 2 : Run report ]\n\nCronjob triggered: Daily"]
            assert app.workers.active is app and len(app.workers.live) == 3
            assert app.active_session_no == 1 and app.queue.empty()
            assert app.pending_ui["id"] == "question-1"
            app.pi.extension_ui_response.assert_not_awaited()
            assert not inbox_item.exists() and not second.exists()
        finally:
            release.set()
            await asyncio.gather(*app.workers.tasks)
        assert sorted(c.args for c in status.call_args_list) == [("daily", "success"), ("news", "success")]
    assert app.workers.live == {app}
    for pi in clients:
        pi.stop.assert_awaited_once()


@pytest.mark.asyncio
async def test_session_switch_is_queued_after_prompt(app):
    """A /session command enqueued while busy runs AFTER the preceding prompt."""
    call_order = []

    async def track_prompt(*args, **kwargs):
        call_order.append("prompt")

    async def track_switch(*args, **kwargs):
        call_order.append("switch")

    app.pi.prompt_and_wait = AsyncMock(side_effect=track_prompt)
    app.pi.switch_session = AsyncMock(side_effect=track_switch)

    worker = asyncio.create_task(app.jobs.worker())
    await asyncio.sleep(0.05)

    await app.queue.put(WorkItem("First prompt"))
    await app.queue.put(WorkItem("", command="/session", session_no=1))
    await app.queue.put(WorkItem("Second prompt"))

    await _drain_queue(app, worker)

    assert app.queue.empty()
    assert call_order == ["prompt", "switch", "prompt"], f"Calls were: {call_order}"
    assert app.active_session_no == 1
    assert app.inject_behavior_next is False


@pytest.mark.asyncio
async def test_stop_restarts_unresponsive_rpc_and_reports_it(app):
    app.pi.abort = AsyncMock(side_effect=TimeoutError())
    app.pi.restart = AsyncMock()
    await app.commands.handle('/stop', app.app)
    app.pi.restart.assert_awaited_once()
    assert 'restarted' in app.app.bot.send_message.call_args.args[1]


@pytest.mark.asyncio
async def test_file_confirmation_precedes_queue_notification(app):
    app.busy = True
    await app.jobs.enqueue_file(MagicMock(caption='read'), app.app, '/tmp/example.txt')
    assert app.queue.get_nowait().prompt == 'read\n\nReceived Telegram file saved at: /tmp/example.txt'
    messages = [call.args[1].splitlines()[-1] for call in app.app.bot.send_message.call_args_list]
    assert messages == ['Downloaded file to /tmp/example.txt', 'Queued (1 pending).']


@pytest.mark.asyncio
async def test_stop_clears_queued_commands(app):
    """/stop empties the queue even when it contains /new or /session commands."""
    # Make prompt_and_wait slow so the worker stays busy while we clear.
    async def _slow(*a, **k):
        await asyncio.sleep(10)
    app.pi.prompt_and_wait = AsyncMock(side_effect=_slow)

    worker = asyncio.create_task(app.jobs.worker())
    await asyncio.sleep(0.05)

    await app.queue.put(WorkItem("Prompt"))
    await app.queue.put(WorkItem("", command="/new"))
    await app.queue.put(WorkItem("", command="/session", session_no=1))

    # Wait until the worker grabbed the first item and is blocked in prompt_and_wait.
    for _ in range(20):
        if app.busy:
            break
        await asyncio.sleep(0.05)

    cleared = app.jobs._clear_queue()
    worker.cancel()
    try:
        await worker
    except asyncio.CancelledError:
        pass

    assert cleared == 2
    assert app.queue.empty()


@pytest.mark.asyncio
async def test_configuration_completion_releases_worker_and_stops_typing(app):
    from pilot.pi_rpc import PiRPC

    rpc = PiRPC("pi", [], app.cfg.workdir, AsyncMock())

    async def handled(command, **kwargs):
        rpc._handle_stdout_message({"type": "extension_ui_request", "method": "notify", "message": "Thinking: low"})
        return {"success": True, "data": {"disposition": "handled"}}

    rpc.send = AsyncMock(side_effect=handled)
    app.pi = rpc
    app.jobs._do_prompt = AsyncMock(return_value=False)
    worker = asyncio.create_task(app.jobs.worker())
    try:
        await app.queue.put(WorkItem("low", command="/thinking"))
        await app.queue.put(WorkItem("First message after setup"))
        await asyncio.wait_for(app.queue.join(), timeout=1)
        app.jobs._do_prompt.assert_awaited_once()
        assert app.jobs._do_prompt.call_args.args[0].prompt == "First message after setup"
        assert app.busy is False
        assert app.typing_task is None
        assert app.configuration_dialog is False
    finally:
        worker.cancel()
        try:
            await worker
        except asyncio.CancelledError:
            pass


@pytest.mark.asyncio
async def test_finished_configuration_clears_stale_dialog_before_next_message(app):
    app.pending_ui = {"id": "expired-login", "message_id": 99}
    app.pi.extension_ui_response = AsyncMock()

    await app.jobs._process_work_item(WorkItem("low", command="/thinking"))

    assert app.pending_ui is None
    assert app.configuration_dialog is False
    app.pi.extension_ui_response.assert_awaited_once_with({"id": "expired-login", "cancelled": True})


@pytest.mark.asyncio
async def test_session_numbers_survive_gaps_parallel_workers_and_restart(app):
    folder = Path(app.cfg.data_dir) / "pi-sessions"
    folder.mkdir()
    original = folder / "first.jsonl"
    original.touch()
    app.sessions.clear()
    app.session.load()
    assert app.sessions == {1: str(original)}

    app.pi.get_state.return_value = {"sessionFile": str(folder / "unused.jsonl")}
    assert await app.session.remember_current() == 2
    worker = app.parallel_worker()
    news = folder / "news.jsonl"
    worker.pi.get_state = AsyncMock(return_value={"sessionFile": str(news)})
    assert await worker.session.remember_current() == 3
    news.touch()
    earlier = folder / "a.jsonl"
    earlier.touch()

    restarted = PilotApp(app.cfg)
    restarted.session.load()
    assert restarted.sessions == {1: str(original), 3: str(news), 4: str(earlier)}
    restarted.pi.switch_session = AsyncMock()
    await restarted.session.switch_to(3)
    restarted.pi.switch_session.assert_awaited_once_with(str(news))
    assert restarted.active_session_no == 3


@pytest.mark.asyncio
async def test_unknown_session_has_distinct_error(app):
    app.replies.send = AsyncMock()
    await app.session.switch("940", app.app)
    assert "Session #940 not found" in app.replies.send.await_args.args[1]
    assert app.queue.empty()
