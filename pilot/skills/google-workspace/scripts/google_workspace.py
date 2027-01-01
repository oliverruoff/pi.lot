"""Use the pi.lot companion's Google connection without handling credentials."""
import argparse
import json
import os
import socket


def parse(argv=None):
    parser = argparse.ArgumentParser(description="Use Google services connected in pi.lot")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("status")
    for action in ("gmail-search", "contacts-list", "drive-list"):
        command = commands.add_parser(action)
        command.add_argument("--q")
        command.add_argument("--limit", type=int)
    commands.add_parser("gmail-read").add_argument("id")
    attachment = commands.add_parser("gmail-attachment")
    attachment.add_argument("id")
    attachment.add_argument("attachment_id")
    attachment.add_argument("--output", required=True)
    send = commands.add_parser("gmail-send", allow_abbrev=False)
    for key in ("to", "subject", "body"):
        send.add_argument("--" + key, required=True)
    send.add_argument("--cc", action="append", help="Repeat for each Cc recipient")
    send.add_argument("--confirmed", action="store_true", required=True)
    for action in ("calendar-list", "calendar-create", "calendar-update"):
        command = commands.add_parser(action, allow_abbrev=False)
        command.add_argument("--calendar", default="primary")
        if action == "calendar-update":
            command.add_argument("id")
        command.add_argument("--start", required=action != "calendar-update")
        command.add_argument("--end", required=action != "calendar-update")
        if action == "calendar-list":
            command.add_argument("--limit", type=int)
        else:
            command.add_argument("--summary", required=action == "calendar-create")
            command.add_argument("--description")
            command.add_argument("--location")
            command.add_argument("--confirmed", action="store_true", required=True)
    read = commands.add_parser("drive-read")
    read.add_argument("id")
    read.add_argument("--output")
    upload = commands.add_parser("drive-upload")
    upload.add_argument("path")
    upload.add_argument("--name")
    upload.add_argument("--parent")
    return {k: v for k, v in vars(parser.parse_args(argv)).items() if v is not None}


def request(args):
    session = os.getenv("PILOT_SESSION_FILE")
    if not session:
        return {"ok": False, "error": "Open a pi.lot session to use Google."}
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(90)
            client.connect("/tmp/pilot-live/browser.sock")
            payload = dict(args, command="google", sessionFile=session)
            client.sendall(json.dumps(payload).encode() + b"\n")
            with client.makefile("rb") as stream:
                return json.loads(stream.readline())
    except (OSError, ValueError):
        return {"ok": False, "error": "Google connection unavailable. Check before repeating a write."}


if __name__ == "__main__":
    result = request(parse())
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result.get("ok") else 1)
