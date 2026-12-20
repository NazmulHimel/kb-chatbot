"""Uploaded files on the local disk, under ``ingestion.upload_dir``."""

from __future__ import annotations

import asyncio
import os
import re
import tempfile
from pathlib import Path

from kbbot.core.errors import NotFound, ValidationFailed

# Keys are built by the application (tenant id / source id / safe file name); anything else is
# refused so a key can never point outside the root folder.
_SEGMENT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}$")


class LocalFileStore:
    """Implements :class:`~kbbot.domain.ports.FileStorePort` on a directory."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    def path_for(self, key: str) -> Path:
        """Absolute path of ``key``; ``ValidationFailed`` for keys outside the store."""
        segments = key.split("/")
        if not all(_SEGMENT.fullmatch(s) and not s.endswith(".") for s in segments):
            raise ValidationFailed(f"Invalid file key: {key!r}")
        path = self._root.joinpath(*segments)
        if not path.is_relative_to(self._root):  # defence in depth; the regex already ensures it
            raise ValidationFailed(f"Invalid file key: {key!r}")
        return path

    async def save(self, key: str, data: bytes) -> None:
        await asyncio.to_thread(_write_atomically, self.path_for(key), data)

    async def read(self, key: str) -> bytes:
        path = self.path_for(key)
        try:
            return await asyncio.to_thread(path.read_bytes)
        except FileNotFoundError:
            raise NotFound("The uploaded file is no longer stored; upload it again") from None

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self.path_for(key).unlink, missing_ok=True)


def _write_atomically(path: Path, data: bytes) -> None:
    """Write to a temp file next to ``path`` and rename it, so readers never see half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".upload-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
