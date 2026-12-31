import asyncio
import io
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from telegram.error import BadRequest, NetworkError, RetryAfter
from telegram.ext import ApplicationHandlerStop

pytest.importorskip("websockets", minversion="15")
pytest.importorskip("companion")
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosedError

from companion import Companion
from pilot.app import PilotApp
from pilot.config import Config


@pytest.fixture
def bridge(tmp_path):
    app = PilotApp(Config("test", ".", "", "INFO", "pi", [], "", str(tmp_path), 123, 123))
    app.active_session_no = 3
    app.app = SimpleNamespace(bot=AsyncMock())
    app.replies.send = AsyncMock()
    return app


@pytest.fixture
def paired(bridge):
    del bridge.replies.send  # Use real routing; only Telegram and pi are mocked.
    bridge.sessions[3] = "third.jsonl"
    bridge.app.bot.send_message.return_value = SimpleNamespace(message_id=55)
    adapter = Companion(bridge)
    adapter.attach()
    adapter.authenticate(adapter.issue_code())
    yield adapter
    adapter.db.close()


def telegram_command(text, owner=123):
    return SimpleNamespace(
        effective_user=SimpleNamespace(id=owner), effective_chat=SimpleNamespace(id=owner),
        message=SimpleNamespace(text=text, reply_text=AsyncMock()),
    )


@pytest.mark.asyncio
async def test_local_pairing_in_both_mode_waits_for_bot_owner(bridge):
    adapter = Companion(bridge)
    adapter.attach()
    bridge.main_chat_id = None

    async def request():
        reader, writer = AsyncMock(), Mock(drain=AsyncMock())
        reader.readline.return_value = b"pair\n"
        await adapter.local_pairing(reader, writer)
        return writer.write.call_args.args[0].strip().decode()

    assert "/start" in await request()
    assert not adapter.code
    bridge.main_chat_id = 123
    assert "token" in adapter.authenticate(await request())
    adapter.db.close()


@pytest.mark.asyncio
async def test_toggle_is_owner_only_persisted_and_reset_on_unpair(bridge):
    adapter = Companion(bridge)
    assert not bridge.workers.extra_commands
    adapter.attach()
    assert [c.command for c in bridge.workers.extra_commands] == ["toggle"]
    assert "/pair" in await adapter.toggle("app")
    assert not bridge.workers.app_only
    token = adapter.authenticate(adapter.issue_code())["token"]
    await adapter.command(telegram_command("/toggle", owner=42), None)
    assert not bridge.workers.app_only
    update = telegram_command("/toggle@pilot_bot")
    adapter.publish(bridge, "assistant", "Telegram only")
    with pytest.raises(ApplicationHandlerStop):
        await adapter.command(update, None)
    assert "Active: pi.lot app" in update.message.reply_text.await_args.args[0]
    assert bridge.parallel_worker().workers.app_only
    assert adapter.sessions()["appAlertsAfter"] == 1
    adapter.db.close()

    restarted = PilotApp(bridge.cfg)
    adapter = Companion(restarted)
    assert not restarted.workers.app_only  # A disabled or failed companion cannot mute Telegram.
    adapter.attach()
    assert restarted.workers.app_only and adapter.authenticate(token) == {}
    assert "Active: pi.lot app" in await adapter.toggle("status")
    assert "Usage" in await adapter.toggle("invalid")
    assert restarted.workers.app_only and adapter.sessions()["appAlertsAfter"] == 1
    with pytest.raises(ApplicationHandlerStop):
        await adapter.command(telegram_command("/unpair"), None)
    assert not restarted.workers.app_only and adapter.authenticate(token) is None
    assert adapter.sessions()["appAlertsAfter"] == -1
    assert not adapter.db.execute("SELECT * FROM app_alerts").fetchall()
    adapter.db.close()


@pytest.mark.asyncio
async def test_app_mode_streams_without_any_telegram_messages_and_switches_back(paired, bridge):
    ws = AsyncMock()
    events = paired.clients[ws] = asyncio.Queue()
    paired.modern.add(ws)
    await paired.packet(ws, b'{"op":"message","text":"/toggle","request":42}')
    ws.send.assert_awaited_once_with(json.dumps(dict(queued=True, request=42)))
    assert events.get_nowait()["role"] == "usercommand"
    assert events.get_nowait()["appAlertsAfter"] == 1
    assert "Active: pi.lot app" in events.get_nowait()["text"]
    assert bridge.queue.empty()
    await paired.route(ws, "/toggle app")
    assert paired.alerts_after == 1
    await paired.route(ws, "/help")
    await paired.route(ws, "Test")
    bridge.inject_behavior_next = False
    bridge.session.remember_current = AsyncMock()

    async def prompt(text, **kwargs):
        assert text == "Test"
        await bridge.replies.send_typing_action()
        bridge.replies.current_text = "A" * 8400
        await bridge.replies.refresh(True)
        assert paired.drafts[3]["text"] == bridge.replies.current_text
        bridge.replies.current_text = "Ende"

    bridge.pi.prompt_and_wait = prompt
    await bridge.jobs._do_prompt(bridge.queue.get_nowait())
    assert not paired.drafts
    assert paired.db.execute("SELECT text FROM messages ORDER BY id DESC").fetchone()[0] == "Ende"
    bridge.pi.new_session = AsyncMock()
    await bridge.session.new_session()
    await paired.route(ws, "/toggle telegram")
    assert not bridge.workers.app_only and paired.alerts_after == -1
    assert not bridge.app.bot.method_calls
    await paired.route(ws, "Nächste Nachricht")
    assert "📱 Nächste Nachricht" in bridge.app.bot.send_message.await_args.args[1]
    await bridge.replies.begin()
    await bridge.replies.send_final_reply("Antwort")
    sent = bridge.app.bot.send_message.await_args
    assert sent.args[1].endswith("Antwort") and not sent.kwargs["disable_notification"]
    assert bridge.app.bot.send_message.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["/toggle telegram", "/unpair"])
async def test_toggle_during_reply_and_pending_question(paired, bridge, command):
    await bridge.replies.begin()
    await paired.toggle("app")
    bridge.app.bot.delete_message.assert_awaited_once_with(123, 55)
    bridge.app.bot.reset_mock()
    await bridge.replies.send_final_reply("Privat")
    await bridge.ui.handle_request({"id": "test", "method": "select", "title": "Frage", "options": ["Ja"]})
    assert not bridge.app.bot.method_calls
    assert paired.question(bridge)["title"] == "Frage"
    with pytest.raises(ApplicationHandlerStop):
        await paired.command(telegram_command(command), None)
    assert bridge.app.bot.send_message.await_args.args[1].endswith("Frage")
    assert bridge.pending_ui["message_id"] == 55
    assert bridge.queue.empty()


@pytest.mark.asyncio
async def test_switch_while_mirror_or_placeholder_is_pending(paired, bridge):
    await paired.toggle("app")
    ws = AsyncMock()

    async def ack(_):
        await paired.toggle("telegram")

    ws.send.side_effect = ack
    await paired.route(ws, "Nur in der App")
    assert bridge.queue.get_nowait().prompt == "Nur in der App"
    assert not bridge.app.bot.method_calls
    await bridge.replies.begin()
    await bridge.replies.send_final_reply("Jetzt in Telegram")
    assert bridge.app.bot.send_message.await_args.args[1].endswith("Jetzt in Telegram")

    async def switch(*args, **kwargs):
        await paired.toggle("app")
        return SimpleNamespace(message_id=56)

    bridge.app.bot.send_message.side_effect = switch
    await bridge.replies.begin()
    bridge.app.bot.delete_message.assert_awaited_with(123, 56)
    assert bridge.replies.current_reply.main_message_id is None


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [RetryAfter, BadRequest, NetworkError])
async def test_switch_stops_telegram_retry_and_fallback(paired, bridge, error, monkeypatch):
    monkeypatch.setenv("PTB_TIMEDELTA", "1")
    await bridge.replies.begin()

    async def switch(*args, **kwargs):
        await paired.toggle("app")
        raise error(0 if error is RetryAfter else "offline")

    bridge.app.bot.reset_mock()
    bridge.app.bot.send_message.side_effect = switch
    await bridge.replies.send_final_reply("Fertig")
    bridge.app.bot.send_message.assert_awaited_once()
    bridge.app.bot.delete_message.assert_awaited_once_with(123, 55)
    assert paired.db.execute("SELECT text FROM messages").fetchone()[0] == "Fertig"


@pytest.mark.asyncio
async def test_app_only_files_never_go_to_telegram_but_contacts_still_do(paired, bridge, tmp_path):
    await paired.toggle("app")
    ws = AsyncMock()
    ws.close_code = None
    await paired.transfer(ws, b'U{"name":"in.txt"}\nabc')
    assert (await bridge.queue.get()).prompt.endswith("in.txt")
    await paired.transfer(ws, b"D1")
    ws.send.assert_awaited_with(b"D1\nabc")
    folder = bridge.telegram_file_outbox_dir
    folder.mkdir()
    path = tmp_path / "out.txt"
    content = b"demo" * 20000
    path.write_bytes(content)
    (folder / "test.json").write_text(json.dumps({"path": str(path), "session": "third.jsonl"}))
    await bridge.outbox.process()
    path.write_bytes(b"modified")
    ws.send.reset_mock()
    await paired.downloads.send(ws, bridge.app.bot, 2, True)
    assert json.loads(ws.send.await_args.args[0]) == dict(fileEvent="size", file=2, size=len(content))
    await paired.toggle("telegram")
    await paired.downloads.send(ws, bridge.app.bot, 2, False)
    packets = [c.args[0] for c in ws.send.await_args_list if isinstance(c.args[0], bytes)]
    assert len(packets) == 2 and b"".join(p.split(b"\n", 1)[1] for p in packets) == content
    assert not bridge.app.bot.method_calls
    await paired.toggle("app")
    bridge.contacts.accept(bridge.contacts.invite("Max"), 222)
    (folder / "contact.json").write_text(json.dumps({"path": str(path), "recipient": "Max", "chat_id": 222}))
    await bridge.outbox.process()
    assert bridge.app.bot.send_document.await_args.args == (222,)
    assert paired.db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 2
    bridge.sessions[4] = "fourth.jsonl"
    (folder / "another.json").write_text(json.dumps({
        "path": str(path), "caption": "Anhang", "session": "fourth.jsonl",
    }))
    await bridge.outbox.process()
    assert [tuple(row) for row in paired.db.execute(
        "SELECT role, text FROM messages WHERE session=4 ORDER BY id"
    )] == [("file", "out.txt"), ("notice", "Anhang")]
    assert bridge.app.bot.send_document.await_count == 1
    with paired.db:
        for _ in range(200):
            paired.record(dict(session=3, role="assistant", text="test", ts=1))
    assert not paired.db.execute("SELECT 1 FROM files").fetchall()


@pytest.mark.asyncio
@pytest.mark.parametrize("app_only", [True, False])
async def test_upload_card_survives_reconnect_without_internal_prompt(bridge, paired, app_only):
    if app_only:
        await paired.toggle("app")
    bridge.app.bot.send_document.return_value = SimpleNamespace(document=SimpleNamespace(file_id="file-id"))
    bridge.pi.prompt_and_wait = AsyncMock()
    bridge.session.remember_current = AsyncMock()
    bridge.inject_behavior_next = False
    client = AsyncMock()
    queue = paired.clients[client] = asyncio.Queue()
    await paired.transfer(client, b'U{"name":"Foto.jpg","caption":"Ziel?"}\nphoto')
    ack = json.loads(client.send.await_args.args[0])
    card = queue.get_nowait()
    assert ack == dict(queued=True, file=card["id"])
    assert card["role"] == "userfile" and card["text"] == "Foto.jpg"
    assert card["size"] == 5 and card["detail"] == "Ziel?"
    await bridge.jobs._do_prompt(bridge.queue.get_nowait())
    assert "Ziel?\n\nReceived file saved at:" in bridge.pi.prompt_and_wait.await_args.args[0]
    assert queue.get_nowait()["role"] == "draft"
    assert queue.get_nowait()["role"] == "assistant"
    assert queue.empty()
    assert bridge.app.bot.send_document.await_count == int(not app_only)
    if app_only:
        assert not bridge.app.bot.method_calls
    async with serve(paired.connect, "127.0.0.1", 0) as server:
        async with connect(f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}", proxy=None) as ws:
            await ws.send(paired.issue_code())
            history = json.loads(await ws.recv())["history"]
            assert history[0] == card
            assert len(history) == 2 and "saved at:" not in str(history)
    other = AsyncMock()
    await paired.transfer(other, b'U{"name":"Foto.jpg"}\nxyz')
    assert json.loads(other.send.await_args.args[0])["file"] != card["id"]
    await paired.transfer(other, b'U{"name":"empty.txt"}\n')
    assert "error" in json.loads(other.send.await_args.args[0])
    assert paired.db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 2


@pytest.mark.asyncio
async def test_telegram_upload_mirrors_only_the_card_and_caption(paired, bridge):
    msg = SimpleNamespace(document=SimpleNamespace(file_name="Ort.pdf", file_id="doc", file_size=20),
                          caption="Ansehen")
    path = await bridge._download_incoming_file(msg, bridge.app)
    await bridge.jobs.enqueue_file(msg, bridge.app, path)
    item = bridge.queue.get_nowait()
    assert item.attachment and item.prompt.endswith(path)
    assert [tuple(row) for row in paired.db.execute("SELECT role, text, detail FROM messages")] == [
        ("userfile", "Ort.pdf", "Ansehen")]
    assert path in bridge.app.bot.send_message.await_args.args[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["app", "telegram", "confirm"])
async def test_accepted_choice_saved_once_with_question_and_session(paired, bridge, source):
    if source != "telegram":
        await paired.toggle("app")
    bridge.pi.extension_ui_response = AsyncMock()
    await bridge.ui.handle_request({"id": "q", "method": "confirm" if source == "confirm" else "select",
                                    "title": "Wohin?", "message": "Test", "options": ["A", {"label": "B"}]})
    if source == "telegram":
        await bridge.ui.answer_callback(telegram_command(""), bridge.app, "ui:q:1")
    else:
        raw = json.dumps(dict(op="answer", session=3, id="q", answer="no" if source == "confirm" else "2"))
        await paired.packet(AsyncMock(), raw.encode())
        with pytest.raises(ValueError, match="expired"):
            await paired.packet(AsyncMock(), raw.encode())
        assert not bridge.app.bot.method_calls
    bridge.typing_task.cancel()
    assert bridge.pi.extension_ui_response.await_count == 1
    assert paired.question(bridge) is None and not paired.drafts
    restored = Companion(bridge)
    try:
        assert [tuple(row) for row in restored.db.execute("SELECT role, session, text, detail FROM messages")] == [
            ("useranswer", 3, "No" if source == "confirm" else "B", "Wohin?\nTest")]
    finally:
        restored.db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["app", "telegram"])
async def test_configuration_closing_during_response_stays_private(paired, bridge, source):
    if source == "app":
        await paired.toggle("app")
    bridge.configuration_dialog = True
    await bridge.ui.handle_request(dict(id="config", method="select", title="Account", options=["Private"]))
    bridge.pi.extension_ui_response = AsyncMock()

    def close(*args, **kwargs):
        bridge.configuration_dialog = False

    if source == "app":
        bridge.pi.extension_ui_response.side_effect = close
        await bridge.ui.answer("1", bridge.app)
    else:
        bridge.app.bot.edit_message_reply_markup.side_effect = close
        await bridge.ui.answer_callback(telegram_command(""), bridge.app, "ui:config:0")
    assert not bridge.configuration_dialog
    assert bridge.typing_task is None
    bridge.pi.extension_ui_response.assert_awaited_once_with(dict(id="config", value="Private"))
    assert not paired.db.execute("SELECT * FROM messages").fetchall()


@pytest.mark.asyncio
async def test_ephemeral_and_failed_answers_never_enter_history(paired, bridge):
    await paired.toggle("app")
    bridge.pi.extension_ui_response = AsyncMock()
    for method, answer, config in (("select", "1", True), ("select", "/cancel", False),
                                    ("select", "private text", False), ("input", "secret", False)):
        bridge.configuration_dialog = config
        await bridge.ui.handle_request(dict(id="p", method=method, title="Private", options=["Secret"]))
        await bridge.ui.answer(answer, bridge.app)
    await bridge.ui.handle_request(dict(id="p", method="select", title="Failed", options=["Secret"]))
    bridge.pi.extension_ui_response.side_effect = RuntimeError()
    with pytest.raises(RuntimeError):
        await bridge.ui.answer("1", bridge.app)
    bridge.typing_task.cancel()
    assert not paired.db.execute("SELECT * FROM messages").fetchall()


def test_chat_detail_migration_preserves_existing_history(bridge, tmp_path):
    with sqlite3.connect(tmp_path / "companion.sqlite") as db:
        db.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session INTEGER, role TEXT, text TEXT, ts INTEGER)")
        db.execute("INSERT INTO messages VALUES (5, 3, 'user', 'Alt', 7)")
    db.close()
    for _ in range(2):
        adapter = Companion(bridge)
        assert tuple(adapter.db.execute("SELECT * FROM messages").fetchone()) == (5, 3, "user", "Alt", 7, "")
        adapter.db.close()


@pytest.mark.asyncio
async def test_roundtrip(bridge):
    adapter = Companion(bridge)
    bridge.workers.observer = adapter.publish
    code = adapter.issue_code()
    async with serve(adapter.connect, "127.0.0.1", 0) as server:
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        async with connect(url, proxy=None) as ws:
            await ws.send(code)
            welcome = json.loads(await ws.recv())
            assert welcome["history"] == []
            assert not adapter.authenticate(code)
            await ws.send("/unpair")
            assert "error" in json.loads(await ws.recv())
            await ws.send("Hallo")
            assert json.loads(await ws.recv())["queued"]
            item = await asyncio.wait_for(bridge.queue.get(), 1)
            assert item.prompt == "Hallo"
            bridge.replies.send.assert_awaited_once()
            bridge.pi.prompt_and_wait = AsyncMock()
            bridge.session.remember_current = AsyncMock()
            bridge.inject_behavior_next = False
            bridge.main_chat_id = None
            bridge.replies.current_text = "**Antwort**"
            await bridge.jobs._do_prompt(item)
            assert json.loads(await ws.recv())["text"] == "Hallo"
            assert json.loads(await ws.recv())["role"] == "draft"
            assert json.loads(await ws.recv())["text"] == "**Antwort**"
        adapter.publish(bridge, "draft", "temporary")
        adapter.publish(bridge, "assistant", "offline")
        async with connect(url, proxy=None) as ws:
            await ws.send(welcome["token"])
            history = json.loads(await ws.recv())["history"]
            assert [row["text"] for row in history] == ["Hallo", "**Antwort**", "offline"]
            assert all(row["session"] == 3 for row in history)
        async with connect(url, proxy=None) as ws:
            await ws.send(code)
            with pytest.raises(ConnectionClosedError):
                await ws.recv()
            assert ws.close_code == 4001
    adapter.db.close()


@pytest.mark.asyncio
async def test_slash_routing_and_first_prompt(bridge):
    adapter = Companion(bridge)
    bridge.workers.observer = adapter.publish
    bridge.pi.proc = object()
    bridge.pi.send = AsyncMock(return_value={"data": {"commands": [
        {"name": "skill:oai", "source": "skill", "description": "OpenAI"},
        {"name": "skill:new", "source": "skill"},
        {"name": "skill:toggle", "source": "skill"},
        {"name": "toggle", "source": "extension"},
        {"name": "skill:search", "source": "skill"},
        {"name": "search", "source": "extension"},
        {"name": "thinking", "source": "extension"},
    ]}})
    await adapter.menu.refresh(bridge)
    names = [c["name"] for c in adapter.menu.items]
    assert len(set(names)) == len(names)
    assert {"/new", "/oai", "/skill:new", "/search", "/skill:search", "/connect",
            "/toggle", "/skill:toggle"} <= set(names)
    ws = AsyncMock()
    await adapter.packet(ws, b'{"op":"message","text":"/new","request":7}')
    ws.send.assert_awaited_with(json.dumps({"queued": True, "request": 7}))
    item = bridge.queue.get_nowait()
    assert item.command == "/new"
    bridge.sessions[3] = "third.jsonl"
    bridge.pi.new_session = AsyncMock()
    bridge.pi.get_state = AsyncMock(return_value={"sessionFile": "fourth.jsonl"})
    await bridge.jobs._process_work_item(item)
    assert adapter.sessions()["active"] == 4
    assert adapter.db.execute("SELECT text FROM messages ORDER BY id DESC").fetchone()[0] == "Started a new pi session."
    assert not adapter.drafts
    await adapter.route(ws, "/oai\nHallo")
    item = bridge.queue.get_nowait()
    assert item.prompt == "/oai Hallo" and item.invocation == "/skill:oai Hallo"
    bridge.store.load_behavior = lambda: None
    bridge.behavior_prompt = "Instructions"
    assert bridge.jobs._build_prompt(item) == "/skill:oai Instructions\n\nUser prompt:\nHallo"
    await adapter.route(ws, "/unknown test")
    assert bridge.jobs._build_prompt(bridge.queue.get_nowait()) == "/unknown test"
    await adapter.route(ws, "/search foo")
    bridge.pi.prompt_and_wait = AsyncMock()
    await bridge.jobs._process_work_item(bridge.queue.get_nowait())
    bridge.pi.prompt_and_wait.assert_awaited_once_with("/search foo", timeout=None)
    await adapter.route(ws, "/connect openrouter")
    assert bridge.queue.get_nowait().command == "/connect"
    assert not any("openrouter" in r[0] for r in adapter.db.execute("SELECT text FROM messages"))
    adapter.db.close()


@pytest.mark.asyncio
async def test_progress_transient_and_dialog_answer(bridge):
    from pilot.models import ReplyHandle
    adapter = Companion(bridge)
    bridge.workers.observer = adapter.publish
    bridge.replies.update_reply = AsyncMock()
    bridge.replies.current_reply = ReplyHandle(123, 123)
    bridge.replies.current_thinking = "Verfügbare Optionen vergleichen"
    bridge.replies.current_status = "Thinking…"
    await bridge.replies.refresh(force=True)
    assert adapter.drafts[3]["text"] == bridge.replies.current_thinking
    assert adapter.drafts[3]["phase"] == "thinking"
    bridge.replies.current_text = "Erste Zeile"
    await bridge.replies.refresh(force=True)
    assert adapter.drafts[3]["phase"] == "writing"
    assert adapter.drafts[3]["text"] == bridge.replies.current_text
    bridge.replies.current_reply = None
    await bridge.replies.send_final_reply("<think>private</think>Fertig")
    assert not adapter.drafts
    bridge.configuration_dialog = True
    bridge.pi.extension_ui_response = AsyncMock()
    await bridge.ui.handle_request({"id": "i", "method": "input", "title": "API key"})
    assert adapter.question(bridge)["secure"]
    await adapter.packet(AsyncMock(), b'{"op":"answer","id":"i","session":3,"answer":"dummy-secret"}')
    bridge.pi.extension_ui_response.assert_awaited_once_with({"id": "i", "value": "dummy-secret"})
    assert adapter.question(bridge) is None
    assert [r[0] for r in adapter.db.execute("SELECT text FROM messages")] == ["Fertig"]
    adapter.db.close()


@pytest.mark.asyncio
async def test_waiting_text_is_transient_and_promoted_by_id(paired, bridge):
    ws = AsyncMock()
    events = paired.clients[ws] = asyncio.Queue()
    paired.modern.add(ws)
    bridge.busy = True
    await paired.route(ws, "Gleich", request=4)
    assert json.loads(ws.send.await_args.args[0]) == {"queued": True, "request": 4}
    await bridge.jobs.enqueue_text("Gleich", bridge.app)
    first, second = events.get_nowait(), events.get_nowait()
    prompt = first["queuedPrompt"]
    key = prompt["queueId"]
    assert isinstance(key, str) and key and key != second["queuedPrompt"]["queueId"]
    assert first == {"waiting": 1, "session": 3, "queuedPrompt": {
        "queueId": key, "role": "user", "text": "Gleich", "session": 3, "ts": prompt["ts"],
    }}
    assert second["waiting"] == 2
    assert not paired.db.execute("SELECT * FROM messages").fetchall()

    bridge.pi.prompt_and_wait = AsyncMock()
    bridge.session.remember_current = AsyncMock()
    bridge.replies.send_final_reply = AsyncMock()
    bridge.inject_behavior_next = False
    bridge.main_chat_id = None
    await bridge.jobs._do_prompt(bridge.queue.get_nowait())
    started = events.get_nowait()
    assert started["role"] == "user" and started["text"] == "Gleich" and started["queueId"] == key
    assert list(paired.queued_prompts.values()) == [second["queuedPrompt"]]
    assert [r["text"] for r in paired.db.execute("SELECT * FROM messages")] == ["Gleich"]


@pytest.mark.asyncio
async def test_waiting_text_resyncs_on_connect_and_hello(paired, bridge):
    await paired.route(AsyncMock(), "Sofort")
    assert not paired.queued_prompts
    await paired.route(AsyncMock(), "Danach")  # The worker hasn't picked up the first message yet.
    async with serve(paired.connect, "127.0.0.1", 0) as server:
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        async with connect(url, proxy=None) as ws:
            await ws.send(paired.issue_code())
            welcome = json.loads(await ws.recv())
            assert welcome["history"] == []
            prompt, = welcome["queuedPrompts"]
            assert prompt["text"] == "Danach"
            await bridge.jobs.enqueue_text("Noch später", bridge.app)
            await ws.send(b'{"op":"hello"}')
            hello = json.loads(await ws.recv())
            assert hello["queuedPrompts"][0] == prompt
            assert hello["queuedPrompts"][1]["text"] == "Noch später"


@pytest.mark.asyncio
async def test_stop_cancels_only_own_waiting_text(paired, bridge):
    other = bridge.parallel_worker()
    other.active_session_no = 7
    bridge.sessions[7] = "background.jsonl"
    other.busy = bridge.busy = True
    await other.jobs.enqueue_text("Andere Session", bridge.app)
    ws = AsyncMock()
    events = paired.clients[ws] = asyncio.Queue()
    paired.modern.add(ws)
    await bridge.jobs.enqueue_file(SimpleNamespace(caption="privat"), bridge.app, "/tmp/private")
    assert events.get_nowait() == {"waiting": 1, "session": 3}
    await paired.route(ws, "Zwei")
    await paired.route(ws, "Drei")
    keys = [events.get_nowait()["queuedPrompt"]["queueId"] for _ in range(2)]
    bridge.jobs.abort_or_restart = AsyncMock(return_value=False)
    await paired.route(ws, "/stop")
    assert events.get_nowait()["role"] == "usercommand"
    assert events.get_nowait() == {"waiting": 0, "session": 3, "cancelled": keys}
    remaining, = paired.queued_prompts.values()
    assert remaining["session"] == 7


@pytest.mark.asyncio
async def test_busy_commands_only_emit_transient_queue_feedback(bridge):
    adapter = Companion(bridge)
    bridge.workers.observer = adapter.publish
    bridge.busy = True
    ws = AsyncMock()
    events = adapter.clients[ws] = asyncio.Queue()
    adapter.modern.add(ws)
    await adapter.route(ws, "/new")
    assert events.get_nowait()["role"] == "usercommand"
    assert events.get_nowait() == {"waiting": 1, "session": 3}
    assert events.empty()
    assert [r["text"] for r in adapter.db.execute("SELECT text FROM messages")] == ["/new"]
    adapter.db.close()


@pytest.mark.asyncio
async def test_unpair_during_handshake(bridge):
    adapter = Companion(bridge)
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=123), effective_chat=SimpleNamespace(id=123),
        message=SimpleNamespace(text="/unpair", reply_text=AsyncMock()),
    )
    async def revoke():
        with pytest.raises(ApplicationHandlerStop):
            await adapter.command(update, None)
    adapter.load_titles = revoke
    ws = AsyncMock()
    ws.recv.return_value = adapter.issue_code()
    await adapter.connect(ws)
    ws.close.assert_awaited_once_with(4001, "Revoked")
    ws.send.assert_not_awaited()
    adapter.db.close()


@pytest.mark.asyncio
async def test_file_info_and_ordered_stream(bridge):
    adapter = Companion(bridge)
    ws = AsyncMock()
    ws.close_code = None
    payload = b"x" * 170123
    download = AsyncMock(return_value=payload)
    bridge.app.bot.get_file.return_value = SimpleNamespace(file_size=len(payload), download_as_bytearray=download)
    adapter.attachment(bridge, "ref", "file.dat")
    await adapter.packet(ws, b'{"op":"fileInfo","file":1}')
    await adapter.downloads.tasks[(ws, 1)]
    assert json.loads(ws.send.await_args.args[0])["size"] == len(payload)
    download.assert_not_awaited()
    ws.send.reset_mock()
    await adapter.packet(ws, b'{"op":"download","file":1}')
    await adapter.downloads.tasks[(ws, 1)]
    frames = [c.args[0] for c in ws.send.await_args_list]
    assert json.loads(frames[0])["size"] == len(payload)
    assert json.loads(frames[-1])["fileEvent"] == "done"
    data = b""
    for frame in frames[1:-1]:
        header, block = frame.split(b"\n", 1)
        assert header == f"F1,{len(data)},{len(payload)}".encode()
        data += block
    assert data == payload
    await adapter.packet(ws, b'{"op":"download","file":1}')
    job = adapter.downloads.tasks[(ws, 1)]
    await adapter.packet(ws, b'{"op":"cancelDownload","file":1}')
    await asyncio.gather(job, return_exceptions=True)
    assert job.cancelled() and not adapter.downloads.tasks
    adapter.db.close()


@pytest.mark.asyncio
async def test_views_follow_file_and_explicit_close(bridge):
    bridge.sessions = {3: "first.jsonl", 4: "second.jsonl"}
    adapter = Companion(bridge)
    ui = adapter.interactive
    for mode in ("inline", "window"):
        await ui.agent(3, dict(command="render_ui", title=mode, mode=mode, format="html", content="<b>One</b>"))
    original = ui.snapshot()["views"]
    assert [bool(row["message"]) for row in original] == [True, False]
    bridge.active_session_no = 4
    assert not ui.snapshot()["views"]
    ui.close(original[0]["id"])
    adapter.db.close()
    bridge.sessions = {1: "first.jsonl", 2: "second.jsonl"}
    bridge.active_session_no = 1
    adapter = Companion(bridge)
    ui = adapter.interactive
    assert ui.snapshot()["views"] == original
    assert ui.session("second.jsonl") == 2
    with pytest.raises(ValueError):
        ui.session(None)
    for view in original:
        ui.close(view["id"])
    assert not ui.snapshot()["views"]
    assert not adapter.db.execute("SELECT * FROM messages").fetchall()
    adapter.db.close()


@pytest.mark.asyncio
async def test_inline_view_is_still_accessible_after_history_eviction(bridge):
    bridge.sessions = {3: "first.jsonl"}
    adapter = Companion(bridge)
    ui = adapter.interactive
    await ui.agent(3, dict(command="render_ui", title="Chart", mode="inline", format="html", content="Chart"))
    assert ui.snapshot()["views"][0]["message"] == 1
    adapter.attachment(bridge, "attachment", "example.txt")
    with adapter.db:
        for _ in range(200):
            adapter.record(dict(session=3, role="assistant", text="test", ts=1))
    assert adapter.db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
    view, = ui.snapshot()["views"]
    assert view["message"] is None
    ui.close(view["id"])
    assert not ui.snapshot()["views"]
    adapter.db.close()


def test_vault_keeps_distinct_https_origins_separate():
    from companion.vault import https_origin
    assert https_origin("https://faß.de") == "https://xn--fa-hia.de"
    assert https_origin("https://faß.de") != https_origin("https://fass.de")
    assert https_origin("https://[::1]:8443/") == "https://[::1]:8443"
    for bad in ["https://example.test?", "https://exa\x00mple.test", "https://[::1]other.test"]:
        with pytest.raises(ValueError):
            https_origin(bad)


@pytest.mark.asyncio
async def test_google_from_admin_import_to_paired_app_and_agent(paired, tmp_path, monkeypatch):
    from companion import google_auth, google_api
    from companion.__main__ import configure_google

    ui = paired.interactive
    monkeypatch.setattr(ui.vault, "keys", tmp_path / "keys")
    ui.google = google_auth.GoogleAuth(ui.vault)
    monkeypatch.setenv("PILOT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PILOT_KEY_DIR", str(ui.vault.keys))
    with pytest.raises(ValueError, match="Web application"):
        configure_google(io.StringIO('{"installed":{"client_secret":"wrong-client"}}'))
    client = "123-test.apps.googleusercontent.com"
    configure_google(io.StringIO(json.dumps({"web": {"client_id": client, "client_secret": "app-secret"}})))
    ws = AsyncMock()

    async def app(op, **params):
        await paired.packet(ws, json.dumps(dict(op=op, **params)).encode())
        return json.loads(ws.send.call_args.args[0])

    async def agent(action, path="third.jsonl"):
        reader, writer = AsyncMock(), Mock()
        reader.readline.return_value = json.dumps(dict(command="google", action=action, sessionFile=path)).encode()
        await paired.browser.skill(reader, writer)
        return json.loads(writer.write.call_args.args[0])

    assert (await app("googleStatus"))["google"]["clientId"] == client
    responses = AsyncMock(side_effect=[
        dict(access_token="access-secret", refresh_token="refresh-secret", expires_in=3600,
             scope="https://www.googleapis.com/auth/calendar.events.readonly"),
        dict(sub="123", email="owner@example.test", email_verified=True), None])
    monkeypatch.setattr(google_auth, "_request", responses)
    reply = await app("googleConnect", code="code-secret", scopes=["calendarRead", "gmailRead"])
    assert reply["google"]["scopes"] == ["calendarRead"]
    status = await agent("status")
    assert status["connected"] and status["configured"] and "clientId" not in status
    assert not (await agent("status", "foreign.jsonl"))["ok"]
    execute = AsyncMock(return_value={"items": []})
    monkeypatch.setattr(google_api, "execute", execute)
    assert not (await agent("gmail-read"))["ok"]
    execute.assert_not_awaited()
    assert (await agent("calendar-list")) == {"ok": True, "items": []}
    assert execute.await_args.args[1] == "access-secret"
    assert not (await app("googleDisconnect"))["google"]["connected"]
    assert not (await agent("calendar-list"))["ok"]
    assert "secret" not in str(ws.send.call_args_list) + str(status)
    assert not paired.db.execute("SELECT id FROM messages").fetchall()


@pytest.mark.asyncio
async def test_vault_authorization_and_origin(bridge, tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    monkeypatch.setenv("PILOT_KEY_DIR", str(tmp_path / "keys"))
    bridge.sessions[3] = "first.jsonl"
    adapter = Companion(bridge)
    ws = AsyncMock()
    adapter.modern.add(ws)
    ui = adapter.interactive
    params = dict(command="login_vault", action="save", user="dummy", origin="https://EXAMPLE.test:443", password="dummy-secret")
    for answer in (False, True):
        job = asyncio.create_task(ui.agent(3, params))
        await asyncio.sleep(0)
        entry, = ui.snapshot()["proposals"]
        assert "dummy-secret" not in json.dumps(entry)
        assert not ui.vault.list()
        await ui.control(ws, dict(op="approveVault", id=entry["id"], allow=answer))
        assert await job == {"saved": answer}
    assert b"dummy-secret" not in ui.vault.path.read_bytes()
    assert b"example.test" not in ui.vault.path.read_bytes()
    info = await ui.agent(3, dict(command="login_vault", origin="https://example.test", action="lookup"))
    entry, = info["accounts"]
    assert "password" not in entry
    for bad in ["http://example.test", "https://sub.example.test", "https://example.test:444",
                "https://user@example.test", "https://example.test/login", "https://example.test\\@other.test"]:
        with pytest.raises(ValueError):
            ui.vault.get(entry["id"], bad)
    assert ui.vault.save("https://example.test", "dummy", "changed") == entry["id"]
    assert ui.vault.get(entry["id"], entry["origin"])["password"] == "changed"
    ui.vault.delete(entry["id"])
    assert not ui.vault.list()
    adapter.db.close()


def test_observer_failure_isolated(bridge):
    adapter = Companion(bridge)
    bridge.workers.observer = adapter.publish
    adapter.db.close()
    bridge.workers.publish(bridge, "assistant", "still delivered to Telegram")


def test_expired_code_and_device_persistence(bridge):
    adapter = Companion(bridge)
    code = adapter.issue_code()
    adapter.expires = 0
    assert adapter.authenticate(code) is None
    token = adapter.authenticate(adapter.issue_code())["token"]
    adapter.db.close()
    restarted = Companion(bridge)
    assert restarted.authenticate(token) == {}
    restarted.db.close()


@pytest.mark.asyncio
async def test_files_titles_and_owner_delivery(bridge, tmp_path):
    session = tmp_path / "session.jsonl"
    session.write_text(json.dumps({"type": "message", "message": {"role": "user", "content": [
        {"type": "text", "text": "My holiday"}]}}))
    bridge.sessions[3] = str(session)
    adapter = Companion(bridge)
    await adapter.load_titles()
    assert adapter.sessions()["sessions"]["3"] == "My holiday"
    ws = AsyncMock()
    bridge.app.bot.send_document.return_value = SimpleNamespace(document=SimpleNamespace(file_id="telegram-ref"))
    bridge.app.bot.get_file.return_value = SimpleNamespace(file_size=3, download_as_bytearray=AsyncMock(return_value=b"abc"))
    await adapter.transfer(ws, b'U{"name":"../report.pdf","caption":"read"}\nabc')
    assert (await bridge.queue.get()).prompt.startswith("read\n")
    assert next(bridge.files_received_dir.glob("*-report.pdf")).read_bytes() == b"abc"
    await adapter.transfer(ws, b"D1")
    ws.send.assert_awaited_with(b"D1\nabc")
    await adapter.transfer(ws, b"D1000")
    assert "error" in json.loads(ws.send.await_args.args[0])
    assert bridge.app.bot.get_file.await_count == 1
    adapter.db.close()


@pytest.mark.asyncio
async def test_owner_only_and_live_revocation(bridge):
    adapter = Companion(bridge)
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=42), effective_chat=SimpleNamespace(id=123),
        message=SimpleNamespace(text="/pair", reply_text=AsyncMock()),
    )
    await adapter.command(update, None)
    assert not adapter.code
    update.effective_user.id = 123
    with pytest.raises(ApplicationHandlerStop):
        await adapter.command(update, None)
    async with serve(adapter.connect, "127.0.0.1", 0) as server:
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        async with connect(url, proxy=None) as ws:
            await ws.send(adapter.code)
            token = json.loads(await ws.recv())["token"]
            update.message.text = "/unpair"
            with pytest.raises(ApplicationHandlerStop):
                await adapter.command(update, None)
            await asyncio.wait_for(ws.wait_closed(), 1)
            assert ws.close_code == 4001
            assert adapter.authenticate(token) is None
    adapter.db.close()


@pytest.mark.asyncio
async def test_cronjobs_read_only_snapshot(paired, tmp_path):
    ws = AsyncMock()
    path = tmp_path / "cronjobs.json"

    async def fetch():
        await paired.packet(ws, b'{"op":"cronjobs"}')
        return json.loads(ws.send.await_args.args[0])["cronjobs"]

    assert await fetch() == []
    assert not path.exists()
    job = dict(id="abc", name="", schedule="@daily", enabled=False, prompt="Wetter prüfen", last_status="private")
    for data in ([job], {"cronjobs": [job]}):
        path.write_text(json.dumps(data))
        assert await fetch() == [dict(name="abc", schedule="@daily", enabled=False, prompt="Wetter prüfen")]
        assert json.loads(path.read_text()) == data
    path.write_text("{")
    assert await fetch() is None


@pytest.mark.asyncio
async def test_message_can_switch_to_background_session(paired, bridge):
    background = bridge.parallel_worker()
    background.active_session_no = 7
    bridge.sessions[7] = "background.jsonl"
    bridge.workers.live.add(background)
    ws = AsyncMock()
    await paired.packet(ws, b'{"op":"message","text":"/session 7","request":1}')
    assert bridge.workers.active is background
    assert paired.sessions()["active"] == 7
    assert json.loads(ws.send.await_args.args[0]) == {"queued": True, "request": 1}


@pytest.mark.asyncio
async def test_startup_is_recorded_once_across_reconnects(paired, bridge):
    await paired.toggle("app")
    await bridge._announce_start()
    bridge.app.bot.send_message.assert_not_awaited()
    async with serve(paired.connect, "127.0.0.1", 0) as server:
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        key = paired.issue_code()
        for _ in range(2):
            async with connect(url, proxy=None) as ws:
                await ws.send(key)
                data = json.loads(await ws.recv())
                key = data.get("token", key)
                assert [(m["role"], m["text"]) for m in data["history"]] == [("startup", "pi.lot started")]
    await paired.toggle("telegram")
    await bridge._announce_start()
    bridge.app.bot.send_message.assert_awaited_once()
    assert paired.db.execute("SELECT COUNT(*) FROM messages WHERE role='startup'").fetchone()[0] == 1
