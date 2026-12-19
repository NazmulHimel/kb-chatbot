"""Time-ordered identifiers (UUIDv7, RFC 9562) as strings."""

from __future__ import annotations

import os
import threading
import time
import uuid

_lock = threading.Lock()
_last_ms = 0
_last_seq = 0
_SEQ_MAX = 0xFFF


def uuid7() -> uuid.UUID:
    """Return a UUIDv7. IDs from one process are strictly increasing."""
    global _last_ms, _last_seq
    with _lock:
        ms = time.time_ns() // 1_000_000
        if ms > _last_ms:
            seq = int.from_bytes(os.urandom(2), "big") & 0x7FF  # leave room to increment
        else:
            ms = _last_ms
            seq = _last_seq + 1
            if seq > _SEQ_MAX:
                ms += 1
                seq = 0
        _last_ms, _last_seq = ms, seq
    rand_b = int.from_bytes(os.urandom(8), "big") & ((1 << 62) - 1)
    value = (ms & ((1 << 48) - 1)) << 80 | 0x7 << 76 | seq << 64 | 0b10 << 62 | rand_b
    return uuid.UUID(int=value)


def new_id() -> str:
    """Return a new entity id: a UUIDv7 string."""
    return str(uuid7())
