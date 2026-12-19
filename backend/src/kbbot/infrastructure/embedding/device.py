"""Pick the torch device for local models."""

from __future__ import annotations

from typing import Literal

DeviceSetting = Literal["auto", "cpu", "cuda"]


def resolve_device(setting: DeviceSetting) -> str:
    """``auto`` means CUDA when PyTorch sees a GPU, else CPU."""
    if setting != "auto":
        return setting
    try:
        import torch
    except ImportError:
        return "cpu"
    return "cuda" if bool(torch.cuda.is_available()) else "cpu"
