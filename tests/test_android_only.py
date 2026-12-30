"""The Android transport can run without any Telegram credentials or client."""
import asyncio
import json
import os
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
    for name in ("TELEGRAM_BOT_TOKEN", "BOT_TOKEN", "PILOT_COMPANION", "PILOT_ANDROID_ONLY", "PILOT_MODE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PILOT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PILOT_WORKDIR", str(tmp_path))
    monkeypatch.setenv("PI_CODING_AGENT_SESSION_DIR", str(tmp_path / "pi-sessions"))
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
async def test_no_token_starts_android_and_requires_companion(android, monkeypatch):
    assert not android.cfg.telegram_bot_token and android.main_chat_id is None
    monkeypatch.setenv("PILOT_TELEGRAM_FILE_OUTBOX", "")
    monkeypatch.setenv("PILOT_ANDROID_ONLY", "")
    monkeypatch.setattr("pilot.app.ApplicationBuilder", Mock(side_effect=AssertionError))
    monkeypatch.setattr(companion, "start", AsyncMock(side_effect=OSError("cannot bind")))
    with pytest.raises(OSError, match="cannot bind"):
        await android.run()
    assert android.app is None and not android.delivery_ready
    assert os.environ["PILOT_ANDROID_ONLY"] == "1"


@pytest.mark.parametrize("env,expected", [
    ({}, "android"),
    ({"PILOT_COMPANION": "1"}, "android"),
    ({"BOT_TOKEN": "test"}, "telegram"),
    ({"TELEGRAM_BOT_TOKEN": "test", "PILOT_COMPANION": "1"}, "both"),
    ({"TELEGRAM_BOT_TOKEN": "test", "PILOT_ANDROID_ONLY": "1"}, "android"),
    ({"PILOT_MODE": "android", "BOT_TOKEN": "test"}, "android"),
    ({"PILOT_MODE": "both", "BOT_TOKEN": "test", "PILOT_ANDROID_ONLY": "1"}, "both"),
    ({"PILOT_MODE": "telegram", "BOT_TOKEN": "test", "PILOT_COMPANION": "1"}, "telegram"),
])
def test_chat_mode(android, monkeypatch, env, expected):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    cfg = config.load_config()
    assert cfg.mode == expected
    assert cfg.telegram_bot_token == ("" if expected == "android" else "test")


def test_restored_workspace_cannot_enable_telegram(android, monkeypatch, tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(dict(telegram_bot_token="old", main_user_id=42, main_chat_id=123)))
    app = PilotApp(config.load_config())
    assert app.main_user_id is app.main_chat_id is app.contacts is None
    assert not app.cfg.telegram_bot_token and app.cfg.android_only
    app.store.save_config()
    for mode in ("telegram", "both", "typo"):
        monkeypatch.setenv("PILOT_MODE", mode)
        with pytest.raises(ValueError, match="PILOT_MODE"):
            config.load_config()
    monkeypatch.setenv("PILOT_MODE", "telegram")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "new")
    cfg = config.load_config()
    assert (cfg.main_user_id, cfg.main_chat_id) == (42, 123)
    assert cfg.telegram_bot_token == "new"
    assert not {"telegram_bot_token", "mode", "android_only"} & json.loads(path.read_text()).keys()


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


def test_serve_target_keeps_unrelated_services_and_rejects_public_route():
    from companion.__main__ import serve_target

    host = "server.example.ts.net:8443"
    status = {"TCP": {"8443": {"HTTPS": True}}, "Web": {host: {
        "Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}
    }}}
    assert serve_target({}) == "8443"
    assert serve_target(None) == "8443"
    assert serve_target(status) == "8444"
    assert serve_target({"Foreground": {"abc": status}}) == "8444"
    status["Web"][host]["Handlers"]["/"]["Proxy"] = "http://127.0.0.1:8765"
    assert serve_target(status) == f"https://{host}/"
    status["AllowFunnel"] = {host: True}
    with pytest.raises(ValueError, match="Funnel"):
        serve_target(status)


def test_pair_url_requires_https_without_embedded_secrets():
    from companion.__main__ import server_url

    assert server_url("https://server.example:8443/chat") == "https://server.example:8443/chat"
    for url in ("http://server", "https://a@b", "https://a?key=test", "https://a#code", "https://a b", "https://a:0"):
        with pytest.raises(ValueError):
            server_url(url)
