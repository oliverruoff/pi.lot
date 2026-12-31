"""Per-instance vault. Decryption keys live outside the agent workspace."""
from __future__ import annotations

import json
import os
import secrets
from ipaddress import IPv6Address
from pathlib import Path
from urllib.parse import urlsplit

import idna


def https_origin(value: str) -> str:
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.path not in ("", "/")
            or any(c.isspace() or ord(c) < 32 or c in "\\%?#" for c in value)):
        raise ValueError("An exact HTTPS origin is required")
    if ":" in parsed.hostname:
        host = f"[{IPv6Address(parsed.hostname)}]"
        if not parsed.netloc.endswith("]") and "]:" not in parsed.netloc:
            raise ValueError("Invalid host")
    else:
        # Match the browser's non-transitional IDNA mapping (e.g. ß and ss
        # are different hosts).
        host = idna.encode(parsed.hostname, uts46=True, std3_rules=True).decode("ascii")
    port = parsed.port
    return f"https://{host}" + (f":{port}" if port is not None and port != 443 else "")


class Vault:
    def __init__(self, data_dir: Path, keys: Path):
        self.path = data_dir / "companion-vault.bin"
        self.keys = keys

    def _cipher(self):
        from cryptography.fernet import Fernet

        key = self.keys / "vault.key"
        # A missing key volume must never silently replace the key for either store.
        if not key.exists() and not any(self.path.with_name(name).exists()
                                        for name in ("companion-vault.bin", "companion-google.bin")):
            self.keys.mkdir(mode=0o700, parents=True, exist_ok=True)
            with os.fdopen(os.open(key, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
                stream.write(Fernet.generate_key())
        return Fernet(key.read_bytes())

    def _read(self):
        if not self.path.exists():
            return {}
        return json.loads(self._cipher().decrypt(self.path.read_bytes()))

    def _write(self, records):
        payload = self._cipher().encrypt(json.dumps(records).encode())
        tmp = self.path.with_suffix(".tmp-" + secrets.token_hex(8))
        try:
            with os.fdopen(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
                stream.write(payload)
            tmp.replace(self.path)
        finally:
            tmp.unlink(missing_ok=True)

    def list(self, origin=None):
        site = https_origin(origin) if origin else None
        return [dict(id=key, origin=value["origin"], user=value["user"])
                for key, value in self._read().items() if not site or value["origin"] == site]

    def get(self, key, origin):
        item = self._read()[key]
        if item["origin"] != https_origin(origin):
            raise ValueError("Wrong origin")
        return item

    def save(self, origin, user, password, key=None):
        site = https_origin(origin)
        if not isinstance(user, str) or not isinstance(password, str) or len(user) > 512 or not 1 <= len(password) <= 4096:
            raise ValueError("Invalid credentials")
        rows = self._read()
        if key and (key not in rows or rows[key]["origin"] != site):
            raise ValueError("Wrong entry")
        existing = next((k for k, v in rows.items() if v["origin"] == site and v["user"] == user), None)
        if existing and key and key != existing:
            raise ValueError("Duplicate account")
        key = key or existing or secrets.token_hex(16)
        rows[key] = dict(origin=site, user=user, password=password)
        self._write(rows)
        return key

    def delete(self, key):
        rows = self._read()
        del rows[key]
        self._write(rows)
