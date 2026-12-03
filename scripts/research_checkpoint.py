"""Encrypted SQLite checkpoints for an ephemeral runner and local recovery."""

from __future__ import annotations

import base64
import binascii
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path


HEADER = b"DAY-RESEARCH-STATE\x01\n"
MAX_STATE = 40_000_000
BUNDLE = b"DAY-RESEARCH-BUNDLE\x02\n"
BLOCK_SIZE = 65_536
DIGEST = re.compile(r"[a-f0-9]{64}")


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


def sqlite_snapshot(database: Path) -> bytes:
    with tempfile.TemporaryDirectory() as directory:
        temp = Path(directory) / "backup.sqlite3"
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as source:
            with closing(sqlite3.connect(temp)) as target:
                source.backup(target)
        return read_limited(temp, MAX_STATE)


def atomic_write(output: Path, content: bytes) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as handle:
        temp_path = Path(handle.name)
        try:
            handle.write(content)
            handle.close()
            temp_path.replace(output)
        finally:
            temp_path.unlink(missing_ok=True)


def seal(database: Path, output: Path) -> None:
    if database.resolve() == output.resolve():
        raise ValueError("Use a different output path for the encrypted checkpoint")
    aead = cipher()
    clear = sqlite_snapshot(database)
    nonce = os.urandom(12)
    encrypted = HEADER + nonce + aead.encrypt(nonce, gzip.compress(clear, mtime=0), aad())
    atomic_write(output, encrypted)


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
    write_database(output, database)


def write_database(output: Path, database: bytes) -> None:
    if not database.startswith(b"SQLite format 3\x00") or len(database) > MAX_STATE:
        raise ValueError("The checkpoint does not contain a bounded SQLite database")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Publish only a complete restored file, and never replace an existing state.
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        with temporary.open("wb") as handle:
            handle.write(database)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)


def block_digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def wrap(aead, data: bytes, label: bytes) -> bytes:
    nonce = os.urandom(12)
    return nonce + aead.encrypt(nonce, data, aad() + BUNDLE + label)


def unwrap(aead, data: bytes, label: bytes) -> bytes:
    from cryptography.exceptions import InvalidTag

    try:
        return aead.decrypt(data[:12], data[12:], aad() + BUNDLE + label)
    except (InvalidTag, ValueError):
        raise ValueError("Incremental checkpoint authentication failed") from None


def read_manifest(directory: Path, aead) -> dict:
    clear = unwrap(aead, read_limited(directory / "state.manifest", 180_000), b"manifest")
    manifest = json.loads(clear)
    if not isinstance(manifest, dict):
        raise ValueError("Invalid incremental checkpoint manifest")
    length, digest, blocks = manifest.get("length"), manifest.get("sha256"), manifest.get("blocks")
    if (type(length) is not int or not 0 < length <= MAX_STATE or not isinstance(digest, str)
            or not DIGEST.fullmatch(digest) or not isinstance(blocks, list)
            or len(blocks) != (length + BLOCK_SIZE - 1) // BLOCK_SIZE):
        raise ValueError("Invalid incremental checkpoint manifest")
    for block in blocks:
        if not isinstance(block, list) or len(block) != 2 or any(not isinstance(d, str) or not DIGEST.fullmatch(d) for d in block):
            raise ValueError("Invalid encrypted checkpoint block identity")
    return manifest


def pack(database: Path, directory: Path) -> None:
    """Reuse ciphertext for unchanged SQLite blocks rather than uploading the full DB each time."""
    clear = sqlite_snapshot(database)
    aead = cipher()
    prior = read_manifest(directory, aead)["blocks"] if (directory / "state.manifest").exists() else []
    reusable = dict(prior)
    blocks = []
    for offset in range(0, len(clear), BLOCK_SIZE):
        block = clear[offset:offset + BLOCK_SIZE]
        digest = block_digest(block)
        stored = reusable.get(digest)
        if stored:
            encrypted = read_limited(directory / "blocks" / stored, BLOCK_SIZE + 1024)
            if block_digest(encrypted) != stored:
                raise ValueError("Encrypted checkpoint block checksum failed")
        else:
            encrypted = wrap(aead, gzip.compress(block, mtime=0), b"block:" + digest.encode())
            stored = block_digest(encrypted)
            atomic_write(directory / "blocks" / stored, encrypted)
            reusable[digest] = stored
        blocks.append([digest, stored])
    manifest = {"length": len(clear), "sha256": block_digest(clear), "blocks": blocks}
    atomic_write(directory / "state.manifest", wrap(aead, json.dumps(manifest, separators=(",", ":")).encode(), b"manifest"))
    names = ["state.manifest", *(f"blocks/{digest}" for digest in sorted({stored for _, stored in blocks}))]
    atomic_write(directory / "publish.list", ("\n".join(names) + "\n").encode())


def unpack(directory: Path, output: Path) -> None:
    if not (directory / "state.manifest").exists():
        restore(directory / "state.enc", output)
        return
    aead = cipher()
    manifest = read_manifest(directory, aead)
    clear = bytearray()
    for digest, stored in manifest["blocks"]:
        encrypted = read_limited(directory / "blocks" / stored, BLOCK_SIZE + 1024)
        if block_digest(encrypted) != stored:
            raise ValueError("Encrypted checkpoint block checksum failed")
        zipped = unwrap(aead, encrypted, b"block:" + digest.encode())
        with gzip.GzipFile(fileobj=io.BytesIO(zipped)) as handle:
            block = handle.read(BLOCK_SIZE + 1)
        if block_digest(block) != digest or len(block) != min(BLOCK_SIZE, manifest["length"] - len(clear)):
            raise ValueError("Invalid restored checkpoint block")
        clear.extend(block)
    if len(clear) != manifest["length"] or block_digest(clear) != manifest["sha256"]:
        raise ValueError("Checkpoint snapshot checksum failed")
    write_database(output, clear)


def publish_checkpoint(database: Path, directory: Path) -> None:
    from .research_governance import RecoveryError

    try:
        pack(database, directory)
        safe_env = {name: value for name, value in os.environ.items()
                    if not name.upper().startswith(("RESEARCH_LLM_", "RESEARCH_STATE_", "PROGRAM_TOML"))}
        script = Path(__file__).resolve().with_name("research-state.sh")
        shell = shutil.which("bash")
        if os.name == "nt" and (git := shutil.which("git")):
            # A standard Git for Windows install exposes git.exe, but often omits bash from PATH.
            git_bash = Path(git).resolve().parents[1] / "bin/bash.exe"
            if git_bash.is_file():
                shell = str(git_bash)
        if not shell:
            raise RecoveryError("Install Bash or Git for Windows to publish encrypted checkpoints")
        result = subprocess.run([shell, script.as_posix(), "publish", directory.resolve().as_posix()], cwd=script.parent.parent,
                                env=safe_env, capture_output=True, timeout=45)
        if result.returncode:
            raise RecoveryError("Git rejected the incremental checkpoint")
    except (OSError, ValueError, subprocess.SubprocessError):
        raise RecoveryError("Could not persist the incremental checkpoint") from None
