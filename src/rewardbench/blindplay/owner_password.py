"""The owner's password: a second way to give the final yes to a paid session, for an owner who is not at a terminal.

The owner picks it once. Only a salted scrypt hash is stored, next to the credential file and outside the repository. A tool that can
show a private input box writes what the owner typed to a private file, and ``live_session run --owner-password-file`` checks it.

What it does not do: programs running under the owner's account can read that file while it exists, or replace the stored hash. The
password shows that the owner answered. It does not protect against a program on this computer that means harm.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import stat
import sys
from pathlib import Path

from . import live_transport

SCHEMA = "react.blindplay.owner-password.v1"
FILE_NAME = "owner-password.json"
MIN_LENGTH = 8
_MAX_BYTES = 1024
_SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1}


def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, maxmem=2 ** 26, dklen=32, **_SCRYPT)


def _read_private(path: Path, what: str) -> str:
    """A small private file of this user outside the repository. Its content is never part of a message."""
    refused = live_transport.LiveGateRefused
    try:
        info = Path(path).lstat()
        if not stat.S_ISREG(info.st_mode):
            raise refused(f"{what} must be a regular file, not a link")
        resolved = Path(path).resolve()
        if resolved.is_relative_to(live_transport.REPOSITORY):
            raise refused(f"{what} must be outside the repository")
        if info.st_size > _MAX_BYTES:
            raise refused(f"{what} is too large")
        try:
            live_transport._check_private(resolved, info)
        except refused:
            raise refused(f"{what} is readable by other accounts") from None
        return resolved.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise refused(f"cannot read {what}: {type(exc).__name__}") from None


def read_password(path: Path) -> str:
    return _read_private(path, "the password file").rstrip("\r\n")


def store(password: str, target: Path) -> None:
    """Save the hash in a new private file. An existing one is never replaced: whoever could do that could approve spending."""
    if len(password) < MIN_LENGTH:
        raise live_transport.LiveGateRefused(f"the password needs at least {MIN_LENGTH} characters")
    if Path(target).resolve().is_relative_to(live_transport.REPOSITORY):
        raise live_transport.LiveGateRefused("the password's hash must be stored outside the repository")
    salt = os.urandom(16)
    record = {"schema": SCHEMA, "salt": salt.hex(), "hash": _derive(password, salt).hex()}
    try:
        handle = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise live_transport.LiveGateRefused("a password is already set; the owner deletes that file to choose a new one") from None
    except OSError as exc:
        raise live_transport.LiveGateRefused(f"cannot store the password's hash: {type(exc).__name__}") from None
    with os.fdopen(handle, "w", encoding="utf-8") as file:
        file.write(json.dumps(record) + "\n")


def check(password: str, stored: Path) -> None:
    """Return only if this is the owner's password."""
    text = _read_private(stored, "the stored password hash")
    try:
        record = json.loads(text)
        if set(record) != {"schema", "salt", "hash"} or record["schema"] != SCHEMA:
            raise ValueError
        if not re.fullmatch(r"[0-9a-f]{32}", record["salt"]) or not re.fullmatch(r"[0-9a-f]{64}", record["hash"]):
            raise ValueError
    except (ValueError, TypeError):
        raise live_transport.LiveGateRefused("the stored password hash is damaged") from None
    if not hmac.compare_digest(_derive(password, bytes.fromhex(record["salt"])), bytes.fromhex(record["hash"])):
        raise live_transport.LiveGateRefused("not confirmed: wrong password")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rewardbench.blindplay.owner_password", description="Set the owner's password once. Approves nothing.")
    parser.add_argument("--password-file", type=Path, required=True, help="private file with what the owner typed")
    parser.add_argument("--store", type=Path, required=True, help=f"new file for the hash: {FILE_NAME} in the credential file's folder")
    args = parser.parse_args(argv)
    try:
        store(read_password(args.password_file), args.store)
    except live_transport.LiveGateRefused as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 3
    print("The password is set. Only its hash was stored.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
