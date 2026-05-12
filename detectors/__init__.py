"""Detector adapters. Concrete implementation is selected at runtime."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from .base import DetectionResult, Detector

if TYPE_CHECKING:
    pass


def build_detector(name: str | None = None) -> Detector:
    """Pick a detector by name (or BOXERWEB_DETECTOR env var).

    Available:
        stub     — deterministic fake boxes, no model. Used for local dev /
                   pipeline-wiring tests.
        wilddet3d — real WildDet3D model (requires CUDA + the [gpu] extras).
    """
    name = name or os.environ.get("BOXERWEB_DETECTOR", "stub")
    name = name.lower()

    if name == "stub":
        from .stub import StubDetector

        return StubDetector()

    if name == "wilddet3d":
        from .wilddet3d import WildDet3DDetector

        return WildDet3DDetector()

    raise ValueError(f"unknown detector: {name!r} (expected one of: stub, wilddet3d)")


__all__ = ["Detector", "DetectionResult", "build_detector"]
