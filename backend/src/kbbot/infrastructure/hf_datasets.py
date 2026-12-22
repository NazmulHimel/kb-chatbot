"""Rows of Hugging Face datasets, for the demo-data scripts.

``datasets.load_dataset(name, split=...)`` downloads the files and then converts them to Arrow
under ``<HF_HOME>/datasets/<owner>___<name>/<config>/<version>/<hash>.incomplete/
<name>-<split>-00000-00000-of-NNNNN.arrow``: the dataset's name twice in one path. For the
Bitext dataset in this project that path has 263 characters, and Windows refuses more than 260
unless long paths are turned on. So the files are downloaded into the hub cache (one copy,
reused on the next run, as for the models) and read from there as a stream, which writes
nothing else, apart from a lock file for a moment. Its path repeats the cache's path, which
leaves room for a project folder of about 65 characters (the Arrow file allowed 23).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

INSTALL_HINT = "The Hugging Face datasets library is missing. Run: .\\tasks.ps1 install-data"


def read_split(
    dataset: str, split: str = "train", *, if_missing: str = INSTALL_HINT
) -> Iterator[dict[str, Any]]:
    """The rows of ``split`` of ``dataset`` (a Hub id such as ``owner/name``), one by one.

    Call :func:`kbbot.core.container.use_hf_home` first: the libraries read ``HF_HOME`` when
    they are imported, which happens here. Without them the script ends with ``if_missing``.
    """
    try:
        from datasets import load_dataset
        from huggingface_hub import snapshot_download
    except ImportError:
        raise SystemExit(if_missing) from None
    # Every file of the dataset's repository; for the two datasets used here only a few KB more.
    folder = snapshot_download(dataset, repo_type="dataset")
    # The folder holds the dataset card, so splits and columns are found as on the Hub.
    yield from load_dataset(folder, split=split, streaming=True)
