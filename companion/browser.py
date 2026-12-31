"""On-demand Playwright windows shared by the local skill and paired viewers."""
import asyncio
import hashlib
import json
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit


class Window:
    def __init__(self, page, name, session):
        self.page = page
        self.name = name
        self.session = session
        self.id = secrets.token_hex(6)
        self.owner = None
        self.login = False
        self.pending_login = None
        self.login_origin = None
        self.verification = False
        self.denied = False
        self.released = asyncio.Event()
        self.released.set()
        self.lock = asyncio.Lock()
        self.touched = time.monotonic()
        self.pointer = None

    def cancel_login(self):
        if self.pending_login:
            self.pending_login.cancel()
            self.pending_login = None

    def info(self):
        url = urlsplit(self.page.url)
        origin = f"{url.scheme}://{url.netloc.split('@')[-1]}" if url.scheme in ("https", "http") else url.scheme
        return dict(id=self.id, name=self.name, session=self.session, origin=origin,
                    login=self.login, verification=self.verification, busy=self.owner is not None)


class Browser:
    def __init__(self, data_dir, interactive=None):
        self.data = Path(data_dir) / "browser-sessions"
        self.interactive = interactive
        self.windows = {}
        self.viewers = {}
        self.start_lock = asyncio.Lock()
        self.engine = self.browser = None

    @property
    def active(self):
        return self.interactive.active if self.interactive else 0

    async def start(self):
        path = Path("/tmp/pilot-live/browser.sock")
        path.parent.mkdir(mode=0o700, exist_ok=True)
        path.unlink(missing_ok=True)
        self.server = await asyncio.start_unix_server(self.skill, path, limit=512 * 1024)
        self.cleanup = asyncio.create_task(self.reap())

    async def reap(self):
        while True:
            await asyncio.sleep(60)
            for win in list(self.windows.values()):
                if not self.viewers and not win.owner and time.monotonic() - win.touched > 900:
                    await win.page.close()
            if self.browser and not self.windows and not self.start_lock.locked():
                async with self.start_lock:
                    await self.browser.close()
                    self.browser = None

    def update(self):
        for ws, state in self.viewers.items():
            state["dirty"].set()

    def profile(self, session, name):
        root = self.data
        if self.interactive:
            path = self.interactive.transport.bridge.sessions[session]
            root = root / "by-session" / hashlib.sha256(path.encode()).hexdigest()
        return root / name / "session_state.json"

    async def close(self, win, *, whole=False):
        if whole:
            # Popups belong to the same context and share cookies.
            await win.page.context.close()
            self.profile(win.session, win.name).unlink(missing_ok=True)
        else:
            await win.page.close()

    def register(self, page, name, session):
        win = Window(page, name, session)
        self.windows[win.id] = win

        def navigated(frame):
            if frame == page.main_frame and win.pending_login and win.info()["origin"] != win.login_origin:
                win.cancel_login()
            self.update()

        page.on("framenavigated", navigated)
        page.on("close", lambda: self.remove(win))
        self.update()
        return win

    def remove(self, win):
        win.cancel_login()
        self.windows.pop(win.id, None)
        win.released.set()
        self.update()

    async def window(self, args, session):
        async with self.start_lock:
            if args.get("page"):
                win = self.windows[args["page"]]
                if win.session != session:
                    raise ValueError("This page belongs to another session")
                return win
            name = args["session"]
            if not re.fullmatch(r"[\w-]{1,60}", name):
                raise ValueError("Invalid session name")
            for win in self.windows.values():
                if win.name == name and win.session == session:
                    return win
            if args["command"] in ("close", "close-session"):
                raise ValueError("Window already closed")
            if len(self.windows) >= 16:
                raise ValueError("Close an old browser page first")
            from playwright.async_api import async_playwright
            if not self.engine:
                self.engine = await async_playwright().start()
            if not self.browser or not self.browser.is_connected():
                self.browser = await self.engine.chromium.launch()
            for old in self.browser.contexts:
                if not old.pages:
                    await old.close()
            path = self.profile(session, name)
            saved = json.loads(path.read_text()) if path.exists() else {}
            context = await self.browser.new_context(
                viewport={"width": 1120, "height": 720}, storage_state=saved.get("storage_state"))
            page = await context.new_page()
            win = self.register(page, name, session)
            context.on("page", lambda popup: self.register(popup, name, session))
            if args["command"] != "navigate" and saved.get("url"):
                await page.goto(saved["url"], wait_until="domcontentloaded")
            return win

    async def skill(self, reader, writer):
        try:
            args = json.loads(await asyncio.wait_for(reader.readline(), 5))
            tool = args["command"] in ("render_ui", "login_vault")
            closing = args["command"] in ("close", "close-session")
            path = args.get("sessionFile")
            session = self.interactive.session(path) if self.interactive and path else 0
            # Keep live pages usable across a short disconnect, without
            # launching a standalone copy of the same profile.
            if not self.viewers and not closing and not tool and not any(
                w.session == session and (args["command"] == "windows" or
                w.id == args.get("page") or w.name == args["session"]) for w in self.windows.values()
            ):
                writer.write(b'{"standalone":true}\n')
                writer.close()
                return
            if self.interactive and not session:
                raise ValueError("Session unavailable")
            if tool and self.interactive:
                result = await self.interactive.agent(session, args)
            elif args["command"] == "windows":
                result = {"windows": [w.info() for w in self.windows.values() if w.session == session]}
            elif closing:
                win = await self.window(args, session)
                whole = args["command"] == "close-session"
                if win.owner or (whole and any(w.page.context is win.page.context and w.owner
                                              for w in self.windows.values())):
                    raise ValueError("User is controlling the page")
                await self.close(win, whole=whole)
                result = {"closed": win.id}
            else:
                win = await self.window(args, session)
                win.touched = time.monotonic()
                if args["command"] in ("request-login", "request-control"):
                    await self.handoff(win, args["command"] == "request-login")
                    result = {"status": "Control returned. Check login state."}
                else:
                    await asyncio.wait_for(win.released.wait(), 300)
                    async with win.lock:
                        if win.owner or win.login or win.verification:
                            raise ValueError("User is controlling the page")
                        result = await self.act(win, args)
                    if args["command"] in ("navigate", "click", "reload") and await self.needs_user(win):
                        await self.handoff(win, False)
                        result["status"] = "User returned control. Check the current page."
                path = self.profile(win.session, win.name)
                storage = await win.page.context.storage_state()
                if win.page.is_closed():
                    raise ValueError("Window closed")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({"url": win.page.url, "storage_state": storage}))
                path.chmod(0o600)
                result.update(page=win.id, url=win.page.url)
            payload = json.dumps(dict(ok=True, **result))
        except Exception as exc:
            payload = json.dumps({"ok": False, "error": str(exc)[:500] or type(exc).__name__})
        writer.write(payload.encode() + b"\n")
        writer.close()

    async def handoff(self, win, login):
        if not self.viewers:
            raise ValueError("Open pi.lot before requesting control.")
        if not win.released.is_set() or (login and not win.page.url.startswith("https://")):
            raise ValueError("Check page and current control owner")
        win.login, win.verification, win.denied = login, not login, False
        win.released.clear()
        self.update()
        try:
            await asyncio.wait_for(win.released.wait(), 300)
        finally:
            win.cancel_login()
            win.login = win.verification = False
            if not win.owner:
                win.released.set()
            self.update()
        if win.denied or win.page.is_closed():
            raise ValueError("Handoff cancelled. Ask the owner before retrying.")

    async def needs_user(self, win):
        try:
            title = (await win.page.title()).strip().lower()
            if title in ("just a moment...", "verify you are human", "security check", "captcha"):
                return True
            return await win.page.locator(
                'iframe[title*="captcha" i]:visible, iframe[title*="challenge" i]:visible, '
                '#challenge-form:visible, [data-sitekey]:visible'
            ).count() > 0
        except Exception:
            return False

    async def cursor(self, win, x, y, click=False):
        win.pointer = (x, y, time.monotonic())
        payload = json.dumps(dict(cursor=win.id, x=x, y=y, click=click))
        for ws, state in list(self.viewers.items()):
            if state["watch"] == win.id and win.session == self.active and state["motion"]:
                try:
                    await asyncio.wait_for(ws.send(payload), .35)
                except Exception:
                    pass

    async def act(self, win, args):
        page = win.page
        cmd = args["command"]
        page.set_default_timeout(1000 * (args.get("timeout") or 30))
        target = page.locator(args.get("selector") or "body")
        if cmd == "navigate":
            await page.goto(args["url"], wait_until=args["wait_until"])
        elif cmd in ("click", "hover", "fill", "select"):
            await target.scroll_into_view_if_needed()
            box = await target.bounding_box()
            if box:
                x, y = box["x"] + box["width"]/2, box["y"] + box["height"]/2
                await self.cursor(win, x, y)
                await page.mouse.move(x, y, steps=8)
                if cmd in ("click", "fill", "select"):
                    await self.cursor(win, x, y, True)
            if cmd == "fill":
                await target.fill(args["text"])
            elif cmd == "select":
                await target.select_option(**{k: args[k] for k in ("value", "label", "index") if args.get(k) is not None})
            else:
                await getattr(target, cmd)()
        elif cmd == "scroll":
            distance = args.get("amount") or 500
            await page.mouse.wheel(0, {"up": -distance, "down": distance, "top": -100000, "bottom": 100000}[args["direction"]])
        elif cmd == "wait":
            await target.wait_for(state=args["state"])
        elif cmd in ("back", "forward", "reload"):
            await getattr(page, {"back": "go_back", "forward": "go_forward", "reload": "reload"}[cmd])()
        elif cmd == "evaluate":
            return {"result": await page.evaluate(args["script"])}
        elif cmd == "get-text":
            return {"text": await target.inner_text()}
        elif cmd == "get-html":
            return {"html": await target.inner_html() if args.get("selector") else await page.content()}
        elif cmd == "screenshot":
            path = Path("/workspace/data/screenshots") / (args.get("output") or f"{time.time_ns()}.png")
            path.parent.mkdir(exist_ok=True, parents=True)
            if args.get("selector"):
                await target.screenshot(path=path)
            else:
                await page.screenshot(path=path, full_page=args["full_page"])
            return {"path": str(path)}
        else:
            raise ValueError("Unsupported action")
        return {"action": cmd, "title": await page.title()}

    async def stream(self, ws):
        state = self.viewers[ws]
        dirty = state["dirty"]
        while True:
            if dirty.is_set():
                dirty.clear()
                views = []
                for w in self.windows.values():
                    if w.session != self.active:
                        continue
                    info = dict(w.info(), mine=w.owner is ws)
                    if w.login and self.interactive and info["origin"].startswith("https://"):
                        try:
                            info["accounts"] = self.interactive.vault.list(info["origin"])
                        except Exception:
                            info["accounts"] = []
                    views.append(info)
                await ws.send(json.dumps({"windows": views, "windowSession": self.active}))
            win = self.windows.get(state["watch"])
            if not win or win.session != self.active or (win.owner and win.owner is not ws):
                await dirty.wait()
                continue
            win.touched = time.monotonic()
            try:
                jpeg = await win.page.screenshot(type="jpeg", quality=57, timeout=2500)
            except Exception:
                await asyncio.sleep(.35)
                continue
            if win.session == self.active and state["watch"] == win.id and (not win.owner or win.owner is ws):
                x, y, stamp = win.pointer or (-1, -1, 0)
                if time.monotonic() - stamp > 1:
                    x = y = -1
                header = f"{win.id},{int(x)},{int(y)}\n".encode()
                await ws.send(header + jpeg)
            await asyncio.sleep(.09 if state["motion"] else .18)

    async def disconnect(self, ws):
        state = self.viewers.pop(ws, None)
        if state:
            state["task"].cancel()
            await asyncio.gather(state["task"], return_exceptions=True)
        for win in list(self.windows.values()):
            if win.owner is ws:
                win.cancel_login()
                # Never leave an unfinished password form accessible to the next viewer.
                await win.page.close()
            elif (win.login or win.verification) and not self.viewers:
                win.denied = True
                win.released.set()
        self.update()

    async def control(self, ws, raw):
        try:
            data = json.loads(raw)
            op = data["op"]
            ident = data.get("id", "")
            if ws not in self.viewers:
                self.viewers[ws] = dict(watch="", motion=False, dirty=asyncio.Event(), task=asyncio.create_task(self.stream(ws)))
                self.viewers[ws]["dirty"].set()
            if op == "watch":
                self.viewers[ws]["watch"] = ident
                self.viewers[ws]["motion"] = data.get("motion") is True
                self.viewers[ws]["dirty"].set()
                return
            win = self.windows[ident]
            if win.session != self.active or (win.owner and win.owner is not ws):
                raise ValueError()
            if op in ("close", "close-session"):
                if op == "close-session" and any(w.page.context == win.page.context and w.owner
                                                and w.owner is not ws for w in self.windows.values()):
                    raise ValueError()
                await self.close(win, whole=op == "close-session")
                return
            if op == "deny" and not win.owner:
                win.denied = True
                win.released.set()
                return
            async with win.lock:
                if win.session != self.active or (win.owner and win.owner is not ws):
                    raise ValueError()
                if op == "login" and (not win.login or win.info()["origin"] != data["origin"]):
                    await ws.send('{"browserError":"The site has changed. Check the address again."}')
                    return
                if op in ("take", "login"):
                    win.owner = ws
                    win.released.clear()
                    self.update()
                if win.owner is not ws:
                    raise ValueError()
                page = win.page
                if op == "release":
                    win.cancel_login()
                    if await page.locator('input[type=password]').evaluate_all("(els) => els.some(e => e.value)"):
                        await ws.send('{"browserError":"Sign in or clear the password field first."}')
                        return
                    win.owner = None
                    win.login = win.verification = False
                    win.released.set()
                    self.update()
                elif op == "click":
                    await self.cursor(win, float(data["x"]), float(data["y"]), True)
                    await page.mouse.click(float(data["x"]), float(data["y"]))
                elif op == "scroll":
                    await page.mouse.wheel(0, float(data["dy"]))
                elif op == "type":
                    await page.keyboard.insert_text(data["text"])
                elif op == "key" and data["key"] in ("Enter", "Backspace", "Tab"):
                    await page.keyboard.press(data["key"])
                elif op == "login":
                    win.cancel_login()
                    if data.get("entry"):
                        data = self.interactive.vault.get(data["entry"], data["origin"])
                    result = await page.evaluate(FILL_LOGIN, data)
                    if result == "username":
                        win.login_origin = data["origin"]
                        win.pending_login = asyncio.create_task(self.finish_login(win, ws, data))
                        await ws.send('{"browserError":"Username filled in. Tap Next to fill in the password."}')
                    elif not result:
                        await ws.send('{"browserError":"No matching form found. Sign in using the live browser."}')
                    else:
                        await self.remember_login(ws, data)
        except Exception:
            await ws.send('{"browserError":"Browser action failed. Check the browser window and who has control."}')

    async def remember_login(self, ws, data):
        if data.get("remember") is True and self.interactive:
            self.interactive.vault.save(data["origin"], data["user"], data["password"])
            await ws.send('{"browserError":"Login saved to the vault."}')

    async def finish_login(self, win, ws, data):
        try:
            await win.page.wait_for_selector('input[type=password]:visible:enabled:not([readonly])', timeout=90000)
            async with win.lock:
                if win.owner is not ws or not win.login or win.session != self.active:
                    return
                if await win.page.evaluate(FILL_LOGIN, dict(data, passwordOnly=True)):
                    await self.remember_login(ws, data)
                    return
        except Exception:
            pass
        finally:
            if win.pending_login is asyncio.current_task():
                win.pending_login = None
        if win.owner is ws and ws in self.viewers:
            await ws.send('{"browserError":"Please finish signing in manually in the live browser."}')


FILL_LOGIN = """({origin, user, password, passwordOnly}) => {
    if (location.protocol !== 'https:' || location.origin !== origin) return false;
    const visible = e => e.checkVisibility({visibilityProperty:true, opacityProperty:true}) &&
        e.offsetWidth && e.offsetHeight && !e.matches(':disabled') && !e.readOnly;
    const safe = e => e.isConnected && visible(e) && location.origin === origin &&
        (!e.form || new URL(e.form.action).origin === origin);
    const fields = [...document.querySelectorAll('input')].filter(visible);
    const passwords = fields.filter(e => e.type === 'password');
    if (passwords.length > 1 || (passwordOnly && !passwords.length)) return false;
    const p = passwords[0];
    if (p && (!safe(p) || /new-password|one-time-code/.test(p.autocomplete) || (passwordOnly && p.value))) return false;
    const candidates = fields.filter(e => (!p || e.form === p.form) &&
        ['email','text','tel'].includes(e.type) && e.autocomplete !== 'one-time-code');
    const named = candidates.filter(e => e.type === 'email' ||
        /username|email|identifier|login|user/i.test([e.autocomplete, e.name, e.id].join(' ')));
    const users = named.length ? named : candidates;
    const u = users.length === 1 ? users[0] : null;
    const set = (e,v) => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(e,v);
        e.dispatchEvent(new Event('input',{bubbles:true}));
        e.dispatchEvent(new Event('change',{bubbles:true}));
    };
    if (!p && (!user || !u || !named.length || !safe(u))) return false;
    if (!passwordOnly && u) set(u,user);
    if (!p) return 'username';
    if (!safe(p) || p.type !== 'password') return false;
    set(p,password);
    return true;
}"""
