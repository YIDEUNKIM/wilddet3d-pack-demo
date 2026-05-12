"""Single-image pipeline — image → detector → packing-ready JSON.

This is a thin orchestration layer. The actual model lives behind the
`Detector` protocol (`detectors/`), and packing happens client-side in the
browser via the TS packer. Schema-compatible with the original boxer_web
`PipelineResult` so the frontend doesn't need to change.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from PIL import Image

from camera import extract_intrinsics
from detectors import Detector, build_detector

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:
    pass


# Classes treated as building structure — never packed.
STRUCTURE_CLASSES: frozenset[str] = frozenset(
    {
        "floor", "wall", "ceiling", "door", "window", "curtain",
        "shelter", "stairs", "staircase", "railing", "bulletin_board",
        "light_switch", "wall_socket", "electrical_outlet", "pipe",
        "towel_rack", "vent", "light_fixture", "chandelier",
    }
)

MIN_DIM_M = 0.05
MAX_DIM_M = 3.0


# ---------- helpers (pure / testable) ----------------------------------------


def _iou_3d(a: dict, b: dict) -> float:
    def rng(c: float, s: float) -> tuple[float, float]:
        return c - s / 2, c + s / 2

    ax0, ax1 = rng(a["tx"], a["sx"])
    ay0, ay1 = rng(a["ty"], a["sy"])
    az0, az1 = rng(a["tz"], a["sz"])
    bx0, bx1 = rng(b["tx"], b["sx"])
    by0, by1 = rng(b["ty"], b["sy"])
    bz0, bz1 = rng(b["tz"], b["sz"])
    ix = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    iy = max(0.0, min(ay1, by1) - max(ay0, by0))
    iz = max(0.0, min(az1, bz1) - max(az0, bz0))
    inter = ix * iy * iz
    va = a["sx"] * a["sy"] * a["sz"]
    vb = b["sx"] * b["sy"] * b["sz"]
    union = va + vb - inter
    return inter / union if union > 1e-9 else 0.0


def nms_3d(boxes: list[dict], iou_thresh: float = 0.4) -> list[dict]:
    """Greedy 3D NMS on axis-aligned boxes (rotation ignored)."""
    remaining = sorted(boxes, key=lambda b: -b["prob"])
    kept: list[dict] = []
    while remaining:
        top = remaining.pop(0)
        kept.append(top)
        remaining = [b for b in remaining if _iou_3d(top, b) < iou_thresh]
    return kept


def filter_for_packing(boxes: list[dict], min_prob: float = 0.3) -> list[dict]:
    """Drop structure classes, low-confidence detections, and degenerate sizes."""
    kept: list[dict] = []
    for b in boxes:
        label = (b.get("name") or "").lower()
        if any(tok in label for tok in STRUCTURE_CLASSES):
            continue
        if b["prob"] < min_prob:
            continue
        dims = (b["sx"], b["sy"], b["sz"])
        if any(d < MIN_DIM_M for d in dims):
            continue
        if any(d > MAX_DIM_M for d in dims):
            continue
        kept.append(b)
    return kept


# ---------- image preparation -----------------------------------------------


def _ensure_jpg(image_path: str, work_dir: str) -> str:
    """Materialize a JPG copy of the input (decodes HEIC if needed)."""
    ext = os.path.splitext(image_path)[1].lower()
    dst = os.path.join(work_dir, "input.jpg")
    if ext in (".jpg", ".jpeg"):
        shutil.copy2(image_path, dst)
        return dst
    im = Image.open(image_path).convert("RGB")
    im.save(dst, quality=95)
    return dst


def _load_rgb(image_path: str) -> np.ndarray:
    """Load an image as a contiguous uint8 RGB numpy array."""
    im = Image.open(image_path).convert("RGB")
    return np.asarray(im, dtype=np.uint8)


# ---------- result type ------------------------------------------------------


@dataclass
class PipelineResult:
    """Schema-stable response. Mirrors the original boxer_web shape."""

    image_url: str = ""
    frame_width: int = 0
    frame_height: int = 0
    bb2d: list[dict] = field(default_factory=list)
    bb3d_all: list[dict] = field(default_factory=list)
    bb3d_for_packing: list[dict] = field(default_factory=list)
    pack_items: list[dict] = field(default_factory=list)
    timings: dict = field(default_factory=dict)
    detector: str = ""


# ---------- main entry point -------------------------------------------------


_DETECTOR_SINGLETON: Detector | None = None


def get_detector() -> Detector:
    """Process-wide detector instance. Built lazily on first call."""
    global _DETECTOR_SINGLETON
    if _DETECTOR_SINGLETON is None:
        _DETECTOR_SINGLETON = build_detector()
    return _DETECTOR_SINGLETON


def process_image(
    image_path: str,
    work_root: Optional[str] = None,
    *,
    labels: Optional[list[str]] = None,
    nms_iou: float = 0.4,
    pack_min_prob: float = 0.3,
    fallback_focal_pix: float = 3029.0,
) -> PipelineResult:
    if not os.path.isfile(image_path):
        raise FileNotFoundError(image_path)

    t_all = time.perf_counter()
    timings: dict = {}
    if work_root is None:
        work_root = tempfile.mkdtemp(prefix="wd3dweb_")
    os.makedirs(work_root, exist_ok=True)

    # Make a stable JPG copy for serving + a numpy RGB for the model.
    t0 = time.perf_counter()
    jpg_path = _ensure_jpg(image_path, work_root)
    image_rgb = _load_rgb(jpg_path)
    timings["jpg_convert_ms"] = int((time.perf_counter() - t0) * 1000)

    # Intrinsics from EXIF (fall back to a phone-typical focal length).
    t0 = time.perf_counter()
    intr = extract_intrinsics(
        jpg_path,
        exif_source=image_path,
        fallback_focal_pix=fallback_focal_pix,
    )
    timings["intrinsics_ms"] = int((time.perf_counter() - t0) * 1000)

    # Run the model.
    detector = get_detector()
    label_list = labels if labels is not None else []
    t0 = time.perf_counter()
    det = detector.detect(image_rgb, intr.as_matrix(), label_list)
    timings["detect_ms"] = int((time.perf_counter() - t0) * 1000)
    timings.update({f"detector.{k}": v for k, v in det.timings.items()})

    # Post-process: filter + NMS + packer payload.
    t0 = time.perf_counter()
    bb3d_filtered = filter_for_packing(det.bb3d, min_prob=pack_min_prob)
    bb3d_nms = nms_3d(bb3d_filtered, iou_thresh=nms_iou)
    timings["filter_nms_ms"] = int((time.perf_counter() - t0) * 1000)

    pack_items: list[dict] = []
    for i, b in enumerate(bb3d_nms):
        item_id = f"{i:03d}_{(b['name'].split() or ['x'])[0][:20]}"
        b["pack_item_id"] = item_id
        pack_items.append(
            dict(
                id=item_id,
                width=float(b["sx"]),
                depth=float(b["sy"]),
                height=float(b["sz"]),
                prob=float(b["prob"]),
                label=b["name"],
            )
        )

    served_dir = os.path.join(work_root, "served")
    os.makedirs(served_dir, exist_ok=True)
    shutil.copy2(jpg_path, os.path.join(served_dir, "input.jpg"))

    timings["total_ms"] = int((time.perf_counter() - t_all) * 1000)
    return PipelineResult(
        image_url="",
        frame_width=intr.width,
        frame_height=intr.height,
        bb2d=det.bb2d,
        bb3d_all=det.bb3d,
        bb3d_for_packing=bb3d_nms,
        pack_items=pack_items,
        timings=timings,
        detector=detector.name,
    )


if __name__ == "__main__":
    import argparse
    import dataclasses
    import json

    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--out_json", default="/tmp/wilddet3d_pipeline_result.json")
    args = ap.parse_args()

    res = process_image(args.image)
    with open(args.out_json, "w") as f:
        json.dump(dataclasses.asdict(res), f, indent=2)
    print(f"==> wrote {args.out_json}  ({len(res.pack_items)} packable items)")
