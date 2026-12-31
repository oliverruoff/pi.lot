"""Exercise the actual skill and headless browser in the optional Docker image."""
import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

pytest_asyncio = pytest.importorskip("pytest_asyncio")
pytest.importorskip("playwright.async_api")
pytest.importorskip("companion")
from companion import Companion
from companion.browser import Browser, LOGIN_FORM
from companion.vault import Vault
from pilot.app import PilotApp
from pilot.config import Config


class Viewer:
    def __init__(self):
        self.frames = asyncio.Queue()
        self.events = []

    async def send(self, value):
        if isinstance(value, bytes):
            self.frames.put_nowait(value)
        else:
            self.events.append(json.loads(value))


@pytest_asyncio.fixture
async def login_browser(tmp_path):
    from playwright.async_api import Error, async_playwright

    async with async_playwright() as engine:
        try:
            browser = await engine.chromium.launch()
        except Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Chromium is not installed")
            raise
        page = await browser.new_page()
        viewer = Viewer()
        live = Browser(tmp_path, SimpleNamespace(active=0, vault=Vault(tmp_path, tmp_path / "keys")))
        win = live.register(page, "test", 0)

        async def control(op, **fields):
            await live.control(viewer, json.dumps(dict(op=op, id=win.id, **fields)))

        await control("watch")
        try:
            yield live, win, viewer, control
        finally:
            await live.disconnect(viewer)
            await browser.close()


@pytest.mark.asyncio
async def test_google_sign_in_and_vault_reuse(login_browser):
    live, win, viewer, control = login_browser
    page = win.page
    origin = "https://accounts.google.com"
    requests = []

    async def serve(route):
        req = route.request
        requests.append((req.url, req.post_data))
        if req.url == origin + "/login":
            # Google's name="action" submit button masks the form's action property.
            body = """<form method=post action="/challenge/pwd">
                <input id=identifierId name=identifier autocomplete=username>
                <input name=hiddenPassword type=password style="display:none">
                <button id=identifierNext name=action>Next</button></form>"""
        elif req.url == origin + "/challenge/pwd":
            body = """<form method=post action="/done"><input name=Passwd type=password>
                <button id=passwordNext name=action>Weiter</button></form>"""
        else:
            body = "<h1>Inbox</h1>"
        await route.fulfill(content_type="text/html", body=body)

    await page.route("**/*", serve)
    for saved in (False, True):
        await page.goto(origin + "/login")
        viewer.events.clear()
        job = asyncio.create_task(live.handoff(win, True))
        if not saved:
            async with asyncio.timeout(4):
                while not win.login:
                    await asyncio.sleep(.02)
            await control("login", origin=origin, user="dummy", password="sample", remember=True)
        await asyncio.wait_for(job, 7)
        assert page.url == origin + "/done"
        assert not win.owner and win.released.is_set()
        assert "identifier=dummy" in requests[-2][1] and "sample" not in requests[-2][1]
        assert "Passwd=sample" in requests[-1][1]
        assert "sample" not in json.dumps(viewer.events)
        if saved:
            assert not any(w["login"] and not w["busy"] for e in viewer.events for w in e.get("windows", []))
        assert len(live.interactive.vault.list(origin)) == 1
    assert len(requests) == 6


@pytest.mark.asyncio
async def test_manual_next_verification_and_multiple_accounts(login_browser):
    live, win, viewer, control = login_browser
    page = win.page
    origin = "https://example.test"
    vault = live.interactive.vault
    vault.save(origin, "other", "other-secret")
    key = vault.save(origin, "dummy", "sample")
    await page.route("**/*", lambda route: route.fulfill(content_type="text/html", body="""
        <input autocomplete=username><input type=password hidden>
        <a onclick="document.querySelector('[type=password]').hidden=false">Next</a>"""))
    await page.goto(origin)
    job = asyncio.create_task(live.handoff(win, True))
    async with asyncio.timeout(4):
        while not win.login:
            await asyncio.sleep(.02)
    assert not win.owner
    await control("login", origin=origin, entry=key)
    await page.wait_for_function("document.querySelector('input').value === 'dummy'", timeout=3000)
    field = page.locator("[type=password]")
    assert await field.input_value() == ""
    await page.click("a")
    await page.wait_for_function("document.querySelector('[type=password]').value === 'sample'", timeout=3000)
    await control("release")
    assert win.owner is viewer
    await page.set_content('<input autocomplete="one-time-code"><p>Enter code</p>')
    await asyncio.sleep(2)
    assert not job.done() and not win.login_running and "verification" in win.login_status
    assert await page.locator("input").input_value() == ""
    await page.set_content("<p>Signed in</p>")
    await asyncio.wait_for(job, 4)
    assert "sample" not in json.dumps(viewer.events)


@pytest.mark.asyncio
async def test_login_boundaries(login_browser):
    live, win, viewer, control = login_browser
    page = win.page
    origin = "https://example.test"
    await page.route("**/*", lambda route: route.fulfill(content_type="text/html", body="<input type=email>"))
    await page.goto(origin)
    await page.set_content('<form action="https://other.test"><input type=password></form>')
    with pytest.raises(ValueError, match="No supported"):
        await live.handoff(win, True)
    assert not win.login and win.released.is_set()
    for inputs in ['<form><input type=password><button formaction="https://other.test">Sign in</button></form>',
                   '<input type=password autocomplete=new-password>', '<input type=password><input type=password>',
                   '<input type=password autocomplete=one-time-code>']:
        await page.set_content(inputs)
        assert await page.evaluate(LOGIN_FORM, dict(origin=origin)) in ("unsafe", "challenge")

    await page.set_content('<input type=email>')
    job = asyncio.create_task(live.handoff(win, True))
    async with asyncio.timeout(4):
        while not win.login:
            await asyncio.sleep(.02)
    await control("login", origin=origin, user="dummy", password="sample", remember=True)
    await page.wait_for_function("document.querySelector('input').value === 'dummy'", timeout=3000)
    pending = win.pending_login
    await page.goto("https://other.test/password")
    await page.set_content("<input type=password>")
    await asyncio.wait_for(pending, 3)
    assert await page.locator("input").input_value() == ""
    assert not live.interactive.vault.list()
    await control("release")
    await job


@pytest.mark.asyncio
async def test_combined_login_requires_safe_submission_and_respects_takeover(login_browser):
    live, win, viewer, control = login_browser
    page = win.page
    origin = "https://example.test"
    live.interactive.vault.save(origin, "dummy", "sample")
    await page.route("**/*", lambda route: route.fulfill(content_type="text/html", body="""
        <form method=get><input type=email><input type=password name=pass>
        <button>Sign in</button></form>"""))
    await page.goto(origin)
    job = asyncio.create_task(live.handoff(win, True))
    await page.wait_for_function("document.querySelector('[type=password]').value === 'sample'", timeout=3000)
    assert await page.locator("[type=email]").input_value() == "dummy"
    assert page.url == origin + "/" and win.owner is viewer
    await control("take")
    assert win.pending_login is None
    await page.locator("[type=password]").evaluate("e => e.type = 'text'")
    await control("release")
    assert not job.done() and win.owner is viewer
    await page.locator("[name=pass]").fill("")
    await control("release")
    await asyncio.wait_for(job, 2)


async def exercise(tmp_path, cli):
    bridge = PilotApp(Config("test", str(tmp_path), "", "INFO", "pi", [], "", str(tmp_path), 42, 42))
    bridge.sessions = {1: "one.jsonl", 2: "two.jsonl"}
    bridge.active_session_no = 1
    adapter = Companion(bridge)
    browser = adapter.browser
    viewer = Viewer()

    async def call(*args, session=None):
        process = await asyncio.create_subprocess_exec(
            sys.executable, str(cli), *args, stdout=asyncio.subprocess.PIPE,
            env=dict(os.environ, PILOT_SESSION_FILE=bridge.sessions[session or bridge.workers.active.active_session_no]))
        out, _ = await asyncio.wait_for(process.communicate(), 15)
        return json.loads(out)

    async def control(op, ident="", **fields):
        await browser.control(viewer, json.dumps(dict(op=op, id=ident, **fields)).encode())

    await browser.start()
    try:
        assert not (await call("windows"))["ok"]
        await control("watch")
        first = await call("navigate", "--url", "data:text/html,<button onclick='this.innerText=123'>Test</button>")
        assert first["ok"], first
        ident = first["page"]
        await control("watch", ident, motion=True)
        frame = await asyncio.wait_for(viewer.frames.get(), 6)
        assert frame.startswith(ident.encode()) and frame.split(b"\n", 1)[1].startswith(b"\xff\xd8")
        await call("--session", "second", "navigate", "--url", "about:blank")
        assert len((await call("windows"))["windows"]) == 2
        await control("take", ident)
        await control("click", ident, x=20, y=15)
        await control("release", ident)
        assert (await call("get-text"))["text"] == "123"
        assert (await call("click", "--selector", "button"))["ok"]
        assert [e["click"] for e in viewer.events if e.get("cursor") == ident][-2:] == [False, True]
        await browser.disconnect(viewer)
        assert (await call("get-text"))["page"] == ident
        await control("watch", ident, motion=True)
        win = browser.windows[ident]
        await win.page.route("https://example.test/**", lambda route: route.fulfill(
            content_type="text/html", body="<form><input type=email><input type=password></form>"))
        await win.page.goto("https://example.test/login")
        login = asyncio.create_task(call("request-login"))
        async with asyncio.timeout(5):
            while not win.login:
                await asyncio.sleep(.02)
        await control("login", ident, origin="https://other.test", user="dummy", password="sample")
        field = win.page.locator("[type=password]")
        assert await field.input_value() == ""
        await control("login", ident, origin="https://example.test", user="dummy", password="sample", remember=True)
        await win.page.wait_for_function("document.querySelector('[type=password]').value === 'sample'", timeout=3000)
        await control("release", ident)
        assert win.owner is viewer
        await field.fill("")
        await control("release", ident)
        result = await login
        assert result["ok"] and "sample" not in json.dumps([result, viewer.events])
        assert len(adapter.interactive.vault.list("https://example.test")) == 1
        login = asyncio.create_task(call("request-login"))
        async with asyncio.timeout(5):
            while not win.login:
                await asyncio.sleep(.02)
        await win.page.wait_for_function("document.querySelector('[type=password]').value === 'sample'", timeout=3000)
        await field.fill("")
        await control("release", ident)
        assert (await login)["ok"]

        await win.page.route("https://example.test/verify", lambda route: route.fulfill(
            content_type="text/html", body="<title>Security Check</title><p>Verify</p>"))
        challenge = asyncio.create_task(call("navigate", "--url", "https://example.test/verify"))
        async with asyncio.timeout(5):
            while not win.verification:
                await asyncio.sleep(.02)
        assert not challenge.done()
        await control("take", ident)
        await control("release", ident)
        assert (await challenge)["ok"]
        await win.page.context.add_cookies([dict(name="check", value="session1", url="https://example.test")])
        assert (await call("get-text"))["ok"]
        second = bridge.parallel_worker()
        second.active_session_no = 2
        bridge.workers.live.add(second)
        bridge.workers.select(second)
        browser.update()
        assert not (await call("windows"))["windows"]
        assert not (await call("--page", ident, "get-text"))["ok"]
        assert len((await call("windows", session=1))["windows"]) == 2
        await control("close", ident)
        assert ident in browser.windows
        page2 = await call("navigate", "--url", "about:blank", session=2)
        assert page2["page"] != ident
        assert browser.profile(1, "default") != browser.profile(2, "default")
        assert not await browser.windows[page2["page"]].page.context.cookies()
        await control("close-session", page2["page"])
        assert not browser.profile(2, "default").exists() and browser.profile(1, "default").exists()
        bridge.workers.select(bridge)
        bridge.workers.live.discard(second)
        browser.update()
        assert (await call("--page", ident, "close"))["ok"]
        assert len((await call("windows"))["windows"]) == 1
        assert (await call("--session", "second", "close-session"))["ok"]
        assert not browser.windows
    finally:
        await browser.disconnect(viewer)
        browser.server.close()
        browser.cleanup.cancel()
        if browser.browser:
            await browser.browser.close()
        if browser.engine:
            await browser.engine.stop()
        adapter.db.close()


@pytest.mark.asyncio
async def test_live(tmp_path, monkeypatch):
    if not Path("/.dockerenv").exists():
        pytest.skip("Only run inside an isolated companion test container")
    monkeypatch.setenv("PILOT_KEY_DIR", str(tmp_path / "keys"))
    await exercise(tmp_path, Path("/root/.pi/agent/skills/browser-control/scripts/browser_control.py"))


@pytest.mark.asyncio
async def test_pi_rpc_and_companion_tools(tmp_path, monkeypatch):
    """Run the actual installed pi with test storage, without a model or Telegram."""
    if not Path("/.dockerenv").exists():
        pytest.skip("Only run inside an isolated companion test container")
    monkeypatch.setenv("PI_CODING_AGENT_SESSION_DIR", str(tmp_path / "sessions"))
    monkeypatch.setenv("PILOT_KEY_DIR", str(tmp_path / "keys"))
    skill = tmp_path / "oai"
    skill.mkdir()
    (skill / "SKILL.md").write_text("---\nname: oai\ndescription: Test skill\n---\nTest")
    bridge = PilotApp(Config("test", str(tmp_path), "", "INFO", "pi",
                             ["--mode", "rpc", "--skill", str(skill)], "", str(tmp_path), 42, 42))
    bridge.app = SimpleNamespace(bot=AsyncMock())
    adapter = Companion(bridge)
    bridge.workers.observer = adapter.publish
    viewer = Viewer()
    await adapter.browser.start()
    try:
        await bridge.pi.start()
        initial = await bridge.session.remember_current()
        assert initial
        async def shell_session():
            response = await bridge.pi.send({"type": "bash", "command": 'printf "%s" "$PILOT_SESSION_FILE"'})
            assert response["data"]["output"] == bridge.session.active_path()
        await shell_session()
        await adapter.menu.refresh(bridge)
        assert adapter.menu.expand("/oai Test") == "/skill:oai Test"
        assert adapter.menu.expand("/youtube-summarizer URL") == "/skill:youtube-summarizer URL"
        await adapter.route(viewer, "/new")
        await bridge.jobs._process_work_item(bridge.queue.get_nowait())
        assert bridge.active_session_no != initial
        await shell_session()
        await adapter.route(viewer, "/connect")
        job = asyncio.create_task(bridge.jobs._process_work_item(bridge.queue.get_nowait()))
        async with asyncio.timeout(10):
            while not bridge.pending_ui:
                await asyncio.sleep(.01)
        question = adapter.question(bridge)
        assert "openrouter" in question["options"]
        await adapter.packet(viewer, json.dumps(dict(op="answer", session=question["session"],
                                                    id=question["id"], answer="/cancel")).encode())
        await asyncio.wait_for(job, 5)
        assert not bridge.pending_ui
        js = """
          import {execFileSync} from 'node:child_process';
          import {realpathSync} from 'node:fs';
          import {resolve} from 'node:path';
          const bin=realpathSync(execFileSync('which',['pi'],{encoding:'utf8'}).trim());
          const {discoverAndLoadExtensions}=await import(resolve(bin,'../index.js'));
          const {extensions,errors}=await discoverAndLoadExtensions(
             ['/root/.pi/agent/extensions/pilot-companion.ts'],process.cwd(),process.cwd()+'/agent');
          if (errors.length) throw Error(JSON.stringify(errors));
          const tools=extensions[0].tools;
          const ctx={sessionManager:{getSessionFile:()=>process.env.TEST_PATH}};
          for (const [name,args] of [
            ['render_ui',{mode:'window',title:'Test',content:'<p>Ready</p>',format:'html'}],
            ['login_vault',{action:'lookup',origin:'https://example.test'}]]) {
              const v=await tools.get(name).definition.execute('id',args,undefined,undefined,ctx);
              if (!JSON.parse(v.content[0].text).ok) throw Error(v.content[0].text);
          }
        """
        proc = await asyncio.create_subprocess_exec("node", "--input-type=module", "-e", js,
            cwd=tmp_path, env=dict(os.environ, TEST_PATH=bridge.session.active_path()))
        assert await asyncio.wait_for(proc.wait(), 18) == 0
        assert adapter.interactive.snapshot()["views"][0]["content"] == "<p>Ready</p>"
    finally:
        await bridge.pi.stop()
        adapter.browser.server.close()
        adapter.browser.cleanup.cancel()
        adapter.db.close()
