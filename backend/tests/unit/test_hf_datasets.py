"""Reading Hugging Face datasets without the Arrow cache, whose paths are too long for Windows."""

import sys
import tempfile
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from kbbot.infrastructure.hf_datasets import INSTALL_HINT, read_split


def test_streams_the_files_downloaded_into_the_hub_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def snapshot_download(repo_id: str, **kwargs: Any) -> str:
        calls.append((repo_id, kwargs))
        return "hub-cache/datasets--owner--name/snapshots/abc"

    def load_dataset(path: str, **kwargs: Any) -> list[dict[str, str]]:
        calls.append((path, kwargs))
        return [{"intent": "cancel_order"}]

    hub, datasets = ModuleType("huggingface_hub"), ModuleType("datasets")
    hub.snapshot_download = snapshot_download  # type: ignore[attr-defined]
    datasets.load_dataset = load_dataset  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    monkeypatch.setitem(sys.modules, "datasets", datasets)

    assert list(read_split("owner/name", "test")) == [{"intent": "cancel_order"}]
    assert calls == [
        ("owner/name", {"repo_type": "dataset"}),
        ("hub-cache/datasets--owner--name/snapshots/abc", {"split": "test", "streaming": True}),
    ]


@pytest.mark.parametrize("missing", ["datasets", "huggingface_hub"])
def test_says_how_to_install_the_libraries(monkeypatch: pytest.MonkeyPatch, missing: str) -> None:
    monkeypatch.setitem(sys.modules, missing, None)  # makes the import fail
    with pytest.raises(SystemExit, match="install-data"):
        next(read_split("owner/name"))
    with pytest.raises(SystemExit, match="or use --no-gretel"):
        next(read_split("owner/name", if_missing=f"{INSTALL_HINT} (or use --no-gretel)"))


def test_writes_no_arrow_files_with_the_real_library(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Arrow files are where the 263-character path came from (see the module)."""
    datasets = pytest.importorskip("datasets")
    hub = pytest.importorskip("huggingface_hub")
    repo = tmp_path / "snapshot"
    repo.mkdir()
    (repo / "train.csv").write_text(
        "intent,instruction\ncancel_order,how do I cancel?\ntrack_order,অর্ডার কোথায়?\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(hub, "snapshot_download", lambda repo_id, **kwargs: str(repo))
    # A lock file's name repeats the cache's path; pytest's own folders are too long for that.
    with tempfile.TemporaryDirectory(prefix="ds") as cache:
        monkeypatch.setattr(datasets.config, "HF_DATASETS_CACHE", Path(cache))

        rows = list(read_split("owner/name"))

        assert list(Path(cache).rglob("*.arrow")) == []
    assert rows == [
        {"intent": "cancel_order", "instruction": "how do I cancel?"},
        {"intent": "track_order", "instruction": "অর্ডার কোথায়?"},
    ]
    assert list(tmp_path.rglob("*.arrow")) == []
