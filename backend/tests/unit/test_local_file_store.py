from pathlib import Path

import pytest

from kbbot.core.errors import NotFound, ValidationFailed
from kbbot.infrastructure.storage.local_files import LocalFileStore


async def test_save_read_replace_delete(tmp_path: Path) -> None:
    store = LocalFileStore(tmp_path / "uploads")
    await store.save("demo/s1/original.pdf", b"v1")
    await store.save("demo/s1/original.pdf", b"v2")  # replaced
    assert await store.read("demo/s1/original.pdf") == b"v2"
    assert (tmp_path / "uploads" / "demo" / "s1" / "original.pdf").read_bytes() == b"v2"
    assert [p.name for p in (tmp_path / "uploads" / "demo" / "s1").iterdir()] == [
        "original.pdf"
    ]  # no temp files left behind

    await store.delete("demo/s1/original.pdf")
    await store.delete("demo/s1/original.pdf")  # missing is fine
    with pytest.raises(NotFound, match="upload it again"):
        await store.read("demo/s1/original.pdf")


@pytest.mark.parametrize(
    "key",
    [
        "../outside.txt",
        "demo/../../outside.txt",
        "/etc/passwd",
        "C:/Windows/win.ini",
        "demo\\s1\\file",
        "demo//file",
        "demo/s1/",
        "",
        ".hidden/file",
        "demo/s1/trailing.",
        "demo/s1/con fig",
    ],
)
async def test_keys_outside_the_store_are_refused(tmp_path: Path, key: str) -> None:
    store = LocalFileStore(tmp_path)
    with pytest.raises(ValidationFailed, match="Invalid file key"):
        await store.save(key, b"x")
