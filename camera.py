"""EXIF → pinhole camera intrinsics (in-process replacement for the boxer subprocess).

Extracted from boxer's scripts/iphone_single_image_meta.py. The original tool
also emitted a meta.json describing the gravity-aligned world frame for Boxer;
WildDet3D operates in OpenCV camera coordinates, so we only keep the intrinsics
part here.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

import numpy as np
from PIL import ExifTags, Image

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:  # HEIC support is optional
    pass


# 35mm full-frame diagonal: sqrt(36^2 + 24^2) mm
_DIAG_35MM = math.sqrt(36**2 + 24**2)


@dataclass(frozen=True)
class CameraIntrinsics:
    """Pinhole intrinsics + image size. All values in pixels at the source resolution."""

    width: int
    height: int
    fx: float
    fy: float
    cx: float
    cy: float
    source: str  # "exif", "fallback", or "override"

    def as_matrix(self) -> np.ndarray:
        """Return the 3x3 K matrix (float64)."""
        return np.array(
            [
                [self.fx, 0.0, self.cx],
                [0.0, self.fy, self.cy],
                [0.0, 0.0, 1.0],
            ],
            dtype=np.float64,
        )


def _focal_pixels_from_35mm_equiv(focal_35mm: float, width: int, height: int) -> float:
    """Convert FocalLengthIn35mmFilm (mm) to pixel focal length using the
    same-diagonal-FoV identity. Works for arbitrary aspect ratios."""
    diag_pix = math.sqrt(width * width + height * height)
    return focal_35mm * (diag_pix / _DIAG_35MM)


def _read_focal_35mm_equiv(image_path: str) -> Optional[float]:
    """Read FocalLengthIn35mmFilm from EXIF. Returns None if missing."""
    pil = Image.open(image_path)
    exif = pil.getexif()
    if not exif:
        return None
    ifd = exif.get_ifd(ExifTags.IFD.Exif)
    for k, v in ifd.items():
        if ExifTags.TAGS.get(k) == "FocalLengthIn35mmFilm":
            return float(v)
    return None


def extract_intrinsics(
    image_path: str,
    *,
    exif_source: Optional[str] = None,
    focal_pix_override: Optional[float] = None,
    fallback_focal_pix: Optional[float] = None,
) -> CameraIntrinsics:
    """Return pinhole intrinsics for a single image.

    Resolution order:
      1. `focal_pix_override` if given.
      2. EXIF FocalLengthIn35mmFilm on `exif_source` (or `image_path` if not provided).
      3. `fallback_focal_pix` if given (lets the caller decide a default).
      4. Raise FileNotFoundError / RuntimeError.

    Principal point is fixed at the image center (no distortion / decentering
    modeled — sufficient for handheld phone photos for this demo).
    """
    pil = Image.open(image_path)
    width, height = pil.size
    cx = width / 2.0
    cy = height / 2.0

    if focal_pix_override is not None:
        return CameraIntrinsics(
            width=width,
            height=height,
            fx=float(focal_pix_override),
            fy=float(focal_pix_override),
            cx=cx,
            cy=cy,
            source="override",
        )

    exif_path = exif_source or image_path
    f35 = _read_focal_35mm_equiv(exif_path)
    if f35 is not None:
        f_pix = _focal_pixels_from_35mm_equiv(f35, width, height)
        return CameraIntrinsics(
            width=width,
            height=height,
            fx=f_pix,
            fy=f_pix,
            cx=cx,
            cy=cy,
            source=f"exif:{f35:.1f}mm",
        )

    if fallback_focal_pix is not None:
        return CameraIntrinsics(
            width=width,
            height=height,
            fx=float(fallback_focal_pix),
            fy=float(fallback_focal_pix),
            cx=cx,
            cy=cy,
            source="fallback",
        )

    raise RuntimeError(
        f"No FocalLengthIn35mmFilm in EXIF of {exif_path}. "
        "Pass focal_pix_override or fallback_focal_pix."
    )
