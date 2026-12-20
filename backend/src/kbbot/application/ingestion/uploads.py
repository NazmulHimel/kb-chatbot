"""How uploaded files are named: their document uri and where the original is stored."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

UPLOAD_SCHEME = "upload://"

_EXTENSION = re.compile(r"^\.[a-z0-9]{1,10}$")


def upload_uri(filename: str) -> str:
    """Document uri of an upload: one document per file name, so re-uploading updates it."""
    return f"{UPLOAD_SCHEME}{filename}"


def upload_filename(uri: str) -> str | None:
    """The file name of an upload document's uri, or None for other documents."""
    return uri.removeprefix(UPLOAD_SCHEME) if uri.startswith(UPLOAD_SCHEME) else None


def upload_key(tenant_id: str, source_id: str, filename: str) -> str:
    """Where an upload is stored. The user's file name is kept out of the path entirely."""
    extension = PurePosixPath(filename.replace("\\", "/")).suffix.lower()
    return f"{tenant_id}/{source_id}/original{extension if _EXTENSION.match(extension) else ''}"
