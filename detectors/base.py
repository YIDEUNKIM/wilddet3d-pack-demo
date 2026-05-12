"""Detector interface — the seam between the pipeline and the underlying model.

Keep this small and stable: the FastAPI response schema is derived from
`DetectionResult`, so changes here ripple to the frontend.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Protocol

import numpy as np


@dataclass(frozen=True)
class DetectionResult:
    """Output of a single-image detection pass.

    The dict shapes match the existing boxer_web schema so the FastAPI
    response (`PipelineResult`) stays backward-compatible.

    bb2d items:
        {x1, y1, x2, y2, name, prob, img_width, img_height}
    bb3d items (world / gravity-aligned frame; -Z = gravity):
        {tx, ty, tz, qw, qx, qy, qz, sx, sy, sz, sem_id, prob, name}
    """

    bb2d: list[dict] = field(default_factory=list)
    bb3d: list[dict] = field(default_factory=list)
    depth_map: Optional[np.ndarray] = None  # (H, W) float32 metres, native resolution
    timings: dict = field(default_factory=dict)


class Detector(Protocol):
    """Detector contract.

    Implementations must be safe to construct once and reuse — the FastAPI
    server keeps a single instance for the process lifetime.
    """

    name: str

    def detect(
        self,
        image: np.ndarray,            # RGB uint8 (H, W, 3)
        intrinsics: np.ndarray,       # 3x3 float64
        labels: list[str],            # text prompts
    ) -> DetectionResult: ...
