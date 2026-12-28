"""The Android transport can run without any Telegram credentials or client."""
import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from pilot import config
from pilot.app import PilotApp

pytest.importorskip("websockets", minversion="15")
companion = pytest.importorskip("companion")


@pytest.fixture
def android(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "load_dotenv", lambda: None)
    monkeypatch.setattr(config, "DEFAULT_BEHAVIOR_PATH", str(tmp_path / "BEHAVIOR.md"))
    for name in ("TELEGRAM_BOT_TOKEN", "BOT_TOKEN", "PILOT_COMPANION"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PILOT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PILOT_WORKDIR", str(tmp_path))
    monkeypatch.setenv("PI_CODING_AGENT_SESSION_DIR", str(tmp_path / "pi-sessions"))
    monkeypatch.setenv("PILOT_ANDROID_ONLY", "1")
    (tmp_path / "contacts.json").write_text("unreadable Telegram state")
    app = PilotApp(config.load_config())
    app.pi = AsyncMock(proc=None)
    app.pi.get_state.return_value = {"sessionFile": str(tmp_path / "chat.jsonl")}
    return app


@pytest.fixture
def chat(android):
    android.active_session_no = 1
    android.sessions[1] = android.pi.get_state.return_value["sessionFile"]
    transport = companion.Companion(android)
    transport.attach()
    yield transport
    transport.db.close()


@pytest.mark.asyncio
async def test_token_optional_only_for_standalone_and_companion_required(android, monkeypatch):
    assert not android.cfg.telegram_bot_token and android.main_chat_id is None
    monkeypatch.setenv("PILOT_TELEGRAM_FILE_OUTBOX", "")
    monkeypatch.setattr("pilot.app.ApplicationBuilder", Mock(side_effect=AssertionError))
    monkeypatch.setattr(companion, "start", AsyncMock(side_effect=OSError("cannot bind")))
    with pytest.raises(OSError, match="cannot bind"):
        await android.run()
    assert android.app is None and not android.delivery_ready
    monkeypatch.delenv("PILOT_ANDROID_ONLY")
    with pytest.raises(RuntimeError, match="TELEGRAM_BOT_TOKEN"):
        config.load_config()


@pytest.mark.asyncio
async def test_local_pairing_and_revocation(android, tmp_path, monkeypatch):
    from websockets.asyncio.server import serve
    from websockets.asyncio.client import connect

    monkeypatch.chdir(tmp_path)  # Keep the Unix socket path below the macOS length limit.
    path = Path("private/pair.sock")
    monkeypatch.setattr(companion, "PAIR_SOCKET", path)
    monkeypatch.setattr(companion, "serve", lambda handler, *_a, **kw: serve(handler, "127.0.0.1", 0, **kw))
    monkeypatch.setattr(companion.Browser, "start", AsyncMock())

    async def local(command):
        reader, writer = await asyncio.open_unix_connection(path)
        writer.write(command + b"\n")
        response = await asyncio.wait_for(reader.readline(), 3)
        writer.close()
        await writer.wait_closed()
        return response.decode().strip()

    transport = await companion.start(android)
    async with transport.pairing, transport.server:
        assert path.stat().st_mode & 0o777 == 0o600
        code = await local(b"pair")
        transport.attachment(android, "old-file-id", "old.txt", size=5)
        port = transport.server.sockets[0].getsockname()[1]
        async with connect(f"ws://127.0.0.1:{port}", proxy=None) as ws:
            await ws.send(code)
            hello = json.loads(await ws.recv())
            assert hello["androidOnly"] and hello["appAlertsAfter"] >= 0
            assert hello["history"][0]["telegramOnly"] and "old-file-id" not in str(hello)
            assert not {c["name"] for c in hello["commands"]} & {"/toggle", "/users", "/adduser", "/removeuser"}
            assert transport.authenticate(code) is None
            assert transport.authenticate(hello["token"]) == {}
            await ws.send("/pair")
            assert "error" in json.loads(await ws.recv())
            pending = await local(b"pair")
            assert "revoked" in await local(b"unpair")
            await asyncio.wait_for(ws.wait_closed(), 3)
            assert ws.close_code == 4001
            assert transport.authenticate(hello["token"]) is transport.authenticate(pending) is None
            assert android.workers.app_only
    transport.db.close()


@pytest.mark.asyncio
async def test_prompt_stream_commands_and_questions(android, chat):
    ws = AsyncMock()
    events = chat.clients[ws] = asyncio.Queue()
    chat.modern.add(ws)
    await chat.route(ws, "/toggle telegram")
    await chat.route(ws, "/help")
    assert android.workers.app_only and android.parallel_worker().delivery_ready
    assert "/users" not in chat.db.execute("SELECT text FROM messages ORDER BY id DESC").fetchone()[0]

    async def stream(*args, **kwargs):
        await android.events.on_pi_event({"type": "message_update",
            "assistantMessageEvent": {"type": "text_delta", "delta": "Hallo"}})
        assert chat.drafts[1]["text"] == "Hallo"

    android.pi.prompt_and_wait.side_effect = stream
    await chat.route(ws, "Test")
    await android.jobs._process_work_item(android.queue.get_nowait())
    assert not chat.drafts
    assert chat.db.execute("SELECT text FROM messages WHERE role='assistant'").fetchone()[0] == "Hallo"
    await chat.route(ws, "/new")
    await android.jobs._process_work_item(android.queue.get_nowait())
    android.pi.new_session.assert_awaited_once()

    android.configuration_dialog = True
    await android.ui.handle_request({"id": "q", "method": "input", "title": "Key"})
    assert chat.question(android)["secure"]
    await chat.packet(ws, b'{"op":"answer","session":1,"id":"q","answer":"private"}')
    android.pi.extension_ui_response.assert_awaited_once_with({"id": "q", "value": "private"})
    assert not chat.db.execute("SELECT 1 FROM messages WHERE text LIKE '%private%'").fetchone()
    assert not events.empty()


@pytest.mark.asyncio
async def test_local_files_and_prompt_inbox(android, chat, tmp_path):
    ws = AsyncMock()
    await chat.transfer(ws, b'U{"name":"in.txt"}\nhello')
    mid = json.loads(ws.send.await_args.args[0])["file"]
    assert await chat.downloads.source(None, mid) == (b"hello", 5)
    assert android.queue.get_nowait().attachment
    out = tmp_path / "out.txt"
    out.write_bytes(b"from app")
    android.telegram_file_outbox_dir.mkdir()
    (android.telegram_file_outbox_dir / "item.json").write_text(json.dumps({"path": str(out)}))
    await android.outbox.process()
    assert await chat.downloads.source(None, mid + 1) == (b"from app", 8)
    android.prompt_inbox_dir.mkdir()
    (android.prompt_inbox_dir / "prompt.json").write_text('{"prompt":"next"}')
    await android.inbox.process()
    assert android.queue.get_nowait().prompt == "next"
