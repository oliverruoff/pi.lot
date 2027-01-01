"""Narrow Google API operations for the connected pi.lot account."""
import asyncio
import base64
import json
import mimetypes
import os
import secrets
import stat
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import formatdate
from pathlib import Path
from urllib.parse import quote

import httpx


REQUIRED_SCOPE = {
    "gmail-search": "gmailRead", "gmail-read": "gmailRead", "gmail-attachment": "gmailRead",
    "gmail-send": "gmailSend",
    "calendar-list": "calendarRead", "calendar-create": "calendarEdit", "calendar-update": "calendarEdit",
    "drive-list": "drive", "drive-read": "drive", "drive-upload": "drive",
    "contacts-list": "contacts",
}
MAIL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
DRIVE = "https://www.googleapis.com/drive/v3/files"
PEOPLE = "https://people.googleapis.com/v1/people"
FILES = Path("/workspace/data/google")
LIMIT = 20 * 1024**2


class GoogleAPIError(ValueError):
    """A message safe to return to the agent."""


def segment(value):
    if not value or value in (".", "..") or "/" in value or "\\" in value:
        raise GoogleAPIError("Invalid Google resource ID.")
    return quote(value, safe="")


def local_file(name):
    if (not name or name.startswith(".") or any(c in name for c in "/\\:\0")
            or FILES.resolve() != FILES):
        raise GoogleAPIError("Use a single filename inside /workspace/data/google.")
    FILES.mkdir(mode=0o700, parents=True, exist_ok=True)
    return FILES / name


def save(name, data):
    if len(data) > LIMIT:
        raise GoogleAPIError("Download exceeds 20 MiB.")
    path = local_file(name)
    try:
        with path.open("xb") as file:
            file.write(data)
    except FileExistsError:
        raise GoogleAPIError("That file already exists. Choose a new output name.") from None
    return {"path": str(path), "size": len(data)}


def upload(name):
    path = local_file(name)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 5 * 1024**2:
        raise GoogleAPIError("Choose a regular file up to 5 MiB. Links are not supported.")
    with path.open("rb") as file:
        if not os.path.samestat(info, os.fstat(file.fileno())):
            raise GoogleAPIError("The upload changed. Check the file.")
        return file.read(info.st_size)


async def request(client, url, method="GET", *, binary=False, **kwargs):
    async with client.stream(method, url, **kwargs) as response:
        if not response.is_success:
            errors = {401: "Reconnect the Google account.", 403: "Check the granted permissions and enabled Google APIs.",
                      404: "Google resource not found.", 429: "Google rate limit reached. Try later."}
            raise GoogleAPIError(errors.get(response.status_code, f"Google returned HTTP {response.status_code}."))
        data = bytearray()
        async for block in response.aiter_bytes():
            data.extend(block)
            if len(data) > (LIMIT if binary else LIMIT * 2):
                raise GoogleAPIError("Google response too large.")
        return data if binary else json.loads(data)


def parts(payload):
    yield payload
    for child in payload.get("parts", []):
        yield from parts(child)


def decode(body):
    return base64.urlsafe_b64decode(body["data"] + "===")


async def message(client, mid, full=False):
    headers = ["Subject", "From", "To", "Cc", "Date"]
    params = {"format": "full"} if full else {"format": "metadata", "metadataHeaders": headers}
    msg = await request(client, f"{MAIL}/{segment(mid)}", params=params)
    payload = msg.get("payload", {})
    result = {h["name"].lower(): h["value"] for h in payload.get("headers", []) if h["name"].title() in headers}
    result.update(id=mid, snippet=msg.get("snippet", ""))
    if full:
        text, html, attachments = [], [], []
        for part in parts(payload):
            body, kind = part.get("body", {}), part.get("mimeType")
            if part.get("filename") or "attachmentId" in body:
                attachments.append(dict(filename=part.get("filename"), size=body.get("size"),
                                        attachment_id=body.get("attachmentId") or "part:" + part["partId"]))
            elif kind in ("text/plain", "text/html") and body.get("data"):
                (text if kind == "text/plain" else html).append(decode(body).decode(errors="replace"))
        content = "\n".join(text or html)
        result.update(body=content[:32000], truncated=len(content) > 32000, attachments=attachments)
    return result


async def gmail(client, args, limit):
    action = args["action"]
    if action == "gmail-search":
        rows = await request(client, MAIL, params={"q": args.get("q", ""), "maxResults": limit})
        items = await asyncio.gather(*(message(client, row["id"]) for row in rows.get("messages", [])))
        return {"messages": items, "more": bool(rows.get("nextPageToken"))}
    if action == "gmail-read":
        return await message(client, args["id"], full=True)
    if action == "gmail-attachment":
        url = f"{MAIL}/{segment(args['id'])}"
        aid = args["attachment_id"]
        if aid.startswith("part:"):
            msg = await request(client, url, params={"format": "full"})
            body = next((p["body"] for p in parts(msg["payload"]) if p.get("partId") == aid[5:]), None)
            if not body or "data" not in body:
                raise GoogleAPIError("Attachment not found.")
        else:
            body = await request(client, f"{url}/attachments/{segment(aid)}")
        return save(args["output"], decode(body))
    mail = EmailMessage(policy=SMTP)
    mail["From"], mail["Date"] = args["sender"], formatdate()
    mail["To"], mail["Subject"] = args["to"], args["subject"]
    if cc := args.get("cc"):
        mail["Cc"] = cc if isinstance(cc, str) else ", ".join(cc)
    mail.set_content(args["body"])
    raw = base64.urlsafe_b64encode(mail.as_bytes()).decode()
    sent = await request(client, MAIL + "/send", "POST", json={"raw": raw})
    return {"id": sent["id"]}


async def calendar(client, args, limit):
    cid = segment(args.get("calendar", "primary"))
    url = f"https://www.googleapis.com/calendar/v3/calendars/{cid}/events"
    fields = "id,summary,start,end,description,location,htmlLink"
    if args["action"] == "calendar-list":
        return await request(client, url, params=dict(timeMin=args["start"], timeMax=args["end"],
                             singleEvents="true", orderBy="startTime", maxResults=limit,
                             fields=f"items({fields}),nextPageToken"))
    event = {k: args[k] for k in ("summary", "location", "description") if k in args}
    for key in ("start", "end"):
        if key in args:
            event[key] = {"dateTime" if "T" in args[key] else "date": args[key]}
    if args["action"] == "calendar-create":
        if not all(event.get(k) for k in ("summary", "start", "end")):
            raise GoogleAPIError("An event needs a title, start and end.")
        return await request(client, url, "POST", json=event, params={"fields": fields})
    if not event:
        raise GoogleAPIError("Specify the event fields to update.")
    return await request(client, f"{url}/{segment(args['id'])}", "PATCH", json=event, params={"fields": fields})


async def drive(client, args, limit):
    fields = "id,name,mimeType,size,modifiedTime,webViewLink"
    if args["action"] == "drive-list":
        q = "trashed = false"
        if args.get("q"):
            term = args["q"].replace("\\", "\\\\").replace("'", "\\'")
            q += f" and name contains '{term}'"
        return await request(client, DRIVE, params=dict(q=q, pageSize=limit, fields=f"files({fields}),nextPageToken"))
    if args["action"] == "drive-read":
        url = f"{DRIVE}/{segment(args['id'])}"
        meta = await request(client, url, params={"fields": fields})
        kind = meta["mimeType"]
        params = {"alt": "media"}
        if kind.startswith("application/vnd.google-apps."):
            kind = {"document": "text/plain", "presentation": "text/plain",
                    "spreadsheet": "text/csv"}.get(kind.split(".")[-1])
            if not kind:
                raise GoogleAPIError("Unsupported Google file type.")
            url += "/export"
            params = {"mimeType": kind}
        data = await request(client, url, params=params, binary=True)
        if args.get("output"):
            return save(args["output"], data)
        if not kind.startswith("text/") and kind != "application/json":
            raise GoogleAPIError("Specify --output to download a binary file.")
        return {"text": data[:32000].decode(errors="replace"), "truncated": len(data) > 32000}
    data = upload(args["path"])
    meta = {"name": args.get("name") or args["path"]}
    if args.get("parent"):
        meta["parents"] = [args["parent"]]
    mime = mimetypes.guess_type(args["path"])[0] or "application/octet-stream"
    boundary = secrets.token_hex(16)
    content = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(meta)}\r\n"
               f"--{boundary}\r\nContent-Type: {mime}\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
    return await request(client, "https://www.googleapis.com/upload/drive/v3/files", "POST",
                         params={"uploadType": "multipart", "fields": fields}, content=content,
                         headers={"Content-Type": f"multipart/related; boundary={boundary}"})


async def contacts(client, args, limit):
    fields = "names,emailAddresses,phoneNumbers"
    if args.get("q"):
        params = {"readMask": fields, "pageSize": limit}
        url = PEOPLE + ":searchContacts"
        await request(client, url, params=dict(params, query=""))  # Refresh Google's search cache.
        data = await request(client, url, params=dict(params, query=args["q"]))
        people = [r["person"] for r in data.get("results", [])]
    else:
        data = await request(client, PEOPLE + "/me/connections", params={"personFields": fields, "pageSize": limit})
        people = data.get("connections", [])
    return {"contacts": [dict(names=[n.get("displayName") for n in p.get("names", [])],
                              emails=[e["value"] for e in p.get("emailAddresses", [])],
                              phones=[n["value"] for n in p.get("phoneNumbers", [])]) for p in people]}


async def execute(args, token):
    action = args["action"]
    if action not in REQUIRED_SCOPE:
        raise GoogleAPIError("Unknown Google operation.")
    if action in ("gmail-send", "calendar-create", "calendar-update") and args.get("confirmed") is not True:
        raise GoogleAPIError("Obtain explicit owner confirmation first.")
    limit = min(20, max(1, int(args.get("limit", 10))))
    handler = {"gmail": gmail, "calendar": calendar, "drive": drive, "contacts": contacts}[action.split("-")[0]]
    try:
        async with httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=30) as client:
            return await handler(client, args, limit)
    except httpx.HTTPError:
        raise GoogleAPIError("Google request interrupted. Check before repeating a write.") from None
    except OSError:
        raise GoogleAPIError("Check file name and access in /workspace/data/google.") from None
