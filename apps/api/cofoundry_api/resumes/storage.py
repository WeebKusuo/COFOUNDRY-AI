"""Private file storage for resume originals (port of apps/server/src/resumes/storage.ts).

Keys are random server-generated identifiers, never derived from user input, and are never
returned to clients. Production can supply another implementation (for example self-hosted
object storage) behind the same interface (``put`` / ``get`` / ``delete``).
"""

from __future__ import annotations

import asyncio
import os
import re
import secrets
from pathlib import Path
from typing import Protocol

_KEY = re.compile(r"^[a-f0-9]{32}$")


class InvalidStorageKey(ValueError):
    def __init__(self) -> None:
        super().__init__("invalid storage key")


def assert_key(key: str) -> None:
    if not isinstance(key, str) or not _KEY.match(key):
        raise InvalidStorageKey()


class ResumeFileStorage(Protocol):
    async def put(self, data: bytes) -> str:
        """Stores bytes under a new key and returns the key."""

    async def get(self, key: str) -> bytes | None: ...

    async def delete(self, key: str) -> None:
        """Idempotent: deleting a missing key succeeds."""


class LocalFileStorage:
    """Local-disk storage in a private directory (created 0700, files 0600) that is not served
    by the web server: static serving is limited to the SPA build directory. Writes go to a
    temporary name first and are renamed into place, so a crash never leaves a partial file
    under a key."""

    def __init__(self, directory: str | Path):
        self.root = Path(directory).resolve()
        self._ready = False

    def _ensure_dir(self) -> None:
        if not self._ready:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._ready = True

    def _file_for(self, key: str) -> Path:
        assert_key(key)
        return self.root / f"{key}.pdf"

    def _put_sync(self, data: bytes) -> str:
        self._ensure_dir()
        key = secrets.token_hex(16)
        tmp = self.root / f".{key}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        fd = os.open(tmp, flags, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        os.replace(tmp, self._file_for(key))
        return key

    def _get_sync(self, key: str) -> bytes | None:
        path = self._file_for(key)
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None

    def _delete_sync(self, key: str) -> None:
        self._file_for(key).unlink(missing_ok=True)

    async def put(self, data: bytes) -> str:
        return await asyncio.to_thread(self._put_sync, bytes(data))

    async def get(self, key: str) -> bytes | None:
        assert_key(key)
        return await asyncio.to_thread(self._get_sync, key)

    async def delete(self, key: str) -> None:
        assert_key(key)
        await asyncio.to_thread(self._delete_sync, key)


class MemoryFileStorage:
    """In-memory storage for tests and local tooling."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    async def put(self, data: bytes) -> str:
        key = secrets.token_hex(16)
        self.files[key] = bytes(data)
        return key

    async def get(self, key: str) -> bytes | None:
        assert_key(key)
        return self.files.get(key)

    async def delete(self, key: str) -> None:
        assert_key(key)
        self.files.pop(key, None)
