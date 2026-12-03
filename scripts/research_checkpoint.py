"""Encrypted SQLite checkpoints for an ephemeral runner and local recovery."""

from __future__ import annotations

import base64
import binascii
import gzip
import io
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path


HEADER = b"DAY-RESEARCH-STATE\x01\n"
MAX_STATE = 40_000_000


def cipher():
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    encoded = os.environ.get("RESEARCH_STATE_KEY", "")
    try:
        key = base64.b64decode(encoded, altchars=b"-_", validate=True)
    except (binascii.Error, ValueError):
        key = b""
    if len(key) != 32:
        raise ValueError("RESEARCH_STATE_KEY must contain a base64-encoded 32-byte key")
    return AESGCM(key)


def aad() -> bytes:
    return HEADER + os.environ.get("RESEARCH_STATE_CONTEXT", "local").encode("utf-8")


def read_limited(path: Path, maximum: int) -> bytes:
    with path.open("rb") as handle:
        content = handle.read(maximum + 1)
    if len(content) > maximum:
        raise ValueError("The SQLite checkpoint exceeds the state size limit")
    return content


def seal(database: Path, output: Path) -> None:
    if database.resolve() == output.resolve():
        raise ValueError("Use a different output path for the encrypted checkpoint")
    aead = cipher()
    with tempfile.TemporaryDirectory() as directory:
        temp = Path(directory) / "backup.sqlite3"
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as source:
            with closing(sqlite3.connect(temp)) as target:
                source.backup(target)
        clear = read_limited(temp, MAX_STATE)
    nonce = os.urandom(12)
    encrypted = HEADER + nonce + aead.encrypt(nonce, gzip.compress(clear, mtime=0), aad())
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as handle:
        temp_path = Path(handle.name)
        try:
            handle.write(encrypted)
            handle.close()
            temp_path.replace(output)
        finally:
            temp_path.unlink(missing_ok=True)


def restore(checkpoint: Path, output: Path) -> None:
    from cryptography.exceptions import InvalidTag

    content = read_limited(checkpoint, MAX_STATE + 131_072)
    if not content.startswith(HEADER) or len(content) < len(HEADER) + 30:
        raise ValueError("Invalid checkpoint format")
    nonce = content[len(HEADER):len(HEADER) + 12]
    try:
        clear = cipher().decrypt(nonce, content[len(HEADER) + 12:], aad())
    except InvalidTag:
        raise ValueError("Checkpoint authentication failed. Check the key and context.") from None
    with gzip.GzipFile(fileobj=io.BytesIO(clear)) as data:
        database = data.read(MAX_STATE + 1)
    if not database.startswith(b"SQLite format 3\x00") or len(database) > MAX_STATE:
        raise ValueError("The checkpoint does not contain a bounded SQLite database")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as handle:
        handle.write(database)
