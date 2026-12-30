"""Manage Android devices from inside the running pi.lot container."""
import argparse
import socket

from . import PAIR_SOCKET


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("pair", "unpair"))
    args = parser.parse_args()
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(15)
            client.connect(str(PAIR_SOCKET))
            client.sendall((args.command + "\n").encode())
            reply = client.makefile().readline().strip()
    except OSError as exc:
        parser.error(f"Cannot reach Android-only server ({exc}). Check PILOT_ANDROID_ONLY=1.")
    if not reply:
        parser.error("No response from server")
    print(reply)


if __name__ == "__main__":
    main()
