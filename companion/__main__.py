"""Manage Android devices from inside the running pi.lot container."""
import argparse
import json
import os
from pathlib import Path
import re
import socket
import sys
from urllib.parse import urlsplit

from . import PAIR_SOCKET
from .google_auth import GoogleAuth
from .vault import Vault


def configure_google(stream):
    """Import the web OAuth client downloaded from Google Cloud without echoing it."""
    try:
        web = json.load(stream)["web"]
        client_id, secret = web["client_id"], web["client_secret"]
    except (ValueError, KeyError, TypeError):
        raise ValueError("Provide a Google Web application OAuth client JSON file on stdin.") from None
    data = Path(os.getenv("PILOT_DATA_DIR", "/workspace/data"))
    keys = Path(os.getenv("PILOT_KEY_DIR", "/var/lib/pilot-keys"))
    GoogleAuth(Vault(data, keys)).configure(client_id, secret)


def serve_target(status):
    """Reuse our private HTTPS proxy or suggest a free port, leaving other routes alone."""
    status = status or {}
    used = set()
    for config in [status, *(status.get("Foreground") or {}).values()]:
        tcp = config.get("TCP") or {}
        used.update(tcp)
        for host, site in (config.get("Web") or {}).items():
            port = host.rpartition(":")[2]
            used.add(port)
            handlers = site.get("Handlers") or {}
            proxy = handlers.get("/", {}).get("Proxy", "").rstrip("/")
            if proxy not in ("http://127.0.0.1:8765", "http://localhost:8765"):
                continue
            if (config.get("AllowFunnel") or {}).get(host):
                raise ValueError("Port 8765 is exposed via Funnel. Disable public access before pairing.")
            if tcp.get(port, {}).get("HTTPS"):
                return f"https://{host}/"
    return next((port for port in ("8443", "8444", "8445") if port not in used), "")


def server_url(value):
    server = urlsplit(value)
    if (server.scheme != "https" or not server.hostname or server.username is not None
            or any(c.isspace() or c in "?#\\@" for c in value) or server.port == 0):
        raise ValueError("Use an HTTPS address without credentials, query or fragment.")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("pair", "unpair", "serve-target", "google-setup"))
    parser.add_argument("--url", type=server_url)
    args = parser.parse_args()
    if args.command == "google-setup":
        if sys.stdin.isatty():
            parser.error("Redirect the downloaded OAuth client JSON file to stdin.")
        try:
            configure_google(sys.stdin)
        except ValueError as error:
            parser.error(str(error))
        print("Google configured. Open Menu > Google account in pi.lot.")
        return
    if args.command == "serve-target":
        try:
            print(serve_target(json.load(sys.stdin)))
        except ValueError as error:
            parser.error(str(error))
        return
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(15)
            client.connect(str(PAIR_SOCKET))
            client.sendall((args.command + "\n").encode())
            reply = client.makefile().readline().strip()
    except OSError as exc:
        parser.error(f"Cannot reach the Android service ({exc}). Check ./deploy.sh setup.")
    if not reply:
        parser.error("No response from server")
    if args.command == "pair" and not re.fullmatch(r"[a-f0-9]{16}", reply):
        parser.error(reply)
    if args.url and args.command == "pair":
        reply = f"{args.url} {reply}"
        if sys.stdout.isatty():
            import qrcode

            qr = qrcode.QRCode()
            qr.add_data(reply)
            qr.print_ascii(tty=True)
    print(reply)


if __name__ == "__main__":
    main()
