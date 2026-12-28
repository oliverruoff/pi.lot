"""Downloads from Telegram or a private snapshot of an app-only attachment."""
import asyncio
import json

import httpx


LIMIT = 20 * 1024**2
BLOCK = 65536


async def chunks(file):
    url = getattr(file, "file_path", "")
    if isinstance(url, str) and url.startswith("https://api.telegram.org/file/"):
        async with httpx.AsyncClient(timeout=45) as client:
            async with client.stream("GET", url) as response:
                response.raise_for_status()
                async for block in response.aiter_bytes(BLOCK):
                    yield block
    else:
        # Also support a local Telegram Bot API server.
        data = file if isinstance(file, bytes) else await file.download_as_bytearray()
        for offset in range(0, len(data), BLOCK):
            yield data[offset:offset + BLOCK]


class Downloads:
    def __init__(self, db):
        self.db = db
        self.tasks = {}
        self.slots = asyncio.Semaphore(3)
        columns = {row[1] for row in db.execute("PRAGMA table_info(files)")}
        with db:
            if "size" not in columns:
                db.execute("ALTER TABLE files ADD COLUMN size INTEGER")
            if "content" not in columns:
                db.execute("ALTER TABLE files ADD COLUMN content BLOB")

    async def source(self, bot, mid, metadata_only=False):
        row = self.db.execute(
            "SELECT telegram_id, size FROM files JOIN messages USING(id) WHERE id=?", (mid,)).fetchone()
        if not row:
            raise ValueError()
        if row[0] is None:
            # Never accept a path from a client or reopen a mutable workspace file.
            if not 0 < row[1] <= LIMIT:
                raise ValueError()
            content = None if metadata_only else self.db.execute(
                "SELECT content FROM files WHERE id=?", (mid,)).fetchone()[0]
            return content, row[1]
        if bot is None:
            raise ValueError("This file is stored on Telegram.")
        file = await bot.get_file(row[0])
        total = file.file_size or row[1] or 0
        with self.db:
            self.db.execute("UPDATE files SET size=? WHERE id=?", (total, mid))
        return file, total

    def stop(self, ws, mid=None):
        for (client, number), task in list(self.tasks.items()):
            if client is ws and (mid is None or mid == number):
                task.cancel()
                self.tasks.pop((client, number), None)

    async def request(self, ws, bot, data):
        mid = data["file"]
        if not isinstance(mid, int) or mid <= 0:
            raise ValueError()
        key = (ws, mid)
        if data["op"] == "cancelDownload":
            self.stop(ws, mid)
            return
        if key in self.tasks:
            return
        if sum(client is ws for client, _ in self.tasks) >= 24:
            return await ws.send(json.dumps(dict(fileEvent="failed", file=mid)))
        task = asyncio.create_task(self.send(ws, bot, mid, data["op"] == "fileInfo"))
        self.tasks[key] = task
        task.add_done_callback(lambda t: self.tasks.pop(key, None) if self.tasks.get(key) is t else None)

    async def send(self, ws, bot, mid, metadata_only):
        async with self.slots:
            try:
                file, total = await self.source(bot, mid, metadata_only)
                await ws.send(json.dumps(dict(fileEvent="size", file=mid, size=total)))
                if metadata_only:
                    return
                if not 0 < total <= LIMIT:
                    raise ValueError()
                offset = 0
                async for block in chunks(file):
                    if offset + len(block) > total:
                        raise ValueError()
                    await ws.send(f"F{mid},{offset},{total}\n".encode() + block)
                    offset += len(block)
                    await asyncio.sleep(0)
                if offset != total:
                    raise ValueError()
                await ws.send(json.dumps(dict(fileEvent="done", file=mid)))
            except Exception:
                # Never include API file addresses (which contain bot credentials).
                if ws.close_code is None:
                    await ws.send(json.dumps(dict(fileEvent="failed", file=mid)))
