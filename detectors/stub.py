"""Stub detector — returns deterministic fake boxes.

Used for local development on machines without CUDA / WildDet3D. The pipeline,
FastAPI server, frontend, and TS packer can be exercised end-to-end against
this stub before the real model is plugged in.
"""

from __future__ import annotations

import time

import numpy as np

from .base import DetectionResult


class StubDetector:
    name = "stub"

    def detect(
        self,
        image: np.ndarray,
        intrinsics: np.ndarray,
        labels: list[str],
    ) -> DetectionResult:
        t0 = time.perf_counter()
        height, width = image.shape[:2]

        # A small, deterministic set of fake detections so the frontend can
        # render something. Sizes in metres, world frame (-Z = gravity).
        fake = [
            dict(
                name="chair",
                pix=(0.20, 0.40, 0.45, 0.85),   # x1,y1,x2,y2 as fractions
                world=(0.5, 1.5, 0.45),         # tx, ty, tz (metres)
                size=(0.55, 0.55, 0.90),        # sx, sy, sz (metres)
                prob=0.82,
            ),
            dict(
                name="table",
                pix=(0.40, 0.45, 0.85, 0.80),
                world=(1.2, 2.0, 0.40),
                size=(1.20, 0.80, 0.75),
                prob=0.78,
            ),
            dict(
                name="box",
                pix=(0.55, 0.50, 0.75, 0.70),
                world=(1.6, 1.7, 0.30),
                size=(0.50, 0.50, 0.50),
                prob=0.65,
            ),
        ]

        bb2d: list[dict] = []
        bb3d: list[dict] = []
        for sem_id, item in enumerate(fake):
            x1f, y1f, x2f, y2f = item["pix"]
            bb2d.append(
                dict(
                    x1=float(x1f * width),
                    y1=float(y1f * height),
                    x2=float(x2f * width),
                    y2=float(y2f * height),
                    name=item["name"],
                    prob=float(item["prob"]),
                    img_width=int(width),
                    img_height=int(height),
                )
            )
            tx, ty, tz = item["world"]
            sx, sy, sz = item["size"]
            bb3d.append(
                dict(
                    tx=float(tx),
                    ty=float(ty),
                    tz=float(tz),
                    qw=1.0,
                    qx=0.0,
                    qy=0.0,
                    qz=0.0,
                    sx=float(sx),
                    sy=float(sy),
                    sz=float(sz),
                    sem_id=int(sem_id),
                    prob=float(item["prob"]),
                    name=item["name"],
                )
            )

        return DetectionResult(
            bb2d=bb2d,
            bb3d=bb3d,
            depth_map=None,
            timings={"detect_ms": int((time.perf_counter() - t0) * 1000)},
        )
