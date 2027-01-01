import asyncio
import base64
import json
import runpy
from email import message_from_bytes, policy
from functools import partial
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest

pytest.importorskip("companion")
from companion import google_api as api


script = Path(__file__).parents[1] / "pilot/skills/google-workspace/scripts/google_workspace.py"
cli = runpy.run_path(str(script))


@pytest.fixture
def google(tmp_path, monkeypatch):
    replies, calls = [], []

    def handle(request):
        assert request.url.scheme == "https" and request.url.host.endswith(".googleapis.com")
        assert request.headers["Authorization"] == "Bearer test-secret"
        assert "test-secret" not in str(request.url)
        calls.append(request)
        reply = replies.pop(0)
        return reply if isinstance(reply, httpx.Response) else httpx.Response(200, json=reply)

    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(handle)))
    monkeypatch.setattr(api, "FILES", tmp_path / "google")

    def run(*argv):
        args = cli["parse"](argv)
        if args["action"] == "gmail-send":
            args["sender"] = "owner@example.test"
        result = asyncio.run(api.execute(args, "test-secret"))
        assert "test-secret" not in json.dumps(result)
        return result

    return run, replies, calls


def test_skill_session(monkeypatch):
    monkeypatch.delenv("PILOT_SESSION_FILE", raising=False)
    assert not cli["request"]({"action": "status"})["ok"]
    monkeypatch.setenv("PILOT_SESSION_FILE", "one.jsonl")
    client = MagicMock()
    sock = client.socket.return_value.__enter__.return_value
    sock.makefile.return_value.__enter__.return_value.readline.return_value = b'{"ok":true}\n'
    monkeypatch.setitem(cli["request"].__globals__, "socket", client)
    assert cli["request"](cli["parse"](["status"]))["ok"]
    sock.connect.assert_called_once_with("/tmp/pilot-live/browser.sock")
    assert json.loads(sock.sendall.call_args.args[0]) == dict(sessionFile="one.jsonl", command="google", action="status")


def test_mail(google):
    run, replies, calls = google
    data = {"data": "SGVsbG8"}
    headers = [{"name": "SUBJECT", "value": "Hi"}, {"name": "CC", "value": "sam@example.test"}]
    full = {"payload": {"headers": headers, "parts": [
        {"mimeType": "text/plain", "body": data},
        {"parts": [{"filename": "a", "body": {"attachmentId": "external"}},
                   {"filename": "b", "partId": "1.1", "body": data}]}]}}
    replies.extend([{"messages": [{"id": "123"}]}, {"payload": {"headers": headers}}, full, data, full])
    match = run("gmail-search", "--q", "is:unread")["messages"][0]
    assert match["subject"] == "Hi" and match["cc"] == "sam@example.test"
    assert calls[0].url.params["q"] == "is:unread" and calls[1].url.params["format"] == "metadata"
    assert "Cc" in calls[1].url.params.get_list("metadataHeaders")
    msg = run("gmail-read", "123")
    assert msg["body"] == "Hello" and msg["cc"] == "sam@example.test"
    for attachment in msg["attachments"]:
        saved = run("gmail-attachment", "123", attachment["attachment_id"], "--output", attachment["filename"])
        assert Path(saved["path"]).read_bytes() == b"Hello"
    assert calls[3].url.path.endswith("/messages/123/attachments/external")


def test_writes_require_confirmation(google):
    _, _, calls = google
    for action in ("gmail-send", "calendar-update", "calendar-create"):
        with pytest.raises(api.GoogleAPIError, match="confirmation"):
            asyncio.run(api.execute(dict(action=action, confirmed="yes"), "test-secret"))
    assert not calls


@pytest.mark.parametrize("copies, expected_cc", [
    ([], []),
    (["--cc", "sam@example.test"], ["sam@example.test"]),
    (["--cc", "sam@example.test", "--cc", "lee@example.test"], ["sam@example.test, lee@example.test"]),
])
def test_send(google, copies, expected_cc):
    run, replies, calls = google
    replies.append({"id": "sent"})
    assert run("gmail-send", "--to", "alex@example.test", *copies, "--subject", "Café",
               "--body", "Hi!", "--confirmed") == {"id": "sent"}
    assert calls[0].method == "POST" and calls[0].url.path.endswith("/messages/send")
    mail = message_from_bytes(base64.urlsafe_b64decode(json.loads(calls[0].content)["raw"]), policy=policy.default)
    assert mail["From"] == "owner@example.test" and mail["Date"]
    assert mail.get_all("Cc", []) == expected_cc
    assert mail["To"] == "alex@example.test" and mail["Subject"] == "Café" and mail.get_content().strip() == "Hi!"


def test_calendar(google):
    run, replies, calls = google
    replies.extend([{"items": [{"id": "a"}]}, {"id": "b"}, {"id": "a"}])
    dates = ("--start", "2027-01-03T00:00:00+01:00", "--end", "2027-01-04T00:00:00+01:00")
    assert run("calendar-list", *dates)["items"][0]["id"] == "a"
    assert calls[0].url.params["timeMin"] == dates[1]
    run("calendar-create", *dates, "--summary", "Dinner", "--confirmed")
    assert calls[1].method == "POST" and json.loads(calls[1].content)["start"] == {"dateTime": dates[1]}
    run("calendar-update", "a", "--location", "Main", "--confirmed")
    assert calls[2].method == "PATCH" and json.loads(calls[2].content) == {"location": "Main"}


def test_drive_files(google):
    run, replies, calls = google
    replies.extend([{"files": [{"id": "one"}]}, {"mimeType": "application/vnd.google-apps.document"},
                    httpx.Response(200, content=b"Notes"), {"id": "two"}])
    run("drive-list", "--q", "Alex's")
    assert calls[0].url.params["q"] == "trashed = false and name contains 'Alex\\'s'"
    run("drive-read", "one", "--output", "notes.txt")
    assert calls[2].url.path.endswith("/one/export") and calls[2].url.params["mimeType"] == "text/plain"
    assert run("drive-upload", "notes.txt", "--parent", "folder")["id"] == "two"
    assert b"Notes" in calls[3].content and b"folder" in calls[3].content
    with pytest.raises(api.GoogleAPIError, match="already exists"):
        api.save("notes.txt", b"Overwritten")
    assert (api.FILES / "notes.txt").read_bytes() == b"Notes"
    for name in ("../secret", ".env", "/tmp/file"):
        with pytest.raises(api.GoogleAPIError):
            run("drive-upload", name)
    (api.FILES / "copy").hardlink_to(api.FILES / "notes.txt")
    with pytest.raises(api.GoogleAPIError, match="Links"):
        run("drive-upload", "copy")


def test_contacts_and_error_redaction(google):
    run, replies, calls = google
    person = {"names": [{"displayName": "Alex"}]}
    replies.extend([{"connections": [person]}, {}, {"results": [{"person": person}]},
                    httpx.Response(403, content=b"provider-private")])
    assert run("contacts-list") == run("contacts-list", "--q", "Alex")
    assert calls[1].url.params["query"] == "" and calls[2].url.params["query"] == "Alex"
    with pytest.raises(api.GoogleAPIError, match="permissions") as error:
        run("gmail-read", "123")
    assert "private" not in str(error.value)
