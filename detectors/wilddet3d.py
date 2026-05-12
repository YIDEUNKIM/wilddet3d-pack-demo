"""WildDet3D adapter — text-prompted 3D detection on a single image.

This module is the only place that imports `torch` and `wilddet3d`. All heavy
imports are deferred to first use so the rest of the project can be imported
on a non-CUDA machine for static checks.

Coordinate convention (matches WildDet3D INFERENCE.md):
    boxes3d : (cx, cy, cz, w, h, l, qw, qx, qy, qz)
              OpenCV camera frame, +X right, +Y down, +Z forward, metres

We map the camera frame to the "world" frame used by the rest of the demo
(-Z = gravity, +X right, +Y forward) under the simplifying assumption that the
camera is held roughly upright (see docs/wilddet3d_migration_plan.html §5,
option A). This is good enough for typical handheld furniture photos.
"""

from __future__ import annotations

import os
import time
from typing import Optional

import numpy as np

from .base import DetectionResult


# Default text taxonomy — movable household objects. The packer skips
# structural classes (walls / floors) downstream.
DEFAULT_LABELS: list[str] = [
    "chair", "sofa", "couch", "armchair", "stool", "bench",
    "table", "desk", "dining table", "coffee table", "side table",
    "bed", "mattress", "dresser", "wardrobe", "cabinet", "bookshelf",
    "shelf", "drawer", "nightstand",
    "tv", "monitor", "computer", "laptop",
    "refrigerator", "microwave", "oven", "washing machine",
    "lamp", "fan",
    "box", "cardboard box", "suitcase", "backpack", "bag",
    "mirror", "picture frame", "vase", "plant", "pot",
]


def _camera_to_world_obb(
    cx: float, cy: float, cz: float,
    w: float, h: float, l: float,
) -> tuple[float, float, float, float, float, float]:
    """Map an OpenCV-camera OBB to the gravity-aligned world frame.

    Option A (camera roughly upright):
        x_world =  cx                # right
        y_world =  cz                # forward (into scene)
        z_world = -cy                # up    (camera +Y is image down)

        sx = w   (camera X length)
        sy = l   (camera Z length, forward)
        sz = h   (camera Y length, vertical)

    Returns (tx, ty, tz, sx, sy, sz).
    """
    tx = cx
    ty = cz
    tz = -cy
    sx = w
    sy = l
    sz = h
    return tx, ty, tz, sx, sy, sz


class WildDet3DDetector:
    """Lazy-loaded WildDet3D inference wrapper.

    The model and checkpoint are loaded the first time `detect()` is called.
    This keeps `import detectors.wilddet3d` cheap and avoids requiring torch
    on the local dev box.
    """

    name = "wilddet3d"

    def __init__(
        self,
        checkpoint_path: Optional[str] = None,
        device: str = "cuda",
        score_threshold: float = 0.3,
        score_3d_threshold: float = 0.1,
    ) -> None:
        self._checkpoint_path = checkpoint_path or os.environ.get(
            "WILDDET3D_CKPT", "ckpts/wilddet3d/wilddet3d_alldata_all_prompt_v1.0.pt"
        )
        self._device = device
        self._score_threshold = score_threshold
        self._score_3d_threshold = score_3d_threshold
        self._model = None  # type: ignore[var-annotated]
        self._preprocess = None  # type: ignore[var-annotated]
        self._torch = None  # type: ignore[var-annotated]

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        # All heavy imports happen here — never at module import time.
        import torch
        from wilddet3d import build_model, preprocess  # type: ignore[import-not-found]

        if not os.path.isfile(self._checkpoint_path):
            raise FileNotFoundError(
                f"WildDet3D checkpoint not found at {self._checkpoint_path}. "
                "Run scripts/download_ckpt.sh first."
            )

        self._torch = torch
        self._preprocess = preprocess
        self._model = build_model(
            checkpoint=self._checkpoint_path,
            score_threshold=self._score_threshold,
            score_3d_threshold=self._score_3d_threshold,
            skip_pretrained=True,
            device=self._device,
        )

    def detect(
        self,
        image: np.ndarray,
        intrinsics: np.ndarray,
        labels: list[str],
    ) -> DetectionResult:
        if not labels:
            labels = list(DEFAULT_LABELS)

        t_total = time.perf_counter()
        self._ensure_loaded()
        torch = self._torch
        assert torch is not None  # for type-checkers
        assert self._model is not None
        assert self._preprocess is not None

        # WildDet3D wants float32 H,W,3 in [0, 255] range.
        image_f32 = image.astype(np.float32, copy=False)

        t0 = time.perf_counter()
        data = self._preprocess(image_f32, intrinsics.astype(np.float32))
        t_pre = time.perf_counter() - t0

        device = self._device
        t0 = time.perf_counter()
        with torch.inference_mode():
            results = self._model(
                images=data["images"].to(device),
                intrinsics=data["intrinsics"].to(device)[None],
                input_hw=[data["input_hw"]],
                original_hw=[data["original_hw"]],
                padding=[data["padding"]],
                input_texts=labels,
            )
        t_fwd = time.perf_counter() - t0

        boxes, boxes3d, scores, scores_2d, scores_3d, class_ids, depth_maps = results

        # Per-image lists (batch size = 1 here).
        boxes_i = boxes[0].detach().cpu().numpy()        # (N, 4) xyxy in original-image px
        boxes3d_i = boxes3d[0].detach().cpu().numpy()    # (N, 10)
        scores_2d_i = scores_2d[0].detach().cpu().numpy()
        scores_3d_i = scores_3d[0].detach().cpu().numpy()
        scores_i = scores[0].detach().cpu().numpy()
        class_ids_i = class_ids[0].detach().cpu().numpy().astype(np.int64)

        height, width = image.shape[:2]
        bb2d: list[dict] = []
        bb3d: list[dict] = []
        for i in range(len(boxes_i)):
            cid = int(class_ids_i[i])
            label = labels[cid] if 0 <= cid < len(labels) else f"class_{cid}"
            x1, y1, x2, y2 = (float(v) for v in boxes_i[i])
            bb2d.append(
                dict(
                    x1=x1,
                    y1=y1,
                    x2=x2,
                    y2=y2,
                    name=label,
                    prob=float(scores_2d_i[i]),
                    img_width=int(width),
                    img_height=int(height),
                )
            )

            cx, cy, cz, w_box, h_box, l_box, qw, qx, qy, qz = (
                float(v) for v in boxes3d_i[i]
            )
            tx, ty, tz, sx, sy, sz = _camera_to_world_obb(
                cx, cy, cz, w_box, h_box, l_box
            )
            bb3d.append(
                dict(
                    tx=tx,
                    ty=ty,
                    tz=tz,
                    qw=qw,
                    qx=qx,
                    qy=qy,
                    qz=qz,
                    sx=sx,
                    sy=sy,
                    sz=sz,
                    sem_id=cid,
                    # Use the combined score for downstream packing thresholds.
                    prob=float(scores_i[i]),
                    name=label,
                )
            )

        depth_np: Optional[np.ndarray] = None
        if depth_maps is not None and len(depth_maps) > 0 and depth_maps[0] is not None:
            depth_np = depth_maps[0].detach().cpu().numpy().astype(np.float32)
            # Squeeze leading channel dim if present (1, H, W) → (H, W).
            if depth_np.ndim == 3 and depth_np.shape[0] == 1:
                depth_np = depth_np[0]

        return DetectionResult(
            bb2d=bb2d,
            bb3d=bb3d,
            depth_map=depth_np,
            timings={
                "preprocess_ms": int(t_pre * 1000),
                "forward_ms": int(t_fwd * 1000),
                "detect_ms": int((time.perf_counter() - t_total) * 1000),
            },
        )
